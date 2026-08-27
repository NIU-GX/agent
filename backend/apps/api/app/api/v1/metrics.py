"""用量指标：优先 Postgres 聚合，附带进程内近期明细；RAG 指标含 Prometheus 文本格式。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from app.core.security import require_api_key

router = APIRouter()

_PROM_SAFE = {" ": "_", ".": "_", "-": "_"}


def _prom_name(value: str) -> str:
    for src, dst in _PROM_SAFE.items():
        value = value.replace(src, dst)
    return value.lower()


def render_prometheus(data: dict[str, Any], *, prefix: str = "agent_rag") -> str:
    """把嵌套数值字典渲染为 Prometheus 文本格式（仅叶子数值输出）。"""
    lines: list[str] = []

    def walk(node: dict[str, Any], path: str) -> None:
        for key, value in node.items():
            name = f"{path}_{_prom_name(str(key))}"
            if isinstance(value, dict):
                walk(value, name)
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                lines.append(f"{name} {value}")

    walk(data, prefix)
    return "\n".join(lines) + "\n"


@router.get("/metrics/usage")
async def usage_metrics(request: Request, limit: int = 50, _: None = Depends(require_api_key)):
    """用量汇总 + 近期明细；limit 供前端分页（1..200），DB 优先、内存兜底。"""
    limit = max(1, min(limit, 200))
    llm = request.app.state.container.llm
    recorder = llm.usage_recorder
    summary = recorder.summary()
    if hasattr(recorder, "summary_from_db"):
        try:
            summary = await recorder.summary_from_db()
        except Exception:  # noqa: BLE001
            pass
    records: list[Any]
    if hasattr(recorder, "list_recent_from_db"):
        try:
            records = await recorder.list_recent_from_db(limit)
        except Exception:  # noqa: BLE001
            records = recorder.list_recent(limit)
    else:
        records = recorder.list_recent(limit)
    return {
        "summary": summary,
        "recent": [r.model_dump() for r in records],
    }


@router.get("/metrics/rag")
async def rag_metrics(request: Request, _: None = Depends(require_api_key)):
    """供 Prometheus exporter 或平台监控轮询的 RAG 控制面指标。"""
    return await request.app.state.container.rag_store.rag_metrics()


@router.get("/metrics/rag/prometheus")
async def rag_metrics_prometheus(request: Request, _: None = Depends(require_api_key)):
    """Prometheus 文本格式输出，可直接被抓取。"""
    data = await request.app.state.container.rag_store.rag_metrics()
    return Response(
        content=render_prometheus(data),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )


@router.get("/metrics/platform/prometheus")
async def platform_metrics_prometheus(request: Request, _: None = Depends(require_api_key)):
    """Stable Prometheus endpoint for platform Run/Action/approval counters."""
    metrics = getattr(request.app.state.container, "platform_metrics", None)
    content = metrics.render() if metrics is not None else ""
    return Response(
        content=content,
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
