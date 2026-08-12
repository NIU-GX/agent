"""结构化切分策略及双向上下文冗余。"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Sequence
from typing import Any, Protocol

from rag.models import Chunk, ChunkOptions, ChunkStrategy, ParsedDocument


class ModelSegmenter(Protocol):
    async def split(self, text: str, max_chars: int) -> list[str]: ...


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
            (((response.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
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


async def chunk_document(
    parsed: ParsedDocument,
    options: ChunkOptions,
    *,
    model_segmenter: ModelSegmenter | None = None,
) -> list[Chunk]:
    """父块供上下文回填，子块供向量召回；所有子块保留前后双向冗余。"""
    media_segments = (
        parsed.metadata.get("transcript_segments") if isinstance(parsed.metadata, dict) else None
    )
    if isinstance(media_segments, list) and media_segments:
        return _media_chunks(parsed, media_segments)
    parent_options = options.model_copy(update={"child_size": options.parent_size})
    parents = await split_by_strategy(
        parsed.text,
        parent_options,
        model_segmenter=model_segmenter,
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
        results.append(
            Chunk(
                chunk_id=parent_id,
                doc_id=parsed.doc_id,
                text=parent_text,
                metadata={**base_metadata, "kind": "parent"},
            )
        )
        children = await split_by_strategy(
            parent_text,
            options,
            model_segmenter=model_segmenter,
        )
        enriched = add_bidirectional_overlap(
            children,
            before=options.overlap_before,
            after=options.overlap_after,
        )
        for child_index, child_text in enumerate(enriched):
            results.append(
                Chunk(
                    chunk_id=str(uuid.uuid4()),
                    doc_id=parsed.doc_id,
                    parent_id=parent_id,
                    text=child_text,
                    metadata={
                        **base_metadata,
                        "kind": "child",
                        "child_index": child_index,
                    },
                )
            )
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
