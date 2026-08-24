"""可观测性测试：Langfuse 关闭零开销、Prometheus 文本渲染、错误分类。"""

from __future__ import annotations

import pytest
from rag.observe import _DisabledJobTrace, record_retrieval_span, start_job_trace
from shared.schemas import RAG_ERROR_HINTS, RagErrorCode


def test_job_trace_stub_is_zero_cost_when_disabled(monkeypatch):
    from shared.config import settings as app_settings

    monkeypatch.setattr(app_settings, "langfuse_enabled", False)
    trace = start_job_trace("job-1", metadata={"stage": "parse"})
    assert isinstance(trace, _DisabledJobTrace)
    # 全链路调用不抛错
    trace.start_stage("parse")
    trace.end_stage(stats={"chars": 10}, error_code=None)
    trace.finish(status="succeeded")


@pytest.mark.asyncio
async def test_worker_pipeline_runs_without_langfuse(monkeypatch):
    """Langfuse 关闭时入库阶段照常执行（stub 不产生副作用）。"""
    from rag.models import IngestOptions, QueueMessage
    from rag.pipeline.stages import STAGE_REGISTRY, StageContext
    from shared.config import settings as app_settings
    from shared.schemas import RagStage

    monkeypatch.setattr(app_settings, "langfuse_enabled", False)

    class _Store:
        def __init__(self) -> None:
            self.values = {"raw/a.md": b"hello"}

        async def get_bytes(self, key):
            return self.values[key]

        async def put_bytes(self, key, data, content_type=""):
            self.values[key] = data

    class _Status:
        async def set_document_status(self, *a, **k):
            return None

        async def set_job_stage(self, *a, **k):
            return None

    msg = QueueMessage(
        job_id="j-obs",
        doc_id="d",
        document_version_id="v",
        stage=RagStage.PARSE,
        payload_ref="raw/a.md",
        options=IngestOptions(),
    )
    ctx = StageContext(msg=msg, store=_Store(), status=_Status())
    artifact = await STAGE_REGISTRY[RagStage.PARSE].run(ctx)
    assert artifact.stats["chars"] == 5


def test_retrieval_span_returns_false_when_disabled():
    assert record_retrieval_span("trace-1", {"stages": [{"stage": "recall", "ms": 1}]}) is False


def test_error_code_catalog_complete_with_hints_for_repairable():
    # 枚举值稳定且可序列化为字符串
    assert RagErrorCode.EMBED_DIM_MISMATCH.value == "embed_dim_mismatch"
    # 可修复类错误必须带 hint；基础设施类允许无 hint
    for code in (
        RagErrorCode.PARSE_UNSUPPORTED_FORMAT,
        RagErrorCode.PARSE_EMPTY_TEXT,
        RagErrorCode.EMBED_DIM_MISMATCH,
        RagErrorCode.EMBED_INPUT_LIMIT_EXCEEDED,
        RagErrorCode.EMBED_BATCH_EXHAUSTED,
    ):
        assert RAG_ERROR_HINTS.get(code), f"{code} missing hint"


def test_render_prometheus_flattens_nested_metrics():
    from app.api.v1.metrics import render_prometheus

    data = {
        "outbox_pending": 3,
        "stage_failed_terminal": 1,
        "stages": {
            "parse": {"total": 10, "avg_duration_ms": 12.5},
            "embed": {"failed": 2},
        },
        "failures_by_error_code": {"infra_timeout": 2},
    }
    text = render_prometheus(data)
    assert "agent_rag_outbox_pending 3" in text
    assert "agent_rag_stages_parse_avg_duration_ms 12.5" in text
    assert "agent_rag_failures_by_error_code_infra_timeout 2" in text
    for line in text.strip().splitlines():
        name, value = line.rsplit(" ", 1)
        float(value)  # 数值可解析
        assert " " not in name and "." not in name


def test_classify_exception_maps_stage_errors_and_patterns():
    from rag.observe import classify_exception
    from shared.errors import StageError

    err = StageError(RagErrorCode.PARSE_EMPTY_TEXT, "empty")
    assert classify_exception(err) is RagErrorCode.PARSE_EMPTY_TEXT
    assert classify_exception(RuntimeError("unsupported file type: .xyz")) is (
        RagErrorCode.PARSE_UNSUPPORTED_FORMAT
    )
    assert classify_exception(RuntimeError("embed batch exhausted after halving")) is (
        RagErrorCode.EMBED_BATCH_EXHAUSTED
    )
    assert classify_exception(RuntimeError("weird")) is RagErrorCode.INFRA_ERROR