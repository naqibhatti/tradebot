"""Quick smoke test for all phase modules."""
from backend.storage.db import init_db, session_scope, get_settings_profile
from backend.data.market_data import get_market_data
from backend.backtest.engine import Backtester, walk_forward
from backend.strategies import get_strategy
from backend.config import get_settings

init_db()
md = get_market_data()
settings = get_settings()
with session_scope() as db:
    params = get_settings_profile(db).as_dict()
params["starting_equity"] = settings.paper_balance
params["allow_short"] = True
df = md.fetch_ohlcv("BTC/USDT", "1h", limit=400)
print("bars", len(df))
for name in ["blended", "trend", "mean_reversion", "breakout", "grid", "scalping"]:
    r = Backtester(params, "1h").run(df, get_strategy(name), "BTC/USDT")
    m = r.metrics
    print(
        f"{name:16} trades={m['num_trades']:3} "
        f"ret={m['total_return_pct']:7.2f}% sharpe={m['sharpe']:5.2f} "
        f"pf={m['profit_factor']:4.2f}"
    )
wf = walk_forward(df, "trend", params, "1h", folds=3)
print("walk-forward avg_sharpe", wf["avg_sharpe"], "positive", wf["positive_folds"], "/", wf["total_folds"])
print("OK")
