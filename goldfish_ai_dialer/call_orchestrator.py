from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable, Dict, Deque, Optional

from .config import Settings
from .media.asterisk_ari import AsteriskARIClient
from .media.external_media import ExternalMediaConfig, ExternalMediaStream
from .models import CallDirection, CallLog, CallStatus
from .services.deepgram import DeepgramRealtimeClient
from .services.elevenlabs import ElevenLabsRealtimeClient
from .services.openai_llm import ConversationEngine

logger = logging.getLogger(__name__)

EMAIL_REGEX = re.compile(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", re.IGNORECASE)
EMAIL_KEYWORDS = (
    "email",
    "e-mail",
    "message me",
    "send it over",
    "write to me",
    "shoot me a mail",
)
HANDOFF_KEYWORDS = (
    "real person",
    "human",
    "someone",
    "agent",
    "representative",
    "manager",
    "talk to a person",
    "speak with a person",
    "live person",
    "transfer me",
    "talk to sales",
)

class CallSession:
    def __init__(
        self,
        call_id: str,
        phone_number: str,
        direction: CallDirection,
        media_stream: ExternalMediaStream,
        stt_client: DeepgramRealtimeClient,
        tts_client: ElevenLabsRealtimeClient,
        conversation_engine: ConversationEngine,
        call_timeout_seconds: int,
        transcript_dir: Path,
        log_dir: Path,
        on_email_request: Optional[Callable[[CallLog, Optional[str]], Awaitable[None]]] = None,
        on_handoff_request: Optional[Callable[["CallSession"], Awaitable[None]]] = None,
    ) -> None:
        self.call_id = call_id
        self.phone_number = phone_number
        self.direction = direction
        self.media_stream = media_stream
        self.stt_client = stt_client
        self.tts_client = tts_client
        self.conversation_engine = conversation_engine
        self.call_timeout_seconds = call_timeout_seconds
        self.transcript_dir = transcript_dir
        self.log_dir = log_dir
        self.call_log = CallLog(
            call_id=call_id,
            direction=direction,
            phone_number=phone_number,
            status=CallStatus.RINGING,
        )
        self._conversation: Deque[Dict[str, str]] = deque(maxlen=30)
        self._stt_task: Optional[asyncio.Task[None]] = None
        self._tts_task: Optional[asyncio.Task[None]] = None
        self._llm_lock = asyncio.Lock()
        self._barge_in_event = asyncio.Event()
        self._on_email_request = on_email_request
        self._on_handoff_request = on_handoff_request
        self._call_state: Dict[str, str] = {
            "call_id": call_id,
            "phone_number": phone_number,
            "direction": direction.value,
        }
        self._ai_disabled = False

    async def start(self) -> None:
        await self.media_stream.start()
        await self.stt_client.connect()
        await self.tts_client.connect()
        self._tts_task = asyncio.create_task(
            self.media_stream.play_audio(self.tts_client.audio_stream())
        )
        self._stt_task = asyncio.create_task(
            self.stt_client.stream_audio(self.media_stream.audio_source())
        )
        logger.info("Call session %s started", self.call_id)

    async def stop(self, status: CallStatus) -> None:
        await self.disable_ai_pipeline()
        sentiment = self._compute_sentiment()
        self.call_log.mark_completed(status=status, sentiment=sentiment)
        await self._persist()
        logger.info("Call session %s ended (%s)", self.call_id, status.value)

    async def handle_customer_utterance(self, transcript: str) -> None:
        if not transcript.strip() or self._ai_disabled:
            return
        async with self._llm_lock:
            self._barge_in_event.set()
            self.tts_client.clear_buffer()
            self._conversation.append({"role": "user", "content": transcript})
            self.call_log.append_turn("customer", transcript)
            await self._detect_intents(transcript)
            state_summary = self._state_snapshot()
            reply = await self.conversation_engine.generate_reply(
                list(self._conversation), transcript, state_summary
            )
            self._conversation.append({"role": "assistant", "content": reply})
            self.call_log.append_turn("agent", reply)
            await self.tts_client.send_text(reply, conversation_id=self.call_id)
            self._barge_in_event.clear()

    async def on_speech_detected(self, interim: str) -> None:
        if interim.strip():
            self.tts_client.clear_buffer()
            self._barge_in_event.set()

    async def disable_ai_pipeline(self) -> None:
        if self._ai_disabled:
            return
        self._ai_disabled = True
        if self._stt_task:
            self._stt_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._stt_task
            self._stt_task = None
        if self._tts_task:
            self._tts_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._tts_task
            self._tts_task = None
        await self.stt_client.close()
        await self.tts_client.close()

    async def mark_handoff_connected(self, disable_ai: bool = True) -> None:
        self.call_log.human_handoff_completed = True
        self._call_state["human_handoff_completed"] = "true"
        if disable_ai:
            await self.disable_ai_pipeline()

    async def _detect_intents(self, transcript: str) -> None:
        lower = transcript.lower()
        if not self.call_log.email_requested:
            if any(keyword in lower for keyword in EMAIL_KEYWORDS):
                email = self._extract_email(transcript)
                await self._handle_email_request(email)
        elif not self.call_log.email_address:
            email = self._extract_email(transcript)
            if email:
                self.call_log.email_address = email
                self._call_state["email_address"] = email

        if any(keyword in lower for keyword in HANDOFF_KEYWORDS):
            await self._handle_handoff_request()

    async def _handle_email_request(self, email: Optional[str]) -> None:
        self.call_log.email_requested = True
        if email:
            self.call_log.email_address = email
        self._call_state["email_requested"] = "true"
        if self.call_log.email_address:
            self._call_state["email_address"] = self.call_log.email_address
        flags = self.call_log.metadata.setdefault("flags", [])
        if isinstance(flags, list) and "email_requested" not in flags:
            flags.append("email_requested")
        if self._on_email_request:
            await self._on_email_request(self.call_log, self.call_log.email_address)

    async def _handle_handoff_request(self) -> None:
        if self.call_log.human_handoff_requested:
            return
        self.call_log.human_handoff_requested = True
        self._call_state["human_handoff_requested"] = "true"
        flags = self.call_log.metadata.setdefault("flags", [])
        if isinstance(flags, list) and "human_handoff_requested" not in flags:
            flags.append("human_handoff_requested")
        if self._on_handoff_request:
            await self._on_handoff_request(self)

    def _extract_email(self, text: str) -> Optional[str]:
        match = EMAIL_REGEX.search(text)
        if match:
            return match.group(0)
        return None

    def _state_snapshot(self) -> Dict[str, str]:
        return dict(self._call_state)

    def _compute_sentiment(self) -> float:
        positive_keywords = {"great", "good", "yes", "interested", "thanks", "excellent"}
        negative_keywords = {"no", "not", "busy", "stop", "angry", "bad", "terrible"}
        score = 0
        total_tokens = 0
        for turn in self.call_log.transcript:
            tokens = turn.text.lower().split()
            total_tokens += len(tokens)
            for token in tokens:
                if token in positive_keywords:
                    score += 1
                elif token in negative_keywords:
                    score -= 1
        if total_tokens == 0:
            return 0.5
        normalized = (score / max(total_tokens, 1) + 1) / 2
        return max(0.0, min(1.0, normalized))

    async def _persist(self) -> None:
        transcript_path = self.transcript_dir / f"{self.call_id}.txt"
        log_path = self.log_dir / f"{self.call_id}.json"
        lines = []
        for turn in self.call_log.transcript:
            lines.append(f"[{turn.timestamp.isoformat()}] {turn.speaker.upper()}: {turn.text}")
        transcript_path.write_text("\n".join(lines), encoding="utf-8")
        payload = {
            "call_id": self.call_log.call_id,
            "direction": self.call_log.direction.value,
            "phone_number": self.call_log.phone_number,
            "status": self.call_log.status.value,
            "started_at": self.call_log.started_at.isoformat(),
            "ended_at": self.call_log.ended_at.isoformat() if self.call_log.ended_at else None,
            "sentiment": self.call_log.sentiment_score,
            "transcript_file": str(transcript_path),
            "email_requested": self.call_log.email_requested,
            "email_address": self.call_log.email_address,
            "human_handoff_requested": self.call_log.human_handoff_requested,
            "human_handoff_completed": self.call_log.human_handoff_completed,
            "metadata": self.call_log.metadata,
        }
        log_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


class CallOrchestrator:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.ari_client = AsteriskARIClient(
            base_url=settings.asterisk_ari_url,
            username=settings.asterisk_ari_user,
            password=settings.asterisk_ari_password,
            app_name=settings.asterisk_app_name,
        )
        self.conversation_engine = ConversationEngine(
            api_key=settings.openai_api_key,
            model=settings.openai_model,
            system_prompt=(
                "You are a professional outbound sales development representative. "
                "Keep responses short, friendly, and goal-oriented. "
                "Always acknowledge the customer's intent and keep the tone natural. "
                "If the customer requests to stop, politely end the call."
            ),
        )
        self._active_calls: Dict[str, CallSession] = {}
        self._channel_to_call: Dict[str, str] = {}
        self._call_ports: Dict[str, int] = {}
        self._bridge_ids: Dict[str, str] = {}
        self._pending_agent_calls: set[str] = set()
        self._email_log_lock = asyncio.Lock()
        self._email_log_path = settings.email_request_log
        self._port_cursor = settings.rtp_listen_port
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        await self.ari_client.connect()
        asyncio.create_task(self._event_loop())

    async def _event_loop(self) -> None:
        async for event in self.ari_client.events():
            event_type = event.get("type")
            channel = event.get("channel", {})
            channel_id = channel.get("id")
            logger.debug("ARI event %s: %s", event_type, channel_id)
            if event_type == "StasisStart" and channel_id:
                if channel_id.startswith("pstn_"):
                    call_id = channel_id.replace("pstn_", "")
                    session = self._active_calls.get(call_id)
                    if session:
                        session.call_log.status = CallStatus.CONNECTED
                elif channel_id.startswith("agent_"):
                    await self._handle_agent_channel_start(channel_id)
                elif channel_id.startswith("media_"):
                    continue
                else:
                    caller_number = channel.get("caller", {}).get("number", "unknown")
                    if channel_id not in self._channel_to_call:
                        await self.register_inbound(channel_id, caller_number)
            elif event_type == "StasisEnd" and channel_id:
                await self._finalize_call_by_channel(channel_id)

    async def _handle_agent_channel_start(self, channel_id: str) -> None:
        call_id = channel_id.replace("agent_", "")
        self._channel_to_call[channel_id] = call_id
        bridge_id = self._bridge_ids.get(call_id)
        session = self._active_calls.get(call_id)
        if not bridge_id or not session:
            logger.warning("Agent channel %s has no active call session", channel_id)
            return
        disable_ai = self.settings.remove_ai_after_handoff
        try:
            await self.ari_client.add_channel_to_bridge(bridge_id, channel_id)
            if disable_ai:
                media_channel_id = f"media_{call_id}"
                with contextlib.suppress(Exception):
                    await self.ari_client.remove_channel_from_bridge(bridge_id, media_channel_id)
                with contextlib.suppress(Exception):
                    await self.ari_client.hangup_call(media_channel_id)
                self._channel_to_call.pop(media_channel_id, None)
            await session.mark_handoff_connected(disable_ai=disable_ai)
        except Exception as exc:  # pragma: no cover - defensive logging
            logger.error("Failed to bridge human agent for call %s: %s", call_id, exc)
        finally:
            self._pending_agent_calls.discard(call_id)

    async def originate_outbound(self, phone_number: str, caller_id: str) -> CallLog:
        call_id = str(uuid.uuid4())
        logger.info("Dialing %s (call_id=%s)", phone_number, call_id)
        session = await self._create_session(call_id, phone_number, CallDirection.OUTBOUND)
        self._active_calls[call_id] = session
        self._channel_to_call[f"pstn_{call_id}"] = call_id
        await session.start()
        bridge_id = await self.ari_client.originate_call(
            call_id=call_id,
            phone_number=phone_number,
            caller_id=caller_id,
            external_host=self.settings.rtp_listen_host,
            external_port=self._call_ports[call_id],
        )
        self._bridge_ids[call_id] = bridge_id
        self._channel_to_call[f"media_{call_id}"] = call_id
        return session.call_log

    async def register_inbound(self, channel_id: str, caller_number: str) -> CallSession:
        call_id = channel_id
        session = await self._create_session(call_id, caller_number, CallDirection.INBOUND)
        self._active_calls[call_id] = session
        self._channel_to_call[channel_id] = call_id
        await session.start()
        bridge_id = await self.ari_client.bridge_inbound_call(
            channel_id=channel_id,
            external_host=self.settings.rtp_listen_host,
            external_port=self._call_ports[call_id],
        )
        self._bridge_ids[call_id] = bridge_id
        self._channel_to_call[f"media_{call_id}"] = call_id
        session.call_log.status = CallStatus.CONNECTED
        return session

    async def _create_session(
        self,
        call_id: str,
        phone_number: str,
        direction: CallDirection,
    ) -> CallSession:
        port = self._port_for_call(call_id)
        self._call_ports[call_id] = port
        media_stream = ExternalMediaStream(
            ExternalMediaConfig(host=self.settings.rtp_listen_host, port=port)
        )
        stt_client = DeepgramRealtimeClient(
            api_key=self.settings.deepgram_api_key,
            model=self.settings.deepgram_model,
        )
        tts_client = ElevenLabsRealtimeClient(
            api_key=self.settings.elevenlabs_api_key,
            voice_id=self.settings.elevenlabs_voice_id,
        )
        session = CallSession(
            call_id=call_id,
            phone_number=phone_number,
            direction=direction,
            media_stream=media_stream,
            stt_client=stt_client,
            tts_client=tts_client,
            conversation_engine=self.conversation_engine,
            call_timeout_seconds=self.settings.call_timeout_seconds,
            transcript_dir=self.settings.transcript_dir,
            log_dir=self.settings.log_dir,
            on_email_request=self._handle_email_request,
            on_handoff_request=self._handle_handoff_request,
        )
        stt_client.set_callbacks(
            interim_callback=session.on_speech_detected,
            final_callback=session.handle_customer_utterance,
        )
        return session

    async def _handle_email_request(self, call_log: CallLog, email: Optional[str]) -> None:
        record = {
            "call_id": call_log.call_id,
            "phone_number": call_log.phone_number,
            "direction": call_log.direction.value,
            "requested_at": datetime.utcnow().isoformat(),
            "email": email,
        }
        async with self._email_log_lock:
            with self._email_log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
        logger.info(
            "Email follow-up requested for %s (%s)",
            call_log.phone_number,
            email or "no address captured",
        )

    async def _handle_handoff_request(self, session: CallSession) -> None:
        call_id = session.call_id
        if call_id in self._pending_agent_calls:
            return
        endpoint = self.settings.human_agent_endpoint
        if not endpoint:
            logger.warning("Human handoff requested but HUMAN_AGENT_ENDPOINT is not configured")
            return
        bridge_id = self._bridge_ids.get(call_id)
        if not bridge_id:
            logger.warning("No active bridge for call %s; cannot route human agent", call_id)
            return
        caller_id = self.settings.human_agent_caller_id or self.settings.goldfish_sip_username
        self._pending_agent_calls.add(call_id)
        try:
            await self.ari_client.originate_agent_call(
                bridge_id=bridge_id,
                call_id=call_id,
                endpoint=endpoint,
                caller_id=caller_id,
            )
            self._channel_to_call[f"agent_{call_id}"] = call_id
            logger.info("Queued human agent handoff for call %s", call_id)
        except Exception as exc:  # pragma: no cover - defensive logging
            logger.error("Failed to originate human agent for call %s: %s", call_id, exc)
            self._pending_agent_calls.discard(call_id)

    def _port_for_call(self, call_id: str) -> int:
        with_port = (self._port_cursor + (hash(call_id) % 1000)) & 0xFFFF
        return max(with_port, 1024)

    async def _finalize_call_by_channel(self, channel_id: str) -> None:
        if channel_id.startswith("media_"):
            self._channel_to_call.pop(channel_id, None)
            return
        if channel_id.startswith("agent_"):
            call_ref = channel_id.replace("agent_", "")
            self._channel_to_call.pop(channel_id, None)
            self._pending_agent_calls.discard(call_ref)
            return
        call_id = self._channel_to_call.pop(channel_id, None)
        session = None
        if call_id:
            session = self._active_calls.pop(call_id, None)
        if not session:
            for key, value in list(self._active_calls.items()):
                if value.call_id == channel_id:
                    session = value
                    self._active_calls.pop(key, None)
                    self._channel_to_call.pop(key, None)
                    break
        if session:
            call_id = session.call_id
            self._call_ports.pop(call_id, None)
            self._pending_agent_calls.discard(call_id)
            bridge_id = self._bridge_ids.pop(call_id, None)
            for suffix in ("pstn", "media", "agent"):
                self._channel_to_call.pop(f"{suffix}_{call_id}", None)
            if bridge_id:
                with contextlib.suppress(Exception):
                    await self.ari_client.destroy_bridge(bridge_id)
            await session.stop(CallStatus.COMPLETED)

    async def stop(self) -> None:
        for call_id, session in list(self._active_calls.items()):
            await session.stop(CallStatus.CANCELLED)
            self._active_calls.pop(call_id, None)
            self._call_ports.pop(call_id, None)
            bridge_id = self._bridge_ids.pop(call_id, None)
            self._pending_agent_calls.discard(call_id)
            for mapping_key, mapping_value in list(self._channel_to_call.items()):
                if mapping_value == call_id:
                    self._channel_to_call.pop(mapping_key, None)
            if bridge_id:
                with contextlib.suppress(Exception):
                    await self.ari_client.destroy_bridge(bridge_id)
        await self.ari_client.close()
