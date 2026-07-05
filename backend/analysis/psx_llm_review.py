"""ChatGPT validation layer for PSX daily picks — second opinion vs bot research."""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Dict, List, Optional

import requests

from backend.config import get_settings
from backend.credentials.openai import get_openai_api_key, has_openai_credentials

_log = logging.getLogger(__name__)

_CACHE: Dict[str, tuple[float, Dict]] = {}
_CACHE_TTL = 6 * 3600.0  # 6 hours per symbol

_REC_MAP = {
    "strong_accumulate": "Strong accumulate",
    "accumulate": "Accumulate",
    "hold": "Hold",
    "avoid": "Avoid",
}


def _cache_get(key: str) -> Optional[Dict]:
    entry = _CACHE.get(key)
    if entry and entry[0] > time.time():
        return entry[1]
    return None


def _cache_set(key: str, value: Dict) -> None:
    _CACHE[key] = (time.time() + _CACHE_TTL, value)


def _extract_json(text: str) -> Dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("Empty model response")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\{[\s\S]*\}", text)
        if not m:
            raise ValueError("No JSON object in model response")
        return json.loads(m.group(0))


def _bot_summary(pick: Dict) -> Dict:
    h12 = next((h for h in (pick.get("horizons") or []) if h.get("label") == "12 months"), {})
    h6 = next((h for h in (pick.get("horizons") or []) if h.get("label") == "6 months"), {})
    fm = (pick.get("fundamentals") or {}).get("metrics") or {}
    return {
        "symbol": pick.get("symbol"),
        "price_pkr": pick.get("price"),
        "technical_score": pick.get("composite_score"),
        "overall_score": pick.get("overall_score"),
        "recommendation": pick.get("overall_recommendation") or pick.get("recommendation"),
        "confidence": pick.get("confidence"),
        "timeframe": (pick.get("timeframe") or {}).get("label"),
        "return_6m_median_pct": (h6.get("return_pct") or {}).get("p50"),
        "return_12m_median_pct": (h12.get("return_pct") or {}).get("p50"),
        "prob_profit_6m_pct": h6.get("prob_positive_pct"),
        "prob_profit_12m_pct": h12.get("prob_positive_pct"),
        "pe_ttm": fm.get("pe_ttm"),
        "earnings_yield_pct": fm.get("earnings_yield_pct"),
        "market_cap": fm.get("market_cap"),
        "dividend_yield_pct": fm.get("dividend_yield_pct"),
        "fundamental_verdict": (pick.get("fundamentals") or {}).get("verdict"),
        "sector": fm.get("sector"),
        "company": fm.get("company"),
    }


def _build_prompt(pick: Dict, runners_up: Optional[List[Dict]] = None) -> str:
    bot = _bot_summary(pick)
    runners = []
    for r in (runners_up or [])[:5]:
        runners.append({
            "symbol": r.get("symbol"),
            "overall_score": r.get("overall_score"),
            "recommendation": r.get("overall_recommendation") or r.get("recommendation"),
            "pe_ttm": ((r.get("fundamentals") or {}).get("metrics") or {}).get("pe_ttm"),
        })
    payload = {
        "task": "Independent PSX equity research second opinion",
        "market": "Pakistan Stock Exchange (PSX)",
        "bot_pick": bot,
        "runners_up": runners,
        "instructions": (
            "You are a senior equity analyst. Review the bot's PSX pick using fundamentals "
            "(P/E, earnings yield, market cap, dividend), sector context, and typical PSX dynamics. "
            "Provide your own 6–12 month view. Be specific and conservative where data is thin. "
            "Respond with JSON only matching the schema."
        ),
        "response_schema": {
            "agreement": "agree | partial | disagree",
            "recommendation": "strong_accumulate | accumulate | hold | avoid",
            "confidence_pct": "0-100",
            "horizon_months": "e.g. 6-12",
            "projected_return_pct_12m": {"low": "number", "mid": "number", "high": "number"},
            "price_target_pkr": {"low": "number or null", "mid": "number or null", "high": "number or null"},
            "valuation_view": "short paragraph on P/E, earnings yield, market cap",
            "key_risks": ["list of strings"],
            "rationale": "2-4 sentences",
            "vs_bot": "1-2 sentences comparing to the bot pick",
        },
    }
    return json.dumps(payload, indent=2)


