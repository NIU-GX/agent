"""上下文管理：token 启发式估算 + 超限自动压缩（compaction）。

估算无重型依赖（不引 tokenizer）：len(text)//3 + 每消息固定开销。
压缩保留 system 与最近 keep_recent 条消息原文，其余经一次 LLM 调用摘要为
单条带 [compact] 标记的 user 消息；仍超预算则以砍半保留段重试，
直至满足预算或保留段仅剩最近 1 条（不递归摘要摘要、不改动保留段原文）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from shared.config import settings
from shared.logging import get_logger

from agent_core.prompts import BuiltinPromptProvider, PromptProvider

logger = get_logger(__name__)

COMPACT_MARKER = "[compact]"

#: 每条消息的固定开销（role/结构 token 经验值）
_PER_MESSAGE_OVERHEAD = 8


def _content_text(message: dict[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if content is None:
        calls = message.get("tool_calls") or []
        parts = []
        for call in calls:
            fn = call.get("function") or {}
            parts.append(f"{fn.get('name')}{fn.get('arguments') or ''}")
        return "".join(parts)
    return json.dumps(content, ensure_ascii=False)


def estimate_tokens(text: str) -> int:
    """启发式 token 估算：中文约 1 token / 1.5 字符、英文约 1 token / 4 字符取中。"""
    return len(text or "") // 3


def estimate_conversation(system: str, messages: list[dict[str, Any]]) -> int:
    """system + transcript 的粗粒度 token 占用估算。"""
    total = estimate_tokens(system) + _PER_MESSAGE_OVERHEAD
    for msg in messages or []:
        total += estimate_tokens(_content_text(msg)) + _PER_MESSAGE_OVERHEAD
    return total


@dataclass
class FitResult:
    """fit 结果：可直接送入 LLM 的消息视图与可选压缩信息。"""

    messages: list[dict[str, Any]]
    compaction: dict[str, Any] | None = field(default=None)


class ContextManager:
    """预算内零开销；超限触发一次 LLM 摘要压缩并保证结果可执行。"""

    def __init__(
        self,
        llm: Any,
        *,
        prompts: PromptProvider | None = None,
        budget: int | None = None,
        threshold: float | None = None,
        keep_recent: int | None = None,
    ) -> None:
        self.llm = llm
        self.prompts: PromptProvider = prompts or BuiltinPromptProvider()
        self.budget = int(budget or settings.agent_context_budget)
        self.threshold = float(threshold if threshold is not None else settings.agent_compact_threshold)
        self.keep_recent = int(keep_recent or settings.agent_keep_recent_messages)

    @property
    def limit(self) -> int:
        return max(1, int(self.budget * self.threshold))

    async def fit(self, system: str, messages: list[dict[str, Any]]) -> FitResult:
        """超预算则压缩；预算内原样返回（零额外 LLM 调用、零消息变更）。"""
        msgs = list(messages or [])
        before = estimate_conversation(system, msgs)
        if before <= self.limit or not msgs:
            return FitResult(messages=msgs)

        keep = max(1, self.keep_recent)
        while True:
            cut = self._safe_cut(msgs, len(msgs) - keep)
            dropped = msgs[:cut]
            kept = msgs[cut:]
            if not dropped:
                # 已无可丢弃内容（保留段即全部）：尽力返回，不抛错
                return FitResult(messages=msgs, compaction=self._info(before, before, 0))
            summary = await self._summarize(dropped)
            compacted_msgs = [summary]
            compacted_msgs.extend(kept)
            after = estimate_conversation(system, compacted_msgs)
            info = self._info(before, after, len(dropped))
            if after <= self.limit or keep <= 1:
                logger.info(
                    "context compacted: %s -> %s tokens, dropped=%s",
                    before, after, len(dropped),
                )
                return FitResult(messages=compacted_msgs, compaction=info)
            keep = max(1, keep // 2)

    def _safe_cut(self, messages: list[dict[str, Any]], cut: int) -> int:
        """切点落在 tool 结果上时左移到其 assistant(tool_calls) 父消息，保持配对完整。"""
        cut = max(0, min(cut, len(messages)))
        while cut > 0 and messages[cut].get("role") == "tool":
            cut -= 1
        return cut

    async def _summarize(self, dropped: list[dict[str, Any]]) -> dict[str, Any]:
        """将更早轮次一次 LLM 摘要为带 compacted 标记的 user 消息。"""
        transcript = "\n".join(
            f"[{idx}] {m.get('role')}: {_content_text(m)[:2000]}"
            for idx, m in enumerate(dropped)
        )
        system = self.prompts.get(
            "context.compact",
            "你是会话摘要器。把以下对话前情压缩成要点摘要，保留关键事实、"
            "工具调用结论、数字与决定；用简洁中文输出。",
        )
        try:
            body = await self.llm.chat(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": transcript[:16000]},
                ],
                temperature=0.0,
            )
            summary = str(body["choices"][0]["message"]["content"] or "").strip()
        except Exception as exc:  # noqa: BLE001 — 摘要失败退化为截断拼接，不阻塞循环
            logger.warning("compaction summarize failed: %s", exc)
            tail = _content_text(dropped[-1])[:800]
            summary = f"（摘要生成失败，仅保留最近被压缩消息结尾）{tail}"
        return {
            "role": "user",
            "content": f"{COMPACT_MARKER} 会话前情摘要：\n{summary}",
        }

    @staticmethod
    def _info(before: int, after: int, dropped: int) -> dict[str, Any]:
        return {
            "before": int(before),
            "after": int(after),
            "dropped_messages": int(dropped),
        }
