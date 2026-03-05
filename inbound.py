import csv
import asyncio
import httpx
import logging
import os
import re
import itertools
import threading
import signal
import time
from datetime import datetime, timedelta
from typing import Optional, List, Dict
from flask import Flask, request, jsonify
from threading import Thread
from dotenv import load_dotenv

# Load environment from .env if present
load_dotenv()

# --- Configuration ---------------------------------------------------------
class Settings:
    def __init__(self): 
        self.VAPI_API_KEY = os.getenv("VAPI_API_KEY", "").strip()
        self.ASSISTANT_ID = os.getenv("ASSISTANT_ID", "").strip()
        self.INBOUND_ASSISTANT_ID = os.getenv("INBOUND_ASSISTANT_ID") or self.ASSISTANT_ID
        self.ASSISTANT_SYSTEM_PROMPT = os.getenv("ASSISTANT_SYSTEM_PROMPT", "").strip()
        self.ASSISTANT_SYSTEM_PROMPT_FILE = os.getenv("ASSISTANT_SYSTEM_PROMPT_FILE", "").strip()
        phone_ids = os.getenv("PHONE_NUMBER_IDS",
                             os.getenv("PHONE_NUMBER_ID", ""))
        self.PHONE_NUMBER_IDS = [pid.strip() for pid in phone_ids.split(',') if pid.strip()]
        self.CSV_FILE = os.getenv("CSV_FILE", "outbound.csv")
        # Progress/resume
        self.OUTBOUND_PROGRESS_FILE = os.getenv("OUTBOUND_PROGRESS_FILE", "outbound_progress.txt")
        self.OUTBOUND_PROGRESS_MODE = os.getenv("OUTBOUND_PROGRESS_MODE", "on_queue").lower()
        # If true, failed numbers are NOT marked as done, so they will be retried on next runs
        self.OUTBOUND_RETRY_ONLY_FAILED = os.getenv("OUTBOUND_RETRY_ONLY_FAILED", "false").lower() in ("1", "true", "yes")
        try:
            self.MAX_CONCURRENT_CALLS = int(os.getenv("MAX_CONCURRENT_CALLS", "2"))
        except ValueError:
            self.MAX_CONCURRENT_CALLS = 2
        # Calling window settings (24h)
        self.OUTBOUND_START_HOUR = int(os.getenv("OUTBOUND_START_HOUR", "9"))  # business hours start
        self.OUTBOUND_END_HOUR = int(os.getenv("OUTBOUND_END_HOUR", "17"))  # business hours end 17:00
        # Bypass window enforcement (for testing)
        self.SKIP_CALL_WINDOW = os.getenv("SKIP_CALL_WINDOW", "false").lower() in ("1", "true", "yes")
        # Webhook to receive call transcripts/feedback
        self.FEEDBACK_WEBHOOK_URL = os.getenv("FEEDBACK_WEBHOOK_URL", "")
        # Status poll controls for outbound monitoring
        try:
            self.STATUS_POLL_INTERVAL = float(os.getenv("STATUS_POLL_INTERVAL", "3.0"))
            self.STATUS_POLL_TIMEOUT = float(os.getenv("STATUS_POLL_TIMEOUT", "300"))
        except ValueError:
            self.STATUS_POLL_INTERVAL = 3.0
            self.STATUS_POLL_TIMEOUT = 300.0

settings = Settings()
missing_env = []
if not settings.VAPI_API_KEY:
    missing_env.append("VAPI_API_KEY")
if not settings.ASSISTANT_ID:
    missing_env.append("ASSISTANT_ID")
if not settings.PHONE_NUMBER_IDS:
    missing_env.append("PHONE_NUMBER_ID or PHONE_NUMBER_IDS")
if missing_env:
    raise RuntimeError(f"Missing required environment variables: {', '.join(missing_env)}")

