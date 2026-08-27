"""Small dependency-free metrics surface for the platform control plane."""

from __future__ import annotations

from collections import defaultdict
from time import monotonic


class PlatformMetrics:
    """Collect stable counters and latency samples without exposing request data."""

    def __init__(self) -> None:
        self.counters: dict[str, int] = defaultdict(int)
        self.samples: dict[str, list[float]] = defaultdict(list)
        self._approval_started: dict[str, float] = {}

    def record_run(self, status: str) -> None:
        self.counters[f"platform_runs_total{{status=\"{status}\"}}"] += 1

    def record_action(self, status: str, *, error_code: str | None = None) -> None:
        self.counters[f"platform_actions_total{{status=\"{status}\"}}"] += 1
        if error_code:
            self.counters[f"platform_action_errors_total{{code=\"{error_code}\"}}"] += 1

    def record_provider_error(self, provider: str) -> None:
        self.counters[f"platform_provider_errors_total{{provider=\"{provider}\"}}"] += 1

    def start_approval(self, approval_id: str) -> None:
        self._approval_started[approval_id] = monotonic()

    def finish_approval(self, approval_id: str) -> None:
        started = self._approval_started.pop(approval_id, None)
        if started is not None:
            self.samples["platform_approval_wait_seconds"].append(monotonic() - started)

    def observe(self, name: str, value: float) -> None:
        self.samples[name].append(float(value))

    def render(self) -> str:
        lines = [f"{name} {value}" for name, value in sorted(self.counters.items())]
        for name, values in sorted(self.samples.items()):
            if not values:
                continue
            ordered = sorted(values)
            p95 = ordered[min(len(ordered) - 1, int(len(ordered) * 0.95))]
            lines.append(f"{name}_count {len(values)}")
            lines.append(f"{name}_p95 {p95}")
        return "\n".join(lines) + ("\n" if lines else "")
