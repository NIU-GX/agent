from __future__ import annotations

import re

from shared.config import settings

from voice.models import VoiceError


class LocalModerationService:
    """Fail-closed local TTS guard. Only the category is surfaced to callers."""

    def __init__(self, sensitive_words: str | None = None) -> None:
        self.words = [
            item.strip().lower()
            for item in (sensitive_words or settings.voice_sensitive_words).split(",")
            if item.strip()
        ]
        self.pii = re.compile(
            r"(?:\b\d{15,18}[0-9Xx]\b|\b1[3-9]\d{9}\b|\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b)"
        )

    async def check(self, text: str) -> None:
        if not text.strip():
            raise VoiceError("empty_text", "text is required")
        lowered = text.lower()
        if any(word in lowered for word in self.words):
            raise VoiceError("content_blocked", "speech synthesis blocked by content policy")
        if self.pii.search(text):
            raise VoiceError("content_blocked", "speech synthesis blocked by content policy")
