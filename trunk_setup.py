import os
import json
import requests
import sys
from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("VAPI_API_KEY")
if not API_KEY:
    sys.exit("❌  VAPI_API_KEY missing – add to .env")

TRUNK_CFG = "./config/trunk.json"         # the Goldfish settings
DID_E164 = "+35315563376"                # your Goldfish phone number

if not os.path.isfile(TRUNK_CFG):
    sys.exit("❌  trunk.json not found.")

headers = {"Authorization": f"Bearer {API_KEY}",
           "Content-Type":  "application/json"}

cfg = json.load(open(TRUNK_CFG, encoding="utf-8"))
cfg["provider"] = "byo-sip-trunk"         # required field

# 1. Create / update credential
cred_list = requests.get("https://api.vapi.ai/credential",
                         headers=headers).json()
existing = next((c for c in cred_list if c["name"] == cfg["name"]), None)

if existing:
    cred_id = existing["id"]
    print("Updating credential:", cred_id)
    requests.patch(f"https://api.vapi.ai/credential/{cred_id}",
                   headers=headers, json=cfg).raise_for_status()
else:
    print("Creating new credential")
    cred_id = requests.post("https://api.vapi.ai/credential",
                            headers=headers, json=cfg).json()["id"]

print("✓ Credential ID:", cred_id)

# 2. Create / update BYO phone-number linked to that credential
pn_payload = {
    "provider":  "byo-phone-number",
    "name":      "Goldfish DID",
    "number":    DID_E164,
    "numberE164CheckEnabled": False,
    "credentialId": cred_id
}

pns = requests.get("https://api.vapi.ai/phone-number",
                   headers=headers).json()
pn_existing = next((p for p in pns if p["number"] == DID_E164), None)

if pn_existing:
    phone_id = pn_existing["id"]
    print("Updating phone-number:", phone_id)
    requests.patch(f"https://api.vapi.ai/phone-number/{phone_id}",
                   headers=headers, json=pn_payload).raise_for_status()
else:
    print("Creating phone-number")
    phone_id = requests.post("https://api.vapi.ai/phone-number",
                             headers=headers, json=pn_payload).json()["id"]

print("✅ PHONE_NUMBER_ID:", phone_id)

# 3. Persist to .env for callv3.py
with open(".env", "a", encoding="utf-8") as fh:
    fh.write(f"\nPHONE_NUMBER_ID={phone_id}\n")
print("→ Added PHONE_NUMBER_ID to .env")
