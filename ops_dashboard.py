from __future__ import annotations

import csv
import io
import json
import os
import re
import signal
import shlex
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from flask import Flask, Response, flash, redirect, render_template_string, request, url_for

APP = Flask(__name__)
APP.secret_key = os.getenv("OPS_DASHBOARD_SECRET", "ops-dashboard-dev-secret")

DB_PATH = Path(os.getenv("ACTION_STORE_DB", "events/actions/action_store.db"))
EVENTS_DIR = Path(os.getenv("EVENTS_DIR", "events"))
ROOT_DIR = Path(__file__).resolve().parent
HOST = os.getenv("OPS_DASHBOARD_HOST", "127.0.0.1")
PORT = int(os.getenv("OPS_DASHBOARD_PORT", "5055"))
DEFAULT_LIMIT = int(os.getenv("OPS_DASHBOARD_LIMIT", "100"))
if isinstance(HOST, str) and HOST.strip().lower() == "localhost":
    HOST = "127.0.0.1"
DASHBOARD_VERSION = "ops-v4-2026-02-21"

DIALER_SCRIPT = os.getenv("OPS_DIALER_SCRIPT", "callvupdated.py").strip() or "callvupdated.py"
DIALER_ARGS = os.getenv("OPS_DIALER_ARGS", "").strip()
DIALER_MODE_DEFAULT = os.getenv("OPS_DIALER_MODE", "vapi").strip().lower() or "vapi"
SIP_START_SCRIPT = os.getenv("OPS_SIP_START_SCRIPT", "scripts/start_no_vapi.ps1").strip() or "scripts/start_no_vapi.ps1"
SIP_START_ARGS = os.getenv("OPS_SIP_START_ARGS", "").strip()
DIALER_PID_FILE = Path(os.getenv("OPS_DIALER_PID_FILE", str(EVENTS_DIR / "ops_dialer.pid")))
DIALER_LOG_FILE = Path(os.getenv("OPS_DIALER_LOG_FILE", str(EVENTS_DIR / "ops_dialer.log")))
CSV_FILE = Path(os.getenv("CSV_FILE", "outbound.csv"))
MAX_RETRY_ATTEMPTS = int(os.getenv("MAX_RETRY_ATTEMPTS", "3"))

