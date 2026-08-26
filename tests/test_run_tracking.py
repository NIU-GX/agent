"""run_tracking 测试：成功 / 失败 / HITL 三路径终态落库，异常经 finally 兜底。"""

from __future__ import annotations

import pytest

pytest.importorskip("aiosqlite")

from shared.schemas import ChatEvent


def _ev(event_type: str, **data) -> ChatEvent:
    return ChatEvent(type=event_type, data=data)


class FakeStore:
    """内存版 run store，记录 create/finish 调用序列。"""

    def __init__(self) -> None:
        self.created: dict[str, dict] = {}
        self.finished: dict[str, dict] = {}

    async def create(self, *, run_id, session_id, strategy=None, trace_id=None, tenant_id=None, status="running"):
        self.created[run_id] = {
            "session_id": session_id,
            "strategy": strategy,
            "tenant_id": tenant_id,
            "status": status,
        }
        return {"run_id": run_id, "status": status}

    async def finish(self, run_id, status, *, steps=0, prompt_tokens=0, completion_tokens=0,
                     compactions=0, error=None, trace_id=None, langfuse_url=None):
        self.finished[run_id] = {
            "status": status,
            "steps": steps,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "compactions": compactions,
            "error": error,
            "trace_id": trace_id,
        }
        return {"run_id": run_id, "status": status}


async def _wrap(store, events, run_id="r1"):
    from app.core.run_tracking import track_run

    out = []
    async for ev in track_run(
        store,
        _agen(events),
        run_id=run_id,
        session_id="sess",
        tenant_id="t1",
        strategy="react",
    ):
        out.append(ev)
    return out


async def _agen(events):
    for e in events:
        yield e


@pytest.mark.asyncio
async def test_success_path_writes_succeeded_with_metrics():
    store = FakeStore()
    events = [
        _ev("run_started", run_id="r1", strategy="react", trace_id="tr-0"),
        _ev("tool_call", call_id="c1", name="retrieve"),
        _ev("tool_result", call_id="c1", name="retrieve", ok=True),
        _ev(
            "run_finished",
            status="succeeded",
            answer="答案",
            usage={"prompt_tokens": 100, "completion_tokens": 50, "steps": 2, "compactions": 1},
            trace_id="tr-9",
            langfuse_url="http://lf/tr-9",
        ),
    ]
    out = await _wrap(store, events)
    assert [e.type for e in out] == [e.type for e in events]  # 事件原样转发
    assert store.created["r1"]["status"] == "running"
    fin = store.finished["r1"]
    assert fin["status"] == "succeeded"
    assert fin["steps"] == 2 and fin["compactions"] == 1
    assert fin["prompt_tokens"] == 100 and fin["completion_tokens"] == 50
    assert fin["trace_id"] == "tr-9"


@pytest.mark.asyncio
async def test_failure_path_writes_failed_with_error():
    store = FakeStore()
    events = [
        _ev("run_started", run_id="rf", strategy="react"),
        _ev("run_failed", message="网关熔断", run_id="rf"),
    ]
    await _wrap(store, events, run_id="rf")
    fin = store.finished["rf"]
    assert fin["status"] == "failed"
    assert fin["error"] == "网关熔断"


@pytest.mark.asyncio
async def test_hitl_path_writes_awaiting_hitl():
    store = FakeStore()
    events = [
        _ev("run_started", run_id="rh", strategy="plan_execute"),
        _ev("hitl_required", kind="tool_permission", payload={}, run_id="rh"),
    ]
    await _wrap(store, events, run_id="rh")
    assert store.finished["rh"]["status"] == "awaiting_hitl"


@pytest.mark.asyncio
async def test_exception_in_stream_still_finalizes_via_finally():
    store = FakeStore()

    from app.core.run_tracking import track_run

    async def exploding():
        yield _ev("run_started", run_id="rx")
        raise RuntimeError("mid-stream crash")

    with pytest.raises(RuntimeError):
        async for _ in track_run(store, exploding(), run_id="rx", session_id="s"):
            pass

    fin = store.finished["rx"]
    assert fin["status"] == "failed"
    assert "mid-stream crash" in fin["error"]
