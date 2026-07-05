"""Persist evaluator experiment runs."""
from __future__ import annotations

import datetime as dt
import json
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from backend.config import DATA_DIR

_EXPERIMENTS_DIR = DATA_DIR / "evaluator"
_EXPERIMENTS_FILE = _EXPERIMENTS_DIR / "experiments.jsonl"


def _ensure_dir() -> None:
    _EXPERIMENTS_DIR.mkdir(parents=True, exist_ok=True)


def log_experiment(record: Dict) -> str:
    """Append one experiment record; return run id."""
    _ensure_dir()
    run_id = record.get("id") or str(uuid.uuid4())
    record = {**record, "id": run_id, "logged_at": dt.datetime.now(dt.timezone.utc).isoformat()}
    with _EXPERIMENTS_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, default=str) + "\n")
    return run_id


def list_experiments(*, limit: int = 20) -> List[Dict]:
    _ensure_dir()
    if not _EXPERIMENTS_FILE.exists():
        return []
    lines = _EXPERIMENTS_FILE.read_text(encoding="utf-8").strip().splitlines()
    out = []
    for line in lines[-limit:]:
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(out))


def get_experiment(run_id: str) -> Optional[Dict]:
    _ensure_dir()
    if not _EXPERIMENTS_FILE.exists():
        return None
    for line in reversed(_EXPERIMENTS_FILE.read_text(encoding="utf-8").strip().splitlines()):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("id") == run_id:
            return rec
    return None


def load_recent_experiments(*, limit: int = 80) -> List[Dict]:
    """Newest-first experiment records for statistical inference."""
    return list_experiments(limit=limit)


def latest_experiment() -> Optional[Dict]:
    exps = list_experiments(limit=1)
    return exps[0] if exps else None
