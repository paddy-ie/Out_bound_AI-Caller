from pathlib import Path

path = Path("README.md")
text = path.read_text(encoding="utf-8")
before = "- `config/trunk.json`\n- `config/tone_profiles.json` - Sample tone presets consumed by `callvupdated.py` when `VAPI_VOICE_TONE_PROFILE` is set. - Sample Goldfish config used by `trunk_setup.py`."
after = "- `config/trunk.json` - Sample Goldfish config used by `trunk_setup.py`.\n- `config/tone_profiles.json` - Sample tone presets consumed by `callvupdated.py` when `VAPI_VOICE_TONE_PROFILE` is set."
if before not in text:
    # maybe the order is different due to trailing spaces; attempt alternative spacing
    before = "- `config/trunk.json`\n- `config/tone_profiles.json` - Sample tone presets consumed by `callvupdated.py` when `VAPI_VOICE_TONE_PROFILE` is set. - Sample Goldfish config used by `trunk_setup.py`."
if before not in text:
    # fallback: replace the two bullets individually
    text = text.replace("- `config/trunk.json`\n", "- `config_trunk_placeholder`\n", 1)
    text = text.replace("- `config/tone_profiles.json` - Sample tone presets consumed by `callvupdated.py` when `VAPI_VOICE_TONE_PROFILE` is set.", "- `config/tone_profiles.json` - Sample tone presets consumed by `callvupdated.py` when `VAPI_VOICE_TONE_PROFILE` is set.", 1)
    text = text.replace("- `config_trunk_placeholder`\n", "- `config/trunk.json` - Sample Goldfish config used by `trunk_setup.py`.\n", 1)
else:
    text = text.replace(before, after, 1)
path.write_text(text, encoding="utf-8")
