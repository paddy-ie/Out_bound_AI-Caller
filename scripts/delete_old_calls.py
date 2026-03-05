#!/usr/bin/env python3
"""
Utility to delete Vapi call records older than a cutoff date.

Default cutoff is the first day of the current month (keeps everything from
that date onward). Run with --dry-run (default) to see how many calls match
before actually deleting. Use --delete to perform the deletions.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
import time
from typing import Any, Dict, Iterable, List, Optional

import requests


def load_api_key() -> Optional[str]:
    """Load Vapi API key from environment or .env without printing secrets."""
    key = os.getenv("VAPI_API_KEY")
    if key:
        return key
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv()
        return os.getenv("VAPI_API_KEY")
    except Exception:
        return None


def isoformat_utc(date: dt.datetime) -> str:
    """Return an ISO8601 string with a trailing Z."""
    if date.tzinfo is None:
        date = date.replace(tzinfo=dt.timezone.utc)
    else:
        date = date.astimezone(dt.timezone.utc)
    return date.isoformat().replace("+00:00", "Z")


def parse_cutoff(text: str) -> dt.datetime:
    """Parse date strings like YYYY-MM-DD into a UTC datetime at midnight."""
    try:
        parsed = dt.datetime.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Invalid date: {text}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed


def extract_calls(payload: Any) -> List[Dict[str, Any]]:
    """Handle the different list response shapes."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "items", "calls", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    return []


def fetch_calls(
    session: requests.Session,
    base_url: str,
    cutoff: dt.datetime,
    limit: int,
    timeout: float,
) -> List[Dict[str, Any]]:
    params = {
        "limit": limit,
        "createdAtLt": isoformat_utc(cutoff),
    }
    resp = session.get(f"{base_url}/call", params=params, timeout=timeout)
    resp.raise_for_status()
    return extract_calls(resp.json())


def delete_call(
    session: requests.Session,
    base_url: str,
    call_id: str,
    timeout: float,
    retries: int,
    backoff: float,
) -> bool:
    for attempt in range(1, retries + 1):
        resp = session.delete(f"{base_url}/call/{call_id}", timeout=timeout)
        if resp.status_code in (200, 202, 204):
            return True
        # Skip obviously bad IDs instead of retrying them forever.
        if resp.status_code == 400:
            return False
        if resp.status_code == 429:
            retry_after = resp.headers.get("Retry-After")
            delay = backoff * attempt
            try:
                if retry_after:
                    delay = float(retry_after)
            except Exception:
                pass
            time.sleep(delay)
            continue
        if attempt == retries:
            resp.raise_for_status()
        time.sleep(backoff * attempt)
    return False


def iter_batches(items: List[Dict[str, Any]], batch_size: int) -> Iterable[List[Dict[str, Any]]]:
    for i in range(0, len(items), batch_size):
        yield items[i : i + batch_size]


def iter_id_batches(ids: List[str], batch_size: int) -> Iterable[List[str]]:
    for i in range(0, len(ids), batch_size):
        yield ids[i : i + batch_size]


def bulk_delete(
    session: requests.Session,
    base_url: str,
    ids: List[str],
    timeout: float,
    retries: int,
    backoff: float,
) -> bool:
    url = f"{base_url}/calls/delete"
    payload = {"ids": ids}
    for attempt in range(1, retries + 1):
        resp = session.delete(url, json=payload, timeout=timeout)
        if resp.status_code in (200, 202, 204):
            return True
        if resp.status_code == 429:
            retry_after = resp.headers.get("Retry-After")
            delay = backoff * attempt
            try:
                if retry_after:
                    delay = float(retry_after)
            except Exception:
                pass
            time.sleep(delay)
            continue
        if attempt == retries:
            resp.raise_for_status()
        time.sleep(backoff * attempt)
    return False


