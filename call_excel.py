import csv
import requests
import time
import logging
import os
import re
import asyncio
import json
from typing import Generator, Optional, Tuple
from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter
import aiohttp
from aiohttp import WSServerHandshakeError

# ── Optional .env support ─────────────────────────────────────────────────
try:
    from dotenv import load_dotenv  # pip install python-dotenv
    load_dotenv()
except Exception:
    pass

# ── Optional Excel support ────────────────────────────────────────────────
USE_XLSX = False
WB = None
WS = None
try:
    import openpyxl  # pip install openpyxl
    USE_XLSX = True
except Exception:
    USE_XLSX = False

# ── Configuration ──────────────────────────────────────────────────────────
VAPI_API_KEY: str = os.getenv(
    "VAPI_API_KEY", "eee2aa8e-c132-47ee-bc5c-1e6282e2c64d")
ASSISTANT_ID: str = os.getenv(
    "ASSISTANT_ID", "753c59a4-6a84-4a1b-8700-6f3073571abb")
PHONE_NUMBER_ID: str = os.getenv(
    "PHONE_NUMBER_ID", "a6acd3c4-2ee6-4d92-bf9e-31991929a206")

# You can use LEADS_FILE=.xlsx or .csv. If not set, fall back to CSV_FILE.
LEADS_FILE: str = os.getenv(
    "LEADS_FILE", os.getenv("CSV_FILE", "outbound.csv"))

API_URL: str = "https://api.vapi.ai/call/phone"
RATE_LIMIT_DELAY: float = float(
    os.getenv("RATE_LIMIT_DELAY", "1.5"))  # seconds
LISTEN_EVENTS: bool = os.getenv("LISTEN_EVENTS", "1") == "1"
WS_IDLE_TIMEOUT: float = float(
    os.getenv("WS_IDLE_TIMEOUT", "180"))     # seconds
WS_RETRY_ATTEMPTS: int = int(os.getenv("WS_RETRY_ATTEMPTS", "8"))

# ── Voice tunables (env-driven) ───────────────────────────────────────────
VAPI_VOICE_PROVIDER: str = os.getenv("VAPI_VOICE_PROVIDER", "11labs")
VAPI_VOICE_MODEL: str = os.getenv("VAPI_VOICE_MODEL", "eleven_turbo_v2_5")
# REQUIRED to send overrides
VAPI_VOICE_ID: str = os.getenv("VAPI_VOICE_ID", "").strip()
VAPI_VOICE_SPEED: str = os.getenv("VAPI_VOICE_SPEED", "0.95")
VAPI_VOICE_AUTOMODE: bool = os.getenv("VAPI_VOICE_AUTOMODE", "1") == "1"
VAPI_VOICE_STABILITY: str = os.getenv(
    "VAPI_VOICE_STABILITY", "").strip()       # 0..1
VAPI_VOICE_SIMILARITY: str = os.getenv(
    "VAPI_VOICE_SIMILARITY", "").strip()     # 0..1

# ── Logging ────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# ── Env validation ────────────────────────────────────────────────────────


def _require_env():
    missing = []
    if not VAPI_API_KEY:
        missing.append("VAPI_API_KEY")
    if not ASSISTANT_ID:
        missing.append("ASSISTANT_ID")
    if not PHONE_NUMBER_ID:
        missing.append("PHONE_NUMBER_ID")
    if missing:
        raise SystemExit(f"❌ Missing required env vars: {', '.join(missing)}")


_require_env()

HEADERS = {
    "Authorization": f"Bearer {VAPI_API_KEY}",
    "Content-Type": "application/json",
}

# Reusable HTTP session with retries/backoff (handles 429/5xx)
_session = requests.Session()
try:
    _retry = Retry(
        total=5,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset(["POST", "GET"]),
    )
except TypeError:  # urllib3 <1.26
    _retry = Retry(
        total=5,
        backoff_factor=0.5,
        status_forcelist=(429, 500, 502, 503, 504),
        method_whitelist=frozenset(["POST", "GET"]),
    )
_session.mount("https://", HTTPAdapter(max_retries=_retry))

# ── Number utilities ──────────────────────────────────────────────────────


def to_goldfish(number: str) -> Optional[str]:
    """Normalize Irish numbers to Goldfish-friendly 00353XXXXXXXXX."""
    if not number:
        return None
    number = number.strip()
    if number.startswith("00353"):
        return number
    if number.startswith("+353"):
        return "00353" + number[4:]
    digits = re.sub(r"\D", "", number)
    if digits.startswith("353"):
        return "00" + digits
    if digits.startswith("0"):
        return "00353" + digits[1:]
    return None


def is_valid_goldfish(number: str) -> bool:
    return bool(re.fullmatch(r"00353\d{7,9}", number))

