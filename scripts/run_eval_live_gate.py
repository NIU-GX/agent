#!/usr/bin/env python3
"""发布前 live 门禁：调用运行中 API 的 /api/v1/eval/runs 并执行阈值判定。

用法：
  python scripts/run_eval_live_gate.py --base-url http://localhost:8000 \
      --api-key sk-xxx --fail-under hit_at_k=0.8,ndcg_at_k=0.75
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/packages/eval"))

from eval.thresholds import check_thresholds, parse_fail_under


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
    args = parser.parse_args(argv)

    request = urllib.request.Request(
        f"{args.base_url.rstrip('/')}/api/v1/eval/runs",
        data=json.dumps({"kind": args.kind}).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            **({"Authorization": f"Bearer {args.api_key}"} if args.api_key else {}),
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        payload = json.loads(response.read().decode("utf-8"))

    metrics = {k: v for k, v in payload.items() if isinstance(v, (int, float))}
    failures = check_thresholds(metrics, parse_fail_under(args.fail_under))
    print(json.dumps({"metrics": metrics, "failures": failures}, ensure_ascii=False))
    if failures:
        print("FAIL live gate: " + "; ".join(failures), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
