"""harness 事件层测试：v2 事件集构造/序列化 + transcript 增量投影。"""

from __future__ import annotations

import json

from agent_core.harness.events import EventProjector, chunk_text, parse_plan_steps
from shared.schemas import V2_EVENT_TYPES, ChatEvent


def _assistant_tool_call(call_id: str, name: str, arguments: dict | str):
    raw = json.dumps(arguments, ensure_ascii=False) if isinstance(arguments, dict) else arguments
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": name, "arguments": raw}}
        ],
    }


def _tool_msg(call_id: str, payload: dict, name: str = "retrieve") -> dict:
    return {
        "role": "tool",
        "tool_call_id": call_id,
        "name": name,
        "content": json.dumps(payload, ensure_ascii=False),
    }


# ---------------- 1.1 v2 事件集 ----------------

def test_v2_event_types_complete():
    expected = {
        "run_started", "thought", "plan", "tool_call", "tool_result",
        "agent_started", "agent_finished", "citation", "message_delta",
        "context_compacted", "run_finished", "run_failed", "hitl_required",
    }
    assert set(V2_EVENT_TYPES) == expected


def test_v2_event_construct_and_serialize():
    ev = ChatEvent(
        type="run_finished",
        data={
            "status": "succeeded",
            "answer": "答案",
            "citations": [],
            "plan_steps": [],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5, "steps": 2, "compactions": 0},
            "run_id": "r1",
            "trace_id": "t1",
        },
    )
    dumped = ev.model_dump()
    assert dumped["type"] == "run_finished"
    assert dumped["data"]["usage"]["steps"] == 2
    # 旧事件类型不再存在于类型集中
    for legacy in ("token", "tool_start", "tool_end", "intent", "strategy", "final", "error"):
        assert legacy not in V2_EVENT_TYPES


# ---------------- 1.2 投影器 ----------------

def test_project_tool_call_then_result_by_call_id():
    p = EventProjector()
    transcript_1 = [{"role": "user", "content": "q"}, _assistant_tool_call("c1", "retrieve", {"query": "q"})]
    events_1 = p.project(transcript_1)
    assert [e.type for e in events_1] == ["tool_call"]
    assert events_1[0].data["call_id"] == "c1"
    assert events_1[0].data["name"] == "retrieve"
    assert events_1[0].data["arguments"] == {"query": "q"}

    transcript_2 = [*transcript_1, _tool_msg("c1", {"ok": True, "context": "x"})]
    events_2 = p.project(transcript_2)
    assert [e.type for e in events_2] == ["tool_result"]
    assert events_2[0].data["call_id"] == "c1"
    assert events_2[0].data["ok"] is True
    assert "error_code" not in events_2[0].data


def test_project_plain_text_buffers_until_final():
    p = EventProjector()
    # 纯文本先缓冲：不立即发事件
    t1 = [{"role": "user", "content": "q"}, {"role": "assistant", "content": "中间想法"}]
    assert p.project(t1) == []
    # 被后续 tool_call 推翻 → 定性为 thought
    t2 = [*t1, _assistant_tool_call("c1", "calculator", {"expression": "1+1"})]
    events = p.project(t2)
    assert [e.type for e in events] == ["thought", "tool_call"]
    assert events[0].data["text"] == "中间想法"

    # 终答经 finalize 以 message_delta 重放
    p.project([*t2, {"role": "tool", "tool_call_id": "c1", "name": "calculator",
                     "content": json.dumps({"ok": True})},
               {"role": "assistant", "content": "最终答案内容"}])
    final_events = p.finalize("最终答案内容")
    assert all(e.type == "message_delta" for e in final_events)
    assert "".join(e.data["text"] for e in final_events) == "最终答案内容"


def test_project_plan_and_subagent_pairs():
    p = EventProjector()
    plan_events = p.project_plan(["第一步", "第二步"])
    assert [e.type for e in plan_events] == ["plan"]
    assert plan_events[0].data["steps"] == ["第一步", "第二步"]

    transcript = [
        {"role": "user", "content": "goal"},
        _assistant_tool_call("s1", "spawn_subagent", {"goal": "检索A库并总结", "tools": ["retrieve"]}),
        _tool_msg("s1", {"ok": True, "answer": "子代理结论"}, name="spawn_subagent"),
    ]
    events = p.project(transcript)
    types = [e.type for e in events]
    assert types == ["tool_call", "agent_started", "tool_result", "agent_finished"]
    started = next(e for e in events if e.type == "agent_started")
    finished = next(e for e in events if e.type == "agent_finished")
    assert started.data["goal"] == "检索A库并总结"
    assert finished.data["ok"] is True


def test_historical_pairs_not_replayed_on_backfill():
    """多轮/恢复重放：锚点跳过历史后只投影新消息。"""
    p = EventProjector()
    historical = [
        {"role": "user", "content": "旧问题"},
        _assistant_tool_call("h1", "retrieve", {"query": "x"}),
        _tool_msg("h1", {"ok": True}),
        {"role": "assistant", "content": "旧回答"},
    ]
    # 锚点跳过历史（skip_to 由 runtime 调用）
    p.skip_to(4)
    fresh_tail = [_assistant_tool_call("n1", "calculator", {"expression": "1+1"})]
    events = p.project(historical + fresh_tail)
    assert [e.type for e in events] == ["tool_call"]  # 只投影新消息
    # 恢复重入重放未完成 tool_call：结果事件仍正常配对发出
    events_2 = p.project(
        historical + fresh_tail + [_tool_msg("n1", {"ok": True, "result": 2}, name="calculator")]
    )
    types = [e.type for e in events_2]
    assert types == ["tool_result"]


def test_project_compaction_payload():
    p = EventProjector()
    events = p.project_compaction(before=1000, after=300, dropped_messages=14)
    assert len(events) == 1
    data = events[0].data
    assert data == {"before": 1000, "after": 300, "dropped_messages": 14}


def test_resync_after_compaction_drops_stale_pending():
    p = EventProjector()
    p.project([_assistant_tool_call("c1", "retrieve", {"query": "q"})])
    compacted = [{"role": "user", "content": "[compact] 摘要"}, {"role": "user", "content": "问题"}]
    p.resync_after_compaction(compacted)
    # 已被压缩掉的工具结果不再等待；新消息正常投影且不误发旧配对事件
    events = p.project(compacted + [{"role": "assistant", "content": "新回答"}])
    assert [e.type for e in events] == []


def test_thoughts_diff_only_new_entries():
    p = EventProjector()
    first = p.project_thoughts(["a"])
    second = p.project_thoughts(["a", "b"])
    assert [e.data["text"] for e in first] == ["a"]
    assert [e.data["text"] for e in second] == ["b"]
    assert p.project_thoughts(["a", "b"]) == []


def test_chunk_text_sentence_boundaries():
    short = chunk_text("短答案")
    assert short == ["短答案"]
    long_text = (
        "第一句话。第二句话！第三句话？第四句话。第五句话！第六句话？第七句话。"
        "第八句话！第九句话？第十句话。第十一句没有结尾的尾巴"
    )
    chunks = chunk_text(long_text)
    assert "".join(chunks) == long_text
    assert len(chunks) >= 2


def test_parse_plan_steps_numbered_lines():
    steps = parse_plan_steps("1. 检索资料\n2、计算合计\n3) 汇总作答")
    assert steps == ["检索资料", "计算合计", "汇总作答"]
    assert parse_plan_steps("") == []
