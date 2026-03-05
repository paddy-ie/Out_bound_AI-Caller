from __future__ import annotations

"""
Generate lightweight call reports from events/call_feedback.csv.

Examples:
    python scripts/call_report.py --format print
    python scripts/call_report.py --format csv --output reports/call_report.csv
    python scripts/call_report.py --format xlsx --output reports/call_report.xlsx
"""

import argparse
import csv
import datetime as dt
import os
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

# Optional .env loading (matches main dialer style).
try:
    from dotenv import load_dotenv  # type: ignore

    load_dotenv()
except Exception:
    pass

# Defaults align with callvupdated.py
DEFAULT_FEEDBACK = Path(os.getenv("CALL_FEEDBACK_FILE", "events/call_feedback.csv"))
REPORTS_DIR = Path("reports")

BAD_STATUSES = {
    "failed",
    "canceled",
    "cancelled",
    "no-answer",
    "not-answered",
    "busy",
    "disconnected",
    "hangup",
}


def to_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def to_float(value: Any) -> float:
    try:
        return float(value)
    except Exception:
        return 0.0


def load_rows(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        raise SystemExit(f"Feedback file not found: {path}")
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
    return rows


def flag_row(row: Dict[str, Any], *, min_duration: float) -> Tuple[bool, List[str]]:
    reasons: List[str] = []
    status = (row.get("status") or "").lower()
    ended = to_bool(row.get("ended"))
    duration = to_float(row.get("duration_seconds"))

    if status in BAD_STATUSES:
        reasons.append(f"status={status}")
    if not ended:
        reasons.append("not ended")
    if duration and duration < min_duration:
        reasons.append(f"short call ({duration:.0f}s)")
    if not (row.get("summary") or "").strip():
        reasons.append("no summary")
    if to_float(row.get("customer_reply_count")) == 0 and to_float(row.get("assistant_reply_count")) == 0:
        reasons.append("no dialogue captured")

    return (len(reasons) > 0), reasons


def summarize(rows: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    statuses: Dict[str, int] = {}
    hangups: Dict[str, int] = {}
    total = 0
    for row in rows:
        total += 1
        status = (row.get("status") or "").lower() or "unknown"
        statuses[status] = statuses.get(status, 0) + 1
        hangup = (row.get("hangup_reason") or "").lower().strip()
        if hangup:
            hangups[hangup] = hangups.get(hangup, 0) + 1
    return {"total": total, "statuses": statuses, "hangups": hangups}


def ensure_reports_dir(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)


def export_csv(rows: List[Dict[str, Any]], output: Path) -> None:
    ensure_reports_dir(output)
    fieldnames = list(rows[0].keys()) if rows else []
    with output.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def export_xlsx(rows: List[Dict[str, Any]], output: Path) -> None:
    try:
        import pandas as pd  # type: ignore
    except Exception as exc:
        raise SystemExit(
            f"Unable to export to Excel ({exc}). Install pandas and openpyxl."
        ) from exc
    ensure_reports_dir(output)
    df = pd.DataFrame(rows)
    with pd.ExcelWriter(output, engine="openpyxl") as writer:  # type: ignore
        df.to_excel(writer, index=False, sheet_name="calls")


def auto_output(ext: str) -> Path:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    return REPORTS_DIR / f"call_report_{timestamp}.{ext}"


def main(argv: Optional[list[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        description="Generate call reports (flags poor outcomes, exports CSV/XLSX)."
    )
    parser.add_argument("--input", type=Path,
                        default=DEFAULT_FEEDBACK, help="Feedback CSV (default: events/call_feedback.csv)")
    parser.add_argument("--format", choices=["print", "csv", "xlsx"],
                        default="print", help="Report output format.")
    parser.add_argument("--output", type=Path,
                        help="Output file path (optional; auto-generated if omitted).")
    parser.add_argument("--min-duration", type=float, default=8.0,
                        help="Seconds under which calls are flagged as short.")
    args = parser.parse_args(argv)

    rows = load_rows(args.input)

    decorated: List[Dict[str, Any]] = []
    flagged_rows: List[Dict[str, Any]] = []
    for row in rows:
        bad, reasons = flag_row(row, min_duration=args.min_duration)
        row_with_flags = dict(row)
        row_with_flags["bad_call"] = "yes" if bad else "no"
        row_with_flags["bad_reasons"] = "; ".join(reasons)
        decorated.append(row_with_flags)
        if bad:
            flagged_rows.append(row_with_flags)

    summary = summarize(rows)

    if args.format == "print":
        print(f"Total calls: {summary['total']}")
        print("Statuses:")
        for status, count in sorted(summary["statuses"].items(), key=lambda kv: kv[0]):
            print(f"  {status}: {count}")
        if summary["hangups"]:
            print("Hangup reasons:")
            for reason, count in sorted(summary["hangups"].items(), key=lambda kv: kv[1], reverse=True):
                print(f"  {reason}: {count}")
        print(f"Flagged calls: {len(flagged_rows)}")
        for row in flagged_rows[:10]:  # keep console output tidy
            print(
                f"- {row.get('phone_number')} ({row.get('status')}) -> {row.get('bad_reasons')}"
            )
        if len(flagged_rows) > 10:
            print(f"...and {len(flagged_rows) - 10} more flagged calls.")
        return

    if args.format == "csv":
        output = args.output or auto_output("csv")
        export_csv(decorated, output)
        print(f"Wrote CSV report to {output}")
        return

    if args.format == "xlsx":
        output = args.output or auto_output("xlsx")
        export_xlsx(decorated, output)
        print(f"Wrote Excel report to {output}")
        return


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("Cancelled by user.")
