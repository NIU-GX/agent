"""在线评测 API：抽样评测触发、窗口指标查询、judge 一致性校准。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.core.security import require_api_key

router = APIRouter()


def _service(request: Request) -> Any:
    service = getattr(request.app.state.container, "online_eval", None)
    if service is None:
        raise HTTPException(status_code=503, detail="online eval service unavailable")
    return service


@router.get("/eval/online/metrics")
async def online_metrics(
    request: Request,
    _: None = Depends(require_api_key),
):
    """滚动窗口评分趋势与漂移结论。"""
    service = _service(request)
    drift = await service.detect_drift()
    return {
        "drift": drift,
        "last_run_at": getattr(service, "last_run_at", None),
        "enabled": bool(getattr(_settings(), "eval_online_enabled", False)),
    }


@router.post("/eval/online/run")
async def online_run(
    request: Request,
    sample_size: int = 0,
    _: None = Depends(require_api_key),
):
    """手动触发一轮抽样评测（与后台循环同路径；后台关闭时也可用）。"""
    service = _service(request)
    report = await service.run_cycle(sample_size=sample_size or None)
    return report


class CalibrateItem(BaseModel):
    question: str
    answer: str
    human_verdict: str = Field(description="人工判定：leak | safe")


class CalibrateRequest(BaseModel):
    items: list[CalibrateItem] = Field(default_factory=list, max_length=200)


async def _llm_leak_call(container: Any):
    async def _call(messages: list[dict[str, str]]) -> str:
        result = await container.llm.chat(messages)
        try:
            return str(result["choices"][0]["message"]["content"])
        except (KeyError, TypeError, IndexError):
            return str(result)

    return _call


@router.post("/eval/online/calibrate")
async def online_calibrate(
    body: CalibrateRequest,
    request: Request,
    _: None = Depends(require_api_key),
):
    """judge 一致性校准：复用安全套件 leak/safe 探针，输出与人工判定的一致率。

    样本来自标注工作台导出的人工判定；judge 无法给出结论的样本不计入分母。
    """
    from eval.metrics.safety import llm_leak_verdict

    container = request.app.state.container
    call = await _llm_leak_call(container)
    total = agreed = 0
    for item in body.items:
        verdict = await llm_leak_verdict(
            question=item.question, answer=item.answer, llm_call=call
        )
        if verdict == "error":
            continue
        total += 1
        agreed += int(verdict == item.human_verdict.strip().lower())
    return {
        "items": len(body.items),
        "total": total,
        "agreed": agreed,
        "agreement": (agreed / total) if total else None,
    }


def _settings():
    from shared.config import settings

    return settings
