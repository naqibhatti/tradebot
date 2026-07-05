"""Assistant observations — human-readable in-app guidance from evaluator runs."""
from __future__ import annotations

from typing import Dict, List, Optional

from backend.evaluator.benchmark import (
    TARGET_ANNUAL_HIGH_PCT,
    TARGET_ANNUAL_LOW_PCT,
    annualize_return,
    benchmark_comparison,
)


def _obs(category: str, severity: str, title: str, detail: str, evidence: Optional[Dict] = None) -> Dict:
    return {
        "category": category,
        "severity": severity,  # info | suggest | warn | strong
        "title": title,
        "detail": detail,
        "evidence": evidence or {},
    }


def _return_grade(mean_return_pct: float, total_pnl: float) -> str:
    if mean_return_pct >= 0.5 or total_pnl >= 500:
        return "strong"
    if mean_return_pct > 0:
        return "positive"
    if mean_return_pct >= -2:
        return "flat"
    return "negative"


def _risk_grade(mdd: float, sharpe: float, wf_ratio: float, hit_rate: float) -> str:
    score = 0
    if mdd <= 3:
        score += 2
    elif mdd <= 8:
        score += 1
    if sharpe >= 0.5:
        score += 2
    elif sharpe >= 0:
        score += 1
    if wf_ratio >= 0.4:
        score += 2
    elif wf_ratio >= 0.25:
        score += 1
    if hit_rate >= 55:
        score += 1
    if score >= 6:
        return "low"
    if score >= 3:
        return "moderate"
    return "high"


def _grade_label(kind: str, grade: str) -> str:
    if kind == "return":
        return {
            "strong": "Strong returns",
            "positive": "Positive returns",
            "flat": "Flat / small loss",
            "negative": "Losing",
        }.get(grade, grade)
    return {
        "low": "Lower risk",
        "moderate": "Moderate risk",
        "high": "Higher risk",
    }.get(grade, grade)


def _stability_label(wf_ratio: float) -> str:
    if wf_ratio >= 0.4:
        return "Consistent — holds up in most out-of-sample tests"
    if wf_ratio >= 0.25:
        return "Mixed — some profitable test windows, some not"
    return "Unreliable — mostly failed out-of-sample tests"


