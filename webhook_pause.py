import random
from flask import Flask, request, jsonify
from collections import defaultdict
import pprint
import time

app = Flask(__name__)

call_states = defaultdict(lambda: "greeting")
call_logs = defaultdict(list)

# Replace with your assigned VAPI number:
BUSINESS_NUMBER = "+353871234567"

# Define stepwise script with some "thinking" pauses
SCRIPT = [
    ("greeting", "Hi, this is Shawn with Slua Digital."),
    ("pause1", ""),  # 1st short pause
    ("ai_intro", "I’m an AI agent. Sorry to disturb you."),
    ("pause2", ""),  # 2nd short pause
    ("ask_ai_interest", "Just curious, have you or anyone on the team had a look at AI for the business yet? If so, who’s the best person to speak with? Or would that be yourself?"),
    ("pause3", ""),  # 3rd short pause
    ("explore_time", "What kind of jobs or tasks are eating up most of the time for the team lately?"),
    ("opportunity", "If you could take even 10–20% of that off someone’s plate—what would that free them up to focus on?"),
    ("offer_next_step", "Would you be open to a quick call with someone on our team to explore that? Nothing formal—just a look at what’s possible."),
    ("end", "Thanks a million for the chat—even if nothing comes of it, really appreciate you taking the time!"),
]

STATE_ORDER = [s[0] for s in SCRIPT]

PAUSE_STATES = {"pause1", "pause2", "pause3"}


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
        print("Webhook received:")
        pprint.pprint(data)

        call_id = data.get("callId")
        user_text = (data.get("transcript") or "").lower()
        direction = data.get("direction")
        from_number = data.get("from")
        to_number = data.get("to")

        # Robust direction check: treat as inbound ONLY if to_number == BUSINESS_NUMBER and from_number != BUSINESS_NUMBER
        is_inbound = (
            to_number == BUSINESS_NUMBER and from_number != BUSINESS_NUMBER)

        state = call_states[call_id]
        call_logs[call_id].append(
            {"state": state, "user": user_text, "direction": direction})

        # INBOUND LOGIC
        if is_inbound:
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
            # Insert natural pauses
            if state in PAUSE_STATES:
                # VAPI will insert a short silence; increase realism by alternating short and "thinking" pauses
                thinking = random.choice(
                    ["", "Just a moment…", "Let me think…", ""])
                call_states[call_id] = next_state(state)
                return jsonify({"say": thinking})

            if state == "ask_ai_interest":
                if any(x in user_text for x in ["yes", "myself", "i do", "i have"]):
                    state = "explore_time"
                elif any(x in user_text for x in ["no", "not yet"]):
                    state = "opportunity"
                elif "what" in user_text or "sorry" in user_text:
                    # User is asking for more info or clarification
                    return jsonify({"say": "No problem—basically, we help businesses see if there's anywhere AI could make life easier. Has it come up on your desk yet?"})
                else:
                    # Didn't catch that, gently rephrase
                    return jsonify({"say": "Sorry, just checking—have you looked into AI at all, or would you know who might be the right person to chat with?"})

            elif state == "offer_next_step":
                if "yes" in user_text:
                    call_states[call_id] = "end"
                    return jsonify({"say": "Deadly. I’ll get you booked in for a quick strategy call—just 15 minutes, see if there’s a fit.", "hangup": True})
                elif "no" in user_text or "busy" in user_text:
                    call_states[call_id] = "end"
                    return jsonify({"say": "No bother at all. Would it help if I just sent over a short outline of how it works, and you can have a look when it suits?", "hangup": True})

            # Advance to next state
            state = next_state(state)
            call_states[call_id] = state
            say_this = dict(SCRIPT).get(state, SCRIPT[-1][1])
            hangup_now = (state == "end")
            return jsonify({"say": say_this, "hangup": hangup_now})

    except Exception as e:
        print("Error in webhook handler:", e)
        return jsonify({"say": "Sorry, there was a technical issue. Please try again later.", "hangup": True})


@app.route("/", methods=['GET'])
def health():
    return "VAPI webhook is running!", 200


if __name__ == "__main__":
    app.run(port=5000, debug=True)
