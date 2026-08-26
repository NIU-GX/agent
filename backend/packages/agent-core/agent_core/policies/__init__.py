"""策略即配置：在统一 harness loop 之上注入的 prompt policy。

CoT / ReAct / Plan-Execute 不再各自建图；policy 仅负责：
- build_system：组装 system 提示（基础提示词 + Skills/Tools 目录 + 已激活 Skill 指令）
- plan 策略额外在首条用户消息追加「先列计划」指令（expects_plan_first）
复用既有 prompts 键值（cot.system / react.system / plan_execute.*）。
"""

from __future__ import annotations

from typing import Any, Protocol

from agent_core.prompts import BuiltinPromptProvider, PromptProvider


class ToolCatalogSource(Protocol):
    """policy 组装目录所需的最小工具注册表接口。"""

    def format_catalog_prompt(self, unlocked: set[str] | None = None) -> str: ...


class Policy:
    """policy 基类：统一的 system 组装。"""

    name: str = "react"
    #: plan 策略为 True：首步响应被定性为计划消息，循环不因无 tool_calls 而终结
    expects_plan_first: bool = False

    def __init__(self, prompts: PromptProvider | None = None) -> None:
        self.prompts: PromptProvider = prompts or BuiltinPromptProvider()

    def build_system(
        self,
        *,
        tools: Any,
        unlocked: set[str] | None = None,
        skill_instructions: list[str] | None = None,
        agents: list[str] | None = None,
    ) -> str:
        unlocked = unlocked or set()
        skill_catalog = ""
        if getattr(tools, "skills", None):
            skill_catalog = tools.skills.format_catalog_prompt()
        tool_catalog = tools.format_catalog_prompt(unlocked=unlocked)
        sections = [
            self._base_prompt(agents=agents),
            f"## Skills 目录 (L0)\n{skill_catalog}",
            f"## Tools 目录 (L0)\n{tool_catalog}",
        ]
        skill_body = "\n\n".join(skill_instructions or [])
        if skill_body:
            sections.append(f"## 已激活 Skill 指令 (L1)\n{skill_body}")
        return "\n\n".join(parts for parts in sections if parts)

    def _base_prompt(self, *, agents: list[str] | None = None) -> str:
        raise NotImplementedError

    def wrap_first_user(self, content: str) -> str:
        """首条用户消息包装；仅 plan 策略追加计划前缀指令。"""
        return content


class CotPolicy(Policy):
    name = "cot"

    def _base_prompt(self, *, agents: list[str] | None = None) -> str:
        return self.prompts.get("cot.system")


class ReactPolicy(Policy):
    name = "react"

    def _base_prompt(self, *, agents: list[str] | None = None) -> str:
        # Critic 逻辑并入提示：作答前自评（引用充分性 / 幻觉自查）后给出终答
        return self.prompts.get("react.system")


class PlanPolicy(Policy):
    name = "plan"
    expects_plan_first = True

    def __init__(
        self,
        prompts: PromptProvider | None = None,
        *,
        delegation: bool = False,
    ) -> None:
        super().__init__(prompts)
        #: multi_agent 路由映射时为 True：提示模型用 spawn_subagent 并行派工
        self.delegation = delegation

    def _base_prompt(self, *, agents: list[str] | None = None) -> str:
        base = self.prompts.get("plan_execute.executor")
        if self.delegation:
            targets = ", ".join(a for a in (agents or []) if a != "synth")
            hint = (
                "多智能体协作模式：将可并行的独立子任务用 spawn_subagent 工具派发给"
                "子代理执行（goal 写清目标、tools 给出该子任务需要的工具白名单），"
                "最后合并各子代理结论汇总作答。"
            )
            if targets:
                hint += f"建议的分工角色：{targets}。"
            base = f"{base}\n\n{hint}"
        return base

    def wrap_first_user(self, content: str) -> str:
        instruction = self.prompts.get(
            "plan.first_step",
            "先列出执行计划（2-5 个编号步骤），随后逐步执行完成。",
        )
        return f"{content}\n\n[{instruction}]"


def policy_for(name: str, prompts: PromptProvider | None = None, **kwargs: Any) -> Policy:
    policies = {
        CotPolicy.name: CotPolicy,
        ReactPolicy.name: ReactPolicy,
        PlanPolicy.name: PlanPolicy,
    }
    cls = policies.get(name, ReactPolicy)
    return cls(prompts, **kwargs) if cls is PlanPolicy else cls(prompts)
