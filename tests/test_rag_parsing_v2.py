"""解析增强测试：section 树、docx 启发式标题、质量门禁、VLM caption。"""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from rag.models import IngestOptions, ParseMode, ParseOptions, QueueMessage
from rag.parsing import (
    PlainTextParser,
    evaluate_parse_quality,
    normalize_mineru_result,
)
from rag.pipeline.stages import STAGE_REGISTRY, StageContext
from shared.errors import StageError
from shared.schemas import RagErrorCode, RagStage


def _mineru_payload(content_list: list[dict]) -> dict:
    return {
        "markdown": "# 手册\n\n正文内容足够长以通过质量校验，这里补充更多字符。",
        "content_list": content_list,
    }


def test_mineru_sections_carry_heading_path_and_pages():
    result = normalize_mineru_result(
        _mineru_payload(
            [
                {"type": "title", "text": "安装", "page_idx": 0},
                {"type": "title", "text": "环境要求", "page_idx": 1},
                {"type": "text", "text": "需要 Python 3.12", "page_idx": 1},
                {"type": "table", "table_body": "<table><tr><td>a</td></tr></table>", "page_idx": 1},
            ]
        ),
        mode=ParseMode.MULTIMODAL,
    )
    titles = [s for s in result.sections if s.get("type") == "title"]
    assert titles[0]["heading_path"] == "安装"
    assert titles[1]["heading_path"] == "安装 > 环境要求"
    table = next(s for s in result.sections if s.get("type") == "table")
    assert table["html"].startswith("<table>")
    assert table["heading_path"] == "安装 > 环境要求"
    assert result.metadata["structure"] == "section_tree"
    assert result.metadata["pages"] == {"min": 0, "max": 1}
    # 表格同时进入 assets 且保留结构化 HTML
    assert any(a.get("type") == "table" and a.get("html") for a in result.assets)


