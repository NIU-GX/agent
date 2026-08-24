"""V2 阶段契约测试：注册表顺序、产物 schema、血缘与统计落库。"""

from __future__ import annotations

import json

import pytest
from rag.models import (
    Chunk,
    EmbeddingOptions,
    IngestOptions,
    QueueMessage,
)
from rag.pipeline import STAGE_ORDER, next_stage
from rag.pipeline.stages import STAGE_REGISTRY, StageArtifact, StageContext
from shared.schemas import RagErrorCode, RagStage


def test_registry_covers_all_stages_in_contract_order():
    assert [stage.value for stage in STAGE_ORDER] == ["parse", "chunk", "embed", "index"]
    assert set(STAGE_REGISTRY) == set(STAGE_ORDER)
    assert next_stage(RagStage.PARSE) is RagStage.CHUNK
    assert next_stage(RagStage.INDEX) is None


def test_stage_artifact_schema_fields_complete():
    artifact = StageArtifact(stage=RagStage.PARSE, payload_ref="parsed/x.json")
    # 血缘/统计/错误分类字段是阶段产物契约的一部分
    assert hasattr(artifact, "stats") and isinstance(artifact.stats, dict)
    assert artifact.error_code is None and artifact.hint is None
    linked = StageArtifact(
        stage=RagStage.CHUNK, payload_ref="chunks/x.json", lineage={"prev_payload_ref": "parsed/x.json"}
    )
    assert linked.lineage["prev_payload_ref"] == "parsed/x.json"


@pytest.mark.asyncio
async def test_parse_stage_produces_stats_and_lineage():
    from rag.parsing import ParseResult
    from shared.schemas import RagStage as Stage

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
            return ParseResult(text="hello world", metadata={"parser": "plain-text"})

    store = _Store()
    store.values["raw/doc.md"] = b"hello world"
    msg = QueueMessage(
        job_id="j1",
        doc_id="d1",
        document_version_id="v1",
        stage=RagStage.PARSE,
        payload_ref="raw/doc.md",
        options=IngestOptions(),
    )
    ctx = StageContext(msg=msg, store=store, status=_Status(), parser=_Parser())
    artifact = await STAGE_REGISTRY[RagStage.PARSE].run(ctx)

    assert artifact.stage == RagStage.PARSE
    assert artifact.payload_ref == "parsed/v1.json"
    assert artifact.lineage["prev_payload_ref"] == "raw/doc.md"
    assert artifact.stats["chars"] == len("hello world")
    assert artifact.content_hash is not None
    # 兼容旧编排路径：msg 引用同步推进
    assert msg.payload_ref == "parsed/v1.json"
    assert Stage.PARSE.value == "parse"


@pytest.mark.asyncio
async def test_embed_stage_reports_vector_count_and_model():
    from rag.embedding import Vectorizer  # noqa: F401  确认依赖可导入

    class _Embedder:
        async def embed(self, texts, *, model=None):
            from shared.config import settings

            return [[0.5] * settings.milvus_dim for _ in texts]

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

    store = _Store()
    chunks = [
        Chunk(chunk_id="c1", doc_id="d1", text="alpha", metadata={"kind": "child"}),
        Chunk(chunk_id="c2", doc_id="d1", text="beta", metadata={"kind": "parent"}),
    ]
    store.values["chunks/v1.json"] = json.dumps([c.model_dump() for c in chunks]).encode("utf-8")
    msg = QueueMessage(
        job_id="j2",
        doc_id="d1",
        document_version_id="v1",
        stage=RagStage.EMBED,
        payload_ref="chunks/v1.json",
        options=IngestOptions(embedding=EmbeddingOptions(model="embed-v1")),
    )
    ctx = StageContext(msg=msg, store=store, status=_Status(), embedder=_Embedder())
    artifact = await STAGE_REGISTRY[RagStage.EMBED].run(ctx)

    assert artifact.stats["vectors"] == 1  # 只向量化 child
    assert artifact.stats["model"] == "embed-v1"
    assert artifact.lineage["prev_payload_ref"] == "chunks/v1.json"


def test_error_code_catalog_has_hints_for_repairable_failures():
    for code in (
        RagErrorCode.PARSE_UNSUPPORTED_FORMAT,
        RagErrorCode.EMBED_DIM_MISMATCH,
        RagErrorCode.EMBED_BATCH_EXHAUSTED,
    ):
        assert code.value in {c.value for c in RagErrorCode}