INDEX_TEMPLATE = """
<!doctype html>
<html lang=\"en\">
<head>
  <meta charset=\"utf-8\" />
  <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" />
  <title>Outbound Caller Ops</title>
  <style>
    :root { --bg:#f5f7fb; --card:#fff; --ink:#0f172a; --muted:#64748b; --line:#dbe2ea; --warn:#b91c1c; --ok:#166534; }
    body { margin:0; font-family:"Segoe UI",sans-serif; background:var(--bg); color:var(--ink); }
    .wrap { max-width:1360px; margin:18px auto; padding:0 14px 28px; }
    h1 { margin:0 0 6px; font-size:30px; }
    .sub { margin:0 0 12px; color:var(--muted); font-size:13px; }
    .flash { margin:8px 0; padding:8px 10px; border-radius:8px; background:#ecfeff; border:1px solid #a5f3fc; color:#0f766e; font-size:13px; }
    .grid { display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); gap:10px; margin-bottom:12px; }
    .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:10px 12px; }
    .k { font-size:11px; color:var(--muted); margin-bottom:4px; text-transform:uppercase; }
    .v { font-size:24px; font-weight:700; }
    .panel { background:var(--card); border:1px solid var(--line); border-radius:10px; margin-bottom:12px; overflow:hidden; }
    .panel h2 { margin:0; padding:10px 12px; border-bottom:1px solid var(--line); font-size:15px; background:#f8fafc; }
    .toolbar { display:flex; gap:8px; flex-wrap:wrap; align-items:center; padding:10px 12px; border-bottom:1px solid var(--line); }
    .toolbar input,.toolbar select { border:1px solid var(--line); border-radius:8px; padding:6px 8px; font-size:13px; }
    .toolbar button,.toolbar a.btn { border:1px solid var(--line); background:#fff; border-radius:8px; padding:6px 10px; font-size:13px; text-decoration:none; color:var(--ink); cursor:pointer; }
    .toolbar .primary { background:#0f766e; color:#fff; border-color:#0f766e; }
    .toolbar .spacer { flex:1 1 auto; }
    table { width:100%; border-collapse:collapse; font-size:12.5px; }
    th,td { text-align:left; padding:8px 10px; border-bottom:1px solid var(--line); vertical-align:top; }
    th { color:var(--muted); font-weight:600; background:#fafafa; }
    .stack { max-height:420px; overflow:auto; }
    .warn { color:var(--warn); font-weight:600; }
    .ok { color:var(--ok); font-weight:600; }
    .muted { color:var(--muted); }
    .chip { display:inline-block; padding:2px 7px; border-radius:999px; font-size:11px; background:#eef2ff; color:#3730a3; border:1px solid #c7d2fe; }
    .chip.warn { background:#fee2e2; border-color:#fecaca; color:#991b1b; }
    .chip.ok { background:#dcfce7; border-color:#bbf7d0; color:#166534; }
    code { font-family:Consolas,"Courier New",monospace; font-size:12px; }
    @media (max-width:1200px){ .grid{grid-template-columns:repeat(3,minmax(0,1fr));} }
    @media (max-width:780px){ .grid{grid-template-columns:1fr;} }
  </style>
  {% if auto_refresh > 0 %}<meta http-equiv=\"refresh\" content=\"{{ auto_refresh }}\">{% endif %}
</head>
<body>
<div class=\"wrap\">
<h1>Outbound Caller Ops</h1>
<p class=\"sub\">Database: {{ db_path }} | Events: {{ events_dir }} | Auto refresh: {{ auto_refresh if auto_refresh > 0 else \"off\" }} | Version: {{ version }}</p>
{% with messages = get_flashed_messages() %}{% if messages %}{% for m in messages %}<div class=\"flash\">{{ m }}</div>{% endfor %}{% endif %}{% endwith %}

<div class=\"grid\">
  <div class=\"card\"><div class=\"k\">Calls (24h)</div><div class=\"v\">{{ stats.calls_24h }}</div></div>
  <div class=\"card\"><div class=\"k\">Connected (24h)</div><div class=\"v\">{{ stats.connected_24h }}</div></div>
  <div class=\"card\"><div class=\"k\">Likely Interested (7d)</div><div class=\"v\">{{ stats.interested_7d }}</div></div>
  <div class=\"card\"><div class=\"k\">Likely Booked (7d)</div><div class=\"v\">{{ stats.likely_booked_7d }}</div></div>
  <div class=\"card\"><div class=\"k\">Likely Bookings Missing Tools</div><div class=\"v\">{{ stats.calls_missing_tools }}</div></div>
  <div class=\"card\"><div class=\"k\">Tool Calls (24h)</div><div class=\"v\">{{ stats.tool_calls_24h }}</div></div>
  <div class=\"card\"><div class=\"k\">Booking Attempts (24h)</div><div class=\"v\">{{ stats.booking_attempts_24h }}</div></div>
  <div class=\"card\"><div class=\"k\">Booking Rejects (24h)</div><div class=\"v\">{{ stats.booking_rejects_24h }}</div></div>
  <div class=\"card\"><div class=\"k\">No Tool-Call Warnings (24h)</div><div class=\"v\">{{ stats.no_tool_call_warnings_24h }}</div></div>
  <div class=\"card\"><div class=\"k\">Pending Callbacks</div><div class=\"v\">{{ stats.pending_callbacks }}</div></div>
  <div class=\"card\"><div class=\"k\">Callbacks Due Today</div><div class=\"v\">{{ stats.callbacks_due_today }}</div></div>
  <div class=\"card\"><div class=\"k\">Overdue 1d+</div><div class=\"v\">{{ stats.callbacks_overdue_1d }}</div></div>
  <div class=\"card\"><div class=\"k\">Overdue 3d+</div><div class=\"v\">{{ stats.callbacks_overdue_3d }}</div></div>
</div>

<section class=\"panel\">
<h2>Controls</h2>
<div class=\"toolbar\">
<form method=\"post\" action=\"{{ url_for('dialer_start') }}\">
<select name=\"mode\">
  <option value=\"vapi\" {% if dialer.mode == 'vapi' %}selected{% endif %}>Vapi Dialer</option>
  <option value=\"sip\" {% if dialer.mode == 'sip' %}selected{% endif %}>SIP Outboundcaller</option>
</select>
<button type=\"submit\" class=\"primary\">Start Dialer</button>
</form>
<form method=\"post\" action=\"{{ url_for('dialer_stop') }}\"><button type=\"submit\">Stop Dialer Process</button></form>
<form method=\"post\" action=\"{{ url_for('set_stop') }}\"><input type=\"hidden\" name=\"state\" value=\"on\"><button type=\"submit\">Pause New Dials</button></form>
<form method=\"post\" action=\"{{ url_for('set_stop') }}\"><input type=\"hidden\" name=\"state\" value=\"off\"><button type=\"submit\">Allow New Dials</button></form>
<form method=\"post\" action=\"{{ url_for('run_callbacks_once') }}\"><button type=\"submit\">Run Callback Runner Once</button></form>
<span class=\"chip {{ 'warn' if stop_flag_exists else 'ok' }}\">Stop Flag: {{ 'ON' if stop_flag_exists else 'OFF' }}</span>
<span class=\"chip {{ 'ok' if dialer.running else 'warn' }}\">Dialer: {{ 'RUNNING' if dialer.running else 'STOPPED' }}</span>
<span class=\"chip\">Mode: {{ dialer.mode|upper }}</span>
<span class=\"chip {{ 'warn' if dialer.no_listen else 'ok' }}\">Listen: {{ 'OFF' if dialer.no_listen else 'ON' }}</span>
{% if dialer.pid %}<span class=\"chip\">PID: {{ dialer.pid }}</span>{% endif %}
<span class=\"spacer\"></span>
<a class=\"btn\" href=\"{{ url_for('export_calls_csv') }}\">Export Calls CSV</a>
<a class=\"btn\" href=\"{{ url_for('export_callbacks_csv') }}\">Export Callbacks CSV</a>
<a class=\"btn\" href=\"{{ url_for('export_reconcile_csv') }}\">Export Reconcile CSV</a>
<a class=\"btn\" href=\"{{ url_for('export_lead_tracker_csv') }}\">Export Lead Tracker CSV</a>
<form method=\"post\" action=\"{{ url_for('export_lead_tracker_snapshot') }}\"><button type=\"submit\">Snapshot Lead Tracker</button></form>
</div>
</section>

<section class=\"panel\">
<h2>Callback Queue</h2>
<div class=\"stack\"><table><thead><tr><th>Due</th><th>Phone</th><th>Name</th><th>Status</th><th>Overdue</th><th>Disposition</th><th>Reason/Notes</th><th>Action</th></tr></thead><tbody>
{% for row in callback_queue %}
<tr>
<td>{{ row.due_at }}</td>
<td>{% if row.call_id %}<a href=\"{{ url_for('call_detail', call_id=row.call_id) }}\"><code>{{ row.phone_number }}</code></a>{% else %}{{ row.phone_number }}{% endif %}</td>
<td>{{ row.name or '-' }}</td>
<td>{{ row.status }}</td>
<td>{% if row.overdue %}<span class=\"chip warn\">OVERDUE</span>{% else %}<span class=\"muted\">-</span>{% endif %}</td>
<td>{{ row.disposition or '-' }}</td>
<td>{{ row.reason_or_notes or '-' }}</td>
<td>{% if row.status in ['pending','retry','error','dialling'] %}<form method=\"post\" action=\"{{ url_for('complete_callback', callback_id=row.id) }}\"><button type=\"submit\">Mark Completed</button></form>{% else %}<span class=\"muted\">-</span>{% endif %}</td>
</tr>
{% endfor %}
</tbody></table></div></section>

<section class=\"panel\">
<h2>Next Best 50 Outbound</h2>
<div class=\"stack\"><table><thead><tr><th>Phone</th><th>Call Status</th><th>Next Action</th><th>Attempts</th><th>Last Called</th><th>DNC</th><th>Duplicate</th></tr></thead><tbody>
{% for row in next_best %}
<tr>
<td><code>{{ row.phone }}</code></td>
<td>{{ row.call_status }}</td>
<td>{{ row.next_action }}</td>
<td>{{ row.attempts }}</td>
<td>{{ row.last_called_at or '-' }}</td>
<td>{% if row.dnc %}<span class=\"chip warn\">YES</span>{% else %}<span class=\"muted\">no</span>{% endif %}</td>
<td>{% if row.duplicate_count|int > 1 %}<span class=\"chip warn\">x{{ row.duplicate_count }}</span>{% else %}<span class=\"muted\">-</span>{% endif %}</td>
</tr>
{% endfor %}
</tbody></table></div></section>

<section class=\"panel\">
<h2>Latest Vapi Call IDs</h2>
<div class=\"stack\"><table><thead><tr><th>Created</th><th>Call ID</th><th>Phone</th><th>Status</th></tr></thead><tbody>
{% for row in vapi_call_ids %}
<tr><td>{{ row.created_at }}</td><td><a href=\"{{ url_for('call_detail', call_id=row.call_id) }}\"><code>{{ row.call_id }}</code></a></td><td>{{ row.phone_number }}</td><td>{{ row.status }}</td></tr>
{% endfor %}
</tbody></table></div></section>

<section class=\"panel\">
<h2>Latest Calls</h2>
<form method=\"get\" class=\"toolbar\">
<input type=\"text\" name=\"q\" value=\"{{ filters.q }}\" placeholder=\"Search call id / phone / summary\">
<select name=\"status\"><option value=\"\">Any status</option>{% for st in status_options %}<option value=\"{{ st }}\" {% if filters.status == st %}selected{% endif %}>{{ st }}</option>{% endfor %}</select>
<select name=\"booking_only\"><option value=\"\">All calls</option><option value=\"1\" {% if filters.booking_only == '1' %}selected{% endif %}>Likely booked only</option><option value=\"0\" {% if filters.booking_only == '0' %}selected{% endif %}>Not likely booked only</option></select>
<select name=\"missing_tools_only\"><option value=\"\">All tool states</option><option value=\"1\" {% if filters.missing_tools_only == '1' %}selected{% endif %}>Likely booked + missing tools</option></select>
<input type=\"date\" name=\"date_from\" value=\"{{ filters.date_from }}\">
<input type=\"date\" name=\"date_to\" value=\"{{ filters.date_to }}\">
<select name=\"limit\">{% for n in [40,100,200,500] %}<option value=\"{{ n }}\" {% if filters.limit|int == n %}selected{% endif %}>{{ n }} rows</option>{% endfor %}</select>
<select name=\"refresh\"><option value=\"0\" {% if auto_refresh == 0 %}selected{% endif %}>Refresh off</option><option value=\"5\" {% if auto_refresh == 5 %}selected{% endif %}>Refresh 5s</option><option value=\"10\" {% if auto_refresh == 10 %}selected{% endif %}>Refresh 10s</option><option value=\"20\" {% if auto_refresh == 20 %}selected{% endif %}>Refresh 20s</option></select>
<button type=\"submit\" class=\"primary\">Apply</button><a class=\"btn\" href=\"{{ url_for('ops') }}\">Reset</a>
</form>
<div class=\"stack\"><table><thead><tr><th>Created</th><th>Call ID</th><th>Phone</th><th>Dialed</th><th>Status</th><th>Prompt</th><th>Summary</th><th>Booking Signal</th><th>Date Flag</th><th>Tool Events</th></tr></thead><tbody>
{% for row in calls %}
<tr>
<td>{{ row.created_at }}</td>
<td><a href=\"{{ url_for('call_detail', call_id=row.call_id) }}\"><code>{{ row.call_id }}</code></a></td>
<td>{{ row.phone_number }}</td>
<td>{{ row.customer_number or row.phone_number }}</td>
<td>{{ row.status }}</td>
<td>{% if row.prompt_version %}<span class=\"chip\">{{ row.prompt_version }}</span>{% else %}<span class=\"muted\">n/a</span>{% endif %}</td>
<td>{{ row.summary }}</td>
<td>{% if row.booking_signal|int == 1 %}<span class=\"chip ok\">Likely booked</span>{% else %}<span class=\"muted\">None</span>{% endif %}</td>
<td>{% if row.date_flag %}<span class=\"chip warn\">{{ row.date_flag }}</span>{% else %}<span class=\"muted\">ok</span>{% endif %}</td>
<td>{% if row.tool_events|int == 0 and row.booking_signal|int == 1 %}<span class=\"warn\">0 (missing)</span>{% elif row.tool_events|int == 0 %}<span class=\"muted\">0</span>{% else %}<span class=\"ok\">{{ row.tool_events }}</span>{% endif %}</td>
</tr>
{% endfor %}
</tbody></table></div></section>

<section class=\"panel\"><h2>Booking Reconciliation</h2><div class=\"stack\"><table><thead><tr><th>Call ID</th><th>Phone</th><th>Likely Booked</th><th>Tool Events</th><th>Callbacks</th><th>Outcome</th></tr></thead><tbody>
{% for row in reconcile %}<tr><td><a href=\"{{ url_for('call_detail', call_id=row.call_id) }}\"><code>{{ row.call_id }}</code></a></td><td>{{ row.phone_number }}</td><td>{{ 'yes' if row.booking_signal else 'no' }}</td><td>{{ row.tool_events }}</td><td>{{ row.callback_count }}</td><td>{% if row.booking_signal and row.tool_events == 0 %}<span class=\"warn\">Likely booked in Vapi only</span>{% elif row.booking_signal and row.tool_events > 0 %}<span class=\"ok\">Booked + tracked</span>{% else %}<span class=\"muted\">No booking signal</span>{% endif %}</td></tr>{% endfor %}
</tbody></table></div></section>

<section class=\"panel\"><h2>Error Panel (recent)</h2><div class=\"stack\"><table><thead><tr><th>Created</th><th>Call ID</th><th>Status</th><th>Error</th></tr></thead><tbody>
{% for row in errors %}<tr><td>{{ row.created_at }}</td><td><a href=\"{{ url_for('call_detail', call_id=row.call_id) }}\"><code>{{ row.call_id }}</code></a></td><td>{{ row.status }}</td><td class=\"warn\">{{ row.error }}</td></tr>{% endfor %}
</tbody></table></div></section>

</div></body></html>
"""

