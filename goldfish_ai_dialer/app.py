from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel, constr

from .config import get_settings
from .call_orchestrator import CallOrchestrator
from .models import CallStatus

logger = logging.getLogger(__name__)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
)


class StartCallRequest(BaseModel):
    phone_number: constr(min_length=8)
    caller_id: Optional[str] = None


class StartCallResponse(BaseModel):
    call_id: str
    status: CallStatus


settings = get_settings()
orchestrator = CallOrchestrator(settings=settings)
app = FastAPI(title="Goldfish AI Dialer", version="0.1.0")


@app.on_event("startup")
async def startup_event() -> None:
    await orchestrator.start()
    logger.info("Call orchestrator started")


@app.on_event("shutdown")
async def shutdown_event() -> None:
    await orchestrator.stop()
    logger.info("Call orchestrator stopped")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/start_call", response_model=StartCallResponse)
async def start_call(payload: StartCallRequest, background_tasks: BackgroundTasks) -> StartCallResponse:
    caller_id = payload.caller_id or settings.goldfish_sip_username
    try:
        call_log = await orchestrator.originate_outbound(
            phone_number=payload.phone_number,
            caller_id=caller_id,
        )
    except Exception as exc:  # pragma: no cover - defensive logging
        logger.exception("Failed to originate call: %s", exc)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    def _log_after() -> None:
        logger.info(
            "Call %s completed with status %s",
            call_log.call_id,
            call_log.status.value,
        )

    background_tasks.add_task(_log_after)
    return StartCallResponse(call_id=call_log.call_id, status=call_log.status)
