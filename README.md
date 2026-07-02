# KuCoin TradeBot

A Windows desktop trading bot for **KuCoin (spot)** that runs extensive
**technical analysis** plus internet **sentiment analysis** before every trade,
shows a live **dashboard** with a **visual confidence breakdown** for each
decision, and lets you **calibrate trade frequency and risk**. It ships with a
**demo (paper) mode** that simulates trades using **real-time KuCoin prices** so
you can evaluate it safely with virtual funds.

> Disclaimer: This software is for research and education. It is **not financial
> advice**. Live trading risks real capital. Live mode is disabled until you add
> API keys and explicitly enable it. Use at your own risk.

---

## Features

- **Technical analysis** on real OHLCV data: EMA trend, MACD, RSI, Stochastic,
  Bollinger Bands, ADX/DI, and volume confirmation. Each indicator is normalized
  to a [-1, +1] sub-signal and blended into a weighted TA score.
- **Sentiment analysis from the internet**, with each source justified:
  - Crypto news RSS (CoinDesk, CoinTelegraph, Decrypt, Bitcoin Magazine)
  - Reddit hot posts (r/CryptoCurrency + per-coin subreddits)
  - Fear & Greed Index (alternative.me)
  - Medium trending tag RSS blended with 24h price movement
  - Optional paid providers (CryptoPanic, LunarCrush) if you add keys
  - Text scored locally with VADER (no external NLP service required)
- **Confidence engine**: blends TA + sentiment into a 0-100 confidence score and
  a long/flat direction; persists the full factor breakdown for every signal.
- **Dashboard** (native window or browser): equity curve, live prices, open
  positions with unrealized P&L, trade history, an **activity log**, and a
  per-signal **confidence visualization** (gauge + indicator bars + sentiment
  source provenance).
- **Calibration**: trade frequency (confidence threshold, max trades/day, min
  interval, max concurrent) and risk (risk-per-trade %, max position %, stop
  loss %, take profit %, daily drawdown kill-switch), plus TA/sentiment
  weighting — all tunable live.
- **Demo vs Live**: identical logic, switchable at runtime. Both support **spot**
  and **futures** (long/short + leverage). Switching to Live applies a
  **conservative calibration preset** automatically.
- **Strategy Lab**: backtest any strategy on historical KuCoin data with walk-forward
  validation, full metrics (Sharpe, Sortino, profit factor, expectancy, R-multiples),
  and ML meta-filter training.
- **10 pluggable strategies**: blended, **ensemble** (weighted consensus of all), trend, mean-reversion, breakout, grid, DCA,
  scalping, funding-arb, market-making — selectable from the top bar or auto-routed
  by market regime when set to **Blended**.

---

## Phase roadmap (implemented)

| Phase | What it adds | Where to use it |
|-------|----------------|-----------------|
| **0 — Measure** | Event-driven backtester, walk-forward validation, metrics (Sharpe, Sortino, Calmar, profit factor, expectancy, avg R, fee drag) | **Strategy Lab** tab → Run Backtest |
| **1 — Exits** | ATR stops/targets, trailing stop, breakeven move, partial take-profit, time-based exit, regime router, maker-order fee model | **Calibration** → Exits & Execution |
| **2 — Sizing** | Fractional Kelly, volatility targeting, correlation exposure cap, drawdown throttle | **Calibration** → Advanced Sizing |
| **3 — Smarter signals** | Triple-barrier meta-labeling (numpy logistic regression), multi-timeframe trend filter, funding-rate input | **Strategy Lab** → Train ML Filter; enable toggles in Calibration |
| **4 — Strategy types** | Trend, mean-reversion, breakout, grid, DCA, scalping, funding-arb, market-making | Top-bar **Strategy** dropdown |
| **5 — Advanced (scaffold)** | On-chain feature hook (stub until you wire a provider), live futures scaffold | `backend/analysis/onchain.py` |

**Recommended workflow:** backtest in Strategy Lab → enable regime filter + ATR exits → turn on Kelly/vol-target once you have closed trades → train meta-filter → pick the best strategy for the current regime.

---

## Quick start (development)

Requirements: Windows 10/11, Python 3.10+.

