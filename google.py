import os
import csv
import re
import threading
import logging
import signal
import asyncio
import itertools  
from datetime import datetime, timedelta
from typing import Optional, List, Dict
import httpx
import openpyxl
from flask import Flask, request, jsonify
from dotenv import load_dotenv

# ---------------------------------------------------------------------------
#  Environment & logging
# ---------------------------------------------------------------------------
load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
#  Configuration object
# ---------------------------------------------------------------------------
class Settings:
    def __init__(self):
        self.VAPI_API_KEY = os.getenv("VAPI_API_KEY")
        self.VAPI_API_BASE_URL = os.getenv("VAPI_API_BASE_URL", "https://api.vapi.ai/call/phone")

        self.ASSISTANT_ID = os.getenv("ASSISTANT_ID")
        self.INBOUND_ASSISTANT_ID = os.getenv("INBOUND_ASSISTANT_ID") or self.ASSISTANT_ID

        self.CSV_FILE = os.getenv("CSV_FILE", "outbound.csv")
        self.MAX_CONCURRENT_CALLS = int(os.getenv("MAX_CONCURRENT_CALLS", "2"))

        # Phone‑number IDs (UUID) validation
        raw_ids = os.getenv("PHONE_NUMBER_IDS", os.getenv("PHONE_NUMBER_ID", ""))
        cand = [i.strip() for i in raw_ids.split(",") if i.strip()]
        self.PHONE_NUMBER_IDS = [i for i in cand if re.fullmatch(r"[0-9a-fA-F\-]{36}", i)]
        dropped = set(cand) - set(self.PHONE_NUMBER_IDS)
        for bad in dropped:
            logger.warning("Dropping invalid PHONE_NUMBER_ID: '%s'", bad)
        if not self.PHONE_NUMBER_IDS:
            logger.error("No valid PHONE_NUMBER_IDS supplied – aborting.")
            raise SystemExit(1)
        logger.info("Using phone number IDs: %s", self.PHONE_NUMBER_IDS)

        # Call window
        self.OUTBOUND_START_HOUR = int(os.getenv("OUTBOUND_START_HOUR", "9"))
        self.OUTBOUND_END_HOUR = int(os.getenv("OUTBOUND_END_HOUR", "17"))
        self.SKIP_CALL_WINDOW = os.getenv("SKIP_CALL_WINDOW", "false").lower() in ("1", "true", "yes")

        # Excel output
        self.EXCEL_FILE = os.getenv("EXCEL_FILE", "calloutcomes.xlsx")

settings = Settings()

# ---------------------------------------------------------------------------
#  VAPI endpoints & constants
# ---------------------------------------------------------------------------
API_URL = settings.VAPI_API_BASE_URL
HEADERS = {"Authorization": f"Bearer {settings.VAPI_API_KEY}", "Content-Type": "application/json"}
HANGUP_URL = lambda cid: f"{API_URL}/{cid}/hangup"
TRANSCRIPT_URL = lambda cid: f"{API_URL}/{cid}/transcript"

# ---------------------------------------------------------------------------
#  Excel helper
# ---------------------------------------------------------------------------
EXCEL_HEADERS = [
    "Timestamp",
    "Call ID",
    "Phone Number",
    "Status",
    "Retries",
    "Transcript",
    "Outcome",
    "Next Action",
    "Interested"
]

try:
    if os.path.isfile(settings.EXCEL_FILE):
        wb = openpyxl.load_workbook(settings.EXCEL_FILE)
        ws = wb.active
        # Optionally, ensure the header row is consistent (first time only)
        if ws.max_row == 0:
            ws.append(EXCEL_HEADERS)
        elif [cell.value for cell in ws[1]] != EXCEL_HEADERS:
            logger.warning('Excel header mismatch! Existing headers: %s', ws[1])
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(EXCEL_HEADERS)
    logger.info("Excel integration enabled → %s", settings.EXCEL_FILE)
