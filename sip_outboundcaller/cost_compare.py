from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

DB_PATH = Path("events/actions/action_store.db")

# Per-minute estimate ranges for no-Vapi stack.
NO_VAPI_LOW_PER_MIN = 0.031
NO_VAPI_HIGH_PER_MIN = 0.043


def _money(value: float) -> str:
    return f"${value:,.2f}"


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare logged spend vs estimated no-Vapi spend.")
    parser.add_argument(
        "--assumed-minutes-per-call",
        type=float,
        default=2.0,
        help="Used only when duration_seconds is missing/zero in DB (default: 2.0).",
    )
    args = parser.parse_args()

    if not DB_PATH.exists():
        print(f"DB not found: {DB_PATH}")
        return 1

    conn = sqlite3.connect(DB_PATH)
    try:
        cur = conn.cursor()
        row = cur.execute(
            """
            SELECT
                COUNT(*) AS calls,
                COALESCE(SUM(CAST(cost AS REAL)), 0) AS total_cost,
                COALESCE(SUM(CASE
                    WHEN duration_seconds IS NULL THEN 0
                    ELSE CAST(duration_seconds AS REAL)
                END), 0) AS total_seconds
            FROM call_logs
            """
        ).fetchone()

        calls = int(row[0] or 0)
        total_cost = float(row[1] or 0.0)
        total_seconds = float(row[2] or 0.0)
        total_minutes = total_seconds / 60.0
        used_assumption = False
        if total_minutes <= 0 and calls > 0:
            total_minutes = calls * max(args.assumed_minutes_per_call, 0.0)
            used_assumption = True

        est_low = total_minutes * NO_VAPI_LOW_PER_MIN
        est_high = total_minutes * NO_VAPI_HIGH_PER_MIN

        print("=== Cost Comparison (Logged Calls) ===")
        print(f"DB: {DB_PATH}")
        print(f"Calls logged: {calls}")
        print(f"Total duration: {total_minutes:,.1f} minutes")
        if used_assumption:
            print(
                "Duration source: assumed "
                f"{args.assumed_minutes_per_call:.2f} min/call "
                "(duration_seconds missing in DB)."
            )
        print(f"Current spend (logged): {_money(total_cost)}")
        print(
            "Estimated no-Vapi spend range: "
            f"{_money(est_low)} to {_money(est_high)}"
        )
        print(
            "Estimated savings range: "
            f"{_money(total_cost - est_high)} to {_money(total_cost - est_low)}"
        )

        if calls > 0:
            print(f"Current avg cost/call: {_money(total_cost / calls)}")
            print(
                "Estimated avg no-Vapi cost/call: "
                f"{_money(est_low / calls)} to {_money(est_high / calls)}"
            )
    finally:
        conn.close()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
