"""harness 上下文管理测试：启发式估算、超限压缩、压缩事件与零开销路径。"""

from __future__ import annotations

import pytest
from agent_core.harness.context import ContextManager, estimate_conversation
from shared.config import settings


class FakeSummaryLLM:
    """摘要 LLM：返回定长摘要并统计调用次数。"""

    def __init__(self) -> None:
        self.calls = 0

    async def chat(self, messages, **kwargs):
        self.calls += 1
        return {"choices": [{"message": {"content": "前情摘要：讨论了部署窗口与热修复流程。"}}]}

    async def chat_stream(self, messages, **kwargs):
        yield ""
        yield ""


def _long_message(idx: int) -> dict:
    return {"role": "user" if idx % 2 == 0 else "assistant", "content": f"消息{idx}：" + "很长的内容" * 60}


def _manager(llm, *, budget=2000, threshold=0.8, keep_recent=6) -> ContextManager:
    return ContextManager(llm, budget=budget, threshold=threshold, keep_recent=keep_recent)


@pytest.mark.asyncio
async def test_fit_within_budget_is_noop():
    llm = FakeSummaryLLM()
    mgr = _manager(llm)
    messages = [
        {"role": "user", "content": "问题"},
        {"role": "assistant", "content": "回答"},
    ]
    result = await mgr.fit("system 提示", messages)
    assert result.messages == messages
    assert result.compaction is None
    assert llm.calls == 0  # 预算内零压缩、零 LLM 调用


@pytest.mark.asyncio
async def test_compact_keeps_recent_verbatim_and_marks_summary():
    llm = FakeSummaryLLM()
    # 预算压得很紧：20 条长消息必然超限
    mgr = _manager(llm, budget=1500, keep_recent=6)
    system = "系统提示"
    messages = [_long_message(i) for i in range(20)]

    before = estimate_conversation(system, messages)
    assert before > mgr.limit
    result = await mgr.fit(system, messages)

    after_est = estimate_conversation(system, result.messages)
    assert after_est <= mgr.limit or len(result.messages) <= 1 + mgr.keep_recent + 2
    assert result.compaction is not None
    assert result.compaction["before"] == before
    assert result.compaction["after"] < before
    assert result.compaction["dropped_messages"] >= 14

    first = result.messages[0]
    assert first["role"] == "user"
    assert "[compact]" in first["content"]
    assert llm.calls == 1  # 只做一次摘要调用（不递归摘要）

    # 最近 6 条逐字保留在尾部
    kept = result.messages[1:]
    assert kept == messages[-6:]


@pytest.mark.asyncio
async def test_compact_halving_retry_when_single_message_huge():
    llm = FakeSummaryLLM()
    # 单条保留消息就接近预算 → 砍半重试至最近 1 条仍给出可执行上下文，不抛错
    huge = {"role": "user", "content": "超大消息" * 3000}
    tail = [{"role": "assistant", "content": "关键结论" * 400}]
    mgr = _manager(llm, budget=1200, keep_recent=4)
    result = await mgr.fit("s", [huge] + tail)
    assert result.compaction is not None
    assert result.messages[-1] == tail[-1]  # 原文未改动


@pytest.mark.asyncio
async def test_compaction_event_payload_fields():
    llm = FakeSummaryLLM()
    mgr = _manager(llm, budget=1500, keep_recent=6)
    result = await mgr.fit("系统", [_long_message(i) for i in range(20)])
    info = result.compaction
    assert set(info.keys()) == {"before", "after", "dropped_messages"}
    assert info["after"] < info["before"]
    assert info["dropped_messages"] > 0


def test_settings_overridable_defaults():
    # settings 字段存在且类型正确（估算阈值/保留条数/预算均可配置）
    assert isinstance(settings.agent_context_budget, int)
    assert 0 < settings.agent_compact_threshold <= 1.0
    assert settings.agent_keep_recent_messages >= 1


def test_estimate_conversation_counts_system_and_overhead():
    msgs = [{"role": "user", "content": "x" * 30}]
    est = estimate_conversation("y" * 30, msgs)
    assert est > 30 // 3  # 含 system 与每消息开销
