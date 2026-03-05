from __future__ import annotations

import csv
try:
    import requests
except Exception as requests_import_error:  # pragma: no cover - startup guard
    raise SystemExit(
        f"Unable to import requests ({requests_import_error}); ensure dependencies are installed."
    ) from requests_import_error
import time
import logging
import os
import re
import asyncio
import json
import random
import wave
import math
import array
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, Generator, Optional, Tuple, TypeAlias
from datetime import datetime, timedelta, timezone
import argparse
try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore

try:
    from dateutil import parser as date_parser  # type: ignore
except Exception:  # pragma: no cover
    date_parser = None  # type: ignore

_GOOGLE_CALENDAR_IMPORT_ERROR: Optional[BaseException] = None
_service_account = None
_GoogleCredentials = None
_GoogleAuthRequest = None
_InstalledAppFlow = None
_google_build = None
_GoogleHttpError: type[Exception] = Exception
_GOOGLE_CALENDAR_IMPORT_ATTEMPTED = False


def _import_google_calendar_dependencies() -> Optional[BaseException]:
    """Import Google deps while avoiding local google.py shadowing."""
    original_sys_path = list(sys.path)
    project_dir = str(Path(__file__).resolve().parent)
    try:
        # Prevent accidental import of local `google.py`.
        local_google = sys.modules.get("google")
        local_file = getattr(local_google, "__file__", "") if local_google is not None else ""
        if isinstance(local_file, str):
            try:
                if Path(local_file).resolve() == (Path(project_dir) / "google.py").resolve():
                    sys.modules.pop("google", None)
            except Exception:
                pass

        sys.path[:] = [p for p in original_sys_path if p not in ("", ".", project_dir)]

        global _service_account, _GoogleCredentials, _GoogleAuthRequest
        global _InstalledAppFlow, _google_build, _GoogleHttpError
        from google.oauth2 import service_account as _service_account  # type: ignore
        from google.oauth2.credentials import Credentials as _GoogleCredentials  # type: ignore
        from google.auth.transport.requests import Request as _GoogleAuthRequest  # type: ignore
        from google_auth_oauthlib.flow import InstalledAppFlow as _InstalledAppFlow  # type: ignore
        from googleapiclient.discovery import build as _google_build  # type: ignore
        from googleapiclient.errors import HttpError as _GoogleHttpError  # type: ignore
        return None
    except Exception as exc:  # pragma: no cover
        return exc
    finally:
        sys.path[:] = original_sys_path


_GOOGLE_CALENDAR_IMPORT_ERROR = None

from urllib3.util.retry import Retry
from requests.adapters import HTTPAdapter

aiohttp = None  # populated on demand via _ensure_aiohttp
WSServerHandshakeError: type[Exception] = Exception
_AIOHTTP_IMPORT_ERROR: Optional[BaseException] = None
ClientSessionT: TypeAlias = Any
ClientWebSocketResponseT: TypeAlias = Any


def _ensure_aiohttp() -> bool:
    """Lazy import for aiohttp so --no-listen truly avoids the dependency."""

    global aiohttp, WSServerHandshakeError, _AIOHTTP_IMPORT_ERROR
    global ClientSessionT, ClientWebSocketResponseT

    if aiohttp is not None:
        return True

    try:
        import aiohttp as _aiohttp  # type: ignore
        from aiohttp import WSServerHandshakeError as _WSServerHandshakeError
    except Exception as exc:  # pragma: no cover - import guard
        _AIOHTTP_IMPORT_ERROR = exc
        aiohttp = None
        WSServerHandshakeError = Exception
        ClientSessionT = Any
        ClientWebSocketResponseT = Any
        return False

    aiohttp = _aiohttp
    WSServerHandshakeError = _WSServerHandshakeError
    _AIOHTTP_IMPORT_ERROR = None
    ClientSessionT = aiohttp.ClientSession
    ClientWebSocketResponseT = aiohttp.ClientWebSocketResponse
    return True

from action_store import ActionStore

# ── Optional .env support ─────────────────────────────────────────────────
try:
    from dotenv import load_dotenv  # pip install python-dotenv
    load_dotenv()  # loads a local .env if present
except Exception:
    pass

# ── Configuration ─────────────────────────────────────────────────────────
VAPI_API_KEY: str = os.getenv("VAPI_API_KEY", "")
ASSISTANT_ID: str = os.getenv("ASSISTANT_ID", "")
PHONE_NUMBER_ID: str = os.getenv("PHONE_NUMBER_ID", "")
CSV_FILE: str = os.getenv("CSV_FILE", "outbound.csv")
API_URL: str = "https://api.vapi.ai/call/phone"
CALL_STATUS_URL: str = os.getenv("CALL_STATUS_URL", "https://api.vapi.ai/call")
OUTBOUND_PROGRESS_FILE: str = os.getenv(
    "OUTBOUND_PROGRESS_FILE", "outbound_progress.txt")
OUTBOUND_PROGRESS_MODE: str = os.getenv(
    "OUTBOUND_PROGRESS_MODE", "on_queue").lower()
OUTBOUND_RETRY_ONLY_FAILED: bool = os.getenv(
    "OUTBOUND_RETRY_ONLY_FAILED", "false").lower() in ("1", "true", "yes")
MAX_RETRY_ATTEMPTS: int = int(os.getenv("MAX_RETRY_ATTEMPTS", "3"))
CALL_METADATA_INCLUDE_NUMBER: bool = os.getenv(
    "CALL_METADATA_INCLUDE_NUMBER", "1").lower() in ("1", "true", "yes")
# Status poll fallback (when not listening over WS or if WS fails early)
STATUS_POLL_INTERVAL: float = float(os.getenv("STATUS_POLL_INTERVAL", "3.0"))
STATUS_POLL_TIMEOUT: float = float(os.getenv("STATUS_POLL_TIMEOUT", "300"))

RATE_LIMIT_DELAY: float = float(
    os.getenv("RATE_LIMIT_DELAY", "1.5"))   # seconds between dials
LISTEN_EVENTS: bool = os.getenv("LISTEN_EVENTS", "1") == "1"
# seconds of silence before closing WS
WS_IDLE_TIMEOUT: float = float(os.getenv("WS_IDLE_TIMEOUT", "180"))
WS_RETRY_ATTEMPTS: int = int(os.getenv("WS_RETRY_ATTEMPTS", "8"))
# try 0.25–0.4 to reduce early 500s
WS_INITIAL_PAUSE: float = float(os.getenv("WS_INITIAL_PAUSE", "0.35"))

# Dialing window (auto pause between 13:00 and 14:00 local time)
PAUSE_START_HOUR = 13
PAUSE_END_HOUR = 14
PAUSE_START_MINUTE = 0
PAUSE_END_MINUTE = 0

# Business hours / weekdays
OUTBOUND_START_HOUR = int(os.getenv("OUTBOUND_START_HOUR", "9"))
OUTBOUND_START_MINUTE = int(os.getenv("OUTBOUND_START_MINUTE", "30"))
OUTBOUND_END_HOUR = int(os.getenv("OUTBOUND_END_HOUR", "17"))
OUTBOUND_END_MINUTE = int(os.getenv("OUTBOUND_END_MINUTE", "0"))
CALL_DAYS = os.getenv("CALL_DAYS", "mon,tue,wed,thu,fri").lower()
SKIP_CALL_WINDOW: bool = os.getenv("SKIP_CALL_WINDOW", "false").lower() in ("1", "true", "yes")

# Optional stop-file; create it to stop after the current call
STOP_FILE = Path(os.getenv("STOP_FILE", "stop_dialer.flag"))

# Voice/Tonality (Vapi-managed ElevenLabs works with speed/autoMode; BYOK extras optional)
# '11labs' | 'openai' | 'azure' | 'playht' ...
VAPI_VOICE_PROVIDER: str = os.getenv("VAPI_VOICE_PROVIDER", "11labs")
VAPI_VOICE_MODEL: str = os.getenv("VAPI_VOICE_MODEL", "eleven_turbo_v2_5")
# leave blank to use assistant default (no overrides sent)
VAPI_VOICE_ID: str = os.getenv("VAPI_VOICE_ID", "")
VAPI_VOICE_SPEED: str = os.getenv(
    "VAPI_VOICE_SPEED", "1.0")  # string -> float later
VAPI_VOICE_AUTOMODE: bool = os.getenv("VAPI_VOICE_AUTOMODE", "1") == "1"

# BYOK-only extras (only honored when your own ElevenLabs key is connected in Vapi)
VAPI_VOICE_STABILITY = os.getenv("VAPI_VOICE_STABILITY")        # 0..1
VAPI_VOICE_SIMILARITY = os.getenv("VAPI_VOICE_SIMILARITY")      # 0..1
VAPI_VOICE_STYLE = os.getenv("VAPI_VOICE_STYLE")                # 0..1
VAPI_VOICE_SPEAKER_BOOST = os.getenv("VAPI_VOICE_SPEAKER_BOOST")  # "1" or "0"

# Save audio/events locally (optional)
# write events/<callSid>.wav
SAVE_BINARY: bool = os.getenv("SAVE_BINARY", "0") == "1"
# log frame sizes in console
LOG_BINARY: bool = os.getenv("LOG_BINARY", "0") == "1"

EVENTS_DIR = Path(os.getenv("EVENTS_DIR", "events"))
VAPI_VOICE_TONE_PROFILE: str = os.getenv("VAPI_VOICE_TONE_PROFILE", "").strip()
VAPI_TONE_PROFILE_FILE = Path(
    os.getenv("VAPI_TONE_PROFILE_FILE", "config/tone_profiles.json"))
TRANSCRIPT_DIR = Path(os.getenv("TRANSCRIPT_DIR", str(EVENTS_DIR)))
CONVERSATION_LOG_FILE = Path(os.getenv(
    "CONVERSATION_LOG_FILE", str(TRANSCRIPT_DIR / "conversations.jsonl")))
TRANSCRIPT_FETCH_ATTEMPTS = int(os.getenv("TRANSCRIPT_FETCH_ATTEMPTS", "6"))
TRANSCRIPT_FETCH_DELAY = float(os.getenv("TRANSCRIPT_FETCH_DELAY", "2.0"))
CALL_FEEDBACK_FILE = Path(os.getenv(
    "CALL_FEEDBACK_FILE", str(EVENTS_DIR / "call_feedback.csv")))
CALENDAR_FILE = Path(os.getenv("CALENDAR_FILE", str(EVENTS_DIR / "calendar.json")))
DEFAULT_APPOINTMENT_MINUTES = int(os.getenv("DEFAULT_APPOINTMENT_MINUTES", "30"))
CALENDAR_MIN_BUFFER_MINUTES = int(os.getenv("CALENDAR_MIN_BUFFER_MINUTES", "20"))
LEADS_EXPORT_FILE = Path(os.getenv("LEADS_EXPORT_FILE", str(EVENTS_DIR / "leads_export.csv")))
_TONE_PROFILES_CACHE: Optional[dict] = None
BREELY_BOOKING_URL: str = os.getenv("BREELY_BOOKING_URL", "").strip()
BREELY_EVENT_TYPE: str = os.getenv("BREELY_EVENT_TYPE", "").strip()

# Dial format selection
# 'goldfish' -> 00353… (default for Goldfish trunk), 'e164' -> +353…
DIAL_FORMAT: str = os.getenv("DIAL_FORMAT", "goldfish").strip().lower()
if DIAL_FORMAT not in ("goldfish", "e164"):
    DIAL_FORMAT = "goldfish"

CALLBACK_TIMEZONE: str = os.getenv("CALLBACK_TIMEZONE", "Europe/Dublin")
LIVE_CONSOLE_TRANSCRIPT: bool = os.getenv(
    "LIVE_CONSOLE_TRANSCRIPT", "1").lower() in ("1", "true", "yes")
ASSISTANT_SYSTEM_PROMPT: str = os.getenv("ASSISTANT_SYSTEM_PROMPT", "").strip()
ASSISTANT_SYSTEM_PROMPT_FILE: str = os.getenv("ASSISTANT_SYSTEM_PROMPT_FILE", "").strip()
REQUIRE_PROMPT_OVERRIDE: bool = os.getenv(
    "REQUIRE_PROMPT_OVERRIDE", "true"
).lower() in ("1", "true", "yes")
SYNC_VAPI_PROMPT_ON_START: bool = os.getenv(
    "SYNC_VAPI_PROMPT_ON_START", "true"
).lower() in ("1", "true", "yes")
SYNC_VAPI_PROMPT_FILE: str = os.getenv(
    "SYNC_VAPI_PROMPT_FILE", "config/lisa_4_10_prompt.txt"
).strip()
SYNC_VAPI_PROMPT_DATE_ANCHOR: bool = os.getenv(
    "SYNC_VAPI_PROMPT_DATE_ANCHOR", "true"
).lower() in ("1", "true", "yes")
REQUIRE_PROMPT_SYNC: bool = os.getenv(
    "REQUIRE_PROMPT_SYNC", "true"
).lower() in ("1", "true", "yes")
GOOGLE_CALENDAR_ENABLED: bool = os.getenv(
    "GOOGLE_CALENDAR_ENABLED", "false").lower() in ("1", "true", "yes")
GOOGLE_CALENDAR_CREDENTIALS_FILE: str = os.getenv(
    "GOOGLE_CALENDAR_CREDENTIALS_FILE", "").strip()
GOOGLE_CALENDAR_TOKEN_FILE: str = os.getenv(
    "GOOGLE_CALENDAR_TOKEN_FILE", "token.json").strip()
GOOGLE_CALENDAR_ID: str = os.getenv("GOOGLE_CALENDAR_ID", "primary").strip() or "primary"
GOOGLE_CALENDAR_DELEGATE_USER: str = os.getenv(
    "GOOGLE_CALENDAR_DELEGATE_USER", "").strip()
GOOGLE_CALENDAR_TIMEZONE: str = os.getenv(
    "GOOGLE_CALENDAR_TIMEZONE", CALLBACK_TIMEZONE).strip() or CALLBACK_TIMEZONE
GOOGLE_CALENDAR_INTERACTIVE_AUTH: bool = os.getenv(
    "GOOGLE_CALENDAR_INTERACTIVE_AUTH", "false").lower() in ("1", "true", "yes")
GOOGLE_CALENDAR_SEND_UPDATES: str = os.getenv(
    "GOOGLE_CALENDAR_SEND_UPDATES", "all").strip() or "all"
if GOOGLE_CALENDAR_SEND_UPDATES not in ("all", "externalOnly", "none"):
    GOOGLE_CALENDAR_SEND_UPDATES = "all"
GOOGLE_CALENDAR_EVENT_SUMMARY_TEMPLATE: str = os.getenv(
    "GOOGLE_CALENDAR_EVENT_SUMMARY_TEMPLATE", "Slua Digital intro call - Paddy & {name}").strip()
GOOGLE_CALENDAR_FALLBACK_LOCAL: bool = os.getenv(
    "GOOGLE_CALENDAR_FALLBACK_LOCAL", "false").lower() in ("1", "true", "yes")
HANDLE_CALENDAR_TOOL_CALLS_LOCALLY: bool = os.getenv(
    "HANDLE_CALENDAR_TOOL_CALLS_LOCALLY", "false"
).lower() in ("1", "true", "yes")
MEETING_LINK_PROVIDER: str = os.getenv("MEETING_LINK_PROVIDER", "none").strip().lower()
if MEETING_LINK_PROVIDER not in ("none", "google_meet", "zoom", "teams"):
    MEETING_LINK_PROVIDER = "none"