```powershell
# 1. (optional) create a virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. install dependencies
pip install -r requirements.txt

# 3. create your config (demo mode needs NO keys)
copy .env.example .env

# 4a. run as a native desktop window
python -m desktop.main

# 4b. OR run the backend and open the dashboard in a browser
python run.py
#    then open http://127.0.0.1:8000
```

The first run creates a local SQLite database (`tradebot.db`) and a default
calibration profile. Click **Start** in the top bar to begin evaluating the
market; the bot defaults to **Demo** mode.

---

## Using the app

1. **Pick a mode** (top right). Demo is the default and is clearly labeled.
2. **Start the engine.** Each cycle (default 60s) the bot pulls candles + live
   prices, analyzes every configured symbol, records a signal, and opens a
   position when confidence clears your threshold and risk rules allow.
3. **Dashboard** shows equity, cash, realized P&L, win rate, live prices, open
   positions (with a Close button) and an activity log.
4. **Confidence** tab: click any signal to see the gauge, the per-indicator
   technical contributions, and the sentiment sources (with where the data came
   from and a sample headline).
5. **Trades** tab: full fill history with reasons (signal / stop_loss /
   take_profit / partial_tp / time_exit / manual / liquidation) and realized P&L.
6. **Calibration** tab: tune frequency, risk, exits (Phase 1), and advanced sizing/ML
   toggles (Phases 2–3). Click **Save Calibration** / **Save Advanced**.
7. **Strategy Lab** tab: backtest a symbol/strategy, view metrics + equity curve,
   walk-forward folds, and train the ML meta-filter.
8. **Strategy** dropdown (top bar): pick a strategy or leave **Blended** to auto-route
   by detected regime (trend → trend strategy, range → mean-reversion, etc.).
9. **Reset Demo** (top bar, demo only): wipe all demo trades and restore starting balance.

## Configuring the trading universe

Edit `.env`:

```ini
TRADEBOT_SYMBOLS=BTC/USDT,ETH/USDT,SOL/USDT
TRADEBOT_TIMEFRAME=1h
TRADEBOT_LOOP_INTERVAL=60
TRADEBOT_PAPER_BALANCE=10000
```

---

## Enabling LIVE trading (optional, advanced)

### Option A — In the app (recommended)

1. Open **Calibration → KuCoin Connection**
2. Enter API Key, Secret, and Passphrase (trade-only; disable withdrawals on KuCoin)
3. Click **Test Connection**, then **Save & Connect**
4. Switch mode to **Live** and Start

Keys are stored in Windows Credential Manager (or an encrypted local file), not in the database.

### Option B — `.env` file

1. Create API keys in your KuCoin account (enable **Spot** and/or **Futures**
   trading; IP-restrict them).
2. Put them in `.env`:

```ini
KUCOIN_API_KEY=your_key
KUCOIN_API_SECRET=your_secret
KUCOIN_API_PASSPHRASE=your_passphrase
```

3. Restart the app, switch the mode toggle to **Live** (you'll be asked to
   confirm). **Recommended live calibration is applied automatically** (ensemble
   strategy, 70% threshold, 1% risk/trade, ATR exits, maker orders, etc.).
   Choose **Spot** or **Futures** from the Market toggle. Then Start.

### Live calibration preset (applied on mode switch)

| Setting | Live Spot | Live Futures |
|---------|-----------|--------------|
| Strategy | Ensemble | Ensemble |
| Signal threshold | 70 | 70 |
| Risk per trade | 1% | 1% |
| Max position | 12% | 12% |
| Max concurrent | 2 | 2 |
| Max trades/day | 6 | 6 |
| Leverage | — | 2x |
| ATR exits + trailing + partial TP | ON | ON |
| Maker orders | ON | ON |
| Multi-timeframe (4h) | ON | ON |
| Funding filter | OFF | ON |

Keys live only in secure local storage or `.env` (git-ignored) and are never written to the database.

### A note on "demo funds"

KuCoin's public sandbox/testnet for spot was deprecated and is not reliably
available, so this app implements demo mode as a **built-in paper-trading
simulator**: it uses **real, real-time KuCoin market prices** (via the public
ccxt API) and simulates fills against a **virtual balance**, including taker
fees and slippage. This gives realistic behavior with zero risk and no keys.

---

## Optional paid sentiment sources

Add either key to `.env` and the corresponding provider is used automatically:

