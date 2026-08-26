#!/usr/bin/env python3
"""发布前 live 门禁：调用运行中 API 的 /api/v1/eval/runs 并执行阈值/回归判定。

用法：
  # 单点阈值模式（兼容旧行为）
  python scripts/run_eval_live_gate.py --base-url http://localhost:8000 \
      --api-key sk-xxx --fail-under hit_at_k=0.8,ndcg_at_k=0.75

  # 基线对比模式（回归门禁）：auto 取该 kind 当前基线，或指定 run_id
  python scripts/run_eval_live_gate.py --base-url http://localhost:8000 \
      --api-key sk-xxx --kind trajectory --baseline auto --tolerance 0.02
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/packages/eval"))

from eval.thresholds import check_thresholds, parse_fail_under


def _http_json(
    base_url: str,
    path: str,
    *,
    api_key: str = "",
    payload: dict | None = None,
    method: str = "GET",
    timeout: int = 600,
) -> dict:
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}{path}",
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={
            **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
            **({"Content-Type": "application/json"} if payload is not None else {}),
        },
        method=method,
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Live eval threshold gate")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--api-key", default="")
    parser.add_argument("--kind", default="retrieval", help="retrieval|generation|trajectory")
    parser.add_argument(
        "--fail-under",
        default="hit_at_k=0.8",
        help="e.g. hit_at_k=0.8,ndcg_at_k=0.75,context_recall=0.7",
    )
    parser.add_argument(
        "--baseline",
        default="off",
        help="off | auto（该 kind 当前基线）| <run_id>",
    )
    parser.add_argument("--tolerance", type=float, default=0.02)
    args = parser.parse_args(argv)

    exit_code = 0
    report: dict = {"mode": "threshold"}

    payload = _http_json(
        args.base_url,
        "/api/v1/eval/runs",
        api_key=args.api_key,
        payload={"kind": args.kind, "trigger": "live_gate"},
        method="POST",
    )
    metrics = {k: v for k, v in payload.items() if isinstance(v, (int, float))}
    failures = check_thresholds(metrics, parse_fail_under(args.fail_under))
    report["threshold"] = {"metrics": metrics, "failures": failures}
    if failures:
        print("FAIL live gate: " + "; ".join(failures), file=sys.stderr)
        exit_code = 1

    target_run = payload.get("run_id")
    baseline_mode = args.baseline
    if baseline_mode != "off":
        if baseline_mode == "auto":
            base_info = _http_json(
                args.base_url,
                f"/api/v1/eval/runs/baseline?kind={args.kind}",
                api_key=args.api_key,
            )
            baseline = (base_info or {}).get("baseline") or {}
            baseline_id = baseline.get("id")
        else:
            baseline_id = baseline_mode

        if not baseline_id:
            report["regression"] = {"baseline": None, "note": "no baseline; threshold-only"}
            print("NOTE baseline=none; threshold-only gate", file=sys.stderr)
        elif not target_run:
            print("WARN no run_id in eval response; skip regression compare", file=sys.stderr)
        else:
            from urllib.parse import urlencode

            query = urlencode({"base": baseline_id, "target": target_run, "tolerance": args.tolerance})
            comparison = _http_json(
                args.base_url, f"/api/v1/eval/runs/compare?{query}", api_key=args.api_key
            )
            report["regression"] = comparison
            if comparison.get("verdict") == "regressed":
                degraded = comparison.get("case_pairs") or {}
                print(
                    "FAIL regression: "
                    + ", ".join(comparison.get("regressed_metrics") or [])
                    + f"; degraded_cases={degraded.get('degraded_count')}",
                    file=sys.stderr,
                )
                for case in (degraded.get("degraded") or [])[:10]:
                    print(f"  - {case.get('question')}", file=sys.stderr)
                exit_code = 1

    print(json.dumps(report, ensure_ascii=False))
    return exit_code


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except urllib.error.HTTPError as exc:
        print(f"live gate HTTP error: {exc.code} {exc.reason}", file=sys.stderr)
        raise SystemExit(2)
