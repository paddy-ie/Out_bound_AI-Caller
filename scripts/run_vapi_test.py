from __future__ import annotations

"""
Lightweight, opt-in VAPI test runner.

Usage:
    python scripts/run_vapi_test.py --number 00353XXXXXXXXX
    python scripts/run_vapi_test.py --number +353XXXXXXXXX --mode test --dry-run
"""

import argparse
import json
import os
import sys
import textwrap
from typing import Any, Dict, Optional

try:
    import requests
except Exception as exc:  # pragma: no cover - startup guard
    raise SystemExit(
        f"Unable to import requests ({exc}); install dependencies first."
    ) from exc

# Optional .env loading to stay consistent with the main dialer.
try:
    from dotenv import load_dotenv  # type: ignore

    load_dotenv()
except Exception:
    pass


def _env(name: str, fallback: str = "") -> str:
    return os.getenv(name, fallback).strip()


API_URL = _env("API_URL", "https://api.vapi.ai/call/phone")

# Prod IDs (same as callvupdated.py)
ASSISTANT_ID = _env("ASSISTANT_ID")
PHONE_NUMBER_ID = _env("PHONE_NUMBER_ID")

# Optional test IDs so you can keep test traffic separate in Vapi.
TEST_ASSISTANT_ID = _env("TEST_ASSISTANT_ID")
TEST_PHONE_NUMBER_ID = _env("TEST_PHONE_NUMBER_ID")

HEADERS = {"Authorization": f"Bearer {_env('VAPI_API_KEY')}",
           "Content-Type": "application/json"}


def _require_api_key() -> None:
    token = HEADERS.get("Authorization", "")
    if not token or token.strip().lower() == "bearer":
        raise SystemExit("Missing VAPI_API_KEY in environment.")


def build_payload(
    number: str,
    *,
    mode: str,
    assistant_id: Optional[str],
    phone_number_id: Optional[str],
    tag: Optional[str],
    metadata: Dict[str, Any],
    include_number_metadata: bool,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "assistantId": assistant_id,
        "phoneNumberId": phone_number_id,
        "customer": {"number": number, "numberE164CheckEnabled": True},
    }
    # Metadata is optional; Vapi will ignore unknown keys, but keep it opt-in.
    custom_meta: Dict[str, Any] = {}
    if include_number_metadata:
        custom_meta["customer_number"] = number
        custom_meta["dial_format"] = "e164" if number.startswith("+") else "unknown"
    if tag:
        custom_meta["label"] = tag
        custom_meta["mode"] = mode
    custom_meta.update(metadata)
    if custom_meta:
        payload["metadata"] = custom_meta
    return payload


def require(value: Optional[str], label: str) -> str:
    if value:
        return value
    raise SystemExit(f"Missing required {label}. Set {label} in the environment or pass via CLI.")


def run_call(payload: Dict[str, Any], *, dry_run: bool) -> None:
    pretty = json.dumps(payload, indent=2)
    if dry_run:
        print("Dry-run payload (not sent):")
        print(pretty)
        return

    try:
        resp = requests.post(API_URL, headers=HEADERS, json=payload, timeout=20)
    except Exception as exc:
        raise SystemExit(f"Request failed: {exc}") from exc

    if resp.status_code >= 400:
        body = resp.text
        raise SystemExit(f"HTTP {resp.status_code} from Vapi. Response body:\n{body}")

    try:
        data = resp.json()
    except Exception:
        data = resp.text
    print("Vapi response:")
    print(json.dumps(data, indent=2) if isinstance(data, dict) else data)


def parse_metadata(pairs: Optional[list[str]]) -> Dict[str, Any]:
    if not pairs:
        return {}
    meta: Dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise SystemExit(f"Metadata must be key=value, got: {pair}")
        key, value = pair.split("=", 1)
        meta[key.strip()] = value.strip()
    return meta


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        description="Send a single Vapi call without touching the outbound dialer.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=textwrap.dedent(
            """\
            Modes:
              prod (default) uses ASSISTANT_ID/PHONE_NUMBER_ID
              test uses TEST_ASSISTANT_ID/TEST_PHONE_NUMBER_ID (if set)
            """
        ),
    )
    parser.add_argument("--number", "-n", required=True,
                        help="Customer phone number (e164 or 00-prefixed).")
    parser.add_argument("--mode", choices=["prod", "test"],
                        default="prod", help="Select prod or test credentials.")
    parser.add_argument("--assistant-id",
                        help="Override assistantId (defaults to env).")
    parser.add_argument("--phone-number-id",
                        help="Override phoneNumberId (defaults to env).")
    parser.add_argument(
        "--tag",
        help="Optional label to attach in metadata (kept in Vapi records if supported).",
    )
    parser.add_argument(
        "--meta",
        action="append",
        help="Additional metadata key=value pairs (can be repeated).",
    )
    parser.add_argument(
        "--no-number-metadata",
        action="store_true",
        help="Do not attach customer_number/dial_format metadata.",
    )
    parser.add_argument("--dry-run", action="store_true",
                        help="Print payload without sending the request.")

    args = parser.parse_args(argv)

    # Choose which IDs to use
    if args.mode == "test":
        assistant_id = args.assistant_id or TEST_ASSISTANT_ID
        phone_number_id = args.phone_number_id or TEST_PHONE_NUMBER_ID
    else:
        assistant_id = args.assistant_id or ASSISTANT_ID
        phone_number_id = args.phone_number_id or PHONE_NUMBER_ID

    _require_api_key()
    payload = build_payload(
        args.number,
        mode=args.mode,
        assistant_id=require(assistant_id, "assistant id"),
        phone_number_id=require(phone_number_id, "phone number id"),
        tag=args.tag,
        metadata=parse_metadata(args.meta),
        include_number_metadata=not args.no_number_metadata,
    )
    run_call(payload, dry_run=args.dry_run)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Cancelled by user.")
