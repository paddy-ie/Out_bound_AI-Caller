from __future__ import annotations

import logging
from typing import Dict, List, Optional

from openai import AsyncOpenAI

logger = logging.getLogger(__name__)


class ConversationEngine:
    """
    Wraps the OpenAI API to drive conversation logic and barge-in handling.
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        system_prompt: str,
        temperature: float = 0.7,
    ) -> None:
        self._client = AsyncOpenAI(api_key=api_key)
        self._model = model
        self._system_prompt = system_prompt
        self._temperature = temperature

    async def generate_reply(
        self,
        conversation: List[Dict[str, str]],
        customer_utterance: str,
        call_state: Dict[str, str],
    ) -> str:
        """
        Ask the LLM for the next reply given the conversation so far.
        """
        messages = [
            {"role": "system", "content": self._system_prompt},
        ]
        messages.extend(conversation)
        messages.append(
            {
                "role": "user",
                "content": customer_utterance,
            }
        )
        if call_state:
            summary = "\n".join(f"{key}: {value}" for key, value in call_state.items())
            messages.append(
                {
                    "role": "system",
                    "content": f"Call state summary for context:\n{summary}",
                }
            )

        logger.debug("Sending conversation of %d turns to LLM", len(messages))
        response = await self._client.chat.completions.create(
            model=self._model,
            temperature=self._temperature,
            messages=messages,
        )
        return response.choices[0].message.content or ""
