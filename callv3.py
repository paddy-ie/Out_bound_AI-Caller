import csv
import json
import logging
import os
import re
import time
import asyncio
from typing import Generator, Optional

import requests
from websockets.legacy.client import connect
from dotenv import load_dotenv, find_dotenv


# Load .env if present
_dotenv = find_dotenv()
if _dotenv:
    load_dotenv(_dotenv, override=True)


# Logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


# Config
VAPI_API_KEY = os.environ["VAPI_API_KEY"]
ASSISTANT_ID = os.environ["ASSISTANT_ID"]
PHONE_NUMBER_ID = os.environ["PHONE_NUMBER_ID"]
CSV_FILE = os.getenv("CSV_FILE", "outbound.csv")
API_URL = os.getenv("VAPI_API_BASE_URL", "https://api.vapi.ai/call/phone")
RATE_LIMIT = float(os.getenv("RATE_LIMIT_DELAY", "1.5"))

HEADERS = {
    "Authorization": f"Bearer {VAPI_API_KEY}",
    "Content-Type": "application/json",
}


# Helpers
def to_e164(raw: str) -> Optional[str]:
    s = (raw or "").strip()
    if not s:
        return None
    if s.startswith("+"):
        return s
    if s.startswith("00"):
        return "+" + s[2:]
    digits = re.sub(r"\D", "", s)
    if digits.startswith("353"):
        return "+" + digits
    if digits.startswith("0"):
        return "+353" + digits[1:]
    return None


def is_valid_e164(n: str) -> bool:
    return bool(re.fullmatch(r"\+\d{8,15}", n))


def load_numbers(path: str) -> Generator[str, None, None]:
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            raw = (row.get("phone") or "").strip()
            e = to_e164(raw)
            if not (e and is_valid_e164(e)):
                logging.warning("Skipping invalid phone: %r", raw)
                continue
            yield e


def call_vapi(dest: str) -> Optional[dict]:
    payload = {
        "assistantId": ASSISTANT_ID,
        "phoneNumberId": PHONE_NUMBER_ID,
        "customer": {
            "number": dest,
            "numberE164CheckEnabled": False,
        },
    }
    try:
        logging.debug("POST %s payload=%s", API_URL, json.dumps(payload))
        r = requests.post(API_URL, headers=HEADERS, json=payload, timeout=20)
        r.raise_for_status()
        data = r.json()
        logging.info("Vapi started call: %s", json.dumps(data))
        return data
    except requests.exceptions.HTTPError as http_err:
        resp = getattr(http_err, "response", None)
        req_id = None
        body = None
        if resp is not None:
            req_id = resp.headers.get("x-request-id") or resp.headers.get("X-Request-Id")
            try:
                body = resp.json()
            except Exception:
                body = resp.text
        logging.error(
            "Vapi HTTP %s for %s (request-id=%s) body=%s",
            getattr(resp, "status_code", "?"),
            dest,
            req_id or "n/a",
            body,
        )
    except Exception as e:
        logging.error("Vapi error for %s: %s", dest, e)
    return None


async def listen_events(ws_url: str):
    headers = [("Authorization", f"Bearer {VAPI_API_KEY}")]
    try:
        async with connect(ws_url, extra_headers=headers) as ws:
            logging.info("WS connected")
            async for msg in ws:
                if isinstance(msg, bytes):
                    continue
                logging.info("WS <- %s", msg)
    except Exception as e:
        logging.warning("WS closed: %s", e)


async def handle_one(dest: str):
    res = call_vapi(dest)
    if not res:
        return
    ws = (res.get("monitor") or {}).get("listenUrl")
    if ws:
        await listen_events(ws)


def main():
    nums = list(load_numbers(CSV_FILE))
    logging.info("Loaded %d number(s)", len(nums))
    for n in nums:
        logging.info("Dialling %s …", n)
        asyncio.run(handle_one(n))
        time.sleep(RATE_LIMIT)


if __name__ == "__main__":
    main()
