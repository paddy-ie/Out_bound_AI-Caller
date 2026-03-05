import os
import re
import csv
import threading
import logging
import signal
import asyncio
import itertools
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Set

import httpx
import openpyxl
from flask import Flask, request, jsonify
from dotenv import load_dotenv
from dataclasses import dataclass, field

# ---------------------------------------------------------------------------
#  Environment & Logging
# ---------------------------------------------------------------------------
load_dotenv()
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
#  Configuration
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Settings:
    VAPI_API_KEY: str = field(default_factory=lambda: os.getenv('VAPI_API_KEY', ''))
    VAPI_API_BASE_URL: str = field(default_factory=lambda: os.getenv('VAPI_API_BASE_URL', 'https://api.vapi.ai/call/phone'))
    ASSISTANT_ID: str = field(default_factory=lambda: os.getenv('ASSISTANT_ID', ''))
    INBOUND_ASSISTANT_ID: str = field(init=False)
    CSV_FILE: str = field(default_factory=lambda: os.getenv('CSV_FILE', 'outbound.csv'))
    MAX_CONCURRENT_CALLS: int = field(default_factory=lambda: int(os.getenv('MAX_CONCURRENT_CALLS', '2')))
    OUTBOUND_START_HOUR: int = field(default_factory=lambda: int(os.getenv('OUTBOUND_START_HOUR', '9')))
    OUTBOUND_END_HOUR: int = field(default_factory=lambda: int(os.getenv('OUTBOUND_END_HOUR', '17')))
    SKIP_CALL_WINDOW: bool = field(default_factory=lambda: os.getenv('SKIP_CALL_WINDOW', 'false').lower() in ('1', 'true', 'yes'))
    EXCEL_FILE: str = field(default_factory=lambda: os.getenv('EXCEL_FILE', 'calloutcomes.xlsx'))

    def __post_init__(self):
        object.__setattr__(self, 'INBOUND_ASSISTANT_ID', os.getenv('INBOUND_ASSISTANT_ID', self.ASSISTANT_ID))
        raw = os.getenv('PHONE_NUMBER_IDS', os.getenv('PHONE_NUMBER_ID', ''))
        ids = [i.strip() for i in raw.split(',') if i.strip()]
        valid = [i for i in ids if re.fullmatch(r'[0-9a-fA-F\-]{36}', i)]
        if not valid:
            logger.error('No valid PHONE_NUMBER_IDS supplied – aborting.')
            raise SystemExit(1)
        dropped = set(ids) - set(valid)
        if dropped:
            logger.warning('Dropped invalid PHONE_NUMBER_IDS: %s', dropped)
        object.__setattr__(self, 'PHONE_NUMBER_IDS', valid)

# ---------------------------------------------------------------------------
#  Excel Integration
# ---------------------------------------------------------------------------
class ExcelHandler:
    HEADERS = [
        'Timestamp', 'Call ID', 'Phone Number', 'Status', 'Retries',
        'Transcript', 'Outcome', 'Next Action', 'Interested'
    ]

    def __init__(self, path: str):
        self.path = path
        self._init_workbook()

    def _init_workbook(self):
        try:
            if os.path.isfile(self.path):
                wb = openpyxl.load_workbook(self.path)
                ws = wb.active
                if [c.value for c in ws[1]] != self.HEADERS:
                    logger.warning('Excel header mismatch; resetting headers.')
                    ws.delete_rows(1, ws.max_row)
                    ws.append(self.HEADERS)
            else:
                wb = openpyxl.Workbook()
                ws = wb.active
                ws.append(self.HEADERS)
            self.wb, self.ws = wb, ws
            logger.info('Excel integration enabled → %s', self.path)
        except Exception as e:
            logger.error('Excel init failed: %s', e)
            self.wb = self.ws = None

    def append(self, row: List[Any]):
        if not self.ws:
            return
        try:
            self.ws.append(row)
            self.wb.save(self.path)
        except Exception as e:
            logger.error('Excel append failed: %s', e)

# ---------------------------------------------------------------------------
#  Phone Utilities
# ---------------------------------------------------------------------------
def to_goldfish(number: str) -> Optional[str]:
    n = number.strip()
    if n.startswith('00353'):
        return n
    if n.startswith('+353'):
        return '00353' + n[4:]
    digits = re.sub(r'\D', '', n)
    if digits.startswith('353') and len(digits) in (11, 12):
        return '00' + digits
    if digits.startswith('0'):
        return '00353' + digits[1:]
    return None


def is_valid_goldfish(number: str) -> bool:
    return bool(re.fullmatch(r'00353\d{7,9}', number))

# ---------------------------------------------------------------------------
#  CSV Loader
# ---------------------------------------------------------------------------
def load_numbers(path: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    try:
        with open(path, newline='', encoding='utf-8') as fh:
            for row in csv.DictReader(fh):
                gf = to_goldfish(row.get('phone', ''))
                if not gf or not is_valid_goldfish(gf):
                    logger.warning('Skipping invalid phone: %s', row.get('phone', ''))
                    continue
                row.update(
                    formatted=gf,
                    status='pending',
                    retries=0,
                    call_id='',
                    transcript='',
                    outcome='',
                    next_action='',
                    interested=''
                )
                out.append(row)
    except Exception as e:
        logger.error('Failed to load numbers: %s', e)
    return out

# ---------------------------------------------------------------------------
#  HTTP Call Helper
# ---------------------------------------------------------------------------
async def make_call(
    client: httpx.AsyncClient,
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any]
) -> str:
    resp = await client.post(url, headers=headers, json=payload)
    resp.raise_for_status()
    return resp.json().get('id')

