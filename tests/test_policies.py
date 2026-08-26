"""策略 policy 测试：三策略 system 组装、plan 首步计划指令与 multi_agent 映射。"""

from __future__ import annotations

from agent_core.policies import CotPolicy, PlanPolicy, ReactPolicy, policy_for
from agent_core.prompts import BuiltinPromptProvider
from agent_core.tools.registry import ToolRegistry


class _FakeSkills:
    def format_catalog_prompt(self) -> str:
        return "- kb-qa [L0]: 企业知识库问答"


def test_cot_policy_system_contains_prompt_and_catalog():
    tools = ToolRegistry(skills=_FakeSkills())
    policy = CotPolicy(BuiltinPromptProvider())
    system = policy.build_system(tools=tools, unlocked={"http_get"}, skill_instructions=[])
    assert "Chain-of-Thought" in system or "逐步推理" in system
    assert "Tools 目录" in system
    assert "retrieve" in system
    assert "Skills 目录" in system


def test_react_policy_system_contains_prompt_catalog_and_skill_body():
    tools = ToolRegistry()
    policy = ReactPolicy(BuiltinPromptProvider())
    system = policy.build_system(
        tools=tools,
        unlocked=set(),
        skill_instructions=["## Skill: kb-qa\n优先检索知识库"],
    )
    assert "ReAct Agent" in system
    assert "Tools 目录" in system and "calculator" in system
    assert "已激活 Skill 指令" in system and "优先检索知识库" in system


def test_plan_policy_first_step_prefix_instruction():
    tools = ToolRegistry()
    policy = PlanPolicy(BuiltinPromptProvider())
    wrapped = policy.wrap_first_user("对比两份文档")
    assert "对比两份文档" in wrapped
    assert "计划" in wrapped  # 首步消息带计划指令
    assert policy.expects_plan_first is True

    system = policy.build_system(tools=tools, unlocked=set(), skill_instructions=[])
    assert "单步" in system or "执行" in system
    assert "Tools 目录" in system


def test_multi_agent_maps_to_plan_with_delegation_hint():
    """multi_agent 路由 → plan policy + spawn_subagent 派工提示（D3 迁移）。"""
    runtime_policy_cls = PlanPolicy(BuiltinPromptProvider(), delegation=True)
    assert runtime_policy_cls.delegation is True
    system = runtime_policy_cls.build_system(
        tools=ToolRegistry(), unlocked={"spawn_subagent"}, skill_instructions=[], agents=["rag", "web", "synth"]
    )
    assert "spawn_subagent" in system
    assert "多智能体" in system or "派" in system


def test_policy_for_factory_mapping():
    assert isinstance(policy_for("cot", None), CotPolicy)
    assert isinstance(policy_for("react", None), ReactPolicy)
    assert isinstance(policy_for("plan", None), PlanPolicy)
    # 未知名称回退 react
    assert isinstance(policy_for("unknown", None), ReactPolicy)


def test_runtime_maps_strategy_to_policy():
    from agent_core.runtime import AgentRuntime
    from shared.schemas import AgentStrategy

    class _R:  # 最小 stub 避免构造完整依赖
        prompts = BuiltinPromptProvider()

    mapping = AgentRuntime._policy_for
    assert mapping(AgentStrategy.COT, _R(), []).name == "cot"
    assert mapping(AgentStrategy.REACT, _R(), []).name == "react"
    assert mapping(AgentStrategy.PLAN_EXECUTE, _R(), []).name == "plan"
    multi = mapping(AgentStrategy.MULTI_AGENT, _R(), ["rag", "web", "synth"])
    assert multi.name == "plan"
    assert isinstance(multi, PlanPolicy) and multi.delegation is True