except Exception as e:
    logger.error("Excel init failed: %s", e)
    wb = ws = None

def append_to_excel(call_id: str, number: str, status: str, retries: int, transcript: str, outcome: str = "", next_action: str = "", interested: str = ""):
    if not ws:
        return
    try:
        ws.append([
            datetime.utcnow().isoformat(),
            call_id,
            number,
            status,
            retries,
            transcript,
            outcome,
            next_action,
            interested
        ])
        wb.save(settings.EXCEL_FILE)
    except Exception as exc:
        logger.error("Excel append failed: %s", exc)

# ---------------------------------------------------------------------------
#  Flask & runtime globals
# ---------------------------------------------------------------------------
app = Flask(__name__)
stop_outbound = threading.Event()
active_call_ids: set[str] = set()
active_lock = threading.Lock()

numbers: List[Dict] = []
sem = asyncio.Semaphore(settings.MAX_CONCURRENT_CALLS)

# ---------------------------------------------------------------------------
#  Utility – phone reformatting
# ---------------------------------------------------------------------------
def to_goldfish(number: str) -> Optional[str]:
    n = number.strip()
    if n.startswith("00353"):
        return n
    if n.startswith("+353"):
        return "00353" + n[4:]
    digits = re.sub(r"\D", "", n)
    if digits.startswith("353") and len(digits) in (11, 12):
        return "00" + digits
    if digits.startswith("0"):
        return "00353" + digits[1:]
    return None

def is_valid_goldfish(number: str) -> bool:
    return bool(re.fullmatch(r"00353\d{7,9}", number))

# ---------------------------------------------------------------------------
#  Load CSV
# ---------------------------------------------------------------------------
def load_numbers(path: str) -> List[Dict]:
    out: List[Dict] = []
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                gf = to_goldfish(row.get("phone", ""))
                if not gf or not is_valid_goldfish(gf):
                    logger.warning("Skipping invalid phone: %s", row.get("phone", ""))
                    continue
                row.update(
                    formatted=gf,
                    status="pending",
                    retries=0,
                    call_id="",
                    transcript="",
                    # These are to be passed to Excel, you can fill with real values later if you wish
                    outcome="",
                    next_action="",
                    interested=""
                )
                out.append(row)
    except Exception as exc:
        logger.error("Failed to load numbers: %s", exc)
    return out

# ---------------------------------------------------------------------------
#  Outbound call coroutine
# ---------------------------------------------------------------------------
async def call_and_queue(client: httpx.AsyncClient, assistant_id: str, phone_number_id: str, to_num: str, row: Dict):
    async with sem:
        if stop_outbound.is_set():
            row["status"] = "skipped"
            append_to_excel("", to_num, "skipped", row["retries"], "",
                            row.get("outcome", ""), row.get("next_action", ""), row.get("interested", ""))
            return

        # Honor call window if not skipped
        if not settings.SKIP_CALL_WINDOW:
            now = datetime.now()
            if not (settings.OUTBOUND_START_HOUR <= now.hour < settings.OUTBOUND_END_HOUR):
                target = now.replace(hour=settings.OUTBOUND_START_HOUR, minute=0, second=0, microsecond=0)
                if now.hour >= settings.OUTBOUND_END_HOUR:
                    target += timedelta(days=1)
                await asyncio.sleep((target - now).total_seconds())

        payload = {
            "assistantId": assistant_id,
            "phoneNumberId": phone_number_id,
            "customer": {"number": to_num, "numberE164CheckEnabled": False},
        }

        for attempt in range(1, 4):
            try:
                logger.info("Call %s → %s (attempt %d)", phone_number_id, to_num, attempt)
                resp = await client.post(API_URL, headers=HEADERS, json=payload)
                resp.raise_for_status()
                cid = resp.json().get("id")
                with active_lock:
                    active_call_ids.add(cid)
                row.update(call_id=cid, status="queued")
                append_to_excel(cid, to_num, "queued", row["retries"], "",
                                row.get("outcome", ""), row.get("next_action", ""), row.get("interested", ""))
                return
            except httpx.HTTPStatusError as err:
                code = err.response.status_code
                logger.error("VAPI %d for %s: %s", code, to_num, err.response.text)
                if code in (400, 403):
                    row["status"] = "failed"
                    append_to_excel("", to_num, "failed", row["retries"], "",
                                    row.get("outcome", ""), row.get("next_action", ""), row.get("interested", ""))
                    return
                row["retries"] += 1
                await asyncio.sleep(2 ** attempt)
        # exhausted retries
        row["status"] = "failed"
        append_to_excel("", to_num, "failed", row["retries"], "",
                        row.get("outcome", ""), row.get("next_action", ""), row.get("interested", ""))

