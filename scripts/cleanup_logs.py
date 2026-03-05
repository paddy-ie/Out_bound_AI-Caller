from __future__ import annotations

"""
Safe helper to purge local call artifacts so you can start fresh.

Defaults to dry-run; requires --confirm to actually delete files.

Targets:
  - events/ (transcripts, logs, metrics, call_feedback.csv, conversations.jsonl)
  - outbound_progress.txt (or env override)
  - outbound_results.csv (if present)
"""

import argparse
import os
import shutil
import sys
from pathlib import Path
from typing import List

# Optional .env loading for consistency with callvupdated.py
try:
    from dotenv import load_dotenv  # type: ignore

    load_dotenv()
except Exception:
    pass

EVENTS_DIR = Path(os.getenv("EVENTS_DIR", "events"))
PROGRESS_FILE = Path(os.getenv("OUTBOUND_PROGRESS_FILE", "outbound_progress.txt"))
RESULTS_FILE = Path("outbound_results.csv")


def collect_targets(include_progress: bool, include_results: bool) -> List[Path]:
    targets: List[Path] = []
    if EVENTS_DIR.exists():
        targets.append(EVENTS_DIR)
    if include_progress and PROGRESS_FILE.exists():
        targets.append(PROGRESS_FILE)
    if include_results and RESULTS_FILE.exists():
        targets.append(RESULTS_FILE)
    return targets


def pretty_targets(targets: List[Path]) -> str:
    if not targets:
        return "  (nothing to delete)"
    lines = []
    for t in targets:
        if t.is_dir():
            lines.append(f"  DIR  {t}")
        else:
            lines.append(f"  FILE {t}")
    return "\n".join(lines)


def purge(targets: List[Path]) -> None:
    for path in targets:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            try:
                path.unlink()
            except FileNotFoundError:
                pass


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Delete local call logs/artifacts (dry-run by default)."
    )
    parser.add_argument("--confirm", action="store_true",
                        help="Actually delete files/directories.")
    parser.add_argument("--include-progress", action="store_true",
                        help="Also delete outbound progress file.")
    parser.add_argument("--include-results", action="store_true",
                        help="Also delete outbound_results.csv if present.")
    parser.add_argument("--events-dir", type=Path,
                        help="Override events directory (defaults to EVENTS_DIR env or 'events').")
    args = parser.parse_args(argv)

    global EVENTS_DIR
    if args.events_dir:
        EVENTS_DIR = args.events_dir

    targets = collect_targets(args.include_progress, args.include_results)

    print("Targets:")
    print(pretty_targets(targets))

    if not targets:
        return

    if not args.confirm:
        print("\nDry-run only. Re-run with --confirm to delete.")
        return

    purge(targets)
    print("\nDeleted.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Cancelled by user.")