def main() -> int:
    today = dt.datetime.now(dt.timezone.utc)
    first_of_month = dt.datetime(today.year, today.month, 1, tzinfo=dt.timezone.utc)

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--keep-from",
        dest="keep_from",
        type=parse_cutoff,
        default=first_of_month,
        help="Keep calls created on/after this date (YYYY-MM-DD). Default: first day of current month.",
    )
    parser.add_argument(
        "--delete",
        action="store_true",
        help="Perform deletions. Without this flag, only a dry-run is executed.",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=200,
        help="How many calls to delete per batch (used for bulk deletes). Default: 200.",
    )
    parser.add_argument(
        "--fetch-limit",
        type=int,
        default=800,
        help="Max calls to fetch per page when scanning. Lower this if timeouts occur. Default: 800.",
    )
    parser.add_argument(
        "--request-timeout",
        type=float,
        default=45.0,
        help="Per-request timeout in seconds. Default: 45.",
    )
    parser.add_argument(
        "--fetch-retries",
        type=int,
        default=3,
        help="Retries for list calls on failure. Default: 3.",
    )
    parser.add_argument(
        "--delete-retries",
        type=int,
        default=6,
        help="Retries per call delete (handles 429/5xx). Default: 6.",
    )
    parser.add_argument(
        "--retry-backoff",
        type=float,
        default=1.5,
        help="Base seconds to wait between delete retries. Default: 1.5.",
    )
    parser.add_argument(
        "--batch-sleep",
        type=float,
        default=0.5,
        help="Pause between batches to reduce rate limit hits. Default: 0.5s.",
    )
    parser.add_argument(
        "--bulk-delete",
        action="store_true",
        help="Use the bulk delete endpoint (/calls/delete) with lists of IDs per batch.",
    )
    args = parser.parse_args()

    api_key = load_api_key()
    if not api_key:
        print("VAPI_API_KEY is required (set env var or add to .env).", file=sys.stderr)
        return 1

    base_url = os.getenv("VAPI_API_BASE_URL", "https://api.vapi.ai").rstrip("/")

    session = requests.Session()
    session.headers.update(
        {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
    )

    cutoff = args.keep_from
    cutoff_iso = isoformat_utc(cutoff)
    print(f"Cutoff (keeping from): {cutoff_iso}")

    total_deleted = 0
    iteration = 0

    while True:
        iteration += 1
        calls: List[Dict[str, Any]] = []
        fetch_error: Optional[Exception] = None
        for attempt in range(1, args.fetch_retries + 1):
            try:
                calls = fetch_calls(
                    session,
                    base_url,
                    cutoff,
                    limit=args.fetch_limit,
                    timeout=args.request_timeout,
                )
                fetch_error = None
                break
            except Exception as exc:  # network or auth issues
                fetch_error = exc
                if attempt < args.fetch_retries:
                    time.sleep(1.0 * attempt)
        if fetch_error:
            print(f"Error fetching calls after {args.fetch_retries} attempt(s): {fetch_error}", file=sys.stderr)
            return 1

        if not calls:
            if iteration == 1:
                print("No calls found older than cutoff.")
            else:
                print("No more calls to delete.")
            break

        ids = [c.get("id") for c in calls if c.get("id")]
        print(f"Batch {iteration}: found {len(ids)} call(s) older than cutoff.")

        if not args.delete:
            # Dry run: just show first few IDs and exit.
            preview = ", ".join(ids[:5])
            print(f"Dry run: would delete {len(ids)} call(s). Sample IDs: {preview}")
            break

        for group in iter_id_batches(ids, args.batch_size):
            if args.bulk_delete:
                try:
                    if bulk_delete(
                        session,
                        base_url,
                        group,
                        timeout=args.request_timeout,
                        retries=args.delete_retries,
                        backoff=args.retry_backoff,
                    ):
                        total_deleted += len(group)
                except Exception as exc:
                    print(f"Bulk delete failed for batch of {len(group)} IDs: {exc}", file=sys.stderr)
            else:
                for call_id in group:
                    try:
                        if delete_call(
                            session,
                            base_url,
                            call_id,
                            timeout=args.request_timeout,
                            retries=args.delete_retries,
                            backoff=args.retry_backoff,
                        ):
                            total_deleted += 1
                    except Exception as exc:
                        print(f"Failed to delete call {call_id}: {exc}", file=sys.stderr)
            # Pause between batches to reduce rate limiting.
            time.sleep(args.batch_sleep)

        # Continue looping; after each batch the next fetch will surface any remaining
        # older-than-cutoff calls, ensuring we eventually clear all pages.

    if args.delete:
        print(f"Deleted {total_deleted} call(s) older than {cutoff_iso}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
