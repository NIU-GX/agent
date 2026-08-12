from __future__ import annotations

import asyncio

import pytest
from fastapi import Request

from app.core.media_response import media_response
from rag.chunking import chunk_document
from rag.models import ChunkOptions, ParsedDocument
from voice.dashscope import DashScopeVoice
from voice.models import VoiceError
from voice.moderation import LocalModerationService


def _request(range_header: str | None = None) -> Request:
    headers = [(b"range", range_header.encode())] if range_header else []
    return Request({"type": "http", "method": "GET", "path": "/", "headers": headers})


def test_media_range_response():
    response = media_response(_request("bytes=2-4"), b"abcdef", "audio/wav")
    assert response.status_code == 206
    assert response.body == b"cde"
    assert response.headers["content-range"] == "bytes 2-4/6"


def test_local_moderation_fails_closed_for_pii():
    with pytest.raises(VoiceError, match="content policy"):
        asyncio.run(LocalModerationService().check("请联系 13812345678"))


def test_media_chunk_keeps_timestamp_metadata():
    parsed = ParsedDocument(
        doc_id="doc",
        filename="meeting.mp3",
        text="第一句第二句",
        metadata={
            "transcript_segments": [
                {"text": "第一句", "start_ms": 0, "end_ms": 1000},
                {"text": "第二句", "start_ms": 1000, "end_ms": 2000},
            ]
        },
    )
    chunks = asyncio.run(chunk_document(parsed, ChunkOptions()))
    children = [chunk for chunk in chunks if chunk.metadata["kind"] == "child"]
    assert len(children) == 2
    assert children[1].metadata["media"] == {"start_ms": 1000, "end_ms": 2000}


def test_dashscope_transcription_normalizes_sentences(monkeypatch):
    provider = DashScopeVoice(base_url="https://voice.example/api/v1", api_key="test")

    async def fake_post(self, body):
        return {
            "request_id": "request-1",
            "output": {
                "choices": [
                    {
                        "message": {
                            "content": [
                                {
                                    "text": "你好世界",
                                    "sentences": [
                                        {"text": "你好", "begin_time": 0, "end_time": 500},
                                        {"text": "世界", "begin_time": 500, "end_time": 1000},
                                    ],
                                }
                            ]
                        }
                    }
                ]
            },
        }

    monkeypatch.setattr(DashScopeVoice, "_post", fake_post)
    result = asyncio.run(provider.transcribe(b"audio", filename="sample.wav"))
    assert result.text == "你好世界"
    assert [(item.start_ms, item.end_ms) for item in result.segments] == [(0, 500), (500, 1000)]


def test_dashscope_rejects_transcript_without_timestamps(monkeypatch):
    provider = DashScopeVoice(base_url="https://voice.example/api/v1", api_key="test")

    async def fake_post(self, body):
        return {"output": {"choices": [{"message": {"content": [{"text": "无时间戳"}]}}]}}

    monkeypatch.setattr(DashScopeVoice, "_post", fake_post)
    with pytest.raises(VoiceError, match="timestamps"):
        asyncio.run(provider.transcribe(b"audio", filename="sample.wav"))
