"""
Extract callback requests from ActionStore actions and write callback_list.csv.
"""
import csv
from pathlib import Path
from action_store import ActionStore

ACTIONS_DIR = Path("events/actions")
OUTPUT_CSV = Path("callback_list.csv")


def load_callbacks():
    store = ActionStore(ACTIONS_DIR)
    callbacks = []
    for action in store.iter_all_actions():
        if not isinstance(action, dict):
            continue
        needs_cb = action.get("needs_callback")
        reason = action.get("callback_reason")
        phone = action.get("phone_number") or action.get("customer_number")
        ts = action.get("timestamp")
        if not needs_cb or not phone:
            continue
        callbacks.append({
            "phone": phone,
            "reason": reason or "",
            "timestamp": ts or "",
        })
    return callbacks


def write_csv(rows):
    with OUTPUT_CSV.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["phone", "reason", "timestamp"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"✔ Callback list generated → {OUTPUT_CSV}")


if __name__ == "__main__":
    rows = load_callbacks()
    print(f"Found {len(rows)} callbacks")
    if rows:
        write_csv(rows)
    else:
        print("No callbacks found.")