API_URL = "https://api.vapi.ai/call/phone"
CALL_STATUS_URL = "https://api.vapi.ai/call"
HEADERS = {"Authorization": f"Bearer {settings.VAPI_API_KEY}", "Content-Type": "application/json"}
HANGUP_URL = lambda cid: f"https://api.vapi.ai/call/phone/{cid}/hangup"
TRANSCRIPT_URL = lambda cid: f"https://api.vapi.ai/call/phone/{cid}/transcript"

# --- Logging ---------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger(__name__)

# --- Stop flag & active calls ---------------------------------------------
stop_outbound = threading.Event()
active_call_ids = set()
active_lock = threading.Lock()
# Progress file writes
progress_lock = threading.Lock()

# Async semaphore for concurrency control
sem = asyncio.Semaphore(settings.MAX_CONCURRENT_CALLS)

# Global store for outbound rows
numbers: List[Dict] = []


def _is_system_prompt_schema_error(exc: Exception) -> bool:
    try:
        resp = getattr(exc, "response", None)
        if resp is None:
            return False
        body = (resp.text or "").lower()
        return "assistantoverrides.property systemprompt should not exist" in body
    except Exception:
        return False


def _load_assistant_system_prompt() -> str:
    if settings.ASSISTANT_SYSTEM_PROMPT:
        return settings.ASSISTANT_SYSTEM_PROMPT
    if not settings.ASSISTANT_SYSTEM_PROMPT_FILE:
        return ""
    try:
        with open(settings.ASSISTANT_SYSTEM_PROMPT_FILE, "r", encoding="utf-8") as fh:
            text = fh.read().strip()
            if text:
                return text
    except Exception as e:
        logger.warning("Failed to load ASSISTANT_SYSTEM_PROMPT_FILE '%s': %s",
                       settings.ASSISTANT_SYSTEM_PROMPT_FILE, e)
    return ""

# --- Utilities -------------------------------------------------------------
def to_goldfish(number: str) -> Optional[str]:
    n = number.strip()
    if n.startswith("00353"): return n
    if n.startswith("+353"): return "00353" + n[4:]
    digits = re.sub(r"\D", "", n)
    if digits.startswith("353") and len(digits) in (11, 12): return "00" + digits
    if digits.startswith("0"): return "00353" + digits[1:]
    return None

def is_valid_goldfish(number: str) -> bool:
    return bool(re.fullmatch(r"00353\d{7,9}", number))

def _load_progress(path: str) -> set:
    s = set()
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            for line in fh:
                n = line.strip()
                if n:
                    s.add(n)
    except FileNotFoundError:
        pass
    return s


def _append_progress(path: str, formatted_number: str):
    try:
        with progress_lock:
            with open(path, 'a', encoding='utf-8') as fh:
                fh.write(formatted_number + "\n")
    except Exception as e:
        logger.warning("Failed to append progress for %s: %s", formatted_number, e)


def _maybe_mark_progress(number: str, phase: str):
    """
    phase: 'queued' | 'ended' | 'failed' | 'skipped'
    Modes:
      - on_attempt: mark on any phase
      - on_queue:   mark only on 'queued' or 'skipped'
      - on_end:     mark only on 'ended'
    If OUTBOUND_RETRY_ONLY_FAILED is True, never mark on 'failed'.
    """
    mode = settings.OUTBOUND_PROGRESS_MODE
    if phase == 'failed' and settings.OUTBOUND_RETRY_ONLY_FAILED:
        return
    if mode == 'on_attempt':
        _append_progress(settings.OUTBOUND_PROGRESS_FILE, number)
    elif mode == 'on_queue':
        if phase in ('queued', 'skipped'):
            _append_progress(settings.OUTBOUND_PROGRESS_FILE, number)
    elif mode == 'on_end':
        if phase == 'ended':
            _append_progress(settings.OUTBOUND_PROGRESS_FILE, number)
    else:
        if phase in ('queued', 'skipped'):
            _append_progress(settings.OUTBOUND_PROGRESS_FILE, number)


