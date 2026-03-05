from flask import Flask, request, jsonify
from collections import defaultdict
import pprint

app = Flask(__name__)

# Basic in-memory state tracking (call_id -> state)
call_states = defaultdict(lambda: "greeting")

# Optional: In-memory log (for debugging)
call_logs = defaultdict(list)

# Your business number (for fallback direction detection)
BUSINESS_NUMBER = "+353871234567"  # <- CHANGE THIS to your real number

# Simple outbound script flow mapping
SCRIPT = [
    ("greeting", "Hi, this is Shawn with Slua Digital."),
    ("ai_intro", "I’m an AI agent. Sorry to disturb you."),
    ("ask_ai_interest", "I just wanted to see if ye have looked into AI yet—if so, who’s the best person to speak with, or would that be yourself?"),
    ("explore_time", "What kind of jobs or tasks are eating up most of the time for the team lately?"),
    ("opportunity", "Say you could take even 10–20% of that off someone’s plate—what would that free them up to focus on?"),
    ("offer_next_step", "Would you be open to a quick call with someone on our team to explore that? Nothing formal—just a look at what’s possible."),
    ("end", "Thanks a million for the chat—even if nothing comes of it, really appreciate you taking the time!"),
]

STATE_ORDER = [s[0] for s in SCRIPT]


def next_state(current):
    try:
        idx = STATE_ORDER.index(current)
        return STATE_ORDER[idx + 1] if idx + 1 < len(STATE_ORDER) else "end"
    except ValueError:
        return "end"


@app.route('/vapi-webhook', methods=['POST'])
def vapi_webhook():
    try:
        data = request.json
        # Debug: print payload to terminal
        print("Webhook received:")
        pprint.pprint(data)

        call_id = data.get("callId")
        user_text = (data.get("transcript") or "").lower()
        direction = data.get("direction")
        from_number = data.get("from")
        to_number = data.get("to")

        # Try to detect direction if missing
        if not direction:
            # If 'to' is your business number, it's inbound
            if to_number and to_number == BUSINESS_NUMBER:
                direction = "inbound"
            else:
                direction = "outbound"

        # Track state for this call
        state = call_states[call_id]
        call_logs[call_id].append(
            {"state": state, "user": user_text, "direction": direction})

        # INBOUND LOGIC
        if direction == "inbound":
            if state == "greeting":
                call_states[call_id] = "handle_inbound"
                return jsonify({"say": "Hi, you’ve reached Slua Digital. We probably tried to call you earlier. How can I help today?"})
            elif state == "handle_inbound":
                call_states[call_id] = "end"
                return jsonify({"say": "Thanks, I'll make sure someone gets back to you as soon as possible. Have a great day!", "hangup": True})
            else:
                call_states[call_id] = "end"
                return jsonify({"say": "Goodbye!", "hangup": True})

        # OUTBOUND LOGIC
        else:
            # Script logic: branch or advance based on user reply
            if state == "ask_ai_interest":
                if any(x in user_text for x in ["yes", "myself", "i do", "i have"]):
                    state = "explore_time"
                elif any(x in user_text for x in ["no", "not yet"]):
                    state = "opportunity"
                else:
                    # Repeat question if unclear
                    return jsonify({"say": SCRIPT[2][1]})

            elif state == "offer_next_step":
                if "yes" in user_text:
                    call_states[call_id] = "end"
                    return jsonify({"say": "Ok. I’ll get you booked in for a quick strategy call. Just 15 minutes, see if there’s a fit.", "hangup": True})
                elif "no" in user_text or "busy" in user_text:
                    call_states[call_id] = "end"
                    return jsonify({"say": "No bother at all. Would it help if I just sent over a short outline of how it works, and you can have a look when it suits?", "hangup": True})

            # Advance to next state
            state = next_state(state)
            call_states[call_id] = state
            # Default to last if out of range
            say_this = dict(SCRIPT).get(state, SCRIPT[-1][1])
            hangup_now = (state == "end")

            return jsonify({"say": say_this, "hangup": hangup_now})

    except Exception as e:
        print("Error in webhook handler:", e)
        # Always return a JSON response
        return jsonify({"say": "Sorry, there was a technical issue. Please try again later.", "hangup": True})

# Health check endpoint (optional, for debugging with ngrok)


@app.route("/", methods=['GET'])
def health():
    return "VAPI webhook is running!", 200


if __name__ == "__main__":
    app.run(port=5000, debug=True)
