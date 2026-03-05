from __future__ import annotations

import argparse
import asyncio
import csv
import logging
from pathlib import Path

import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger("csv_dialer")


async def dial_number(client: httpx.AsyncClient, api_url: str, phone: str, caller_id: str) -> None:
    payload = {"phone_number": phone, "caller_id": caller_id}
    response = await client.post(f"{api_url}/start_call", json=payload, timeout=30.0)
    response.raise_for_status()
    data = response.json()
    logger.info("Queued %s -> call_id=%s status=%s", phone, data["call_id"], data["status"])


async def main(csv_path: Path, api_url: str, caller_id: str, concurrency: int) -> None:
    semaphore = asyncio.Semaphore(concurrency)

    async with httpx.AsyncClient() as client:
        tasks = []
        with csv_path.open("r", encoding="utf-8") as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                phone = row.get("phone")
                if not phone:
                    continue

                async def _task(phone_number: str) -> None:
                    async with semaphore:
                        await dial_number(client, api_url, phone_number, caller_id)

                tasks.append(asyncio.create_task(_task(phone)))

        await asyncio.gather(*tasks)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fire outbound calls from CSV")
    parser.add_argument("--csv", default="outbound.csv", help="CSV file containing a 'phone' column")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000", help="FastAPI base URL")
    parser.add_argument("--caller-id", required=True, help="Caller ID to display")
    parser.add_argument("--concurrency", type=int, default=3, help="Parallel call attempts")
    args = parser.parse_args()

    asyncio.run(main(Path(args.csv), args.api_url, args.caller_id, args.concurrency))
