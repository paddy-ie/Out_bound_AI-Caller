# Outbound + Inbound with Vapi (BYO SIP)

This repo contains a few working approaches to place outbound calls and handle inbound with Vapi (vapi.ai). It assumes a BYO SIP trunk (e.g., Goldfish) that you register in Vapi, and a Vapi Assistant that handles the actual conversation.

> **New:** Looking for a fully self-hosted replacement that removes VAPI and streams audio directly between Goldfish ↔ Deepgram ↔ GPT-4o/5 ↔ ElevenLabs? See `docs/goldfish_ai_voice_dialer.md` for the modular prototype, architecture diagram, setup steps, cost comparison, email capture workflow, and live-agent handoff support.

The most useful entry points are:

- `inbound.py` — Runs a small Flask server for inbound webhooks and concurrently queues outbound calls from a CSV with concurrency and business-hour windows.
- `callvupdated.py` — Places outbound calls from a CSV and optionally listens to call events over WebSocket to archive events/metrics/audio to `events/`.
- `ops_dashboard.py` — Local Ops UI for call history plus dialer controls (start/stop process and pause/resume via stop-flag).
- `trunk_setup.py` — Creates/updates your BYO SIP credential and a BYO phone-number in Vapi from `config/trunk.json` and prints the resulting `PHONE_NUMBER_ID`.


## Prerequisites

- Python 3.10+
- A Vapi account and API key
- An Assistant created in Vapi (copy its `assistantId`)
- A BYO SIP trunk (e.g., Goldfish) or another phone provider connected in Vapi

Install dependencies:

```
python -m venv .venv
. .venv/Scripts/activate  # Windows PowerShell
pip install -r requirements.txt
```


## Environment Variables (.env)

Create a `.env` file with your settings. See `.env.example` for a template.

Required:
- `VAPI_API_KEY` — from the Vapi dashboard
- `ASSISTANT_ID` — your Assistant’s UUID
- `PHONE_NUMBER_ID` — BYO phone-number UUID created/managed in Vapi

Optional (outbound):
- `CSV_FILE` — defaults to `outbound.csv` (expects a `phone` column)
- Optional lead-management columns in `outbound.csv`:
  - `Call Status` (`Not Called`, `Called - No Answer`, `Called - Not Interested`, `Called - Gatekeeper`, `Called - Callback Requested`, `Called - Booked`, `Called - Do Not Call`, `Called - Bad Number`)
  - `Next Action` (`Call`, `Retry`, `Callback`, `Close`)
  - Rows with closed statuses (`Booked`, `Do Not Call`, `Not Interested`, `Bad Number`, `Callback Requested`) are skipped by outbound dialing.
- `OUTBOUND_PROGRESS_FILE` — defaults to `outbound_progress.txt`; used to resume outbound where you left off
- `OUTBOUND_PROGRESS_MODE` — `on_queue` (default), `on_end`, or `on_attempt`
- `OUTBOUND_RETRY_ONLY_FAILED` — `true` to not mark failures as done (retries them on next run)
- `MAX_CONCURRENT_CALLS` — limit concurrent outbound requests (default 2)
- `OUTBOUND_START_HOUR` / `OUTBOUND_END_HOUR` — business hour window (local time)
- `SKIP_CALL_WINDOW` — set to `true` to ignore the time window
- `PHONE_NUMBER_IDS` — comma‐separated IDs to rotate across for outbound
- `FEEDBACK_WEBHOOK_URL` — if set, `inbound.py` posts transcript JSON after call ends
- `CALENDAR_MIN_BUFFER_MINUTES` — minimum spacing around bookings (default `20`)

Optional (voice overrides; only used by `callvupdated.py` if you set a `VAPI_VOICE_ID`):
- `VAPI_VOICE_PROVIDER`, `VAPI_VOICE_MODEL`, `VAPI_VOICE_ID`, `VAPI_VOICE_SPEED`, `VAPI_VOICE_AUTOMODE`
- BYOK extras: `VAPI_VOICE_STABILITY`, `VAPI_VOICE_SIMILARITY`, `VAPI_VOICE_STYLE`, `VAPI_VOICE_SPEAKER_BOOST`

Optional (tone presets + transcript logging; `callvupdated.py` only):
- `VAPI_VOICE_TONE_PROFILE`, `VAPI_TONE_PROFILE_FILE` (defaults to `config/tone_profiles.json`)
- `TRANSCRIPT_DIR`, `CONVERSATION_LOG_FILE`, `TRANSCRIPT_FETCH_ATTEMPTS`, `TRANSCRIPT_FETCH_DELAY`

### Tool Actions & Follow-ups

`callvupdated.py` listens for tool/function calls emitted by your Vapi assistant. Suggested names:
- `schedule_callback` - store a follow-up slot for the current number.
- `capture_contact` - persist email / name / notes supplied by the caller.
- `send_sms` / `send_email` - queue outbound messages for your own worker to deliver.

Structured payloads are written to `events/actions/action_store.db`. Use `python callback_runner.py` to poll pending callbacks and re-dial them on schedule (configure `CALLBACK_*` env values as needed).

### Google Calendar (Direct API mode)