DETAIL_TEMPLATE = """
<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\" /><meta name=\"viewport\" content=\"width=device-width, initial-scale=1\" /><title>Call Detail</title>
<style>body{margin:0;font-family:"Segoe UI",sans-serif;background:#f5f7fb;color:#0f172a}.wrap{max-width:1200px;margin:20px auto;padding:0 14px 24px}.panel{background:#fff;border:1px solid #dbe2ea;border-radius:10px;margin-bottom:12px;overflow:hidden}.panel h2{margin:0;padding:10px 12px;font-size:15px;border-bottom:1px solid #dbe2ea;background:#f8fafc}.pad{padding:10px 12px}.muted{color:#64748b}pre{white-space:pre-wrap;word-break:break-word;font-family:Consolas,"Courier New",monospace;font-size:12px;margin:0}table{width:100%;border-collapse:collapse;font-size:12.5px}th,td{text-align:left;padding:8px 10px;border-bottom:1px solid #e5e7eb;vertical-align:top}th{color:#64748b;font-weight:600;background:#fafafa}.warn{color:#b91c1c;font-weight:600}a{color:#0f766e;text-decoration:none}</style></head>
<body><div class=\"wrap\"><p><a href=\"{{ url_for('ops') }}\">← Back to dashboard</a></p>
<div class=\"panel\"><h2>Call Meta</h2><div class=\"pad\"><table>
<tr><th>Call ID</th><td><code>{{ call.call_id }}</code></td></tr><tr><th>Call SID</th><td>{{ call.call_sid }}</td></tr><tr><th>Phone</th><td>{{ call.phone_number }}</td></tr><tr><th>Dialed</th><td>{{ call.customer_number or call.phone_number }}</td></tr><tr><th>Status</th><td>{{ call.status }}</td></tr><tr><th>Created</th><td>{{ call.created_at }}</td></tr><tr><th>Summary</th><td>{{ call.summary }}</td></tr><tr><th>Error</th><td class=\"warn\">{{ call.error }}</td></tr><tr><th>Prompt Version</th><td>{{ prompt_version or 'n/a' }}</td></tr>
</table></div></div>
<div class=\"panel\"><h2>Tool Events</h2><div class=\"pad\"><table><thead><tr><th>Created</th><th>Tool</th><th>Payload</th></tr></thead><tbody>{% for row in tool_events %}<tr><td>{{ row.created_at }}</td><td>{{ row.tool_name }}</td><td><pre>{{ row.payload }}</pre></td></tr>{% endfor %}</tbody></table></div></div>
<div class=\"panel\"><h2>Callbacks</h2><div class=\"pad\"><table><thead><tr><th>Created</th><th>Due At</th><th>Timezone</th><th>Status</th><th>Notes</th></tr></thead><tbody>{% for row in callbacks %}<tr><td>{{ row.created_at }}</td><td>{{ row.due_at }}</td><td>{{ row.timezone }}</td><td>{{ row.status }}</td><td>{{ row.notes }}</td></tr>{% endfor %}</tbody></table></div></div>
<div class=\"panel\"><h2>Transcript</h2><div class=\"pad\">{% if transcript_text %}<pre>{{ transcript_text }}</pre>{% else %}<p class=\"muted\">Transcript not found.</p>{% endif %}</div></div>
<div class=\"panel\"><h2>Raw Payload</h2><div class=\"pad\"><pre>{{ call.payload }}</pre></div></div>
</div></body></html>
"""


