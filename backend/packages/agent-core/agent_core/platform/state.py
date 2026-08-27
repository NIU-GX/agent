"""Pure state transitions used by API workers and tests."""

from __future__ import annotations

from shared.platform import ACTION_TRANSITIONS, RUN_TRANSITIONS, ActionStatus, RunStatus


class InvalidTransition(ValueError):
    pass


_RUN: dict[str, set[str]] = {
    RunStatus.QUEUED.value: {
        RunStatus.RUNNING.value,
        RunStatus.CANCELLED.value,
        RunStatus.EXPIRED.value,
    },
    RunStatus.RUNNING.value: {
        RunStatus.WAITING_APPROVAL.value,
        RunStatus.SUCCEEDED.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
        RunStatus.EXPIRED.value,
    },
    RunStatus.WAITING_APPROVAL.value: {
        RunStatus.RUNNING.value,
        RunStatus.FAILED.value,
        RunStatus.CANCELLED.value,
        RunStatus.EXPIRED.value,
    },
}
_ACTION: dict[str, set[str]] = {
    ActionStatus.PLANNED.value: {
        ActionStatus.AWAITING_APPROVAL.value,
        ActionStatus.APPROVED.value,
        ActionStatus.DENIED.value,
        ActionStatus.CANCELLED.value,
    },
    ActionStatus.AWAITING_APPROVAL.value: {
        ActionStatus.APPROVED.value,
        ActionStatus.DENIED.value,
        ActionStatus.CANCELLED.value,
    },
    ActionStatus.APPROVED.value: {ActionStatus.EXECUTING.value, ActionStatus.CANCELLED.value},
    ActionStatus.EXECUTING.value: {
        ActionStatus.VERIFYING.value,
        ActionStatus.UNKNOWN.value,
        ActionStatus.SUCCEEDED.value,
        ActionStatus.FAILED.value,
        ActionStatus.CANCELLED.value,
    },
    ActionStatus.UNKNOWN.value: {
        ActionStatus.VERIFYING.value,
        ActionStatus.EXECUTING.value,
        ActionStatus.FAILED.value,
        ActionStatus.SUCCEEDED.value,
    },
    ActionStatus.VERIFYING.value: {
        ActionStatus.SUCCEEDED.value,
        ActionStatus.FAILED.value,
        ActionStatus.UNKNOWN.value,
    },
}


def _transition(table: dict[str, set[str]], current: str, target: str) -> str:
    if target not in table.get(current, set()):
        raise InvalidTransition(f"cannot transition {current} -> {target}")
    return target


def transition_run(current: RunStatus | str, target: RunStatus | str) -> str:
    return _transition(
        RUN_TRANSITIONS, getattr(current, "value", current), getattr(target, "value", target)
    )


def transition_action(current: ActionStatus | str, target: ActionStatus | str) -> str:
    return _transition(
        ACTION_TRANSITIONS, getattr(current, "value", current), getattr(target, "value", target)
    )