def test_docx_paragraph_styles_map_to_markdown_headings():
    xml_parts = [
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>产品介绍</w:t></w:r></w:p>',
        "<w:p><w:r><w:t>本产品用于企业问答。</w:t></w:r></w:p>",
        '<w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>安装</w:t></w:r></w:p>',
    ]
    document_xml = (
        '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        + "".join(f"{part}</w:p>" for part in xml_parts)
        + "</w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("word/document.xml", document_xml)

    text, structure = PlainTextParser._extract_docx(buffer.getvalue())
    assert "# 产品介绍" in text
    assert "## 安装" in text
    assert structure == "markdown"

    # 无标题样式时标记 fallback
    plain_xml = '<w:document><w:p><w:r><w:t>只有正文</w:t></w:r></w:p></w:document>'
    plain_buffer = io.BytesIO()
    with zipfile.ZipFile(plain_buffer, "w") as zf:
        zf.writestr("word/document.xml", plain_xml)
    text2, structure2 = PlainTextParser._extract_docx(plain_buffer.getvalue())
    assert "只有正文" in text2
    assert structure2 == "fallback"


def test_parse_quality_gate_flags_empty_and_garbled():
    quality, code, stats = evaluate_parse_quality("")
    assert quality == "degraded" and code == RagErrorCode.PARSE_EMPTY_TEXT

    garbled = "abc����\x01\x02\x03\x04" * 10
    quality, code, stats = evaluate_parse_quality(garbled)
    assert quality == "degraded" and code == RagErrorCode.PARSE_QUALITY_DEGRADED
    assert "garbled_ratio" in stats

    ok_text = "这是一段正常的企业知识库中文文本，包含标点与 English words。"
    quality, code, _ = evaluate_parse_quality(ok_text)
    assert quality == "ok" and code is None


@pytest.mark.asyncio
async def test_strict_quality_gate_blocks_pipeline(monkeypatch):
    from rag.parsing import ParseResult
    from shared.config import settings as app_settings

    monkeypatch.setattr(app_settings, "rag_parse_quality_strict", True)

    class _Store:
        values: dict[str, bytes] = {}

        async def get_bytes(self, key: str) -> bytes:
            return b"%PDF-fake"

        async def put_bytes(self, key: str, data: bytes, content_type: str = "") -> None:
            self.values[key] = data

    class _Status:
        async def set_document_status(self, *a, **k) -> None:
            return None

        async def set_job_stage(self, *a, **k) -> None:
            return None

    class _Parser:
        async def parse(self, raw: bytes, filename: str, options) -> ParseResult:
            return ParseResult(text="")

    msg = QueueMessage(
        job_id="jq",
        doc_id="dq",
        document_version_id="vq",
        stage=RagStage.PARSE,
        payload_ref="raw/x.pdf",
        options=IngestOptions(parse=ParseOptions(mode=ParseMode.TEXT)),
    )
    ctx = StageContext(msg=msg, store=_Store(), status=_Status(), parser=_Parser())
    with pytest.raises(StageError) as excinfo:
        await STAGE_REGISTRY[RagStage.PARSE].run(ctx)
    assert excinfo.value.code == RagErrorCode.PARSE_EMPTY_TEXT


@pytest.mark.asyncio
async def test_degraded_quality_recorded_without_blocking(monkeypatch):
    from rag.parsing import ParseResult
    from shared.config import settings as app_settings

    monkeypatch.setattr(app_settings, "rag_parse_quality_strict", False)

    class _Store:
        def __init__(self) -> None:
            self.values: dict[str, bytes] = {}

        async def get_bytes(self, key: str) -> bytes:
            return b"x"

        async def put_bytes(self, key: str, data: bytes, content_type: str = "") -> None:
            self.values[key] = data

    class _Status:
        async def set_document_status(self, *a, **k) -> None:
            return None

        async def set_job_stage(self, *a, **k) -> None:
            return None

    class _Parser:
        async def parse(self, raw: bytes, filename: str, options) -> ParseResult:
            return ParseResult(text="短")

    msg = QueueMessage(
        job_id="jd",
        doc_id="dd",
        document_version_id="vd",
        stage=RagStage.PARSE,
        payload_ref="raw/x.md",
        options=IngestOptions(),
    )
    store = _Store()
    ctx = StageContext(msg=msg, store=store, status=_Status(), parser=_Parser())
    artifact = await STAGE_REGISTRY[RagStage.PARSE].run(ctx)
    assert artifact.stats["parse_quality"] == "degraded"
    assert artifact.error_code == RagErrorCode.PARSE_QUALITY_DEGRADED.value
    parsed = json.loads(store.values[artifact.payload_ref])
    assert parsed["metadata"]["parse_quality"] == "degraded"


@pytest.mark.asyncio
async def test_vlm_caption_disabled_by_default_and_enabled_writes_metadata(monkeypatch):
    from rag.parsing import ParseResult
    from shared.config import settings as app_settings

    class _Store:
        def __init__(self) -> None:
            self.values: dict[str, bytes] = {}

        async def get_bytes(self, key: str) -> bytes:
            return self.values[key]

        async def put_bytes(self, key: str, data: bytes, content_type: str = "") -> None:
            self.values[key] = data

    class _Status:
        async def set_document_status(self, *a, **k) -> None:
            return None

        async def set_job_stage(self, *a, **k) -> None:
            return None

    class _Chat:
        def __init__(self) -> None:
            self.calls = 0

        async def chat(self, messages, **kwargs):
            self.calls += 1
            return {"choices": [{"message": {"content": "一张架构示意图"}}]}

    class _Parser:
        async def parse(self, raw: bytes, filename: str, options) -> ParseResult:
            return ParseResult(
                text="含图文档的正文内容，长度足以通过质量门禁校验流程。",
                assets=[{"type": "image", "page_idx": 0, "object_key": "assets/v1/0.png"}],
                metadata={"parser": "plain-text"},
            )

    store = _Store()
    store.values["raw/x.pdf"] = b"%PDF-fake"
    # 解析器声明的图片资产已回存对象存储
    store.values["assets/v1/0.png"] = b"\x89PNG-fake"

    def _make_msg() -> QueueMessage:
        return QueueMessage(
            job_id="jc",
            doc_id="dc",
            document_version_id="vc",
            stage=RagStage.PARSE,
            payload_ref="raw/x.pdf",
            options=IngestOptions(),
        )

    chat = _Chat()

    # 默认关闭：不发起任何 vision 请求
    monkeypatch.setattr(app_settings, "rag_vlm_caption_enabled", False)
    ctx = StageContext(msg=_make_msg(), store=store, status=_Status(), parser=_Parser(), chat=chat)
    artifact_off = await STAGE_REGISTRY[RagStage.PARSE].run(ctx)
    parsed_off = json.loads(store.values[artifact_off.payload_ref])
    assert chat.calls == 0
    assert "caption" not in parsed_off["assets"][0]

    # 开启：caption 写入资产元数据
    monkeypatch.setattr(app_settings, "rag_vlm_caption_enabled", True)
    chat2 = _Chat()
    ctx2 = StageContext(msg=_make_msg(), store=store, status=_Status(), parser=_Parser(), chat=chat2)
    artifact_on = await STAGE_REGISTRY[RagStage.PARSE].run(ctx2)
    parsed_on = json.loads(store.values[artifact_on.payload_ref])
    assert chat2.calls == 1
    assert parsed_on["assets"][0]["caption"] == "一张架构示意图"


@pytest.mark.asyncio
async def test_assets_stored_to_object_store_when_base_url_configured(monkeypatch):
    """配置 RAG_MINERU_ASSET_BASE_URL 时，图片资产回存 MinIO 并记录 object_key。"""
    from unittest.mock import AsyncMock, MagicMock, patch

    from rag.parsing import ParseResult
    from shared.config import settings as app_settings

    monkeypatch.setattr(app_settings, "rag_mineru_asset_base_url", "http://mineru-fake")

    class _Store:
        def __init__(self) -> None:
            self.values: dict[str, bytes] = {}

        async def get_bytes(self, key: str) -> bytes:
            return self.values[key]

        async def put_bytes(self, key: str, data: bytes, content_type: str = "") -> None:
            self.values[key] = data

    class _Status:
        async def set_document_status(self, *a, **k) -> None:
            return None

        async def set_job_stage(self, *a, **k) -> None:
            return None

    class _Parser:
        async def parse(self, raw: bytes, filename: str, options) -> ParseResult:
            return ParseResult(
                text="带图文档正文，长度足以通过质量门禁校验流程。",
                assets=[{"type": "image", "page_idx": 0, "path": "images/0.png"}],
                metadata={"parser": "fake"},
            )

    fake_response = MagicMock()
    fake_response.content = b"png-bytes"
    fake_response.raise_for_status = lambda: None
    fake_client = MagicMock()
    fake_client.get = AsyncMock(return_value=fake_response)
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)

    store = _Store()
    store.values["raw/x.pdf"] = b"%PDF-fake"
    msg = QueueMessage(
        job_id="ja",
        doc_id="da",
        document_version_id="va",
        stage=RagStage.PARSE,
        payload_ref="raw/x.pdf",
        options=IngestOptions(),
    )
    ctx = StageContext(msg=msg, store=store, status=_Status(), parser=_Parser())
    with patch("rag.pipeline.stages.httpx.AsyncClient", return_value=fake_client):
        artifact = await STAGE_REGISTRY[RagStage.PARSE].run(ctx)

    assert artifact.stats["stored_assets"] == 1
    stored_key = artifact.payload_ref
    parsed = json.loads(store.values[stored_key])
    assert parsed["assets"][0]["object_key"].startswith("assets/va/")
    assert store.values[parsed["assets"][0]["object_key"]] == b"png-bytes"


def test_parsed_document_model_roundtrip_with_assets():
    from rag.models import ParsedDocument

    parsed = ParsedDocument(
        doc_id="d",
        filename="f",
        text="t",
        assets=[{"type": "image", "page_idx": 0, "caption": "c", "object_key": "k"}],
    )
    assert ParsedDocument.model_validate_json(parsed.model_dump_json()).assets[0]["caption"] == "c"
