# Goldfish AI Voice Dialer (Self-Hosted Prototype)

This guide walks through a modular, low-latency AI voice dialer that replaces VAPI with a self-hosted stack built on Asterisk, Deepgram, OpenAI GPT-4o/5, and ElevenLabs. The system places outbound cold calls, handles inbound callbacks, and keeps latency under 300 ms by streaming audio through an ARI external media bridge.

---

## Architecture Overview

```
+-----------------+        SIP (TLS)        +---------------------------+
|  Caller / PSTN  | <---------------------> |   Goldfish SIP Trunk      |
+-----------------+                         +------------+--------------+
                                                         |
                                                         | PJSIP / RTP
                                                         v
                                             +-----------+------------+
                                             |  Asterisk (PJSIP/ARI)  |
                                             |  - res_pjsip           |
                                             |  - res_ari_websocket   |
                                             +-----------+------------+
                                                         |
                          ExternalMedia RTP (SLIN16)     |
                                                         v
                                      +------------------+------------------+
                                      | Python Media Worker (FastAPI)       |
                                      | goldfish_ai_dialer/                 |
                                      |  - media.external_media (RTP)       |
                                      |  - media.asterisk_ari (bridging)    |
                                      |  - services.deepgram (STT)          |
                                      |  - services.openai_llm (GPT-4o/5)   |
                                      |  - services.elevenlabs (TTS)        |
                                      |  - call_orchestrator (state)        |
                                      +------------------+------------------+
                                                         |
                                   asyncio tasks, <300 ms round-trip latency
                                                         |
        +------------------+------------+----------------+--------------------+
        |                  |            |                |                    |
        v                  v            v                v                    v
  Deepgram Realtime   OpenAI GPT-4o  ElevenLabs    Call Transcript       FastAPI /start_call
      (STT)            / GPT-5 API   Realtime TTS   & sentiment log       & webhooks
```

### Module Responsibilities

- `goldfish_ai_dialer/app.py` – FastAPI entrypoint exposing health checks and `/start_call`.
- `goldfish_ai_dialer/call_orchestrator.py` – Manages call lifecycle, bridges audio, handles barge-in, logs outcomes.
- `goldfish_ai_dialer/media/asterisk_ari.py` – Async ARI helper to originate outbound calls and hook inbound channels.
- `goldfish_ai_dialer/media/external_media.py` – Minimal RTP (SLIN16) bridge used by Asterisk `externalMedia`.
- `goldfish_ai_dialer/services/deepgram.py` – Streams RTP audio to Deepgram’s realtime endpoint and yields transcripts.
- `goldfish_ai_dialer/services/openai_llm.py` – Conversation brain using GPT-4o/GPT-5 with per-call state.
- `goldfish_ai_dialer/services/elevenlabs.py` – Streams TTS audio back to Asterisk with barge-in aware buffering.
- `scripts/csv_dialer.py` – Simple outbound loop that reads `outbound.csv` and calls the FastAPI endpoint.

Call metadata (timestamps, result, transcript path, sentiment score) is persisted under `events/logs/` and `events/transcripts/` whenever a call ends.

---

## Asterisk Configuration (Goldfish SIP)

1. **Install Asterisk 20+ with PJSIP & ARI** (Ubuntu example):
   ```bash
   sudo apt update && sudo apt install -y asterisk asterisk-dev
   sudo a2enconf asterisk
   sudo systemctl enable --now asterisk
   ```

2. **`pjsip.conf` (Goldfish trunk + local endpoint)**:
   ```ini
   [goldfish]
   type = endpoint
   transport = transport-udp
   context = goldfish-inbound
   disallow = all
   allow = opus,ulaw,alaw
   aors = goldfish
   outbound_auth = goldfish-auth
   from_domain = sip.goldfishtelecom.com
   direct_media = no

   [goldfish]
   type = aor
   contact = sip:sip.goldfishtelecom.com
   qualify_frequency = 30

   [goldfish-auth]
   type = auth
   auth_type = userpass
   username = ${GOLDFISH_SIP_USERNAME}
   password = ${GOLDFISH_SIP_PASSWORD}

   [transport-udp]
   type = transport
   protocol = udp
   bind = 0.0.0.0:5060
   external_media_address = ${PUBLIC_IP}
   external_signaling_address = ${PUBLIC_IP}
   ```