def _dialer_script_path() -> Path:
    script = Path(DIALER_SCRIPT)
    if not script.is_absolute():
        script = ROOT_DIR / script
    return script


def _sip_start_script_path() -> Path:
    script = Path(SIP_START_SCRIPT)
    if not script.is_absolute():
        script = ROOT_DIR / script
    return script


def _split_dialer_args(raw_args: str) -> List[str]:
    if not raw_args:
        return []
    try:
        return shlex.split(raw_args, posix=os.name != "nt")
    except Exception:
        return raw_args.split()


def _dialer_command(mode: str) -> List[str]:
    if mode == "sip":
        cmd = ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(_sip_start_script_path())]
        cmd.extend(_split_dialer_args(SIP_START_ARGS))
        return cmd
    cmd = [sys.executable, str(_dialer_script_path())]
    cmd.extend(_split_dialer_args(DIALER_ARGS))
    return cmd


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            proc = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            out = (proc.stdout or "").strip()
            if not out or out.upper().startswith("INFO:"):
                return False
            return f'"{pid}"' in out or f",{pid}," in out
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _read_dialer_state() -> Dict[str, Any]:
    if not DIALER_PID_FILE.exists():
        return {}
    try:
        payload = json.loads(DIALER_PID_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return payload if isinstance(payload, dict) else {}


def _write_dialer_state(payload: Dict[str, Any]) -> None:
    DIALER_PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    DIALER_PID_FILE.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding="utf-8")


def _clear_dialer_state() -> None:
    try:
        if DIALER_PID_FILE.exists():
            DIALER_PID_FILE.unlink()
    except Exception:
        pass


def _dialer_status() -> Dict[str, Any]:
    state = _read_dialer_state()
    pid_raw = state.get("pid")
    try:
        pid = int(pid_raw) if pid_raw is not None else None
    except Exception:
        pid = None
    running = _is_pid_running(pid) if isinstance(pid, int) else False
    mode = str(state.get("mode") or DIALER_MODE_DEFAULT or "vapi").strip().lower()
    if mode not in {"vapi", "sip"}:
        mode = "vapi"
    if isinstance(pid, int) and not running:
        _clear_dialer_state()
    return {
        "running": bool(running),
        "pid": pid if isinstance(pid, int) else None,
        "mode": mode,
        "no_listen": "--no-listen" in " ".join(str(x) for x in (state.get("command") or [])),
        "started_at": state.get("started_at"),
        "command": state.get("command"),
        "log_file": str(DIALER_LOG_FILE),
    }


def _start_dialer_process(mode: Optional[str] = None) -> Dict[str, Any]:
    status = _dialer_status()
    if status["running"]:
        return status

    mode_value = str(mode or DIALER_MODE_DEFAULT or "vapi").strip().lower()
    if mode_value not in {"vapi", "sip"}:
        mode_value = "vapi"

    if mode_value == "sip":
        script = _sip_start_script_path()
        if not script.exists():
            raise FileNotFoundError(f"SIP start script not found: {script}")
    else:
        script = _dialer_script_path()
        if not script.exists():
            raise FileNotFoundError(f"Dialer script not found: {script}")

    cmd = _dialer_command(mode_value)
    DIALER_LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    launch_line = f"\n[{datetime.now(timezone.utc).isoformat(timespec='seconds')}] launching: {' '.join(cmd)}\n"
    with DIALER_LOG_FILE.open("a", encoding="utf-8", newline="\n") as log_fh:
        log_fh.write(launch_line)
        popen_kwargs: Dict[str, Any] = {
            "cwd": str(ROOT_DIR),
            "stdout": log_fh,
            "stderr": subprocess.STDOUT,
            "stdin": subprocess.DEVNULL,
        }
        if os.name == "nt":
            creationflags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
                subprocess, "CREATE_NEW_PROCESS_GROUP", 0
            )
            proc = subprocess.Popen(cmd, creationflags=creationflags, **popen_kwargs)
        else:
            proc = subprocess.Popen(cmd, start_new_session=True, **popen_kwargs)

    _write_dialer_state(
        {
            "pid": proc.pid,
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "command": cmd,
            "script": str(script),
            "mode": mode_value,
            "log_file": str(DIALER_LOG_FILE),
        }
    )
    return _dialer_status()


def _stop_dialer_process() -> Dict[str, Any]:
    status = _dialer_status()
    pid = status.get("pid")
    if not isinstance(pid, int):
        return status

    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            timeout=15,
        )
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    if not _is_pid_running(pid):
        _clear_dialer_state()
    return _dialer_status()


def _db_exists() -> bool:
    return DB_PATH.exists()