def load_numbers(csv_file: str) -> List[Dict]:
    results = []
    seen_progress = _load_progress(settings.OUTBOUND_PROGRESS_FILE)
    with open(csv_file, newline='', encoding='utf-8') as fh:
        for row in csv.DictReader(fh):
            raw = (row.get('phone') or '').strip()
            gf = to_goldfish(raw)
            if not gf or not is_valid_goldfish(gf):
                logger.warning("Skipping invalid phone: %s", raw)
                continue
            if gf in seen_progress:
                logger.info("Resuming: already processed %s — skipping", gf)
                continue
            row.update(formatted=gf, status='pending', retries=0, call_id='', transcript='', final_status='')
            results.append(row)
    return results

# --- Flask setup -----------------------------------------------------------
app = Flask(__name__)

@app.route('/', methods=['GET'])
def health():
    return 'OK', 200

# --- Helpers ---------------------------------------------------------------
def hangup_active_calls():
    with active_lock:
        ids = list(active_call_ids)
    for cid in ids:
        try:
            r = httpx.post(HANGUP_URL(cid), headers=HEADERS, timeout=5.0)
            r.raise_for_status()
            logger.info("Hung up call %s", cid)
        except Exception as e:
            logger.warning("Failed to hang up %s: %s", cid, e)
        finally:
            with active_lock:
                active_call_ids.discard(cid)

@app.route('/vapi/stop-outbound', methods=['POST'])
def stop_outbound_calls():
    stop_outbound.set()
    logger.info("Received stop request: halting outbound calls and hanging up active legs")
    Thread(target=hangup_active_calls, daemon=True).start()
    return jsonify(status='ok', message='Stopping outbound calls'), 200

@app.route('/vapi/queue', methods=['GET'])
def get_queue():
    with active_lock:
        active = list(active_call_ids)
    return jsonify({
        'pending': [row for row in numbers if row['status'] == 'pending'],
        'queued': [row for row in numbers if row['status'] == 'queued'],
        'failed': [row for row in numbers if row['status'] == 'failed'],
        'skipped': [row for row in numbers if row['status'] == 'skipped'],
        'active_call_ids': active
    }), 200

@app.route('/vapi/inbound', methods=['POST'])
def handle_inbound():
    data = request.json
    ev = data.get('event')
    cid = data.get('id')
    src = data.get('customer', {}).get('number')
    logger.info("Inbound event %s from %s (call_id=%s)", ev, src, cid)

    if ev == 'call.ended' and cid:
        # Fetch transcript and final status
        try:
            resp = httpx.get(TRANSCRIPT_URL(cid), headers=HEADERS, timeout=5.0)
            resp.raise_for_status()
            transcript = resp.json().get('transcript', '')
        except Exception as e:
            transcript = f"<error fetching transcript: {e}>"
            logger.error("Transcript fetch failed for %s: %s", cid, e)
        status_val = str(data.get('status') or '').lower()
        if not status_val:
            try:
                sresp = httpx.get(f"{API_URL}/{cid}", headers=HEADERS, timeout=5.0)
                sresp.raise_for_status()
                status_val = str(sresp.json().get('status') or '').lower()
            except Exception as e:
                logger.warning("Status fetch failed for %s: %s", cid, e)
        # Attach to record
        for row in numbers:
            if row.get('call_id') == cid:
                row['transcript'] = transcript
                row['status'] = 'completed'
                if status_val:
                    row['final_status'] = status_val
                _maybe_mark_progress(row.get('formatted',''), 'ended')
        # Send to feedback webhook if configured
        if settings.FEEDBACK_WEBHOOK_URL:
            try:
                payload = {'call_id': cid, 'transcript': transcript}
                if status_val:
                    payload['status'] = status_val
                resp = httpx.post(settings.FEEDBACK_WEBHOOK_URL, json=payload, timeout=5)
                logger.info("Sent transcript/status for %s to feedback webhook (status=%s)", cid, resp.status_code)
            except Exception as e:
                logger.error("Failed to notify feedback webhook for %s: %s", cid, e)
        return jsonify(status='ok', message='ended'), 200

    # handle inbound dial-back
    if ev == 'call.started' and src:
        if not settings.PHONE_NUMBER_IDS:
            logger.error("Inbound callback requested but PHONE_NUMBER_ID(S) not configured")
            return jsonify(status='error', message='no phone id configured'), 200
        payload = {
            "assistantId": settings.INBOUND_ASSISTANT_ID,
            "phoneNumberId": settings.PHONE_NUMBER_IDS[0],
            "customer": {"number": src, "numberE164CheckEnabled": False}
        }
        system_prompt = _load_assistant_system_prompt()
        if system_prompt:
            payload["assistantOverrides"] = {"systemPrompt": system_prompt}
        def dial_back():
            try:
                try:
                    r = httpx.post(API_URL, headers=HEADERS, json=payload, timeout=10.0)
                    r.raise_for_status()
                except httpx.HTTPError as e:
                    if payload.get("assistantOverrides") and _is_system_prompt_schema_error(e):
                        logger.warning("Vapi rejected assistantOverrides.systemPrompt for inbound callback; retrying without prompt override")
                        payload.pop("assistantOverrides", None)
                        r = httpx.post(API_URL, headers=HEADERS, json=payload, timeout=10.0)
                        r.raise_for_status()
                    else:
                        raise
                new_cid = r.json().get('id')
                with active_lock:
                    active_call_ids.add(new_cid)
                logger.info("Inbound call queued %s", new_cid)
            except Exception as e:
                logger.error("Failed inbound callback for %s: %s", src, e)
        Thread(target=dial_back, daemon=True).start()
        return jsonify(status='ok', message='routed'), 200

    return jsonify(status='ok'), 200

