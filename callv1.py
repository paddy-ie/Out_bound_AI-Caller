import csv
import json
import requests
import time
import logging
import os
import re
import asyncio
import sys
from websockets.legacy.client import connect            # legacy helper
import websockets                                        # only for __version__
from dotenv import load_dotenv, find_dotenv
from typing import Generator, Optional, Union

# ── Load .env ────────────────────────────────────────────────────────────────
dotenv_path = find_dotenv()
if dotenv_path:
    load_dotenv(dotenv_path, override=True)

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

# ── Logging setup ────────────────────────────────────────────────────────────
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# ── Configuration ────────────────────────────────────────────────────────────
VAPI_API_KEY: str = os.getenv("VAPI_API_KEY", "")
ASSISTANT_ID: str = os.getenv("ASSISTANT_ID", "")
PHONE_NUMBER_ID: str = os.getenv("PHONE_NUMBER_ID", "")
CSV_FILE: str = os.getenv("CSV_FILE", "outbound.csv")
API_URL: str = "https://api.vapi.ai/call/phone"
RATE_LIMIT_DELAY: float = float(
    os.getenv("RATE_LIMIT_DELAY", "1.5"))  # seconds

HEADERS = {
    "Authorization": f"Bearer {VAPI_API_KEY}",
    "Content-Type": "application/json",
}

# ── Number utilities ─────────────────────────────────────────────────────────


def to_goldfish(number: str) -> Optional[str]:
    """Convert Irish phone variant to 00353XXXXXXXXX (Goldfish format)."""
    number = number.strip()
    if number.startswith("00353"):
        return number
    if number.startswith("+353"):
        return "00353" + number[4:]
    digits = re.sub(r"\D", "", number)
    if digits.startswith("353") and len(digits) in (11, 12):
        return "00" + digits
    if digits.startswith("0"):
        return "00353" + digits[1:]
    return None


def is_valid_goldfish(number: str) -> bool:
    return bool(re.fullmatch(r"00353\d{7,9}", number))

# ── CSV loader ───────────────────────────────────────────────────────────────


def load_numbers(csv_file: str) -> Generator[str, None, None]:
    with open(csv_file, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            raw = (row.get("phone") or "").strip()
            if not raw:
                logging.warning("Skipping blank phone field → %s", row)
                continue
            goldfish = to_goldfish(raw)
            if not goldfish or not is_valid_goldfish(goldfish):
                logging.warning("Skipping invalid Irish number: %s", raw)
                continue
            yield goldfish

# ── VAPI call helper ─────────────────────────────────────────────────────────


def call_vapi(phone_number: str) -> Optional[dict]:
    payload = {
        "assistantId": ASSISTANT_ID,
        "phoneNumberId": PHONE_NUMBER_ID,
        "customer": {"number": phone_number, "numberE164CheckEnabled": False},
    }
    try:
        resp = requests.post(API_URL, headers=HEADERS,
                             json=payload, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        logging.info("API response for %s → %s", phone_number, data)
        return data
    except requests.HTTPError as exc:
        logging.error("HTTPError for %s → status %s – body: %s",
                      phone_number, exc.response.status_code, exc.response.text)
    except (requests.RequestException, ValueError) as exc:
        logging.error("Request/JSON error for %s: %s", phone_number, exc)
    return None

# ── WebSocket listener ───────────────────────────────────────────────────────


async def listen_call_events(ws_url: str) -> None:
    logging.debug("Connecting with websockets %s on Python %s",
                  websockets.__version__, sys.version.split()[0])
    auth_hdr = [("Authorization", f"Bearer {VAPI_API_KEY}")]
    try:
        async with connect(ws_url, extra_headers=auth_hdr) as ws:
            logging.info("📡 Connected to %s", ws_url)
            async for msg in ws:
                handle_ws_message(msg)
    except Exception as exc:
        logging.error("WebSocket error: %s", exc)


def handle_ws_message(msg: Union[str, bytes]) -> None:
    """Display JSON/text events; skip opus/pcm binary frames."""
    if isinstance(msg, bytes):
        logging.debug("🔉 binary frame (%d bytes)", len(msg))
        return
    try:
        data = json.loads(msg)
        evt = data.get("type") or data.get("event") or "event"
        logging.info("📞 %-12s %s", evt,
                     json.dumps(data, separators=(",", ":")))
    except json.JSONDecodeError:
        logging.info("📞 %s", msg)


async def handle_call(phone_number: str) -> None:
    result = call_vapi(phone_number)
    if not result:
        return
    listen_url = (result.get("monitor") or {}).get("listenUrl")
    if listen_url:
        await listen_call_events(listen_url)
    else:
        logging.warning("No listenUrl for %s", phone_number)

# ── Main ─────────────────────────────────────────────────────────────────────


def main() -> None:
    for number in load_numbers(CSV_FILE):
        logging.info("Dialling %s", number)
        asyncio.run(handle_call(number))
        time.sleep(RATE_LIMIT_DELAY)


if __name__ == "__main__":
    main()
