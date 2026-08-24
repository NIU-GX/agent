"""可替换的文档解析器。解析服务只返回结构化产物，不参与队列编排。"""

from __future__ import annotations

import io
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from zipfile import ZipFile

import httpx
from shared.config import settings
from shared.schemas import RagErrorCode
from voice import build_voice_service
from voice.media import MEDIA_SUFFIXES, extract_audio, probe_duration

from rag.models import ParseMode, ParseOptions


@dataclass(slots=True)
class ParseResult:
    text: str
    sections: list[dict[str, Any]] = field(default_factory=list)
    assets: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


class DocumentParser(Protocol):
    async def parse(self, raw: bytes, filename: str, options: ParseOptions) -> ParseResult: ...


class PlainTextParser:
    """低成本路径，只处理可直接提取的文本内容。

    docx 按段落样式启发式映射标题级别（heading1..9 / 标题1..9）输出 Markdown；
    其余类型无法可靠恢复结构，标记 structure=fallback。
    """

    async def parse(self, raw: bytes, filename: str, options: ParseOptions) -> ParseResult:
        lower = filename.lower()
        if lower.endswith(".docx"):
            text, structure = self._extract_docx(raw)
        else:
            text = self._extract_text(raw, filename)
            structure = "markdown" if lower.endswith((".md", ".txt")) else "fallback"
        return ParseResult(
            text=text,
            metadata={"parser": "plain-text", "structure": structure},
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
        raise ValueError(f"unsupported file type: {filename}")

    @staticmethod
    def _extract_docx(raw: bytes) -> tuple[str, str]:
        try:
            with ZipFile(io.BytesIO(raw)) as zf:
                total = sum(info.file_size for info in zf.infolist())
                compressed = max(sum(info.compress_size for info in zf.infolist()), 1)
                if total > settings.rag_max_docx_uncompressed_bytes:
                    raise ValueError("docx uncompressed content exceeds limit")
                if total / compressed > settings.rag_max_docx_compression_ratio:
                    raise ValueError("docx compression ratio exceeds limit")
                xml = zf.read("word/document.xml").decode("utf-8", errors="ignore")
        except Exception as exc:
            raise ValueError(f"docx parse failed: {exc}") from exc

        lines: list[str] = []
        heading_count = 0
        for para in re.split(r"</w:p>", xml):
            style_match = re.search(r'<w:pStyle[^>]*w:val="([^"]+)"', para)
            level = 0
            if style_match:
                level = _docx_heading_level(style_match.group(1))
            body = "".join(
                re.sub(r"<[^>]+>", "", piece)
                for piece in re.findall(r"<w:t[^>]*>(.*?)</w:t>", para, flags=re.DOTALL)
            )
            body = _unescape_xml(body).strip()
            if not body:
                continue
            if level:
                heading_count += 1
                lines.append(f"{'#' * min(level, 6)} {body}")
            else:
                lines.append(body)
        text = "\n\n".join(lines)
        # 无任何标题可恢复时按 fallback 处理，下游不做结构感知分片假设
        return text, ("markdown" if heading_count else "fallback")


def _docx_heading_level(style: str) -> int:
    match = re.search(r"(?:heading|标题)\s*([1-9])", style, flags=re.IGNORECASE)
    return int(match.group(1)) if match else 0


def _unescape_xml(value: str) -> str:
    return (
        value.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&apos;", "'")
        .replace("&amp;", "&")
    )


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
    """兼容 MinerU 同步 API 与常见服务封装，拒绝无文本的伪成功结果。

    content_list 归一化为 section 树：标题项携带 level 与 heading_path，
    表格保留结构化 HTML 并作为原子单元进入 sections 与 assets。
    """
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
    sections: list[dict[str, Any]] = []
    assets: list[dict[str, Any]] = []
    heading_stack: list[str] = []
    pages: list[int] = []
    if isinstance(content_list, list):
        for item in content_list:
            if not isinstance(item, dict):
                continue
            kind = str(item.get("type") or item.get("category") or "text")
            page_idx = item.get("page_idx")
            if isinstance(page_idx, int):
                pages.append(page_idx)
            if kind in {"image", "chart"}:
                assets.append({"type": kind, **item})
            elif kind == "table":
                html = _first_string(item, "table_body", "html", "table_html")
                entry = {"type": kind, **item}
                if html:
                    entry["html"] = html
                assets.append(entry)
                # 表格同时作为原子 section 供分片阶段保持完整性
                sections.append(
                    {
                        "type": "table",
                        "text": _first_string(item, "table_caption", "caption") or html or "",
                        "html": html,
                        "page_idx": page_idx,
                        "heading_path": " > ".join(heading_stack),
                    }
                )
            elif kind == "title":
                title_text = _first_string(item, "text", "content").strip()
                default_level = len(heading_stack) + 1
                raw_level = item.get("heading_level") or item.get("level")
                try:
                    level = min(max(int(raw_level), 1), 6) if raw_level else default_level
                except (TypeError, ValueError):
                    level = default_level
                del heading_stack[level - 1 :]
                if title_text:
                    heading_stack.append(title_text)
                sections.append(
                    {
                        "type": kind,
                        **item,
                        "level": level,
                        "heading_path": " > ".join(heading_stack),
                    }
                )
            elif kind in {"text", "list", "equation"}:
                sections.append(
                    {
                        "type": kind,
                        **item,
                        "heading_path": " > ".join(heading_stack),
                    }
                )
    metadata = {
        "parser": "mineru",
        "parse_mode": mode.value,
        "raw": result.get("_backend"),
        "structure": "section_tree" if any(s.get("type") == "title" for s in sections) else "fallback",
    }
    if pages:
        metadata["pages"] = {"min": min(pages), "max": max(pages)}
    return ParseResult(
        text=markdown,
        sections=sections,
        assets=assets,
        metadata=metadata,
    )


# ---------------------------------------------------------------------------
# 解析质量门禁
# ---------------------------------------------------------------------------


def evaluate_parse_quality(text: str) -> tuple[str, RagErrorCode | None, dict[str, Any]]:
    """空文本 / 乱码率 / 最小长度三项校验。

    返回 (quality, error_code, stats)；quality ∈ {ok, degraded}。
    是否阻断由 rag_parse_quality_strict 决定，本函数不做策略。
    """
    stats: dict[str, Any] = {"chars": len(text)}
    stripped = text.strip()
    if not stripped:
        return "degraded", RagErrorCode.PARSE_EMPTY_TEXT, stats
    garbled = garbled_ratio(stripped)
    stats["garbled_ratio"] = round(garbled, 4)
    if (
        len(stripped) < settings.rag_parse_min_chars
        or garbled > settings.rag_parse_garbled_ratio_threshold
    ):
        return "degraded", RagErrorCode.PARSE_QUALITY_DEGRADED, stats
    return "ok", None, stats


def garbled_ratio(text: str, *, sample_chars: int = 20_000) -> float:
    """非预期字符占比：控制类字符与替换符视为乱码（中英文与常规标点均合法）。"""
    sample = text[:sample_chars]
    if not sample:
        return 1.0
    bad = 0
    for char in sample:
        if char == "�":
            bad += 1
            continue
        category = unicodedata.category(char)
        if category.startswith("C") and char not in "\n\r\t":
            bad += 1
    return bad / len(sample)


def _first_string(data: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = data.get(key)
        if isinstance(value, str):
            return value
    return ""