def _query_all(query: str, params: tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
    if not _db_exists():
        return []
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        cur = conn.execute(query, params)
        return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def _query_one(query: str, params: tuple[Any, ...] = ()) -> Any:
    rows = _query_all(query, params)
    if not rows:
        return None
    first = rows[0]
    return next(iter(first.values())) if first else None


def _count_log_phrase_recent(log_path: Path, phrase: str, hours: int = 24) -> int:
    if not log_path.exists():
        return 0
    try:
        text = log_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return 0
    lines = text.splitlines()
    if not lines:
        return 0
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None)
    cutoff = cutoff - timedelta(hours=max(1, int(hours)))
    ts_pattern = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
    count = 0
    for line in lines:
        if phrase not in line:
            continue
        m = ts_pattern.match(line.strip())
        if not m:
            count += 1
            continue
        try:
            ts = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
        except Exception:
            count += 1
            continue
        if ts >= cutoff:
            count += 1
    return count


def _extract_prompt_version(payload_text: str) -> Optional[str]:
    if not isinstance(payload_text, str) or not payload_text.strip():
        return None
    try:
        payload = json.loads(payload_text)
    except Exception:
        return None
    messages = payload.get("messages")
    if not isinstance(messages, list):
        return None
    for item in messages:
        if isinstance(item, dict) and str(item.get("role", "")).lower() == "system":
            text = str(item.get("message") or "")
            m = re.search(r"LISA\s+(\d+(?:\.\d+)?)", text, flags=re.IGNORECASE)
            if m:
                return f"LISA {m.group(1)}"
    return None


def _booking_signal_from_summary(summary: str) -> int:
    s = (summary or "").lower()
    return 1 if any(t in s for t in ("booked", "calendar invite", "scheduled", "appointment")) else 0


def _booking_signal_from_text(text: str) -> int:
    s = (text or "").lower()
    hits = (
        "booked",
        "calendar invite",
        "scheduled",
        "appointment",
        "all set",
        "lock that in",
        "google calendar",
    )
    return 1 if any(t in s for t in hits) else 0


def _date_flag(text: str) -> str:
    s = (text or "").lower()
    if "2024" in s or "2023" in s:
        return "past-year"
    if "october" in s and "february" in s:
        return "month-mismatch"
    if ("tomorrow" in s and "wednesday" in s) and ("14th" in s or "fourteenth" in s):
        return "weekday-mismatch"
    if "tomorrow" in s and any(t in s for t in ("14th", "fourteenth")):
        return "relative-date-mismatch"
    return ""


def _phone_key(value: Any) -> str:
    digits = re.sub(r"\D", "", str(value or ""))
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("0") and len(digits) >= 9:
        return "353" + digits[1:]
    return digits


