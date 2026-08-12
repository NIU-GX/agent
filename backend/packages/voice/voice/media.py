from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path

from shared.config import settings

from voice.models import VoiceError


AUDIO_SUFFIXES = {".webm", ".mp3", ".wav", ".m4a", ".aac"}
VIDEO_SUFFIXES = {".mp4", ".mov"}
MEDIA_SUFFIXES = AUDIO_SUFFIXES | VIDEO_SUFFIXES


async def probe_duration(raw: bytes, filename: str) -> float:
    suffix = Path(filename).suffix.lower()
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(raw)
        path = tmp.name
    try:
        process = await asyncio.create_subprocess_exec(
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await asyncio.wait_for(
            process.communicate(), timeout=settings.voice_ffmpeg_timeout_seconds
        )
        if process.returncode != 0:
            raise VoiceError("invalid_media", "unable to inspect media")
        try:
            return float(stdout.decode().strip())
        except ValueError as exc:
            raise VoiceError("invalid_media", "media has no readable duration") from exc
    except FileNotFoundError as exc:
        raise VoiceError("media_unavailable", "ffprobe is not installed") from exc
    finally:
        os.unlink(path)


async def extract_audio(raw: bytes, filename: str) -> tuple[bytes, str]:
    """Return audio unchanged, or extract a deterministic ASR-friendly WAV from video."""
    suffix = Path(filename).suffix.lower()
    if suffix not in VIDEO_SUFFIXES:
        return raw, filename
    source = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    target = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    try:
        source.write(raw)
        source.close()
        target.close()
        process = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-y",
            "-i",
            source.name,
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "wav",
            target.name,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await asyncio.wait_for(
            process.communicate(), timeout=settings.voice_ffmpeg_timeout_seconds
        )
        if process.returncode != 0:
            raise VoiceError(
                "invalid_media", f"unable to extract audio: {stderr.decode(errors='ignore')[:160]}"
            )
        return Path(target.name).read_bytes(), f"{Path(filename).stem}.wav"
    except FileNotFoundError as exc:
        raise VoiceError("media_unavailable", "ffmpeg is not installed") from exc
    finally:
        for path in (source.name, target.name):
            if os.path.exists(path):
                os.unlink(path)
