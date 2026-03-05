"""Send pending email actions recorded by ActionStore.

Usage:
    python email_worker.py [--limit 25] [--dry-run]

Environment variables:
    SMTP_HOST          (required)
    SMTP_PORT          (default: 587)
    SMTP_USERNAME      (optional)
    SMTP_PASSWORD      (optional)
    SMTP_FROM          (required)
    SMTP_FROM_NAME     (optional)
    SMTP_USE_TLS       (default: 1)
    SMTP_USE_SSL       (default: 0; ignored if TLS enabled)
    SMTP_TIMEOUT       (seconds, default: 30)

The script pulls pending email rows from ActionStore (outbound_messages table)
and attempts to send them via SMTP. On success, status becomes 'sent'; on
failure, status is updated to 'error:<reason>'.
"""

from __future__ import annotations

import argparse
import logging
import os
import smtplib
import ssl
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, Optional

try:
    from dotenv import load_dotenv  # type: ignore

    load_dotenv()
except Exception:  # pragma: no cover
    pass

from action_store import ActionStore


DEFAULT_LIMIT = 25


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _build_email(payload: Dict[str, Any], target: str, sender: str, sender_name: Optional[str]) -> EmailMessage:
    subject = (
        payload.get("subject")
        or payload.get("title")
        or payload.get("headline")
        or "Follow-up from CollectFlow"
    )
    body = (
        payload.get("body")
        or payload.get("message")
        or payload.get("text")
        or "Hello,\n\nThank you for speaking with us.\n"
    )

    msg = EmailMessage()
    if sender_name:
        msg["From"] = f"{sender_name} <{sender}>"
    else:
        msg["From"] = sender
    msg["To"] = target
    msg["Subject"] = subject
    if payload.get("reply_to"):
        msg["Reply-To"] = payload["reply_to"]

    msg.set_content(body)
    if payload.get("body_html"):
        msg.add_alternative(payload["body_html"], subtype="html")

    return msg


def send_email_message(message: EmailMessage, config: Dict[str, any]) -> None:
    host = config["host"]
    port = config["port"]
    username = config.get("username")
    password = config.get("password")
    use_tls = config.get("use_tls", True)
    use_ssl = config.get("use_ssl", False) and not use_tls
    timeout = config.get("timeout", 30)

    if use_ssl:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(host, port, timeout=timeout, context=context) as smtp:
            if username and password:
                smtp.login(username, password)
            smtp.send_message(message)
    else:
        with smtplib.SMTP(host, port, timeout=timeout) as smtp:
            if use_tls:
                smtp.starttls(context=ssl.create_default_context())
            if username and password:
                smtp.login(username, password)
            smtp.send_message(message)


def run(limit: int, dry_run: bool = False) -> int:
    smtp_host = os.getenv("SMTP_HOST")
    smtp_from = os.getenv("SMTP_FROM")
    if not smtp_host or not smtp_from:
        logging.error("SMTP_HOST and SMTP_FROM must be set in the environment")
        return 1

    smtp_config = {
        "host": smtp_host,
        "port": int(os.getenv("SMTP_PORT", "587")),
        "username": os.getenv("SMTP_USERNAME"),
        "password": os.getenv("SMTP_PASSWORD"),
        "use_tls": _env_bool("SMTP_USE_TLS", True),
        "use_ssl": _env_bool("SMTP_USE_SSL", False),
        "timeout": int(os.getenv("SMTP_TIMEOUT", "30")),
    }
    smtp_from_name = os.getenv("SMTP_FROM_NAME")

    store = ActionStore(Path("events") / "actions")
    messages = store.fetch_pending_messages(channel="email", limit=limit)
    if not messages:
        logging.info("No pending email messages found.")
        return 0

    logging.info("Processing %d pending email messages", len(messages))

    successes = 0
    for row in messages:
        message_id = row["id"]
        target = row["target"]
        payload = row.get("payload") or {}

        if not target:
            logging.warning("Skipping %s: missing target address", message_id)
            store.update_message_status(message_id, "error:missing_target")
            continue

        try:
            email_message = _build_email(payload, target, smtp_from, smtp_from_name)
            if dry_run:
                logging.info("DRY RUN: would send email to %s (message_id=%s)", target, message_id)
                store.update_message_status(message_id, "skipped:draft", {"dry_run": True})
                continue

            send_email_message(email_message, smtp_config)
            sent_at = datetime.utcnow().replace(tzinfo=timezone.utc).isoformat()
            store.update_message_status(message_id, "sent", {"sent_at": sent_at})
            logging.info("Sent email to %s (message_id=%s)", target, message_id)
            successes += 1
        except Exception as exc:
            logging.exception("Failed to send email to %s (message_id=%s)", target, message_id)
            store.update_message_status(
                message_id,
                f"error:{exc.__class__.__name__}",
                {
                    "error": str(exc),
                    "failed_at": datetime.utcnow().replace(tzinfo=timezone.utc).isoformat(),
                },
            )

    return 0 if successes else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Send pending email actions captured in ActionStore.")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="Maximum emails to process per run")
    parser.add_argument("--dry-run", action="store_true", help="Log actions without sending email")
    parser.add_argument("--log-level", default=os.getenv("LOG_LEVEL", "INFO"))
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, str(args.log_level).upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    exit_code = run(limit=args.limit, dry_run=args.dry_run)
    raise SystemExit(exit_code)


if __name__ == "__main__":
    main()