def _normalize_lead_status(value: Any) -> str:
    raw = str(value or "").strip().lower()
    alias = {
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
    return alias.get(raw, "Not Called")


def _is_dnc_text(*values: Any) -> bool:
    text = " ".join(str(v or "") for v in values).lower()
    return any(
        token in text
        for token in ("do not call", "dnc", "remove me", "take me off", "stop calling", "dont call", "don't call", "unsubscribe")
    )


def _load_dnc_phone_keys() -> set[str]:
    keys: set[str] = set()
    rows = _query_all(
        """
        SELECT phone_number, disposition, callback_reason, summary FROM call_summaries
        UNION ALL
        SELECT phone_number, '' AS disposition, '' AS callback_reason, summary FROM call_logs
        """
    )
    for row in rows:
        if _is_dnc_text(row.get("disposition"), row.get("callback_reason"), row.get("summary")):
            k = _phone_key(row.get("phone_number"))
            if k:
                keys.add(k)
    return keys


def _next_best_outbound(limit: int = 50) -> List[Dict[str, Any]]:
    if not CSV_FILE.exists():
        return []
    attempt_rows = _query_all(
        """
        SELECT COALESCE(NULLIF(customer_number, ''), phone_number) AS dialed_phone, COUNT(1) AS attempts, MAX(created_at) AS last_called_at
        FROM call_logs
        GROUP BY COALESCE(NULLIF(customer_number, ''), phone_number)
        """
    )
    attempts_map: Dict[str, Dict[str, Any]] = {}
    for row in attempt_rows:
        k = _phone_key(row.get("dialed_phone"))
        if k:
            attempts_map[k] = {"attempts": int(row.get("attempts") or 0), "last_called_at": row.get("last_called_at")}
    dnc_keys = _load_dnc_phone_keys()
    rows: List[Dict[str, Any]] = []
    duplicate_counts: Dict[str, int] = {}
    with CSV_FILE.open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            phone = str(row.get("phone") or "").strip()
            if not phone:
                continue
            key = _phone_key(phone)
            duplicate_counts[key] = duplicate_counts.get(key, 0) + 1
            call_status = _normalize_lead_status(row.get("Call Status") or row.get("call_status") or row.get("status"))
            next_action = str(row.get("Next Action") or row.get("next_action") or "").strip().title() or "Call"
            notes = str(row.get("Notes") or row.get("notes") or row.get("Outcome Notes") or row.get("outcome_notes") or "")
            dnc = key in dnc_keys or _is_dnc_text(call_status, notes)
            attempt_info = attempts_map.get(key, {"attempts": 0, "last_called_at": None})
            attempts = int(attempt_info.get("attempts") or 0)
            if call_status in {"Called - Callback Requested", "Called - Booked", "Called - Do Not Call", "Called - Not Interested", "Called - Bad Number"}:
                continue
            if next_action in {"Callback", "Close"}:
                continue
            if dnc:
                continue
            if attempts >= max(1, MAX_RETRY_ATTEMPTS):
                continue
            rows.append(
                {
                    "phone": phone,
                    "call_status": call_status,
                    "next_action": next_action if next_action in {"Call", "Retry"} else "Call",
                    "attempts": attempts,
                    "last_called_at": attempt_info.get("last_called_at"),
                    "dnc": dnc,
                    "key": key,
                }
            )
    for row in rows:
        row["duplicate_count"] = duplicate_counts.get(row.get("key") or "", 1)
    rows.sort(key=lambda r: (int(r.get("attempts") or 0), str(r.get("last_called_at") or "")))
    return rows[: max(1, limit)]


def _read_transcript_text_by_call_id(call_id: str) -> str:
    if not call_id:
        return ""
    p = EVENTS_DIR / f"{call_id}.transcript.json"
    if not p.exists():
        return ""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return ""
    if isinstance(data, dict):
        return str(data.get("transcriptText") or "")
    return ""


def _parse_filters() -> Dict[str, Any]:
    try:
        limit = int(request.args.get("limit") or DEFAULT_LIMIT)
    except Exception:
        limit = DEFAULT_LIMIT
    try:
        refresh = int(request.args.get("refresh") or 0)
    except Exception:
        refresh = 0
    return {
        "q": (request.args.get("q") or "").strip(),
        "status": (request.args.get("status") or "").strip(),
        "booking_only": (request.args.get("booking_only") or "").strip(),
        "missing_tools_only": (request.args.get("missing_tools_only") or "").strip(),
        "date_from": (request.args.get("date_from") or "").strip(),
        "date_to": (request.args.get("date_to") or "").strip(),
        "limit": max(20, min(limit, 1000)),
        "refresh": refresh if refresh in (0, 5, 10, 20) else 0,
    }


def _build_calls_query(filters: Dict[str, Any]) -> tuple[str, List[Any]]:
    where = []
    params: List[Any] = []
    if filters["q"]:
        where.append("(c.call_id LIKE ? OR c.phone_number LIKE ? OR c.summary LIKE ?)")
        needle = f"%{filters['q']}%"
        params.extend([needle, needle, needle])
    if filters["status"]:
        where.append("c.status = ?")
        params.append(filters["status"])
    if filters["date_from"]:
        where.append("date(c.created_at) >= date(?)")
        params.append(filters["date_from"])
    if filters["date_to"]:
        where.append("date(c.created_at) <= date(?)")
        params.append(filters["date_to"])
    where_sql = f"WHERE {' AND '.join(where)}" if where else ""
    q = f"""
        SELECT c.created_at, c.call_id, c.call_sid, c.phone_number, c.customer_number, c.status,
               SUBSTR(COALESCE(c.summary, ''), 1, 260) AS summary,
               c.payload,
               COALESCE((SELECT COUNT(1) FROM tool_events t WHERE (t.call_id = c.call_id AND c.call_id IS NOT NULL) OR (t.call_sid = c.call_sid AND c.call_sid IS NOT NULL) OR (t.phone_number = c.phone_number AND c.phone_number IS NOT NULL)), 0) AS tool_events,
               COALESCE((SELECT COUNT(1) FROM callbacks cb WHERE (cb.call_id = c.call_id AND c.call_id IS NOT NULL) OR (cb.call_sid = c.call_sid AND c.call_sid IS NOT NULL) OR (cb.phone_number = c.phone_number AND c.phone_number IS NOT NULL)), 0) AS callback_count
        FROM call_logs c
        {where_sql}
        ORDER BY c.created_at DESC
        LIMIT ?
    """
    params.append(filters["limit"])
    return q, params


def _decorate_calls(rows: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for row in rows:
        summary = row.get("summary") or ""
        transcript_text = _read_transcript_text_by_call_id(str(row.get("call_id") or ""))
        combined_text = "\n".join([str(summary), str(transcript_text)]).strip()
        row["booking_signal"] = _booking_signal_from_text(combined_text)
        row["date_flag"] = _date_flag(combined_text)
        row["prompt_version"] = _extract_prompt_version(str(row.get("payload") or ""))
        out.append(row)
    return out


def _filter_calls_post(rows: List[Dict[str, Any]], filters: Dict[str, Any]) -> List[Dict[str, Any]]:
    data = rows
    if filters["booking_only"] in ("0", "1"):
        b = int(filters["booking_only"])
        data = [r for r in data if int(r.get("booking_signal") or 0) == b]
    if filters["missing_tools_only"] == "1":
        data = [r for r in data if int(r.get("booking_signal") or 0) == 1 and int(r.get("tool_events") or 0) == 0]
    return data


def _stats() -> Dict[str, Any]:
    no_tool_warning_count = _count_log_phrase_recent(DIALER_LOG_FILE, "NO TOOL CALLS DETECTED", hours=24)
    return {
        "calls_24h": _query_one("SELECT COUNT(1) AS c FROM call_logs WHERE created_at >= datetime('now', '-1 day')") or 0,
        "connected_24h": _query_one("SELECT COUNT(1) AS c FROM call_logs WHERE created_at >= datetime('now', '-1 day') AND COALESCE(status,'') NOT IN ('failed','error')") or 0,
        "interested_7d": _query_one("SELECT COUNT(1) AS c FROM call_logs WHERE created_at >= datetime('now', '-7 day') AND LOWER(COALESCE(summary,'')) LIKE '%agreed%'") or 0,
        "likely_booked_7d": _query_one("SELECT COUNT(1) AS c FROM call_logs WHERE created_at >= datetime('now', '-7 day') AND (LOWER(COALESCE(summary,'')) LIKE '%booked%' OR LOWER(COALESCE(summary,'')) LIKE '%calendar invite%' OR LOWER(COALESCE(summary,'')) LIKE '%scheduled%')") or 0,
        "calls_missing_tools": _query_one("SELECT COUNT(1) AS c FROM call_logs c WHERE c.created_at >= datetime('now', '-7 day') AND (LOWER(COALESCE(c.summary,'')) LIKE '%booked%' OR LOWER(COALESCE(c.summary,'')) LIKE '%calendar invite%' OR LOWER(COALESCE(c.summary,'')) LIKE '%scheduled%') AND COALESCE((SELECT COUNT(1) FROM tool_events t WHERE (t.call_id = c.call_id AND c.call_id IS NOT NULL) OR (t.call_sid = c.call_sid AND c.call_sid IS NOT NULL) OR (t.phone_number = c.phone_number AND c.phone_number IS NOT NULL)),0)=0") or 0,
        "tool_calls_24h": _query_one("SELECT COUNT(1) AS c FROM tool_events WHERE created_at >= datetime('now', '-1 day')") or 0,
        "booking_attempts_24h": _query_one(
            """
            SELECT COUNT(1) AS c
            FROM tool_events
            WHERE created_at >= datetime('now', '-1 day')
              AND LOWER(COALESCE(tool_name,'')) NOT LIKE '%.result'
              AND (
                LOWER(COALESCE(tool_name,'')) LIKE '%google_calendar_tool%'
                OR LOWER(COALESCE(tool_name,'')) LIKE '%google_calendar_create_event_tool%'
                OR LOWER(COALESCE(tool_name,'')) LIKE '%create_event%'
                OR LOWER(COALESCE(tool_name,'')) LIKE '%schedule_meeting%'
              )
            """
        ) or 0,
        "booking_rejects_24h": _query_one(
            """
            SELECT COUNT(1) AS c
            FROM tool_events
            WHERE created_at >= datetime('now', '-1 day')
              AND (
                LOWER(COALESCE(payload,'')) LIKE '%invalid_past_datetime%'
                OR LOWER(COALESCE(payload,'')) LIKE '%invalid_past_year%'
              )
            """
        ) or 0,
        "no_tool_call_warnings_24h": no_tool_warning_count,
        "pending_callbacks": _query_one("SELECT COUNT(1) AS c FROM callbacks WHERE status IN ('pending','retry','error')") or 0,
        "callbacks_due_today": _query_one("SELECT COUNT(1) AS c FROM callbacks WHERE status IN ('pending','retry','error') AND date(COALESCE(due_at_utc, due_at)) = date('now')") or 0,
        "callbacks_overdue_1d": _query_one("SELECT COUNT(1) AS c FROM callbacks WHERE status IN ('pending','retry','error') AND datetime(COALESCE(due_at_utc, due_at)) <= datetime('now', '-1 day')") or 0,
        "callbacks_overdue_3d": _query_one("SELECT COUNT(1) AS c FROM callbacks WHERE status IN ('pending','retry','error') AND datetime(COALESCE(due_at_utc, due_at)) <= datetime('now', '-3 day')") or 0,
    }


def _reconcile_rows(limit: int = 100) -> List[Dict[str, Any]]:
    rows = _query_all("""
        SELECT c.call_id, c.phone_number, c.summary,
               COALESCE((SELECT COUNT(1) FROM tool_events t WHERE (t.call_id = c.call_id AND c.call_id IS NOT NULL) OR (t.call_sid = c.call_sid AND c.call_sid IS NOT NULL) OR (t.phone_number = c.phone_number AND c.phone_number IS NOT NULL)),0) AS tool_events,
               COALESCE((SELECT COUNT(1) FROM callbacks cb WHERE (cb.call_id = c.call_id AND c.call_id IS NOT NULL) OR (cb.call_sid = c.call_sid AND c.call_sid IS NOT NULL) OR (cb.phone_number = c.phone_number AND c.phone_number IS NOT NULL)),0) AS callback_count
        FROM call_logs c ORDER BY c.created_at DESC LIMIT ?
    """, (limit,))
    for r in rows:
        r["booking_signal"] = _booking_signal_from_summary(r.get("summary") or "")
    return rows


def _error_rows(limit: int = 60) -> List[Dict[str, Any]]:
    return _query_all("SELECT created_at, call_id, status, SUBSTR(COALESCE(error,''),1,220) AS error FROM call_logs WHERE COALESCE(error,'') <> '' ORDER BY created_at DESC LIMIT ?", (limit,))


def _recent_vapi_call_ids(limit: int = 30) -> List[Dict[str, Any]]:
    return _query_all(
        """
        SELECT c.created_at, c.call_id, c.phone_number, c.status
        FROM call_logs c
        JOIN (
            SELECT call_id, MAX(created_at) AS created_at
            FROM call_logs
            WHERE COALESCE(call_id,'') <> ''
            GROUP BY call_id
        ) latest
          ON latest.call_id = c.call_id AND latest.created_at = c.created_at
        ORDER BY c.created_at DESC
        LIMIT ?
        """,
        (limit,),
    )


def _status_options() -> List[str]:
    rows = _query_all("SELECT DISTINCT COALESCE(status,'') AS s FROM call_logs ORDER BY s")
    return [str(r.get("s")) for r in rows if r.get("s")]


def _load_call(call_id: str) -> Optional[Dict[str, Any]]:
    rows = _query_all("SELECT * FROM call_logs WHERE call_id = ? ORDER BY created_at DESC LIMIT 1", (call_id,))
    return rows[0] if rows else None


def _load_call_tool_events(call: Dict[str, Any]) -> List[Dict[str, Any]]:
    return _query_all("""
        SELECT created_at, tool_name, payload FROM tool_events
        WHERE (call_id = ? AND ? IS NOT NULL) OR (call_sid = ? AND ? IS NOT NULL) OR (phone_number = ? AND ? IS NOT NULL)
        ORDER BY created_at DESC
    """, (call.get("call_id"), call.get("call_id"), call.get("call_sid"), call.get("call_sid"), call.get("phone_number"), call.get("phone_number")))


def _load_call_callbacks(call: Dict[str, Any]) -> List[Dict[str, Any]]:
    return _query_all("""
        SELECT created_at, due_at, timezone, status, notes FROM callbacks
        WHERE (call_id = ? AND ? IS NOT NULL) OR (call_sid = ? AND ? IS NOT NULL) OR (phone_number = ? AND ? IS NOT NULL)
        ORDER BY created_at DESC
    """, (call.get("call_id"), call.get("call_id"), call.get("call_sid"), call.get("call_sid"), call.get("phone_number"), call.get("phone_number")))


def _callback_queue_rows(limit: int = 120) -> List[Dict[str, Any]]:
    rows = _query_all(
        """
        SELECT
            cb.id,
            cb.created_at,
            cb.call_id,
            cb.phone_number,
            cb.due_at,
            cb.due_at_utc,
            cb.timezone,
            cb.status,
            cb.notes,
            ct.name,
            (
                SELECT cs.disposition
                FROM call_summaries cs
                WHERE (cs.call_id = cb.call_id AND cb.call_id IS NOT NULL)
                   OR (cs.phone_number = cb.phone_number AND cb.phone_number IS NOT NULL)
                ORDER BY cs.created_at DESC
                LIMIT 1
            ) AS disposition
        FROM callbacks cb
        LEFT JOIN contacts ct
          ON (ct.call_id = cb.call_id AND cb.call_id IS NOT NULL)
          OR (ct.phone_number = cb.phone_number AND cb.phone_number IS NOT NULL)
        ORDER BY datetime(COALESCE(cb.due_at_utc, cb.due_at, cb.created_at)) ASC
        LIMIT ?
        """,
        (limit,),
    )
    now_utc = datetime.now(timezone.utc)
    active_states = {"pending", "retry", "error", "dialling"}
    for row in rows:
        due_text = str(row.get("due_at_utc") or row.get("due_at") or "").strip()
        due_dt = None
        if due_text:
            try:
                due_dt = datetime.fromisoformat(due_text.replace("Z", "+00:00"))
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=timezone.utc)
            except Exception:
                due_dt = None
        row["overdue"] = bool(due_dt and due_dt < now_utc and str(row.get("status") or "").lower() in active_states)
        row["reason_or_notes"] = row.get("notes") or ""
    return rows


def _read_transcript_text(call: Dict[str, Any]) -> str:
    transcript_path = call.get("transcript_path")
    if isinstance(transcript_path, str) and transcript_path.strip():
        p = Path(transcript_path)
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return str(data.get("transcriptText") or "")
            except Exception:
                pass
    call_id = call.get("call_id")
    if not call_id:
        return ""
    p = EVENTS_DIR / f"{call_id}.transcript.json"
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return str(data.get("transcriptText") or "")
        except Exception:
            return ""
    return ""


def _make_csv(rows: List[Dict[str, Any]], fieldnames: List[str], name: str) -> Response:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fieldnames)
    writer.writeheader()
    for row in rows:
        writer.writerow({k: row.get(k) for k in fieldnames})
    return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})