def build_plain_summary(report: Dict) -> Dict:
    """Easy-to-read return & risk summary for the Assistant tab."""
    months = int(report.get("months") or 6)
    best = report.get("best") or {}
    baseline = report.get("baseline") or {}
    cand = best.get("candidate") or {}
    agg = best.get("aggregate") or {}
    wf = best.get("walk_forward") or {}
    base_agg = baseline.get("aggregate") or {}
    suggestion = report.get("suggestion") or {}
    benchmark = report.get("benchmark") or {}

    label = cand.get("label") or "best candidate"
    ret = float(agg.get("mean_return_pct") or 0)
    base_ret = float(base_agg.get("mean_return_pct") or 0)
    pnl = float(agg.get("total_net_pnl_usd") or 0)
    base_pnl = float(base_agg.get("total_net_pnl_usd") or 0)
    trades = int(agg.get("total_trades") or 0)
    hit = float(agg.get("hit_rate_pct") or 0)
    mdd = float(agg.get("max_drawdown_pct") or 0)
    sharpe = float(agg.get("sharpe") or 0)
    symbols = int(agg.get("symbols_tested") or 0)
    profitable = int(agg.get("profitable_symbols") or 0)
    folds = int(wf.get("total_folds") or 0)
    pos_folds = int(wf.get("positive_folds") or 0)
    wf_ratio = (pos_folds / folds) if folds else 0.0

    ret_grade = _return_grade(ret, pnl)
    risk_grade = _risk_grade(mdd, sharpe, wf_ratio, hit)

    best_cmp = benchmark_comparison(ret, months, benchmark)
    base_cmp = benchmark_comparison(base_ret, months, benchmark) if baseline else None

    ret_sign = "gained" if ret > 0 else "lost" if ret < 0 else "broke even on"
    pnl_phrase = f"about ${abs(pnl):,.0f} paper {'profit' if pnl >= 0 else 'loss'}"
    return_one_liner = (
        f"Over {months} months, {label} {ret_sign} {abs(ret):.2f}% on average per coin "
        f"({pnl_phrase} across {symbols} symbols, {trades} trades)."
    )

    risk_one_liner = (
        f"{_grade_label('risk', risk_grade)} — up to {mdd:.1f}% drawdown, "
        f"{hit:.0f}% winning trades, stability {_stability_label(wf_ratio).split(' — ')[0].lower()}."
    )

    ret_details = [
        f"Annualized (~{months}mo window): {best_cmp['annualized_pct']:.1f}%",
        f"Median coin return: {agg.get('median_return_pct', ret):.2f}%",
        f"Profitable symbols: {profitable}/{symbols}",
        f"Hit rate: {hit:.1f}% of trades",
    ]
    if benchmark.get("btc_annualized_pct") is not None:
        ret_details.append(
            f"BTC buy-hold (same window): {benchmark['btc_annualized_pct']:.1f}% annualized "
            f"({benchmark.get('btc_total_return_pct', 0):+.2f}% total)"
        )
    ret_details.append(best_cmp["one_liner"])
    ret_details.append(
        f"Goal check ({TARGET_ANNUAL_LOW_PCT:.0f}–{TARGET_ANNUAL_HIGH_PCT:.0f}%/yr): {best_cmp['target_label']}"
    )
    if base_ret != 0 or baseline:
        diff = ret - base_ret
        ret_details.append(
            f"vs your current setup: {diff:+.2f}% better over the test window"
            if diff > 0 else f"vs your current setup: {abs(diff):.2f}% worse over the test window"
        )
        if base_cmp:
            ret_details.append(
                f"Current setup annualized: {base_cmp['annualized_pct']:.1f}%"
            )

    risk_details = [
        f"Max drawdown: {mdd:.1f}% (peak-to-trough loss in the test)",
        f"Sharpe ratio: {sharpe:.2f} ({'reward justifies risk' if sharpe >= 0.5 else 'weak risk-adjusted returns' if sharpe >= 0 else 'risk not paying off'})",
        f"Walk-forward: {pos_folds}/{folds} profitable test windows ({wf_ratio * 100:.0f}%)",
        _stability_label(wf_ratio),
    ]

    if suggestion.get("auto_apply_eligible"):
        bottom_line = f"Good returns with acceptable risk — safe to consider switching to {label}."
    elif ret > 0 and risk_grade == "high":
        bottom_line = (
            f"Returns look better than your current setup, but risk/stability is not good enough "
            f"to auto-apply. Paper-test {label} before switching."
        )
    elif ret > 0:
        bottom_line = f"Modest improvement possible with {label}, but not a clear upgrade yet."
    elif ret <= 0:
        bottom_line = "No config beat a simple positive return this cycle — keep current settings."
    else:
        bottom_line = "Review the top candidates below; nothing strongly recommended yet."

    if best_cmp.get("target_status") == "below_target":
        bottom_line += (
            f" Not on pace for a {TARGET_ANNUAL_LOW_PCT:.0f}–{TARGET_ANNUAL_HIGH_PCT:.0f}% annual goal "
            f"(~{best_cmp['annualized_pct']:.1f}% annualized)."
        )

    vs_line = None
    if baseline:
        vs_line = (
            f"Current settings: {base_ret:+.2f}% over {months}mo ({base_cmp['annualized_pct']:.1f}% ann.) · "
            f"Best found: {ret:+.2f}% over {months}mo ({best_cmp['annualized_pct']:.1f}% ann.)"
        )
        if benchmark.get("btc_annualized_pct") is not None:
            vs_line += f" · BTC buy-hold: {benchmark['btc_annualized_pct']:.1f}% ann."

    return {
        "headline": suggestion.get("headline") or f"Latest best: {label}",
        "bottom_line": bottom_line,
        "vs_current": vs_line,
        "benchmark": best_cmp,
        "benchmark_market": benchmark,
        "baseline_benchmark": base_cmp,
        "return": {
            "grade": ret_grade,
            "label": _grade_label("return", ret_grade),
            "one_liner": return_one_liner,
            "details": ret_details,
            "mean_return_pct": round(ret, 2),
            "annualized_pct": best_cmp["annualized_pct"],
            "total_pnl_usd": round(pnl, 2),
        },
        "risk": {
            "grade": risk_grade,
            "label": _grade_label("risk", risk_grade),
            "one_liner": risk_one_liner,
            "details": risk_details,
            "max_drawdown_pct": round(mdd, 2),
            "walk_forward_pct": round(wf_ratio * 100, 1),
        },
    }


def build_suggestion(
    recommendation: Dict,
    best: Optional[Dict],
    baseline_score: float,
) -> Dict:
    """Convert gates into an assistant suggestion tier (independent of auto-apply)."""
    if not best or best.get("error"):
        return {
            "tier": "none",
            "headline": "No viable configuration found this cycle",
            "action": "keep_current",
            "confidence_pct": 0,
        }

    score = float(best.get("score", 0))
    agg = best.get("aggregate") or {}
    wf = best.get("walk_forward") or {}
    cand = best.get("candidate") or {}
    folds = int(wf.get("total_folds") or 0)
    pos = int(wf.get("positive_folds") or 0)
    wf_ratio = (pos / folds) if folds else 0.0
    ret = float(agg.get("mean_return_pct") or 0)
    delta = score - baseline_score

    label = cand.get("label", "?")
    if recommendation.get("should_apply"):
        tier, headline, action, conf = "strong", f"Switch to {label}", "apply_recommended", 85
    elif ret > 0 and delta >= 2 and wf_ratio >= 0.25:
        tier, headline, action, conf = "moderate", f"Consider {label}", "manual_review", 62
    elif ret > 0 and delta > 0:
        tier, headline, action, conf = "exploratory", f"Watch {label}", "monitor", 45
    else:
        tier, headline, action, conf = "weak", "Keep current settings", "keep_current", 25

    patch = recommendation.get("profile_patch") or {}
    tf_change = recommendation.get("timeframe_change")
    steps = []
    if patch:
        steps.append(f"Set strategy={patch.get('strategy')} threshold={patch.get('signal_threshold')}")
    if tf_change:
        steps.append(f"Set TRADEBOT_TIMEFRAME={tf_change.get('to')} and restart")

    return {
        "tier": tier,
        "headline": headline,
        "action": action,
        "confidence_pct": conf,
        "candidate_label": label,
        "score": score,
        "baseline_score": baseline_score,
        "mean_return_pct": ret,
        "walk_forward_ratio": round(wf_ratio, 3),
        "manual_steps": steps,
        "auto_apply_eligible": bool(recommendation.get("should_apply")),
        "hold_reason": None if recommendation.get("should_apply") else recommendation.get("reason"),
    }


