from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any
from datetime import datetime, timezone

try:
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover
    ZoneInfo = None  # type: ignore

import requests

try:
    from dotenv import load_dotenv
except Exception:  # pragma: no cover
    load_dotenv = None  # type: ignore


def _load_env() -> None:
    if load_dotenv is None:
        return
    load_dotenv(".env")


def _require_env(name: str) -> str:
    value = (os.getenv(name) or "").strip()
    if not value:
        raise SystemExit(f"Missing required env var: {name}")
    return value


def _runtime_date_anchor_line(timezone_name: str) -> str:
    now_utc = datetime.now(timezone.utc)
    localized = now_utc
    resolved_tz = timezone_name or "UTC"
    if ZoneInfo and timezone_name:
        try:
            localized = now_utc.astimezone(ZoneInfo(timezone_name))
        except Exception:
            resolved_tz = "UTC"
    else:
        resolved_tz = "UTC"
    return (
        "RUNTIME DATE ANCHOR (authoritative): "
        f"Current date/time is {localized.strftime('%A, %B %d, %Y %H:%M')} {resolved_tz}. "
        "Resolve relative dates from this anchor and never use past years for booking."
    )


def _strip_runtime_date_anchor(text: str) -> str:
    if not text:
        return ""
    lines = text.splitlines()
    idx = 0
    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx < len(lines) and lines[idx].strip().startswith("RUNTIME DATE ANCHOR (authoritative):"):
        idx += 1
        while idx < len(lines) and not lines[idx].strip():
            idx += 1
        return "\n".join(lines[idx:]).strip()
    return text.strip()


def _get_assistant(base_url: str, api_key: str, assistant_id: str) -> dict[str, Any]:
    resp = requests.get(
        f"{base_url}/assistant/{assistant_id}",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise SystemExit("Unexpected assistant response format.")
    return data


def _update_assistant_prompt(
    base_url: str,
    api_key: str,
    assistant_id: str,
    assistant: dict[str, Any],
    prompt_text: str,
) -> dict[str, Any]:
    model = assistant.get("model")
    if not isinstance(model, dict):
        model = {}
    messages = model.get("messages")
    if not isinstance(messages, list):
        messages = []

    if messages and isinstance(messages[0], dict):
        messages[0]["role"] = "system"
        messages[0]["content"] = prompt_text
    else:
        messages = [{"role": "system", "content": prompt_text}]

    model["messages"] = messages

    resp = requests.patch(
        f"{base_url}/assistant/{assistant_id}",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={"model": model},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, dict):
        raise SystemExit("Unexpected assistant update response format.")
    return data


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Sync a local prompt file into a Vapi assistant system message."
    )
    parser.add_argument(
        "--prompt-file",
        default="config/lisa_4_10_prompt.txt",
        help="Path to prompt text file.",
    )
    parser.add_argument(
        "--assistant-id",
        default="",
        help="Assistant ID (defaults to ASSISTANT_ID env var).",
    )
    parser.add_argument(
        "--base-url",
        default="https://api.vapi.ai",
        help="Vapi API base URL.",
    )
    parser.add_argument(
        "--backup-file",
        default="",
        help="Optional path to write assistant JSON backup before update.",
    )
    parser.add_argument(
        "--timezone",
        default="Europe/Dublin",
        help="Timezone used for runtime date anchor.",
    )
    parser.add_argument(
        "--runtime-date-anchor",
        default="true",
        help="Prefix prompt with a fresh runtime date anchor (true/false).",
    )
    args = parser.parse_args()

    _load_env()

    api_key = _require_env("VAPI_API_KEY")
    assistant_id = args.assistant_id.strip() or _require_env("ASSISTANT_ID")
    prompt_path = Path(args.prompt_file)
    if not prompt_path.exists():
        raise SystemExit(f"Prompt file not found: {prompt_path}")
    prompt_text = prompt_path.read_text(encoding="utf-8").strip()
    if not prompt_text:
        raise SystemExit(f"Prompt file is empty: {prompt_path}")
    runtime_anchor_enabled = str(args.runtime_date_anchor).strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    if runtime_anchor_enabled:
        prompt_text = (
            f"{_runtime_date_anchor_line(args.timezone.strip() or 'Europe/Dublin')}\n\n"
            f"{_strip_runtime_date_anchor(prompt_text)}"
        )

    assistant = _get_assistant(args.base_url, api_key, assistant_id)

    if args.backup_file.strip():
        backup_path = Path(args.backup_file.strip())
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        backup_path.write_text(
            json.dumps(assistant, ensure_ascii=True, indent=2),
            encoding="utf-8",
        )
        print(f"Backup written: {backup_path}")

    updated = _update_assistant_prompt(
        args.base_url, api_key, assistant_id, assistant, prompt_text
    )
    message = (
        ((updated.get("model") or {}).get("messages") or [{}])[0].get("content", "")
        if isinstance(updated, dict)
        else ""
    )
    print(f"Prompt synced to assistant {assistant_id}.")
    print(f"System prompt length: {len(message)} chars")


if __name__ == "__main__":
    main()