MEETING_LINK_REQUIRED: bool = os.getenv(
    "MEETING_LINK_REQUIRED", "false"
).lower() in ("1", "true", "yes")
ZOOM_ACCOUNT_ID: str = os.getenv("ZOOM_ACCOUNT_ID", "").strip()
ZOOM_CLIENT_ID: str = os.getenv("ZOOM_CLIENT_ID", "").strip()
ZOOM_CLIENT_SECRET: str = os.getenv("ZOOM_CLIENT_SECRET", "").strip()
ZOOM_USER_ID: str = os.getenv("ZOOM_USER_ID", "me").strip() or "me"
TEAMS_TENANT_ID: str = os.getenv("TEAMS_TENANT_ID", "").strip()
TEAMS_CLIENT_ID: str = os.getenv("TEAMS_CLIENT_ID", "").strip()
TEAMS_CLIENT_SECRET: str = os.getenv("TEAMS_CLIENT_SECRET", "").strip()
TEAMS_ORGANIZER_USER: str = os.getenv("TEAMS_ORGANIZER_USER", "").strip()


# ── Logging ───────────────────────────────────────────────────────────────
ACTION_STORE = ActionStore(EVENTS_DIR / "actions",
                           default_timezone=CALLBACK_TIMEZONE)
GOOGLE_CALENDAR_SCOPES = ["https://www.googleapis.com/auth/calendar"]
_GOOGLE_CALENDAR_SERVICE: Optional[Any] = None
_GOOGLE_CALENDAR_SERVICE_ERROR: Optional[str] = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

if GOOGLE_CALENDAR_ENABLED:
    logging.info(
        "Google Calendar mode enabled (calendar_id=%s, credentials_file=%s)",
        GOOGLE_CALENDAR_ID,
        GOOGLE_CALENDAR_CREDENTIALS_FILE or "(not set)",
    )
logging.info(
    "Local calendar tool execution: %s",
    "ENABLED" if HANDLE_CALENDAR_TOOL_CALLS_LOCALLY else "DISABLED",
)

# Simple progress file helpers (for resume)


def _load_progress(path: str) -> set:
    done = set()
    if 'IGNORE_PROGRESS' in globals() and IGNORE_PROGRESS:
        return done
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            for line in fh:
                n = line.strip()
                if n:
                    done.add(n)
    except FileNotFoundError:
        pass
    return done


def _append_progress(path: str, number: str):
    try:
        with open(path, 'a', encoding='utf-8') as fh:
            fh.write(number + "\n")
    except Exception as e:
        logging.warning("Failed to append progress for %s: %s", number, e)


def _maybe_wait_for_pause() -> bool:
    """Sleep through the scheduled pause window (13:00-14:00 local time)."""
    now = datetime.now()
    start = now.replace(hour=PAUSE_START_HOUR, minute=PAUSE_START_MINUTE,
                        second=0, microsecond=0)
    end = now.replace(hour=PAUSE_END_HOUR, minute=PAUSE_END_MINUTE, second=0, microsecond=0)
    if PAUSE_END_HOUR <= PAUSE_START_HOUR:
        end += timedelta(days=1)
    if start <= now < end:
        seconds = (end - now).total_seconds()
        logging.info(
            "Dialing paused until %s to honor scheduled break.",
            end.strftime("%H:%M"),
        )
        time.sleep(seconds)
        return True
    return False


def _parse_call_days(value: str) -> set:
    days = set()
    mapping = {
        "mon": 0,
        "monday": 0,
        "tue": 1,
        "tues": 1,
        "tuesday": 1,
        "wed": 2,
        "weds": 2,
        "wednesday": 2,
        "thu": 3,
        "thurs": 3,
        "thursday": 3,
        "fri": 4,
        "friday": 4,
        "sat": 5,
        "saturday": 5,
        "sun": 6,
        "sunday": 6,
    }
    for token in (value or "").split(","):
        key = token.strip().lower()
        if not key:
            continue
        if key.isdigit():
            try:
                day_idx = int(key)
            except ValueError:
                continue
            if 0 <= day_idx <= 6:
                days.add(day_idx)
            continue
        if key in mapping:
            days.add(mapping[key])
    return days


CALL_DAYS_SET = _parse_call_days(CALL_DAYS)


