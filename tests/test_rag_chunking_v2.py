"""分片增强测试：结构感知切分、表格原子性、上下文增强。"""

from __future__ import annotations

import pytest
from rag.chunking import apply_contextual_enrichment, chunk_document
from rag.embedding import Vectorizer
from rag.models import (
    Chunk,
    ChunkOptions,
    ChunkStrategy,
    EmbeddingOptions,
    ParsedDocument,
)


def _parsed_with_sections() -> ParsedDocument:
    return ParsedDocument(
        doc_id="d1",
        filename="doc.md",
        text="占位全文，实际切分走 sections。",
        sections=[
            {"type": "title", "text": "安装", "level": 1, "page_idx": 0, "heading_path": "安装"},
            {
                "type": "text",
                "text": "安装前需要准备环境依赖与工具链。" * 6,
                "page_idx": 0,
                "heading_path": "安装",
            },
            {
                "type": "title",
                "text": "环境要求",
                "level": 2,
                "page_idx": 1,
                "heading_path": "安装 > 环境要求",
            },
            {
                "type": "text",
                "text": "运行平台需要 Python 3.12 与足够的磁盘空间。" * 6,
                "page_idx": 1,
                "heading_path": "安装 > 环境要求",
            },
        ],
        metadata={"structure": "section_tree"},
    )


@pytest.mark.asyncio
async def test_structure_aware_chunks_carry_heading_path_and_pages():
    stats: dict[str, int] = {}
    chunks = await chunk_document(
        _parsed_with_sections(),
        ChunkOptions(strategy=ChunkStrategy.SEMANTIC, child_size=200, parent_size=800),
        stats_out=stats,
    )
    children = [c for c in chunks if c.metadata["kind"] == "child"]
    assert {c.metadata["heading_path"] for c in children} == {"安装", "安装 > 环境要求"}
    assert all(c.metadata["page_start"] == c.metadata["page_end"] for c in children)
    assert stats["structure_blocks"] == 2


@pytest.mark.asyncio
async def test_table_stays_atomic_and_hard_splits_are_counted():
    small_table = "<table><tr><td>短表格</td></tr></table>"
    parsed = ParsedDocument(
        doc_id="d",
        filename="t.md",
        text="t",
        sections=[{"type": "table", "html": small_table, "page_idx": 0, "heading_path": "数据"}],
        metadata={},
    )
    stats: dict[str, int] = {}
    chunks = await chunk_document(
        parsed,
        ChunkOptions(child_size=800, parent_size=2400),
        stats_out=stats,
    )
    table_children = [c for c in chunks if c.metadata.get("table_intact") is not None]
    assert table_children and all(c.metadata["table_intact"] for c in table_children)
    assert stats.get("table_split_count", 0) == 0

    # 超限表格：硬切并计数
    big_table = "<table>" + "<tr><td>行</td></tr>" * 200 + "</table>"
    parsed_big = ParsedDocument(
        doc_id="d2",
        filename="t2.md",
        text="t",
        sections=[{"type": "table", "html": big_table, "heading_path": "大表"}],
        metadata={},
    )
    stats2: dict[str, int] = {}
    chunks2 = await chunk_document(
        parsed_big,
        ChunkOptions(child_size=300, parent_size=2400),
        stats_out=stats2,
    )
    assert stats2["table_split_count"] >= 1
    intact = [c for c in chunks2 if c.metadata.get("kind") == "child"]
    assert any(not c.metadata.get("table_intact") for c in intact)


@pytest.mark.asyncio
async def test_fixed_strategy_keeps_legacy_whole_text_behavior():
    text = "# Title\n\n" + "第一段讲解检索质量。第二段继续说明向量化策略。\n\n" * 20
    parsed_plain = ParsedDocument(doc_id="d", filename="a.md", text=text)
    chunks = await chunk_document(
        parsed_plain,
        ChunkOptions(strategy=ChunkStrategy.FIXED, child_size=160, parent_size=480),
    )
    children = [c for c in chunks if c.metadata["kind"] == "child"]
    # fixed 不做结构感知：无 heading_path 元数据
    assert children and all("heading_path" not in c.metadata for c in children)


@pytest.mark.asyncio
async def test_contextual_enrichment_writes_hint_without_changing_text():
    class _Chat:
        async def chat(self, messages, **kwargs):
            return {"choices": [{"message": {"content": "介绍系统安装要求的说明块"}}]}

    chunks = [
        Chunk(chunk_id="p1", doc_id="d", text="父块文本", metadata={"kind": "parent"}),
        Chunk(chunk_id="c1", doc_id="d", parent_id="p1", text="子块正文内容", metadata={"kind": "child"}),
    ]
    enriched = await apply_contextual_enrichment(chunks, chat=_Chat())
    child = next(c for c in chunks if c.metadata["kind"] == "child")
    assert enriched == 1
    assert child.metadata["context_hint"]
    assert child.text == "子块正文内容"  # 原文不改写


@pytest.mark.asyncio
async def test_vectorizer_prefers_hint_prefixed_embedding_input():
    captured: list[list[str]] = []

    class _Embedder:
        async def embed(self, texts, *, model=None):
            captured.append(list(texts))
            return [[1.0, 0.0] for _ in texts]

    chunks = [
        Chunk(
            chunk_id="c1",
            doc_id="d",
            text="原始正文",
            metadata={"kind": "child", "context_hint": "一行摘要"},
        ),
    ]
    await Vectorizer(_Embedder(), EmbeddingOptions(model="m"), expected_dim=2).vectorize(chunks)
    # 归一化折叠空白为单空格（既有契约）
    assert captured == [["一行摘要 原始正文"]]
    # 命中返回仍为原文本
    assert chunks[0].text == "原始正文"
