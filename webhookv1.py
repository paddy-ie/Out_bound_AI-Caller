import random
import re
from flask import Flask, request, jsonify
from collections import defaultdict
import pprint

app = Flask(__name__)

# Your E.164 DID here
BUSINESS_NUMBER_E164 = "+35315563376"

# Step-wise outbound script
SCRIPT = [
    ("greeting",        "Hi, this is Shawn with Slua Digital."),
    ("pause1",          ""),
    ("ai_intro",        "I’m an AI agent – sorry to disturb you."),
    ("pause2",          ""),
    ("ask_ai_interest", "Have you or anyone on the team looked at AI for the business yet? If so, who’s best to chat with – or would that be yourself?"),
    ("pause3",          ""),
    ("explore_time",    "What kind of jobs or tasks are eating up most of the time for the team lately?"),
    ("opportunity",     "If you could take even ten or twenty percent of that off someone’s plate, what would it free them to focus on?"),
    ("offer_next_step", "Would you be open to a quick fifteen-minute call with one of our team just to see what’s possible?"),
    ("end",             "Thanks a million for the chat – really appreciate your time!"),
]
STATE_ORDER = [s[0] for s in SCRIPT]
PAUSE_STATES = {"pause1", "pause2", "pause3"}

call_state = defaultdict(lambda: "greeting")


def next_state(cur: str) -> str:
    try:
        i = STATE_ORDER.index(cur)
        return STATE_ORDER[i+1]
    except:
        return "end"


def log_payload(tag: str, payload: dict):
    print(f"\n--- {tag} ---")
    pprint.pprint(payload)


@app.route("/vapi-webhook", methods=["POST"])
def webhook():
    data = request.json or {}
    log_payload("Webhook", data)

    msg = data.get("message", {}) or {}
    call = msg.get("call", {}) or {}
    cid = call.get("id")
    ctype = call.get("type", "")
    # transcripts can be in analysis or artifact
    transcript = (
        msg.get("analysis", {}).get("transcript")
        or msg.get("artifact", {}).get("transcript")
        or ""
    )
    user_text = transcript.lower()

    is_inbound = (ctype == "inboundPhoneCall")

    state = call_state[cid]

    # ─── INBOUND ─────────────────────────────────────────────
    if is_inbound:
        if state == "greeting":
            call_state[cid] = "handle_inbound"
            return jsonify(say="Hi, you’ve reached Slua Digital. How can I help today?")
        if state == "handle_inbound":
            call_state[cid] = "end"
            return jsonify(say="Thanks – someone will get back to you shortly. Have a great day!", hangup=True)
        return jsonify(say="Goodbye!", hangup=True)

    # ─── OUTBOUND ────────────────────────────────────────────
    if state in PAUSE_STATES:
        call_state[cid] = next_state(state)
        return jsonify(say=random.choice(["", "Just a moment…", ""]))

    if state == "ask_ai_interest":
        if any(w in user_text for w in ("yes", "i have", "myself")):
            state = "explore_time"
        elif any(w in user_text for w in ("no", "not yet")):
            state = "opportunity"
        else:
            return jsonify(say="Sorry – have you had a chance to look at AI yet, or would someone else be best to speak with?")

    elif state == "offer_next_step":
        if "yes" in user_text:
            call_state[cid] = "end"
            return jsonify(say="Great – I’ll get that scheduled. Talk to you soon!", hangup=True)
        if any(w in user_text for w in ("no", "busy")):
            call_state[cid] = "end"
            return jsonify(say="No worries at all. I can email a quick overview if that’s easier. Thanks again!", hangup=True)

    # advance normally
    nxt = next_state(state)
    call_state[cid] = nxt
    say = dict(SCRIPT)[nxt]
    return jsonify(say=say, hangup=(nxt == "end"))


@app.route("/", methods=["GET"])
def health():
    return "Webhook LIVE", 200


if __name__ == "__main__":
    app.run(port=5000, debug=True)