def _call_openai(prompt: str, *, api_key: str, model: str) -> Dict:
    res = requests.post(
        "https://api.openai.com/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "temperature": 0.35,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "You are a PSX equity research assistant. Output valid JSON only. "
                        "All monetary values in PKR. This is research, not financial advice."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
        },
        timeout=90,
    )
    if res.status_code == 401:
        raise ValueError("Invalid OpenAI API key")
    if res.status_code >= 400:
        raise ValueError(f"OpenAI API error {res.status_code}: {res.text[:300]}")
    body = res.json()
    content = body["choices"][0]["message"]["content"]
    return _extract_json(content)


def _comparison(bot: Dict, llm: Dict) -> Dict:
    bot_rec = bot.get("overall_recommendation") or bot.get("recommendation") or ""
    llm_rec = llm.get("recommendation") or ""
    h12 = next((h for h in (bot.get("horizons") or []) if h.get("label") == "12 months"), {})
    bot_ret = (h12.get("return_pct") or {}).get("p50")
    llm_ret = (llm.get("projected_return_pct_12m") or {}).get("mid")
    ret_delta = None
    if bot_ret is not None and llm_ret is not None:
        ret_delta = round(float(llm_ret) - float(bot_ret), 2)

    rec_order = ["avoid", "hold", "accumulate", "strong_accumulate"]
    bot_i = rec_order.index(bot_rec) if bot_rec in rec_order else -1
    llm_i = rec_order.index(llm_rec) if llm_rec in rec_order else -1
    rec_aligned = bot_i == llm_i if bot_i >= 0 and llm_i >= 0 else None

    return {
        "agreement": llm.get("agreement"),
        "recommendation_aligned": rec_aligned,
        "bot_recommendation": bot_rec,
        "bot_recommendation_label": _REC_MAP.get(bot_rec, bot_rec),
        "llm_recommendation": llm_rec,
        "llm_recommendation_label": _REC_MAP.get(llm_rec, llm_rec),
        "bot_return_12m_median_pct": bot_ret,
        "llm_return_12m_mid_pct": llm_ret,
        "return_delta_pct": ret_delta,
        "bot_overall_score": bot.get("overall_score"),
        "llm_confidence_pct": llm.get("confidence_pct"),
    }


def validate_psx_pick_with_chatgpt(
    pick: Dict,
    *,
    runners_up: Optional[List[Dict]] = None,
    use_cache: bool = True,
) -> Dict:
    """Request ChatGPT second opinion; returns structured comparison vs bot pick."""
    if not has_openai_credentials():
        return {
            "ok": False,
            "error": "OpenAI API key not configured",
            "configured": False,
        }

    symbol = (pick.get("symbol") or "").upper()
    cache_key = f"psx_llm:{symbol}"
    if use_cache:
        cached = _cache_get(cache_key)
        if cached:
            return {**cached, "cached": True}

    settings = get_settings()
    model = settings.openai_model or "gpt-4o-mini"
    api_key = get_openai_api_key()
    prompt = _build_prompt(pick, runners_up)

    try:
        llm_raw = _call_openai(prompt, api_key=api_key, model=model)
    except Exception as exc:  # noqa: BLE001
        _log.warning("PSX ChatGPT validation failed for %s: %s", symbol, exc)
        return {"ok": False, "error": str(exc), "configured": True}

    llm = {
        "agreement": llm_raw.get("agreement", "partial"),
        "recommendation": llm_raw.get("recommendation", "hold"),
        "confidence_pct": llm_raw.get("confidence_pct"),
        "horizon_months": llm_raw.get("horizon_months"),
        "projected_return_pct_12m": llm_raw.get("projected_return_pct_12m") or {},
        "price_target_pkr": llm_raw.get("price_target_pkr") or {},
        "valuation_view": llm_raw.get("valuation_view", ""),
        "key_risks": llm_raw.get("key_risks") or [],
        "rationale": llm_raw.get("rationale", ""),
        "vs_bot": llm_raw.get("vs_bot", ""),
        "model": model,
    }
    comparison = _comparison(pick, llm)
    out = {
        "ok": True,
        "configured": True,
        "cached": False,
        "symbol": symbol,
        "bot_summary": _bot_summary(pick),
        "chatgpt": llm,
        "comparison": comparison,
        "disclaimer": "ChatGPT output is a research second opinion — not financial advice.",
    }
    _cache_set(cache_key, out)
    return out
