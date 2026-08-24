"""结构化切分策略及双向上下文冗余。"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from rag.models import Chunk, ChunkOptions, ChunkStrategy, ParsedDocument


class ModelSegmenter(Protocol):
    async def split(self, text: str, max_chars: int) -> list[str]: ...


class ChatClient(Protocol):
    async def chat(self, messages: list[dict[str, Any]], **kwargs: Any) -> dict[str, Any]: ...


class ObjectStoreCache(Protocol):
    async def get_bytes(self, key: str) -> bytes: ...

    async def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None: ...


class LLMModelSegmenter:
    """要求模型只返回字符边界，避免模型改写原文导致无法溯源。"""

    def __init__(self, chat_client: Any) -> None:
        self.chat_client = chat_client

    async def split(self, text: str, max_chars: int) -> list[str]:
        if len(text) <= max_chars:
            return [text]
        prompt = (
            "Split the source document into coherent RAG chunks. Return JSON only: "
            '{"ends":[integer,...]}. Each integer is an exclusive character offset in the '
            f"source, must be increasing, and each chunk must be <= {max_chars} characters. "
            "Do not rewrite source text.\nSOURCE:\n" + text
        )
        response = await self.chat_client.chat(
            [
                {"role": "system", "content": "You return valid JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
        )
        content = str(
            ((response.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        )
        try:
            ends = json.loads(_json_object(content)).get("ends", [])
            return _segments_from_ends(text, ends, max_chars)
        except (TypeError, ValueError, json.JSONDecodeError):
            return semantic_segments(text, max_chars=max_chars, threshold=0.18)


def fixed_segments(text: str, max_chars: int) -> list[str]:
    return [
        text[index : index + max_chars].strip()
        for index in range(0, len(text), max_chars)
        if text[index : index + max_chars].strip()
    ]


def semantic_segments(text: str, *, max_chars: int, threshold: float) -> list[str]:
    """轻量 NLP 语义切分：句子边界 + 相邻单元词项相似度，零外部模型依赖。"""
    units = sentence_units(text)
    if not units:
        return []
    output, current = [], ""
    previous = ""
    for unit in units:
        candidate = f"{current}\n{unit}".strip() if current else unit
        should_break = bool(current) and (
            len(candidate) > max_chars
            or (len(current) >= max_chars // 2 and lexical_similarity(previous, unit) < threshold)
        )
        if should_break:
            output.append(current)
            current = unit
        else:
            current = candidate
        previous = unit
    if current:
        output.append(current)
    return _split_oversize(output, max_chars)


def molecule_segments(text: str, max_chars: int) -> list[str]:
    """分子分段：保留标题/段落/列表/表格等原子单元，按语义层级聚合。"""
    atoms = markdown_atoms(text)
    if not atoms:
        return []
    output, current = [], ""
    for atom in atoms:
        if len(atom) > max_chars:
            if current:
                output.append(current)
                current = ""
            output.extend(semantic_segments(atom, max_chars=max_chars, threshold=0.0))
            continue
        candidate = f"{current}\n\n{atom}".strip() if current else atom
        if current and len(candidate) > max_chars:
            output.append(current)
            current = atom
        else:
            current = candidate
    if current:
        output.append(current)
    return output


async def split_by_strategy(
    text: str,
    options: ChunkOptions,
    *,
    model_segmenter: ModelSegmenter | None = None,
) -> list[str]:
    if options.strategy == ChunkStrategy.FIXED:
        return fixed_segments(text, options.child_size)
    if options.strategy == ChunkStrategy.SEMANTIC:
        return semantic_segments(
            text,
            max_chars=options.child_size,
            threshold=options.semantic_threshold,
        )
    if options.strategy == ChunkStrategy.MOLECULE:
        return molecule_segments(text, options.child_size)
    if model_segmenter is None:
        raise ValueError("model chunking requires a ModelSegmenter")
    return await model_segmenter.split(text, options.child_size)


@dataclass(slots=True)
class StructureBlock:
    """结构感知分片的原子区块：来自解析产出的 section 树。"""

    text: str
    heading_path: str = ""
    page_start: int | None = None
    page_end: int | None = None
    is_table: bool = False


def structure_blocks(parsed: ParsedDocument) -> list[StructureBlock]:
    """从 ParsedDocument.sections 构建区块；无结构信息时返回空列表。

    相邻同标题路径的文本项合并为一个区块；表格独立成区块保证原子性。
    """
    sections = [item for item in (parsed.sections or []) if isinstance(item, dict)]
    if not any(item.get("heading_path") for item in sections):
        return []
    blocks: list[StructureBlock] = []
    buffer: list[str] = []
    current_path = ""
    current_pages: list[int] = []

    def _flush() -> None:
        nonlocal buffer, current_pages
        text = "\n\n".join(part for part in buffer if part.strip())
        if text.strip():
            blocks.append(
                StructureBlock(
                    text=text,
                    heading_path=current_path,
                    page_start=min(current_pages) if current_pages else None,
                    page_end=max(current_pages) if current_pages else None,
                )
            )
        buffer, current_pages = [], []

    for item in sections:
        kind = str(item.get("type") or "text")
        path = str(item.get("heading_path") or "")
        page_idx = item.get("page_idx")
        page_value = page_idx if isinstance(page_idx, int) else None
        if kind == "table":
            _flush()
            html = item.get("html") or item.get("text") or ""
            blocks.append(
                StructureBlock(
                    text=str(html),
                    heading_path=path,
                    page_start=page_value,
                    page_end=page_value,
                    is_table=True,
                )
            )
            continue
        if path != current_path:
            _flush()
            current_path = path
        body = str(item.get("text") or "")
        title_level = item.get("level")
        if kind == "title" and isinstance(title_level, int) and body:
            buffer.append(f"{'#' * min(title_level, 6)} {body}")
        elif body:
            buffer.append(body)
        if page_value is not None:
            current_pages.append(page_value)
    _flush()
    return blocks


async def chunk_document(
    parsed: ParsedDocument,
    options: ChunkOptions,
    *,
    model_segmenter: ModelSegmenter | None = None,
    stats_out: dict[str, int] | None = None,
) -> list[Chunk]:
    """父块供上下文回填，子块供向量召回；所有子块保留前后双向冗余。

    有结构信息且策略非 fixed 时按 section 树区块切分，子块携带 heading_path
    与页码定位，表格保持原子（超限硬切计入 table_split_count）；
    fixed 与无结构输入保持全文行为不变。
    """
    media_segments = (
        parsed.metadata.get("transcript_segments") if isinstance(parsed.metadata, dict) else None
    )
    if isinstance(media_segments, list) and media_segments:
        return _media_chunks(parsed, media_segments)

    blocks = structure_blocks(parsed)
    use_structure = bool(blocks) and options.strategy != ChunkStrategy.FIXED

    async def split_children(parent_text: str, block: StructureBlock | None) -> list[str]:
        if block is not None and block.is_table:
            # 表格原子性：≤ child_size 整块保留；超限硬切并计数
            if len(parent_text) <= options.child_size:
                return [parent_text]
            if stats_out is not None:
                stats_out["table_split_count"] = stats_out.get("table_split_count", 0) + 1
            return fixed_segments(parent_text, options.child_size)
        return await split_by_strategy(parent_text, options, model_segmenter=model_segmenter)

    async def build(base_text: str, block: StructureBlock | None) -> list[Chunk]:
        parent_options = options.model_copy(update={"child_size": options.parent_size})
        if block is not None and block.is_table:
            parents = [block.text]
        else:
            parents = await split_by_strategy(
                base_text, parent_options, model_segmenter=model_segmenter
            )
        results: list[Chunk] = []
        for parent_index, parent_text in enumerate(parents):
            parent_id = str(uuid.uuid4())
            base_metadata = {
                **parsed.metadata,
                "filename": parsed.filename,
                "source": parsed.filename,
                "chunk_strategy": options.strategy.value,
                "parent_index": parent_index,
            }
            if block is not None:
                base_metadata["heading_path"] = block.heading_path
                if block.page_start is not None:
                    base_metadata["page_start"] = block.page_start
                if block.page_end is not None:
                    base_metadata["page_end"] = block.page_end
            results.append(
                Chunk(
                    chunk_id=parent_id,
                    doc_id=parsed.doc_id,
                    text=parent_text,
                    metadata={**base_metadata, "kind": "parent"},
                )
            )
            children = await split_children(parent_text, block)
            enriched = add_bidirectional_overlap(
                children,
                before=options.overlap_before,
                after=options.overlap_after,
            )
            for child_index, child_text in enumerate(enriched):
                metadata = {
                    **base_metadata,
                    "kind": "child",
                    "child_index": child_index,
                }
                if block is not None and block.is_table:
                    metadata["table_intact"] = len(children) == 1
                results.append(
                    Chunk(
                        chunk_id=str(uuid.uuid4()),
                        doc_id=parsed.doc_id,
                        parent_id=parent_id,
                        text=child_text,
                        metadata=metadata,
                    )
                )
        return results

    if not use_structure:
        return await build(parsed.text, None)

    results: list[Chunk] = []
    oversized = 0
    for block in blocks:
        if len(block.text) > options.parent_size:
            oversized += 1
        results.extend(await build(block.text, block))
    if stats_out is not None:
        stats_out["structure_blocks"] = len(blocks)
        stats_out["oversized_blocks"] = oversized
    return results


def _media_chunks(parsed: ParsedDocument, segments: list[dict[str, Any]]) -> list[Chunk]:
    """Keep ASR sentence timing through parent/child chunks for playable citations."""
    results: list[Chunk] = []
    for index, segment in enumerate(segments):
        text = str(segment.get("text") or "").strip()
        if not text:
            continue
        start_ms, end_ms = int(segment.get("start_ms") or 0), int(segment.get("end_ms") or 0)
        parent_id = str(uuid.uuid4())
        metadata = {
            **parsed.metadata,
            "filename": parsed.filename,
            "source": parsed.filename,
            "media": {"start_ms": start_ms, "end_ms": end_ms},
            "parent_index": index,
        }
        results.append(
            Chunk(
                chunk_id=parent_id,
                doc_id=parsed.doc_id,
                text=text,
                metadata={**metadata, "kind": "parent"},
            )
        )
        results.append(
            Chunk(
                chunk_id=str(uuid.uuid4()),
                doc_id=parsed.doc_id,
                parent_id=parent_id,
                text=text,
                metadata={**metadata, "kind": "child", "child_index": 0},
            )
        )
    return results


def parent_child_chunk(
    parsed: ParsedDocument,
    *,
    child_size: int,
    child_overlap: int,
    parent_size: int,
) -> list[Chunk]:
    """旧调用面的同步兼容函数，默认走固定切分。"""
    parents = fixed_segments(parsed.text, parent_size)
    results: list[Chunk] = []
    for parent_text in parents:
        parent_id = str(uuid.uuid4())
        base = {**parsed.metadata, "filename": parsed.filename, "source": parsed.filename}
        results.append(
            Chunk(
                chunk_id=parent_id,
                doc_id=parsed.doc_id,
                text=parent_text,
                metadata={**base, "kind": "parent"},
            )
        )
        children = add_bidirectional_overlap(
            fixed_segments(parent_text, child_size),
            before=child_overlap,
            after=0,
        )
        for child_text in children:
            results.append(
                Chunk(
                    chunk_id=str(uuid.uuid4()),
                    doc_id=parsed.doc_id,
                    parent_id=parent_id,
                    text=child_text,
                    metadata={**base, "kind": "child"},
                )
            )
    return results


def add_bidirectional_overlap(parts: Sequence[str], *, before: int, after: int) -> list[str]:
    """当前块保留上块尾部和下块头部，边界信息双向可见。"""
    output: list[str] = []
    for index, part in enumerate(parts):
        prefix = parts[index - 1][-before:] if before and index else ""
        suffix = parts[index + 1][:after] if after and index + 1 < len(parts) else ""
        output.append("\n".join(item for item in (prefix, part, suffix) if item).strip())
    return output


def markdown_atoms(text: str) -> list[str]:
    blocks = re.split(r"\n\s*\n", text.strip())
    return [block.strip() for block in blocks if block.strip()]


def sentence_units(text: str) -> list[str]:
    units = re.findall(r"[^。！？!?\n]+[。！？!?]?|[^\n]+$", text)
    return [unit.strip() for unit in units if unit.strip()]


def lexical_similarity(left: str, right: str) -> float:
    def terms(value: str) -> set[str]:
        words = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]", value.lower())
        return set(words)

    a, b = terms(left), terms(right)
    return len(a & b) / len(a | b) if a and b else 0.0


def _split_oversize(parts: Sequence[str], max_chars: int) -> list[str]:
    return [item for part in parts for item in fixed_segments(part, max_chars)]


async def apply_contextual_enrichment(
    chunks: list[Chunk],
    *,
    chat: ChatClient,
    store: ObjectStoreCache | None = None,
    cache_key: str | None = None,
) -> int:
    """为子块生成一行上下文摘要写入 metadata.context_hint（原文不改写）。

    结果按 cache_key 缓存于对象存储，重跑不重复计费；单条失败跳过不阻断。
    返回成功生成 hint 的子块数。
    """
    children = [chunk for chunk in chunks if chunk.metadata.get("kind") == "child"]
    if not children:
        return 0

    cached: dict[str, str] = {}
    if store is not None and cache_key:
        try:
            cached = json.loads((await store.get_bytes(cache_key)).decode("utf-8"))
        except Exception:  # noqa: BLE001 — 无缓存或损坏缓存都视为空
            cached = {}

    enriched = 0
    for chunk in children:
        text = str(chunk.text or "").strip()
        if not text:
            continue
        digest = uuid.uuid5(uuid.NAMESPACE_URL, f"{cache_key}:{text}").hex[:16]
        hint = cached.get(digest)
        if not hint:
            heading = str(chunk.metadata.get("heading_path") or "")
            prompt = (
                "用一句不超过100字的中文概括以下文本块在文档中的上下文主题，"
                "只输出这一句话。\n"
                + (f"所属章节：{heading}\n" if heading else "")
                + f"文本块：\n{text[:1200]}"
            )
            try:
                body = await chat.chat(
                    [
                        {"role": "system", "content": "You return one Chinese sentence only."},
                        {"role": "user", "content": prompt},
                    ],
                    temperature=0.0,
                )
                hint = str(
                    (((body.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
                ).strip()
            except Exception:  # noqa: BLE001 — enrichment 尽力而为
                continue
        if not hint:
            continue
        chunk.metadata["context_hint"] = hint[:200]
        cached[digest] = hint
        enriched += 1

    if store is not None and cache_key and cached:
        await store.put_bytes(cache_key, json.dumps(cached, ensure_ascii=False).encode("utf-8"))
    return enriched


def embedding_input_text(chunk: Chunk) -> str:
    """向量化输入：有 context_hint 时前置摘要；命中返回仍为原文本。"""
    hint = str(chunk.metadata.get("context_hint") or "")
    return f"{hint}\n{chunk.text}" if hint else chunk.text


def _segments_from_ends(text: str, ends: Any, max_chars: int) -> list[str]:
    if not isinstance(ends, list):
        raise ValueError("model ends must be a list")
    offsets = [int(end) for end in ends]
    if not offsets or offsets[-1] != len(text) or offsets != sorted(set(offsets)):
        raise ValueError("model ends are invalid")
    start, output = 0, []
    for end in offsets:
        if end <= start or end - start > max_chars:
            raise ValueError("model chunk size is invalid")
        output.append(text[start:end].strip())
        start = end
    return [part for part in output if part]


def _json_object(value: str) -> str:
    match = re.search(r"\{.*\}", value, flags=re.DOTALL)
    if not match:
        raise ValueError("no JSON object")
    return match.group(0)