# ---------------------------------------------------------------------------
#  Batch runner
# ---------------------------------------------------------------------------
async def run_outbound():
    global numbers
    numbers = load_numbers(settings.CSV_FILE)
    logger.info("Loaded %d numbers", len(numbers))
    if not numbers:
        logger.error("Nothing to dial – exiting.")
        return

    # initial delay until window opens (if applicable)
    if not settings.SKIP_CALL_WINDOW:
        now = datetime.now()
        if not (settings.OUTBOUND_START_HOUR <= now.hour < settings.OUTBOUND_END_HOUR):
            # If before window, wait until start
            if now.hour < settings.OUTBOUND_START_HOUR:
                first_slot = now.replace(hour=settings.OUTBOUND_START_HOUR, minute=0, second=0, microsecond=0)
            else:
                # After window, wait till next day's opening
                first_slot = now.replace(hour=settings.OUTBOUND_START_HOUR, minute=0, second=0, microsecond=0) + timedelta(days=1)
            logger.info("Waiting for call window to open at %s", first_slot)
            await asyncio.sleep((first_slot - now).total_seconds())

    async with httpx.AsyncClient(timeout=30) as client:
        phone_numbers_cycle = itertools.cycle(settings.PHONE_NUMBER_IDS)
        tasks = []
        for row in numbers:
            if stop_outbound.is_set():
                logger.info("Outbound stop event set. Exiting batch.")
                break
            to_num = row.get("formatted")
            phone_number_id = next(phone_numbers_cycle)
            tasks.append(call_and_queue(
                client,
                settings.ASSISTANT_ID,
                phone_number_id,
                to_num,
                row
            ))
        logger.info("Dispatching %d outbound tasks.", len(tasks))
        await asyncio.gather(*tasks)
    logger.info("Outbound calling batch complete.")

# ---------------------------------------------------------------------------
#  Flask endpoints for external controls
# ---------------------------------------------------------------------------
@app.route("/stop", methods=["POST"])
def stop_calls():
    stop_outbound.set()
    return jsonify({"status": "stopping"})

@app.route("/status", methods=["GET"])
def status():
    active = list(active_call_ids)
    return jsonify({"active_calls": active, "outbound_stopped": stop_outbound.is_set()})

@app.route("/health", methods=["GET"])
def health():
    return "OK", 200

# ---------------------------------------------------------------------------
#  Shutdown handling
# ---------------------------------------------------------------------------
def handle_sigterm(*_):
    logger.warning("Received shutdown signal – stopping calls and exiting.")
    stop_outbound.set()

signal.signal(signal.SIGTERM, handle_sigterm)
signal.signal(signal.SIGINT, handle_sigterm)

# ---------------------------------------------------------------------------
#  Launch functions
# ---------------------------------------------------------------------------
def start_flask():
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 5000)), debug=False, use_reloader=False)

def start_outbound():
    asyncio.run(run_outbound())

if __name__ == "__main__":
    flask_thread = threading.Thread(target=start_flask, daemon=True)
    flask_thread.start()

    # Only start outbound if this process is marked as such
    if os.getenv("OUTBOUND_ROLE", "true").lower() in ("1", "true", "yes"):
        start_outbound()    