# ---------------------------------------------------------------------------
#  Outbound Call Coroutine
# ---------------------------------------------------------------------------
async def call_and_queue(
    client: httpx.AsyncClient,
    to_num: str,
    row: Dict[str, Any],
    phone_number_id: str,
    settings: Settings,
    excel: ExcelHandler,
    sem: asyncio.Semaphore,
    stop_event: threading.Event,
    active_calls: Set[str],
    active_lock: threading.Lock
):
    async with sem:
        if stop_event.is_set():
            row['status'] = 'skipped'
            excel.append([datetime.utcnow().isoformat(), '', to_num, 'skipped', row['retries'], '', '', '', ''])
            return

        url = settings.VAPI_API_BASE_URL
        headers = {'Authorization': f"Bearer {settings.VAPI_API_KEY}", 'Content-Type': 'application/json'}
        payload = {
            'assistantId': settings.ASSISTANT_ID,
            'phoneNumberId': phone_number_id,
            'customer': {'number': to_num, 'numberE164CheckEnabled': False}
        }

        for attempt in range(1, 4):
            try:
                logger.info('Calling %s → %s (attempt %d)', phone_number_id, to_num, attempt)
                cid = await make_call(client, url, headers, payload)
                with active_lock:
                    active_calls.add(cid)
                row.update(call_id=cid, status='queued')
                excel.append([datetime.utcnow().isoformat(), cid, to_num, 'queued', row['retries'], '', '', '', ''])
                return
            except httpx.HTTPStatusError as err:
                code = err.response.status_code
                logger.error('VAPI %d for %s: %s', code, to_num, err.response.text)
                if code in (400, 403):
                    row['status'] = 'failed'
                    excel.append([datetime.utcnow().isoformat(), '', to_num, 'failed', row['retries'], '', '', '', ''])
                    return
                row['retries'] += 1
                await asyncio.sleep(2 ** attempt)

        row['status'] = 'failed'
        excel.append([datetime.utcnow().isoformat(), '', to_num, 'failed', row['retries'], '', '', '', ''])

# ---------------------------------------------------------------------------
#  Batch Runner
# ---------------------------------------------------------------------------
async def run_outbound(
    settings: Settings,
    excel: ExcelHandler,
    stop_event: threading.Event,
    active_calls: Set[str],
    active_lock: threading.Lock
):
    numbers = load_numbers(settings.CSV_FILE)
    logger.info('Loaded %d numbers', len(numbers))
    if not numbers:
        logger.error('Nothing to dial – exiting.')
        return

    if not settings.SKIP_CALL_WINDOW:
        now = datetime.now()
        if not (settings.OUTBOUND_START_HOUR <= now.hour < settings.OUTBOUND_END_HOUR):
            if now.hour < settings.OUTBOUND_START_HOUR:
                first_slot = now.replace(hour=settings.OUTBOUND_START_HOUR, minute=0, second=0, microsecond=0)
            else:
                first_slot = now.replace(hour=settings.OUTBOUND_START_HOUR, minute=0, second=0, microsecond=0) + timedelta(days=1)
            logger.info('Sleeping until call window opens at %s', first_slot)
            await asyncio.sleep((first_slot - now).total_seconds())

    async with httpx.AsyncClient(timeout=30) as client:
        phone_cycle = itertools.cycle(settings.PHONE_NUMBER_IDS)
        tasks = []
        for row in numbers:
            if stop_event.is_set():
                logger.info('Stop event set, aborting batch.')
                break
            to_num = row['formatted']
            phone_id = next(phone_cycle)
            tasks.append(
                call_and_queue(
                    client, to_num, row, phone_id, settings, excel, sem, stop_event, active_calls, active_lock
                )
            )
        logger.info('Dispatching %d tasks', len(tasks))
        await asyncio.gather(*tasks)
    logger.info('Outbound batch complete.')

# ---------------------------------------------------------------------------
#  Flask API & Globals
# ---------------------------------------------------------------------------
settings = Settings()
excel = ExcelHandler(settings.EXCEL_FILE)
stop_event = threading.Event()
active_calls: Set[str] = set()
active_lock = threading.Lock()
sem = asyncio.Semaphore(settings.MAX_CONCURRENT_CALLS)

app = Flask(__name__)

@app.route('/stop', methods=['POST'])
def stop_calls():
    stop_event.set()
    return jsonify({'status': 'stopping'})

@app.route('/status', methods=['GET'])
def get_status():
    with active_lock:
        calls = list(active_calls)
    return jsonify({'active_calls': calls, 'stopped': stop_event.is_set()})

@app.route('/health', methods=['GET'])
def health():
    return 'OK', 200

signal.signal(signal.SIGTERM, lambda *args: stop_event.set())
signal.signal(signal.SIGINT, lambda *args: stop_event.set())

# ---------------------------------------------------------------------------
#  Entrypoint
# ---------------------------------------------------------------------------
def start_flask():
    app.run(host='0.0.0.0', port=int(os.getenv('PORT', '5000')), debug=False, use_reloader=False)


def start_outbound():
    asyncio.run(run_outbound(settings, excel, stop_event, active_calls, active_lock))

if __name__ == '__main__':
    flask_thread = threading.Thread(target=start_flask, daemon=True)
    flask_thread.start()

    if os.getenv('OUTBOUND_ROLE', 'true').lower() in ('1', 'true', 'yes'):
        start_outbound()
