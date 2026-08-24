"""RAG 可观测性与错误分类：Langfuse 适配 + 稳定 error_code 映射。

未启用（或 SDK 缺失）时返回零开销 stub，任何失败都不影响主流程。
"""

from __future__ import annotations

import asyncio
from typing import Any

from shared.config import settings
from shared.errors import StageError
from shared.logging import get_logger
from shared.schemas import RagErrorCode

logger = get_logger(__name__)


def classify_exception(exc: BaseException) -> RagErrorCode:
    """异常 → 稳定错误分类；StageError 携带分类，其余按消息模式匹配。"""
    if isinstance(exc, StageError):
        return exc.code
    if isinstance(exc, asyncio.TimeoutError):
        return RagErrorCode.INFRA_TIMEOUT
    message = str(exc).lower()
    if "dimension mismatch" in message:
        return RagErrorCode.EMBED_DIM_MISMATCH
    if "exceeds embedding input limit" in message or "input limit" in message:
        return RagErrorCode.EMBED_INPUT_LIMIT_EXCEEDED
    if "unsupported file type" in message:
        return RagErrorCode.PARSE_UNSUPPORTED_FORMAT
    if "batch exhausted" in message:
        return RagErrorCode.EMBED_BATCH_EXHAUSTED
    return RagErrorCode.INFRA_ERROR


def langfuse_client() -> Any | None:
    """低层 Langfuse client（与 agent-core 的 CallbackHandler 路径互补）。"""
    if not (
        settings.langfuse_enabled
        and settings.langfuse_public_key
        and settings.langfuse_secret_key
        and settings.langfuse_host
    ):
        return None
    try:
        from langfuse import Langfuse

        return Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host.rstrip("/"),
        )
    except Exception as exc:  # noqa: BLE001 — 观测不可用不阻断业务
        logger.warning("langfuse client init failed: %s", exc)
        return None


class _DisabledJobTrace:
    """零开销 stub：Langfuse 关闭时的等价接口。"""

    def start_stage(self, stage: str) -> None:
        return None

    def end_stage(self, *, stats: dict[str, Any] | None = None, error_code: str | None = None) -> None:
        return None

    def finish(self, *, status: str = "succeeded") -> None:
        return None


class LangfuseJobTrace:
    """入库 job 追踪：job 为根 trace，四阶段各为一个 span。"""

    def __init__(self, client: Any, job_id: str, metadata: dict[str, Any]) -> None:
        self._client = client
        self._trace = client.trace(
            id=job_id,
            name="rag.ingest",
            metadata=metadata,
        )
        self._span: Any | None = None
        self._stage = ""

    def start_stage(self, stage: str) -> None:
        self._stage = stage
        try:
            self._span = self._trace.span(name=f"rag.stage.{stage}")
        except Exception as exc:  # noqa: BLE001
            logger.debug("span start failed stage=%s: %s", stage, exc)

    def end_stage(self, *, stats: dict[str, Any] | None = None, error_code: str | None = None) -> None:
        if self._span is None:
            return
        try:
            summary = {k: v for k, v in (stats or {}).items() if isinstance(v, (int, float, str, bool))}
            level = "ERROR" if error_code else "DEFAULT"
            status_message = error_code or "ok"
            kwargs: dict[str, Any] = {"level": level, "status_message": status_message}
            if summary:
                kwargs["metadata"] = summary
            self._span.end(**kwargs)
        except Exception as exc:  # noqa: BLE001
            logger.debug("span end failed: %s", exc)
        finally:
            self._span = None

    def finish(self, *, status: str = "succeeded") -> None:
        try:
            self._trace.update(status_message=status)
        except Exception as exc:  # noqa: BLE001
            logger.debug("trace update failed: %s", exc)


def start_job_trace(job_id: str, metadata: dict[str, Any] | None = None):
    """为入库 job 创建追踪；未启用时返回 disabled stub。"""
    client = langfuse_client()
    if client is None:
        return _DisabledJobTrace()
    try:
        return LangfuseJobTrace(client, job_id, metadata or {})
    except Exception as exc:  # noqa: BLE001
        logger.warning("job trace init failed: %s", exc)
        return _DisabledJobTrace()


def record_retrieval_span(trace_id: str, diagnostics: dict[str, Any]) -> bool:
    """把一次在线检索的阶段耗时摘要挂到既有会话 trace 下（尽力而为）。"""
    client = langfuse_client()
    if client is None or not trace_id:
        return False
    stages = [
        {"stage": item.get("stage"), "ms": item.get("ms")}
        for item in diagnostics.get("stages") or []
        if isinstance(item, dict)
    ]
    legs_degraded = diagnostics.get("degraded_legs") or []
    try:
        span = client.trace(id=trace_id).span(
            name="rag.retrieve",
            metadata={
                "stages_ms": stages,
                "fusion_mode": diagnostics.get("fusion_mode"),
                "rerank_mode": diagnostics.get("rerank_mode_effective"),
                "mmr_enabled": bool(diagnostics.get("mmr_enabled")),
                "threshold_dropped": diagnostics.get("threshold_dropped"),
                "degraded_legs": legs_degraded,
            },
            level="WARNING" if legs_degraded else "DEFAULT",
        )
        span.end()
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("retrieval span failed: %s", exc)
        return False


def flush() -> None:
    client = langfuse_client()
    if client is not None:
        try:
            client.flush()
        except Exception as exc:  # noqa: BLE001
            logger.debug("langfuse flush failed: %s", exc)
