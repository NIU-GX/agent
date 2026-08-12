from __future__ import annotations

from dataclasses import dataclass

from shared.config import settings

from voice.dashscope import DashScopeVoice
from voice.models import ModerationService, Synthesizer, Transcriber, VoiceError
from voice.moderation import LocalModerationService


@dataclass(slots=True)
class VoiceService:
    transcriber: Transcriber
    synthesizer: Synthesizer
    moderation: ModerationService

    @property
    def allowed_voices(self) -> list[str]:
        return [
            voice.strip() for voice in settings.voice_allowed_voices.split(",") if voice.strip()
        ]

    async def synthesize(
        self, text: str, voice: str | None = None
    ) -> tuple[bytes, str, str | None]:
        selected = voice or settings.voice_default_voice
        if selected not in self.allowed_voices:
            raise VoiceError("invalid_voice", "requested voice is not allowed")
        await self.moderation.check(text)
        return await self.synthesizer.synthesize(text, voice=selected)


def build_voice_service() -> VoiceService:
    if settings.voice_provider != "dashscope":
        raise RuntimeError(f"unsupported VOICE_PROVIDER: {settings.voice_provider}")
    provider = DashScopeVoice()
    return VoiceService(provider, provider, LocalModerationService())