def _stop_flag_path() -> Path:
    return Path(os.getenv("STOP_FILE", "stop_dialer.flag"))


@APP.get("/")
@APP.get("/ops")
def ops() -> str:
    filters = _parse_filters()
    query, params = _build_calls_query(filters)
    calls = _decorate_calls(_query_all(query, tuple(params)))
    calls = _filter_calls_post(calls, filters)
    tool_events = _query_all("SELECT created_at, call_id, tool_name, phone_number FROM tool_events ORDER BY created_at DESC LIMIT 50")
    callbacks = _query_all("SELECT created_at, call_id, phone_number, due_at, timezone, status, notes FROM callbacks ORDER BY created_at DESC LIMIT 50")
    callback_queue = _callback_queue_rows(150)
    next_best = _next_best_outbound(50)
    return render_template_string(
        INDEX_TEMPLATE,
        db_path=str(DB_PATH),
        events_dir=str(EVENTS_DIR),
        version=DASHBOARD_VERSION,
        stats=_stats(),
        calls=calls,
        tool_events=tool_events,
        callbacks=callbacks,
        callback_queue=callback_queue,
        next_best=next_best,
        vapi_call_ids=_recent_vapi_call_ids(30),
        reconcile=_reconcile_rows(80),
        errors=_error_rows(80),
        filters=filters,
        status_options=_status_options(),
        auto_refresh=int(filters["refresh"]),
        stop_flag_exists=_stop_flag_path().exists(),
        dialer=_dialer_status(),
    )