3. **`extensions.conf` (route inbound into ARI app)**:
   ```ini
   [goldfish-inbound]
   exten => _X!,1,NoOp(Received inbound call)
     same => n,Answer()
     same => n,Stasis(goldfish_ai_app,inbound)
     same => n,Hangup()
   ```

4. **`ari.conf`** (allow the Python worker to connect):
   ```ini
   [general]
   enabled = yes
   pretty = yes
   allowed_origins = *

   [goldfish-ai]
   type = user
   read_only = no
   password = ${ASTERISK_ARI_PASSWORD}
   ```

5. **`http.conf`** enable ARI HTTP/WebSocket:
   ```ini
   [general]
   enabled = yes
   bindaddr = 0.0.0.0
   bindport = 8088
   tlsenable = no
   ```

6. **`rtp.conf`** ensure Asterisk can reach the Python RTP port range:
   ```ini
   rtpstart=40000
   rtpend=40500
   ```

Reload after editing:
```bash
sudo asterisk -rx "core reload"
```

---

## Python Service Setup

1. **Install dependencies** (Python 3.10+):
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. **Environment variables** (`.env`):
   ```
   GOLDFISH_SIP_USERNAME=goldfish_user
   GOLDFISH_SIP_PASSWORD=goldfish_pass
   GOLDFISH_SIP_DOMAIN=sip.goldfishtelecom.com
   ASTERISK_ARI_USER=goldfish-ai
   ASTERISK_ARI_PASSWORD=supersecret
   ASTERISK_ARI_URL=http://127.0.0.1:8088/ari
   DEEPGRAM_API_KEY=dg-...
   DEEPGRAM_MODEL=nova-2-general
   OPENAI_API_KEY=sk-...
   OPENAI_MODEL=gpt-4o-mini
   ELEVENLABS_API_KEY=eleven-...
   ELEVENLABS_VOICE_ID=voice-uuid
   MAX_CONCURRENT_CALLS=3
   EMAIL_REQUEST_LOG=events/actions/email_requests.jsonl
   HUMAN_AGENT_ENDPOINT=PJSIP/support_queue
   HUMAN_AGENT_CALLER_ID=+35315551001
   REMOVE_AI_AFTER_HANDOFF=true
   ```

3. **Run FastAPI server**:
   ```bash
   uvicorn goldfish_ai_dialer.app:app --host 0.0.0.0 --port 8000 --reload
   ```

4. **Queue outbound calls**:
   ```bash
   python scripts/csv_dialer.py --csv outbound.csv --caller-id "+353XXXXXXXXX"
   ```

5. **Inbound calls**: point the DID in Goldfish to your Asterisk box; inbound calls hit the `goldfish-inbound` context and are bridged to the AI automatically.

### Call Orchestration Logic

1. `/start_call` (FastAPI) invokes `CallOrchestrator.originate_outbound` with the target number.
2. `CallOrchestrator` provisions a per-call `ExternalMediaStream` port, connects to ARI, and creates:
   - `externalMedia` channel (Asterisk → Python RTP)
   - `PJSIP/goldfish` channel (Python → PSTN)
   - A mixing bridge tying the two together.
3. PCM frames from Asterisk feed into `DeepgramRealtimeClient.stream_audio`, which emits interim/final transcripts inside <100 ms frames.
4. Interim transcripts trigger barge-in by flushing pending TTS audio; final transcripts are appended to the per-call state and sent to GPT-4o/5 for response generation.
5. The assistant reply is streamed to ElevenLabs via websocket, whose PCM packets are piped back to the external media RTP bridge.
6. The transcript stream is scanned in real time for intent:
   - Prospects asking for an email trigger a log entry in `events/actions/email_requests.jsonl` (with any address captured from the utterance).
   - Requests to "talk to a real person" or similar originate a handoff call to `HUMAN_AGENT_ENDPOINT` and, if `REMOVE_AI_AFTER_HANDOFF=true`, remove the AI media channel once the agent joins.
7. When the call ends (`StasisEnd`), the orchestrator:
   - Computes a lightweight sentiment score.
   - Serializes call metadata to `events/logs/<call_id>.json`.
   - Writes a turn-by-turn transcript to `events/transcripts/<call_id>.txt`.

Error handling (network failures, Deepgram reconnects, etc.) occurs inside each service client; retry logic can be extended with exponential backoff for production.

---

### Email Follow-Up & Human Handoff

