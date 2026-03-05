# SIP Outboundcaller (No Vapi)

This folder is the practical launch point for running your outbound AI calling stack without Vapi.

It uses components already in this repo:
- `goldfish_ai_dialer/` (FastAPI + ARI + RTP bridge + STT/LLM/TTS pipeline)
- `scripts/csv_dialer.py` (dials from `outbound.csv`)
- `scripts/start_no_vapi.ps1` (starts the FastAPI service)

## Goal

Reduce per-call costs by replacing Vapi orchestration with:
- Goldfish SIP trunk + your own Asterisk
- Deepgram (STT)
- OpenAI (reasoning)
- ElevenLabs (TTS)

## Quick Start (Windows dev)

1. Copy `sip_outboundcaller/.env.example` into your root `.env` and fill values.
2. Start the non-Vapi API:
   - `powershell -ExecutionPolicy Bypass -File scripts/start_no_vapi.ps1`
3. In another terminal, run outbound CSV dialer:
   - `python scripts/csv_dialer.py --csv outbound.csv --caller-id "+35315551000"`

## Cost Check

Run:
- `python sip_outboundcaller/cost_compare.py`

This reads `events/actions/action_store.db` and prints:
- current spend from your logged calls
- estimated no-Vapi spend range from call duration
- estimated savings

## Recommended Rollout

1. Dry run 10 calls (same target list quality as Vapi tests).
2. Compare:
- answer rate
- call quality
- booking conversion
- cost per connected call
3. If quality is acceptable, scale gradually (20 -> 50 -> 100/day).

## Notes

- Keep Vapi as fallback until no-Vapi stack is stable.
- Your existing Asterisk sample config lives in `config/asterisk/`.
- Full architecture notes: `docs/goldfish_ai_voice_dialer.md`.
