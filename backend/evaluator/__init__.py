"""Autonomous evaluator agent — backtest, score, search, and tune the tradebot."""

from backend.evaluator.agent import EvaluatorAgent, run_evaluation
from backend.evaluator.service import get_evaluator_service

__all__ = ["EvaluatorAgent", "run_evaluation", "get_evaluator_service"]
