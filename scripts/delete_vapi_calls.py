from __future__ import annotations

"""
Best-effort Vapi cleanup: delete calls/logs from Vapi by call_id.

Dry-run by default; requires --confirm to send DELETE requests.

Sources for call_ids:
  - --call-id CALL_ID (repeatable)
  - --from-feedback (default: events/call_feedback.csv)
"""

import argparse
import csv
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

try:
    import requests
except Exception as exc:  # pragma: no cover - startup guard
    raise SystemExit(f"Unable to import requests ({exc}); install dependencies first.") from exc

# Optional .env loading for consistency.
try:
    from dotenv import load_dotenv  # type: ignore

    load_dotenv()
except Exception:
    pass

VAPI_API_KEY = os.getenv("VAPI_API_KEY", "").strip()
CALL_STATUS_URL = os.getenv("CALL_STATUS_URL", "https://api.vapi.ai/call").rstrip("/")
DEFAULT_FEEDBACK = Path(os.getenv("CALL_FEEDBACK_FILE", "events/call_feedback.csv"))

HEADERS = {"Authorization": f"Bearer {VAPI_API_KEY}"}
SESSION = requests.Session()


def require_api_key() -> None:
    token = HEADERS.get("Authorization", "")
    if not token or token.lower() == "bearer":
        raise SystemExit("Missing VAPI_API_KEY; set it in the environment/.env.")


def load_call_ids_from_feedback(path: Path) -> Set[str]:
    if not path.exists():
        return set()
    call_ids: Set[str] = set()
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            cid = (row.get("call_id") or "").strip()
            if cid:
                call_ids.add(cid)
    return call_ids


def request_with_retries(method: str, url: str, *, retries: int, sleep: float) -> Tuple[Optional[requests.Response], Optional[str]]:
    last_resp: Optional[requests.Response] = None
    for attempt in range(1, retries + 1):
        try:
            resp = SESSION.request(method, url, headers=HEADERS, timeout=20)
            last_resp = resp
            if resp.status_code == 429:
                time.sleep(sleep * attempt)
                continue
            return resp, None
        except Exception as exc:
            last_error = str(exc)
            time.sleep(sleep * attempt)
            continue
    error_msg = f"HTTP {last_resp.status_code}" if last_resp else last_error
    return last_resp, error_msg


def delete_call(call_id: str, *, retries: int, sleep: float) -> Tuple[Optional[requests.Response], Optional[str]]:
    url = f"{CALL_STATUS_URL}/{call_id}"
    return request_with_retries("DELETE", url, retries=retries, sleep=sleep)


def fetch_call(call_id: str, *, retries: int, sleep: float) -> Dict[str, Optional[str]]:
    url = f"{CALL_STATUS_URL}/{call_id}"
    resp, err = request_with_retries("GET", url, retries=retries, sleep=sleep)
    info: Dict[str, Optional[str]] = {"call_id": call_id,
                                      "status": None, "created_at": None}
    if err:
        info["error"] = err
        return info
    if resp is None:
        info["error"] = "no response"
        return info
    if resp.status_code >= 400:
        info["error"] = f"HTTP {resp.status_code}"
        return info
    try:
        data = resp.json()
        info["status"] = str(data.get("status") or "")
        info["created_at"] = str(data.get("createdAt") or "")
    except Exception:
        info["error"] = "Unable to parse JSON"
    return info


def main(argv: List[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Delete Vapi calls/logs by call_id (dry-run by default).")
    parser.add_argument("--call-id", action="append",
                        help="Call ID to delete (repeatable).")
    parser.add_argument("--from-feedback", action="store_true",
                        help="Also pull call_ids from events/call_feedback.csv (or env CALL_FEEDBACK_FILE).")
    parser.add_argument("--feedback-file", type=Path,
                        default=DEFAULT_FEEDBACK, help="Override feedback CSV path.")
    parser.add_argument("--confirm", action="store_true",
                        help="Actually send DELETE requests. Without this, only prints what would happen.")
    parser.add_argument("--show-status", action="store_true",
                        help="Fetch and display call status before deleting.")
    parser.add_argument("--verify-after", action="store_true",
                        help="After deletion, re-fetch each call to confirm it is gone (expects 404).")
    parser.add_argument("--retries", type=int, default=6,
                        help="Retries per request (handles 429).")
    parser.add_argument("--sleep", type=float, default=1.5,
                        help="Base sleep seconds between retries and calls.")

    args = parser.parse_args(argv)
    require_api_key()

    targets: Set[str] = set()
    if args.call_id:
        targets.update(cid.strip() for cid in args.call_id if cid and cid.strip())
    if args.from_feedback:
        targets.update(load_call_ids_from_feedback(args.feedback_file))

    if not targets:
        raise SystemExit("No call_ids provided. Use --call-id or --from-feedback.")

    print(f"Prepared to delete {len(targets)} call(s) from Vapi.")
    for cid in list(targets)[:10]:
        print(f"  - {cid}")
    if len(targets) > 10:
        print(f"  ...and {len(targets) - 10} more")

    if not args.confirm:
        print("\nDry-run only. Re-run with --confirm to delete.")
        return

    errors = 0
    if args.show_status:
        print("\nFetching call statuses before deletion...")
        for cid in sorted(targets):
            info = fetch_call(cid, retries=args.retries, sleep=args.sleep)
            status = info.get("status") or "?"
            created = info.get("created_at") or "-"
            err = info.get("error")
            if err:
                print(f"[INFO] {cid}: error={err}")
            else:
                print(f"[INFO] {cid}: status={status} created={created}")

    print("\nDeleting...")
    for cid in sorted(targets):
        try:
            resp, err = delete_call(cid, retries=args.retries, sleep=args.sleep)
            if err or resp is None:
                errors += 1
                print(f"[FAIL] {cid}: {err or 'no response'}")
                continue
            if resp.status_code >= 400:
                errors += 1
                print(f"[FAIL] {cid}: HTTP {resp.status_code} {resp.text}")
            else:
                print(f"[OK]   {cid}: HTTP {resp.status_code}")
            time.sleep(args.sleep)
        except Exception as exc:
            errors += 1
            print(f"[ERR]  {cid}: {exc}")

    if args.verify_after:
        print("\nVerifying deletion (expecting 404)...")
        for cid in sorted(targets):
            info = fetch_call(cid, retries=args.retries, sleep=args.sleep)
            err = info.get("error")
            if err == "HTTP 404":
                print(f"[OK]   {cid}: missing (404)")
            elif err:
                print(f"[WARN] {cid}: still reachable? error={err}")
            else:
                status = info.get("status") or "?"
                created = info.get("created_at") or "-"
                print(f"[WARN] {cid}: still present (status={status} created={created})")

    if errors:
        print(f"\nCompleted with {errors} error(s).")
    else:
        print("\nCompleted without errors.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Cancelled by user.")
