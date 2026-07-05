"""Evaluator agent: search, score, recommend, and optionally apply improvements."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Callable, Dict, List, Optional

from backend.config import get_settings
from backend.evaluator.backtest_runner import EvaluatorBacktestRunner
from backend.evaluator.search_space import (
    candidate_from_profile,
    candidate_to_profile_patch,
)
from backend.evaluator.search_phases import (
    months_for_cycle,
    phase_for_cycle,
    sample_candidates_for_phase,
)
from backend.evaluator.objective import profitability_score
from backend.evaluator.experiments import log_experiment, load_recent_experiments
from backend.evaluator.trade_patterns import analyze_trade_patterns
from backend.evaluator.statistical import build_statistical_report
from backend.evaluator.observations import build_observations, build_suggestion, build_plain_summary
from backend.evaluator.benchmark import compute_market_benchmark
from backend.storage.db import get_settings_profile, session_scope
from backend.validation import validate_settings

_log = logging.getLogger(__name__)

MIN_IMPROVEMENT = 2.0
MIN_WF_POSITIVE_RATIO = 0.4


class EvaluatorAgent:
    """Autonomous tuner that searches for more profitable tradebot configurations."""

    def __init__(
        self,
        *,
        budget: int = 24,
        months: int = 6,
        apply_changes: bool = False,
        train_meta: bool = False,
        demo_only_apply: bool = True,
        progress_cb: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.budget = max(4, int(budget))
        self.months = months
        self.apply_changes = apply_changes
        self.train_meta = train_meta
        self.demo_only_apply = demo_only_apply
        self._progress = progress_cb or (lambda msg: _log.info(msg))

    def run(self, *, seed: Optional[int] = None, cycle_num: int = 1) -> Dict:
        settings = get_settings()
        with session_scope() as db:
            profile = get_settings_profile(db)
            base_params = profile.as_dict()
            mode = profile.mode
            trade_patterns = analyze_trade_patterns(db, mode=mode)

        search_phase = phase_for_cycle(cycle_num)
        effective_months = months_for_cycle(cycle_num, search_phase, self.months)
        budget = max(4, self.budget // 2) if search_phase.get("statistical_mode") else self.budget
        market_benchmark = compute_market_benchmark(
            effective_months, symbols=list(settings.symbols),
        )

        tf = settings.timeframe or "4h"
        baseline_cand = candidate_from_profile(base_params, timeframe=tf)
        baseline_cand["label"] = "baseline"

        runner = EvaluatorBacktestRunner(months=effective_months)
        candidates = sample_candidates_for_phase(
            budget,
            search_phase,
            include_baseline=baseline_cand,
            include_meta=True,
            seed=seed,
        )

        phase_label = search_phase.get("label", "core")
        self._progress(
            f"Phase {search_phase.get('name')}: {phase_label} — "
            f"testing {len(candidates)} candidates ({effective_months}mo)"
        )

        results: List[Dict] = []
        for i, cand in enumerate(candidates, 1):
            label = cand.get("label") or f"{cand.get('strategy')}/{cand.get('timeframe')}"
            self._progress(f"  [{i}/{len(candidates)}] {label}")
            try:
                ev = runner.evaluate_candidate(cand, base_params)
            except Exception as exc:  # noqa: BLE001
                results.append({
                    "candidate": cand,
                    "score": -999.0,
                    "error": str(exc),
                })
                continue
            agg = ev.get("aggregate") or {}
            score = profitability_score(agg, ev.get("walk_forward"))
            results.append({**ev, "score": score})

        ranked = sorted(results, key=lambda r: r.get("score", -1e9), reverse=True)
        baseline_row = next((r for r in results if r.get("candidate", {}).get("label") == "baseline"), None)
        baseline_score = float(baseline_row.get("score", 0)) if baseline_row else 0.0
        best = ranked[0] if ranked else None

        recommendation = self._build_recommendation(best, baseline_score, baseline_cand, tf)
        suggestion = build_suggestion(recommendation, best, baseline_score)

        experiments = load_recent_experiments(limit=120)
        statistical = build_statistical_report(
            experiments,
            trade_patterns,
            best,
            phase_statistical=bool(search_phase.get("statistical_mode")),
        )

        applied = None
        if self.apply_changes and recommendation.get("should_apply"):
            applied = self._apply_recommendation(recommendation, mode=mode)

        meta_train = None
        if self.train_meta and best and best.get("candidate"):
            meta_train = self._train_meta_for_candidate(best["candidate"], base_params)

        report = {
            "ok": True,
            "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "mode": mode,
            "budget": budget,
            "months": effective_months,
            "cycle_num": cycle_num,
            "search_phase": search_phase,
            "baseline_score": baseline_score,
            "baseline": baseline_row,
            "best": best,
            "recommendation": recommendation,
            "suggestion": suggestion,
            "trade_patterns": trade_patterns,
            "statistical": statistical,
            "benchmark": market_benchmark,
            "applied": applied,
            "meta_train": meta_train,
            "top_5": ranked[:5],
            "candidates_tested": len(candidates),
        }
        report["observations"] = build_observations(
            report=report,
            trade_patterns=trade_patterns,
            statistical=statistical,
            search_phase=search_phase,
        )
        report["plain_summary"] = build_plain_summary(report)
        report["id"] = log_experiment(report)
        return report

    def _build_recommendation(
        self,
        best: Optional[Dict],
        baseline_score: float,
        baseline_cand: Dict,
        current_tf: str,
    ) -> Dict:
        if not best or best.get("error"):
            return {"should_apply": False, "reason": "No valid candidate results"}

        score = float(best.get("score", 0))
        agg = best.get("aggregate") or {}
        wf = best.get("walk_forward") or {}
        cand = best.get("candidate") or {}
        folds = int(wf.get("total_folds") or 0)
        pos = int(wf.get("positive_folds") or 0)
        wf_ratio = (pos / folds) if folds else 0.0

        improved = score >= baseline_score + MIN_IMPROVEMENT
        profitable = float(agg.get("mean_return_pct") or 0) > 0
        stable = wf_ratio >= MIN_WF_POSITIVE_RATIO
        enough_trades = int(agg.get("total_trades") or 0) >= 8

        should_apply = improved and profitable and stable and enough_trades
        reasons = []
        if not improved:
            reasons.append(f"Score {score:.1f} not enough above baseline {baseline_score:.1f}")
        if not profitable:
            reasons.append(f"Mean return {agg.get('mean_return_pct')}% is not positive")
        if not stable:
            reasons.append(f"Walk-forward stability low ({pos}/{folds} positive folds)")
        if not enough_trades:
            reasons.append("Too few trades for confidence")

        patch = candidate_to_profile_patch(cand)
        tf_change = None
        if cand.get("timeframe") and cand["timeframe"] != current_tf:
            tf_change = {
                "from": current_tf,
                "to": cand["timeframe"],
                "note": "Set TRADEBOT_TIMEFRAME in .env and restart the bot",
            }

        return {
            "should_apply": should_apply,
            "score": score,
            "baseline_score": baseline_score,
            "candidate": cand,
            "profile_patch": patch,
            "timeframe_change": tf_change,
            "aggregate": agg,
            "walk_forward": wf,
            "reason": "; ".join(reasons) if reasons else "Meets profitability and stability gates",
        }

    def _apply_recommendation(self, recommendation: Dict, *, mode: str) -> Dict:
        if self.demo_only_apply and mode != "demo":
            return {"ok": False, "reason": "Apply disabled outside demo mode"}

        patch = recommendation.get("profile_patch") or {}
        if not patch:
            return {"ok": False, "reason": "Empty patch"}

        with session_scope() as db:
            profile = get_settings_profile(db)
            for key, value in patch.items():
                if hasattr(profile, key):
                    setattr(profile, key, value)
            db.flush()
            val = validate_settings(profile)
            if not val.ok:
                return {"ok": False, "reason": "Validation failed after apply", "issues": val.as_dict()}

        self._progress(f"Applied profile patch: {patch}")
        return {"ok": True, "patch": patch, "timeframe_change": recommendation.get("timeframe_change")}

    def _train_meta_for_candidate(self, candidate: Dict, base_params: Dict) -> Dict:
        """Retrain meta-labeling models for the winning strategy (ML layer)."""
        from backend.data.market_data import get_market_data
        from backend.ml.meta_model import train_meta_model

        strategy = candidate.get("strategy", "blended")
        tf = candidate.get("timeframe", "1h")
        self._progress(f"Training meta-model for {strategy} @ {tf}")
        try:
            params = {**base_params, **candidate_to_profile_patch(candidate)}
            result = train_meta_model(
                get_market_data(),
                list(get_settings().symbols),
                strategy,
                params,
                timeframe=tf,
                period="180d",
            )
            return {"ok": True, "result": result}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": str(exc)}


def run_evaluation(
    *,
    budget: int = 24,
    months: int = 6,
    apply: bool = False,
    train_meta: bool = False,
) -> Dict:
    return EvaluatorAgent(
        budget=budget,
        months=months,
        apply_changes=apply,
        train_meta=train_meta,
    ).run()
