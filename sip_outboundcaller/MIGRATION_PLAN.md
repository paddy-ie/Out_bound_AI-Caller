# Migration Plan: Vapi -> SIP Outboundcaller

## Current State (already present in this repo)

- Vapi dialer: `callvupdated.py`
- Ops dashboard: `ops_dashboard.py`
- Self-hosted prototype: `goldfish_ai_dialer/` + `scripts/csv_dialer.py`
- Asterisk config examples: `config/asterisk/*.example`

## Phase 1: Infrastructure

1. Provision Asterisk host (VPS is fine).
2. Configure:
- `pjsip.conf` for Goldfish trunk
- `extensions.conf` with `Stasis(goldfish_ai_app,...)`
- `ari.conf` and `http.conf` for ARI access
3. Validate outbound PSTN call from Asterisk CLI before AI integration.

## Phase 2: AI Media Pipeline

1. Configure `.env` using `sip_outboundcaller/.env.example`.
2. Start API:
- `scripts/start_no_vapi.ps1`
3. Place one test call:
- `python scripts/csv_dialer.py --csv outbound_test_one.csv --caller-id "+35315551000"`

## Phase 3: Parity Checks

Track side-by-side vs Vapi:
- answer rate
- call completion rate
- average duration
- booking rate
- average cost per call

Use:
- `events/actions/action_store.db`
- `python sip_outboundcaller/cost_compare.py`

## Phase 4: Controlled Cutover

1. 10-call pilot
2. 50-call pilot
3. 100-call day
4. Promote no-Vapi path as default only after stability + quality pass.

## Rollback

If no-Vapi quality drops or infra fails:
- Stop no-Vapi API
- Restart Vapi dialer from Ops dashboard (`/ops`)