# --- Outbound logic (with concurrency, retry & diagnostics) ----------------
async def call_and_queue(client: httpx.AsyncClient, assistant_id: str,
                         phone_number_id: str, to_num: str, row: Dict):
    async with sem:
        if stop_outbound.is_set():
            row['status'] = 'skipped'
            _maybe_mark_progress(row['formatted'], 'skipped')
            return row
        # Enforce calling window unless bypassed
        if not settings.SKIP_CALL_WINDOW:
            now = datetime.now()
            if not (settings.OUTBOUND_START_HOUR <= now.hour < settings.OUTBOUND_END_HOUR):
                start = now.replace(hour=settings.OUTBOUND_START_HOUR, minute=0, second=0, microsecond=0)
                if now.hour >= settings.OUTBOUND_END_HOUR:
                    start += timedelta(days=1)
                delay = (start - now).total_seconds()
                logger.info("Outside call window, sleeping %.0fs until %s", delay, start)
                await asyncio.sleep(delay)
        row['status'] = 'pending'
        payload = {
            "assistantId": assistant_id,
            "phoneNumberId": phone_number_id,
            "customer": {"number": to_num, "numberE164CheckEnabled": False}
        }
        system_prompt = _load_assistant_system_prompt()
        if system_prompt:
            payload["assistantOverrides"] = {"systemPrompt": system_prompt}
        for attempt in range(1, 4):
            try:
                logger.info("Queueing call %s→%s (attempt %d)", phone_number_id, to_num, attempt)
                try:
                    r = await client.post(API_URL, headers=HEADERS, json=payload)
                    logger.info("HTTP %s: %s", r.status_code, r.text[:200])
                    r.raise_for_status()
                except httpx.HTTPError as e:
                    if payload.get("assistantOverrides") and _is_system_prompt_schema_error(e):
                        logger.warning("Vapi rejected assistantOverrides.systemPrompt; retrying %s without prompt override", to_num)
                        payload.pop("assistantOverrides", None)
                        r = await client.post(API_URL, headers=HEADERS, json=payload)
                        logger.info("HTTP %s: %s", r.status_code, r.text[:200])
                        r.raise_for_status()
                    else:
                        raise
                cid = r.json().get('id')
                with active_lock:
                    active_call_ids.add(cid)
                row.update(call_id=cid, status='queued')
                _maybe_mark_progress(row['formatted'], 'queued')
                # Keep this worker occupied until call reaches a terminal state.
                # This makes MAX_CONCURRENT_CALLS behave like active call concurrency,
                # not just request burst concurrency.
                await poll_call_status(client, cid, row)
                return row
            except httpx.HTTPError as e:
                row['retries'] += 1
                logger.warning("Attempt %d failed for %s: %s", attempt, to_num, e)
                await asyncio.sleep(2 ** attempt)
        row['status'] = 'failed'
        _maybe_mark_progress(row['formatted'], 'failed')
        logger.error("Exceeded retries for %s", to_num)
        return row