```ini
CRYPTOPANIC_API_KEY=...
LUNARCRUSH_API_KEY=...
```

The free sources (news RSS, Reddit, Fear & Greed, Medium) work with no keys.

### Alerts (optional)

```ini
TRADEBOT_WEBHOOK_URL=https://your-server/hook
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...
```

Trade open/close events are pushed when configured.

---

## New in this release

- **Safety rails**: loss-streak cooldown, API circuit breaker, spread filter, net exposure cap, live read-only mode
- **Calibration presets**: save/load named profiles from the Calibration tab
- **Analytics tab**: win rate, profit factor, avg R, fee drag, per-strategy breakdown
- **Trade export**: CSV download from the Trades tab
- **Symbol toggles**: enable/disable coins without editing `.env`
- **Strategy backtestability** labels in Strategy Lab
- **Toasts** instead of browser alerts; engine uptime in the top bar
- **Structured logging** to `data_store/tradebot.log`

---

## Building the Windows executable

```powershell
pip install -r requirements.txt
python build_exe.py        # wraps: pyinstaller tradebot.spec
```

The packaged app appears in `dist/KuCoinTradeBot/`. Distribute that folder and
run `KuCoinTradeBot.exe`. (Native window rendering uses Microsoft Edge WebView2,
which is preinstalled on current Windows; if missing, install the WebView2
Runtime from Microsoft.)

---

## Architecture

```
backend/
  config.py              # env settings, TAKER_FEE / MAKER_FEE
  storage/               # SQLAlchemy models + SQLite (WAL mode)
  data/market_data.py    # ccxt KuCoin OHLCV + batched tickers + funding rates
  analysis/
    indicators.py        # pure-pandas indicator math
    technical.py         # indicators -> normalized TA signal + breakdown
    sentiment.py         # news/Reddit/F&G/paid providers -> sentiment score
    regime.py            # trend/range/volatile classification (Phase 1)
    labeling.py          # triple-barrier labels for meta-labeling (Phase 3)
    onchain.py           # on-chain feature scaffold (Phase 5)
  strategies/            # pluggable strategies (Phase 4)
  backtest/              # event-driven simulator + metrics (Phase 0)
  ml/meta_model.py       # numpy logistic-regression meta-filter (Phase 3)
  trading/
    risk.py              # ATR sizing, SL/TP, frequency + drawdown gating
    portfolio.py         # Kelly, vol-target, correlation multipliers (Phase 2)
    brokers.py           # PaperBroker (demo) + LiveKuCoinBroker (partial TP)
    engine.py            # background loop with regime routing + advanced exits
  api/routes.py          # REST + WebSocket + backtest + meta/train
  app.py                 # FastAPI app, serves dashboard + API
frontend/                # dashboard (HTML/CSS/JS + Chart.js + Strategy Lab)
desktop/main.py          # native window launcher (pywebview)
run.py                   # browser-mode launcher (uvicorn)
scripts/smoke_phases.py  # quick smoke test for all strategies
```

### How a trade decision is made

```
candles + price ->  regime.py (trend / range / volatile)
                 ->  strategies/*.py (selected or auto-routed strategy)
internet        ->  sentiment.py (optional, blended strategy)
funding rate    ->  market_data (optional, futures)
                         |
                  risk.py: ATR stops, Kelly/vol-target sizing, gating
                         |
                  ml/meta_model (optional filter + size boost)
                         |
                  broker: PaperBroker (demo) | LiveKuCoinBroker (live spot)
                         |
                  advanced exits: trailing, partial TP, breakeven, time exit
                         |
                  SQLite  ->  dashboard (trades + confidence viz + Strategy Lab)
```

---

## Notes / limitations

- **Live futures** requires KuCoin API keys with futures permission; uses
  `ccxt.kucoinfutures` for real perpetual orders.
- **Scalping** on REST polling is a demonstrator; for real scalping you'd need a
  websocket order-book feed and a sub-second loop (see strategy description).
- **Funding-arb / market-making** strategies are scaffolded for demo; live execution
  would need perp account support and tighter infrastructure.
- **On-chain features** (Phase 5) return neutral until you wire a data provider.
- Sentiment quality depends on free public sources; add paid keys for stronger coverage.
- Backtest results ≠ live results (slippage, latency, regime shift). Always walk-forward
  validate before trusting a configuration.
