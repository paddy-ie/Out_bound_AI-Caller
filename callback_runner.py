import argparse
import asyncio
import logging
import os
import sys
from datetime import datetime, timezone

try:
    from dotenv import load_dotenv  # type: ignore
except Exception:  # pragma: no cover
    load_dotenv = None

import callvupdated
from action_store import ActionStore

DEFAULT_IDLE_SECONDS = int(os.getenv("CALLBACK_POLL_SECONDS", "60"))
DEFAULT_ACTIVE_DELAY = float(os.getenv("CALLBACK_ACTIVE_DELAY", "5"))
DEFAULT_BATCH_LIMIT = int(os.getenv("CALLBACK_BATCH_LIMIT", "3"))

LOGGER = logging.getLogger("callback-runner")


def _ensure_dotenv() -> None:
    if load_dotenv is not None:
        load_dotenv()


def _resolve_phone(entry: dict) -> str:
    phone = entry.get("phone_number") or entry.get("payload", {}).get("phone")
    if not phone:
        payload = entry.get("payload") or {}
        for key in ("number", "customer", "contact"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                phone = value.strip()
                break
            if isinstance(value, dict) and value.get("number"):
                phone = value["number"].strip()
                break
    return phone or ""


def _utc_now_iso() -> str:
    return datetime.utcnow().replace(tzinfo=timezone.utc).isoformat()


def _log_entry(entry: dict) -> str:
    due = entry.get("due_at") or entry.get("due_at_utc") or "unscheduled"
    phone = entry.get("phone_number") or entry.get("payload", {}).get("phone")
    return f"id={entry.get('id')} phone={phone} due={due} status={entry.get('status')}"


async def _process_entry(store: ActionStore, entry: dict, dry_run: bool, dial_delay: float) -> None:
    phone_number = _resolve_phone(entry)
    if not phone_number:
        LOGGER.warning("Callback %s missing phone number; marking error", entry.get("id"))
        store.update_callback_status(entry["id"], "error", "missing phone number")
        return

    if dry_run:
        LOGGER.info("[dry-run] Would dial %s for callback %s", phone_number, entry.get("id"))
        return

    LOGGER.info("Dialling callback %s (%s)", entry.get("id"), phone_number)
    store.update_callback_status(entry["id"], "dialling")
    try:
        await callvupdated.handle_call(phone_number)
    except Exception as exc:
        LOGGER.error("Callback %s failed: %s", entry.get("id"), exc)
        store.update_callback_status(entry["id"], "error", str(exc))
        return
    store.update_callback_status(entry["id"], "completed")
    LOGGER.info("Callback %s completed", entry.get("id"))
    await asyncio.sleep(max(dial_delay, 0.0))


async def run_scheduler(store: ActionStore, interval_idle: float, interval_active: float, batch_limit: int, dry_run: bool, run_once: bool) -> None:
    while True:
        entries = store.fetch_due_callbacks(limit=batch_limit)
        if not entries:
            if run_once:
                LOGGER.info("No due callbacks; exiting (--once)")
                return
            await asyncio.sleep(interval_idle)
            continue

        LOGGER.info("Processing %d due callbacks", len(entries))
        for entry in entries:
            await _process_entry(store, entry, dry_run=dry_run, dial_delay=callvupdated.RATE_LIMIT_DELAY)
        if run_once:
            return
        await asyncio.sleep(interval_active)


def configure_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def main(argv: list[str] | None = None) -> int:
    _ensure_dotenv()
    parser = argparse.ArgumentParser(description="Process scheduled callbacks emitted by callvupdated tool actions.")
    parser.add_argument("--interval", type=float, default=DEFAULT_IDLE_SECONDS, help="Polling interval in seconds when idle (default from CALLBACK_POLL_SECONDS or 60)")
    parser.add_argument("--active-delay", type=float, default=DEFAULT_ACTIVE_DELAY, help="Delay between batches when callbacks were processed (default: 5)")
    parser.add_argument("--batch-limit", type=int, default=DEFAULT_BATCH_LIMIT, help="Maximum callbacks to process per poll (default: 3)")
    parser.add_argument("--dry-run", action="store_true", help="Log actions without dialling")
    parser.add_argument("--once", action="store_true", help="Process available callbacks once and exit")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging")
    args = parser.parse_args(argv)

    configure_logging(args.verbose)

    store = callvupdated.ACTION_STORE
    LOGGER.info("Callback runner started (idle=%ss, active=%ss, batch=%s, dry_run=%s)", args.interval, args.active_delay, args.batch_limit, args.dry_run)
    try:
        asyncio.run(run_scheduler(store, interval_idle=args.interval, interval_active=args.active_delay, batch_limit=args.batch_limit, dry_run=args.dry_run, run_once=args.once))
    except KeyboardInterrupt:
        LOGGER.info("Callback runner stopped by user")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
