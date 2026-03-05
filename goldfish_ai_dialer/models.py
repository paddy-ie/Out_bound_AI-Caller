from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional


class CallDirection(str, enum.Enum):
    OUTBOUND = "outbound"
    INBOUND = "inbound"


class CallStatus(str, enum.Enum):
    RINGING = "ringing"
    CONNECTED = "connected"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(slots=True)
class TranscriptTurn:
    speaker: str
    text: str
    timestamp: datetime


@dataclass(slots=True)
class CallLog:
    call_id: str
    direction: CallDirection
    phone_number: str
    status: CallStatus
    started_at: datetime = field(default_factory=datetime.utcnow)
    ended_at: Optional[datetime] = None
    sentiment_score: Optional[float] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    transcript: List[TranscriptTurn] = field(default_factory=list)
    email_requested: bool = False
    email_address: Optional[str] = None
    human_handoff_requested: bool = False
    human_handoff_completed: bool = False

    def mark_completed(self, status: CallStatus, sentiment: Optional[float] = None) -> None:
        self.status = status
        self.ended_at = datetime.utcnow()
        self.sentiment_score = sentiment

    def append_turn(self, speaker: str, text: str) -> None:
        self.transcript.append(
            TranscriptTurn(speaker=speaker, text=text, timestamp=datetime.utcnow())
        )
