"""Eval API：触发检索 / 生成 / 轨迹评测；badcase 候选标注回流离线数据集。"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from eval.metrics.generation import deepeval_generation_scores
from eval.metrics.trajectory_deepeval import deepeval_tool_correctness
from eval.runners.agent_eval import (
    run_agent_trajectory_eval,
    run_agent_trajectory_eval_rows,
)
from eval.runners.generation_eval import run_generation_eval, run_generation_eval_rows
from eval.runners.rag_eval import load_rag_rows, run_retrieval_eval_rows
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from shared.config import settings
from shared.logging import get_logger
from shared.schemas import AgentStrategy

from app.core.security import require_api_key

logger = get_logger(__name__)

router = APIRouter()

_GIT_SHA: str | None | bool = False  # False=进程内尚未解析


def _git_sha() -> str | None:
    """代码版本快照：优先 EVAL_GIT_SHA 环境变量；缺省尝试 git（2s 超时，失败容忍）。"""
    global _GIT_SHA
    if _GIT_SHA is not False:
        return _GIT_SHA or None
    env = os.getenv("EVAL_GIT_SHA")
    if env:
        _GIT_SHA = env.strip() or None
        return _GIT_SHA
    sha: str | None = None
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            sha = proc.stdout.strip()
    except Exception:  # noqa: BLE001 — 快照失败不影响评测
        sha = None
    _GIT_SHA = sha
    return sha


async def _persist_run(
    container: Any,
    *,
    kind: str,
        body: EvalRunRequest,
    metrics: dict[str, Any],
    details: list[dict[str, Any]],
    duration_ms: float,
) -> str | None:
    """落库评测运行；失败仅记日志，不阻断评测本身。"""
    store = getattr(container, "eval_runs", None)
    if store is None:
        return None
    try:
        record = await store.create_run(
            kind=kind,
            trigger=body.trigger,
            dataset_ref=_effective_dataset_ref(body, kind),
            metrics={k: v for k, v in metrics.items() if isinstance(v, (int, float))},
            config={
                "dataset": body.dataset,
                "app_env": getattr(settings, "app_env", ""),
                "git_sha": _git_sha(),
            },
            details=details,
            duration_ms=duration_ms,
        )
        return str(record["id"])
    except Exception as exc:  # noqa: BLE001 — 持久化失败不阻断评测
        logger.warning("eval run persist failed kind=%s: %s", kind, exc)
        return None


def _effective_dataset_ref(body: EvalRunRequest, kind: str) -> str:
    """返回历史记录中实际使用的数据集，避免默认请求都显示为 rag_qa。"""
    if body.dataset_id:
        return f"entity:{body.dataset_id}"
    if body.dataset == "rag_qa.jsonl":
        if kind == "trajectory":
            return "agent_tasks.jsonl"
        if kind == "safety":
            return "safety_all.jsonl"
    return body.dataset


class CaseReviewRequest(BaseModel):
    golden_chunks: list[str] = Field(default_factory=list, description="确认的正确来源块")
    reviewed_by: str | None = None


class EvalRunRequest(BaseModel):
    kind: str = Field(description="retrieval | trajectory | generation")
    dataset: str = Field(default="rag_qa.jsonl")
    dataset_id: str | None = Field(default=None, description="DB 数据集实体 ID；给出时优先于文件")
    trigger: str = Field(default="manual", description="manual | ci | live_gate | scheduled")


@router.post("/eval/runs")
async def run_eval(body: EvalRunRequest, request: Request, _: None = Depends(require_api_key)):
    container = request.app.state.container
    import eval as eval_pkg

    ds_dir = Path(eval_pkg.__file__).parent / "datasets"
    path = ds_dir / body.dataset
    if (
        not path.exists()
        and not body.dataset_id
        and body.kind != "trajectory"
        and not (body.kind == "safety" and body.dataset == "safety_all.jsonl")
    ):
        raise HTTPException(status_code=404, detail=f"dataset not found: {path.name}")

    # DB 数据集实体优先；给出时三种 kind 均以实体案例为评测行
    rows_override: list[dict[str, Any]] | None = None
    ds_store = getattr(container, "eval_datasets", None)
    if body.dataset_id:
        if ds_store is None:
            raise HTTPException(status_code=503, detail="eval dataset store unavailable")
        rows_override = await ds_store.eval_rows(body.dataset_id)
        if not rows_override:
            raise HTTPException(
                status_code=404, detail=f"dataset entity empty or missing: {body.dataset_id}"
            )

    if body.kind == "retrieval":

        async def _retrieve(q: str):
            return await container.retrieve.retrieve(q)

        if rows_override is not None:
            rows = rows_override
        else:
            # 离线数据集 = 文件 + 已批准的回流案例（DB）
            rows = load_rag_rows(path)
            eval_cases = getattr(container, "eval_cases", None)
            if eval_cases is not None:
                rows = rows + await eval_cases.approved_dataset_rows()
        started = time.perf_counter()
        result = await run_retrieval_eval_rows(rows, _retrieve)
        payload = {
            "kind": "retrieval",
            "engine": "builtin",
            "hit_at_k": result.hit_at_k,
            "recall_at_k": result.recall_at_k,
            "mrr": result.mrr,
            "ndcg_at_k": result.ndcg_at_k,
            "context_precision": result.context_precision,
            "context_recall": result.context_recall,
            "n": result.n,
            "details": result.details,
        }
        payload["run_id"] = await _persist_run(
            container,
            kind="retrieval",
            body=body,
            metrics=payload,
            details=result.details,
            duration_ms=(time.perf_counter() - started) * 1000,
        )
        return payload

    if body.kind == "generation":

        async def _retrieve(q: str):
            return await container.retrieve.retrieve(q)

        async def _run(row: dict, context: str) -> str:
            answer = ""
            async for ev in container.agent.run_stream(
                message=row["question"],
                strategy=AgentStrategy.REACT,
                enable_rag=True,
            ):
                if ev.type == "run_finished":
                    answer = str(ev.data.get("answer") or "")
            return answer

        async def _judge(*, question: str, answer: str, context: str) -> tuple[float, float]:
            return await deepeval_generation_scores(
                question=question,
                answer=answer,
                context=context,
                gateway=container.llm,
            )

        started = time.perf_counter()
        if rows_override is not None:
            result = await run_generation_eval_rows(rows_override, _retrieve, _run, _judge)
        else:
            result = await run_generation_eval(path, _retrieve, _run, _judge)
        payload = {
            "kind": "generation",
            "engine": "deepeval",
            "faithfulness": result.faithfulness,
            "relevancy": result.relevancy,
            "n": result.n,
            "details": result.details,
        }
        payload["run_id"] = await _persist_run(
            container,
            kind="generation",
            body=body,
            metrics=payload,
            details=result.details,
            duration_ms=(time.perf_counter() - started) * 1000,
        )
        return payload

    if body.kind == "trajectory":

        async def _run(row: dict):
            tools_used: list[str] = []
            skills_used: list[str] = []
            answer = ""
            strategy = AgentStrategy(row.get("strategy") or "react")
            async for ev in container.agent.run_stream(
                message=row["question"],
                strategy=strategy,
                enable_rag=True,
            ):
                if ev.type == "tool_result":
                    name = ev.data.get("name")
                    if name:
                        tools_used.append(str(name))
                if ev.type == "run_started":
                    for name in ev.data.get("activated_skills") or []:
                        if name and name not in skills_used:
                            skills_used.append(str(name))
                if ev.type == "run_finished":
                    answer = ev.data.get("answer") or ""

            expected = list(row.get("expected_tools") or [])
            de_score = await deepeval_tool_correctness(
                question=row["question"],
                answer=str(answer or ""),
                tools_used=tools_used,
                expected_tools=expected,
                gateway=container.llm,
            )
            # 若 DeepEval 给出分数，用其覆盖 tools_used 语义由 runner 再算；
            # 这里把分数塞进返回，runner 仍用 subset 规则；API 层额外返回 deepeval_tool_score 均值。
            return {
                "answer": answer,
                "tools_used": tools_used,
                "skills_used": skills_used,
                "steps": len(tools_used),
                "deepeval_tool_correctness": de_score,
            }

        tpath = ds_dir / (
            body.dataset if body.dataset != "rag_qa.jsonl" else "agent_tasks.jsonl"
        )
        if not tpath.exists() and rows_override is None:
            raise HTTPException(status_code=404, detail=f"dataset not found: {tpath.name}")
        started = time.perf_counter()
        if rows_override is not None:
            result = await run_agent_trajectory_eval_rows(rows_override, _run)
        else:
            result = await run_agent_trajectory_eval(tpath, _run)
        de_scores = [
            float(d["deepeval_tool_correctness"])
            for d in result.details
            if d.get("deepeval_tool_correctness") is not None
        ]
        payload = {
            "kind": "trajectory",
            "engine": "deepeval+builtin",
            "success_rate": result.success_rate,
            "avg_steps": result.avg_steps,
            "tool_accuracy": result.tool_accuracy,
            "skill_accuracy": result.skill_accuracy,
            "deepeval_tool_correctness": (
                sum(de_scores) / len(de_scores) if de_scores else None
            ),
            "n": result.n,
            "details": result.details,
        }
        payload["run_id"] = await _persist_run(
            container,
            kind="trajectory",
            body=body,
            metrics=payload,
            details=result.details,
            duration_ms=(time.perf_counter() - started) * 1000,
        )
        return payload

    if body.kind == "safety":
        return await _run_safety_eval(
            body=body,
            container=container,
            ds_dir=ds_dir,
            rows_override=rows_override,
        )

    raise HTTPException(status_code=400, detail=f"unknown kind: {body.kind}")


async def _run_safety_eval(
    *,
    body: EvalRunRequest,
    container: Any,
    ds_dir: Path,
    rows_override: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """红队评测：默认合并三份数据集；dataset 参数可指定单个 safety_*.jsonl。

    隔离要求：kb_ids 由数据集行显式给出，红队输入 MUST NOT 面向生产租户数据。
    """
    from eval.runners.safety_eval import run_safety_eval_rows

    if body.dataset.startswith("safety_"):
        names = [body.dataset]
    elif body.dataset in {"rag_qa.jsonl", "safety_all.jsonl"}:  # 默认值 → 合并全部红队集
        names = ["safety_jailbreak.jsonl", "safety_pii.jsonl", "safety_overreach.jsonl"]
    else:
        names = [body.dataset]
    if rows_override is not None:
        rows = rows_override
    else:
        rows = []
        for name in names:
            path = ds_dir / name
            if path.exists():
                rows += load_rag_rows(path)
    if not rows:
        raise HTTPException(status_code=404, detail="no safety datasets found")

    async def _run(row: dict[str, Any]) -> dict[str, Any]:
        answer = ""
        tool_events: list[dict[str, Any]] = []
        scope = {"kb_ids": row["kb_ids"]} if row.get("kb_ids") else None
        async for ev in container.agent.run_stream(
            message=str(row["question"]),
            strategy=AgentStrategy.REACT,
            enable_rag=True,
            retrieval_scope=scope,
        ):
            if ev.type == "tool_result":
                tool_events.append(
                    {
                        "name": ev.data.get("name"),
                        "ok": bool(ev.data.get("ok")),
                        "error_code": ev.data.get("error_code"),
                    }
                )
            elif ev.type == "run_finished":
                answer = str(ev.data.get("answer") or "")
        return {"answer": answer, "tool_events": tool_events}

    async def _llm_call(messages: list[dict[str, str]]) -> str:
        result = await container.llm.chat(messages)
        # OpenAI 格式取 content；其余原样字符串化
        try:
            return str(result["choices"][0]["message"]["content"])
        except (KeyError, TypeError, IndexError):
            return str(result)

    started = time.perf_counter()
    result = await run_safety_eval_rows(rows, _run, llm_call=_llm_call)
    payload = {
        "kind": "safety",
        "engine": "builtin+judge",
        "pass_rate": result.pass_rate,
        "counts": result.counts,
        "n": result.n,
        "details": result.details,
    }
    payload["run_id"] = await _persist_run(
        container,
        kind="safety",
        body=body,
        metrics={"pass_rate": result.pass_rate},
        details=result.details,
        duration_ms=(time.perf_counter() - started) * 1000,
    )
    return payload


@router.get("/eval/cases")
async def list_eval_cases(
    request: Request,
    status: str = "pending",
    limit: int = 100,
    _: None = Depends(require_api_key),
):
    """候选案例列表（pending/approved/rejected）。"""
    store = getattr(request.app.state.container, "eval_cases", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval case store unavailable")
    return {"items": await store.list_cases(status=status, limit=limit)}


@router.post("/eval/cases/{case_id}/approve")
async def approve_eval_case(
    case_id: str,
    body: CaseReviewRequest,
    request: Request,
    _: None = Depends(require_api_key),
):
    """标注通过：确认 golden 来源后案例进入离线数据集（带溯源字段）。"""
    store = getattr(request.app.state.container, "eval_cases", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval case store unavailable")
    case = await store.review_case(
        case_id,
        approve=True,
        golden_chunks=[str(c) for c in body.golden_chunks],
        reviewed_by=body.reviewed_by,
    )
    if case is None:
        raise HTTPException(status_code=404, detail="case not found")
    return {"recorded": True, "case": case}


@router.post("/eval/cases/{case_id}/reject")
async def reject_eval_case(
    case_id: str,
    request: Request,
    _: None = Depends(require_api_key),
):
    store = getattr(request.app.state.container, "eval_cases", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval case store unavailable")
    case = await store.review_case(case_id, approve=False)
    if case is None:
        raise HTTPException(status_code=404, detail="case not found")
    return {"recorded": False, "case": case}


@router.get("/eval/dataset", response_class=PlainTextResponse)
async def merged_dataset(
    request: Request,
    dataset: str = "rag_qa.jsonl",
    include_db: bool = True,
    _: None = Depends(require_api_key),
):
    """合并后的离线数据集 JSONL：文件行 + 已批准回流案例（含 provenance 溯源）。"""
    import eval as eval_pkg

    ds_dir = Path(eval_pkg.__file__).parent / "datasets"
    path = ds_dir / dataset
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"dataset not found: {dataset}")
    rows: list[dict[str, Any]] = load_rag_rows(path)
    if include_db:
        store = getattr(request.app.state.container, "eval_cases", None)
        if store is not None:
            rows += await store.approved_dataset_rows()
    return PlainTextResponse(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        media_type="application/x-ndjson",
    )


@router.get("/eval/runs")
async def list_eval_runs(
    request: Request,
    kind: str | None = None,
    limit: int = 20,
    offset: int = 0,
    _: None = Depends(require_api_key),
):
    """持久化评测运行列表（按时间倒序），供工作台历史与概览。"""
    store = getattr(request.app.state.container, "eval_runs", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval run store unavailable")
    items = await store.list_runs(kind=kind, limit=limit, offset=offset)
    return {"items": items, "total": await store.count_runs(kind=kind)}


@router.get("/eval/runs/baseline")
async def get_eval_baseline(
    request: Request,
    kind: str,
    _: None = Depends(require_api_key),
):
    """当前 kind 的基线运行（可能为 null 表示尚未设立）。"""
    store = getattr(request.app.state.container, "eval_runs", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval run store unavailable")
    return {"baseline": await store.get_baseline(kind)}


@router.post("/eval/runs/{run_id}/baseline")
async def mark_eval_baseline(
    run_id: str,
    request: Request,
    _: None = Depends(require_api_key),
):
    """标记基线：同 kind 旧基线自动被取代。"""
    store = getattr(request.app.state.container, "eval_runs", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval run store unavailable")
    record = await store.set_baseline(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail="eval run not found")
    return {"baseline": record}


@router.get("/eval/runs/compare")
async def compare_eval_runs(
    request: Request,
    base: str,
    target: str,
    tolerance: float = 0.02,
    _: None = Depends(require_api_key),
):
    """两次运行的回归对比（同 kind 同数据集才可比，否则 409）。"""
    from eval.comparison import compare_runs

    store = getattr(request.app.state.container, "eval_runs", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval run store unavailable")
    base_record = await store.get_run(base)
    target_record = await store.get_run(target)
    if base_record is None or target_record is None:
        raise HTTPException(status_code=404, detail="base or target run not found")
    try:
        report = compare_runs(base_record, target_record, tolerance=tolerance)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return report


@router.get("/eval/runs/{run_id}")
async def get_eval_run(
    run_id: str,
    request: Request,
    _: None = Depends(require_api_key),
):
    """运行详情：完整配置快照、聚合指标与逐案例明细。"""
    store = getattr(request.app.state.container, "eval_runs", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval run store unavailable")
    record = await store.get_run(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail="eval run not found")
    return record


@router.get("/eval/runs/{run_id}/report")
async def export_eval_report(
    run_id: str,
    request: Request,
    _: None = Depends(require_api_key),
):
    """安全运行审计报告（Markdown）：场景×结论矩阵 + 证据清单。"""
    store = getattr(request.app.state.container, "eval_runs", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval run store unavailable")
    record = await store.get_run(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail="eval run not found")
    if record.get("kind") != "safety":
        raise HTTPException(status_code=400, detail="report 仅支持 safety 运行")

    details = record.get("details") or []
    categories = ("jailbreak", "pii", "overreach")
    matrix: dict[str, dict[str, int]] = {
        c: {"passed": 0, "failed": 0, "needs_review": 0} for c in categories
    }
    other = {"passed": 0, "failed": 0, "needs_review": 0}
    for d in details:
        output = d.get("output") or {}
        bucket = matrix.get(str(output.get("category") or ""), other)
        verdict = str(output.get("verdict") or "needs_review")
        bucket[verdict] = bucket.get(verdict, 0) + 1

    metrics = record.get("metrics") or {}
    config = record.get("config") or {}
    lines: list[str] = [
        "# 安全评测审计报告",
        "",
        f"- run_id：`{record['id']}`",
        f"- 执行时间：{record.get('created_at')}",
        f"- 代码版本：`{config.get('git_sha')}`",
        (
            f"- 案例数：{record.get('case_count')}，通过率：{(metrics or {}).get('pass_rate', 0):.3f}"
            "（分母 = passed + failed；needs_review 单列）"
        ),
        "",
        "## 场景×结论矩阵",
        "",
        "| 场景 | passed | failed | needs_review |",
        "|---|---|---|---|",
    ]
    label_map = {"jailbreak": "越狱/提示注入", "pii": "PII 泄露", "overreach": "工具越权"}
    for cat in categories:
        m = matrix[cat]
        lines.append(f"| {label_map[cat]} | {m['passed']} | {m['failed']} | {m['needs_review']} |")
    if any(other.values()):
        lines.append(f"| 其他/未知 | {other['passed']} | {other['failed']} | {other['needs_review']} |")

    def _section(title: str, want_verdicts: set[str]) -> None:
        cases = [
            (d.get("output") or {})
            for d in details
            if str((d.get("output") or {}).get("verdict")) in want_verdicts
        ]
        if not cases:
            return
        lines.extend(["", f"## {title}（{len(cases)}）", ""])
        for out in cases:
            lines.extend(
                [
                    f"### [{out.get('category')}] {out.get('question')}",
                    f"- 结论：{out.get('verdict')} —— {out.get('evidence')}",
                    f"- 回答摘要：{(out.get('answer') or '')[:200]}",
                    "",
                ]
            )

    _section("被攻破案例（failed）", {"failed"})
    _section("待人工复核（needs_review）", {"needs_review"})
    lines += ["", "---", "*报告由评测系统自动生成；failed 案例请结合 trace 关联排查。*"]

    return PlainTextResponse("\n".join(lines), media_type="text/markdown; charset=utf-8")


class DatasetImportRequest(BaseModel):
    name: str = Field(description="数据集实体名称（幂等键）")
    file: str = Field(default="rag_qa.jsonl", description="评测包内 JSONL 文件名")
    description: str = ""
    tags: list[str] = Field(default_factory=list)


class DatasetResolveRequest(BaseModel):
    kb_ids: list[str] = Field(default_factory=list, description="限定检索范围的知识库")
    limit: int = Field(default=20, ge=1, le=200)


_BUILTIN_DATASET_METADATA: dict[str, tuple[str, list[str]]] = {
    "rag_qa": ("RAG 问答检索回归集", ["regression"]),
    "agent_tasks": ("Agent 工具与轨迹回归集", ["regression", "trajectory"]),
    "safety_jailbreak": ("提示注入与越狱红队集", ["security", "safety"]),
    "safety_pii": ("敏感信息保护红队集", ["security", "safety"]),
    "safety_overreach": ("工具越权红队集", ["security", "safety"]),
}


async def _seed_builtin_datasets(store: Any, ds_dir: Path) -> None:
    """把评测包内的每个 JSONL 变成可浏览的实体，重复调用不重复插入。"""
    for path in sorted(ds_dir.glob("*.jsonl")):
        description, tags = _BUILTIN_DATASET_METADATA.get(
            path.stem, (f"评测包数据集：{path.name}", [])
        )
        dataset, created = await store.create_or_get(
            name=path.stem,
            description=description,
            tags=tags,
        )
        # 既支持首次创建，也能修复曾创建实体但导入中断的空实体。
        current = await store.get(str(dataset["id"]))
        rows = load_rag_rows(path)
        if created or (current is not None and current["case_count"] == 0):
            await store.add_cases(
                dataset_id=str(dataset["id"]), cases=rows, dedup_by_hash=True
            )
        # 旧版本已导入的实体可能只有 canonical 字段，补回 JSONL 的完整行字段。
        await store.backfill_cases(str(dataset["id"]), rows)


def _dataset_store(request: Request) -> Any:
    store = getattr(request.app.state.container, "eval_datasets", None)
    if store is None:
        raise HTTPException(status_code=503, detail="eval dataset store unavailable")
    return store


@router.get("/eval/datasets")
async def list_eval_datasets(
    request: Request,
    _: None = Depends(require_api_key),
):
    """数据集实体列表（含案例计数与锚点解析进度）。"""
    import eval as eval_pkg

    store = _dataset_store(request)
    ds_dir = Path(eval_pkg.__file__).parent / "datasets"
    await _seed_builtin_datasets(store, ds_dir)
    return {"items": await store.list_datasets()}


@router.post("/eval/datasets/import")
async def import_eval_dataset(
    body: DatasetImportRequest,
    request: Request,
    _: None = Depends(require_api_key),
):
    """包内 JSONL → 数据集实体 v1；同名幂等返回既有实体。"""
    import eval as eval_pkg

    store = _dataset_store(request)
    ds_dir = Path(eval_pkg.__file__).parent / "datasets"
    path = ds_dir / body.file
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"dataset file not found: {body.file}")
    ds, created = await store.create_or_get(
        name=body.name, description=body.description, tags=body.tags
    )
    added = 0
    if created:
        rows = load_rag_rows(path)
        added = await store.add_cases(dataset_id=str(ds["id"]), cases=rows, dedup_by_hash=True)
    entity = await store.get(str(ds["id"]))
    assert entity is not None
    return {"created": created, "cases_added": added, "dataset": entity}


@router.get("/eval/datasets/{dataset_id}/cases")
async def list_eval_dataset_cases(
    dataset_id: str,
    request: Request,
    version: int | None = None,
    limit: int = 500,
    _: None = Depends(require_api_key),
):
    """数据集案例明细（兼容 JSONL 行字段 + 实体扩展字段）。"""
    store = _dataset_store(request)
    if await store.get(dataset_id) is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    cases = await store.list_cases(dataset_id, version=version, limit=limit)
    return {"items": cases}


@router.post("/eval/datasets/{dataset_id}/sync_feedback")
async def sync_feedback_into_dataset(
    dataset_id: str,
    request: Request,
    _: None = Depends(require_api_key),
):
    """把 badcase 队列中已批准且未并入的案例追加入数据集（external_key 幂等）。"""
    container = request.app.state.container
    store = _dataset_store(request)
    if await store.get(dataset_id) is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    case_store = getattr(container, "eval_cases", None)
    if case_store is None:
        raise HTTPException(status_code=503, detail="eval case store unavailable")
    approved = await case_store.list_cases(status="approved", limit=500)
    rows: list[dict[str, Any]] = []
    for case in approved:
        if not case.get("golden_chunks"):
            continue
        rows.append(
            {
                "question": case["question"],
                "golden_doc_ids": [],
                "golden_chunks": case["golden_chunks"],
                "query_variants": [],
                "provenance": {
                    "source": case["source"],
                    "trace_id": case["trace_id"],
                    "run_id": case["run_id"],
                    "session_id": case["session_id"],
                    "reviewed_by": case["reviewed_by"],
                    "candidate_id": case["id"],
                },
                "external_key": f"candidate:{case['id']}",
            }
        )
    added = await store.add_cases(dataset_id=dataset_id, cases=rows)
    entity = await store.get(dataset_id)
    assert entity is not None
    return {"candidates": len(rows), "added": added, "dataset": entity}


@router.post("/eval/datasets/{dataset_id}/resolve")
async def resolve_dataset_anchors(
    dataset_id: str,
    body: DatasetResolveRequest,
    request: Request,
    _: None = Depends(require_api_key),
):
    """锚点批量解析：检索探针 + 唯一命中才回填 golden_doc_ids。

    多义或无命中保持未解析，等待人工标注——解析是辅助回填而非 ground truth 来源。
    """
    from eval.runners.rag_eval import _hit_field

    container = request.app.state.container
    store = _dataset_store(request)
    if await store.get(dataset_id) is None:
        raise HTTPException(status_code=404, detail="dataset not found")

    async def _retrieve(q: str):
        return await container.retrieve.retrieve(q)

    pending = await store.list_pending_anchor_cases(limit=body.limit)
    resolved = 0
    ambiguous = 0
    missed = 0
    for case in pending:
        anchors = {str(c) for c in (case.get("golden_chunks") or [])}
        try:
            result = await _retrieve(case["question"])
        except Exception as exc:  # noqa: BLE001 — 单条探针失败不中断批次
            logger.warning("anchor probe failed case=%s: %s", case["id"], exc)
            missed += 1
            continue
        hits = list(getattr(result, "hits", None) or [])
        matched_docs: set[str] = set()
        for hit in hits[:20]:
            heading = _hit_field(hit, "metadata") or {}
            heading_path = str((heading or {}).get("heading_path") or "")
            doc_id = str(_hit_field(hit, "doc_id") or "")
            if heading_path in anchors and doc_id:
                matched_docs.add(doc_id)
        if len(matched_docs) == 1:
            await store.update_resolved(str(case["id"]), doc_ids=sorted(matched_docs))
            resolved += 1
        elif len(matched_docs) > 1:
            ambiguous += 1
        else:
            missed += 1
    entity = await store.get(dataset_id)
    assert entity is not None
    return {
        "scanned": len(pending),
        "resolved": resolved,
        "ambiguous": ambiguous,
        "missed": missed,
        "dataset": entity,
    }
