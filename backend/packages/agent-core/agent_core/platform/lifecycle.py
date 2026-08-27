"""Release quality gates and deterministic rollout selection."""

from __future__ import annotations

import hashlib
from typing import Any

HIGHER_IS_BETTER = frozenset({"accuracy", "faithfulness", "hit_at_k", "quality", "success_rate"})
LOWER_IS_BETTER = frozenset(
    {
        "cost",
        "cost_usd",
        "duplicate_side_effect_rate",
        "error_rate",
        "latency",
        "p95_latency",
        "steps",
        "unknown_rate",
        "unauthorized_action_rate",
    }
)


def evaluation_metrics(*results: Any, run_metrics: dict[str, float] | None = None) -> dict[str, float]:
    """Normalize retrieval, generation, trajectory and safety results for a Release gate."""
    metrics: dict[str, float] = dict(run_metrics or {})
    field_names = (
        "hit_at_k",
        "recall_at_k",
        "mrr",
        "ndcg_at_k",
        "context_precision",
        "context_recall",
        "faithfulness",
        "relevancy",
        "success_rate",
        "avg_steps",
        "tool_accuracy",
        "skill_accuracy",
        "pass_rate",
    )
    for result in results:
        for name in field_names:
            value = result.get(name) if isinstance(result, dict) else getattr(result, name, None)
            if isinstance(value, (int, float)):
                metrics[name] = float(value)
    return metrics


def release_gate_from_evaluations(
    *,
    release_id: str,
    baseline: dict[str, float] | None,
    evaluations: list[Any],
    thresholds: dict[str, float] | None = None,
    tolerance: float = 0.02,
    run_metrics: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Create a persisted-gate-ready report with its Release binding explicit."""
    candidate = evaluation_metrics(*evaluations, run_metrics=run_metrics)
    return {
        "release_id": release_id,
        "metrics": candidate,
        "gate": gate_report(
            baseline=baseline,
            candidate=candidate,
            thresholds=thresholds,
            tolerance=tolerance,
        ),
    }


def compare_metrics(
    baseline: dict[str, float], candidate: dict[str, float], *, tolerance: float = 0.02
) -> dict[str, Any]:
    degraded: list[str] = []
    deltas: dict[str, float] = {}
    for name, old in baseline.items():
        if name not in candidate:
            continue
        delta = float(candidate[name]) - float(old)
        deltas[name] = delta
        if name in HIGHER_IS_BETTER:
            harmful = delta < -tolerance
        elif name in LOWER_IS_BETTER:
            harmful = delta > tolerance
        else:
            # Unknown metrics are conservatively treated as higher-is-better.
            harmful = delta < -tolerance
        if harmful:
            degraded.append(name)
    return {
        "passed": not degraded,
        "status": "passed" if not degraded else "regressed",
        "deltas": deltas,
        "degraded_metrics": degraded,
        "tolerance": tolerance,
    }


def gate_report(
    *,
    baseline: dict[str, float] | None,
    candidate: dict[str, float],
    thresholds: dict[str, float] | None = None,
    tolerance: float = 0.02,
) -> dict[str, Any]:
    thresholds = thresholds or {}
    threshold_failures = [
        name
        for name, minimum in thresholds.items()
        if name not in candidate or candidate[name] < minimum
    ]
    if baseline is None:
        return {
            "passed": not threshold_failures,
            "status": "passed" if not threshold_failures else "regressed",
            "baseline": "none",
            "threshold_failures": threshold_failures,
            "degraded_metrics": [],
        }
    result = compare_metrics(baseline, candidate, tolerance=tolerance)
    result["baseline"] = "present"
    result["threshold_failures"] = threshold_failures
    result["passed"] = result["passed"] and not threshold_failures
    result["status"] = "passed" if result["passed"] else "regressed"
    return result


def rollout_matches(rollout: dict[str, Any], *, tenant_id: str, principal_id: str) -> bool:
    tenants = {str(value) for value in rollout.get("tenant_ids") or []}
    principals = {str(value) for value in rollout.get("principal_ids") or []}
    if tenants and tenant_id in tenants:
        return True
    if principals and principal_id in principals:
        return True
    percentage = float(rollout.get("percentage") or 0)
    if percentage <= 0:
        return False
    digest = int(hashlib.sha256(f"{tenant_id}:{principal_id}".encode()).hexdigest()[:8], 16) % 100
    return digest < percentage


class ReplayProvider:
    """Provider for replay mode; it can only return recorded, redacted results."""

    def __init__(self, recorded: dict[str, Any] | None = None) -> None:
        self.recorded = dict(recorded or {})
        self.calls: list[str] = []

    async def invoke(self, arguments: dict[str, Any], *, context: dict[str, Any]):
        from shared.platform import InvokeResult, PlatformErrorCode

        key = str(context.get("idempotency_key") or "")
        self.calls.append(key)
        if key not in self.recorded:
            return InvokeResult(
                ok=False,
                error_code=PlatformErrorCode.PROVIDER_UNAVAILABLE.value,
                hint="replay result is not recorded",
            )
        return InvokeResult(ok=True, data=self.recorded[key], redacted=True)


def replay_actions(actions: list[dict[str, Any]], recorded: dict[str, Any]) -> dict[str, Any]:
    """Build a side-effect-free replay report from persisted Action facts."""
    results = []
    for action in actions:
        key = str(action.get("idempotency_key") or action.get("id") or "")
        results.append(
            {
                "action_id": action.get("id"),
                "capability_id": action.get("capability_id"),
                "status": "replayed" if key in recorded else "missing_recording",
                "result": recorded.get(key),
            }
        )
    return {"replay": True, "side_effects": False, "actions": results}
