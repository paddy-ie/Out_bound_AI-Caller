import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

try:
    from zoneinfo import ZoneInfo  # Python 3.9+
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

try:
    from dateutil import parser as date_parser  # type: ignore
except Exception:  # pragma: no cover
    date_parser = None  # type: ignore


ISO_FORMAT = "%Y-%m-%dT%H:%M:%S%z"


class ActionStore:
    """SQLite-backed store for structured tool actions emitted during calls."""

    def __init__(self, base_dir: Path, default_timezone: str = "UTC"):
        self.base_dir = base_dir
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.base_dir / "action_store.db"
        self.default_timezone = default_timezone or "UTC"
        self._init_db()

    # ------------------------------------------------------------------
    def _init_db(self) -> None:
        conn = sqlite3.connect(self.db_path)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS callbacks (
                    id TEXT PRIMARY KEY,
                    call_id TEXT,
                    call_sid TEXT,
                    phone_number TEXT,
                    due_at TEXT,
                    due_at_utc TEXT,
                    timezone TEXT,
                    notes TEXT,
                    payload TEXT,
                    status TEXT,
                    created_at TEXT,
                    updated_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS contacts (
                    id TEXT PRIMARY KEY,
                    call_id TEXT,
                    call_sid TEXT,
                    phone_number TEXT,
                    email TEXT,
                    name TEXT,
                    company TEXT,
                    notes TEXT,
                    payload TEXT,
                    created_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS outbound_messages (
                    id TEXT PRIMARY KEY,
                    call_id TEXT,
                    call_sid TEXT,
                    phone_number TEXT,
                    channel TEXT,
                    target TEXT,
                    body TEXT,
                    payload TEXT,
                    status TEXT,
                    created_at TEXT,
                    updated_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tool_events (
                    id TEXT PRIMARY KEY,
                    call_id TEXT,
                    call_sid TEXT,
                    phone_number TEXT,
                    tool_name TEXT,
                    payload TEXT,
                    created_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS call_logs (
                    id TEXT PRIMARY KEY,
                    call_id TEXT,
                    call_sid TEXT,
                    phone_number TEXT,
                    customer_number TEXT,
                    status TEXT,
                    ended_reason TEXT,
                    provider TEXT,
                    provider_status TEXT,
                    hangup_reason TEXT,
                    error TEXT,
                    summary TEXT,
                    duration_seconds REAL,
                    cost REAL,
                    transcript_path TEXT,
                    recording_url TEXT,
                    events_path TEXT,
                    extra TEXT,
                    payload TEXT,
                    created_at TEXT
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS call_summaries (
                    id TEXT PRIMARY KEY,
                    call_id TEXT,
                    call_sid TEXT,
                    phone_number TEXT,
                    summary TEXT,
                    disposition TEXT,
                    decision_maker_present INTEGER,
                    needs_callback INTEGER,
                    callback_reason TEXT,
                    payload TEXT,
                    created_at TEXT
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    # ------------------------------------------------------------------
    def _now(self) -> datetime:
        return datetime.utcnow().replace(tzinfo=timezone.utc)

    def _generate_id(self) -> str:
        return uuid.uuid4().hex

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _interpret_bool(self, value: Any) -> Optional[bool]:
        if value is None:
            return None
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        text = str(value).strip().lower()
        if not text:
            return None
        if text in {"1", "true", "yes", "y", "on", "present", "available", "exists", "ready"}:
            return True
        if text in {"0", "false", "no", "n", "off"}:
            return False
        if any(token in text for token in ("not", "absent", "away", "unavailable", "missing")):
            return False
        return None

    # ------------------------------------------------------------------
    def _parse_datetime(self, value: Any, timezone_hint: Optional[str] = None) -> Dict[str, Optional[str]]:
        if value in (None, ""):
            return {"due_at": None, "due_at_utc": None, "timezone": None}

        text = None
        if isinstance(value, str):
            text = value.strip()
        elif isinstance(value, (int, float)):
            try:
                dt = datetime.fromtimestamp(float(value), tz=timezone.utc)
                return {
                    "due_at": dt.astimezone(timezone.utc).isoformat(),
                    "due_at_utc": dt.astimezone(timezone.utc).isoformat(),
                    "timezone": "UTC",
                }
            except Exception:  # pragma: no cover - fall through to string handling
                text = str(value)
        elif isinstance(value, dict):
            for key in ("iso", "datetime", "value", "time", "when"):
                if key in value and value[key]:
                    return self._parse_datetime(value[key], value.get("timezone") or timezone_hint)
            return {"due_at": None, "due_at_utc": None, "timezone": value.get("timezone")}
        else:  # pragma: no cover - unknown type
            text = str(value)

        if not text:
            return {"due_at": None, "due_at_utc": None, "timezone": timezone_hint}

        parsed = None
        if date_parser:
            try:
                parsed = date_parser.parse(text)
            except Exception:
                parsed = None
        if parsed is None:
            try:
                parsed = datetime.fromisoformat(text)
            except Exception:
                parsed = None
        if parsed is None:
            logging.warning("Unable to parse datetime value '%s'", text)
            return {"due_at": text, "due_at_utc": None, "timezone": timezone_hint}

        tz_name = timezone_hint or getattr(parsed.tzinfo, "key", None) or getattr(parsed.tzinfo, "zone", None)
        if parsed.tzinfo is None:
            tz_name = timezone_hint or self.default_timezone
            if ZoneInfo and tz_name:
                try:
                    parsed = parsed.replace(tzinfo=ZoneInfo(tz_name))
                except Exception:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                    tz_name = "UTC"
            else:
                parsed = parsed.replace(tzinfo=timezone.utc)
                tz_name = "UTC"

        parsed_utc = parsed.astimezone(timezone.utc)
        return {
            "due_at": parsed.isoformat(),
            "due_at_utc": parsed_utc.isoformat(),
            "timezone": tz_name,
        }

    # ------------------------------------------------------------------
    def _extract_notes(self, payload: Dict[str, Any]) -> Optional[str]:
        for key in ("notes", "reason", "summary", "message", "details"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return None

    def record_tool_event(self, name: str, payload: Dict[str, Any], context: Dict[str, Any]) -> str:
        event_id = self._generate_id()
        now = self._now().isoformat()
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO tool_events (id, call_id, call_sid, phone_number, tool_name, payload, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event_id,
                    context.get("call_id"),
                    context.get("call_sid"),
                    context.get("phone_number"),
                    name,
                    json.dumps(payload, ensure_ascii=False),
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return event_id

    # ------------------------------------------------------------------
    def record_callback(self, payload: Dict[str, Any], context: Dict[str, Any]) -> str:
        callback_id = self._generate_id()
        now = self._now().isoformat()
        timezone_hint = payload.get("timezone") or payload.get("tz") or context.get("timezone")
        datetime_candidate = None
        for key in ("datetime", "time", "when", "schedule", "scheduled_time", "scheduledTime", "due_at"):
            if key in payload and payload[key]:
                datetime_candidate = payload[key]
                break
        due_info = self._parse_datetime(datetime_candidate, timezone_hint)
        notes = self._extract_notes(payload)
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO callbacks (
                    id, call_id, call_sid, phone_number, due_at, due_at_utc, timezone, notes, payload, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    callback_id,
                    context.get("call_id"),
                    context.get("call_sid"),
                    context.get("phone_number"),
                    due_info.get("due_at"),
                    due_info.get("due_at_utc"),
                    due_info.get("timezone") or self.default_timezone,
                    notes,
                    json.dumps(payload, ensure_ascii=False),
                    "pending",
                    now,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        logging.info("Callback recorded (id=%s, due=%s)", callback_id, due_info.get("due_at"))
        return callback_id

    def update_callback_status(self, callback_id: str, status: str, notes: Optional[str] = None) -> None:
        conn = self._connect()
        try:
            conn.execute(
                """
                UPDATE callbacks
                SET status = ?, updated_at = ?, notes = COALESCE(CASE WHEN ? IS NOT NULL THEN ? ELSE notes END, notes)
                WHERE id = ?
                """,
                (status, self._now().isoformat(), notes, notes, callback_id),
            )
            conn.commit()
        finally:
            conn.close()

    def fetch_due_callbacks(self, limit: int = 10) -> Any:
        now_iso = self._now().isoformat()
        conn = self._connect()
        try:
            cursor = conn.execute(
                """
                SELECT id, call_id, call_sid, phone_number, due_at, due_at_utc, timezone, notes, payload, status
                FROM callbacks
                WHERE status IN ('pending', 'error', 'retry')
                  AND (due_at_utc IS NULL OR due_at_utc <= ?)
                ORDER BY COALESCE(due_at_utc, due_at) ASC
                LIMIT ?
                """,
                (now_iso, limit),
            )
            rows = [
                {
                    "id": row[0],
                    "call_id": row[1],
                    "call_sid": row[2],
                    "phone_number": row[3],
                    "due_at": row[4],
                    "due_at_utc": row[5],
                    "timezone": row[6],
                    "notes": row[7],
                    "payload": json.loads(row[8]) if row[8] else {},
                    "status": row[9],
                }
                for row in cursor.fetchall()
            ]
        finally:
            conn.close()
        return rows

    # ------------------------------------------------------------------
    def record_contact(self, payload: Dict[str, Any], context: Dict[str, Any]) -> str:
        contact_id = self._generate_id()
        now = self._now().isoformat()
        email = None
        for key in ("email", "email_address", "emailAddress", "address"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                email = value.strip()
                break
        name = None
        for key in ("name", "full_name", "contact_name", "person", "first_last"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                name = value.strip()
                break
        company = None
        for key in ("company", "organisation", "organization", "business"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                company = value.strip()
                break
        notes = self._extract_notes(payload)

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO contacts (
                    id, call_id, call_sid, phone_number, email, name, company, notes, payload, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    contact_id,
                    context.get("call_id"),
                    context.get("call_sid"),
                    context.get("phone_number"),
                    email,
                    name,
                    company,
                    notes,
                    json.dumps(payload, ensure_ascii=False),
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        logging.info("Contact captured (id=%s, email=%s)", contact_id, email)
        return contact_id

    def record_message(self, payload: Dict[str, Any], context: Dict[str, Any], channel: str = "sms") -> str:
        message_id = self._generate_id()
        now = self._now().isoformat()
        target = payload.get("to") or payload.get("target") or payload.get("recipient")
        body = payload.get("body") or payload.get("message") or payload.get("text")
        status = payload.get("status") or "pending"
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO outbound_messages (
                    id, call_id, call_sid, phone_number, channel, target, body, payload, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message_id,
                    context.get("call_id"),
                    context.get("call_sid"),
                    context.get("phone_number"),
                    channel,
                    target,
                    body,
                    json.dumps(payload, ensure_ascii=False),
                    status,
                    now,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()
        logging.info("%s message queued (id=%s, target=%s)", channel.upper(), message_id, target)
        return message_id

    def record_call_summary(self, payload: Dict[str, Any], context: Dict[str, Any]) -> str:
        summary_id = self._generate_id()
        now = self._now().isoformat()

        summary_text = None
        for key in ("summary", "notes", "details", "message", "recap", "text"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                summary_text = value.strip()
                break

        disposition = None
        for key in ("disposition", "status", "outcome", "result"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                disposition = value.strip()
                break

        decision_maker_present = None
        for key in (
            "decision_maker_present",
            "decisionMakerPresent",
            "decision_maker",
            "decisionMakerAvailable",
            "decision_maker_available",
        ):
            if key in payload:
                decision_maker_present = self._interpret_bool(payload.get(key))
                break

        needs_callback = None
        for key in (
            "needs_callback",
            "needsCallback",
            "callback_needed",
            "callbackNeeded",
            "follow_up_required",
            "followUpRequired",
        ):
            if key in payload:
                needs_callback = self._interpret_bool(payload.get(key))
                break

        callback_reason = None
        for key in ("callback_reason", "follow_up_reason", "reason", "notes"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                callback_reason = value.strip()
                break
        if not callback_reason and decision_maker_present is False:
            callback_reason = "Decision maker unavailable"

        payload_json = json.dumps(payload, ensure_ascii=False) if payload else None

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO call_summaries (
                    id, call_id, call_sid, phone_number, summary, disposition,
                    decision_maker_present, needs_callback, callback_reason, payload, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    summary_id,
                    context.get("call_id"),
                    context.get("call_sid"),
                    context.get("phone_number"),
                    summary_text,
                    disposition,
                    None if decision_maker_present is None else int(decision_maker_present),
                    None if needs_callback is None else int(needs_callback),
                    callback_reason,
                    payload_json,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        logging.info(
            "Call summary captured (id=%s, needs_callback=%s, decision_maker_present=%s)",
            summary_id,
            needs_callback,
            decision_maker_present,
        )
        return summary_id

    def fetch_latest_call_summary(
        self, call_id: Optional[str] = None, call_sid: Optional[str] = None
    ) -> Optional[Dict[str, Any]]:
        clauses = []
        params: list = []
        if call_id:
            clauses.append("call_id = ?")
            params.append(call_id)
        if call_sid:
            clauses.append("call_sid = ?")
            params.append(call_sid)
        if not clauses:
            return None
        where = " OR ".join(clauses)

        conn = self._connect()
        try:
            cursor = conn.execute(
                f"""
                SELECT summary, disposition, decision_maker_present, needs_callback, callback_reason, payload, created_at
                FROM call_summaries
                WHERE {where}
                ORDER BY datetime(created_at) DESC
                LIMIT 1
                """,
                params,
            )
            row = cursor.fetchone()
        finally:
            conn.close()
        if not row:
            return None
        payload_raw = row[5]
        try:
            payload_obj = json.loads(payload_raw) if payload_raw else {}
        except Exception:
            payload_obj = {"raw": payload_raw}
        return {
            "summary": row[0],
            "disposition": row[1],
            "decision_maker_present": None if row[2] is None else bool(row[2]),
            "needs_callback": None if row[3] is None else bool(row[3]),
            "callback_reason": row[4],
            "payload": payload_obj,
            "created_at": row[6],
        }

    def record_call_outcome(
        self,
        payload: Dict[str, Any],
        context: Dict[str, Any],
        extra: Optional[Dict[str, Any]] = None,
    ) -> str:
        log_id = self._generate_id()
        now = self._now().isoformat()

        def _to_float(value):
            try:
                if value is None or value == "":
                    return None
                return float(value)
            except Exception:
                return None

        payload = payload or {}
        extra = extra or {}

        call_id = context.get("call_id") or payload.get("id")
        call_sid = context.get("call_sid") or payload.get("callSid") or (payload.get("transport") or {}).get("callSid")
        phone_number = context.get("phone_number") or (payload.get("customer") or {}).get("number")
        customer_number = (payload.get("customer") or {}).get("number") or phone_number
        provider_details = payload.get("phoneCallProviderDetails") or {}
        transport = payload.get("transport") or {}

        status = payload.get("status") or payload.get("callStatus")
        ended_reason = payload.get("endedReason") or payload.get("endReason") or payload.get("statusReason")
        provider = payload.get("phoneCallProvider") or payload.get("provider") or transport.get("provider")
        provider_status = provider_details.get("status") or provider_details.get("state") or transport.get("status")
        hangup = (
            payload.get("hangupReason")
            or payload.get("endedReason")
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
        extra_summary = None
        if extra:
            call_summary_block = extra.get("call_summary")
            if isinstance(call_summary_block, dict):
                extra_summary = call_summary_block.get("summary") or call_summary_block.get("notes")
            extra_summary = (
                extra.get("call_summary_text")
                or extra.get("summary")
                or extra_summary
            )
        summary = payload.get("summary") or payload.get("callSummary") or extra_summary
        duration_seconds = _to_float(
            payload.get("durationSeconds")
            or payload.get("duration")
            or transport.get("durationSeconds")
            or transport.get("duration")
        )
        cost = _to_float(payload.get("cost"))
        recording_url = (
            payload.get("recordingUrl")
            or payload.get("recordingURL")
            or (payload.get("recording") or {}).get("url")
        )
        transcript_path = extra.get("transcript_path") if extra else None
        events_path = extra.get("events_path") if extra else None

        payload_json = json.dumps(payload, ensure_ascii=False) if payload else None
        extra_json = json.dumps(extra, ensure_ascii=False) if extra else None

        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO call_logs (
                    id, call_id, call_sid, phone_number, customer_number, status, ended_reason,
                    provider, provider_status, hangup_reason, error, summary, duration_seconds,
                    cost, transcript_path, recording_url, events_path, extra, payload, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    call_id,
                    call_sid,
                    phone_number,
                    customer_number,
                    status,
                    ended_reason,
                    provider,
                    provider_status,
                    hangup,
                    error,
                    summary,
                    duration_seconds,
                    cost,
                    transcript_path,
                    recording_url,
                    events_path,
                    extra_json,
                    payload_json,
                    now,
                ),
            )
            conn.commit()
        finally:
            conn.close()

        logging.info(
            "Call outcome recorded (id=%s, call_id=%s, status=%s, provider=%s)",
            log_id,
            call_id,
            status,
            provider,
        )
        return log_id

    # ------------------------------------------------------------------
    def fetch_pending_messages(
        self,
        channel: str = "email",
        limit: int = 25,
        statuses: Optional[tuple] = None,
    ) -> list:
        channel = (channel or "").strip().lower()
        if not channel:
            return []
        limit = max(1, int(limit or 1))
        status_values = statuses or (None, "pending", "queued", "" )

        where_clauses = ["channel = ?"]
        params: list = [channel]
        if status_values:
            placeholders = []
            for value in status_values:
                if value is None:
                    placeholders.append("status IS NULL")
                else:
                    placeholders.append("status = ?")
                    params.append(value)
            where_clauses.append(f"({' OR '.join(placeholders)})")

        sql = (
            "SELECT id, call_id, call_sid, phone_number, channel, target, body, payload, status, created_at, updated_at "
            "FROM outbound_messages "
            f"WHERE {' AND '.join(where_clauses)} "
            "ORDER BY created_at ASC LIMIT ?"
        )
        params.append(limit)

        conn = self._connect()
        try:
            cursor = conn.execute(sql, params)
            rows = []
            for row in cursor.fetchall():
                payload_raw = row[7]
                try:
                    payload_obj = json.loads(payload_raw) if payload_raw else {}
                except Exception:
                    payload_obj = {"raw": payload_raw}
                rows.append(
                    {
                        "id": row[0],
                        "call_id": row[1],
                        "call_sid": row[2],
                        "phone_number": row[3],
                        "channel": row[4],
                        "target": row[5],
                        "body": row[6],
                        "payload": payload_obj,
                        "status": row[8],
                        "created_at": row[9],
                        "updated_at": row[10],
                    }
                )
            return rows
        finally:
            conn.close()

    def update_message_status(
        self,
        message_id: str,
        status: str,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        if not message_id:
            return
        status = status or ""
        now = self._now().isoformat()
        extra = extra or {}

        conn = self._connect()
        try:
            if extra:
                cursor = conn.execute(
                    "SELECT payload FROM outbound_messages WHERE id = ?",
                    (message_id,),
                )
                row = cursor.fetchone()
                payload_data = {}
                if row and row[0]:
                    try:
                        payload_data = json.loads(row[0])
                    except Exception:
                        payload_data = {"raw": row[0]}
                payload_data.setdefault("meta", {}).update(extra)
                conn.execute(
                    "UPDATE outbound_messages SET status = ?, payload = ?, updated_at = ? WHERE id = ?",
                    (status, json.dumps(payload_data, ensure_ascii=False), now, message_id),
                )
            else:
                conn.execute(
                    "UPDATE outbound_messages SET status = ?, updated_at = ? WHERE id = ?",
                    (status, now, message_id),
                )
            conn.commit()
        finally:
            conn.close()


__all__ = ["ActionStore"]
