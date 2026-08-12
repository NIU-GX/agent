"""可替换的文档解析器。解析服务只返回结构化产物，不参与队列编排。"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from zipfile import ZipFile

import httpx

from shared.config import settings

from rag.models import ParseMode, ParseOptions
from voice import build_voice_service
from voice.media import MEDIA_SUFFIXES, extract_audio, probe_duration


@dataclass(slots=True)
class ParseResult:
    text: str
    sections: list[dict[str, Any]] = field(default_factory=list)
    assets: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class DocumentParser(Protocol):
    async def parse(self, raw: bytes, filename: str, options: ParseOptions) -> ParseResult: ...


class PlainTextParser:
    """低成本路径，只处理可直接提取的文本内容。"""

    async def parse(self, raw: bytes, filename: str, options: ParseOptions) -> ParseResult:
        return ParseResult(
            text=self._extract_text(raw, filename),
            metadata={"parser": "plain-text"},
        )

    @staticmethod
    def _extract_text(raw: bytes, filename: str) -> str:
        lower = filename.lower()
        if lower.endswith((".md", ".txt", ".json", ".csv", ".log")):
            return raw.decode("utf-8", errors="ignore")
        if lower.endswith((".html", ".htm")):
            text = raw.decode("utf-8", errors="ignore")
            text = re.sub(r"(?is)<script.*?>.*?</script>", " ", text)
            text = re.sub(r"(?is)<style.*?>.*?</style>", " ", text)
            text = re.sub(r"(?s)<[^>]+>", " ", text)
            return re.sub(r"\s+", " ", text).strip()
        if lower.endswith(".pdf"):
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw))
            if len(reader.pages) > settings.rag_max_pdf_pages:
                raise ValueError(f"pdf page count exceeds {settings.rag_max_pdf_pages}")
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
            if not text.strip():
                raise ValueError("pdf has no extractable text; use parse mode 'ocr'")
            return text
        if lower.endswith(".docx"):
            try:
                with ZipFile(io.BytesIO(raw)) as zf:
                    total = sum(info.file_size for info in zf.infolist())
                    compressed = max(sum(info.compress_size for info in zf.infolist()), 1)
                    if total > settings.rag_max_docx_uncompressed_bytes:
                        raise ValueError("docx uncompressed content exceeds limit")
                    if total / compressed > settings.rag_max_docx_compression_ratio:
                        raise ValueError("docx compression ratio exceeds limit")
                    xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
                return re.sub(r"<[^>]+>", " ", xml)
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"docx parse failed: {exc}") from exc
        raise ValueError(f"unsupported file type: {filename}")


class MinerUParser:
    """MinerU FastAPI 适配器，保留 Markdown、页面及图片/表格元数据。"""

    def __init__(self, *, base_url: str, timeout_seconds: int | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds or settings.rag_mineru_timeout_seconds

    async def parse(self, raw: bytes, filename: str, options: ParseOptions) -> ParseResult:
        if not self.base_url:
            raise RuntimeError("MINERU_API_URL is required for multimodal or ocr parsing")
        method = "ocr" if options.mode == ParseMode.OCR else "auto"
        params = {
            "method": method,
            "lang": options.language,
            "image_analysis": str(options.extract_images).lower(),
        }
        files = {"file": (Path(filename).name, raw, "application/octet-stream")}
        timeout = httpx.Timeout(self.timeout_seconds, connect=15.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(
                f"{self.base_url}/file_parse",
                params=params,
                files=files,
            )
            response.raise_for_status()
            payload = response.json()
        return normalize_mineru_result(payload, mode=options.mode)


class MediaParser:
    """FFmpeg-backed audio/video extraction followed by the configured ASR port."""

    async def parse(self, raw: bytes, filename: str, options: ParseOptions) -> ParseResult:
        if Path(filename).suffix.lower() not in MEDIA_SUFFIXES:
            raise ValueError(f"unsupported media type: {filename}")
        duration_ms = int(await probe_duration(raw, filename) * 1000)
        audio, audio_name = await extract_audio(raw, filename)
        language = "auto" if options.language == "ch" else options.language
        transcript = await build_voice_service().transcriber.transcribe(
            audio, filename=audio_name, language=language
        )
        sections = [
            {
                "type": "transcript",
                "text": item.text,
                "start_ms": item.start_ms,
                "end_ms": item.end_ms,
            }
            for item in transcript.segments
        ]
        return ParseResult(
            text=transcript.text,
            sections=sections,
            metadata={
                "parser": "voice",
                "duration_ms": duration_ms,
                "transcript_segments": sections,
                "asr_model": transcript.model or "",
            },
        )


def parser_for(options: ParseOptions) -> DocumentParser:
    if options.mode == ParseMode.MEDIA:
        return MediaParser()
    if options.mode == ParseMode.TEXT:
        return PlainTextParser()
    return MinerUParser(base_url=settings.rag_mineru_api_url)


def normalize_mineru_result(payload: Any, *, mode: ParseMode) -> ParseResult:
    """兼容 MinerU 同步 API 与常见服务封装，拒绝无文本的伪成功结果。"""
    if not isinstance(payload, dict):
        raise ValueError("MinerU returned an invalid response")
    result = payload
    for key in ("result", "data"):
        if isinstance(payload.get(key), dict):
            result = payload[key]
            break
    markdown = _first_string(
        result,
        "markdown",
        "md_content",
        "content",
        "full_md",
    )
    if not markdown and isinstance(result.get("results"), list):
        markdown = "\n\n".join(
            _first_string(item, "markdown", "md_content", "content")
            for item in result["results"]
            if isinstance(item, dict)
        )
    if not markdown.strip():
        raise ValueError("MinerU completed without extractable markdown")

    content_list = result.get("content_list") or result.get("content_list_v2") or []
    sections, assets = [], []
    if isinstance(content_list, list):
        for item in content_list:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type") or item.get("category") or "text")
            if kind in {"image", "chart", "table"}:
                assets.append({"type": kind, **item})
            elif kind in {"title", "text", "list", "equation"}:
                sections.append({"type": kind, **item})
    return ParseResult(
        text=markdown,
        sections=sections,
        assets=assets,
        metadata={
            "parser": "mineru",
            "parse_mode": mode.value,
            "raw": result.get("_backend"),
        },
    )


def _first_string(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str):
            return value
    return ""
