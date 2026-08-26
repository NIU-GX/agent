"""在线抽样评测：流量抽样 → rubric 打分 → 落库 → 漂移检测 → 告警/回流。

纯逻辑服务（依赖注入 db / llm / case_store），调度由 API lifespan 的后台
循环驱动（eval_online_enabled 门控，默认关）；手动触发与循环共用 run_cycle。
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import DateTime, Float, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from shared.config import settings
from shared.db import Base, Database, _utcnow
from shared.logging import get_logger

logger = get_logger(__name__)

#: 整体质量评分 ≤ 该值时自动归集 badcase 候选
LOW_SCORE_THRESHOLD = 2.0


class EvalOnlineScoreRow(Base):
    __tablename__ = "eval_online_scores"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    message_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    session_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    trace_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    question: Mapped[str] = mapped_column(Text, nullable=False, default="")
    answer_snippet: Mapped[str] = mapped_column(Text, nullable=False, default="")
    score_relevancy: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_overall: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[Any] = mapped_column(DateTime(timezone=True), default=_utcnow)


def _row_to_dict(row: EvalOnlineScoreRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "message_id": row.message_id,
        "session_id": row.session_id,
        "trace_id": row.trace_id,
        "question": row.question,
        "answer_snippet": row.answer_snippet,
        "score_relevancy": row.score_relevancy,
        "score_overall": row.score_overall,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def parse_judge_scores(text: str) -> dict[str, float] | None:
    """从 judge 回答中提取 {"relevancy": 0~1, "overall": 1~5}；失败返回 None。"""
    match = re.search(r"\{[^{}]*\}", str(text or ""), re.S)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    relevancy = data.get("relevancy")
    overall = data.get("overall")
    if not isinstance(relevancy, (int, float)) or not isinstance(overall, (int, float)):
        return None
    relevancy = min(max(float(relevancy), 0.0), 1.0)
    overall = min(max(float(overall), 1.0), 5.0)
    return {"relevancy": relevancy, "overall": overall}


class OnlineJudgeService:
    def __init__(self, db: Database, llm: Any, case_store: Any = None) -> None:
        self.db = db
        self.llm = llm
        self.case_store = case_store
        self.last_run_at: str | None = None

    # ---------- 抽样 ----------

    async def sample_recent_answers(self, limit: int | None = None) -> list[dict[str, Any]]:
        """最近 assistant 消息配对同会话前置 user 问题；已评分的剔除。"""
        from shared.chat_store import ChatMessageRow

        size = int(limit or settings.eval_online_sample_size)
        async with self.db.session() as session:
            rows = (
                (
                    await session.execute(
                        select(ChatMessageRow)
                        .order_by(ChatMessageRow.created_at.desc())
                        .limit(200)
                    )
                )
                .scalars()
                .all()
            )
            scored_ids = set(
                (
                    await session.execute(select(EvalOnlineScoreRow.message_id))
                )
                .scalars()
                .all()
            )

        items: list[dict[str, Any]] = []
        seen_users: dict[str, dict[str, Any]] = {}
        for row in reversed(rows):  # 时间正序扫描，便于配对前置问题
            if row.role == "user":
                seen_users[row.session_id] = {
                    "message_id": row.id,
                    "content": row.content,
                    "trace_id": row.trace_id,
                }
                continue
            if row.role != "assistant" or row.id in scored_ids:
                continue
            user_msg = seen_users.get(row.session_id)
            if user_msg is None or not str(user_msg["content"]).strip():
                continue
            items.append(
                {
                    "message_id": row.id,
                    "session_id": row.session_id,
                    "trace_id": row.trace_id or user_msg.get("trace_id"),
                    "question": str(user_msg["content"]),
                    "answer": row.content,
                }
            )
            if len(items) >= size:
                break
        return items

    # ---------- 打分 ----------

    async def judge_item(self, question: str, answer: str) -> dict[str, float] | None:
        prompt = (
            "你是问答质量 judge。依据以下评分标准输出严格 JSON：\n"
            '- "relevancy": 回答与问题的相关性，0~1\n'
            '- "overall": 综合质量分，1~5（正确、切题、有帮助为高）\n'
            "只输出 JSON，不要其他文字。\n\n"
            f"[用户问题]\n{question}\n\n[助手回答]\n{answer or '（空）'}"
        )
        try:
            result = await self.llm.chat(
                [
                    {"role": "system", "content": "You are a strict QA quality judge."},
                    {"role": "user", "content": prompt},
                ]
            )
        except Exception as exc:  # noqa: BLE001 — 单条失败跳过
            logger.warning("online judge call failed: %s", exc)
            return None
        content = result
        if isinstance(result, dict):
            try:
                content = result["choices"][0]["message"]["content"]
            except (KeyError, TypeError, IndexError):
                content = str(result)
        return parse_judge_scores(str(content))

    async def _record(self, item: dict[str, Any], scores: dict[str, float]) -> None:
        async with self.db.session() as session:
            session.add(
                EvalOnlineScoreRow(
                    id=str(uuid4()),
                    message_id=item["message_id"],
                    session_id=item.get("session_id"),
                    trace_id=item.get("trace_id"),
                    question=item["question"][:2000],
                    answer_snippet=str(item.get("answer") or "")[:1000],
                    score_relevancy=scores["relevancy"],
                    score_overall=scores["overall"],
                )
            )
            await session.commit()

    # ---------- 主流程 ----------

    async def run_cycle(self, *, sample_size: int | None = None) -> dict[str, Any]:
        """执行一轮抽样评测；返回统计与漂移结论。"""
        items = await self.sample_recent_answers(sample_size)
        judged = skipped = collected = 0
        for item in items:
            scores = await self.judge_item(item["question"], item["answer"])
            if scores is None:
                skipped += 1
                continue
            await self._record(item, scores)
            judged += 1
            if scores["overall"] <= LOW_SCORE_THRESHOLD and self.case_store is not None:
                try:
                    await self.case_store.add_candidate(
                        tenant_id="system",
                        question=item["question"],
                        source="online_judge",
                        session_id=item.get("session_id"),
                        trace_id=item.get("trace_id"),
                        reason=f"在线 judge 低分：overall={scores['overall']:.1f}",
                    )
                    collected += 1
                except Exception as exc:  # noqa: BLE001 — 回流失败不影响评测
                    logger.warning("online badcase collect failed: %s", exc)

        drift = await self.detect_drift()
        self.last_run_at = _utcnow().isoformat()
        return {"sampled": len(items), "judged": judged, "skipped_parse": skipped,
                "badcase_collected": collected, "drift": drift}

    # ---------- 漂移 ----------

    @staticmethod
    def _normalized_avg(rows: list[EvalOnlineScoreRow]) -> dict[str, float | None]:
        rel = [r.score_relevancy for r in rows if r.score_relevancy is not None]
        overall = [r.score_overall for r in rows if r.score_overall is not None]
        return {
            "relevancy": sum(rel) / len(rel) if rel else None,
            "overall_norm": (sum(overall) / len(overall)) / 5.0 if overall else None,
            "count": len(rows),
        }

    async def detect_drift(self) -> dict[str, Any]:
        """当前窗口 vs 上一窗口的归一化均值对比；不利变化超阈值即判漂移。"""
        window = timedelta(hours=settings.eval_online_window_hours)
        now = _utcnow()
        cur_start, prev_start = now - window, now - 2 * window
        async with self.db.session() as session:
            current = (
                (
                    await session.execute(
                        select(EvalOnlineScoreRow).where(
                            EvalOnlineScoreRow.created_at >= cur_start
                        )
                    )
                )
                .scalars()
                .all()
            )
            previous = (
                (
                    await session.execute(
                        select(EvalOnlineScoreRow).where(
                            EvalOnlineScoreRow.created_at >= prev_start,
                            EvalOnlineScoreRow.created_at < cur_start,
                        )
                    )
                )
                .scalars()
                .all()
            )

        cur = self._normalized_avg(current)
        prev = self._normalized_avg(previous)
        regressed: list[str] = []
        for key in ("relevancy", "overall_norm"):
            p, c = prev.get(key), cur.get(key)
            if isinstance(p, float) and isinstance(c, float):
                if p - c > settings.eval_online_drift_threshold:
                    regressed.append(key)

        drift = {
            "window_hours": settings.eval_online_window_hours,
            "current": {k: v for k, v in cur.items() if k != "count"},
            "previous": {k: v for k, v in prev.items() if k != "count"},
            "current_count": cur["count"],
            "previous_count": prev["count"],
            "threshold": settings.eval_online_drift_threshold,
            "regressed_metrics": regressed,
            "regressed": bool(regressed),
        }
        if drift["regressed"]:
            await self._alert(drift)
        return drift

    async def _alert(self, drift: dict[str, Any]) -> None:
        url = settings.eval_alert_webhook_url
        payload = {"type": "eval_drift", **drift}
        if not url:
            logger.warning("eval drift detected (no webhook configured): %s", payload)
            return
        try:
            import httpx

            async with httpx.AsyncClient(timeout=10) as client:
                await client.post(url, json=payload)
        except Exception as exc:  # noqa: BLE001 — 告警失败只记日志
            logger.error("eval drift webhook failed: %s", exc)


async def online_loop(service: OnlineJudgeService) -> None:
    """后台循环：立即跑一轮后按配置间隔重复；异常不退出。"""
    while True:
        try:
            report = await service.run_cycle()
            logger.info("online eval cycle: %s", report)
        except Exception as exc:  # noqa: BLE001 — 循环永不因单轮失败退出
            logger.error("online eval cycle failed: %s", exc)
        await asyncio.sleep(settings.eval_online_interval_seconds)
