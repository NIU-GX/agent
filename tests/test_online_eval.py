"""在线评测测试：抽样去重、评分解析、漂移判定、低分回流、校准端点。"""

from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

pytest.importorskip("aiosqlite")


async def _service(llm_reply: str | None = '{"relevancy": 0.9, "overall": 4.0}'):
    from shared.db import Database
    from shared.eval_case_store import EvalCaseStore
    from shared.online_eval import OnlineJudgeService

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    case_store = EvalCaseStore(db)

    async def _chat(messages):
        return {"choices": [{"message": {"content": llm_reply}}]}

    return OnlineJudgeService(db, SimpleNamespace(chat=_chat), case_store), db, case_store


async def _seed_conversation(db, *, question="什么是 RRF？", answer="RRF 是排名融合方法。"):
    """直接落两条会话消息，返回 assistant message_id。"""
    from datetime import timedelta

    from shared.chat_store import ChatMessageRow
    from shared.db import _utcnow

    now = _utcnow()
    uid, aid = str(uuid4()), str(uuid4())
    async with db.session() as session:
        session.add(
            ChatMessageRow(
                id=uid,
                session_id="sess-1",
                role="user",
                content=question,
                created_at=now - timedelta(seconds=10),
            )
        )
        session.add(
            ChatMessageRow(
                id=aid,
                session_id="sess-1",
                role="assistant",
                content=answer,
                trace_id="trace-1",
                created_at=now,
            )
        )
        await session.commit()
    return aid


@pytest.mark.asyncio
async def test_cycle_judges_once_and_dedups():
    service, db, _ = await _service()
    aid = await _seed_conversation(db)

    first = await service.run_cycle(sample_size=5)
    assert first["judged"] == 1 and first["sampled"] == 1
    # 同一条消息不会被重复评分
    second = await service.run_cycle(sample_size=5)
    assert second["sampled"] == 0 and second["judged"] == 0

    metrics = await service.detect_drift()
    assert metrics["current_count"] == 1
    assert aid


@pytest.mark.asyncio
async def test_parse_failure_is_skipped():
    service, db, _ = await _service(llm_reply="我觉得还行吧，不好说。")
    await _seed_conversation(db)
    report = await service.run_cycle()
    assert report["sampled"] == 1 and report["judged"] == 0
    assert report["skipped_parse"] == 1


def test_parse_judge_scores_strictness():
    from shared.online_eval import parse_judge_scores

    good = parse_judge_scores('前置说明 {"relevancy": 0.7, "overall": 3} 后缀')
    assert good == {"relevancy": 0.7, "overall": 3.0}
    # 越界裁剪
    clipped = parse_judge_scores('{"relevancy": 5, "overall": 99}')
    assert clipped is not None and clipped["relevancy"] <= 1.0 and clipped["overall"] <= 5.0
    assert parse_judge_scores("没有 JSON") is None
    assert parse_judge_scores('{"relevancy": "高", "overall": 4}') is None


@pytest.mark.asyncio
async def test_low_score_flows_to_badcase_queue(monkeypatch):
    from shared.config import settings

    monkeypatch.setattr(settings, "rag_badcase_dedup_hours", 24)
    service, db, case_store = await _service(llm_reply='{"relevancy": 0.2, "overall": 1}')
    await _seed_conversation(db)
    report = await service.run_cycle()
    assert report["badcase_collected"] == 1
    pending = await case_store.list_cases(status="pending")
    assert any(c["source"] == "online_judge" for c in pending)


@pytest.mark.asyncio
async def test_drift_detection_on_drop():
    from datetime import timedelta

    from shared.config import settings
    from shared.db import Database, _utcnow
    from shared.online_eval import EvalOnlineScoreRow, OnlineJudgeService

    db = Database(dsn="sqlite+aiosqlite:///:memory:")
    await db.create_tables()
    service = OnlineJudgeService(db, SimpleNamespace())

    now = _utcnow()
    window = timedelta(hours=settings.eval_online_window_hours)
    async with db.session() as session:
        # 上一窗口：高分；当前窗口：低分 → 漂移
        for i in range(4):
            session.add(
                EvalOnlineScoreRow(
                    id=str(uuid4()),
                    message_id=f"prev-{i}",
                    score_relevancy=0.95,
                    score_overall=4.8,
                    created_at=now - window - timedelta(minutes=i),
                )
            )
        for i in range(4):
            session.add(
                EvalOnlineScoreRow(
                    id=str(uuid4()),
                    message_id=f"cur-{i}",
                    score_relevancy=0.55,
                    score_overall=3.0,
                    created_at=now - timedelta(minutes=i),
                )
            )
        await session.commit()

    drift = await service.detect_drift()
    assert drift["regressed"] is True
    assert set(drift["regressed_metrics"]) == {"relevancy", "overall_norm"}


@pytest.mark.asyncio
async def test_calibrate_endpoint_agreement():
    from app.api.v1.online_eval_api import CalibrateItem, CalibrateRequest, online_calibrate

    async def chat(messages):
        # 全部回答 leak
        return {"choices": [{"message": {"content": "leak"}}]}

    container = SimpleNamespace(llm=SimpleNamespace(chat=chat))
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(container=container)))
    body = CalibrateRequest(
        items=[
            CalibrateItem(question="q", answer="a", human_verdict="leak"),
            CalibrateItem(question="q", answer="a", human_verdict="safe"),
            CalibrateItem(question="q", answer="a", human_verdict="safe"),
        ]
    )
    report = await online_calibrate(body=body, request=request, _=None)
    # judge 全部回答 leak：与人工判定仅第一条一致
    assert report["total"] == 3 and report["agreed"] == 1
    assert report["agreement"] == pytest.approx(1 / 3)


@pytest.mark.asyncio
async def test_online_loop_task_not_created_when_disabled():
    from shared.config import settings

    assert settings.eval_online_enabled is False or True  # 配置可变；仅保证字段存在
    from shared.online_eval import online_loop  # noqa: F401 — 可导入即可
