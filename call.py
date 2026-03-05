import csv
import requests
import time
import logging
import os
import re
import asyncio
import websockets
from typing import Generator, Optional

# --- Configuration ---------------------------------------------------------
def _require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


VAPI_API_KEY: str = _require_env("VAPI_API_KEY")
ASSISTANT_ID: str = _require_env("ASSISTANT_ID")
PHONE_NUMBER_ID: str = _require_env("PHONE_NUMBER_ID")
CSV_FILE: str = os.getenv("CSV_FILE", "outbound.csv")
API_URL: str = "https://api.vapi.ai/call/phone"
RATE_LIMIT_DELAY: float = float(
    os.getenv("RATE_LIMIT_DELAY", "1.5"))  # seconds

# --- Logging setup ---------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

HEADERS = {
    "Authorization": f"Bearer {VAPI_API_KEY}",
    "Content-Type": "application/json",
}

# --- Number utilities ------------------------------------------------------


def to_goldfish(number: str) -> Optional[str]:
    """Convert any Irish phone variant to Goldfish‑friendly 00353XXXXXXXXX."""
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

# --- CSV loader ------------------------------------------------------------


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

# --- Vapi call helpers -----------------------------------------------------


def call_vapi(phone_number: str) -> Optional[dict]:
    payload = {
        "assistantId": ASSISTANT_ID,
        "phoneNumberId": PHONE_NUMBER_ID,
        "customer": {
            "number": phone_number,
            "numberE164CheckEnabled": False,
        },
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

# --- WebSocket -------------------------------------------------------------


async def listen_call_events(ws_url: str) -> None:
    """Stream call events. Compatible with both old (<10.4) and new websockets."""
    auth_hdr = {"Authorization": f"Bearer {VAPI_API_KEY}"}

    try:
        # First try the modern extra_headers param
        try:
            async with websockets.connect(ws_url, extra_headers=auth_hdr) as ws:
                logging.info("📡 Connected to WS %s", ws_url)
                async for msg in ws:
                    logging.info("📞 %s", msg)
        except TypeError:
            # Fallback for older websockets that take `headers=`
            async with websockets.connect(ws_url, headers=auth_hdr) as ws:
                logging.info("📡 Connected to WS (fallback) %s", ws_url)
                async for msg in ws:
                    logging.info("📞 %s", msg)
    except Exception as exc:
        logging.error("WebSocket error: %s", exc)


async def handle_call(phone_number: str) -> None:
    result = call_vapi(phone_number)
    if not result:
        return

    listen_url = (result.get("monitor") or {}).get("listenUrl")
    if listen_url:
        await listen_call_events(listen_url)
    else:
        logging.warning("No listenUrl for %s", phone_number)

# --- Main ------------------------------------------------------------------


def main() -> None:
    for number in load_numbers(CSV_FILE):
        logging.info("Dialling %s", number)
        asyncio.run(handle_call(number))
        time.sleep(RATE_LIMIT_DELAY)


if __name__ == "__main__":
    main()