async def poll_call_status(client: httpx.AsyncClient, call_id: str, row: Dict):
    if not call_id:
        return
    terminal = {
        'completed', 'failed', 'canceled', 'cancelled', 'ended', 'no-answer',
        'busy', 'not-answered', 'finished', 'hangup', 'disconnected'
    }
    url = f"{CALL_STATUS_URL}/{call_id}"
    last = None
    start = time.time()
    while time.time() - start < settings.STATUS_POLL_TIMEOUT:
        try:
            resp = await client.get(url, headers=HEADERS)
            resp.raise_for_status()
            data = resp.json()
            status = str(data.get('status') or '').lower()
            if status and status != last:
                logger.info("Call %s status → %s", call_id, status)
                last = status
            if status in terminal:
                row['final_status'] = status
                _maybe_mark_progress(row.get('formatted', ''), 'ended')
                with active_lock:
                    active_call_ids.discard(call_id)
                return
        except Exception as e:
            logger.warning("Status poll error for %s: %s", call_id, e)
        await asyncio.sleep(settings.STATUS_POLL_INTERVAL)
    logger.warning("Status poll timeout for %s after %.0fs", call_id, settings.STATUS_POLL_TIMEOUT)


async def run_outbound():
    global numbers
    numbers = load_numbers(settings.CSV_FILE)
    logger.info("Loaded %d numbers", len(numbers))
    if not numbers:
        return
    # Pre-build phone ID pool for cycling
    pool = itertools.cycle(settings.PHONE_NUMBER_IDS)
    # Initial window delay
    if not settings.SKIP_CALL_WINDOW:
        now = datetime.now()
        if now.hour < settings.OUTBOUND_START_HOUR:
            start = now.replace(hour=settings.OUTBOUND_START_HOUR, minute=0, second=0, microsecond=0)
            delay = (start - now).total_seconds()
            logger.info("Delaying start by %.0fs until %s", delay, start)
            await asyncio.sleep(delay)
    async with httpx.AsyncClient(timeout=15.0) as client:
        queue_tasks = []
        for idx, row in enumerate(numbers, start=1):
            if stop_outbound.is_set():
                break
            phone_id = next(pool)
            queue_tasks.append(call_and_queue(client, settings.ASSISTANT_ID, phone_id, row['formatted'], row))
        logger.info("Scheduling %d outbound tasks", len(queue_tasks))
        queued_rows = await asyncio.gather(*queue_tasks)
    # Persist results
    with open('outbound_results.csv', 'w', newline='', encoding='utf-8') as fh:
        writer = csv.DictWriter(fh, fieldnames=list(numbers[0].keys()))
        writer.writeheader()
        writer.writerows(numbers)

# --- Graceful shutdown ------------------------------------------------------
def _signal_handler(signum, frame):
    stop_outbound.set()
    hangup_active_calls()

signal.signal(signal.SIGINT, _signal_handler)
signal.signal(signal.SIGTERM, _signal_handler)

# --- Entrypoint ------------------------------------------------------------
if __name__ == '__main__':
    Thread(target=lambda: app.run(host='0.0.0.0', port=5000, debug=False), daemon=True).start()
    asyncio.run(run_outbound())
    logger.info("Outbound runner finished; inbound webhook server remains active.")
    try:
        while not stop_outbound.is_set():
            time.sleep(1)
    except KeyboardInterrupt:
        stop_outbound.set()


