"""Startup and calibration validation."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List

from backend.config import get_settings
from backend.storage.models import SettingsProfile


@dataclass
class ValidationIssue:
    level: str  # warn | error
    message: str

    def as_dict(self) -> dict:
        return {"level": self.level, "message": self.message}


@dataclass
class ValidationResult:
    ok: bool
    issues: List[ValidationIssue] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"ok": self.ok, "issues": [i.as_dict() for i in self.issues]}


def validate_settings(profile: SettingsProfile | None = None) -> ValidationResult:
    """Check env + calibration for common misconfigurations."""
    settings = get_settings()
    issues: List[ValidationIssue] = []

    if not settings.symbols:
        issues.append(ValidationIssue("error", "TRADEBOT_SYMBOLS is empty — add at least one pair."))

    if profile:
        risk = float(profile.risk_per_trade_pct or 0)
        max_pos = float(profile.max_position_pct or 0)
        if risk > max_pos and max_pos > 0:
            issues.append(ValidationIssue(
                "warn",
                f"Risk per trade ({profile.risk_per_trade_pct}%) exceeds max position "
                f"({profile.max_position_pct}%) — sizing will be capped.",
            ))
        if profile.stop_loss_pct and profile.take_profit_pct and profile.stop_loss_pct >= profile.take_profit_pct:
            issues.append(ValidationIssue(
                "warn",
                "Stop loss % is >= take profit % — reward/risk ratio is unfavorable.",
            ))
        tw = float(profile.ta_weight or 0)
        sw = float(profile.sentiment_weight or 0)
        if tw + sw <= 0:
            issues.append(ValidationIssue("error", "TA + sentiment weights sum to zero."))
        if profile.mode == "live" and not settings.has_live_credentials:
            issues.append(ValidationIssue(
                "error",
                "Live mode enabled but KuCoin API keys are missing. Add them under Calibration → KuCoin Connection.",
            ))
        if profile.market_type == "futures" and profile.leverage > 10:
            issues.append(ValidationIssue(
                "warn", f"Futures leverage is {profile.leverage}x — high liquidation risk.",
            ))

    errors = [i for i in issues if i.level == "error"]
    return ValidationResult(ok=not errors, issues=issues)
