"""评测运行持久化：run 级记录 + 逐案例明细。

每次评测（retrieval/generation/trajectory/safety/...）在 API 层收口落库：
run 级存聚合指标与配置快照（JSON），明细级逐案例一行，支撑后续基线对比的
配对查询。写入失败由调用方吞噬，不阻断评测本身。
"""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

from sqlalchemy import Boolean, DateTime, Float, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from shared.db import Base, Database, _utcnow

#: 单次 run 落库明细行数上限（超出截断并计数）
MAX_DETAILS_PER_RUN = 500


class EvalRunRow(Base):
    __tablename__ = "eval_runs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    trigger: Mapped[str] = mapped_column(String(32), nullable=False, default="manual")
    dataset_ref: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    dataset_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    metrics_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="finished")
    is_baseline: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    case_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    detail_truncated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    duration_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


class EvalRunDetailRow(Base):
    __tablename__ = "eval_run_details"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    question: Mapped[str] = mapped_column(Text, nullable=False, default="")
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    output_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


def _run_to_dict(row: EvalRunRow, *, with_details: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": row.id,
        "kind": row.kind,
        "trigger": row.trigger,
        "dataset_ref": row.dataset_ref,
        "dataset_fingerprint": row.dataset_fingerprint,
        "metrics": json.loads(row.metrics_json or "{}"),
        "config": json.loads(row.config_json or "{}"),
        "status": row.status,
        "is_baseline": bool(row.is_baseline),
        "case_count": row.case_count,
        "detail_truncated": bool(row.detail_truncated),
        "duration_ms": float(row.duration_ms or 0.0),
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }
    if with_details is not None:
        out["details"] = with_details
    return out


def _detail_to_dict(row: EvalRunDetailRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "question": row.question,
        "score": row.score,
        "passed": row.passed,
        "latency_ms": row.latency_ms,
        "output": json.loads(row.output_json or "{}"),
    }


def normalize_detail(raw: dict[str, Any]) -> dict[str, Any]:
    """把 runner 明细归一为可落库字段；宽松解析，坏数据不阻断评测。"""
    score = raw.get("score")
    if not isinstance(score, (int, float)):
        # 各 kind 的主指标兜底链
        for key in ("hit", "faithfulness", "relevancy", "pass_rate", "ndcg"):
            if isinstance(raw.get(key), (int, float)):
                score = float(raw[key])  # type: ignore[assignment]
                break
        else:
            score = None
    passed = raw.get("ok") if isinstance(raw.get("ok"), bool) else None
    if passed is None:
        # safety 等以 verdict 表达结论的明细
        verdict = str(raw.get("verdict") or "")
        if verdict == "passed":
            passed = True
        elif verdict == "failed":
            passed = False
    latency = raw.get("latency_ms") if isinstance(raw.get("latency_ms"), (int, float)) else None
    try:
        output_json = json.dumps(raw, ensure_ascii=False, default=str)[:8000]
    except Exception:  # noqa: BLE001 — 序列化失败降级为空对象
        output_json = "{}"
    return {
        "question": str(raw.get("question") or "")[:2000],
        "score": float(score) if isinstance(score, (int, float)) else None,
        "passed": passed,
        "latency_ms": float(latency) if latency is not None else None,
        "output_json": output_json,
    }


class EvalRunStore:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def create_run(
        self,
        *,
        kind: str,
        trigger: str = "manual",
        dataset_ref: str = "",
        dataset_fingerprint: str = "",
        metrics: dict[str, Any] | None = None,
        config: dict[str, Any] | None = None,
        details: list[dict[str, Any]] | None = None,
        duration_ms: float = 0.0,
        status: str = "finished",
    ) -> dict[str, Any]:
        run_id = str(uuid4())
        raw_details = [normalize_detail(d) for d in (details or [])]
        truncated = len(raw_details) > MAX_DETAILS_PER_RUN
        async with self.db.session() as session:
            session.add(
                EvalRunRow(
                    id=run_id,
                    kind=kind,
                    trigger=trigger,
                    dataset_ref=dataset_ref[:256],
                    dataset_fingerprint=dataset_fingerprint[:64],
                    metrics_json=json.dumps(metrics or {}, ensure_ascii=False, default=str),
                    config_json=json.dumps(config or {}, ensure_ascii=False, default=str),
                    status=status,
                    case_count=len(raw_details),
                    detail_truncated=truncated,
                    duration_ms=float(duration_ms),
                )
            )
            for d in raw_details[:MAX_DETAILS_PER_RUN]:
                session.add(EvalRunDetailRow(id=str(uuid4()), run_id=run_id, **d))
            await session.commit()
        stored = await self.get_run(run_id)
        assert stored is not None  # 刚写入必然存在
        return stored

    async def get_run(self, run_id: str) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = await session.get(EvalRunRow, run_id)
            if row is None:
                return None
            detail_rows = (
                (
                    await session.execute(
                        select(EvalRunDetailRow)
                        .where(EvalRunDetailRow.run_id == run_id)
                        .order_by(EvalRunDetailRow.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            return _run_to_dict(row, with_details=[_detail_to_dict(d) for d in detail_rows])

    async def list_runs(
        self,
        *,
        kind: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        async with self.db.session() as session:
            stmt = select(EvalRunRow).order_by(EvalRunRow.created_at.desc())
            if kind:
                stmt = stmt.where(EvalRunRow.kind == kind)
            stmt = stmt.limit(min(max(limit, 1), 200)).offset(max(offset, 0))
            rows = (await session.execute(stmt)).scalars().all()
            return [_run_to_dict(r) for r in rows]

    async def count_runs(self, *, kind: str | None = None) -> int:
        from sqlalchemy import func

        async with self.db.session() as session:
            stmt = select(func.count()).select_from(EvalRunRow)
            if kind:
                stmt = stmt.where(EvalRunRow.kind == kind)
            return int((await session.execute(stmt)).scalar_one())

    async def set_baseline(self, run_id: str) -> dict[str, Any] | None:
        """把 run 标记为其 kind 的基线；同 kind 旧基线自动清除（至多一个）。"""
        async with self.db.session() as session:
            row = await session.get(EvalRunRow, run_id)
            if row is None:
                return None
            await session.execute(
                EvalRunRow.__table__.update()
                .where(EvalRunRow.kind == row.kind, EvalRunRow.is_baseline.is_(True))
                .values(is_baseline=False)
            )
            row.is_baseline = True
            await session.commit()
        return await self.get_run(run_id)

    async def get_baseline(self, kind: str) -> dict[str, Any] | None:
        async with self.db.session() as session:
            row = (
                (
                    await session.execute(
                        select(EvalRunRow)
                        .where(EvalRunRow.kind == kind, EvalRunRow.is_baseline.is_(True))
                        .order_by(EvalRunRow.created_at.desc())
                        .limit(1)
                    )
                )
                .scalars()
                .first()
            )
            return _run_to_dict(row) if row else None