@APP.get("/ops/call/<call_id>")
def call_detail(call_id: str) -> str:
    call = _load_call(call_id)
    if not call:
        return f"Call not found: {call_id}", 404
    return render_template_string(
        DETAIL_TEMPLATE,
        call=call,
        prompt_version=_extract_prompt_version(str(call.get("payload") or "")),
        transcript_text=_read_transcript_text(call),
        tool_events=_load_call_tool_events(call),
        callbacks=_load_call_callbacks(call),
    )


@APP.post("/ops/stop")
def set_stop() -> Response:
    state = (request.form.get("state") or "").strip().lower()
    stop_file = _stop_flag_path()
    if state == "on":
        stop_file.write_text("stop", encoding="utf-8")
        flash(f"Stop flag created: {stop_file}")
    else:
        if stop_file.exists():
            stop_file.unlink()
            flash(f"Stop flag removed: {stop_file}")
        else:
            flash("Stop flag already absent.")
    return redirect(url_for("ops"))


@APP.post("/ops/dialer/start")
def dialer_start() -> Response:
    try:
        mode = (request.form.get("mode") or "").strip().lower()
        status = _start_dialer_process(mode=mode)
        if status.get("running"):
            flash(
                f"Dialer running in {str(status.get('mode') or 'vapi').upper()} mode (pid={status.get('pid')}). Log: {DIALER_LOG_FILE}"
            )
        else:
            flash("Dialer start command sent, but process did not report as running.")
    except Exception as exc:
        flash(f"Failed to start dialer: {exc}")
    return redirect(url_for("ops"))


@APP.post("/ops/dialer/stop")
def dialer_stop() -> Response:
    stop_file = _stop_flag_path()
    try:
        stop_file.write_text("stop", encoding="utf-8")
    except Exception:
        pass
    try:
        before = _read_dialer_state()
        status = _stop_dialer_process()
        if status.get("running"):
            flash(
                f"Stop requested, but process is still running (pid={status.get('pid')})."
            )
        else:
            stopped_pid = before.get("pid")
            if stopped_pid:
                flash(f"Dialer process stopped (pid={stopped_pid}).")
            else:
                flash("No running dialer process found.")
    except Exception as exc:
        flash(f"Failed to stop dialer process: {exc}")
    return redirect(url_for("ops"))


@APP.post("/ops/callbacks/run-once")
def run_callbacks_once() -> Response:
    script = Path(__file__).resolve().parent / "callback_runner.py"
    if not script.exists():
        flash("callback_runner.py not found.")
        return redirect(url_for("ops"))
    try:
        proc = subprocess.run([sys.executable, str(script), "--once"], capture_output=True, text=True, timeout=120)
        tail = (proc.stdout or proc.stderr or "").strip()[-280:]
        flash(f"Callback runner exit={proc.returncode}. {tail}")
    except Exception as exc:
        flash(f"Failed running callback runner: {exc}")
    return redirect(url_for("ops"))


@APP.post("/ops/callbacks/<callback_id>/complete")
def complete_callback(callback_id: str) -> Response:
    if not _db_exists():
        flash("Action store DB not found.")
        return redirect(url_for("ops"))
    conn = sqlite3.connect(DB_PATH)
    try:
        conn.execute(
            """
            UPDATE callbacks
            SET status = 'completed', updated_at = datetime('now')
            WHERE id = ?
            """,
            (callback_id,),
        )
        conn.commit()
        flash(f"Callback marked completed: {callback_id}")
    except Exception as exc:
        flash(f"Failed to update callback {callback_id}: {exc}")
    finally:
        conn.close()
    return redirect(url_for("ops"))


@APP.get("/ops/export/calls.csv")
def export_calls_csv() -> Response:
    rows = _query_all("SELECT * FROM call_logs ORDER BY created_at DESC LIMIT 5000")
    f = list(rows[0].keys()) if rows else ["created_at", "call_id", "phone_number", "status", "summary"]
    return _make_csv(rows, f, "calls.csv")


@APP.get("/ops/export/callbacks.csv")
def export_callbacks_csv() -> Response:
    rows = _query_all("SELECT * FROM callbacks ORDER BY created_at DESC LIMIT 5000")
    f = list(rows[0].keys()) if rows else ["created_at", "call_id", "phone_number", "due_at", "status"]
    return _make_csv(rows, f, "callbacks.csv")


@APP.get("/ops/export/reconcile.csv")
def export_reconcile_csv() -> Response:
    rows = _reconcile_rows(5000)
    return _make_csv(rows, ["call_id", "phone_number", "booking_signal", "tool_events", "callback_count", "summary"], "reconcile.csv")


@APP.get("/ops/export/lead_tracker.csv")
def export_lead_tracker_csv() -> Response:
    rows = _query_all(
        """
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
        LIMIT 5000
        """
    )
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
    out_rows: List[Dict[str, Any]] = []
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
        if next_action in {"Call", "Retry"} and attempts >= max(1, MAX_RETRY_ATTEMPTS):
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
        out_rows.append(out_row)
    return _make_csv(out_rows, fieldnames, "lead_tracker.csv")


@APP.post("/ops/export/lead_tracker_snapshot")
def export_lead_tracker_snapshot() -> Response:
    try:
        resp = export_lead_tracker_csv()
        csv_text = resp.get_data(as_text=True)
        report_dir = EVENTS_DIR / "reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        output = report_dir / f"lead_tracker_{stamp}.csv"
        output.write_text(csv_text, encoding="utf-8")
        flash(f"Lead tracker snapshot saved: {output}")
    except Exception as exc:
        flash(f"Failed to save lead tracker snapshot: {exc}")
    return redirect(url_for("ops"))


if __name__ == "__main__":
    print(f"Ops dashboard: http://{HOST}:{PORT}/ops")
    APP.run(host=HOST, port=PORT, debug=False, load_dotenv=False)