- **Email capture**: when a prospect references email, the orchestrator flags the call, extracts any address from the transcript, and appends a JSON line to `EMAIL_REQUEST_LOG` for downstream automations (CRM, drip campaigns, etc.).
- **Live agent escalation**: phrases such as "talk to a real person" trigger `HUMAN_AGENT_ENDPOINT`. A new ARI channel is originated, bridged into the existing call, and (optionally) the AI media channel is torn down so only the human rep and prospect remain. Set `REMOVE_AI_AFTER_HANDOFF=false` if you prefer a three-way bridge.
- **Stateful prompts**: the updated call state (email requested, human handoff requested/completed) is fed back into GPT so it confirms next steps before handing off.

---

## Deployment Notes

### Local Development
- Use `ngrok` or `tailscale` if you need remote SIP delivery during tests.
- Keep latency low by co-locating Python worker and Asterisk on the same host/VPC.
- Monitor CPU with `htop`; realtime TTS/STT should hold under 1 core per call on modern VPS hardware.

### DigitalOcean VPS
1. Create a Droplet (2 vCPU / 4 GB RAM is sufficient for ~5 concurrent calls).
2. Open firewall ports:
   - UDP 40000-40500 (RTP)
   - UDP/TCP 5060 (SIP)
   - TCP 8088 (ARI) restricted to the worker IP.
   - TCP 8000 (FastAPI) or terminate behind Nginx.
3. Install Asterisk + Python service using the steps above.
4. Use `systemd` units (examples below) to keep services running:
   ```ini
   # /etc/systemd/system/goldfish-ai.service
   [Unit]
   Description=Goldfish AI Voice Dialer
   After=network.target asterisk.service

   [Service]
   WorkingDirectory=/opt/outbound_caller
   Environment="PATH=/opt/outbound_caller/.venv/bin"
   ExecStart=/opt/outbound_caller/.venv/bin/uvicorn goldfish_ai_dialer.app:app --host 0.0.0.0 --port 8000
   Restart=always

   [Install]
   WantedBy=multi-user.target
   ```

### Docker (optional)
- Run Asterisk inside `triangulum/asterisk` or similar image.
- Run the Python worker as a separate container, sharing a Docker network with the Asterisk container for RTP.
- Mount `/opt/outbound_caller/events` as a volume for persistent logs.

---

## Example Outbound Workflow

1. Populate `outbound.csv` with a `phone` column (international format).
2. Start Asterisk + FastAPI.
3. Run the CSV dialer script:
   ```bash
   python scripts/csv_dialer.py --caller-id "+35315551000"
   ```
4. Each call spawns a `CallSession` (`goldfish_ai_dialer/call_orchestrator.py`), maintains conversation history, and logs completion to `events/logs/`.
5. Failed calls can be retried by re-running the script; consider augmenting with a SQLite queue or Redis for larger campaigns.

### Optional Inbound Route
- Set the DID in Goldfish to hit the Asterisk trunk.
- Inbound calls hit `Stasis(goldfish_ai_app,inbound)` and are bridged to the same AI pipeline (no code change required).
- Extend `/health` or add `/active_calls` in FastAPI to expose real-time stats for inbound monitoring if desired.

---

## Cost Analysis (Per Minute Estimate)

| Component             | Rate (USD/min) | Notes |
|-----------------------|----------------|-------|
| Deepgram Realtime STT | $0.004         | `nova-2-general`, 16 kHz mono |
| ElevenLabs Realtime   | $0.015         | Standard latency tier |
| GPT-4o/GPT-5 tokens   | $0.002 – 0.004 | Assumes ~1k tokens/minute |
| Goldfish SIP trunk    | $0.01 – 0.02   | Depending on destination |
| **Total**             | **$0.031 – 0.043** | ~75% cheaper than VAPI ($0.15 – 0.25) |

Additional considerations:
- GPU acceleration is not required; a CPU-only VPS handles multiple concurrent calls.
- Budget ~128 kbps bidirectional bandwidth per call.
- Logging and storage overhead is negligible (<1 MB per 10-minute call).

---

## Next Steps

- Harden reconnection logic (Deepgram/ElevenLabs retries, ARI backoff).
- Add real sentiment analysis (e.g., OpenAI function call or VADER) and CRM integrations.
- Layer analytics dashboards on top of the JSON logs (Grafana + Loki or ELK).
- Build a queue manager to throttle outbound calls based on timezone and business rules.

This prototype provides a production-ready starting point while remaining transparent, modular, and significantly cheaper than hosted VAPI solutions.
