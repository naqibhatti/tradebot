"""Background evaluator service — continuous search, score, and auto-apply loop."""
from __future__ import annotations

import datetime as dt
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from typing import Deque, Dict, List, Optional

from backend.evaluator.agent import EvaluatorAgent


@dataclass
class EvaluatorEvent:
    ts: str
    level: str
    message: str

    def as_dict(self) -> dict:
        return {"ts": self.ts, "level": self.level, "message": self.message}


@dataclass
class EvaluatorService:
    """Runs the profitability evaluator in a daemon thread until stopped."""

    budget: int = 16
    months: int = 6
    auto_apply: bool = True
    train_meta: bool = True
    pause_seconds: int = 45

    _thread: Optional[threading.Thread] = field(default=None, init=False, repr=False)
    _stop_flag: threading.Event = field(default_factory=threading.Event, init=False, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False, repr=False)
    events: Deque[EvaluatorEvent] = field(default_factory=lambda: deque(maxlen=500), init=False)
    running: bool = field(default=False, init=False)
    started_at: Optional[str] = field(default=None, init=False)
    cycle_count: int = field(default=0, init=False)
    applies_count: int = field(default=0, init=False)
    last_cycle_at: Optional[str] = field(default=None, init=False)
    last_error: Optional[str] = field(default=None, init=False)
    last_report: Optional[Dict] = field(default=None, init=False)
    best_score_ever: float = field(default=-1e9, init=False)
    best_candidate_label: Optional[str] = field(default=None, init=False)

    def _log(self, level: str, message: str) -> None:
        self.events.appendleft(EvaluatorEvent(
            dt.datetime.now(dt.timezone.utc).isoformat(), level, message,
        ))

    def start(
        self,
        *,
        budget: Optional[int] = None,
        months: Optional[int] = None,
        auto_apply: Optional[bool] = None,
        train_meta: Optional[bool] = None,
        pause_seconds: Optional[int] = None,
    ) -> None:
        with self._lock:
            if self.running and self._thread and self._thread.is_alive():
                self._log("warn", "Evaluator already running")
                return
            if budget is not None:
                self.budget = max(4, int(budget))
            if months is not None:
                self.months = max(1, int(months))
            if auto_apply is not None:
                self.auto_apply = bool(auto_apply)
            if train_meta is not None:
                self.train_meta = bool(train_meta)
            if pause_seconds is not None:
                self.pause_seconds = max(5, int(pause_seconds))
            self._stop_flag.clear()
            self.running = True
            self.started_at = dt.datetime.now(dt.timezone.utc).isoformat()
            self._thread = threading.Thread(target=self._run_loop, name="EvaluatorService", daemon=True)
            self._thread.start()
            self._log(
                "info",
                f"Evaluator started — budget={self.budget} months={self.months} "
                f"auto_apply={self.auto_apply} pause={self.pause_seconds}s",
            )

    def stop(self) -> None:
        with self._lock:
            self._stop_flag.set()
            self.running = False
            self._log("info", "Evaluator stop requested")

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def status(self) -> Dict:
        rec = self.last_report.get("recommendation") if self.last_report else None
        best = self.last_report.get("best") if self.last_report else None
        return {
            "running": self.running and self.is_alive(),
            "thread_alive": self.is_alive(),
            "started_at": self.started_at,
            "cycle_count": self.cycle_count,
            "applies_count": self.applies_count,
            "last_cycle_at": self.last_cycle_at,
            "last_error": self.last_error,
            "budget": self.budget,
            "months": self.months,
            "auto_apply": self.auto_apply,
            "train_meta": self.train_meta,
            "pause_seconds": self.pause_seconds,
            "best_score_ever": self.best_score_ever if self.best_score_ever > -1e8 else None,
            "best_candidate_label": self.best_candidate_label,
            "last_recommendation": rec,
            "last_best": _summarize_best(best),
            "last_suggestion": (self.last_report or {}).get("suggestion"),
            "plain_summary": (self.last_report or {}).get("plain_summary"),
            "search_phase": (self.last_report or {}).get("search_phase"),
            "observations": (self.last_report or {}).get("observations", [])[:20],
            "trade_patterns": _trim_trade_patterns((self.last_report or {}).get("trade_patterns")),
            "statistical": (self.last_report or {}).get("statistical"),
            "last_run_id": (self.last_report or {}).get("id"),
            "events": [e.as_dict() for e in list(self.events)[:120]],
        }

    def _run_loop(self) -> None:
        while not self._stop_flag.is_set():
            try:
                self._run_cycle()
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                self._log("error", f"Cycle failed: {exc}")
                traceback.print_exc()
            if self._stop_flag.is_set():
                break
            self._log("info", f"Sleeping {self.pause_seconds}s before next search cycle…")
            for _ in range(self.pause_seconds):
                if self._stop_flag.is_set():
                    break
                time.sleep(1)
        with self._lock:
            self.running = False
        self._log("info", "Evaluator stopped")

    def _run_cycle(self) -> None:
        self.cycle_count += 1
        self._log("info", f"——— Cycle {self.cycle_count} ———")

        def progress(msg: str) -> None:
            level = "info"
            if msg.startswith("Applied"):
                level = "apply"
            elif "error" in msg.lower() or "failed" in msg.lower():
                level = "warn"
            self._log(level, msg)

        agent = EvaluatorAgent(
            budget=self.budget,
            months=self.months,
            apply_changes=self.auto_apply,
            train_meta=self.train_meta,
            progress_cb=progress,
        )
        report = agent.run(seed=self.cycle_count, cycle_num=self.cycle_count)
        self.last_report = _trim_report(report)
        self.last_cycle_at = report.get("ran_at")
        self.last_error = None

        best = report.get("best") or {}
        score = float(best.get("score") or -1e9)
        label = (best.get("candidate") or {}).get("label", "?")
        if score > self.best_score_ever:
            self.best_score_ever = score
            self.best_candidate_label = label

        agg = (best.get("aggregate") or {})
        rec = report.get("recommendation") or {}
        self._log(
            "info",
            f"Cycle {self.cycle_count} done — best={label} score={score:.1f} "
            f"return={agg.get('mean_return_pct')}% trades={agg.get('total_trades')}",
        )
        if (report.get("applied") or {}).get("ok"):
            self.applies_count += 1
            patch = (report.get("applied") or {}).get("patch") or {}
            self._log("apply", f"Auto-applied: {patch}")
        elif self.auto_apply and rec.get("should_apply") is False:
            sug = report.get("suggestion") or {}
            tier = sug.get("tier", "")
            if tier in ("moderate", "exploratory"):
                self._log("info", f"Assistant suggests: {sug.get('headline')} (not auto-applied)")
            self._log("warn", f"Not applied: {rec.get('reason', 'gates failed')}")