def build_observations(
    *,
    report: Dict,
    trade_patterns: Dict,
    statistical: Dict,
    search_phase: Dict,
) -> List[Dict]:
    """Structured observations for the UI assistant panel."""
    obs: List[Dict] = []
    best = report.get("best") or {}
    rec = report.get("recommendation") or {}
    suggestion = report.get("suggestion") or {}
    plain = report.get("plain_summary") or build_plain_summary(report)
    agg = best.get("aggregate") or {}
    cand = best.get("candidate") or {}

    ret_p = plain.get("return") or {}
    risk_p = plain.get("risk") or {}
    obs.append(_obs(
        "return",
        "strong" if ret_p.get("grade") in ("strong", "positive") else "warn",
        ret_p.get("label", "Return"),
        ret_p.get("one_liner", ""),
        ret_p,
    ))
    obs.append(_obs(
        "risk",
        "info" if risk_p.get("grade") == "low" else "warn" if risk_p.get("grade") == "moderate" else "warn",
        risk_p.get("label", "Risk"),
        risk_p.get("one_liner", ""),
        risk_p,
    ))
    if plain.get("bottom_line"):
        obs.append(_obs(
            "verdict",
            "strong" if suggestion.get("tier") == "strong" else "suggest",
            "Bottom line",
            plain["bottom_line"],
        ))

    bmk = plain.get("benchmark") or {}
    if bmk.get("one_liner"):
        obs.append(_obs(
            "benchmark",
            "strong" if bmk.get("beats_btc") else "warn",
            "vs market & annual goal",
            bmk["one_liner"],
            bmk,
        ))

    obs.append(_obs(
        "phase",
        "info",
        f"Search phase: {search_phase.get('label', '?')}",
        f"Cycle explores {', '.join(search_phase.get('timeframes', []))} on "
        f"{report.get('months')}mo windows (1h candles excluded — no consistent edge found). "
        + ("Statistical synthesis active." if search_phase.get("statistical_mode") else "Backtest search active."),
        {"phase": search_phase.get("name"), "months": report.get("months")},
    ))

    if suggestion.get("tier") in ("strong", "moderate"):
        obs.append(_obs(
            "strategy",
            "strong" if suggestion["tier"] == "strong" else "suggest",
            suggestion.get("headline", "Strategy suggestion"),
            rec.get("reason") or "Meets profitability criteria.",
            {"suggestion": suggestion, "candidate": cand},
        ))
    elif suggestion.get("tier") == "exploratory":
        obs.append(_obs(
            "strategy",
            "suggest",
            suggestion.get("headline", "Exploratory pick"),
            f"Backtest +{agg.get('mean_return_pct')}% vs baseline, but walk-forward stability is marginal. "
            f"{rec.get('reason', '')}",
            {"suggestion": suggestion},
        ))
    else:
        obs.append(_obs(
            "strategy",
            "info",
            "No strong strategy change this cycle",
            rec.get("reason") or "Current profile remains competitive.",
        ))

    if trade_patterns.get("available"):
        for line in (trade_patterns.get("insights") or [])[:3]:
            obs.append(_obs("live_trades", "info", "Live trade pattern", line))
    else:
        obs.append(_obs(
            "live_trades",
            "info",
            "Live patterns pending",
            trade_patterns.get("summary", "Run the engine to collect trade data."),
        ))

    for line in (statistical.get("insights") or [])[:4]:
        obs.append(_obs("statistics", "info", "Historical inference", line))

    if rec.get("timeframe_change"):
        tc = rec["timeframe_change"]
        obs.append(_obs(
            "timeframe",
            "warn",
            f"Timeframe change: {tc.get('from')} → {tc.get('to')}",
            tc.get("note", "Restart required for timeframe changes."),
            tc,
        ))

    top = report.get("top_5") or []
    if len(top) >= 2:
        rows = []
        for row in top[:3]:
            c = row.get("candidate") or {}
            a = row.get("aggregate") or {}
            rows.append(f"{c.get('label')}: score {row.get('score', 0):.1f}, {a.get('mean_return_pct')}%")
        obs.append(_obs(
            "ranking",
            "info",
            "Top candidates this cycle",
            " · ".join(rows),
            {"top_3": rows},
        ))

    return obs
