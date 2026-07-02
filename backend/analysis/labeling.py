"""Triple-barrier labeling (López de Prado) for meta-labeling (Phase 3).

For each event bar where the primary strategy fires, we place three barriers:
  * an upper (profit-taking) barrier at +pt * risk,
  * a lower (stop-loss) barrier at -sl * risk,
  * a vertical (time) barrier ``vertical_bars`` ahead.

The label is 1 if the profit barrier is hit first (in the signal's direction),
else 0 (stop or time expiry). Meta-labeling then trains a classifier to predict
these labels, filtering the primary signal's false positives.
"""
from __future__ import annotations

from typing import List

import numpy as np
import pandas as pd

from backend.analysis import indicators as ind


def triple_barrier_labels(
    df: pd.DataFrame,
    sides: pd.Series,           # +1 long / -1 short / 0 no-event, per bar
    pt_mult: float = 2.0,       # profit target in ATR multiples
    sl_mult: float = 2.0,       # stop in ATR multiples
    vertical_bars: int = 24,
) -> pd.DataFrame:
    """Return a DataFrame indexed like df with columns: event(bool), side, label."""
    close = df["close"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    atr = ind.atr(df["high"], df["low"], df["close"]).bfill().fillna(0.0).to_numpy(dtype=float)
    side_arr = sides.reindex(df.index).fillna(0.0).to_numpy(dtype=float)

    n = len(df)
    events = np.zeros(n, dtype=bool)
    labels = np.zeros(n, dtype=int)

    for i in range(n):
        side = side_arr[i]
        if side == 0 or atr[i] <= 0:
            continue
        entry = close[i]
        a = atr[i]
        if side > 0:
            up = entry + pt_mult * a
            dn = entry - sl_mult * a
        else:
            up = entry - pt_mult * a   # profit for short is downward
            dn = entry + sl_mult * a
        end = min(n, i + 1 + vertical_bars)
        label = 0
        for j in range(i + 1, end):
            if side > 0:
                if high[j] >= up:
                    label = 1
                    break
                if low[j] <= dn:
                    label = 0
                    break
            else:
                if low[j] <= up:
                    label = 1
                    break
                if high[j] >= dn:
                    label = 0
                    break
        events[i] = True
        labels[i] = label

    return pd.DataFrame({"event": events, "side": side_arr, "label": labels}, index=df.index)
