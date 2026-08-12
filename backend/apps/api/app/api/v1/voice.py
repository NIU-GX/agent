"""Authenticated non-realtime ASR/TTS endpoints."""

from __future__ import annotations

from pathlib import PurePath
from uuid import uuid4

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import Response

from shared.config import settings
from shared.rag_store import Principal
from shared.schemas import VoiceOptionsOut, VoiceSynthesisRequest, VoiceTranscriptOut
from voice.media import AUDIO_SUFFIXES, probe_duration
from voice.models import VoiceError

from app.core.security import require_principal
from app.core.media_response import media_response

router = APIRouter(prefix="/voice")


def _error(exc: VoiceError) -> HTTPException:
    codes = {
        "invalid_media": 415,
        "empty_text": 422,
        "invalid_voice": 422,
        "content_blocked": 403,
        "missing_timestamps": 502,
        "provider_not_configured": 503,
        "media_unavailable": 503,
    }
    return HTTPException(
        status_code=codes.get(exc.code, 502), detail={"code": exc.code, "message": str(exc)}
    )


async def _read_chat_audio(file: UploadFile) -> tuple[str, bytes, int]:
    filename = PurePath(file.filename or "recording.webm").name
    if PurePath(filename).suffix.lower() not in AUDIO_SUFFIXES:
        raise HTTPException(status_code=415, detail="unsupported audio type")
    raw = await file.read(settings.voice_chat_max_upload_bytes + 1)
    if not raw:
        raise HTTPException(status_code=400, detail="empty audio")
    if len(raw) > settings.voice_chat_max_upload_bytes:
        raise HTTPException(status_code=413, detail="audio exceeds upload limit")
    try:
        duration_ms = int(await probe_duration(raw, filename) * 1000)
    except VoiceError as exc:
        raise _error(exc) from exc
    if duration_ms > settings.voice_chat_max_duration_seconds * 1000:
        raise HTTPException(status_code=413, detail="audio exceeds duration limit")
    return filename, raw, duration_ms


@router.get("/options", response_model=VoiceOptionsOut)
async def voice_options(request: Request, _: Principal = Depends(require_principal)):
    voice = request.app.state.container.voice
    return VoiceOptionsOut(default_voice=settings.voice_default_voice, voices=voice.allowed_voices)


@router.post("/transcriptions", response_model=VoiceTranscriptOut)
async def transcribe_chat_audio(
    request: Request,
    file: UploadFile = File(...),
    language: str = "auto",
    session_id: str | None = None,
    principal: Principal = Depends(require_principal),
):
    filename, raw, inspected_duration_ms = await _read_chat_audio(file)
    container = request.app.state.container
    key = f"voice/chat/{principal.tenant_id}/{uuid4()}/{filename}"
    await container.object_store.put_bytes(
        key, raw, file.content_type or "application/octet-stream"
    )
    try:
        transcript = await container.voice.transcriber.transcribe(
            raw, filename=filename, language=language
        )
    except VoiceError as exc:
        raise _error(exc) from exc
    segments = [
        {"text": item.text, "start_ms": item.start_ms, "end_ms": item.end_ms}
        for item in transcript.segments
    ]
    saved = await container.voice_transcripts.create(
        tenant_id=principal.tenant_id,
        principal_id=principal.id,
        session_id=session_id,
        object_key=key,
        content_type=file.content_type or "application/octet-stream",
        filename=filename,
        transcript=transcript.text,
        segments=segments,
        duration_ms=transcript.duration_ms or inspected_duration_ms,
        model=transcript.model,
        provider_request_id=transcript.provider_request_id,
    )
    return VoiceTranscriptOut(
        transcript_id=str(saved["transcript_id"]),
        text=transcript.text,
        duration_ms=int(saved["duration_ms"]),
        segments=segments,
        model=transcript.model,
    )


@router.post("/synthesis")
async def synthesize(
    request: Request, body: VoiceSynthesisRequest, _: Principal = Depends(require_principal)
):
    try:
        audio, content_type, _ = await request.app.state.container.voice.synthesize(
            body.text, body.voice
        )
    except VoiceError as exc:
        raise _error(exc) from exc
    return Response(
        content=audio,
        media_type=content_type,
        headers={"Content-Disposition": "inline; filename=answer.wav"},
    )


@router.get("/transcriptions/{transcript_id}/media")
async def transcript_media(
    transcript_id: str, request: Request, principal: Principal = Depends(require_principal)
):
    item = await request.app.state.container.voice_transcripts.get_for_principal(
        principal, transcript_id
    )
    if item is None:
        raise HTTPException(status_code=404, detail="transcript not found")
    try:
        raw = await request.app.state.container.object_store.get_bytes(str(item["object_key"]))
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=410, detail="audio source expired") from exc
    return media_response(request, raw, str(item["content_type"]))
