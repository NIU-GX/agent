from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


class VoiceError(RuntimeError):
    """Stable, user-safe voice failure exposed by the API."""

    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.retryable = retryable


@dataclass(slots=True)
class TranscriptSegment:
    text: str
    start_ms: int
    end_ms: int


@dataclass(slots=True)
class Transcript:
    text: str
    duration_ms: int
    segments: list[TranscriptSegment] = field(default_factory=list)
    provider_request_id: str | None = None
    model: str | None = None


class Transcriber(Protocol):
    async def transcribe(
        self, audio: bytes, *, filename: str, language: str = "auto"
    ) -> Transcript: ...


class Synthesizer(Protocol):
    async def synthesize(self, text: str, *, voice: str) -> tuple[bytes, str, str | None]: ...


class ModerationService(Protocol):
    async def check(self, text: str) -> None: ...