`callvupdated.py` can now execute calendar check/create actions directly against Google Calendar (instead of local `events/calendar.json`), when enabled:

- Set `GOOGLE_CALENDAR_ENABLED=true`
- Set `GOOGLE_CALENDAR_CREDENTIALS_FILE` to either:
  - a Service Account JSON (recommended for server flows), or
  - an OAuth client JSON (`installed` client)
- Set `GOOGLE_CALENDAR_ID` (e.g. `primary` or a shared calendar ID)

OAuth client mode:
- Set `GOOGLE_CALENDAR_INTERACTIVE_AUTH=true` for first run to generate `GOOGLE_CALENDAR_TOKEN_FILE`
- After token creation, you can set `GOOGLE_CALENDAR_INTERACTIVE_AUTH=false`
- Run `python callvupdated.py --google-calendar-check` to verify auth/calendar access before live calls

Service Account mode:
- Share the target calendar with the service account email, or use domain delegation via `GOOGLE_CALENDAR_DELEGATE_USER`.

If Google mode is disabled, the previous local-file calendar behavior remains unchanged.

### Auto Meeting Links (Meet / Zoom / Teams)

When a booking is created via `callvupdated.py`, you can auto-generate a meeting link and store it on the calendar event.

Set:
- `MEETING_LINK_PROVIDER=none|google_meet|zoom|teams`
- `MEETING_LINK_REQUIRED=true|false` (if `true`, booking fails if link creation fails)

Google Meet:
- `MEETING_LINK_PROVIDER=google_meet`
- Uses Google Calendar conference data (`conferenceDataVersion=1`) to generate a Meet URL.

Zoom:
- `MEETING_LINK_PROVIDER=zoom`
- Requires Zoom Server-to-Server OAuth env vars:
  - `ZOOM_ACCOUNT_ID`
  - `ZOOM_CLIENT_ID`
  - `ZOOM_CLIENT_SECRET`
  - `ZOOM_USER_ID` (optional, default `me`)

Teams:
- `MEETING_LINK_PROVIDER=teams`
- Requires Azure app + Graph credentials:
  - `TEAMS_TENANT_ID`
  - `TEAMS_CLIENT_ID`
  - `TEAMS_CLIENT_SECRET`
  - `TEAMS_ORGANIZER_USER` (UPN/email of meeting organizer)

Calendar date safety (recommended):
- Set `ASSISTANT_SYSTEM_PROMPT_FILE` so outbound calls always use your current booking rules.
- Keep `REQUIRE_PROMPT_OVERRIDE=true` (default in `callvupdated.py`) so calls are aborted if Vapi rejects prompt override.
- If you use Vapi-hosted Google Calendar tools, ensure tool parameter schemas require absolute `startDateTime` / `endDateTime` with year and timezone.
- To sync your local prompt into Vapi dashboard assistant config, run:
  - `python scripts/sync_vapi_prompt.py --prompt-file config/lisa_4_10_prompt.txt`
- Or enable automatic sync + runtime date anchor on every dialer run:
  - `SYNC_VAPI_PROMPT_ON_START=true`
  - `SYNC_VAPI_PROMPT_FILE=config/lisa_4_10_prompt.txt`
  - `SYNC_VAPI_PROMPT_DATE_ANCHOR=true`
  - `REQUIRE_PROMPT_SYNC=true`


## Register BYO SIP + Phone-Number in Vapi

1) Put your trunk details into `config/trunk.json` (name, gateways, auth, allowed CLI).
2) Run `trunk_setup.py` to create/update the credential and BYO phone-number, then append the phone ID to `.env`:

```
python trunk_setup.py
```

It prints a `PHONE_NUMBER_ID`. Ensure that ID is present in your `.env`.


## Outbound Calling

You can run outbound two ways:

- Simple + event monitoring (saves events/audio):
  - Put numbers in `outbound.csv` with header `phone` in Irish formats (00353 / +353 / 0…).
  - Run: `python callvupdated.py`
  - Resume behavior: creates/uses `outbound_progress.txt` so a restart skips numbers based on your mode.
    - Set `OUTBOUND_PROGRESS_MODE=on_queue` to mark on successful queue
    - Set `OUTBOUND_PROGRESS_MODE=on_end` to mark only after call ends (requires `LISTEN_EVENTS=1`)
    - Set `OUTBOUND_PROGRESS_MODE=on_attempt` to mark immediately when dialing begins
    - Set `OUTBOUND_RETRY_ONLY_FAILED=true` to keep failed numbers for retries next run
    - Transcript capture: when transcripts are published, JSON payloads land in `TRANSCRIPT_DIR` (default `events/`) and a compact turn-by-turn log appends to `CONVERSATION_LOG_FILE`.

- Combined server + scheduler:
  - Put numbers in `outbound.csv`.
  - Run: `python inbound.py`
    - Starts Flask on `0.0.0.0:5000` and concurrently queues outbound with concurrency + time-window control.
    - Resume behavior: uses `outbound_progress.txt` to skip any numbers already attempted in prior runs.
      - Configure via `OUTBOUND_PROGRESS_MODE` and `OUTBOUND_RETRY_ONLY_FAILED` as above.
    - POST `http://localhost:5000/vapi/stop-outbound` to stop dialing and hang up active calls.
    - GET `http://localhost:5000/vapi/queue` to inspect queued/failed/active state.

