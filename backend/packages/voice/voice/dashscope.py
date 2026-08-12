from __future__ import annotations

import base64
from typing import Any

import httpx

from shared.config import settings

from voice.models import Synthesizer, Transcript, TranscriptSegment, Transcriber, VoiceError


def _endpoint(base_url: str) -> str:
    base = base_url.rstrip("/")
    if not base:
        raise VoiceError("provider_not_configured", "DASHSCOPE_BASE_URL is required")
    if base.endswith("/api/v1"):
        return f"{base}/services/aigc/multimodal-generation/generation"
    return f"{base}/api/v1/services/aigc/multimodal-generation/generation"


def _as_int(value: Any) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


class DashScopeVoice(Transcriber, Synthesizer):
    def __init__(self, *, base_url: str | None = None, api_key: str | None = None) -> None:
        self.base_url = base_url if base_url is not None else settings.dashscope_base_url
        self.api_key = api_key if api_key is not None else settings.dashscope_api_key

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise VoiceError("provider_not_configured", "DASHSCOPE_API_KEY is required")
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15)) as client:
                response = await client.post(
                    _endpoint(self.base_url), headers=self._headers(), json=body
                )
                response.raise_for_status()
                return response.json()
        except VoiceError:
            raise
        except httpx.TimeoutException as exc:
            raise VoiceError(
                "provider_timeout", "voice provider timed out", retryable=True
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise VoiceError(
                "provider_error", "voice provider request failed", retryable=True
            ) from exc

    async def transcribe(
        self, audio: bytes, *, filename: str, language: str = "auto"
    ) -> Transcript:
        encoded = base64.b64encode(audio).decode("ascii")
        audio_uri = f"data:audio/{filename.rsplit('.', 1)[-1]};base64,{encoded}"
        payload = await self._post(
            {
                "model": settings.voice_asr_model,
                "input": {
                    "messages": [
                        {
                            "role": "user",
                            "content": [{"audio": audio_uri}],
                        }
                    ]
                },
                "parameters": {"asr_options": {"enable_itn": True, "language": language}},
            }
        )
        output = payload.get("output") or {}
        choices = output.get("choices") or []
        message = (
            (choices[0].get("message") or {}) if choices and isinstance(choices[0], dict) else {}
        )
        content = message.get("content") or []
        first = content[0] if content and isinstance(content[0], dict) else {}
        text = str(first.get("text") or output.get("text") or "").strip()
        raw_segments = (
            first.get("sentences") or first.get("timestamps") or output.get("sentences") or []
        )
        segments: list[TranscriptSegment] = []
        for item in raw_segments:
            if not isinstance(item, dict):
                continue
            segment_text = str(item.get("text") or item.get("sentence") or "").strip()
            if segment_text:
                segments.append(
                    TranscriptSegment(
                        segment_text,
                        _as_int(
                            item.get("begin_time") or item.get("start_time") or item.get("start")
                        ),
                        _as_int(item.get("end_time") or item.get("end")),
                    )
                )
        if not text and segments:
            text = "".join(item.text for item in segments)
        if not text:
            raise VoiceError("empty_transcript", "voice provider returned no transcript")
        duration = max((item.end_ms for item in segments), default=0)
        if not segments:
            raise VoiceError(
                "missing_timestamps",
                "voice provider returned no sentence timestamps",
            )
        return Transcript(
            text,
            duration,
            segments,
            str(payload.get("request_id") or "") or None,
            settings.voice_asr_model,
        )

    async def synthesize(self, text: str, *, voice: str) -> tuple[bytes, str, str | None]:
        payload = await self._post(
            {
                "model": settings.voice_tts_model,
                "input": {"text": text, "voice": voice, "language_type": "Chinese"},
                "parameters": {"format": "wav"},
            }
        )
        output = payload.get("output") or {}
        choices = output.get("choices") or []
        message = (
            (choices[0].get("message") or {}) if choices and isinstance(choices[0], dict) else {}
        )
        content = message.get("content") or []
        first = content[0] if content and isinstance(content[0], dict) else {}
        audio = first.get("audio") or output.get("audio") or {}
        url = (
            audio.get("url")
            if isinstance(audio, dict)
            else audio
            if isinstance(audio, str)
            else None
        )
        if not url:
            raise VoiceError("invalid_provider_response", "voice provider returned no audio")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15)) as client:
                response = await client.get(url)
                response.raise_for_status()
                content_type = response.headers.get("content-type", "audio/wav").split(";", 1)[0]
                return response.content, content_type, str(payload.get("request_id") or "") or None
        except httpx.HTTPError as exc:
            raise VoiceError(
                "provider_error", "failed to download synthesized audio", retryable=True
            ) from exc
