import csv
import requests
import time
import logging
import os
import re
import asyncio
import websockets
from typing import Optional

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
MAX_CONCURRENT_CALLS = 10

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

def load_numbers(csv_file: str) -> list[dict]:
    numbers = []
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
            row['formatted'] = goldfish
            row['status'] = row.get('status', 'pending')
            row['retries'] = int(row.get('retries', '0'))
            if row['status'] in ('pending', '') or row['status'].startswith('error'):
                numbers.append(row)
    return numbers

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
        resp = requests.post(API_URL, headers=HEADERS, json=payload, timeout=10)
        resp.raise_for_status()
        data = resp.json()
        logging.info("API response for %s → %s", phone_number, data)
        return data
    except requests.HTTPError as exc:
        logging.error("HTTPError for %s → status %s – body: %s", phone_number, exc.response.status_code, exc.response.text)
    except (requests.RequestException, ValueError) as exc:
        logging.error("Request/JSON error for %s: %s", phone_number, exc)
    return None

# --- WebSocket -------------------------------------------------------------

async def listen_call_events(ws_url: str, attempt: int) -> None:
    connect_variants = [
        {"extra_headers": {"Authorization": f"Bearer {VAPI_API_KEY}"}},
        {"headers": {"Authorization": f"Bearer {VAPI_API_KEY}"}},
        {},
    ]
    for variant in connect_variants:
        try:
            async with websockets.connect(ws_url, **variant) as ws:
                logging.info("📡 Connected to WS %s using %s", ws_url, variant)
                async for msg in ws:
                    logging.info("📞 %s", msg)
            return
        except Exception as exc:
            # If it looks like a 400 error, raise to outer scope for retry
            if (
                hasattr(exc, "status_code")
                and getattr(exc, "status_code") == 400
            ) or "status code = 400" in str(exc) or "HTTP 400" in str(exc):
                logging.info("WebSocket connection 400 error – will back-off and retry")
                raise
            else:
                logging.error("WebSocket error (%s): %s", variant, exc)
                raise

async def handle_call(phone_number: str) -> None:
    result = await asyncio.to_thread(call_vapi, phone_number)
    if not result:
        return
    listen_url = (result.get("monitor") or {}).get("listenUrl")
    call_id = result.get("id")
    if not listen_url or not call_id:
        logging.warning("Missing listenUrl or call ID for %s", phone_number)
        return
    max_attempts = 8
    backoff = 1
    for attempt in range(max_attempts):
        if attempt:
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 12)
        try:
            await listen_call_events(listen_url, attempt)
            return
        except Exception as exc:
            # Retry for HTTP 400 errors, log & exit for others
            if (
                hasattr(exc, "status_code")
                and getattr(exc, "status_code") == 400
            ) or "status code = 400" in str(exc) or "HTTP 400" in str(exc):
                logging.info("Call %s not ready (400). Retrying (%d/%d)...", call_id, attempt + 1, max_attempts)
                continue
            logging.error("WebSocket fatal: %s", exc)
            return
    logging.error("Gave up connecting to call %s after %s attempts", call_id, max_attempts)

# --- Main ------------------------------------------------------------------

async def run_all(numbers: list[dict]) -> None:
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_CALLS)

    async def limited_call(row):
        number = row['formatted']
        retry_limit = 3
        row['start_time'] = time.strftime("%Y-%m-%d %H:%M:%S")
        start = time.time()

        for attempt in range(retry_limit):
            row['retries'] = attempt + 1
            async with semaphore:
                try:
                    await handle_call(number)
                    row['status'] = 'called ✅'
                    row['duration'] = f"{time.time() - start:.1f} sec"
                    break
                except Exception as e:
                    row['status'] = f'error ❌: {e}'
                    row['duration'] = f"{time.time() - start:.1f} sec"
                    if attempt < retry_limit - 1:
                        logging.info("Retrying %s (%d/%d)...", number, attempt + 1, retry_limit)
                        await asyncio.sleep(1.5)
                        continue
                    break

    await asyncio.gather(*(limited_call(row) for row in numbers))

    # Write results
    with open('outbound_results.csv', 'w', newline='', encoding='utf-8') as out:
        fieldnames = list(numbers[0].keys())
        writer = csv.DictWriter(out, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(numbers)

def main() -> None:
    all_numbers = load_numbers(CSV_FILE)
    total = len(all_numbers)
    logging.info("📞 Loaded %d numbers from CSV", total)

    logging.info("🚀 Launching up to %d concurrent calls", MAX_CONCURRENT_CALLS)
    asyncio.run(run_all(all_numbers))

if __name__ == "__main__":
    main()