All dialers normalize Irish numbers to Goldfish-friendly `00353XXXXXXXXX`. Duplicates and invalid numbers are skipped.

To reset the resume marker and start over, delete `outbound_progress.txt` (or set a new `OUTBOUND_PROGRESS_FILE`).


## Inbound Handling

Recommended: In the Vapi dashboard, assign your BYO `PHONE_NUMBER_ID` directly to the `ASSISTANT_ID`. Vapi routes inbound calls to your assistant and you don’t need a custom webhook.

Dynamic webhook option: If you prefer handling events yourself, point your Vapi inbound webhook to `http://<public-host>/vapi/inbound` (e.g., via ngrok during development). `inbound.py` handles basic events:

- On `call.started` with a customer number, it dials the caller back via your assistant and `PHONE_NUMBER_ID`.
- On `call.ended`, it fetches the transcript and optionally POSTs it to `FEEDBACK_WEBHOOK_URL`.

Note: The event field names used are `event`, `id`, and `customer.number`. If your account’s webhook schema differs, sample one inbound payload from Vapi and tweak the keys inside `inbound.py`.


## Testing Endpoints (local)

- Health: run `python inbound.py`, then visit `http://localhost:5000/` (Flask default page).
- Stop outbound: `curl -X POST http://localhost:5000/vapi/stop-outbound`
- Queue snapshot: `curl http://localhost:5000/vapi/queue`
- Simulate inbound start:
  
  ```

## Ops Dashboard (Start/Stop from UI)

- Run: `python ops_dashboard.py`
- Open: `http://127.0.0.1:5055/ops`
- Controls panel now supports:
  - `Start Dialer` (launches `callvupdated.py` as a background process)
  - `Stop Dialer Process` (kills that background dialer process)
  - `Pause New Dials` / `Allow New Dials` (toggle `STOP_FILE`)

Optional env overrides:
- `OPS_DIALER_SCRIPT` (default `callvupdated.py`)
- `OPS_DIALER_ARGS` (default `--no-listen`)
- `OPS_DIALER_PID_FILE` (default `events/ops_dialer.pid`)
- `OPS_DIALER_LOG_FILE` (default `events/ops_dialer.log`)
  curl -X POST http://localhost:5000/vapi/inbound \
    -H "Content-Type: application/json" \
    -d '{"event":"call.started","id":"abc123","customer":{"number":"0035387XXXXXXX"}}'
  ```


## Files Overview

- `inbound.py` — Flask webhook + outbound scheduler, concurrency + time window + transcript posting.
- `callvupdated.py` — Robust outbound dialer with optional WS event/audio archival in `events/`.
- `trunk_setup.py` - BYO SIP credential + BYO phone-number creation/updates in Vapi.
- `config/trunk.json` - Sample Goldfish config used by `trunk_setup.py`.
- `config/tone_profiles.json` - Sample tone presets consumed by `callvupdated.py` when `VAPI_VOICE_TONE_PROFILE` is set.
- `action_store.py` - SQLite helper used to persist tool actions (callbacks, contacts, messages).
- `callback_runner.py` - Polls pending callback requests and triggers follow-up calls via `callvupdated.py`.

- `webhook*.py` - Alternative demo webhooks for stepwise scripts; only needed if you want your own programmatic dialog instead of using a Vapi Assistant.


## Notes

- Keep your API key and phone credentials safe. Don’t commit real secrets.
- Network hiccups: the dialers include simple retries/backoff and skip invalid numbers.
- If you want me to consolidate to a single unified CLI, I can wire `inbound.py` flags (e.g., `--no-outbound`, `--listen-only`) — just say the word.

## Expose Locally via ngrok

- Start your server: python inbound.py
- In a new PowerShell window, run: ./scripts/start_ngrok.ps1 -Port 5000
- The script prints your public HTTPS URL and the full webhook path, for example:
  - https://abc123.ngrok-free.app/vapi/inbound
- Paste that URL into your Vapi inbound webhook configuration (or for testing, send test POSTs there).
- Tip: ngrok free URLs change each run; update the webhook when restarting ngrok.


## Expose Locally via ngrok

- Start your server: python inbound.py
- In a new PowerShell window, run: ./scripts/start_ngrok.ps1 -Port 5000
- The script prints your public HTTPS URL and the full webhook path, for example:
  - https://abc123.ngrok-free.app/vapi/inbound
- Paste that URL into your Vapi inbound webhook configuration (or for testing, send test POSTs there).
- Tip: ngrok free URLs change each run; update the webhook when restarting ngrok.

## Dev Helper (Flask + ngrok)

- Start both Flask and ngrok and open the ngrok inspector:
  - ./scripts/dev.ps1 -Port 5000 -App inbound.py -WebhookPath /vapi/inbound
- The script prints the public HTTPS URL and full webhook path to paste into Vapi.
- To stop the processes, use the PIDs printed at the end (or close their windows).