# ── Excel helpers (optional) ──────────────────────────────────────────────


def _open_leads():
    """Open Excel workbook & sheet 'leads'. Create headers if missing."""
    global WB, WS
    if not LEADS_FILE.lower().endswith(".xlsx"):
        return
    if not USE_XLSX:
        raise SystemExit(
            "Install openpyxl to use Excel leads: pip install openpyxl")
    if not os.path.exists(LEADS_FILE):
        from openpyxl import Workbook
        WB = Workbook()
        WS = WB.active
        WS.title = "leads"
        WS.append([
            "phone", "business_name", "contact_name", "email",
            "status", "recent_call_id", "meeting_time", "last_result",
            "summary_path", "transcript_path"
        ])
        WB.save(LEADS_FILE)
    else:
        WB = openpyxl.load_workbook(LEADS_FILE)
        WS = WB["leads"]


def _iter_leads() -> Generator[Tuple[str, Optional[int]], None, None]:
    """
    Yield (phone, row_index). row_index is Excel 1-based row number or None for CSV.
    Calls rows where status is blank or 'to_call'.
    """
    if LEADS_FILE.lower().endswith(".xlsx"):
        _open_leads()
        headers = [c.value for c in WS[1]]
        def _col(name): return headers.index(
            name)+1 if name in headers else None
        c_phone = _col("phone")
        c_status = _col("status")
        if not c_phone:
            raise SystemExit(
                "Excel sheet 'leads' must have a 'phone' header (row 1).")
        for r in range(2, WS.max_row+1):
            phone = (WS.cell(row=r, column=c_phone).value or "").strip()
            status = (WS.cell(row=r, column=c_status).value or "").strip(
            ).lower() if c_status else ""
            if not phone:
                continue
            if status and status not in ("to_call", "", None):
                continue
            yield phone, r
    else:
        with open(LEADS_FILE, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if "phone" not in (reader.fieldnames or []):
                raise SystemExit(
                    f"CSV must have a 'phone' header. Found: {reader.fieldnames}")
            for idx, row in enumerate(reader, start=2):
                yield (row.get("phone") or "").strip(), None


def _write_call_id(row_index: Optional[int], call_id: str):
    """Write recent_call_id + status='called' back to Excel row."""
    if row_index is None or not LEADS_FILE.lower().endswith(".xlsx"):
        return
    headers = [c.value for c in WS[1]]

    def _col(name):
        if name not in headers:
            headers.append(name)
            # add header cell if truly missing (only on brand-new files)
        return headers.index(name)+1
    c_status = _col("status")
    c_callid = _col("recent_call_id")
    WS.cell(row=row_index, column=c_status, value="called")
    WS.cell(row=row_index, column=c_callid, value=call_id)
    WB.save(LEADS_FILE)

# ── Helpers to safely parse envs ──────────────────────────────────────────


def _maybe_float(x: str) -> Optional[float]:
    if not x:
        return None
    try:
        return float(x)
    except Exception:
        return None


def _build_voice_overrides() -> Optional[dict]:
    """
    Build Vapi voice overrides for ElevenLabs.
    Only returns a dict if VAPI_VOICE_ID is a non-empty string.
    """
    voice_id = VAPI_VOICE_ID
    if not voice_id:
        logging.info("🔈 No VAPI_VOICE_ID set; not sending voice overrides.")
        return None

    voice = {
        "provider": (VAPI_VOICE_PROVIDER or "11labs").lower(),
        "model": VAPI_VOICE_MODEL or "eleven_turbo_v2_5",
        "voiceId": voice_id,
    }

    # Optional tunables
    sp = _maybe_float(VAPI_VOICE_SPEED)
    if sp is not None and 0.5 <= sp <= 2.0:
        voice["speed"] = sp
    voice["autoMode"] = bool(VAPI_VOICE_AUTOMODE)

    st = _maybe_float(VAPI_VOICE_STABILITY)
    if st is not None:
        voice["stability"] = st
    sim = _maybe_float(VAPI_VOICE_SIMILARITY)
    if sim is not None:
        voice["similarityBoost"] = sim

    return voice

# ── Vapi call helpers ─────────────────────────────────────────────────────


def call_vapi(phone_number: str) -> Optional[dict]:
    overrides = {}
    voice_overrides = _build_voice_overrides()
    if voice_overrides:
        overrides["voice"] = voice_overrides

    payload = {
        "assistantId": ASSISTANT_ID,          # UUID
        "phoneNumberId": PHONE_NUMBER_ID,     # BYO SIP phone-number id
        "customer": {
            "number": phone_number,           # 00353XXXXXXXXX for Goldfish
            "numberE164CheckEnabled": False,  # using 00353, not +353
        },
    }
    if overrides:
        payload["assistantOverrides"] = overrides
        logging.info("🎛️ Voice overrides → %s", json.dumps(overrides))

    try:
        resp = _session.post(API_URL, headers=HEADERS,
                             json=payload, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        logging.info("✅ API response for %s → %s", phone_number, data)
        return data
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else "?"
        body = exc.response.text if exc.response is not None else ""
        logging.error("HTTPError for %s → status %s – body: %s",
                      phone_number, code, body)
    except (requests.RequestException, ValueError) as exc:
        logging.error("Request/JSON error for %s: %s", phone_number, exc)
    return None

# ── WebSocket (events/monitor) via aiohttp ────────────────────────────────


async def _open_ws_with_retry(session: aiohttp.ClientSession, url: str, headers: dict) -> Optional[aiohttp.ClientWebSocketResponse]:
    delay = 0.4
    for attempt in range(1, WS_RETRY_ATTEMPTS + 1):
        try:
            return await session.ws_connect(
                url,
                headers=headers,
                heartbeat=30,
                autoping=True,
                compress=0,         # avoid permessage-deflate quirks
                proxy=None,         # force no proxy
                proxy_auth=None,
            )
        except WSServerHandshakeError as e:
            logging.warning("WS handshake status %s on attempt %d/%d",
                            e.status, attempt, WS_RETRY_ATTEMPTS)
            if e.status in (500, 502, 503, 504):
                await asyncio.sleep(delay)
                delay = min(delay * 1.7, 4.0)
                continue
            raise
        except Exception as e:
            logging.warning("WS connect error (attempt %d/%d): %r",
                            attempt, WS_RETRY_ATTEMPTS, e)
            await asyncio.sleep(delay)
            delay = min(delay * 1.7, 4.0)
    return None


async def listen_call_events(ws_url: str) -> None:
    """
    Stream call events using aiohttp with retries.
    Stops on idle timeout or when an end/hangup event is detected.
    """
    headers = {
        "Authorization": f"Bearer {VAPI_API_KEY}",
        "Origin": "https://api.vapi.ai",
        "User-Agent": "vapi-monitor/1.0 (+python aiohttp)",
    }
    end_markers = {"call.ended", "ended", "hangup",
                   "completed", "call_end", "disconnected"}

    timeout = aiohttp.ClientTimeout(total=None)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
        ws = await _open_ws_with_retry(session, ws_url, headers)
        if ws is None:
            logging.error("❌ Could not establish WS after retries.")
            return

        logging.info("📡 Connected to WS %s", ws_url)
        try:
            while True:
                try:
                    msg = await asyncio.wait_for(ws.receive(), timeout=WS_IDLE_TIMEOUT)
                except asyncio.TimeoutError:
                    logging.warning(
                        "WS idle for %.0fs; closing.", WS_IDLE_TIMEOUT)
                    break

                if msg.type == aiohttp.WSMsgType.TEXT:
                    payload = msg.data
                    logging.info("📞 %s", payload)
                    text = ""
                    try:
                        obj = json.loads(payload)
                        text = " ".join(
                            str(obj.get(k, "")).lower()
                            for k in ("type", "event", "status", "name")
                        )
                    except Exception:
                        text = str(payload).lower()

                    if any(m in text for m in end_markers):
                        logging.info("☎️ Call ended; closing WS.")
                        break

                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED):
                    logging.info("WS closed by server.")
                    break
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    logging.error("WS error: %s", ws.exception())
                    break
        finally:
            await ws.close()


async def handle_call(phone_number: str, row_index: Optional[int]) -> None:
    result = call_vapi(phone_number)
    if not result:
        return

    # Write callSid back to Excel (if applicable)
    transport = (result.get("transport") or {})
    call_sid = transport.get("callSid")
    if call_sid:
        _write_call_id(row_index, call_sid)

    if not LISTEN_EVENTS:
        return
    listen_url = (result.get("monitor") or {}).get("listenUrl")
    if listen_url:
        await listen_call_events(listen_url)
    else:
        logging.warning("No listenUrl for %s", phone_number)

# ── Main ──────────────────────────────────────────────────────────────────


def main() -> None:
    for raw_phone, row_idx in _iter_leads():
        goldfish = to_goldfish(raw_phone)
        if not goldfish or not is_valid_goldfish(goldfish):
            logging.warning("Skipping invalid Irish number: %s", raw_phone)
            continue
        logging.info("Dialling %s", goldfish)
        try:
            asyncio.run(handle_call(goldfish, row_idx))
        except KeyboardInterrupt:
            raise
        except Exception as e:
            logging.error("Unhandled error for %s: %s", goldfish, e)
        time.sleep(RATE_LIMIT_DELAY)


if __name__ == "__main__":
    main()
