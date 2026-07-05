#!/usr/bin/env python3
"""Run the tradebot evaluator agent (search + score + optional apply)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.evaluator.agent import run_evaluation


def main() -> None:
    p = argparse.ArgumentParser(description="Tradebot profitability evaluator agent")
    p.add_argument("--budget", type=int, default=20, help="Number of candidate configs to test")
    p.add_argument("--months", type=int, default=6, help="Backtest history in months")
    p.add_argument("--apply", action="store_true", help="Apply best config to demo profile if gates pass")
    p.add_argument("--train-meta", action="store_true", help="Retrain meta-labeling model for winner")
    p.add_argument("--compact", action="store_true", help="Print summary only (no full JSON)")
    args = p.parse_args()

    def progress(msg: str) -> None:
        print(msg, file=sys.stderr)

    from backend.evaluator.agent import EvaluatorAgent

    report = EvaluatorAgent(
        budget=args.budget,
        months=args.months,
        apply_changes=args.apply,
        train_meta=args.train_meta,
        progress_cb=progress,
    ).run()

    if args.compact:
        rec = report.get("recommendation") or {}
        best = report.get("best") or {}
        agg = best.get("aggregate") or {}
        cand = best.get("candidate") or {}
        print("\n=== EVALUATOR RESULT ===", file=sys.stderr)
        print(f"Baseline score: {report.get('baseline_score')}", file=sys.stderr)
        print(
            f"Best: {cand.get('label')} score={best.get('score')} "
            f"return={agg.get('mean_return_pct')}% trades={agg.get('total_trades')} "
            f"pnl=${agg.get('total_net_pnl_usd')}",
            file=sys.stderr,
        )
        print(f"Apply recommended: {rec.get('should_apply')} — {rec.get('reason')}", file=sys.stderr)
        if report.get("applied"):
            print(f"Applied: {report['applied']}", file=sys.stderr)
        print(f"Experiment id: {report.get('id')}", file=sys.stderr)
    else:
        print(json.dumps(report, indent=2, default=str))


if __name__ == "__main__":
    main()