def _wait_for_schedule_window() -> bool:
    """Sleep until inside the allowed weekday + time window."""
    if SKIP_CALL_WINDOW:
        return False
    now = datetime.now()

    def _window_for(day: datetime) -> Tuple[datetime, datetime]:
        start = day.replace(hour=OUTBOUND_START_HOUR, minute=OUTBOUND_START_MINUTE,
                            second=0, microsecond=0)
        end = day.replace(hour=OUTBOUND_END_HOUR, minute=OUTBOUND_END_MINUTE,
                          second=0, microsecond=0)
        if end <= start:
            end += timedelta(days=1)
        return start, end

    probe = now
    for _ in range(8):  # at most a week ahead
        if CALL_DAYS_SET and probe.weekday() not in CALL_DAYS_SET:
            probe = (probe + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            continue
        start, end = _window_for(probe)
        if now < start:
            delay = (start - now).total_seconds()
            logging.info("Outside call window; sleeping %.0fs until %s",
                         delay, start.strftime("%Y-%m-%d %H:%M"))
            time.sleep(delay)
            return True
        if start <= now < end:
            return False
        probe = (probe + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
    return False


def _should_stop() -> bool:
    try:
        return STOP_FILE.exists()
    except Exception:
        return False


def _maybe_mark_progress(number: str, phase: str):
    """
    phase: 'attempt' | 'queued' | 'ended' | 'failed' | 'skipped'
    Modes:
      - on_attempt: mark on any phase
      - on_queue:   mark only on 'queued' or 'skipped'
      - on_end:     mark only on 'ended'
    If OUTBOUND_RETRY_ONLY_FAILED is True, never mark on 'failed'.
    """
    if 'IGNORE_PROGRESS' in globals() and IGNORE_PROGRESS:
        return
    if phase == 'failed' and OUTBOUND_RETRY_ONLY_FAILED:
        return
    mode = OUTBOUND_PROGRESS_MODE
    if mode == 'on_attempt':
        _append_progress(OUTBOUND_PROGRESS_FILE, number)
    elif mode == 'on_queue':
        if phase in ('queued', 'skipped'):
            _append_progress(OUTBOUND_PROGRESS_FILE, number)
    elif mode == 'on_end':
        if phase == 'ended':
            _append_progress(OUTBOUND_PROGRESS_FILE, number)
    else:
        if phase in ('queued', 'skipped'):
            _append_progress(OUTBOUND_PROGRESS_FILE, number)


def _append_feedback_row(row: Dict[str, Any]) -> None:
    """Persist a lightweight CSV row with what happened on the call."""
    if not row:
        return
    try:
        CALL_FEEDBACK_FILE.parent.mkdir(parents=True, exist_ok=True)
        fieldnames = [
            "call_id",
            "call_sid",
            "phone_number",
            "status",
            "disposition",
            "summary",
            "hangup_reason",
            "recording_url",
            "transcript_path",
            "conversation_log_path",
            "duration_seconds",
            "customer_reply_count",
            "assistant_reply_count",
            "transcript_collected_at",
            "ended",
        ]
        write_header = not CALL_FEEDBACK_FILE.exists()
        with CALL_FEEDBACK_FILE.open("a", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=fieldnames)
            if write_header:
                writer.writeheader()
            writer.writerow({k: row.get(k) for k in fieldnames})
    except Exception as exc:
        logging.warning("Failed to write call feedback for %s: %s",
                        row.get("phone_number"), exc)


def poll_call_status(call_id: str,
                     interval: float = STATUS_POLL_INTERVAL,
                     timeout: float = STATUS_POLL_TIMEOUT) -> Optional[dict]:
    """Polls Vapi for call status until a terminal state or timeout.
    Returns final JSON when available; otherwise None.
    """
    if not call_id:
        return None
    terminal = {
        'completed', 'failed', 'canceled', 'cancelled', 'ended', 'no-answer',
        'busy', 'not-answered', 'finished', 'hangup', 'disconnected'
    }
    url = f"{CALL_STATUS_URL}/{call_id}"
    start = time.time()
    last = None
    try:
        while time.time() - start < timeout:
            try:
                r = _session.get(url, headers=HEADERS, timeout=20)
                r.raise_for_status()
                data = r.json()
            except Exception as e:
                logging.warning("Status poll error for %s: %s", call_id, e)
                time.sleep(interval)
                continue
            status = str(data.get('status') or '').lower()
            if status and status != last:
                logging.info("Call %s status → %s", call_id, status)
                last = status
            if status in terminal:
                logging.info("Final call status for %s → %s", call_id, status)
                return data
            time.sleep(interval)
    except KeyboardInterrupt:
        raise
    except Exception as e:
        logging.warning("Status poll aborted for %s: %s", call_id, e)
    logging.warning("Status poll timeout for %s after %.0fs", call_id, timeout)
    return None


def poll_call_status2(call_id: str,
                      interval: float = STATUS_POLL_INTERVAL,
                      timeout: float = STATUS_POLL_TIMEOUT) -> Tuple[bool, Optional[dict]]:
    """Poll for status (and transcript fallback) until terminal/timeout.

    Returns a tuple of (ended, final_status_dict). When transcript fallback
    triggers, the status dict may be None.
    """
    if not call_id:
        return False, None
    terminal = {
        'completed', 'failed', 'canceled', 'cancelled', 'ended', 'no-answer',
        'busy', 'not-answered', 'finished', 'hangup', 'disconnected'
    }
    status_url = f"{CALL_STATUS_URL}/{call_id}"
    transcript_url = f"{CALL_STATUS_URL}/{call_id}/transcript"
    start = time.time()
    last = None
    last_data: Optional[dict] = None
    try:
        time.sleep(min(interval, 2.0))
        while time.time() - start < timeout:
            try:
                r = _session.get(status_url, headers=HEADERS, timeout=20)
                if r.status_code == 404:
                    t = _session.get(
                        transcript_url, headers=HEADERS, timeout=10)
                    if t.status_code == 200:
                        logging.info(
                            "Transcript available for %s -> treating as ended", call_id)
                        return True, last_data
                    time.sleep(interval)
                    continue
                r.raise_for_status()
                data = r.json()
                last_data = data
            except requests.HTTPError as e:
                logging.info("Status poll HTTP %s for %s; retrying", getattr(
                    e.response, 'status_code', '?'), call_id)
                time.sleep(interval)
                continue
            except Exception as e:
                logging.info(
                    "Status poll error for %s: %s; retrying", call_id, e)
                time.sleep(interval)
                continue
            status = str(data.get('status') or '').lower()
            if status and status != last:
                logging.info("Call %s status -> %s", call_id, status)
                last = status
            if status in terminal:
                logging.info("Final call status for %s -> %s", call_id, status)
                return True, data
            time.sleep(interval)
    except KeyboardInterrupt:
        raise
    except Exception as e:
        logging.warning("Status poll aborted for %s: %s", call_id, e)
    logging.warning("Status poll timeout for %s after %.0fs", call_id, timeout)
    return False, last_data


def _log_call_outcome(call_id: Optional[str], payload: Optional[dict]) -> Optional[Dict[str, Any]]:
    """Log a concise summary from the final call payload and return parsed details."""
    if payload is None:
        if call_id:
            logging.warning(
                "Call %s ended but no final payload was retrieved", call_id)
        else:
            logging.warning("Call ended but no final payload was retrieved")
        return None

    provider_details = payload.get("phoneCallProviderDetails") or {}
    transport = payload.get("transport") or {}

    status = payload.get("status")
    provider = payload.get("phoneCallProvider") or payload.get(
        "provider") or transport.get("provider")
    provider_status = (
        provider_details.get("status")
        or provider_details.get("state")
        or transport.get("status")
    )
    hangup = (
        payload.get("hangupReason")
        or payload.get("endedReason")
        or payload.get("endReason")
        or provider_details.get("hangupReason")
        or provider_details.get("reason")
        or transport.get("hangupReason")
        or transport.get("reason")
    )
    error = (
        payload.get("error")
        or provider_details.get("error")
        or provider_details.get("message")
        or transport.get("error")
    )

    logging.info(
        "Call %s outcome: status=%s provider=%s provider_status=%s hangup=%s error=%s",
        call_id or "?",
        status or "?",
        provider or "?",
        provider_status or "?",
        hangup or "?",
        error or "?",
    )

    try:
        logging.debug("Call %s final payload: %s",
                      call_id or "?", json.dumps(payload))
    except Exception:
        logging.debug(
            "Call %s final payload could not be serialized", call_id or "?")

    return {
        "status": status,
        "provider": provider,
        "provider_status": provider_status,
        "hangup_reason": hangup,
        "error": error,
        "summary": payload.get("summary") or payload.get("callSummary"),
        "recording_url": payload.get("recordingUrl") or payload.get("recordingURL"),
        "ended_reason": payload.get("endedReason") or payload.get("endReason") or payload.get("statusReason"),
        "duration_seconds": payload.get("durationSeconds") or payload.get("duration"),
        "cost": payload.get("cost"),
    }
# ── Env validation ────────────────────────────────────────────────────────


def _require_env():
    missing = []
    if not VAPI_API_KEY:
        missing.append("VAPI_API_KEY")
    if missing:
        raise SystemExit(f"? Missing required env vars: {', '.join(missing)}")


_require_env()


def _require_outbound_env() -> None:
    missing = []
    if not ASSISTANT_ID:
        missing.append("ASSISTANT_ID")
    if not PHONE_NUMBER_ID:
        missing.append("PHONE_NUMBER_ID")
    if missing:
        raise SystemExit(
            f"? Missing required env vars for outbound mode: {', '.join(missing)}"
        )

HEADERS = {
    "Authorization": f"Bearer {VAPI_API_KEY}",
    "Content-Type": "application/json",
}

# HTTP session with retries/backoff (handles 429/5xx)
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


_LEAD_STATUS_ALIAS = {
    "not called": "Not Called",
    "new": "Not Called",
    "called - no answer": "Called - No Answer",
    "no answer": "Called - No Answer",
    "called - not interested": "Called - Not Interested",
    "not interested": "Called - Not Interested",
    "called - gatekeeper": "Called - Gatekeeper",
    "gatekeeper": "Called - Gatekeeper",
    "called - callback requested": "Called - Callback Requested",
    "callback requested": "Called - Callback Requested",
    "called - booked": "Called - Booked",
    "booked": "Called - Booked",
    "called - do not call": "Called - Do Not Call",
    "do not call": "Called - Do Not Call",
    "dnc": "Called - Do Not Call",
    "called - bad number": "Called - Bad Number",
    "bad number": "Called - Bad Number",
}
_LEAD_STATUSES_SKIP_DIAL = {
    "Called - Booked",
    "Called - Do Not Call",
    "Called - Not Interested",
    "Called - Bad Number",
    "Called - Callback Requested",
}
_DNC_SUPPRESSION_CACHE: Optional[set] = None
_CALL_ATTEMPTS_CACHE: Optional[Dict[str, int]] = None


def _normalize_lead_status(raw_value: Any) -> Optional[str]:
    if raw_value is None:
        return None
    text = str(raw_value).strip()
    if not text:
        return None
    key = re.sub(r"\s+", " ", text.replace("_", " ").replace("/", " ").replace(":", " ").strip().lower())
    return _LEAD_STATUS_ALIAS.get(key)


def _row_value(row: Dict[str, Any], *keys: str) -> Optional[str]:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _phone_digits(value: Optional[str]) -> str:
    if not value:
        return ""
    return re.sub(r"\D", "", str(value))


def _phone_key(value: Optional[str]) -> str:
    digits = _phone_digits(value)
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("353") and len(digits) > 9:
        return digits
    if digits.startswith("0") and len(digits) >= 9:
        return "353" + digits[1:]
    return digits


def _dnc_text_hit(*values: Any) -> bool:
    text = " ".join(str(v or "") for v in values).lower()
    return any(
        token in text
        for token in (
            "do not call",
            "dnc",
            "remove me",
            "remove us",
            "take me off",
            "take us off",
            "stop calling",
            "dont call",
            "don't call",
            "unsubscribe",
        )
    )


def _load_dnc_suppression_keys() -> set:
    global _DNC_SUPPRESSION_CACHE
    if _DNC_SUPPRESSION_CACHE is not None:
        return _DNC_SUPPRESSION_CACHE
    keys: set = set()
    conn = sqlite3.connect(ACTION_STORE.db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT phone_number, disposition, callback_reason, summary FROM call_summaries
            UNION ALL
            SELECT phone_number, '' AS disposition, notes AS callback_reason, summary FROM call_logs
            """
        ).fetchall()
        for row in rows:
            phone = _phone_key(row["phone_number"])
            if not phone:
                continue
            if _dnc_text_hit(row["disposition"], row["callback_reason"], row["summary"]):
                keys.add(phone)
    except Exception as exc:
        logging.warning("Failed loading DNC suppression keys: %s", exc)
    finally:
        conn.close()
    _DNC_SUPPRESSION_CACHE = keys
    return keys


def _load_call_attempts_by_phone() -> Dict[str, int]:
    global _CALL_ATTEMPTS_CACHE
    if _CALL_ATTEMPTS_CACHE is not None:
        return _CALL_ATTEMPTS_CACHE
    counts: Dict[str, int] = {}
    conn = sqlite3.connect(ACTION_STORE.db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT COALESCE(NULLIF(customer_number, ''), phone_number) AS dialed, COUNT(1) AS attempts
            FROM call_logs
            GROUP BY COALESCE(NULLIF(customer_number, ''), phone_number)
            """
        ).fetchall()
        for row in rows:
            key = _phone_key(row["dialed"])
            if key:
                counts[key] = int(row["attempts"] or 0)
    except Exception as exc:
        logging.warning("Failed loading call attempts: %s", exc)
    finally:
        conn.close()
    _CALL_ATTEMPTS_CACHE = counts
    return counts


def _should_dial_row(row: Dict[str, Any], row_number: int) -> bool:
    raw_status = _row_value(row, "Call Status", "call_status", "status")
    status = _normalize_lead_status(raw_status)
    if raw_status and status is None:
        logging.warning("Unknown lead status on row %d: %s", row_number, raw_status)
    if status in _LEAD_STATUSES_SKIP_DIAL:
        logging.info("Skipping row %d due to lead status '%s'", row_number, status)
        return False
    notes_blob = " ".join(
        str(_row_value(row, "Notes", "notes", "Outcome Notes", "outcome_notes", "Callback Reason", "callback_reason") or "")
        for _ in [0]
    )
    if _dnc_text_hit(raw_status, notes_blob):
        logging.info("Skipping row %d due to DNC text in status/notes", row_number)
        return False
    next_action = (_row_value(row, "Next Action", "next_action") or "").strip().lower()
    if next_action in {"close", "do not call", "dnc", "booked"}:
        logging.info("Skipping row %d due to next action '%s'", row_number, next_action)
        return False
    return True

# ── CSV loader ────────────────────────────────────────────────────────────


def load_numbers(csv_file: str) -> Generator[str, None, None]:
    seen = set()
    try:
        with open(csv_file, newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if "phone" not in (reader.fieldnames or []):
                raise SystemExit(
                    f"❌ CSV must have a 'phone' header. Found: {reader.fieldnames}")
            for i, row in enumerate(reader, start=2):
                raw = (row.get("phone") or "").strip()
                if not raw:
                    logging.warning(
                        "Skipping blank phone field on row %d → %s", i, row)
                    continue
                if not _should_dial_row(row, i):
                    continue
                # Normalize based on DIAL_FORMAT
                normalized = None
                if DIAL_FORMAT == "e164":
                    s = re.sub(r"[^\d+]", "", raw)  # drop spaces/dashes/brackets
                    if s.startswith("+"):
                        normalized = s
                    elif s.startswith("00"):
                        normalized = "+" + s[2:]
                    else:
                        digits = re.sub(r"\D", "", s)
                        if digits:
                            if digits.startswith("353"):
                                normalized = "+" + digits
                            elif digits.startswith("0"):
                                normalized = "+353" + digits[1:]
                else:
                    # goldfish (00353…)
                    normalized = to_goldfish(raw)
                # Validate
                is_valid = False
                if normalized:
                    if DIAL_FORMAT == "e164":
                        is_valid = bool(re.fullmatch(
                            r"\+\d{8,15}", normalized))
                    else:
                        is_valid = is_valid_goldfish(normalized)
                if not normalized or not is_valid:
                    logging.warning(
                        "Skipping invalid number on row %d: %s", i, raw)
                    continue
                normalized_key = _phone_key(normalized)
                if normalized_key in _load_dnc_suppression_keys():
                    logging.info("Skipping DNC-suppressed number on row %d: %s", i, normalized)
                    continue
                attempts = _load_call_attempts_by_phone().get(normalized_key, 0)
                if attempts >= max(1, int(MAX_RETRY_ATTEMPTS)):
                    logging.info(
                        "Skipping number on row %d due to retry cap (%d/%d): %s",
                        i,
                        attempts,
                        max(1, int(MAX_RETRY_ATTEMPTS)),
                        normalized,
                    )
                    continue
                if normalized in seen:
                    logging.info("Skipping duplicate: %s", normalized)
                    continue
                seen.add(normalized)
                yield normalized
    except FileNotFoundError:
        raise SystemExit(f"❌ CSV not found: {csv_file}")

# ── Helpers for voice overrides ───────────────────────────────────────────


def _nz_str(x) -> Optional[str]:
    return x.strip() if isinstance(x, str) and x.strip() else None


def _maybe_float(x: Optional[str]):
    if x is None or x == "":
        return None
    try:
        return float(x)
    except Exception:
        return None


def _first_not_none(*values):
    for value in values:
        if value is not None:
            return value
    return None


def _coerce_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    if isinstance(value, (int, float)):
        return value != 0
    return bool(value)


def _load_tone_profiles() -> dict:
    global _TONE_PROFILES_CACHE
    if _TONE_PROFILES_CACHE is not None:
        return _TONE_PROFILES_CACHE
    try:
        with VAPI_TONE_PROFILE_FILE.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
            if isinstance(data, dict):
                _TONE_PROFILES_CACHE = data
            else:
                logging.warning(
                    "Tone profile file %s must contain a JSON object", VAPI_TONE_PROFILE_FILE)
                _TONE_PROFILES_CACHE = {}
    except FileNotFoundError:
        logging.debug(
            "Tone profile file %s not found; continuing without presets", VAPI_TONE_PROFILE_FILE)
        _TONE_PROFILES_CACHE = {}
    except Exception as exc:
        logging.warning("Failed to load tone profiles from %s: %s",
                        VAPI_TONE_PROFILE_FILE, exc)
        _TONE_PROFILES_CACHE = {}
    return _TONE_PROFILES_CACHE


def _resolve_tone_profile():
    name = (VAPI_VOICE_TONE_PROFILE or "").strip()
    if not name:
        return None, {}
    profiles = _load_tone_profiles()
    for key, value in profiles.items():
        if isinstance(key, str) and key.lower() == name.lower():
            if isinstance(value, dict):
                return key, value
            logging.warning(
                "Tone profile '%s' in %s must be a JSON object", key, VAPI_TONE_PROFILE_FILE)
            return key, {}
    available = ', '.join(sorted(k for k in profiles.keys()
                          if isinstance(k, str))) or 'none'
    logging.warning("Tone profile '%s' not found in %s (available: %s)",
                    name, VAPI_TONE_PROFILE_FILE, available)
    return None, {}


def _build_voice_overrides() -> Optional[dict]:
    """
    Build per-call voice overrides. Tone profiles merge with env overrides and may supply voiceId.
    Returns None when no voiceId can be resolved so the assistant default voice is used.
    """
    profile_name, profile = _resolve_tone_profile()
    profile = dict(profile) if isinstance(profile, dict) else {}

    voice_id = _nz_str(VAPI_VOICE_ID or profile.get("voiceId") or "")
    if not voice_id:
        return None

    provider_raw = profile.get("provider") or VAPI_VOICE_PROVIDER or "11labs"
    provider = (provider_raw or "").strip()
    provider_lc = provider.lower()
    voice: dict = {
        "provider": provider_lc if provider_lc in ("11labs", "elevenlabs", "eleven", "openai", "azure", "playht", "cartesia") else provider,
        "voiceId": voice_id,
    }

    model = _nz_str(VAPI_VOICE_MODEL or profile.get("model") or "")
    if model:
        voice["model"] = model

    if provider_lc in ("11labs", "elevenlabs", "eleven"):
        speed = _first_not_none(_maybe_float(VAPI_VOICE_SPEED), _maybe_float(
            profile.get("speed")), _maybe_float(profile.get("speedModifier")))
        if speed is not None and 0.5 <= speed <= 2.0:
            voice["speed"] = speed
        auto_mode = profile.get("autoMode")
        voice["autoMode"] = _coerce_bool(
            auto_mode) if auto_mode is not None else bool(VAPI_VOICE_AUTOMODE)
        stability = _first_not_none(_maybe_float(
            VAPI_VOICE_STABILITY), _maybe_float(profile.get("stability")))
        if stability is not None:
            voice["stability"] = stability
        similarity = _first_not_none(
            _maybe_float(VAPI_VOICE_SIMILARITY),
            _maybe_float(profile.get("similarityBoost")),
            _maybe_float(profile.get("similarity")),
        )
        if similarity is not None:
            voice["similarityBoost"] = similarity
        style = _first_not_none(_maybe_float(
            VAPI_VOICE_STYLE), _maybe_float(profile.get("style")))
        if style is not None:
            voice["style"] = style
        if VAPI_VOICE_SPEAKER_BOOST in ("0", "1"):
            voice["useSpeakerBoost"] = (VAPI_VOICE_SPEAKER_BOOST == "1")
        elif "useSpeakerBoost" in profile:
            voice["useSpeakerBoost"] = _coerce_bool(
                profile.get("useSpeakerBoost"))
    else:
        extra = profile.get("voiceSettings")
        if isinstance(extra, dict):
            for key, value in extra.items():
                if key not in ("description", "notes"):
                    voice[key] = value

    for key in ("emotion", "stylePreset", "pitch", "timbre", "tone"):
        if key in profile and key not in voice:
            voice[key] = profile[key]

    if profile_name:
        description = profile.get("description") or profile.get("notes")
        if description:
            logging.info("Tone profile '%s': %s", profile_name, description)
        else:
            logging.info("Tone profile '%s' applied", profile_name)

    return voice


def _load_assistant_system_prompt() -> str:
    if ASSISTANT_SYSTEM_PROMPT:
        tz_name = GOOGLE_CALENDAR_TIMEZONE or CALLBACK_TIMEZONE or "Europe/Dublin"
        content = _strip_runtime_date_anchor(ASSISTANT_SYSTEM_PROMPT)
        return f"{_runtime_date_anchor_line(tz_name)}\n\n{content}"
    if not ASSISTANT_SYSTEM_PROMPT_FILE:
        return ""
    try:
        prompt_path = Path(ASSISTANT_SYSTEM_PROMPT_FILE)
        text = prompt_path.read_text(encoding="utf-8").strip()
        if text:
            tz_name = GOOGLE_CALENDAR_TIMEZONE or CALLBACK_TIMEZONE or "Europe/Dublin"
            content = _strip_runtime_date_anchor(text)
            return f"{_runtime_date_anchor_line(tz_name)}\n\n{content}"
    except Exception as exc:
        logging.warning(
            "Failed to load assistant system prompt from %s: %s",
            ASSISTANT_SYSTEM_PROMPT_FILE,
            exc,
        )
    return ""


# ── Vapi call helpers ─────────────────────────────────────────────────────


def _runtime_date_anchor_line(timezone_name: str) -> str:
    now_utc = datetime.now(timezone.utc)
    localized = now_utc
    resolved_tz = timezone_name or "UTC"
    if ZoneInfo and timezone_name:
        try:
            localized = now_utc.astimezone(ZoneInfo(timezone_name))
        except Exception:
            resolved_tz = "UTC"
    else:
        resolved_tz = "UTC"
    return (
        "RUNTIME DATE ANCHOR (authoritative): "
        f"Current date/time is {localized.strftime('%A, %B %d, %Y %H:%M')} {resolved_tz}. "
        "Resolve relative dates from this anchor and never use past years for booking."
    )


def _strip_runtime_date_anchor(text: str) -> str:
    if not text:
        return ""
    lines = text.splitlines()
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx < len(lines) and lines[idx].strip().startswith("RUNTIME DATE ANCHOR (authoritative):"):
        idx += 1
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
        return "\n".join(lines[idx:]).strip()
    return text.strip()


def _load_prompt_for_sync() -> str:
    prompt_path = Path(SYNC_VAPI_PROMPT_FILE)
    try:
        text = prompt_path.read_text(encoding="utf-8").strip()
    except Exception as exc:
        raise RuntimeError(f"Unable to read prompt file '{prompt_path}': {exc}") from exc
    if not text:
        raise RuntimeError(f"Prompt file '{prompt_path}' is empty.")
    if SYNC_VAPI_PROMPT_DATE_ANCHOR:
        tz_name = GOOGLE_CALENDAR_TIMEZONE or CALLBACK_TIMEZONE or "Europe/Dublin"
        content = _strip_runtime_date_anchor(text)
        return f"{_runtime_date_anchor_line(tz_name)}\n\n{content}"
    return text


def _sync_vapi_prompt_on_start_if_enabled() -> Tuple[bool, Optional[str]]:
    if not SYNC_VAPI_PROMPT_ON_START:
        return True, None
    if not VAPI_API_KEY or not ASSISTANT_ID:
        return False, "VAPI_API_KEY or ASSISTANT_ID is missing."

    try:
        prompt_text = _load_prompt_for_sync()
    except Exception as exc:
        return False, str(exc)

    assistant_url = f"https://api.vapi.ai/assistant/{ASSISTANT_ID}"
    try:
        get_resp = _session.get(assistant_url, headers=HEADERS, timeout=20)
        get_resp.raise_for_status()
        assistant_payload = get_resp.json()
        if not isinstance(assistant_payload, dict):
            return False, "Unexpected assistant payload format from Vapi."

        model = assistant_payload.get("model")
        if not isinstance(model, dict):
            model = {}
        messages = model.get("messages")
        if not isinstance(messages, list):
            messages = []

        # Keep non-system messages as-is, and replace all system prompts
        # with one authoritative system prompt to avoid mixed old/new scripts.
        retained_messages: List[Dict[str, Any]] = []
        for message in messages:
            if not isinstance(message, dict):
                continue
            role = str(message.get("role") or "").strip().lower()
            if role == "system":
                continue
            retained_messages.append(message)

        model["messages"] = [{"role": "system", "content": prompt_text}, *retained_messages]

        patch_resp = _session.patch(
            assistant_url,
            headers=HEADERS,
            json={"model": model},
            timeout=20,
        )
        patch_resp.raise_for_status()
        logging.info(
            "Synced Vapi assistant prompt from %s with runtime date anchor.",
            SYNC_VAPI_PROMPT_FILE,
        )
        return True, None
    except Exception as exc:
        return False, str(exc)


def call_vapi(phone_number: str) -> Optional[dict]:
    voice_overrides = _build_voice_overrides()
    system_prompt = _load_assistant_system_prompt()

    payload = {
        "assistantId": ASSISTANT_ID,          # UUID
        "phoneNumberId": PHONE_NUMBER_ID,     # BYO SIP phone-number id
        "customer": {
            "number": phone_number,           # format depends on DIAL_FORMAT
            "numberE164CheckEnabled": True if DIAL_FORMAT == "e164" else False,
        },
    }
    metadata: Dict[str, Any] = {}
    if CALL_METADATA_INCLUDE_NUMBER:
        metadata["customer_number"] = phone_number
        metadata["dial_format"] = DIAL_FORMAT
    if metadata:
        payload["metadata"] = metadata

    assistant_overrides: Dict[str, Any] = {}
    if voice_overrides:
        assistant_overrides["voice"] = voice_overrides
        try:
            logging.info("🎛️ Voice overrides → %s",
                         json.dumps({"voice": voice_overrides}))
        except Exception:
            pass
    else:
        logging.info(
            "🎛️ Voice overrides omitted (no VAPI_VOICE_ID) → using assistant default voice")
    if system_prompt:
        assistant_overrides["systemPrompt"] = system_prompt
        logging.info("🧠 Assistant system prompt override enabled")
    if assistant_overrides:
        payload["assistantOverrides"] = assistant_overrides

    try:
        try:
            resp = _session.post(API_URL, headers=HEADERS,
                                 json=payload, timeout=20)
            resp.raise_for_status()
        except requests.HTTPError as exc:
            body = exc.response.text.lower() if exc.response is not None and exc.response.text else ""
            if (
                payload.get("assistantOverrides")
                and "systemprompt should not exist" in body
            ):
                logging.error(
                    "PROMPT_OVERRIDE_REJECTED: Vapi rejected assistantOverrides.systemPrompt for %s.",
                    phone_number,
                )
                logging.error(
                    "PROMPT_OVERRIDE_REJECTED: Falling back to dashboard assistant prompt for this call."
                )
                logging.error(
                    "PROMPT_OVERRIDE_REJECTED: Check Vapi assistant config and keep prompts aligned."
                )
                if REQUIRE_PROMPT_OVERRIDE:
                    logging.error(
                        "PROMPT_OVERRIDE_REJECTED: REQUIRE_PROMPT_OVERRIDE=1 so call creation is aborted for safety."
                    )
                    return None
                logging.warning(
                    "Retrying %s without prompt override because REQUIRE_PROMPT_OVERRIDE=0",
                    phone_number,
                )
                payload.get("assistantOverrides", {}).pop("systemPrompt", None)
                if not payload.get("assistantOverrides"):
                    payload.pop("assistantOverrides", None)
                resp = _session.post(API_URL, headers=HEADERS,
                                     json=payload, timeout=20)
                resp.raise_for_status()
            else:
                raise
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

# ── Event archiving ───────────────────────────────────────────────────────


def _event_sink_for(call_sid: Optional[str]):
    EVENTS_DIR.mkdir(parents=True, exist_ok=True)
    fname = (call_sid or "unknown") + ".jsonl"
    path = EVENTS_DIR / fname

    def write_line(obj):
        try:
            with path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        except Exception as e:
            logging.warning("Failed to write event: %s", e)
    return write_line


def _extract_tool_invocation(obj: Dict[str, Any]) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    candidate: Optional[Dict[str, Any]] = None
    if isinstance(obj, dict):
        if "tool" in obj and isinstance(obj["tool"], dict):
            candidate = obj["tool"]
        elif "toolCall" in obj and isinstance(obj["toolCall"], dict):
            candidate = obj["toolCall"]
        elif "tool_call" in obj and isinstance(obj["tool_call"], dict):
            candidate = obj["tool_call"]
        elif obj.get("type") in {"tool", "tool_call", "toolCall"}:
            candidate = obj
        elif "function_call" in obj and isinstance(obj.get("function_call"), dict):
            candidate = obj["function_call"]
        elif obj.get("type") in {"function_call", "functionCall"}:
            candidate = obj
    if not candidate:
        return None, None
    name = candidate.get("name") or candidate.get(
        "toolName") or candidate.get("id")
    arguments = candidate.get("arguments") or candidate.get(
        "args") or candidate.get("parameters") or candidate.get("payload")
    if arguments is None and isinstance(candidate.get("data"), dict):
        arguments = candidate["data"]
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except Exception:
            arguments = {"value": arguments}
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        arguments = {"value": arguments}
    return name, arguments


def _calendar_timezone_hint(payload: Optional[Dict[str, Any]] = None) -> str:
    if isinstance(payload, dict):
        tz_value = payload.get("timezone") or payload.get("time_zone") or payload.get("tz")
        if isinstance(tz_value, str) and tz_value.strip():
            return tz_value.strip()
    return GOOGLE_CALENDAR_TIMEZONE or CALLBACK_TIMEZONE or "UTC"


def _attach_timezone(dt: datetime, timezone_hint: str) -> datetime:
    if dt.tzinfo is not None:
        return dt
    if ZoneInfo and timezone_hint:
        try:
            return dt.replace(tzinfo=ZoneInfo(timezone_hint))
        except Exception:
            pass
    return dt.replace(tzinfo=timezone.utc)


def _parse_duration_minutes(raw_value: Any, default: int) -> int:
    if raw_value is None:
        return default
    if isinstance(raw_value, (int, float)):
        minutes = int(raw_value)
    elif isinstance(raw_value, str):
        match = re.search(r"-?\d+", raw_value)
        minutes = int(match.group(0)) if match else default
    else:
        minutes = default
    if minutes <= 0:
        return default
    return minutes


def _parse_tool_datetime(value: Any, timezone_hint: Optional[str] = None) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt: Optional[datetime]
    try:
        dt = datetime.fromisoformat(text)
    except Exception:
        dt = None
    if dt is None and date_parser is not None:
        try:
            dt = date_parser.parse(text)
        except Exception:
            dt = None
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = _attach_timezone(dt, timezone_hint or _calendar_timezone_hint())
    return dt.astimezone(timezone.utc)


def _to_local_datetime(dt_utc: datetime, timezone_hint: str) -> datetime:
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    if ZoneInfo and timezone_hint:
        try:
            return dt_utc.astimezone(ZoneInfo(timezone_hint))
        except Exception:
            pass
    return dt_utc.astimezone(timezone.utc)


def _extract_datetime_year(text: str) -> Optional[int]:
    if not isinstance(text, str):
        return None
    m = re.search(r"\b(19|20)\d{2}\b", text)
    if not m:
        return None
    try:
        return int(m.group(0))
    except Exception:
        return None


def _validate_payload_year_not_past(
    payload: Dict[str, Any],
    timezone_hint: str,
) -> Optional[str]:
    local_now = _to_local_datetime(datetime.now(timezone.utc), timezone_hint)
    current_year = local_now.year
    datetime_keys = (
        "start",
        "start_time",
        "start_datetime",
        "startDateTime",
        "end",
        "end_time",
        "end_datetime",
        "endDateTime",
        "when",
        "date",
    )
    for key in datetime_keys:
        value = payload.get(key)
        if not isinstance(value, str):
            continue
        year = _extract_datetime_year(value)
        if year is None:
            continue
        if year < current_year:
            return (
                f"Payload field '{key}' includes past year {year} (current year {current_year}) "
                f"for timezone {timezone_hint}."
            )
    return None


def _validate_future_booking_datetime(
    start_dt_utc: datetime,
    timezone_hint: str,
) -> Optional[str]:
    local_start = _to_local_datetime(start_dt_utc, timezone_hint)
    local_now = _to_local_datetime(datetime.now(timezone.utc), timezone_hint)
    if local_start.year < local_now.year:
        return (
            f"past_year|Resolved year {local_start.year} is in the past for timezone {timezone_hint} "
            f"(current year {local_now.year})."
        )
    if local_start < local_now:
        return (
            f"past_datetime|Resolved datetime {local_start.isoformat()} is in the past for timezone {timezone_hint} "
            f"(now {local_now.isoformat()})."
        )
    return None


def _collect_payload_text(payload: Dict[str, Any]) -> str:
    parts: list[str] = []
    for key, value in payload.items():
        if key in {"notes", "reason", "summary", "raw", "value", "date", "day", "requested_day", "preferred_day"}:
            if isinstance(value, str) and value.strip():
                parts.append(value.strip().lower())
        elif isinstance(value, str):
            text = value.strip().lower()
            if len(text) <= 40:
                parts.append(text)
    return " | ".join(parts)


def _validate_requested_date_hints(
    payload: Dict[str, Any],
    start_dt_utc: datetime,
    timezone_hint: str,
) -> Optional[str]:
    text = _collect_payload_text(payload)
    if not text:
        return None

    local_start = _to_local_datetime(start_dt_utc, timezone_hint)
    local_today = _to_local_datetime(datetime.now(timezone.utc), timezone_hint).date()

    if "tomorrow" in text:
        expected = local_today + timedelta(days=1)
        if local_start.date() != expected:
            return (
                f"requested 'tomorrow' but start date resolved to {local_start.date().isoformat()} "
                f"(expected {expected.isoformat()})"
            )

    weekday_map = {
        "monday": 0, "mon": 0,
        "tuesday": 1, "tue": 1, "tues": 1,
        "wednesday": 2, "wed": 2,
        "thursday": 3, "thu": 3, "thurs": 3,
        "friday": 4, "fri": 4,
        "saturday": 5, "sat": 5,
        "sunday": 6, "sun": 6,
    }
    for token, weekday in weekday_map.items():
        if re.search(rf"\b{re.escape(token)}\b", text):
            if local_start.weekday() != weekday:
                return (
                    f"requested weekday '{token}' but start date resolves to "
                    f"{local_start.strftime('%A %Y-%m-%d')}"
                )

            # "this Thursday" should be close, not months away.
            if re.search(rf"\bthis\s+{re.escape(token)}\b", text):
                delta_days = (local_start.date() - local_today).days
                if delta_days < 0 or delta_days > 7:
                    return (
                        f"requested 'this {token}' but resolved date is {local_start.date().isoformat()} "
                        f"({delta_days} days from today)"
                    )
            break

    month_map = {
        "january": 1, "jan": 1,
        "february": 2, "feb": 2,
        "march": 3, "mar": 3,
        "april": 4, "apr": 4,
        "may": 5,
        "june": 6, "jun": 6,
        "july": 7, "jul": 7,
        "august": 8, "aug": 8,
        "september": 9, "sep": 9, "sept": 9,
        "october": 10, "oct": 10,
        "november": 11, "nov": 11,
        "december": 12, "dec": 12,
    }
    for token, month in month_map.items():
        if re.search(rf"\b{re.escape(token)}\b", text):
            if local_start.month != month:
                return (
                    f"requested month '{token}' but start date resolves to "
                    f"{local_start.strftime('%B %Y-%m-%d')}"
                )
            break
    return None


def _load_calendar_entries() -> list:
    try:
        if not CALENDAR_FILE.exists():
            return []
        with CALENDAR_FILE.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, list):
            return data
    except Exception as exc:
        logging.warning("Failed to load calendar file %s: %s", CALENDAR_FILE, exc)
    return []


def _save_calendar_entries(entries: list) -> None:
    CALENDAR_FILE.parent.mkdir(parents=True, exist_ok=True)
    with CALENDAR_FILE.open("w", encoding="utf-8") as fh:
        json.dump(entries, fh, ensure_ascii=False, indent=2)


def _calendar_overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def _calendar_conflicts_with_buffer(
    requested_start: datetime,
    requested_end: datetime,
    existing_start: datetime,
    existing_end: datetime,
    buffer_minutes: int,
) -> bool:
    buffer_delta = timedelta(minutes=max(0, int(buffer_minutes)))
    return _calendar_overlaps(
        requested_start,
        requested_end,
        existing_start - buffer_delta,
        existing_end + buffer_delta,
    )


def _to_rfc3339_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _to_timezone_iso(dt: datetime, timezone_name: str) -> Tuple[str, str]:
    if ZoneInfo and timezone_name:
        try:
            localized = dt.astimezone(ZoneInfo(timezone_name))
            return localized.isoformat(), timezone_name
        except Exception:
            pass
    return dt.astimezone(timezone.utc).isoformat(), "UTC"


def _google_meet_conference_request() -> Dict[str, Any]:
    request_id = f"meet_{int(time.time())}_{random.randint(1000, 9999)}"
    return {
        "createRequest": {
            "requestId": request_id,
            "conferenceSolutionKey": {"type": "hangoutsMeet"},
        }
    }


def _extract_google_meet_link(created_event: Dict[str, Any]) -> Optional[str]:
    link = created_event.get("hangoutLink")
    if isinstance(link, str) and link.strip():
        return link.strip()
    conference = created_event.get("conferenceData")
    if not isinstance(conference, dict):
        return None
    entry_points = conference.get("entryPoints")
    if not isinstance(entry_points, list):
        return None
    for entry in entry_points:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("entryPointType") or "").lower() != "video":
            continue
        uri = entry.get("uri")
        if isinstance(uri, str) and uri.strip():
            return uri.strip()
    return None


def _create_zoom_meeting(
    topic: str,
    agenda: str,
    start_dt: datetime,
    end_dt: datetime,
    timezone_name: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    missing = [
        name for name, value in (
            ("ZOOM_ACCOUNT_ID", ZOOM_ACCOUNT_ID),
            ("ZOOM_CLIENT_ID", ZOOM_CLIENT_ID),
            ("ZOOM_CLIENT_SECRET", ZOOM_CLIENT_SECRET),
        ) if not value
    ]
    if missing:
        return None, f"Missing Zoom credentials: {', '.join(missing)}"

    duration_minutes = max(1, int((end_dt - start_dt).total_seconds() // 60))
    local_start = _to_local_datetime(start_dt, timezone_name)
    tz_value = timezone_name or "UTC"

    try:
        token_resp = _session.post(
            "https://zoom.us/oauth/token",
            auth=(ZOOM_CLIENT_ID, ZOOM_CLIENT_SECRET),
            params={"grant_type": "account_credentials", "account_id": ZOOM_ACCOUNT_ID},
            timeout=20,
        )
        token_resp.raise_for_status()
        token_data = token_resp.json()
        access_token = token_data.get("access_token")
        if not isinstance(access_token, str) or not access_token.strip():
            return None, f"Zoom token response missing access_token: {token_data}"
    except Exception as exc:
        return None, f"Zoom token request failed: {exc}"

    meeting_payload = {
        "topic": topic[:200],
        "type": 2,
        "start_time": local_start.strftime("%Y-%m-%dT%H:%M:%S"),
        "duration": duration_minutes,
        "timezone": tz_value,
        "agenda": agenda[:2000],
        "settings": {
            "waiting_room": True,
            "join_before_host": False,
        },
    }

    try:
        meeting_resp = _session.post(
            f"https://api.zoom.us/v2/users/{ZOOM_USER_ID}/meetings",
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            json=meeting_payload,
            timeout=20,
        )
        meeting_resp.raise_for_status()
        data = meeting_resp.json()
    except Exception as exc:
        return None, f"Zoom meeting create failed: {exc}"

    join_url = data.get("join_url")
    if not isinstance(join_url, str) or not join_url.strip():
        return None, f"Zoom meeting response missing join_url: {data}"

    return {
        "provider": "zoom",
        "join_url": join_url.strip(),
        "start_url": (data.get("start_url") or "").strip() if isinstance(data.get("start_url"), str) else None,
        "meeting_id": data.get("id"),
        "password": data.get("password"),
    }, None


def _create_teams_meeting(
    topic: str,
    start_dt: datetime,
    end_dt: datetime,
    timezone_name: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    missing = [
        name for name, value in (
            ("TEAMS_TENANT_ID", TEAMS_TENANT_ID),
            ("TEAMS_CLIENT_ID", TEAMS_CLIENT_ID),
            ("TEAMS_CLIENT_SECRET", TEAMS_CLIENT_SECRET),
            ("TEAMS_ORGANIZER_USER", TEAMS_ORGANIZER_USER),
        ) if not value
    ]
    if missing:
        return None, f"Missing Teams credentials: {', '.join(missing)}"

    token_url = f"https://login.microsoftonline.com/{TEAMS_TENANT_ID}/oauth2/v2.0/token"
    token_payload = {
        "client_id": TEAMS_CLIENT_ID,
        "client_secret": TEAMS_CLIENT_SECRET,
        "grant_type": "client_credentials",
        "scope": "https://graph.microsoft.com/.default",
    }
    try:
        token_resp = _session.post(token_url, data=token_payload, timeout=20)
        token_resp.raise_for_status()
        token_data = token_resp.json()
        access_token = token_data.get("access_token")
        if not isinstance(access_token, str) or not access_token.strip():
            return None, f"Teams token response missing access_token: {token_data}"
    except Exception as exc:
        return None, f"Teams token request failed: {exc}"

    local_start = _to_local_datetime(start_dt, timezone_name)
    local_end = _to_local_datetime(end_dt, timezone_name)
    meeting_payload = {
        "subject": topic[:200],
        "startDateTime": local_start.isoformat(),
        "endDateTime": local_end.isoformat(),
    }
    try:
        meeting_resp = _session.post(
            f"https://graph.microsoft.com/v1.0/users/{TEAMS_ORGANIZER_USER}/onlineMeetings",
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            json=meeting_payload,
            timeout=20,
        )
        meeting_resp.raise_for_status()
        data = meeting_resp.json()
    except Exception as exc:
        return None, f"Teams meeting create failed: {exc}"

    join_url = data.get("joinWebUrl")
    if not isinstance(join_url, str) or not join_url.strip():
        return None, f"Teams meeting response missing joinWebUrl: {data}"

    return {
        "provider": "teams",
        "join_url": join_url.strip(),
        "meeting_id": data.get("id"),
    }, None


def _create_external_meeting_link(
    provider: str,
    topic: str,
    agenda: str,
    start_dt: datetime,
    end_dt: datetime,
    timezone_name: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if provider == "zoom":
        return _create_zoom_meeting(topic, agenda, start_dt, end_dt, timezone_name)
    if provider == "teams":
        return _create_teams_meeting(topic, start_dt, end_dt, timezone_name)
    return None, f"Unsupported meeting provider: {provider}"


def _get_google_calendar_service() -> Tuple[Optional[Any], Optional[str]]:
    global _GOOGLE_CALENDAR_SERVICE, _GOOGLE_CALENDAR_SERVICE_ERROR
    global _GOOGLE_CALENDAR_IMPORT_ATTEMPTED, _GOOGLE_CALENDAR_IMPORT_ERROR

    if not GOOGLE_CALENDAR_ENABLED:
        return None, "google_calendar_disabled"
    if not _GOOGLE_CALENDAR_IMPORT_ATTEMPTED:
        _GOOGLE_CALENDAR_IMPORT_ERROR = _import_google_calendar_dependencies()
        _GOOGLE_CALENDAR_IMPORT_ATTEMPTED = True
    if _GOOGLE_CALENDAR_SERVICE is not None:
        return _GOOGLE_CALENDAR_SERVICE, None
    if _GOOGLE_CALENDAR_SERVICE_ERROR:
        return None, _GOOGLE_CALENDAR_SERVICE_ERROR
    if _google_build is None or _GoogleCredentials is None:
        _GOOGLE_CALENDAR_SERVICE_ERROR = (
            f"google_calendar_dependencies_missing: {_GOOGLE_CALENDAR_IMPORT_ERROR}"
        )
        return None, _GOOGLE_CALENDAR_SERVICE_ERROR
    if not GOOGLE_CALENDAR_CREDENTIALS_FILE:
        _GOOGLE_CALENDAR_SERVICE_ERROR = "GOOGLE_CALENDAR_CREDENTIALS_FILE is not set"
        return None, _GOOGLE_CALENDAR_SERVICE_ERROR

    credentials_path = Path(GOOGLE_CALENDAR_CREDENTIALS_FILE)
    if not credentials_path.exists():
        _GOOGLE_CALENDAR_SERVICE_ERROR = f"Google credentials file not found: {credentials_path}"
        return None, _GOOGLE_CALENDAR_SERVICE_ERROR

    try:
        with credentials_path.open("r", encoding="utf-8") as fh:
            credentials_doc = json.load(fh)
    except Exception as exc:
        _GOOGLE_CALENDAR_SERVICE_ERROR = f"Failed reading Google credentials file: {exc}"
        return None, _GOOGLE_CALENDAR_SERVICE_ERROR

    credentials = None
    credentials_type = str(credentials_doc.get("type") or "").strip().lower()
    try:
        if credentials_type == "service_account":
            if _service_account is None:
                _GOOGLE_CALENDAR_SERVICE_ERROR = (
                    f"google_calendar_dependencies_missing: {_GOOGLE_CALENDAR_IMPORT_ERROR}"
                )
                return None, _GOOGLE_CALENDAR_SERVICE_ERROR
            credentials = _service_account.Credentials.from_service_account_file(
                str(credentials_path),
                scopes=GOOGLE_CALENDAR_SCOPES,
            )
            if GOOGLE_CALENDAR_DELEGATE_USER:
                credentials = credentials.with_subject(GOOGLE_CALENDAR_DELEGATE_USER)
        else:
            token_path = Path(GOOGLE_CALENDAR_TOKEN_FILE or "token.json")
            if token_path.exists():
                credentials = _GoogleCredentials.from_authorized_user_file(
                    str(token_path),
                    GOOGLE_CALENDAR_SCOPES,
                )
            if (
                credentials
                and getattr(credentials, "expired", False)
                and getattr(credentials, "refresh_token", None)
                and _GoogleAuthRequest is not None
            ):
                credentials.refresh(_GoogleAuthRequest())
            if not credentials or not getattr(credentials, "valid", False):
                if not GOOGLE_CALENDAR_INTERACTIVE_AUTH:
                    _GOOGLE_CALENDAR_SERVICE_ERROR = (
                        "Google OAuth token missing/invalid. Enable GOOGLE_CALENDAR_INTERACTIVE_AUTH "
                        "or provide GOOGLE_CALENDAR_TOKEN_FILE."
                    )
                    return None, _GOOGLE_CALENDAR_SERVICE_ERROR
                if _InstalledAppFlow is None:
                    _GOOGLE_CALENDAR_SERVICE_ERROR = (
                        f"google_calendar_dependencies_missing: {_GOOGLE_CALENDAR_IMPORT_ERROR}"
                    )
                    return None, _GOOGLE_CALENDAR_SERVICE_ERROR
                flow = _InstalledAppFlow.from_client_secrets_file(
                    str(credentials_path),
                    GOOGLE_CALENDAR_SCOPES,
                )
                credentials = flow.run_local_server(port=0)
            if credentials:
                token_path.parent.mkdir(parents=True, exist_ok=True)
                token_path.write_text(credentials.to_json(), encoding="utf-8")
    except Exception as exc:
        _GOOGLE_CALENDAR_SERVICE_ERROR = f"Failed preparing Google credentials: {exc}"
        return None, _GOOGLE_CALENDAR_SERVICE_ERROR

    try:
        _GOOGLE_CALENDAR_SERVICE = _google_build(
            "calendar",
            "v3",
            credentials=credentials,
            cache_discovery=False,
        )
        return _GOOGLE_CALENDAR_SERVICE, None
    except Exception as exc:
        _GOOGLE_CALENDAR_SERVICE_ERROR = f"Failed building Google Calendar service: {exc}"
        return None, _GOOGLE_CALENDAR_SERVICE_ERROR


def _extract_contact_fields(payload: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Optional[str]]:
    email = payload.get("email") or payload.get("business_email") or payload.get("contact_email")
    phone = payload.get("phone_number") or payload.get("phone") or payload.get("mobile") or context.get("phone_number")
    name = payload.get("client_name") or payload.get("name") or payload.get("contact_name")
    company = payload.get("company") or payload.get("business_name")
    notes = payload.get("notes") or payload.get("reason")

    if isinstance(email, str):
        email = email.strip().lower()
    if isinstance(phone, str):
        phone = phone.strip()
    if isinstance(name, str):
        name = name.strip()
    if isinstance(company, str):
        company = company.strip()
    if isinstance(notes, str):
        notes = notes.strip()

    if isinstance(email, str) and email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        email = None

    return {
        "email": email if isinstance(email, str) and email else None,
        "phone_number": phone if isinstance(phone, str) and phone else None,
        "name": name if isinstance(name, str) and name else None,
        "company": company if isinstance(company, str) and company else None,
        "notes": notes if isinstance(notes, str) and notes else None,
    }


def _persist_contact_from_payload(payload: Dict[str, Any], context: Dict[str, Any]) -> None:
    contact_fields = _extract_contact_fields(payload, context)
    if not any(contact_fields.values()):
        return
    contact_payload = {
        "email": contact_fields["email"],
        "phone_number": contact_fields["phone_number"],
        "name": contact_fields["name"],
        "company": contact_fields["company"],
        "notes": contact_fields["notes"],
    }
    try:
        ACTION_STORE.record_contact(contact_payload, context)
    except Exception as exc:
        logging.warning("Failed to persist contact details: %s", exc)


def _google_calendar_tool_check_availability(payload: Dict[str, Any]) -> Dict[str, Any]:
    service, error = _get_google_calendar_service()
    if service is None:
        return {"ok": False, "provider": "google", "error": str(error)}

    timezone_hint = _calendar_timezone_hint(payload)
    payload_year_error = _validate_payload_year_not_past(payload, timezone_hint)
    if payload_year_error:
        logging.warning("BOOKING_REJECTED_PAST_YEAR: %s", payload_year_error)
        return {"ok": False, "error": "invalid_past_year", "detail": payload_year_error}
    start_raw = (
        payload.get("start")
        or payload.get("start_time")
        or payload.get("start_datetime")
        or payload.get("startDateTime")
        or payload.get("when")
    )
    duration_raw = payload.get("duration_minutes") or payload.get("duration") or DEFAULT_APPOINTMENT_MINUTES
    start_dt = _parse_tool_datetime(start_raw, timezone_hint=timezone_hint)
    if start_dt is None:
        return {"ok": False, "error": "Missing or invalid start datetime"}
    future_error = _validate_future_booking_datetime(start_dt, timezone_hint)
    if future_error:
        reason, detail = future_error.split("|", 1) if "|" in future_error else ("invalid_past_datetime", future_error)
        if reason == "past_year":
            logging.warning("BOOKING_REJECTED_PAST_YEAR: %s", detail)
            return {"ok": False, "error": "invalid_past_year", "detail": detail}
        logging.warning("BOOKING_REJECTED_PAST_DATETIME: %s", detail)
        return {"ok": False, "error": "invalid_past_datetime", "detail": detail}
    duration = _parse_duration_minutes(duration_raw, DEFAULT_APPOINTMENT_MINUTES)
    end_dt = start_dt + timedelta(minutes=duration)

    buffer_delta = timedelta(minutes=max(0, int(CALENDAR_MIN_BUFFER_MINUTES)))
    query_start = start_dt - buffer_delta
    query_end = end_dt + buffer_delta

    try:
        data = service.events().list(
            calendarId=GOOGLE_CALENDAR_ID,
            timeMin=_to_rfc3339_utc(query_start),
            timeMax=_to_rfc3339_utc(query_end),
            singleEvents=True,
            orderBy="startTime",
            maxResults=50,
        ).execute()
    except _GoogleHttpError as exc:
        return {"ok": False, "provider": "google", "error": f"Google Calendar API error: {exc}"}
    except Exception as exc:
        return {"ok": False, "provider": "google", "error": f"Google Calendar check failed: {exc}"}

    conflicts = []
    for item in data.get("items", []):
        if str(item.get("status") or "").lower() == "cancelled":
            continue
        start_obj = item.get("start") if isinstance(item.get("start"), dict) else {}
        end_obj = item.get("end") if isinstance(item.get("end"), dict) else {}
        event_start = _parse_tool_datetime(
            start_obj.get("dateTime") or start_obj.get("date"),
            timezone_hint=timezone_hint,
        )
        event_end = _parse_tool_datetime(
            end_obj.get("dateTime") or end_obj.get("date"),
            timezone_hint=timezone_hint,
        )
        if event_start is None or event_end is None:
            continue
        if _calendar_conflicts_with_buffer(
            start_dt,
            end_dt,
            event_start,
            event_end,
            CALENDAR_MIN_BUFFER_MINUTES,
        ):
            conflicts.append(
                {
                    "booking_id": item.get("id"),
                    "google_event_id": item.get("id"),
                    "start": event_start.isoformat(),
                    "end": event_end.isoformat(),
                    "client_name": item.get("summary"),
                    "phone_number": None,
                    "status": item.get("status"),
                    "html_link": item.get("htmlLink"),
                }
            )

    return {
        "ok": True,
        "provider": "google",
        "calendar_id": GOOGLE_CALENDAR_ID,
        "available": len(conflicts) == 0,
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
        "duration_minutes": duration,
        "conflicts": conflicts,
    }


def _calendar_tool_check_availability_local(payload: Dict[str, Any]) -> Dict[str, Any]:
    timezone_hint = _calendar_timezone_hint(payload)
    payload_year_error = _validate_payload_year_not_past(payload, timezone_hint)
    if payload_year_error:
        logging.warning("BOOKING_REJECTED_PAST_YEAR: %s", payload_year_error)
        return {"ok": False, "error": "invalid_past_year", "detail": payload_year_error}
    start_raw = (
        payload.get("start")
        or payload.get("start_time")
        or payload.get("start_datetime")
        or payload.get("startDateTime")
        or payload.get("when")
    )
    duration_raw = payload.get("duration_minutes") or payload.get("duration") or DEFAULT_APPOINTMENT_MINUTES
    start_dt = _parse_tool_datetime(start_raw, timezone_hint=timezone_hint)
    if start_dt is None:
        return {"ok": False, "error": "Missing or invalid start datetime"}
    future_error = _validate_future_booking_datetime(start_dt, timezone_hint)
    if future_error:
        reason, detail = future_error.split("|", 1) if "|" in future_error else ("invalid_past_datetime", future_error)
        if reason == "past_year":
            logging.warning("BOOKING_REJECTED_PAST_YEAR: %s", detail)
            return {"ok": False, "error": "invalid_past_year", "detail": detail}
        logging.warning("BOOKING_REJECTED_PAST_DATETIME: %s", detail)
        return {"ok": False, "error": "invalid_past_datetime", "detail": detail}
    duration = _parse_duration_minutes(duration_raw, DEFAULT_APPOINTMENT_MINUTES)
    end_dt = start_dt + timedelta(minutes=duration)

    entries = _load_calendar_entries()
    conflicts = []
    for row in entries:
        row_start = _parse_tool_datetime(row.get("start"), timezone_hint=timezone_hint)
        row_end = _parse_tool_datetime(row.get("end"), timezone_hint=timezone_hint)
        if row_start is None or row_end is None:
            continue
        if _calendar_conflicts_with_buffer(
            start_dt,
            end_dt,
            row_start,
            row_end,
            CALENDAR_MIN_BUFFER_MINUTES,
        ):
            conflicts.append(
                {
                    "booking_id": row.get("booking_id"),
                    "start": row.get("start"),
                    "end": row.get("end"),
                    "client_name": row.get("client_name"),
                    "phone_number": row.get("phone_number"),
                }
            )
    return {
        "ok": True,
        "provider": "local",
        "available": len(conflicts) == 0,
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
        "duration_minutes": duration,
        "conflicts": conflicts,
    }


def _calendar_tool_check_availability(payload: Dict[str, Any]) -> Dict[str, Any]:
    if GOOGLE_CALENDAR_ENABLED:
        result = _google_calendar_tool_check_availability(payload)
        if result.get("ok") or not GOOGLE_CALENDAR_FALLBACK_LOCAL:
            return result
        logging.warning("Google Calendar check failed; falling back to local calendar file: %s", result)
    return _calendar_tool_check_availability_local(payload)


def _google_calendar_tool_book(
    payload: Dict[str, Any],
    context: Dict[str, Any],
    availability: Dict[str, Any],
) -> Dict[str, Any]:
    service, error = _get_google_calendar_service()
    if service is None:
        return {"ok": False, "booked": False, "reason": "google_calendar_unavailable", "error": str(error)}

    timezone_hint = _calendar_timezone_hint(payload)
    start_dt = _parse_tool_datetime(availability.get("start"), timezone_hint=timezone_hint)
    end_dt = _parse_tool_datetime(availability.get("end"), timezone_hint=timezone_hint)
    if start_dt is None or end_dt is None:
        return {"ok": False, "booked": False, "reason": "invalid_booking_window"}

    contact_fields = _extract_contact_fields(payload, context)
    client_name = payload.get("client_name") or payload.get("name") or contact_fields.get("name") or "Prospect"
    phone_number = payload.get("phone_number") or payload.get("phone") or contact_fields.get("phone_number") or context.get("phone_number")
    notes = payload.get("notes") or payload.get("reason") or contact_fields.get("notes")
    event_title = (GOOGLE_CALENDAR_EVENT_SUMMARY_TEMPLATE or "Slua Digital intro call - Paddy & {name}")
    event_title = event_title.replace("{name}", str(client_name))
    event_title = event_title.replace("{company}", str(contact_fields.get("company") or ""))

    start_iso, resolved_tz = _to_timezone_iso(start_dt, timezone_hint)
    end_iso, _ = _to_timezone_iso(end_dt, timezone_hint)
    description_lines = [
        f"Client: {client_name}",
        f"Role: {payload.get('role') or payload.get('client_role') or 'Unknown'}",
        f"Phone: {phone_number or 'Unknown'}",
        f"Email: {contact_fields.get('email') or 'Unknown'}",
        f"Call ID: {context.get('call_id') or 'Unknown'}",
    ]
    if notes:
        description_lines.append(f"Notes: {notes}")

    meeting_provider = MEETING_LINK_PROVIDER
    meeting_data: Optional[Dict[str, Any]] = None
    meeting_error: Optional[str] = None
    if meeting_provider in ("zoom", "teams"):
        meeting_data, meeting_error = _create_external_meeting_link(
            provider=meeting_provider,
            topic=event_title.strip(),
            agenda="\n".join(description_lines),
            start_dt=start_dt,
            end_dt=end_dt,
            timezone_name=resolved_tz,
        )
        if meeting_data and isinstance(meeting_data.get("join_url"), str):
            description_lines.append(
                f"{meeting_provider.title()} join link: {meeting_data['join_url']}"
            )
        elif meeting_error:
            if MEETING_LINK_REQUIRED:
                return {
                    "ok": False,
                    "booked": False,
                    "reason": "meeting_link_create_failed",
                    "provider": meeting_provider,
                    "error": meeting_error,
                }
            logging.warning(
                "Meeting link generation failed (%s): %s. Continuing without link.",
                meeting_provider,
                meeting_error,
            )

    event_payload: Dict[str, Any] = {
        "summary": event_title.strip(),
        "description": "\n".join(description_lines),
        "start": {"dateTime": start_iso, "timeZone": resolved_tz},
        "end": {"dateTime": end_iso, "timeZone": resolved_tz},
    }
    if meeting_data and isinstance(meeting_data.get("join_url"), str):
        event_payload["location"] = meeting_data["join_url"]
    if meeting_provider == "google_meet":
        event_payload["conferenceData"] = _google_meet_conference_request()
    if contact_fields.get("email"):
        attendee = {"email": contact_fields["email"]}
        if isinstance(client_name, str) and client_name.strip():
            attendee["displayName"] = client_name.strip()
        event_payload["attendees"] = [attendee]

    try:
        insert_kwargs: Dict[str, Any] = {
            "calendarId": GOOGLE_CALENDAR_ID,
            "body": event_payload,
            "sendUpdates": GOOGLE_CALENDAR_SEND_UPDATES,
        }
        if meeting_provider == "google_meet":
            insert_kwargs["conferenceDataVersion"] = 1
        created = service.events().insert(**insert_kwargs).execute()
    except _GoogleHttpError as exc:
        return {"ok": False, "booked": False, "reason": "google_calendar_create_failed", "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "booked": False, "reason": "google_calendar_create_failed", "error": str(exc)}

    if meeting_provider == "google_meet":
        meet_link = _extract_google_meet_link(created)
        if meet_link:
            meeting_data = {
                "provider": "google_meet",
                "join_url": meet_link,
            }
        elif MEETING_LINK_REQUIRED:
            return {
                "ok": False,
                "booked": False,
                "reason": "meeting_link_create_failed",
                "provider": "google_meet",
                "error": "Google Meet link was not returned by Calendar API.",
            }

    booking_id = created.get("id") or f"gcal_{int(time.time())}_{random.randint(1000, 9999)}"
    entry = {
        "booking_id": booking_id,
        "provider": "google",
        "calendar_id": GOOGLE_CALENDAR_ID,
        "google_event_id": created.get("id"),
        "html_link": created.get("htmlLink"),
        "meeting_provider": meeting_data.get("provider") if isinstance(meeting_data, dict) else None,
        "meeting_join_url": meeting_data.get("join_url") if isinstance(meeting_data, dict) else None,
        "meeting_start_url": meeting_data.get("start_url") if isinstance(meeting_data, dict) else None,
        "start": availability["start"],
        "end": availability["end"],
        "duration_minutes": availability["duration_minutes"],
        "client_name": client_name,
        "phone_number": phone_number,
        "email": contact_fields.get("email"),
        "notes": notes,
        "call_id": context.get("call_id"),
        "call_sid": context.get("call_sid"),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    callback_payload = {
        "due_at": availability["start"],
        "timezone": timezone_hint or CALLBACK_TIMEZONE,
        "notes": notes or "Booked during cold call (Google Calendar)",
        "phone_number": phone_number,
        "name": client_name,
    }
    try:
        ACTION_STORE.record_callback(callback_payload, context)
    except Exception as exc:
        logging.warning("Failed to persist callback for booking %s: %s", booking_id, exc)
    _persist_contact_from_payload(payload, context)
    result: Dict[str, Any] = {"ok": True, "booked": True, "provider": "google", "booking": entry}
    if isinstance(meeting_data, dict):
        result["meeting"] = meeting_data
    return result


def _calendar_tool_book(payload: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    availability = _calendar_tool_check_availability(payload)
    if not availability.get("ok"):
        err = str(availability.get("error") or "")
        if err == "invalid_past_year":
            logging.warning("BOOKING_REJECTED_PAST_YEAR: %s", availability.get("detail") or availability)
        elif err == "invalid_past_datetime":
            logging.warning("BOOKING_REJECTED_PAST_DATETIME: %s", availability.get("detail") or availability)
        return availability
    if not availability.get("available"):
        return {"ok": False, "booked": False, "reason": "timeslot_unavailable", "availability": availability}
    timezone_hint = _calendar_timezone_hint(payload)
    start_dt = _parse_tool_datetime(availability.get("start"), timezone_hint=timezone_hint)
    now_utc = datetime.now(timezone.utc)
    if start_dt is not None and start_dt < (now_utc - timedelta(hours=12)):
        return {
            "ok": False,
            "booked": False,
            "reason": "invalid_past_datetime",
            "error": "Refusing to book a past datetime; reconfirm absolute date with year and timezone.",
            "requested_start": availability.get("start"),
            "now_utc": now_utc.isoformat(),
        }
    if start_dt is not None:
        hint_error = _validate_requested_date_hints(payload, start_dt, timezone_hint)
        if hint_error:
            return {
                "ok": False,
                "booked": False,
                "reason": "date_hint_mismatch",
                "error": (
                    "Requested date words do not match resolved datetime. "
                    "Reconfirm absolute date with weekday, month, day, year, and timezone."
                ),
                "detail": hint_error,
                "requested_start": availability.get("start"),
            }
    if availability.get("provider") == "google":
        return _google_calendar_tool_book(payload, context, availability)

    client_name = payload.get("client_name") or payload.get("name")
    phone_number = payload.get("phone_number") or payload.get("phone") or context.get("phone_number")
    notes = payload.get("notes") or payload.get("reason")
    booking_id = f"bk_{int(time.time())}_{random.randint(1000, 9999)}"
    entry = {
        "booking_id": booking_id,
        "start": availability["start"],
        "end": availability["end"],
        "duration_minutes": availability["duration_minutes"],
        "client_name": client_name,
        "phone_number": phone_number,
        "notes": notes,
        "call_id": context.get("call_id"),
        "call_sid": context.get("call_sid"),
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    entries = _load_calendar_entries()
    entries.append(entry)
    _save_calendar_entries(entries)
    callback_payload = {
        "due_at": availability["start"],
        "timezone": CALLBACK_TIMEZONE,
        "notes": notes or "Booked during cold call",
        "phone_number": phone_number,
        "name": client_name,
    }
    try:
        ACTION_STORE.record_callback(callback_payload, context)
    except Exception as exc:
        logging.warning("Failed to persist callback for booking %s: %s", booking_id, exc)
    _persist_contact_from_payload(payload, context)
    return {"ok": True, "booked": True, "booking": entry}


def _build_breely_booking_url(payload: Dict[str, Any]) -> Optional[str]:
    if not BREELY_BOOKING_URL:
        return None
    base_url = BREELY_BOOKING_URL
    event_type = (
        payload.get("eventType")
        or payload.get("event_type")
        or BREELY_EVENT_TYPE
    )
    if not event_type:
        return base_url
    separator = "&" if "?" in base_url else "?"
    return f"{base_url}{separator}eventType={event_type}"


def _queue_breely_booking_link(payload: Dict[str, Any], context: Dict[str, Any]) -> Dict[str, Any]:
    booking_url = _build_breely_booking_url(payload)
    if not booking_url:
        return {"ok": False, "sent": False, "reason": "breely_booking_url_missing"}

    name = payload.get("name") or payload.get("client_name") or "there"
    sms_body = payload.get("sms_body") or (
        f"Thanks {name}. Book a time here: {booking_url}"
    )
    email_body = payload.get("email_body") or (
        f"Thanks {name},\n\nPlease choose a suitable time here: {booking_url}\n\nBest regards,"
    )
    sms_to = payload.get("phone_number") or payload.get("phone") or context.get("phone_number")
    email_to = payload.get("email") or payload.get("business_email") or payload.get("contact_email")

    queued: list[Dict[str, str]] = []
    if isinstance(sms_to, str) and sms_to.strip():
        ACTION_STORE.record_message(
            {"target": sms_to.strip(), "body": str(sms_body)},
            context,
            channel="sms",
        )
        queued.append({"channel": "sms", "target": sms_to.strip()})
    if isinstance(email_to, str) and email_to.strip():
        ACTION_STORE.record_message(
            {"target": email_to.strip(), "body": str(email_body)},
            context,
            channel="email",
        )
        queued.append({"channel": "email", "target": email_to.strip()})

    preferred_time = payload.get("start") or payload.get("start_time") or payload.get("when")
    if preferred_time:
        try:
            ACTION_STORE.record_callback(
                {
                    "due_at": preferred_time,
                    "timezone": CALLBACK_TIMEZONE,
                    "notes": payload.get("notes") or "Preferred follow-up after sending Breely link",
                    "phone_number": sms_to or context.get("phone_number"),
                    "name": payload.get("name") or payload.get("client_name"),
                },
                context,
            )
        except Exception as exc:
            logging.warning("Failed to store follow-up callback for Breely flow: %s", exc)

    _persist_contact_from_payload(payload, context)
    return {
        "ok": True,
        "sent": len(queued) > 0,
        "booking_url": booking_url,
        "queued": queued,
    }


def _run_tool_action(name: str, payload: Dict[str, Any], context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    normalized = name.lower().strip()
    booking_tokens = (
        "google_calendar_tool",
        "google_calendar_create_event_tool",
        "create_event",
        "book",
        "appointment",
        "schedule_meeting",
        "create_booking",
    )
    availability_tokens = (
        "google_calendar_check_availability_tool",
        "calendar",
        "availability",
        "check_slot",
        "check_schedule",
    )
    if (any(token in normalized for token in booking_tokens) or any(token in normalized for token in availability_tokens)) and not HANDLE_CALENDAR_TOOL_CALLS_LOCALLY:
        logging.info(
            "Skipping local calendar tool execution for '%s' because HANDLE_CALENDAR_TOOL_CALLS_LOCALLY=0 "
            "(using Vapi-native calendar tools to avoid duplicate bookings).",
            name,
        )
        return None
    if BREELY_BOOKING_URL and any(token in normalized for token in booking_tokens):
        return _queue_breely_booking_link(payload, context)
    if any(token in normalized for token in booking_tokens):
        return _calendar_tool_book(payload, context)
    if any(token in normalized for token in availability_tokens):
        return _calendar_tool_check_availability(payload)
    return None


def _handle_tool_invocation(name: Optional[str], payload: Dict[str, Any], context: Dict[str, Any]) -> None:
    if not name:
        return
    try:
        ACTION_STORE.record_tool_event(name, payload, context)
    except Exception as exc:
        logging.warning("Failed to record tool event %s: %s", name, exc)
    normalized = name.lower().strip()
    if any(token in normalized for token in ("summary", "note", "disposition")):
        try:
            ACTION_STORE.record_call_summary(payload, context)
        except Exception as exc:
            logging.warning("Failed to record call summary for %s: %s", name, exc)
    try:
        if "callback" in normalized:
            ACTION_STORE.record_callback(payload, context)
        elif any(key in normalized for key in ("contact", "email", "lead")):
            ACTION_STORE.record_contact(payload, context)
        elif "sms" in normalized:
            ACTION_STORE.record_message(payload, context, channel="sms")
        elif "email" in normalized:
            ACTION_STORE.record_message(payload, context, channel="email")
        elif "message" in normalized and "sms" not in normalized:
            ACTION_STORE.record_message(
                payload, context, channel=payload.get("channel") or "note")
    except Exception as exc:
        logging.warning("Failed to persist action for %s: %s", name, exc)
    _persist_contact_from_payload(payload, context)
    tool_result = _run_tool_action(name, payload, context)
    if tool_result is not None:
        try:
            ACTION_STORE.record_tool_event(f"{name}.result", tool_result, context)
        except Exception as exc:
            logging.warning("Failed to persist tool result for %s: %s", name, exc)
        logging.info("Tool %s result: %s", name, json.dumps(tool_result, ensure_ascii=False))


def _split_line(line: str):
    parts = line.split(":", 1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return None, line.strip()


def _normalize_role(raw_role) -> str:
    if raw_role is None:
        return "unknown"
    role = str(raw_role).strip().lower()
    if not role:
        return "unknown"
    if any(token in role for token in ("assistant", "agent", "bot")):
        return "assistant"
    if any(token in role for token in ("user", "customer", "caller", "lead", "prospect")):
        return "customer"

    if "system" in role:
        return "system"
    return role


def _normalize_transcript(transcript) -> list:
    turns = []

    def append_turn(role, raw_role, text, timestamp=None):
        if text is None:
            return
        text_val = str(text).strip()
        if not text_val:
            return
        turns.append({
            "role": role or "unknown",
            "rawRole": raw_role,
            "text": text_val,
            "timestamp": timestamp,
        })

    if transcript is None:
        return turns
    if isinstance(transcript, list):
        for item in transcript:
            if isinstance(item, dict):
                raw_role = item.get("role") or item.get(
                    "speaker") or item.get("from") or item.get("source")
                text_val = item.get("text") or item.get(
                    "content") or item.get("message")
                timestamp = item.get("timestamp") or item.get(
                    "time") or item.get("offset")
                append_turn(_normalize_role(raw_role),
                            raw_role, text_val, timestamp)
            elif isinstance(item, str):
                speaker, text_val = _split_line(item)
                append_turn(_normalize_role(speaker), speaker, text_val)
            else:
                append_turn("unknown", None, item)
        return turns
    if isinstance(transcript, dict):
        raw_role = transcript.get("role") or transcript.get(
            "speaker") or transcript.get("from")
        text_val = transcript.get("text") or transcript.get(
            "content") or transcript.get("message")
        timestamp = transcript.get("timestamp") or transcript.get(
            "time") or transcript.get("offset")
        append_turn(_normalize_role(raw_role), raw_role, text_val, timestamp)
        return turns
    if isinstance(transcript, str):
        for line in transcript.splitlines():
            line = line.strip()
            if not line:
                continue
            speaker, text_val = _split_line(line)
            append_turn(_normalize_role(speaker), speaker, text_val)
        return turns
    append_turn("unknown", None, transcript)
    return turns


def _extract_text_turn(obj: Any) -> Optional[Tuple[str, str]]:
    """
    Best-effort extraction of a single conversational turn from a WS event.
    Returns (role, text) or None if the event does not contain user/assistant speech.
    """
    if not isinstance(obj, dict):
        return None

    event_type = str(obj.get("type") or "").lower()
    if event_type in {"start", "call.start", "call_start", "end", "call.end", "call.ended", "ended"}:
        return None

    payload = obj
    if isinstance(obj.get("data"), dict):
        payload = obj["data"]

    text = payload.get("text") or payload.get(
        "message") or payload.get("content")
    if isinstance(text, dict):
        text = text.get("content") or text.get("text")
    role_raw = payload.get("role") or payload.get(
        "speaker") or payload.get("from") or payload.get("source")

    if text:
        text_val = str(text).strip()
        if text_val:
            return _normalize_role(role_raw), text_val
    return None


def _fetch_transcript_payload(call_id: str):
    if not call_id:
        return None
    attempts = max(1, TRANSCRIPT_FETCH_ATTEMPTS)
    delay = max(0.5, TRANSCRIPT_FETCH_DELAY)
    url = f"{CALL_STATUS_URL}/{call_id}/transcript"
    for attempt in range(1, attempts + 1):
        try:
            resp = _session.get(url, headers=HEADERS, timeout=20)
            if resp.status_code == 404:
                logging.debug(
                    "Transcript not ready for %s (attempt %d/%d)", call_id, attempt, attempts)
            else:
                resp.raise_for_status()
                data = resp.json()
                if data:
                    return data
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else '?'
            logging.info(
                "Transcript fetch HTTP %s for %s; retrying", status, call_id)
        except Exception as exc:
            logging.warning("Transcript fetch error for %s: %s", call_id, exc)
        if attempt < attempts:
            time.sleep(delay)
    logging.warning(
        "Transcript unavailable for %s after %d attempts", call_id, attempts)
    return None


def capture_transcript(call_id: Optional[str],
                       call_sid: Optional[str],
                       phone_number: str,
                       final_payload: Optional[dict] = None) -> Dict[str, Any]:
    if not call_id:
        return
    payload = final_payload if final_payload else _fetch_transcript_payload(
        call_id)
    if not payload:
        return {}
    transcript_data = payload.get("transcript", payload)
    turns = _normalize_transcript(transcript_data)
    status_val = payload.get("status") or payload.get("callStatus")
    duration_val = payload.get("durationSeconds") or payload.get("duration")
    if isinstance(duration_val, str):
        maybe = _maybe_float(duration_val)
        duration_val = maybe if maybe is not None else duration_val

    record = {
        "call_id": call_id,
        "call_sid": call_sid,
        "phone_number": phone_number,
        "status": status_val,
        "durationSeconds": duration_val,
        "collected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "turns": turns,
        "customerReplies": [t["text"] for t in turns if t.get("role") == "customer"],
        "assistantReplies": [t["text"] for t in turns if t.get("role") == "assistant"],
    }
    if isinstance(transcript_data, str):
        record["transcriptText"] = transcript_data

    result = {}

    try:
        TRANSCRIPT_DIR.mkdir(parents=True, exist_ok=True)
        base = call_sid or call_id
        transcript_path = TRANSCRIPT_DIR / f"{base}.transcript.json"
        with transcript_path.open("w", encoding="utf-8") as fh:
            json.dump({**record, "raw": payload}, fh,
                      ensure_ascii=False, indent=2)
        logging.info("Transcript saved to %s", transcript_path)
        result["transcript_path"] = str(transcript_path)
    except Exception as exc:
        logging.warning("Failed to write transcript for %s: %s", call_id, exc)

    try:
        CONVERSATION_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        slim = {k: record[k] for k in ("call_id", "call_sid", "phone_number",
                                       "status", "durationSeconds", "collected_at") if record.get(k) is not None}
        slim["turns"] = turns
        slim["customerReplies"] = record["customerReplies"]
        slim["assistantReplies"] = record["assistantReplies"]
        with CONVERSATION_LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(slim, ensure_ascii=False) + "\n")
    except Exception as exc:
        logging.warning(
            "Failed to append conversation log for %s: %s", call_id, exc)

    result.update(
        {
            "turn_count": len(turns),
            "customer_reply_count": len(record["customerReplies"]),
            "assistant_reply_count": len(record["assistantReplies"]),
            "transcript_collected_at": record["collected_at"],
        }
    )

    return result

    if record["customerReplies"]:
        sample = record["customerReplies"][0]
        logging.info("Captured %d customer replies for %s (first: %s...)", len(
            record["customerReplies"]), phone_number, sample[:200])
    else:
        logging.info(
            "Transcript captured for %s but no customer speech detected", phone_number)


class LiveWav:
    """WAV writer for linear16 frames; header reflects actual channels/rate once known."""

    def __init__(self, path: Path, channels=2, rate=16000, sampwidth=2):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._w = wave.open(str(path), "wb")
        self._w.setnchannels(channels)
        self._w.setsampwidth(sampwidth)  # 2 bytes = 16-bit
        self._w.setframerate(rate)

    def write(self, b: bytes):
        if b:
            self._w.writeframesraw(b)

    def close(self):
        try:
            self._w.close()
        except Exception:
            pass


class AudioMetrics:
    """Simple RMS/peak tracker for 16-bit PCM (stereo interleaved)."""

    def __init__(self):
        self.samples = 0
        self.sum_sq = 0.0
        self.peak = 0

    def ingest_pcm16le_stereo(self, b: bytes):
        if not b:
            return
        arr = array.array("h")
        arr.frombytes(b)
        local_peak = 0
        s = 0.0
        for v in arr:
            av = v if v >= 0 else -v
            if av > local_peak:
                local_peak = av
            s += float(v) * float(v)
        self.peak = max(self.peak, local_peak)
        self.sum_sq += s
        self.samples += len(arr)

    def summary(self):
        if self.samples == 0:
            return {"samples": 0}
        rms = math.sqrt(self.sum_sq / self.samples)
        dbfs = 20.0 * math.log10(max(rms, 1.0) / 32768.0)
        peak_dbfs = 20.0 * math.log10(max(self.peak, 1) / 32768.0)
        return {"samples": self.samples, "rms_dbfs": round(dbfs, 1), "peak_dbfs": round(peak_dbfs, 1)}

# ── WebSocket (events/monitor) via aiohttp ────────────────────────────────


async def _open_ws_with_retry(session: ClientSessionT, url: str, headers: dict) -> Optional[ClientWebSocketResponseT]:
    delay = 0.35
    for attempt in range(1, WS_RETRY_ATTEMPTS + 1):
        try:
            return await session.ws_connect(
                url,
                headers=headers,
                heartbeat=30,
                autoping=True,
                compress=0,   # avoid permessage-deflate quirks
                proxy=None,   # force no proxy
                proxy_auth=None,
            )
        except WSServerHandshakeError as e:
            if e.status in (500, 502, 503, 504):
                jitter = random.uniform(0, delay * 0.25)
                logging.warning("WS handshake status %s on attempt %d/%d",
                                e.status, attempt, WS_RETRY_ATTEMPTS)
                await asyncio.sleep(delay + jitter)
                delay = min(delay * 1.7, 4.0)
                continue
            raise
        except Exception as e:
            jitter = random.uniform(0, delay * 0.25)
            logging.warning("WS connect error (attempt %d/%d): %r",
                            attempt, WS_RETRY_ATTEMPTS, e)
            await asyncio.sleep(delay + jitter)
            delay = min(delay * 1.7, 4.0)
    return None


async def listen_call_events(
    ws_url: str,
    call_sid: Optional[str],
    phone_number: str,
    call_id: Optional[str],
    context: Optional[Dict[str, Any]] = None,
) -> None:
    """
    Streams call events. Saves text events to events/<callSid>.jsonl.
    Optionally records raw audio to events/<callSid>.wav and writes metrics JSON.
    """
    if aiohttp is None and not _ensure_aiohttp():
        logging.warning(
            "Skipping event listener for %s: aiohttp failed to import (%s).",
            phone_number,
            _AIOHTTP_IMPORT_ERROR or "unknown error",
        )
        return

    headers = {
        "Authorization": f"Bearer {VAPI_API_KEY}",
        "Origin": "https://api.vapi.ai",
        "User-Agent": "vapi-monitor/1.3 (+python aiohttp)",
    }
    end_markers = {"call.ended", "ended", "hangup",
                   "completed", "call_end", "disconnected"}

    sink = _event_sink_for(call_sid)
    if context is None:
        context = {
            "call_id": call_id,
            "call_sid": call_sid,
            "phone_number": phone_number,
            "assistant_id": ASSISTANT_ID,
            "timezone": CALLBACK_TIMEZONE,
        }
    else:
        context = dict(context)
        context.setdefault("call_id", call_id)
        context.setdefault("call_sid", call_sid)
        context.setdefault("phone_number", phone_number)
        context.setdefault("assistant_id", ASSISTANT_ID)
        context.setdefault("timezone", CALLBACK_TIMEZONE)

    wav: Optional[LiveWav] = None
    metrics = AudioMetrics()

    # Defaults; may be updated from "start" event
    audio_rate = 16000
    audio_channels = 2
    sampwidth = 2  # 16-bit

    timeout = aiohttp.ClientTimeout(total=None)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
        if WS_INITIAL_PAUSE > 0:
            await asyncio.sleep(WS_INITIAL_PAUSE)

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
                    try:
                        obj = json.loads(payload)
                    except Exception:
                        obj = {"raw": payload}
                    sink(obj)

                    if LIVE_CONSOLE_TRANSCRIPT:
                        turn = _extract_text_turn(obj)
                        if turn:
                            role, text_line = turn
                            prefix = "A" if role == "assistant" else "C" if role == "customer" else (role[:1].upper() if role else "?")
                            logging.info("[LIVE][%s] %s", prefix, text_line)

                    # Capture format from "start" header
                    if isinstance(obj, dict):
                        name, tool_payload = _extract_tool_invocation(obj)
                        if name and tool_payload is not None:
                            _handle_tool_invocation(
                                name, tool_payload, context)
                    if isinstance(obj, dict) and str(obj.get("type")).lower() == "start":
                        audio_rate = int(obj.get("sampleRate") or audio_rate)
                        audio_channels = int(
                            obj.get("channels") or audio_channels)

                    # End detection
                    text = (
                        " ".join(str(obj.get(k, "")).lower()
                                 for k in ("type", "event", "status", "name"))
                        if isinstance(obj, dict) else str(payload).lower()
                    )
                    if any(m in text for m in end_markers):
                        logging.info("☎️ Call ended; closing WS.")
                        break

                elif msg.type == aiohttp.WSMsgType.BINARY:
                    if LOG_BINARY:
                        logging.info("🎧 [binary frame: %d bytes]", len(
                            msg.data) if msg.data else 0)
                    if SAVE_BINARY and call_sid and wav is None:
                        wav = LiveWav(
                            EVENTS_DIR / f"{call_sid}.wav", channels=audio_channels, rate=audio_rate, sampwidth=sampwidth)
                    if msg.data:
                        metrics.ingest_pcm16le_stereo(msg.data)
                        if wav:
                            wav.write(msg.data)

                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED):
                    logging.info("WS closed by server.")
                    break
                elif msg.type == aiohttp.WSMsgType.ERROR:
                    logging.error("WS error: %s", ws.exception())
                    break
        finally:
            await ws.close()
            if wav:
                wav.close()
            if call_sid:
                EVENTS_DIR.mkdir(parents=True, exist_ok=True)
                summary = metrics.summary()
                with (EVENTS_DIR / f"{call_sid}.metrics.json").open("w", encoding="utf-8") as f:
                    json.dump(summary, f, indent=2)
                logging.info("🎚️ Audio metrics for %s → %s", call_sid, summary)

# ── Call flow ─────────────────────────────────────────────────────────────


def _infer_phone_number(payload: Optional[dict], fallback: str = "unknown") -> str:
    if not isinstance(payload, dict):
        return fallback
    customer = payload.get("customer")
    if isinstance(customer, dict):
        number = customer.get("number") or customer.get("phoneNumber")
        if isinstance(number, str) and number.strip():
            return number.strip()
    for key in ("customerNumber", "phoneNumber", "to", "from"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    transport = payload.get("transport")
    if isinstance(transport, dict):
        for key in ("to", "from"):
            value = transport.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return fallback


def _count_tool_events_for_call(
    call_id: Optional[str],
    call_sid: Optional[str],
    phone_number: Optional[str],
) -> int:
    clauses = []
    params = []
    if isinstance(call_id, str) and call_id.strip():
        clauses.append("call_id = ?")
        params.append(call_id.strip())
    if isinstance(call_sid, str) and call_sid.strip():
        clauses.append("call_sid = ?")
        params.append(call_sid.strip())
    if isinstance(phone_number, str) and phone_number.strip():
        clauses.append("phone_number = ?")
        params.append(phone_number.strip())
    if not clauses:
        return 0

    query = f"SELECT COUNT(1) FROM tool_events WHERE {' OR '.join(clauses)}"
    conn = sqlite3.connect(ACTION_STORE.db_path)
    try:
        row = conn.execute(query, params).fetchone()
        return int(row[0] or 0) if row else 0
    except Exception as exc:
        logging.warning("Failed counting tool events for call %s: %s", call_id or call_sid or phone_number, exc)
        return 0
    finally:
        conn.close()


def _finalize_call(
    call_id: Optional[str],
    call_sid: Optional[str],
    phone_number: str,
    context: Dict[str, Any],
    ended: bool,
    final_payload: Optional[dict],
    mark_progress_on_end: bool = False,
) -> None:
    outcome_details = _log_call_outcome(call_id, final_payload)
    transcript_info = {}
    if ended:
        transcript_info = capture_transcript(
            call_id, call_sid, phone_number, final_payload) or {}
        if mark_progress_on_end:
            _maybe_mark_progress(phone_number, 'ended')

    extra_data: Dict[str, Any] = {}
    if outcome_details:
        extra_data.update({k: v for k, v in outcome_details.items() if v is not None})
    if transcript_info:
        extra_data.update(transcript_info)

    summary_snapshot = ACTION_STORE.fetch_latest_call_summary(call_id, call_sid)
    if summary_snapshot:
        extra_data.setdefault("call_summary", summary_snapshot)
        summary_text = summary_snapshot.get("summary")
        if summary_text:
            extra_data.setdefault("call_summary_text", summary_text)
        if summary_snapshot.get("needs_callback") is not None:
            extra_data.setdefault("needs_callback", summary_snapshot["needs_callback"])
        if summary_snapshot.get("decision_maker_present") is not None:
            extra_data.setdefault("decision_maker_present", summary_snapshot["decision_maker_present"])
        if summary_snapshot.get("callback_reason"):
            extra_data.setdefault("callback_reason", summary_snapshot["callback_reason"])

    if call_sid:
        events_file = EVENTS_DIR / f"{call_sid}.jsonl"
        if events_file.exists():
            extra_data.setdefault("events_path", str(events_file))

    extra_data.setdefault("ended", ended)

    had_dialogue = any(
        isinstance(extra_data.get(key), (int, float)) and float(extra_data.get(key, 0)) > 0
        for key in ("customer_reply_count", "assistant_reply_count")
    )
    if ended and had_dialogue:
        tool_event_count = _count_tool_events_for_call(call_id, call_sid, phone_number)
        if tool_event_count == 0:
            logging.warning(
                "NO TOOL CALLS DETECTED for call %s (sid=%s, phone=%s). "
                "If booking was expected, verify Vapi prompt/tools and listen events.",
                call_id,
                call_sid,
                phone_number,
            )
        else:
            logging.info("Tool events detected for call %s: %d", call_id, tool_event_count)

    ACTION_STORE.record_call_outcome(final_payload or {}, context, extra_data)

    feedback_summary = (
        extra_data.get("call_summary_text")
        or extra_data.get("summary")
        or (outcome_details or {}).get("summary")
    )
    disposition = None
    if summary_snapshot:
        disposition = summary_snapshot.get("disposition")
    elif outcome_details:
        disposition = outcome_details.get("provider_status")
    conversation_log_path = str(CONVERSATION_LOG_FILE) if CONVERSATION_LOG_FILE.exists() else None
    _append_feedback_row(
        {
            "call_id": call_id,
            "call_sid": call_sid,
            "phone_number": phone_number,
            "status": extra_data.get("status") or (outcome_details or {}).get("status"),
            "disposition": disposition,
            "summary": feedback_summary,
            "hangup_reason": extra_data.get("hangup_reason") or (outcome_details or {}).get("hangup_reason"),
            "recording_url": extra_data.get("recording_url"),
            "transcript_path": extra_data.get("transcript_path"),
            "conversation_log_path": conversation_log_path,
            "duration_seconds": extra_data.get("duration_seconds"),
            "customer_reply_count": extra_data.get("customer_reply_count"),
            "assistant_reply_count": extra_data.get("assistant_reply_count"),
            "transcript_collected_at": extra_data.get("transcript_collected_at"),
            "ended": extra_data.get("ended"),
        }
    )


async def monitor_existing_call(
    call_id: str,
    phone_number: Optional[str] = None,
    call_sid: Optional[str] = None,
) -> None:
    initial_payload = poll_call_status(call_id, interval=1.0, timeout=15)
    if not call_sid and isinstance(initial_payload, dict):
        transport = initial_payload.get("transport") or {}
        if isinstance(transport, dict):
            call_sid = transport.get("callSid") or call_sid
    resolved_number = phone_number or _infer_phone_number(initial_payload)

    monitor = initial_payload.get("monitor") if isinstance(initial_payload, dict) else {}
    listen_url = monitor.get("listenUrl") if isinstance(monitor, dict) else None

    context = {
        "call_id": call_id,
        "call_sid": call_sid,
        "phone_number": resolved_number,
        "assistant_id": ASSISTANT_ID,
        "timezone": CALLBACK_TIMEZONE,
    }

    if LISTEN_EVENTS and listen_url:
        await listen_call_events(listen_url, call_sid, resolved_number, call_id, context)
    elif LISTEN_EVENTS:
        logging.warning("No listenUrl for call %s; using poll-only finalization", call_id)

    ended, final_payload = poll_call_status2(call_id)
    if final_payload is None:
        final_payload = poll_call_status(call_id) or final_payload
    _finalize_call(call_id, call_sid, resolved_number, context, ended, final_payload)


async def handle_call(phone_number: str) -> None:
    _require_outbound_env()
    result = call_vapi(phone_number)
    if not result:
        _maybe_mark_progress(phone_number, 'failed')
        return
    call_id = result.get('id')
    _maybe_mark_progress(phone_number, 'queued')
    monitor = result.get("monitor") or {}
    listen_url = monitor.get("listenUrl")
    transport = result.get("transport") or {}
    call_sid = transport.get("callSid")

    context = {
        "call_id": call_id,
        "call_sid": call_sid,
        "phone_number": phone_number,
        "assistant_id": ASSISTANT_ID,
        "timezone": CALLBACK_TIMEZONE,
    }

    if not LISTEN_EVENTS:
        ended, final_payload = poll_call_status2(call_id)
        if final_payload is None:
            final_payload = poll_call_status(call_id) or final_payload
        _finalize_call(call_id, call_sid, phone_number, context, ended, final_payload, mark_progress_on_end=True)
        return

    if listen_url:
        await listen_call_events(listen_url, call_sid, phone_number, call_id, context)
    else:
        logging.warning("No listenUrl for %s", phone_number)

    ended, final_payload = poll_call_status2(call_id)
    if final_payload is None:
        final_payload = poll_call_status(call_id) or final_payload
    _finalize_call(call_id, call_sid, phone_number, context, ended, final_payload, mark_progress_on_end=True)


def export_leads_csv(output_file: Path) -> int:
    output_file.parent.mkdir(parents=True, exist_ok=True)
    query = """
        SELECT
            c.created_at AS captured_at,
            c.call_id,
            c.call_sid,
            COALESCE(NULLIF(c.phone_number, ''), cb.phone_number) AS phone_number,
            c.name,
            c.company,
            c.email,
            c.notes AS contact_notes,
            cb.due_at AS booked_for,
            cb.timezone AS booked_timezone,
            cb.notes AS booking_notes,
            cb.status AS callback_status,
            cl.last_called_at,
            cl.attempts,
            s.disposition,
            s.decision_maker_present,
            s.needs_callback,
            s.callback_reason,
            s.summary
        FROM contacts c
        LEFT JOIN callbacks cb
          ON (cb.call_id = c.call_id AND c.call_id IS NOT NULL)
          OR (cb.call_sid = c.call_sid AND c.call_sid IS NOT NULL)
          OR (cb.phone_number = c.phone_number AND c.phone_number IS NOT NULL)
        LEFT JOIN (
            SELECT
                COALESCE(NULLIF(customer_number, ''), phone_number) AS dialed_phone,
                MAX(created_at) AS last_called_at,
                COUNT(1) AS attempts
            FROM call_logs
            GROUP BY COALESCE(NULLIF(customer_number, ''), phone_number)
        ) cl
          ON cl.dialed_phone = COALESCE(NULLIF(c.phone_number, ''), cb.phone_number)
        LEFT JOIN (
            SELECT
                x.call_id,
                x.call_sid,
                x.phone_number,
                x.disposition,
                x.summary,
                x.decision_maker_present,
                x.needs_callback,
                x.callback_reason
            FROM call_summaries x
            INNER JOIN (
                SELECT COALESCE(call_id, call_sid, phone_number) AS call_key, MAX(created_at) AS created_at
                FROM call_summaries
                GROUP BY COALESCE(call_id, call_sid, phone_number)
            ) latest
            ON COALESCE(x.call_id, x.call_sid, x.phone_number) = latest.call_key
            AND x.created_at = latest.created_at
        ) s
          ON (s.call_id = c.call_id AND c.call_id IS NOT NULL)
          OR (s.call_sid = c.call_sid AND c.call_sid IS NOT NULL)
          OR (s.phone_number = c.phone_number AND c.phone_number IS NOT NULL)
        ORDER BY c.created_at DESC
    """
    rows: list = []
    conn = sqlite3.connect(ACTION_STORE.db_path)
    try:
        cur = conn.execute(query)
        columns = [d[0] for d in cur.description]
        for raw in cur.fetchall():
            rows.append(dict(zip(columns, raw)))
    finally:
        conn.close()

    fieldnames = [
        "captured_at",
        "call_id",
        "call_sid",
        "phone_number",
        "name",
        "company",
        "email",
        "contact_notes",
        "last_called_at",
        "attempts",
        "booked_for",
        "callback_date",
        "callback_time",
        "booked_timezone",
        "callback_priority",
        "callback_reason",
        "next_action",
        "call_status",
        "booking_notes",
        "outcome_notes",
        "pain_point",
        "decision_maker",
        "callback_status",
        "disposition",
        "summary",
    ]
    with output_file.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            disposition_text = str(row.get("disposition") or "").strip().lower()
            summary_text = str(row.get("summary") or "").strip()
            callback_reason = str(row.get("callback_reason") or "").strip()
            callback_status = str(row.get("callback_status") or "").strip()
            attempts = int(row.get("attempts") or 0)
            booked_for = row.get("booked_for")
            callback_date = ""
            callback_time = ""
            if isinstance(booked_for, str) and booked_for.strip():
                try:
                    dt_value = datetime.fromisoformat(booked_for.strip().replace("Z", "+00:00"))
                    callback_date = dt_value.strftime("%Y-%m-%d")
                    callback_time = dt_value.strftime("%H:%M")
                except Exception:
                    pass
            decision_val = row.get("decision_maker_present")
            if decision_val in (1, "1", True):
                decision_maker = "Yes"
            elif decision_val in (0, "0", False):
                decision_maker = "No"
            else:
                decision_maker = "Unknown"
            if any(t in disposition_text for t in ("do_not_call", "do not call", "dnc", "remove")):
                lead_status = "Called - Do Not Call"
            elif "book" in disposition_text or (isinstance(booked_for, str) and booked_for.strip()):
                lead_status = "Called - Booked"
            elif any(t in disposition_text for t in ("not interested", "no_interest", "decline")):
                lead_status = "Called - Not Interested"
            elif "gatekeeper" in disposition_text:
                lead_status = "Called - Gatekeeper"
            elif any(t in disposition_text for t in ("bad number", "wrong number", "invalid number")):
                lead_status = "Called - Bad Number"
            elif callback_reason or str(row.get("needs_callback") or "").strip() in {"1", "true", "True"}:
                lead_status = "Called - Callback Requested"
            elif summary_text:
                lead_status = "Called - No Answer"
            else:
                lead_status = "Not Called"
            if lead_status in {"Called - Booked", "Called - Not Interested", "Called - Do Not Call", "Called - Bad Number"}:
                next_action = "Close"
            elif lead_status == "Called - Callback Requested":
                next_action = "Callback"
            elif lead_status == "Not Called":
                next_action = "Call"
            else:
                next_action = "Retry"
            if next_action in {"Call", "Retry"} and attempts >= max(1, int(MAX_RETRY_ATTEMPTS)):
                lead_status = "Called - No Answer"
                next_action = "Close"
            callback_priority = "High" if callback_reason else "Normal"
            outcome_notes = str(row.get("booking_notes") or row.get("contact_notes") or "").strip()
            pain_point = callback_reason
            out_row = dict(row)
            out_row.update(
                {
                    "callback_date": callback_date,
                    "callback_time": callback_time,
                    "callback_priority": callback_priority,
                    "callback_reason": callback_reason,
                    "next_action": next_action,
                    "call_status": lead_status,
                    "outcome_notes": outcome_notes,
                    "pain_point": pain_point,
                    "decision_maker": decision_maker,
                    "callback_status": callback_status,
                }
            )
            writer.writerow({k: out_row.get(k) for k in fieldnames})
    logging.info("Exported %d leads to %s", len(rows), output_file)
    return len(rows)


def main() -> None:
    global OUTBOUND_PROGRESS_FILE, OUTBOUND_PROGRESS_MODE, OUTBOUND_RETRY_ONLY_FAILED, LISTEN_EVENTS, IGNORE_PROGRESS

    parser = argparse.ArgumentParser(
        description="Vapi call runner with outbound dial mode and inbound/existing-call monitoring.")
    parser.add_argument("--ignore-progress", action="store_true",
                        help="Do not read or write the progress file for this run.")
    parser.add_argument("--progress-file", type=str,
                        help="Override progress file path.")
    parser.add_argument("--progress-mode", choices=[
                        "on_queue", "on_end", "on_attempt"], help="When to mark numbers as done.")
    parser.add_argument("--retry-only-failed", action="store_true",
                        help="Don't mark failed numbers as done.")
    parser.add_argument("--no-listen", action="store_true",
                        help="Disable WS event listening.")
    parser.add_argument("--callbacks", type=str,
                        help="CSV file of numbers for callback mode (forces re-dial, ignores progress).")
    parser.add_argument("--inbound-call-id", type=str,
                        help="Monitor/finalize an existing inbound call by Vapi call id.")
    parser.add_argument("--inbound-phone", type=str,
                        help="Optional caller number override for --inbound-call-id.")
    parser.add_argument("--inbound-call-sid", type=str,
                        help="Optional telephony call SID override for --inbound-call-id.")
    parser.add_argument("--export-leads-csv", type=str, nargs="?", const=str(LEADS_EXPORT_FILE),
                        help="Export captured leads to CSV and exit. Optional path; defaults to LEADS_EXPORT_FILE.")
    parser.add_argument("--google-calendar-check", action="store_true",
                        help="Validate Google Calendar auth/access and exit.")
    args = parser.parse_args()

    if args.progress_file:
        OUTBOUND_PROGRESS_FILE = args.progress_file
    if args.progress_mode:
        OUTBOUND_PROGRESS_MODE = args.progress_mode
    if args.retry_only_failed:
        OUTBOUND_RETRY_ONLY_FAILED = True
    if args.no_listen:
        LISTEN_EVENTS = False
    if LISTEN_EVENTS and not _ensure_aiohttp():
        logging.warning(
            "LISTEN_EVENTS=1 but aiohttp failed to import (%s); falling back to polling-only mode",
            _AIOHTTP_IMPORT_ERROR or "unknown error",
        )
        LISTEN_EVENTS = False

    if args.inbound_call_id:
        asyncio.run(monitor_existing_call(args.inbound_call_id, args.inbound_phone, args.inbound_call_sid))
        return

    if args.export_leads_csv is not None:
        export_leads_csv(Path(args.export_leads_csv))
        return

    if args.google_calendar_check:
        service, error = _get_google_calendar_service()
        if service is None:
            raise SystemExit(f"Google Calendar check failed: {error}")
        try:
            calendar = service.calendars().get(calendarId=GOOGLE_CALENDAR_ID).execute()
            summary = calendar.get("summary") if isinstance(calendar, dict) else None
            logging.info(
                "Google Calendar check OK (calendar_id=%s%s)",
                GOOGLE_CALENDAR_ID,
                f", summary={summary}" if summary else "",
            )
        except Exception as exc:
            raise SystemExit(f"Google Calendar access failed for '{GOOGLE_CALENDAR_ID}': {exc}") from exc
        return

    prompt_sync_ok, prompt_sync_error = _sync_vapi_prompt_on_start_if_enabled()
    if not prompt_sync_ok:
        if REQUIRE_PROMPT_SYNC:
            raise SystemExit(
                f"Prompt sync failed and REQUIRE_PROMPT_SYNC=1: {prompt_sync_error}"
            )
        logging.warning(
            "Prompt sync failed; continuing because REQUIRE_PROMPT_SYNC=0: %s",
            prompt_sync_error,
        )

    _require_outbound_env()

    if args.ignore_progress:
        IGNORE_PROGRESS = True
        processed = set()
    else:
        processed = _load_progress(OUTBOUND_PROGRESS_FILE)
    dial_source = args.callbacks if args.callbacks else CSV_FILE
    if args.callbacks:
        IGNORE_PROGRESS = True
        processed = set()
    for number in load_numbers(dial_source):
        if _should_stop():
            logging.info("Stop file detected (%s); exiting.", STOP_FILE)
            break
        _wait_for_schedule_window()
        _maybe_wait_for_pause()
        if number in processed:
            logging.info("Resuming: already processed %s — skipping", number)
            continue
        logging.info("Dialling %s", number)
        try:
            # Mark on-attempt mode prior to dialing
            _maybe_mark_progress(number, 'attempt')
            asyncio.run(handle_call(number))
        except KeyboardInterrupt:
            raise
        except Exception as e:
            logging.error("Unhandled error for %s: %s", number, e)
        time.sleep(RATE_LIMIT_DELAY)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        logging.info("Interrupted by user; exiting.")