def _summarize_best(best: Optional[Dict]) -> Optional[Dict]:
    if not best:
        return None
    cand = best.get("candidate") or {}
    agg = best.get("aggregate") or {}
    return {
        "score": best.get("score"),
        "label": cand.get("label"),
        "strategy": cand.get("strategy"),
        "timeframe": cand.get("timeframe"),
        "signal_threshold": cand.get("signal_threshold"),
        "mean_return_pct": agg.get("mean_return_pct"),
        "total_trades": agg.get("total_trades"),
        "total_net_pnl_usd": agg.get("total_net_pnl_usd"),
    }


def _trim_trade_patterns(tp: Optional[Dict]) -> Optional[Dict]:
    if not tp:
        return None
    return {
        "available": tp.get("available"),
        "closed_trades": tp.get("closed_trades"),
        "win_rate_pct": tp.get("win_rate_pct"),
        "total_pnl": tp.get("total_pnl"),
        "summary": tp.get("summary"),
        "insights": tp.get("insights", [])[:5],
        "by_strategy": tp.get("by_strategy", [])[:6],
        "by_confidence_band": tp.get("by_confidence_band", [])[:6],
    }


def _trim_report(report: Dict) -> Dict:
    """Drop bulky per-symbol rows from status payloads."""
    out = dict(report)
    best = out.get("best")
    if isinstance(best, dict) and "symbols" in best:
        out["best"] = {k: v for k, v in best.items() if k != "symbols"}
    top = out.get("top_5")
    if isinstance(top, list):
        out["top_5"] = [
            {k: v for k, v in row.items() if k != "symbols"} if isinstance(row, dict) else row
            for row in top
        ]
    if out.get("baseline") and isinstance(out["baseline"], dict):
        out["baseline"] = {k: v for k, v in out["baseline"].items() if k != "symbols"}
    stat = out.get("statistical")
    if isinstance(stat, dict) and stat.get("history"):
        out["statistical"] = {
            "phase_statistical": stat.get("phase_statistical"),
            "insights": stat.get("insights", [])[:8],
            "history": {
                "runs": stat["history"].get("runs"),
                "top_configs": (stat["history"].get("top_configs") or [])[:5],
                "return_bootstrap": stat["history"].get("return_bootstrap"),
            },
        }
    return out


_service: Optional[EvaluatorService] = None
_service_lock = threading.Lock()


def get_evaluator_service() -> EvaluatorService:
    global _service
    with _service_lock:
        if _service is None:
            _service = EvaluatorService()
        return _service
