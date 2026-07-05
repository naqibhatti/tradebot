/* KuCoin TradeBot dashboard logic */
(() => {
  "use strict";

  const API = "/api";
  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  const state = {
    mode: "demo",
    marketType: "spot",
    leverage: 3,
    strategy: "blended",
    engineRunning: false,
    settings: null,
    selectedSignalId: null,
    lastOverview: null,
    strategies: [],
    symbols: [],
  };

  // ---------- helpers ----------
  const fmtMoney = (n) =>
    (n === null || n === undefined || isNaN(n))
      ? "—"
      : "$" + Number(n).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const fmtPkr = (n) =>
    (n === null || n === undefined || isNaN(n))
      ? "—"
      : "Rs " + Number(n).toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 0 });
  const fmtNum = (n, d = 4) =>
    (n === null || n === undefined || isNaN(n)) ? "—" : Number(n).toLocaleString(undefined, { maximumFractionDigits: d });
  const pnlClass = (n) => (n > 0 ? "pos" : n < 0 ? "neg" : "");
  const signed = (n) => (n > 0 ? "+" : "") + fmtMoney(n);
  const signedPct = (n) =>
    (n === null || n === undefined || isNaN(n))
      ? "—"
      : (n > 0 ? "+" : "") + Number(n).toFixed(2) + "%";
  const timeOf = (iso) => { try { return new Date(iso).toLocaleTimeString(); } catch { return iso; } };
  const dateTimeOf = (iso) => { try { return new Date(iso).toLocaleString(); } catch { return iso; } };

  const confColor = (c) => {
    if (c >= 75) return "#22c55e";
    if (c >= 60) return "#3b82f6";
    if (c >= 40) return "#f59e0b";
    return "#ef4444";
  };
  const scoreColor = (s) => (s > 0 ? "#22c55e" : s < 0 ? "#ef4444" : "#8b97ad");

  function toast(msg, type = "info") {
    const root = $("#toast-root");
    if (!root) { console.warn(msg); return; }
    const el = document.createElement("div");
    el.className = "toast" + (type === "error" ? " err" : type === "ok" ? " ok" : "");
    el.textContent = msg;
    root.appendChild(el);
    setTimeout(() => el.remove(), 4500);
  }

  function formatUptime(sec) {
    if (!sec) return "";
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    return h ? `${h}h ${m}m` : `${m}m`;
  }

  async function api(path, opts) {
    const res = await fetch(API + path, opts);
    if (!res.ok) {
      let msg = res.statusText;
      try { const j = await res.json(); msg = j.detail || msg; } catch {}
      throw new Error(msg);
    }
    return res.json();
  }

  // ---------- navigation ----------
  const titles = {
    dashboard: "Dashboard", confidence: "Confidence", trades: "Trades", analytics: "Analytics",
    listings: "New Listings", calibration: "Calibration", lab: "Strategy Lab", evaluator: "Strategy Assistant",
    pick: "Daily Pick", psxpick: "PSX Pick", trendai: "Trend AI",
  };
  let currentView = "dashboard";
  let evaluatorPollId = null;
  let evaluatorRunning = false;

  function showView(view) {
    currentView = view;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
    $$(".view").forEach((v) => v.classList.add("hidden"));
    $("#view-" + view).classList.remove("hidden");
    $("#view-title").textContent = titles[view] || "Dashboard";
    if (view === "confidence") loadSignals();
    if (view === "trades") loadTrades();
    if (view === "analytics") loadAnalytics();
    if (view === "listings") loadListings();
    if (view === "calibration") loadSettings();
    if (view === "lab") loadLab();
    if (view === "evaluator") loadEvaluator();
    if (view === "pick") loadDailyPick();
    if (view === "psxpick") loadPsxDailyPick();
    if (view === "trendai") loadTrendAi();
    if (view !== "evaluator" && !evaluatorRunning) stopEvaluatorPoll();
  }
  $$(".nav-item").forEach((b) => b.addEventListener("click", () => showView(b.dataset.view)));

  // ---------- charts ----------
  let equityChart, gaugeChart, taChart, btEquityChart;

  function initEquityChart() {
    const ctx = $("#equityChart").getContext("2d");
    const grad = ctx.createLinearGradient(0, 0, 0, 260);
    grad.addColorStop(0, "rgba(34,211,238,.35)");
    grad.addColorStop(1, "rgba(34,211,238,0)");
    equityChart = new Chart(ctx, {
      type: "line",
      data: { labels: [], datasets: [{
        label: "Equity", data: [], borderColor: "#22d3ee", backgroundColor: grad,
        fill: true, tension: 0.3, pointRadius: 0, borderWidth: 2,
      }]},
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: "#8b97ad", maxTicksLimit: 6 }, grid: { color: "rgba(38,49,73,.4)" } },
          y: { ticks: { color: "#8b97ad" }, grid: { color: "rgba(38,49,73,.4)" } },
        },
      },
    });
  }

  function initGauge() {
    gaugeChart = new Chart($("#gaugeChart").getContext("2d"), {
      type: "doughnut",
      data: { datasets: [{ data: [0, 100], backgroundColor: ["#3b82f6", "#1c2434"], borderWidth: 0, circumference: 270, rotation: 225 }] },
      options: { cutout: "75%", responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false }, tooltip: { enabled: false } } },
    });
  }

  function initTaChart() {
    taChart = new Chart($("#taChart").getContext("2d"), {
      type: "bar",
      data: { labels: [], datasets: [{ label: "Signal", data: [], backgroundColor: [] }] },
      options: {
        indexAxis: "y", responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => "signal: " + c.raw.toFixed(3) } } },
        scales: {
          x: { min: -1, max: 1, ticks: { color: "#8b97ad" }, grid: { color: "rgba(38,49,73,.4)" } },
          y: { ticks: { color: "#cdd6e6" }, grid: { display: false } },
        },
      },
    });
  }

  // ---------- overview rendering (from websocket / poll) ----------
  function renderOverview(o) {
    if (!o || o.error) return;
    state.lastOverview = o;
    const s = o.settings || {};
    const acc = o.account || {};
    const stats = o.stats || {};

    state.mode = s.mode;
    state.marketType = s.market_type || "spot";
    state.leverage = s.leverage || 3;
    state.strategy = s.strategy || "blended";
    state.engineRunning = s.engine_running;

    // strategy selector
    const stratSel = $("#strategy-select");
    if (stratSel && stratSel.value !== state.strategy && state.strategy) stratSel.value = state.strategy;

    // mode UI
    $("#mode-demo").classList.toggle("active", s.mode === "demo");
    $("#mode-live").classList.toggle("active", s.mode === "live");

    // market type UI
    $("#market-spot").classList.toggle("active", state.marketType === "spot");
    $("#market-futures").classList.toggle("active", state.marketType === "futures");

    // reset is demo-only
    const resetBtn = $("#reset-demo");
    if (resetBtn) resetBtn.style.display = s.mode === "demo" ? "" : "none";

    const banner = $("#mode-banner");
    if (s.mode === "live") {
      banner.className = "banner banner-live";
      if (state.marketType === "futures") {
        banner.textContent = `LIVE FUTURES — real ${state.leverage}x leveraged orders on KuCoin with real funds. Conservative live preset applied. Trade at your own risk.`;
      } else {
        banner.textContent = "LIVE MODE (Spot) — real orders on KuCoin with real funds. Conservative live preset applied. Trade at your own risk.";
      }
    } else if (state.marketType === "futures") {
      banner.className = "banner banner-demo";
      banner.textContent = `DEMO FUTURES — simulated ${state.leverage}x leveraged long/short trades on real-time KuCoin prices. No real funds at risk.`;
    } else {
      banner.className = "banner banner-demo";
      banner.textContent = "DEMO MODE (Spot) — simulated fills on real-time KuCoin prices. No real funds at risk.";
    }

    // engine pill + toggle
    const pill = $("#engine-pill");
    if (s.engine_running) { pill.className = "pill pill-run"; pill.textContent = "Engine: running"; }
    else { pill.className = "pill pill-idle"; pill.textContent = "Engine: idle"; }
    const tgl = $("#engine-toggle");
    tgl.textContent = s.engine_running ? "Stop" : "Start";
    tgl.className = "btn " + (s.engine_running ? "btn-danger" : "btn-primary");

    const st = o.status || {};
    const meta = $("#engine-meta");
    if (meta) {
      const parts = [];
      if (st.cycle_count != null) parts.push(`cycle #${st.cycle_count}`);
      if (st.last_cycle_at) parts.push(`last ${timeOf(st.last_cycle_at)}`);
      if (st.uptime_seconds > 0) parts.push(`up ${Math.floor(st.uptime_seconds / 60)}m`);
      if (st.circuit_breaker) parts.push("⚠ circuit breaker");
      meta.textContent = parts.join(" · ");
    }

    if (o.validation && o.validation.issues && o.validation.issues.length) {
      const errs = o.validation.issues.filter((i) => i.level === "error");
      if (errs.length && s.engine_running) toast(errs[0].message, "error");
    }
    if (o.credentials) renderCredentialsPanel(o.credentials);

    // stat cards
    $("#stat-equity").textContent = fmtMoney(acc.equity);
    $("#stat-cash").textContent = fmtMoney(acc.cash);
    const pnlEl = $("#stat-pnl");
    pnlEl.textContent = signed(stats.total_realized_pnl || 0);
    pnlEl.className = "stat-value " + pnlClass(stats.total_realized_pnl || 0);
    $("#stat-trades-count").textContent = (stats.closed_trades || 0) + " closed trades";
    $("#stat-winrate").textContent = (stats.win_rate ?? 0) + "%";
    const maxPos = stats.max_concurrent_positions ?? s.max_concurrent_positions ?? 3;
    const openN = stats.open_count || 0;
    $("#stat-open-count").textContent = `${openN} / ${maxPos} open`;
    const concEl = $("#concurrent-usage");
    if (concEl) {
      const avail = stats.positions_available ?? Math.max(0, maxPos - openN);
      concEl.textContent = `(${openN} / ${maxPos} in use · ${avail} slot${avail === 1 ? "" : "s"} free)`;
    }

    const dailyPctEl = $("#stat-daily-pnl-pct");
    if (dailyPctEl) {
      dailyPctEl.textContent = signedPct(stats.daily_pnl_pct ?? 0);
      dailyPctEl.className = "stat-value " + pnlClass(stats.daily_pnl_pct || 0);
    }
    const dailySub = $("#stat-daily-pnl-sub");
    if (dailySub) {
      const n = stats.daily_closed_count || 0;
      dailySub.textContent = `${signed(stats.daily_pnl ?? 0)} · ${n} closed today`;
    }

    const cumPctEl = $("#stat-cumulative-pnl-pct");
    if (cumPctEl) {
      cumPctEl.textContent = signedPct(stats.cumulative_pnl_pct ?? 0);
      cumPctEl.className = "stat-value " + pnlClass(stats.cumulative_pnl_pct || 0);
    }
    const cumSub = $("#stat-cumulative-pnl-sub");
    if (cumSub) {
      const n = stats.cumulative_closed_count ?? stats.closed_trades ?? 0;
      cumSub.textContent = `${signed(stats.cumulative_pnl ?? 0)} · ${n} closed total`;
    }

    // live unrealized P&L total
    const openPnl = stats.total_unrealized_pnl || 0;
    const openPnlEl = $("#open-pnl-total");
    if (openPnlEl) {
      openPnlEl.textContent = (stats.open_count || 0) ? signed(openPnl) : "—";
      openPnlEl.className = pnlClass(openPnl);
    }
    const invEl = $("#open-invested-total");
    if (invEl) {
      const invPct = stats.capital_invested_pct || 0;
      const invAmt = stats.capital_invested || 0;
      invEl.textContent = (stats.open_count || 0)
        ? `${invPct.toFixed(1)}% · ${fmtMoney(invAmt)}`
        : "—";
    }
    $("#equity-mode").textContent = s.mode;
    $("#trades-mode").textContent = "mode: " + s.mode;

    // prices
    const prices = o.prices || {};
    if (Object.keys(prices).length) state.symbols = Object.keys(prices);
    $("#prices").innerHTML = Object.keys(prices).length
      ? Object.entries(prices).map(([sym, p]) =>
          `<div class="price-tile"><div class="price-sym">${sym}</div><div class="price-val">${fmtMoney(p)}</div></div>`).join("")
      : `<div class="muted">No prices available</div>`;

    // positions
    renderPositions(o.open_positions || [], acc.equity);

    // activity log
    const log = $("#activity-log");
    log.innerHTML = (o.events || []).map((e) =>
      `<div class="line"><span class="ts">${timeOf(e.ts)}</span><span class="lv-${e.level}">${escapeHtml(e.message)}</span></div>`
    ).join("") || `<div class="muted">No activity yet. Start the engine to begin.</div>`;
  }

  function investBar(pct, amount, notional, marketType) {
    const p = Math.min(100, Math.max(0, pct || 0));
    const sub = marketType === "futures" && notional > amount
      ? `<small class="muted">${fmtMoney(amount)} margin · ${fmtMoney(notional)} exp.</small>`
      : `<small class="muted">${fmtMoney(amount)}</small>`;
    return `<div class="invest-cell">
      <div class="confbar"><div class="track"><div class="fill" style="width:${p}%;background:#6366f1"></div></div><span>${p.toFixed(1)}%</span></div>
      ${sub}
    </div>`;
  }

  function renderPositions(positions, equity) {
    const tb = $("#positions-table").querySelector("tbody");
    if (!positions.length) {
      tb.innerHTML = `<tr><td colspan="11" class="empty">No open positions</td></tr>`;
      return;
    }
    tb.innerHTML = positions.map((p) => {
      const up = p.unrealized_pnl || 0;
      const pct = p.unrealized_pnl_pct || 0;
      const lev = (p.market_type === "futures" && p.leverage) ? ` ${p.leverage}x` : "";
      const pctTxt = `${pct > 0 ? "+" : ""}${pct.toFixed(2)}%`;
      const capPct = p.capital_pct ?? (equity && p.capital_invested ? (p.capital_invested / equity * 100) : 0);
      return `<tr>
        <td><b>${p.symbol}</b></td>
        <td><span class="tag tag-${p.side}">${p.side}${lev}</span></td>
        <td>${fmtNum(p.qty, 6)}</td>
        <td>${fmtMoney(p.entry_price)}</td>
        <td>${fmtMoney(p.last_price)}</td>
        <td>${investBar(capPct, p.capital_invested, p.notional, p.market_type)}</td>
        <td>${fmtMoney(p.stop_loss)}</td>
        <td>${fmtMoney(p.take_profit)}</td>
        <td>${confBar(p.confidence)}</td>
        <td class="${pnlClass(up)} pnl-cell">${signed(up)} <span class="pnl-pct">${pctTxt}</span></td>
        <td><button class="btn btn-sm btn-danger" data-close="${p.id}">Close</button></td>
      </tr>`;
    }).join("");
    tb.querySelectorAll("[data-close]").forEach((b) =>
      b.addEventListener("click", () => closePosition(b.dataset.close)));
  }

  function confBar(c) {
    c = c || 0;
    return `<div class="confbar"><div class="track"><div class="fill" style="width:${c}%;background:${confColor(c)}"></div></div><span>${Math.round(c)}</span></div>`;
  }

  function updateEquityChart(rows) {
    if (!equityChart) return;
    equityChart.data.labels = rows.map((r) => timeOf(r.created_at));
    equityChart.data.datasets[0].data = rows.map((r) => r.equity);
    equityChart.update("none");
  }

  // ---------- actions ----------
  async function closePosition(id) {
    if (!confirm("Close this position at market price?")) return;
    try {
      const o = await api(`/positions/${id}/close`, { method: "POST" });
      renderOverview(o);
      const eq = await api("/equity?limit=300");
      updateEquityChart(eq);
      toast("Position closed", "ok");
    }
    catch (e) { toast("Close failed: " + e.message, "error"); }
  }

  $("#engine-toggle").addEventListener("click", async () => {
    const action = state.engineRunning ? "stop" : "start";
    try {
      await api("/engine", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action }) });
      refreshAll();
    } catch (e) { toast("Engine error: " + e.message, "error"); }
  });

  $("#reset-demo").addEventListener("click", async () => {
    if (state.mode !== "demo") { toast("Reset is only available in Demo mode.", "error"); return; }
    if (!confirm("Reset the demo account?\n\nThis stops the engine and permanently deletes all demo trades, positions and equity history, restoring the starting paper balance. Live data is not affected.")) return;
    const btn = $("#reset-demo");
    btn.disabled = true;
    try {
      const o = await api("/reset", { method: "POST" });
      renderOverview(o);
      refreshAll();
    } catch (e) { toast("Reset failed: " + e.message, "error"); }
    finally { btn.disabled = false; }
  });

  $$(".seg-btn[data-mode]").forEach((b) => b.addEventListener("click", async () => {
    const mode = b.dataset.mode;
    if (mode === state.mode) return;
    if (mode === "live" && !confirm("Switch to LIVE trading? Real orders will use real funds. Ensure KuCoin API keys are saved under Calibration → KuCoin Connection.")) return;
    try {
      await api("/mode", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode }) });
      refreshAll();
    } catch (e) { toast("Mode switch failed: " + e.message, "error"); }
  }));

  $$(".seg-btn[data-market]").forEach((b) => b.addEventListener("click", async () => {
    const market_type = b.dataset.market;
    if (market_type === state.marketType) return;
    if (market_type === "futures" && state.mode === "live" && !confirm("Switch to Live Futures? Real leveraged long/short orders will be placed. Recommended live calibration will be applied.")) return;
    if (market_type === "futures" && state.mode === "demo" && !confirm("Switch to Futures? The bot can now go LONG and SHORT with leverage (demo).")) return;
    try {
      await api("/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ market_type }) });
      refreshAll();
    } catch (e) { toast("Market switch failed: " + e.message, "error"); }
  }));

  // ---------- strategies ----------
  async function loadStrategies() {
    try {
      state.strategies = await api("/strategies");
    } catch (e) { state.strategies = []; }
    const opts = state.strategies.map((s) => {
      const tag = s.backtestable === false ? " ⚠" : "";
      return `<option value="${s.name}">${s.label}${tag}</option>`;
    }).join("");
    const sel = $("#strategy-select");
    if (sel) { sel.innerHTML = opts; sel.value = state.strategy; }
    const bt = $("#bt-strategy");
    if (bt) { bt.innerHTML = opts; bt.value = state.strategy; }
    const mts = $("#meta-trend-strategy");
    if (mts) {
      mts.innerHTML = opts;
      const hasTrend = Array.from(mts.options).some((o) => o.value === "trend");
      mts.value = hasTrend ? "trend" : state.strategy;
    }
  }

  $("#strategy-select")?.addEventListener("change", async (e) => {
    const strategy = e.target.value;
    try {
      await api("/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ strategy }) });
      refreshAll();
    } catch (err) { toast("Strategy switch failed: " + err.message, "error"); }
  });

  // ---------- strategy lab (Phase 0 / 3) ----------
  function initBtEquityChart() {
    const el = $("#btEquityChart");
    if (!el) return;
    const ctx = el.getContext("2d");
    const grad = ctx.createLinearGradient(0, 0, 0, 260);
    grad.addColorStop(0, "rgba(34,211,238,.35)");
    grad.addColorStop(1, "rgba(34,211,238,0)");
    btEquityChart = new Chart(ctx, {
      type: "line",
      data: { labels: [], datasets: [{
        label: "Equity", data: [], borderColor: "#22d3ee", backgroundColor: grad,
        fill: true, tension: 0.3, pointRadius: 0, borderWidth: 2,
      }]},
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { ticks: { color: "#8b97ad", maxTicksLimit: 6 }, grid: { color: "rgba(38,49,73,.4)" } },
          y: { ticks: { color: "#8b97ad" }, grid: { color: "rgba(38,49,73,.4)" } },
        },
      },
    });
  }

  function renderBacktestMetrics(m) {
    const el = $("#bt-metrics");
    if (!el || !m) return;
    const items = [
      ["Net P&L", signed(m.net_pnl), pnlClass(m.net_pnl)],
      ["Return", `${m.total_return_pct}%`, pnlClass(m.total_return_pct)],
      ["Sharpe", String(m.sharpe), ""],
      ["Sortino", String(m.sortino), ""],
      ["Max DD", `${m.max_drawdown_pct}%`, "neg"],
      ["Win Rate", `${m.win_rate_pct}%`, ""],
      ["Profit Factor", String(m.profit_factor), ""],
      ["Expectancy", signed(m.expectancy), pnlClass(m.expectancy)],
      ["Avg R", String(m.avg_r), ""],
      ["Trades", String(m.num_trades), ""],
      ["Fees", fmtMoney(m.total_fees), ""],
    ];
    el.innerHTML = items.map(([label, val, cls]) =>
      `<div class="card stat"><div class="stat-label">${label}</div><div class="stat-value ${cls}">${val}</div></div>`
    ).join("");
  }

  function renderWalkForward(wf) {
    const el = $("#bt-wf");
    if (!el) return;
    if (!wf || !wf.folds || !wf.folds.length) {
      el.innerHTML = `<div class="muted">No walk-forward folds returned.</div>`;
      return;
    }
    el.innerHTML = `
      <div class="fold"><span>Avg Sharpe (OOS)</span><b>${wf.avg_sharpe}</b></div>
      <div class="fold"><span>Avg Return (OOS)</span><b class="${pnlClass(wf.avg_return_pct)}">${wf.avg_return_pct}%</b></div>
      <div class="fold"><span>Positive folds</span><b>${wf.positive_folds} / ${wf.total_folds}</b></div>
      ${wf.folds.map((f) => {
        const m = f.metrics || {};
        return `<div class="fold"><span>Fold ${f.fold} (${f.bars} bars)</span>
          <b class="${pnlClass(m.total_return_pct)}">${m.total_return_pct}% · Sharpe ${m.sharpe}</b></div>`;
      }).join("")}`;
  }

  function renderMetaInfo(info) {
    const el = $("#meta-info");
    if (!el) return;
    if (!info || !info.trained) {
      el.innerHTML = `<div class="muted">No model trained yet. Use <b>Train Trend Model</b> for a symbol, or <b>Train Global ML Filter</b> for all symbols.</div>`;
      return;
    }
    const i = info.info || {};
    const scope = info.symbol ? escapeHtml(info.symbol) : "Global";
    const period = i.period_label || i.period || "—";
    const bars = i.bars != null ? i.bars : "—";
    el.innerHTML = `
      <div class="fold"><span>Scope</span><b class="pos">${scope}</b></div>
      <div class="fold"><span>Status</span><b class="pos">Trained</b></div>
      <div class="fold"><span>Strategy</span><b>${escapeHtml(i.strategy || "—")}</b></div>
      <div class="fold"><span>Timeframe</span><b>${escapeHtml(i.timeframe || "—")}</b></div>
      <div class="fold"><span>History</span><b>${escapeHtml(period)} (${bars} bars)</b></div>
      ${i.relaxed_threshold ? `<div class="fold"><span>Train threshold</span><b>${i.train_threshold} <span class="muted">(relaxed from ${i.calibration_threshold})</span></b></div>` : ""}
      <div class="fold"><span>Samples</span><b>${i.n_samples || "—"}</b></div>
      <div class="fold"><span>Base win rate</span><b>${((i.base_win_rate || 0) * 100).toFixed(1)}%</b></div>
      <div class="fold"><span>Train accuracy</span><b>${((i.train_accuracy || 0) * 100).toFixed(1)}%</b></div>
      ${i.test_accuracy != null ? `<div class="fold"><span>Holdout accuracy</span><b>${(i.test_accuracy * 100).toFixed(1)}% <span class="muted">(${i.holdout_samples || 0} samples)</span></b></div>` : ""}
      <div class="fold"><span>Symbols</span><b>${(i.symbols || []).join(", ") || scope}</b></div>`;
  }

  function renderMetaModelsList(models) {
    const el = $("#meta-models-list");
    const sel = $("#meta-view-symbol");
    if (!el && !sel) return;
    const list = models || [];
    const symModels = list.filter((m) => m.scope === "symbol");
    if (sel) {
      const cur = sel.value;
      sel.innerHTML = `<option value="">Global</option>` +
        symModels.map((m) => `<option value="${escapeHtml(m.symbol)}">${escapeHtml(m.symbol)}</option>`).join("");
      if (cur && symModels.some((m) => m.symbol === cur)) sel.value = cur;
    }
    if (el) {
      if (!list.length) {
        el.innerHTML = "";
        return;
      }
      el.innerHTML = `<div class="muted" style="margin-bottom:4px">Trained models (${list.length})</div>` +
        list.map((m) => {
          const label = m.symbol || "Global";
          const period = m.period_label || m.period || "";
          return `<div class="fold"><span>${escapeHtml(label)}</span><b>${escapeHtml(m.strategy || "—")} · ${escapeHtml(period)}</b></div>`;
        }).join("");
    }
  }

  function renderBacktestTrades(trades) {
    const tb = $("#bt-trades-table")?.querySelector("tbody");
    const cnt = $("#bt-trades-count");
    if (!tb) return;
    const exits = (trades || []).filter((t) => t.kind === "exit");
    if (cnt) cnt.textContent = `${exits.length} exits / ${(trades || []).length} legs`;
    if (!trades || !trades.length) {
      tb.innerHTML = `<tr><td colspan="8" class="empty">No trades in this backtest</td></tr>`;
      return;
    }
    tb.innerHTML = trades.slice(-100).reverse().map((t) => `
      <tr>
        <td>${dateTimeOf(t.time)}</td>
        <td><span class="tag tag-${t.side}">${t.side}</span></td>
        <td>${t.kind}</td>
        <td>${t.reason || "—"}</td>
        <td>${fmtMoney(t.price)}</td>
        <td>${fmtNum(t.qty, 6)}</td>
        <td class="${pnlClass(t.pnl)}">${t.kind === "exit" ? signed(t.pnl) : "—"}</td>
        <td>${t.kind === "exit" ? fmtNum(t.r, 2) : "—"}</td>
      </tr>`).join("");
  }

  function updateBtEquityChart(curve) {
    if (!btEquityChart || !curve) return;
    btEquityChart.data.labels = curve.map((c) => timeOf(c.time));
    btEquityChart.data.datasets[0].data = curve.map((c) => c.equity);
    btEquityChart.update("none");
  }

  async function loadMetaStatus(viewSymbol) {
    const sym = viewSymbol ?? $("#meta-view-symbol")?.value ?? "";
    try {
      const q = sym ? `?symbol=${encodeURIComponent(sym)}` : "";
      const [info, models] = await Promise.all([
        api(`/meta/status${q}`),
        api("/meta/models"),
      ]);
      renderMetaInfo(info);
      renderMetaModelsList(models);
    } catch {
      renderMetaInfo(null);
      renderMetaModelsList([]);
    }
  }

  async function loadLab() {
    await loadStrategies();
    const syms = state.symbols.length ? state.symbols : ["BTC/USDT", "ETH/USDT", "SOL/USDT"];
    const symOpts = syms.map((s) => `<option>${s}</option>`).join("");
    const symSel = $("#bt-symbol");
    if (symSel) symSel.innerHTML = symOpts;
    const metaSym = $("#meta-trend-symbol");
    if (metaSym) metaSym.innerHTML = symOpts;
    const btStrat = $("#bt-strategy");
    if (btStrat && state.strategy) btStrat.value = state.strategy;
    updateBtStrategyBadge();
    await loadMetaStatus();
  }

  function updateBtStrategyBadge() {
    const badge = $("#bt-strategy-badge");
    const name = $("#bt-strategy")?.value;
    const strat = state.strategies.find((s) => s.name === name);
    if (!badge || !strat) return;
    if (strat.backtestable === false) {
      badge.textContent = "Not backtestable";
      badge.className = "pill pill-idle";
      badge.title = strat.backtest_note || "";
    } else if (strat.backtest_note) {
      badge.textContent = "Note";
      badge.className = "pill pill-run";
      badge.title = strat.backtest_note;
    } else {
      badge.textContent = "";
    }
  }

  $("#bt-strategy")?.addEventListener("change", updateBtStrategyBadge);

  $("#bt-run")?.addEventListener("click", async () => {
    const btn = $("#bt-run");
    const status = $("#lab-status");
    const symbol = $("#bt-symbol")?.value || "BTC/USDT";
    const strategy = $("#bt-strategy")?.value || state.strategy;
    const timeframe = $("#bt-timeframe")?.value || "1h";
    btn.disabled = true;
    if (status) status.textContent = "Running backtest…";
    try {
      const res = await api("/backtest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, strategy, timeframe, limit: 800, walk_forward: true }),
      });
      renderBacktestMetrics(res.metrics);
      updateBtEquityChart(res.equity_curve);
      renderWalkForward(res.walk_forward);
      renderBacktestTrades(res.trades);
      if (status) status.textContent = "Done ✓";
      setTimeout(() => { if (status) status.textContent = ""; }, 3000);
    } catch (e) {
      if (status) status.textContent = "";
      toast("Backtest failed: " + e.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  $("#meta-train")?.addEventListener("click", async () => {
    const btn = $("#meta-train");
    const status = $("#lab-status");
    const strategy = $("#bt-strategy")?.value || state.strategy;
    const timeframe = $("#bt-timeframe")?.value || "1h";
    btn.disabled = true;
    if (status) status.textContent = "Training global meta-filter…";
    try {
      const res = await api("/meta/train", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ strategy, timeframe, limit: 1000, all_symbols: true }),
      });
      renderMetaInfo({ trained: true, info: res, symbol: null });
      await loadMetaStatus("");
      if (status) status.textContent = "Global model trained ✓";
      setTimeout(() => { if (status) status.textContent = ""; }, 3000);
    } catch (e) {
      if (status) status.textContent = "";
      toast("Training failed: " + e.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  $("#meta-trend-train")?.addEventListener("click", async () => {
    const btn = $("#meta-trend-train");
    const status = $("#lab-status");
    const symbol = $("#meta-trend-symbol")?.value;
    const strategy = $("#meta-trend-strategy")?.value || "trend";
    const timeframe = $("#meta-trend-timeframe")?.value || "1h";
    const period = $("#meta-trend-period")?.value || "90d";
    if (!symbol) {
      toast("Select a symbol to train", "error");
      return;
    }
    btn.disabled = true;
    if (status) status.textContent = `Training trend model for ${symbol}…`;
    try {
      const res = await api("/meta/train", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, strategy, timeframe, period }),
      });
      const viewSel = $("#meta-view-symbol");
      if (viewSel) viewSel.value = symbol;
      renderMetaInfo({ trained: true, info: res, symbol });
      await loadMetaStatus(symbol);
      if (status) status.textContent = `${symbol} model trained ✓`;
      setTimeout(() => { if (status) status.textContent = ""; }, 3000);
      toast(`${symbol} trend model ready (${res.period_label || period})`, "success");
    } catch (e) {
      if (status) status.textContent = "";
      toast("Training failed: " + e.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  $("#meta-view-symbol")?.addEventListener("change", () => loadMetaStatus());

  // ---------- signals / confidence ----------
  function actionReasonText(s) {
    if (s.acted) return "Trade opened";
    return s.action_reason || (s.breakdown && s.breakdown.action_reason) || "—";
  }

  function actionReasonCell(s) {
    if (s.acted) return `<span class="tag tag-yes">Traded</span>`;
    const r = actionReasonText(s);
    if (r === "—") return `<span class="muted">—</span>`;
    return `<span class="skip-reason" title="${escapeHtml(r)}">${escapeHtml(r)}</span>`;
  }

  async function loadSignals() {
    try {
      const signals = await api("/signals?limit=60");
      const tb = $("#signals-table").querySelector("tbody");
      if (!signals.length) { tb.innerHTML = `<tr><td colspan="6" class="empty">No signals yet</td></tr>`; return; }
      tb.innerHTML = signals.map((s) => `
        <tr class="row-click ${s.id === state.selectedSignalId ? "selected" : ""}" data-sig="${s.id}">
          <td>${timeOf(s.created_at)}</td>
          <td><b>${s.symbol}</b></td>
          <td><span class="tag tag-${s.direction}">${s.direction}</span></td>
          <td>${confBar(s.confidence)}</td>
          <td><span class="tag tag-${s.acted ? "yes" : "no"}">${s.acted ? "yes" : "no"}</span></td>
          <td>${actionReasonCell(s)}</td>
        </tr>`).join("");
      tb.querySelectorAll("[data-sig]").forEach((row) =>
        row.addEventListener("click", () => selectSignal(parseInt(row.dataset.sig, 10))));
      if (state.selectedSignalId == null && signals.length) selectSignal(signals[0].id);
    } catch (e) { /* ignore */ }
  }

  async function selectSignal(id) {
    state.selectedSignalId = id;
    $$("#signals-table [data-sig]").forEach((r) => r.classList.toggle("selected", parseInt(r.dataset.sig, 10) === id));
    try {
      const s = await api(`/signals/${id}`);
      renderBreakdown(s);
    } catch (e) { /* ignore */ }
  }

  function renderBreakdown(s) {
    $("#breakdown-empty").classList.add("hidden");
    $("#breakdown-body").classList.remove("hidden");
    $("#breakdown-symbol").textContent = `${s.symbol} · ${dateTimeOf(s.created_at)}`;

    const conf = Math.round(s.confidence || 0);
    $("#gauge-value").textContent = conf;
    $("#gauge-value").style.color = confColor(conf);
    gaugeChart.data.datasets[0].data = [conf, 100 - conf];
    gaugeChart.data.datasets[0].backgroundColor = [confColor(conf), "#1c2434"];
    gaugeChart.update();

    const actionReason = actionReasonText(s);
    const actionBanner = $("#bk-action-reason");
    if (s.acted) {
      actionBanner.className = "action-reason action-reason-acted";
      actionBanner.textContent = actionReason;
      actionBanner.classList.remove("hidden");
    } else if (actionReason && actionReason !== "—") {
      actionBanner.className = "action-reason action-reason-skipped";
      actionBanner.textContent = actionReason;
      actionBanner.classList.remove("hidden");
    } else {
      actionBanner.classList.add("hidden");
      actionBanner.textContent = "";
    }

    const bkAction = $("#bk-action");
    bkAction.textContent = actionReason;
    bkAction.className = s.acted ? "tag tag-yes" : (actionReason !== "—" ? "skip-reason-inline" : "");

    $("#bk-dir").textContent = s.direction;
    $("#bk-dir").className = "tag tag-" + s.direction;
    $("#bk-ta").textContent = fmtNum(s.ta_score, 3);
    $("#bk-ta").style.color = scoreColor(s.ta_score);
    $("#bk-sent").textContent = fmtNum(s.sentiment_score, 3);
    $("#bk-sent").style.color = scoreColor(s.sentiment_score);

    const bd = s.breakdown || {};
    const w = bd.weights || {};
    $("#bk-weights").textContent = `${Math.round((w.ta || 0) * 100)}% / ${Math.round((w.sentiment || 0) * 100)}%`;

    const extra = [];
    if (bd.mtf_alignment) extra.push(`MTF: ${bd.mtf_alignment}`);
    if (bd.meta_prob) extra.push(`Meta: ${bd.meta_prob}`);
    if (bd.spread_bps != null) extra.push(`Spread: ${bd.spread_bps} bps`);
    if (s.meta_prob) extra.push(`ML p=${fmtNum(s.meta_prob, 2)}`);
    if (extra.length) {
      $("#bk-weights").textContent += " · " + extra.join(" · ");
    }

    // TA indicators bar chart
    const inds = (bd.technical && bd.technical.indicators) || [];
    taChart.data.labels = inds.map((i) => i.name);
    taChart.data.datasets[0].data = inds.map((i) => i.signal);
    taChart.data.datasets[0].backgroundColor = inds.map((i) => scoreColor(i.signal));
    taChart.update();

    // Sentiment sources
    const sources = (bd.sentiment && bd.sentiment.sources) || [];
    $("#sentiment-sources").innerHTML = sources.length ? sources.map((src) => `
      <div class="source">
        <div class="source-head">
          <span class="source-name">${escapeHtml(src.source)}</span>
          <span class="source-score" style="color:${scoreColor(src.score)}">${fmtNum(src.score, 3)}</span>
        </div>
        <div class="source-note">${escapeHtml(src.note || "")} · ${src.items_analyzed} item(s) analyzed</div>
        ${(src.sample && src.sample.length) ? `<div class="source-sample">"${escapeHtml(src.sample[0])}"</div>` : ""}
      </div>`).join("") : `<div class="muted">No sentiment sources returned data for this signal.</div>`;
  }

  $("#export-trades")?.addEventListener("click", () => {
    const mode = state.mode || "demo";
    window.location.href = `${API}/trades/export?mode=${encodeURIComponent(mode)}`;
  });

  async function loadAnalytics() {
    try {
      const [a, v] = await Promise.all([api("/analytics"), api("/validate")]);
      const cards = $("#analytics-cards");
      if (cards) {
        const items = [
          ["Closed Trades", String(a.closed_trades), ""],
          ["Win Rate", `${a.win_rate_pct}%`, ""],
          ["Total P&L", signed(a.total_pnl), pnlClass(a.total_pnl)],
          ["Avg R", String(a.avg_r), ""],
          ["Profit Factor", String(a.profit_factor), ""],
          ["Fee Drag", `${a.fee_drag}%`, ""],
        ];
        cards.innerHTML = items.map(([label, val, cls]) =>
          `<div class="card stat"><div class="stat-label">${label}</div><div class="stat-value ${cls}">${val}</div></div>`
        ).join("");
      }
      const byS = $("#analytics-by-strategy");
      if (byS) {
        byS.innerHTML = (a.by_strategy || []).length
          ? a.by_strategy.map((r) =>
            `<div class="fold"><span>${escapeHtml(r.strategy)} (${r.trades})</span>
             <b class="${pnlClass(r.pnl)}">${signed(r.pnl)} · ${r.win_rate_pct}% WR</b></div>`
          ).join("")
          : `<div class="muted">No closed trades yet.</div>`;
      }
      const vi = $("#validation-issues");
      if (vi) {
        vi.innerHTML = (v.issues || []).length
          ? v.issues.map((i) =>
            `<div class="fold"><span class="${i.level === "error" ? "neg" : ""}">${i.level}</span><b>${escapeHtml(i.message)}</b></div>`
          ).join("")
          : `<div class="muted">No configuration issues.</div>`;
      }
    } catch (e) { toast("Analytics load failed: " + e.message, "error"); }
  }

  // ---------- trades ----------
  async function loadTrades() {
    try {
      const trades = await api("/trades?limit=150");
      const tb = $("#trades-table").querySelector("tbody");
      if (!trades.length) { tb.innerHTML = `<tr><td colspan="10" class="empty">No trades yet</td></tr>`; return; }
      tb.innerHTML = trades.map((t) => `
        <tr>
          <td>${dateTimeOf(t.created_at)}</td>
          <td><b>${t.symbol}</b></td>
          <td><span class="tag tag-${t.side}">${t.side}</span></td>
          <td>${t.kind}</td>
          <td>${t.reason || "—"}</td>
          <td>${fmtNum(t.qty, 6)}</td>
          <td>${fmtMoney(t.price)}</td>
          <td>${fmtMoney(t.fee)}</td>
          <td>${t.confidence ? Math.round(t.confidence) + "%" : "—"}</td>
          <td class="${pnlClass(t.realized_pnl)}">${t.kind === "exit" ? signed(t.realized_pnl) : "—"}</td>
        </tr>`).join("");
    } catch (e) { /* ignore */ }
  }

  // ---------- calibration ----------
  const CAL_MODE_KEY = "tradebot_cal_mode";
  const SIMPLE_RR_LEVEL_KEY = "tradebot_simple_rr";
  const SIMPLE_RR_TIER2 = 120;
  const SIMPLE_RR_MAX = 140;

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function simpleLevelToSettings(level) {
    const clamped = Math.max(0, Math.min(SIMPLE_RR_MAX, level));
    if (clamped <= 100) {
      const t = clamped / 100;
      const stopLoss = lerp(4.0, 1.5, t);
      const rrRatio = lerp(3.0, 1.5, t);
      const takeProfit = stopLoss * rrRatio;
      return {
        risk_per_trade_pct: Math.round(lerp(0.5, 5.0, t) * 10) / 10,
        stop_loss_pct: Math.round(stopLoss * 10) / 10,
        take_profit_pct: Math.round(takeProfit * 10) / 10,
        signal_threshold: Math.round(lerp(80, 45, t)),
        max_trades_per_day: Math.round(lerp(3, 25, t)),
        min_interval_minutes: Math.round(lerp(120, 5, t)),
        max_concurrent_positions: Math.round(lerp(2, 10, t)),
        max_position_pct: Math.round(lerp(8, 35, t)),
        daily_max_drawdown_pct: Math.round(lerp(6, 20, t)),
      };
    }
    if (clamped <= SIMPLE_RR_TIER2) {
      const extra = (clamped - 100) / (SIMPLE_RR_TIER2 - 100);
      const stopLoss = lerp(1.5, 1.0, extra);
      const rrRatio = lerp(1.5, 1.2, extra);
      const takeProfit = stopLoss * rrRatio;
      return {
        risk_per_trade_pct: Math.round(lerp(5.0, 8.0, extra) * 10) / 10,
        stop_loss_pct: Math.round(stopLoss * 10) / 10,
        take_profit_pct: Math.round(takeProfit * 10) / 10,
        signal_threshold: Math.round(lerp(45, 35, extra)),
        max_trades_per_day: Math.round(lerp(25, 40, extra)),
        min_interval_minutes: Math.round(lerp(5, 0, extra)),
        max_concurrent_positions: Math.round(lerp(10, 15, extra)),
        max_position_pct: Math.round(lerp(35, 50, extra)),
        daily_max_drawdown_pct: Math.round(lerp(20, 30, extra)),
      };
    }
    const ultra = (clamped - SIMPLE_RR_TIER2) / (SIMPLE_RR_MAX - SIMPLE_RR_TIER2);
    const stopLoss = lerp(1.0, 0.8, ultra);
    const rrRatio = lerp(1.2, 1.0, ultra);
    const takeProfit = stopLoss * rrRatio;
    return {
      risk_per_trade_pct: Math.round(lerp(8.0, 12.0, ultra) * 10) / 10,
      stop_loss_pct: Math.round(stopLoss * 10) / 10,
      take_profit_pct: Math.round(takeProfit * 10) / 10,
      signal_threshold: Math.round(lerp(35, 25, ultra)),
      max_trades_per_day: Math.round(lerp(40, 60, ultra)),
      min_interval_minutes: 0,
      max_concurrent_positions: Math.round(lerp(15, 20, ultra)),
      max_position_pct: Math.round(lerp(50, 75, ultra)),
      daily_max_drawdown_pct: Math.round(lerp(30, 40, ultra)),
    };
  }

  function settingsToSimpleLevel(s) {
    const stored = localStorage.getItem(SIMPLE_RR_LEVEL_KEY);
    if (stored != null && stored !== "") {
      const n = parseInt(stored, 10);
      if (!Number.isNaN(n)) return Math.max(0, Math.min(SIMPLE_RR_MAX, n));
    }
    if (!s) return 50;
    const risk = Number(s.risk_per_trade_pct ?? 2);
    if (risk > 8.0) {
      const ultra = Math.max(0, Math.min(1, (risk - 8.0) / (12.0 - 8.0)));
      return Math.round(SIMPLE_RR_TIER2 + ultra * (SIMPLE_RR_MAX - SIMPLE_RR_TIER2));
    }
    if (risk > 5.0) {
      const extra = Math.max(0, Math.min(1, (risk - 5.0) / (8.0 - 5.0)));
      return Math.round(100 + extra * (SIMPLE_RR_TIER2 - 100));
    }
    const tRisk = (risk - 0.5) / (5.0 - 0.5);
    const tThresh = (Number(s.signal_threshold ?? 60) - 80) / (45 - 80);
    const sl = Number(s.stop_loss_pct ?? 2);
    const tp = Number(s.take_profit_pct ?? 4);
    const rr = sl > 0 ? tp / sl : 2;
    const tRr = (3.0 - rr) / (3.0 - 1.5);
    const t = Math.max(0, Math.min(1, (tRisk + tThresh + tRr) / 3));
    return Math.round(t * 100);
  }

  function simpleProfileLabel(level) {
    if (level <= 20) return "Very conservative";
    if (level <= 40) return "Conservative";
    if (level <= 60) return "Balanced";
    if (level <= 80) return "Aggressive";
    if (level <= 100) return "Very aggressive";
    if (level <= 105) return "Ultra aggressive";
    if (level <= 110) return "High risk";
    if (level <= 115) return "Extreme";
    if (level <= 120) return "Maximum";
    if (level <= 125) return "Overdrive";
    if (level <= 130) return "Reckless";
    if (level <= 135) return "Danger zone";
    return "All-in";
  }

  function updateSimplePreview(level) {
    const mapped = simpleLevelToSettings(level);
    const sl = mapped.stop_loss_pct;
    const tp = mapped.take_profit_pct;
    const rr = sl > 0 ? (tp / sl).toFixed(1) : "—";
    const summary = $("#simple-rr-summary");
    if (summary) {
      summary.textContent = `${simpleProfileLabel(level)} · ${mapped.risk_per_trade_pct}% risk/trade · ${rr}:1 reward/risk`;
    }
    const preview = $("#simple-rr-preview");
    if (preview) {
      const items = [
        ["Confidence min", `${mapped.signal_threshold}%`],
        ["Trades / day", String(mapped.max_trades_per_day)],
        ["Min interval", `${mapped.min_interval_minutes}m`],
        ["Max positions", String(mapped.max_concurrent_positions)],
        ["Stop / target", `${sl}% / ${tp}%`],
        ["Max position", `${mapped.max_position_pct}%`],
        ["Daily DD cap", `${mapped.daily_max_drawdown_pct}%`],
      ];
      preview.innerHTML = items.map(([k, v]) =>
        `<div class="simple-rr-stat"><span>${k}</span><b>${v}</b></div>`
      ).join("");
    }
    const mid = document.querySelector(".simple-rr-labels strong");
    if (mid) mid.textContent = simpleProfileLabel(level);
  }

  function setCalibrationMode(mode, persist = true) {
    const simple = mode === "simple";
    $("#calibration-simple")?.classList.toggle("hidden", !simple);
    $("#calibration-advanced")?.classList.toggle("hidden", simple);
    $("#cal-mode-simple")?.classList.toggle("active", simple);
    $("#cal-mode-advanced")?.classList.toggle("active", !simple);
    $("#cal-mode-simple")?.setAttribute("aria-selected", simple ? "true" : "false");
    $("#cal-mode-advanced")?.setAttribute("aria-selected", simple ? "false" : "true");
    if (persist) localStorage.setItem(CAL_MODE_KEY, mode);
  }

  function syncSimpleSliderFromSettings(s) {
    const el = $("#simple_rr_level");
    if (!el) return;
    const level = settingsToSimpleLevel(s);
    el.value = String(level);
    updateSimplePreview(level);
  }

  const sliderIds = [
    "signal_threshold", "max_trades_per_day", "min_interval_minutes", "max_concurrent_positions",
    "leverage", "risk_per_trade_pct", "max_position_pct", "stop_loss_pct", "take_profit_pct",
    "daily_max_drawdown_pct", "ta_weight", "sentiment_weight",
  ];
  const integerSliderKeys = new Set([
    "max_trades_per_day", "min_interval_minutes", "max_concurrent_positions", "leverage",
    "max_consecutive_losses", "loss_streak_cooldown_minutes",
    "scalping_loop_seconds", "scalping_max_hold_minutes",
  ]);
  const advSliderIds = [
    "atr_stop_mult", "atr_target_mult", "trailing_atr_mult", "breakeven_at_r", "partial_tp_pct",
    "max_hold_hours", "kelly_fraction", "vol_target_pct", "meta_threshold",
    "scalping_loop_seconds", "scalping_max_hold_minutes",
  ];
  const checkboxIds = [
    "use_regime_filter", "use_atr_exits", "use_trailing_stop", "use_signal_reversal_exit",
    "use_exchange_stops", "use_partial_tp", "use_maker_orders",
    "use_kelly", "use_vol_target", "use_correlation_cap", "use_mtf", "use_funding_filter", "use_meta_filter",
  ];

  const safetySliderIds = [
    "max_consecutive_losses", "loss_streak_cooldown_minutes", "max_spread_bps", "net_exposure_limit_pct",
  ];
  const safetyCheckboxIds = ["live_read_only", "use_onchain"];

  let _settingsLoadGen = 0;

  function applySettingsToForm(s) {
    if (!s) return;
    state.settings = s;
    [...sliderIds, ...advSliderIds, ...safetySliderIds].forEach((id) => {
      const el = $("#" + id);
      if (el && s[id] !== undefined) {
        el.value = s[id];
        updateOutput(id);
      }
    });
    [...checkboxIds, ...safetyCheckboxIds].forEach((id) => {
      const el = $("#" + id);
      if (el && s[id] !== undefined) el.checked = !!s[id];
    });
    const htf = $("#higher_timeframe");
    if (htf && s.higher_timeframe) htf.value = s.higher_timeframe;
    const stf = $("#scalping_timeframe");
    if (stf && s.scalping_timeframe) stf.value = s.scalping_timeframe;
    renderSymbolToggles(s);
    syncSimpleSliderFromSettings(s);
  }

  function collectSliderPayload(ids) {
    const payload = {};
    ids.forEach((id) => {
      const el = $("#" + id);
      if (!el) return;
      const n = parseFloat(el.value);
      payload[id] = integerSliderKeys.has(id) ? Math.round(n) : n;
    });
    return payload;
  }

  async function saveSimpleCalibration() {
    const el = $("#simple_rr_level");
    if (!el) return;
    const level = parseInt(el.value, 10);
    const payload = simpleLevelToSettings(level);
    try {
      const s = await api("/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      localStorage.setItem(SIMPLE_RR_LEVEL_KEY, String(level));
      _settingsLoadGen += 1;
      applySettingsToForm(s);
      updateSimplePreview(level);
      toast("Risk / reward profile saved", "ok");
      const st = $("#save-simple-status");
      if (st) {
        st.textContent = "Saved ✓";
        setTimeout(() => { st.textContent = ""; }, 2500);
      }
    } catch (e) {
      toast("Save failed: " + e.message, "error");
    }
  }

  async function saveCalibration() {
    const payload = collectSliderPayload(sliderIds);
    try {
      const s = await api("/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      _settingsLoadGen += 1;
      applySettingsToForm(s);
      localStorage.removeItem(SIMPLE_RR_LEVEL_KEY);
      toast("Calibration saved", "ok");
      const st = $("#save-status");
      if (st) {
        st.textContent = "Saved ✓";
        setTimeout(() => { st.textContent = ""; }, 2500);
      }
    } catch (e) {
      toast("Save failed: " + e.message, "error");
    }
  }

  async function saveAdvancedSettings() {
    const payload = {
      ...collectSliderPayload(advSliderIds),
    };
    [...checkboxIds].forEach((id) => {
      const el = $("#" + id);
      if (el) payload[id] = el.checked;
    });
    const htf = $("#higher_timeframe");
    if (htf) payload.higher_timeframe = htf.value;
    const stf = $("#scalping_timeframe");
    if (stf) payload.scalping_timeframe = stf.value;
    try {
      const s = await api("/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      _settingsLoadGen += 1;
      applySettingsToForm(s);
      localStorage.removeItem(SIMPLE_RR_LEVEL_KEY);
      toast("Advanced settings saved", "ok");
      const st = $("#save-advanced-status");
      if (st) {
        st.textContent = "Saved ✓";
        setTimeout(() => { st.textContent = ""; }, 2500);
      }
    } catch (e) {
      toast("Save failed: " + e.message, "error");
    }
  }

  async function saveSafetyRails() {
    const payload = {
      ...collectSliderPayload(safetySliderIds),
    };
    safetyCheckboxIds.forEach((id) => {
      const el = $("#" + id);
      if (el) payload[id] = el.checked;
    });
    try {
      const s = await api("/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      _settingsLoadGen += 1;
      applySettingsToForm(s);
      toast("Safety rails saved", "ok");
      const st = $("#save-safety-status");
      if (st) {
        st.textContent = "Saved ✓";
        setTimeout(() => { st.textContent = ""; }, 2500);
      }
    } catch (e) {
      toast("Save failed: " + e.message, "error");
    }
  }

  async function loadPresets() {
    try {
      const presets = await api("/presets");
      const sel = $("#preset-select");
      if (sel) sel.innerHTML = presets.map((p) => `<option>${escapeHtml(p.name)}</option>`).join("");
    } catch { /* ignore */ }
  }

  function availableSymbols(s) {
    if (s?.available_symbols?.length) return s.available_symbols;
    if (state.symbols.length) return state.symbols;
    return get_settings_symbols_fallback();
  }

  function renderSymbolToggles(s) {
    const box = $("#symbol-toggles");
    if (!box) return;
    const all = availableSymbols(s);
    const filterActive = !!s?.symbols_filter_active;
    const enabled = filterActive && s.enabled_symbols?.length
      ? s.enabled_symbols
      : all;
    box.innerHTML = all.map((sym) =>
      `<label class="symbol-toggle"><input type="checkbox" data-sym="${escapeHtml(sym)}" ${enabled.includes(sym) ? "checked" : ""}/> ${escapeHtml(sym)}</label>`
    ).join("");
  }

  function setAllSymbolToggles(checked) {
    $$("#symbol-toggles input[type=checkbox]").forEach((el) => { el.checked = checked; });
  }

  async function saveSymbols() {
    const enabled = $$("#symbol-toggles input:checked").map((el) => el.dataset.sym);
    if (!enabled.length) {
      toast("Select at least one symbol to trade", "error");
      return;
    }
    try {
      const s = await api("/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled_symbols: enabled }),
      });
      _settingsLoadGen += 1;
      applySettingsToForm(s);
      toast("Symbols saved", "ok");
      const st = $("#save-symbols-status");
      if (st) {
        st.textContent = "Saved ✓";
        setTimeout(() => { st.textContent = ""; }, 2500);
      }
    } catch (e) {
      toast("Save failed: " + e.message, "error");
    }
  }

  function get_settings_symbols_fallback() {
    return ["BTC/USDT", "ETH/USDT", "SOL/USDT"];
  }

  function getCredPayload() {
    return {
      api_key: $("#cred-api-key")?.value?.trim() || "",
      api_secret: $("#cred-api-secret")?.value || "",
      api_passphrase: $("#cred-api-passphrase")?.value || "",
    };
  }

  function renderCredentialsPanel(cred, testResult) {
    if (!cred) return;
    const pill = $("#cred-status-pill");
    const connected = $("#cred-connected");
    const form = $("#cred-form");
    if (cred.configured) {
      if (pill) { pill.className = "pill pill-run"; pill.textContent = "Connected"; }
      if (connected) connected.classList.remove("hidden");
      if (form) form.classList.add("hidden");
      if ($("#cred-masked-key")) $("#cred-masked-key").textContent = cred.masked_key || "••••";
      if ($("#cred-source")) {
        const src = cred.source === "app" ? "Saved in app" : cred.source === "env" ? ".env file" : "—";
        $("#cred-source").textContent = src;
      }
      const rm = $("#cred-remove");
      if (rm) rm.style.display = cred.in_app ? "" : "none";
      if (testResult) {
        if ($("#cred-spot-bal")) $("#cred-spot-bal").textContent = testResult.spot_usdt != null ? fmtMoney(testResult.spot_usdt) : "—";
        if ($("#cred-fut-bal")) $("#cred-fut-bal").textContent = testResult.futures_usdt != null ? fmtMoney(testResult.futures_usdt) : "—";
      }
    } else {
      if (pill) { pill.className = "pill pill-idle"; pill.textContent = "Not connected"; }
      if (connected) connected.classList.add("hidden");
      if (form) form.classList.remove("hidden");
    }
  }

  async function loadCredentials(testAfter = false) {
    try {
      const cred = await api("/credentials");
      let testResult = null;
      if (testAfter && cred.configured && cred.in_app) {
        const p = getCredPayload();
        if (!p.api_key) {
          renderCredentialsPanel(cred);
          return;
        }
      }
      renderCredentialsPanel(cred, testResult);
    } catch { renderCredentialsPanel({ configured: false }); }
  }

  async function runCredTest(saveAfter = false) {
    const p = getCredPayload();
    if (!p.api_key || !p.api_secret || !p.api_passphrase) {
      toast("Fill in API key, secret and passphrase", "error");
      return null;
    }
    const msg = $("#cred-status-msg");
    if (msg) msg.textContent = "Testing…";
    try {
      const path = saveAfter ? "/credentials" : "/credentials/test";
      const method = saveAfter ? "POST" : "POST";
      const res = await api(path, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(p),
      });
      if (msg) msg.textContent = saveAfter ? "Saved ✓" : "Connection OK ✓";
      setTimeout(() => { if (msg) msg.textContent = ""; }, 3000);
      renderCredentialsPanel({
        configured: true,
        masked_key: res.masked_key,
        source: res.source || "app",
        in_app: true,
      }, res);
      $("#cred-api-key").value = "";
      $("#cred-api-secret").value = "";
      $("#cred-api-passphrase").value = "";
      toast(saveAfter ? "KuCoin keys saved" : "Connection successful", "ok");
      refreshAll();
      return res;
    } catch (e) {
      if (msg) msg.textContent = "";
      toast(e.message, "error");
      return null;
    }
  }

  $("#cred-test")?.addEventListener("click", () => runCredTest(false));
  $("#cred-save")?.addEventListener("click", () => runCredTest(true));
  $("#cred-test-saved")?.addEventListener("click", async () => {
    try {
      const res = await api("/credentials/retest", { method: "POST" });
      const cred = await api("/credentials");
      renderCredentialsPanel(cred, res);
      toast("Connection OK", "ok");
    } catch (e) { toast(e.message, "error"); }
  });
  $("#cred-remove")?.addEventListener("click", async () => {
    if (!confirm("Remove saved KuCoin API keys from this app? Live trading will stop working until you add keys again.")) return;
    try {
      await api("/credentials", { method: "DELETE" });
      toast("Keys removed", "ok");
      renderCredentialsPanel({ configured: false });
      refreshAll();
    } catch (e) { toast(e.message, "error"); }
  });

  async function loadSettings() {
    const gen = ++_settingsLoadGen;
    const savedMode = localStorage.getItem(CAL_MODE_KEY) || "simple";
    setCalibrationMode(savedMode, false);
    try {
      const s = await api("/settings");
      if (gen !== _settingsLoadGen) return;
      applySettingsToForm(s);
      await loadPresets();
      await loadCredentials();
    } catch (e) {
      if (gen === _settingsLoadGen) toast("Failed to load settings: " + e.message, "error");
    }
  }

  function updateOutput(id) {
    const el = $("#" + id);
    const out = $("#out-" + id);
    if (out && el) out.textContent = el.value;
  }

  // ---------- new coin offerings (NCO) ----------
  const ncoSliderIds = [
    "nco_allocation_pct", "nco_peak_trail_pct", "nco_stop_loss_pct",
    "nco_entry_confidence", "nco_watch_minutes", "nco_max_hold_hours",
  ];
  const ncoIntegerKeys = new Set(["nco_entry_confidence", "nco_watch_minutes", "nco_max_hold_hours"]);

  function applyNcoSettingsToForm(s) {
    if (!s) return;
    ncoSliderIds.forEach((id) => {
      const el = $("#" + id);
      if (el && s[id] !== undefined) {
        el.value = s[id];
        updateOutput(id);
      }
    });
    const en = $("#nco_enabled");
    if (en && s.nco_enabled !== undefined) en.checked = !!s.nco_enabled;
  }

  function ncoStatusTag(status) {
    const cls = {
      scheduled: "tag-flat", watching: "tag-long", entered: "tag-yes",
      exited: "tag-yes", skipped: "tag-no", failed: "tag-no", cancelled: "tag-flat",
    };
    return `<span class="tag ${cls[status] || "tag-flat"}">${escapeHtml(status)}</span>`;
  }

  function renderNcoTable(listings) {
    const tb = $("#nco-table")?.querySelector("tbody");
    const cnt = $("#nco-count");
    if (cnt) cnt.textContent = listings.length ? `(${listings.length})` : "";
    if (!tb) return;
    if (!listings.length) {
      tb.innerHTML = `<tr><td colspan="7" class="empty">No listings scheduled</td></tr>`;
      return;
    }
    tb.innerHTML = listings.map((r) => `
      <tr>
        <td>${dateTimeOf(r.launch_at)}</td>
        <td><b>${escapeHtml(r.symbol)}</b></td>
        <td>${ncoStatusTag(r.status)}</td>
        <td class="muted" title="${escapeHtml(r.entry_reason || "")}">${r.entry_price ? fmtNum(r.entry_price, 6) : "—"}</td>
        <td class="muted" title="${escapeHtml(r.exit_reason || "")}">${r.exit_price ? fmtNum(r.exit_price, 6) : "—"}</td>
        <td>${escapeHtml(r.source)}</td>
        <td>${["scheduled", "watching"].includes(r.status) ? `<button type="button" class="btn btn-sm nco-cancel" data-id="${r.id}">Cancel</button>` : ""}</td>
      </tr>`).join("");
    tb.querySelectorAll(".nco-cancel").forEach((btn) =>
      btn.addEventListener("click", async () => {
        try {
          await api(`/nco/${btn.dataset.id}`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ status: "cancelled" }),
          });
          toast("Listing cancelled", "ok");
          loadListings();
        } catch (e) { toast(e.message, "error"); }
      })
    );
  }

  async function loadListings() {
    try {
      const [listings, settings] = await Promise.all([api("/nco"), api("/settings")]);
      applyNcoSettingsToForm(settings);
      renderNcoTable(listings);
    } catch (e) {
      toast("Failed to load listings: " + e.message, "error");
    }
  }

  async function saveNcoSettings() {
    const payload = collectSliderPayload(ncoSliderIds);
    ncoIntegerKeys.forEach((k) => {
      if (payload[k] != null) payload[k] = Math.round(payload[k]);
    });
    const en = $("#nco_enabled");
    if (en) payload.nco_enabled = en.checked;
    try {
      const s = await api("/settings", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      applyNcoSettingsToForm(s);
      toast("NCO settings saved", "ok");
      const st = $("#save-nco-status");
      if (st) {
        st.textContent = "Saved ✓";
        setTimeout(() => { st.textContent = ""; }, 2500);
      }
    } catch (e) {
      toast("Save failed: " + e.message, "error");
    }
  }

  $("#save-nco-settings")?.addEventListener("click", saveNcoSettings);
  ncoSliderIds.forEach((id) => {
    const el = $("#" + id);
    if (el) el.addEventListener("input", () => updateOutput(id));
  });

  $("#nco-add")?.addEventListener("click", async () => {
    const symbol = $("#nco-symbol")?.value?.trim();
    const launchLocal = $("#nco-launch-at")?.value;
    if (!symbol || !launchLocal) {
      toast("Enter symbol and launch time", "error");
      return;
    }
    const launch_at = new Date(launchLocal).toISOString();
    try {
      await api("/nco", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, launch_at, notes: $("#nco-notes")?.value || "" }),
      });
      toast("Listing scheduled", "ok");
      $("#nco-symbol").value = "";
      $("#nco-notes").value = "";
      loadListings();
    } catch (e) { toast(e.message, "error"); }
  });

  $("#nco-scan")?.addEventListener("click", async () => {
    const box = $("#nco-scan-results");
    if (box) box.textContent = "Scanning KuCoin…";
    try {
      const res = await api("/nco/scan");
      const items = res.items || [];
      if (!items.length) {
        if (box) box.innerHTML = `<span class="muted">No upcoming USDT listings found on KuCoin right now.</span>`;
        return;
      }
      if (box) {
        box.innerHTML = items.map((it) =>
          `<div class="fold"><span>${escapeHtml(it.symbol)}</span><b>${dateTimeOf(it.launch_at)}</b></div>`
        ).join("");
      }
    } catch (e) {
      if (box) box.textContent = "";
      toast(e.message, "error");
    }
  });

  $("#nco-import-scan")?.addEventListener("click", async () => {
    try {
      const res = await api("/nco/scan/import", { method: "POST" });
      toast(`Imported ${res.imported} listing(s)`, "ok");
      loadListings();
    } catch (e) { toast(e.message, "error"); }
  });

  [...sliderIds, ...advSliderIds, ...safetySliderIds].forEach((id) => {
    const el = $("#" + id);
    if (el) el.addEventListener("input", () => updateOutput(id));
  });

  $("#save-settings")?.addEventListener("click", saveCalibration);
  $$(".save-calibration").forEach((btn) => btn.addEventListener("click", saveCalibration));
  $("#save-simple-calibration")?.addEventListener("click", saveSimpleCalibration);
  $("#simple_rr_level")?.addEventListener("input", (e) => updateSimplePreview(parseInt(e.target.value, 10)));
  $("#save-safety-rails")?.addEventListener("click", saveSafetyRails);
  $("#symbols-select-all")?.addEventListener("click", () => setAllSymbolToggles(true));
  $("#symbols-deselect-all")?.addEventListener("click", () => setAllSymbolToggles(false));
  $("#save-symbols")?.addEventListener("click", saveSymbols);
  $("#cal-mode-simple")?.addEventListener("click", () => {
    setCalibrationMode("simple");
    syncSimpleSliderFromSettings(state.settings);
  });
  $("#cal-mode-advanced")?.addEventListener("click", () => setCalibrationMode("advanced"));

  $("#preset-save")?.addEventListener("click", async () => {
    const name = $("#preset-name")?.value?.trim();
    if (!name) { toast("Enter a preset name", "error"); return; }
    try {
      await api("/presets", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
      toast(`Preset "${name}" saved`, "ok");
      loadPresets();
    } catch (e) { toast("Preset save failed: " + e.message, "error"); }
  });

  $("#preset-load")?.addEventListener("click", async () => {
    const name = $("#preset-select")?.value;
    if (!name) return;
    try {
      await api("/presets/load", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
      localStorage.removeItem(SIMPLE_RR_LEVEL_KEY);
      toast(`Loaded preset "${name}"`, "ok");
      loadSettings();
    } catch (e) { toast("Preset load failed: " + e.message, "error"); }
  });

  const saveAdvBtn = $("#save-advanced");
  if (saveAdvBtn) saveAdvBtn.addEventListener("click", saveAdvancedSettings);

  $("#apply-scalping-preset")?.addEventListener("click", async () => {
    const st = $("#scalping-preset-status");
    try {
      const s = await api("/settings/scalping-preset", { method: "POST" });
      _settingsLoadGen += 1;
      applySettingsToForm(s);
      if ($("#strategy-select")) $("#strategy-select").value = "scalping";
      toast("Scalping preset applied — set strategy to Scalping and start engine", "ok");
      if (st) {
        st.textContent = "Preset applied ✓";
        setTimeout(() => { st.textContent = ""; }, 3000);
      }
      refreshAll();
    } catch (e) {
      toast("Scalping preset failed: " + e.message, "error");
    }
  });

  $("#apply-hold-preset")?.addEventListener("click", async () => {
    const st = $("#hold-preset-status");
    try {
      const s = await api("/settings/hold-preset", { method: "POST" });
      _settingsLoadGen += 1;
      applySettingsToForm(s);
      if ($("#strategy-select")) $("#strategy-select").value = "long_term_hold";
      toast("Long-term hold preset applied — spot mode, daily research", "ok");
      if (st) {
        st.textContent = "Preset applied ✓";
        setTimeout(() => { st.textContent = ""; }, 3000);
      }
      refreshAll();
    } catch (e) {
      toast("Hold preset failed: " + e.message, "error");
    }
  });

  // ---------- Daily Pick (long-term hold research) ----------
  let pickPortfolioChart, pickReturnChart, pickCurveChart;
  let pickState = null;

  const PICK_CURVE_DAYS = [30, 60, 90, 120, 150, 180, 210, 270, 365, 450, 545, 730];
  const PICK_MAX_RETURNS = 400;

  function normalizePickReturns(rets) {
    if (!rets) return [];
    if (Array.isArray(rets)) {
      return rets
        .slice(-PICK_MAX_RETURNS)
        .map((x) => Number(x))
        .filter((x) => Number.isFinite(x));
    }
    return [];
  }

  // ---------- Historical hold backtest (shared crypto + PSX) ----------
  const HIST_WINDOW_DAYS = { "1m": 30, "3m": 90, "6m": 180, "1y": 365 };
  const HIST_WINDOW_LABEL = {
    "1m": "1 month", "3m": "3 months", "6m": "6 months", "1y": "1 year", "all": "max history",
  };
  let pickHistChart = null, psxHistChart = null;

  function histWindowLabel(key) { return HIST_WINDOW_LABEL[key] || key; }

  function histPointLabel(t) {
    const ms = Date.parse(t);
    if (isFinite(ms)) return new Date(ms).toLocaleDateString(undefined, { month: "short", day: "numeric" });
    return String(t);
  }

  function histSlicePoints(points, key) {
    if (!points || !points.length) return [];
    if (key === "all") return points.slice();
    const days = HIST_WINDOW_DAYS[key] || 365;
    const endMs = Date.parse(points[points.length - 1].t);
    if (!isFinite(endMs)) return points.slice();
    const startMs = endMs - days * 86400000;
    const sliced = points.filter((p) => Date.parse(p.t) >= startMs);
    return sliced.length >= 2 ? sliced : points.slice();
  }

  function histResolveWindow(hist) {
    const sel = hist._sel;
    if (sel && hist.windows[sel]) return sel;
    if (hist.primary && hist.windows[hist.primary]) return hist.primary;
    return Object.keys(hist.windows)[0];
  }

  function histStatTiles(w, moneyFmt) {
    const rc = (v) => (v >= 0 ? "pos" : "neg");
    const sMoney = (v) => (v >= 0 ? "+" : "-") + moneyFmt(Math.abs(v));
    return `
      <div class="card stat"><div class="stat-label">Total return</div><div class="stat-value ${rc(w.total_return_pct)}">${signedPct(w.total_return_pct)}</div></div>
      <div class="card stat"><div class="stat-label">Final value</div><div class="stat-value">${moneyFmt(w.final_value)}</div></div>
      <div class="card stat"><div class="stat-label">Profit / loss</div><div class="stat-value ${rc(w.profit)}">${sMoney(w.profit)}</div></div>
      <div class="card stat"><div class="stat-label">CAGR</div><div class="stat-value ${rc(w.cagr_pct)}">${signedPct(w.cagr_pct)}</div></div>
      <div class="card stat"><div class="stat-label">Max drawdown</div><div class="stat-value neg">${w.max_drawdown_pct.toFixed(2)}%</div></div>
      <div class="card stat"><div class="stat-label">Sharpe</div><div class="stat-value">${w.sharpe.toFixed(2)}</div></div>`;
  }

  function histAnalyticsHtml(hist, w, moneyFmt) {
    const trailing = ["1m", "3m", "6m", "1y"]
      .filter((k) => hist.windows[k])
      .map((k) => {
        const r = hist.windows[k].total_return_pct;
        return `<div class="pick-prob-row"><span>${k.toUpperCase()}</span><b class="${r >= 0 ? "pos" : "neg"}">${signedPct(r)}</b></div>`;
      }).join("");
    return `
      <div class="pick-prob-card"><h3>Risk</h3>
        <div class="pick-prob-row"><span>Annualized volatility</span><b>${w.volatility_pct}%</b></div>
        <div class="pick-prob-row"><span>Sharpe ratio</span><b>${w.sharpe}</b></div>
        <div class="pick-prob-row"><span>Sortino ratio</span><b>${w.sortino}</b></div>
        <div class="pick-prob-row"><span>Calmar ratio</span><b>${w.calmar}</b></div>
        <div class="pick-prob-row"><span>Max drawdown</span><b class="neg">${w.max_drawdown_pct}%</b></div>
      </div>
      <div class="pick-prob-card"><h3>Return profile</h3>
        <div class="pick-prob-row"><span>CAGR</span><b class="${w.cagr_pct >= 0 ? "pos" : "neg"}">${signedPct(w.cagr_pct)}</b></div>
        <div class="pick-prob-row"><span>Positive days</span><b>${w.positive_days_pct}%</b></div>
        <div class="pick-prob-row"><span>Best day</span><b class="pos">${signedPct(w.best_day_pct)}</b></div>
        <div class="pick-prob-row"><span>Worst day</span><b class="neg">${signedPct(w.worst_day_pct)}</b></div>
        <div class="pick-prob-row"><span>Avg day</span><b class="${w.avg_daily_pct >= 0 ? "pos" : "neg"}">${signedPct(w.avg_daily_pct)}</b></div>
      </div>
      <div class="pick-prob-card"><h3>52-week levels</h3>
        <div class="pick-prob-row"><span>52w high</span><b>${moneyFmt(hist.period_high)}</b></div>
        <div class="pick-prob-row"><span>52w low</span><b>${moneyFmt(hist.period_low)}</b></div>
        <div class="pick-prob-row"><span>From high</span><b class="${hist.drawdown_from_high_pct >= 0 ? "pos" : "neg"}">${signedPct(hist.drawdown_from_high_pct)}</b></div>
      </div>
      <div class="pick-prob-card"><h3>Trailing returns</h3>
        ${trailing || '<div class="muted">n/a</div>'}
      </div>`;
  }

  function makeHistChart(canvasId, existing, labels, values, unitPrefix) {
    const ctx = document.getElementById(canvasId)?.getContext("2d");
    if (!ctx) return existing;
    if (!existing) {
      existing = new Chart(ctx, {
        type: "line",
        data: { labels: [], datasets: [] },
        options: {
          responsive: true, maintainAspectRatio: false,
          interaction: { mode: "index", intersect: false },
          plugins: { legend: { display: false } },
          scales: {
            x: { ticks: { maxTicksLimit: 8 } },
            y: { ticks: { callback: (v) => unitPrefix + Number(v).toLocaleString() } },
          },
        },
      });
    }
    const up = values.length && values[values.length - 1] >= values[0];
    existing.data.labels = labels;
    existing.data.datasets = [{
      label: "Hold value",
      data: values,
      borderColor: up ? "rgba(34,197,94,0.95)" : "rgba(239,68,68,0.95)",
      backgroundColor: up ? "rgba(34,197,94,0.12)" : "rgba(239,68,68,0.12)",
      fill: true, tension: 0.2, pointRadius: 0,
    }];
    existing.update("none");
    return existing;
  }

  function renderPickHistory(pick) {
    const hist = pick && pick.history;
    const card = $("#pick-backtest-card");
    const anaCard = $("#pick-analytics-card");
    if (!hist || !hist.windows || !Object.keys(hist.windows).length) {
      card && card.classList.add("hidden");
      anaCard && anaCard.classList.add("hidden");
      return;
    }
    card && card.classList.remove("hidden");
    anaCard && anaCard.classList.remove("hidden");
    hist._sel = $("#pick-hist-window")?.value || hist.primary || "1y";
    const key = histResolveWindow(hist);
    const w = hist.windows[key];
    const ctrl = getPickControls();
    const base = hist.base_investment || 0;
    const ratio = base > 0 ? ctrl.investment / base : 1;
    const wScaled = { ...w, final_value: w.final_value * ratio, profit: w.profit * ratio };
    const stats = $("#pick-hist-stats");
    if (stats) stats.innerHTML = histStatTiles(wScaled, fmtMoney);
    const pts = histSlicePoints(hist.points, key);
    const b = pts.length ? pts[0].price : 0;
    const labels = pts.map((p) => histPointLabel(p.t));
    const values = pts.map((p) => (b > 0 ? ctrl.investment * p.price / b : 0));
    pickHistChart = makeHistChart("pickHistChart", pickHistChart, labels, values, "$");
    const ana = $("#pick-analytics");
    if (ana) ana.innerHTML = histAnalyticsHtml(hist, w, fmtMoney);
    const aw = $("#pick-analytics-window");
    if (aw) aw.textContent = "over " + histWindowLabel(key);
  }

  function renderPsxHistory(pick) {
    const hist = pick && pick.history;
    const card = $("#psx-backtest-card");
    const anaCard = $("#psx-analytics-card");
    if (!hist || !hist.windows || !Object.keys(hist.windows).length) {
      card && card.classList.add("hidden");
      anaCard && anaCard.classList.add("hidden");
      return;
    }
    card && card.classList.remove("hidden");
    anaCard && anaCard.classList.remove("hidden");
    hist._sel = $("#psx-hist-window")?.value || hist.primary || "1y";
    const key = histResolveWindow(hist);
    const w = hist.windows[key];
    const ctrl = psxGetControls();
    const base = hist.base_investment || 0;
    const ratio = base > 0 ? ctrl.investment / base : 1;
    const wScaled = { ...w, final_value: w.final_value * ratio, profit: w.profit * ratio };
    const stats = $("#psx-hist-stats");
    if (stats) stats.innerHTML = histStatTiles(wScaled, fmtPkr);
    const pts = histSlicePoints(hist.points, key);
    const b = pts.length ? pts[0].price : 0;
    const labels = pts.map((p) => histPointLabel(p.t));
    const values = pts.map((p) => (b > 0 ? ctrl.investment * p.price / b : 0));
    psxHistChart = makeHistChart("psxHistChart", psxHistChart, labels, values, "Rs ");
    const ana = $("#psx-analytics");
    if (ana) ana.innerHTML = histAnalyticsHtml(hist, w, fmtPkr);
    const aw = $("#psx-analytics-window");
    if (aw) aw.textContent = "over " + histWindowLabel(key);
  }

  function pickHorizonLabel(days) {
    days = Math.max(1, Math.round(days));
    if (days % 30 === 0 && days >= 30) {
      const m = days / 30;
      return m + " month" + (m === 1 ? "" : "s");
    }
    return days + " days";
  }

  function pickLeverageFromMode(mode) {
    if (mode === "leveraged_2x") return 2;
    if (mode === "leveraged_3x") return 3;
    return 1;
  }

  function pickSimSeed(score, days, leverage) {
    return Math.floor(score * 17 + days + leverage * 1000) % 2147483647;
  }

  // Seeded RNG (mulberry32) — mirrors backend default_rng seed for client-side live updates.
  function pickRng(seed) {
    let t = seed >>> 0;
    return () => {
      t += 0x6D2B79F5;
      let r = Math.imul(t ^ (t >>> 15), 1 | t);
      r ^= r + Math.imul(r ^ (r >>> 7), 61 | r);
      return ((r ^ (r >>> 14)) >>> 0) / 4294967296;
    };
  }

  function simulatePickHorizon(rets, investment, horizonDays, score, leverage, nSims) {
    investment = Math.max(0, Number(investment) || 0);
    horizonDays = Math.max(1, Math.min(730, Math.round(horizonDays)));
    leverage = Math.max(1, Math.min(10, Number(leverage) || 1));
    const clean = normalizePickReturns(rets);
    if (clean.length < 40 || investment <= 0) return null;

    const sims = Math.max(50, Math.min(350, nSims || 250));
    const rand = pickRng(pickSimSeed(score, horizonDays, leverage));
    const tilt = (score - 50) / 5000;
    const finals = new Array(sims);
    const retPct = new Array(sims);

    for (let s = 0; s < sims; s++) {
      let g = 1;
      for (let d = 0; d < horizonDays; d++) {
        const idx = Math.floor(rand() * clean.length);
        let day = clean[idx] + tilt;
        if (leverage > 1) day *= leverage;
        g *= 1 + day;
        if (leverage > 1 && g <= 0) { g = 0; break; }
      }
      finals[s] = investment * g;
      retPct[s] = (g - 1) * 100;
    }

    finals.sort((a, b) => a - b);
    retPct.sort((a, b) => a - b);
    const pct = (arr, p) => arr[Math.min(arr.length - 1, Math.floor((p / 100) * arr.length))];

    return {
      days: horizonDays,
      label: pickHorizonLabel(horizonDays),
      leverage,
      prob_positive_pct: retPct.filter((r) => r > 0).length / retPct.length * 100,
      prob_gain_20_pct: retPct.filter((r) => r >= 20).length / retPct.length * 100,
      prob_gain_50_pct: retPct.filter((r) => r >= 50).length / retPct.length * 100,
      prob_loss_20_pct: retPct.filter((r) => r <= -20).length / retPct.length * 100,
      portfolio_usd: {
        p10: pct(finals, 10), p25: pct(finals, 25), p50: pct(finals, 50),
        p75: pct(finals, 75), p90: pct(finals, 90),
      },
      return_pct: {
        p10: pct(retPct, 10), p25: pct(retPct, 25), p50: pct(retPct, 50),
        p75: pct(retPct, 75), p90: pct(retPct, 90),
      },
    };
  }

  function simulatePickCurve(rets, investment, score, leverage) {
    const pts = [];
    for (const days of PICK_CURVE_DAYS) {
      const sim = simulatePickHorizon(rets, investment, days, score, leverage, 120);
      if (!sim) continue;
      pts.push({
        days,
        label: sim.label,
        median_usd: sim.portfolio_usd.p50,
        median_return_pct: sim.return_pct.p50,
      });
    }
    return pts;
  }

  function getPickControls() {
    const alloc = pickState?.pick?.allocation || {};
    const equity = alloc.equity || pickState?.equity || 0;
    const maxPct = alloc.max_position_pct || 85;
    const pct = parseFloat($("#pick-invest-pct")?.value || "50");
    const days = parseInt($("#pick-horizon-days")?.value || "180", 10);
    const mode = $("#pick-projection-mode")?.value || "spot";
    const investment = equity * pct / 100;
    return { equity, maxPct, pct, days, mode, leverage: pickLeverageFromMode(mode), investment };
  }

  function scaleHorizonsForInvestment(horizons, baseInvestment, newInvestment) {
    if (!horizons?.length || !baseInvestment || baseInvestment <= 0) return horizons || [];
    const ratio = newInvestment / baseInvestment;
    return horizons.map((h) => {
      const pu = h.portfolio_usd;
      if (!pu) return h;
      const scaled = {};
      for (const [k, v] of Object.entries(pu)) {
        scaled[k] = v != null ? Math.round(v * ratio * 100) / 100 : null;
      }
      return { ...h, portfolio_usd: scaled };
    });
  }

  function updatePickInvestmentDisplay() {
    const ctrl = getPickControls();
    const iOut = $("#pick-invest-out");
    if (iOut) iOut.textContent = fmtMoney(ctrl.investment) + " (" + ctrl.pct.toFixed(1) + "%)";
    const allocEl = $("#pick-alloc");
    if (allocEl && pickState?.pick?.allocation) {
      allocEl.textContent = `${fmtMoney(ctrl.investment)} (${ctrl.pct.toFixed(1)}% of ${fmtMoney(ctrl.equity)})`;
    }
  }

  function updatePickLiveProjection() {
    updatePickInvestmentDisplay();
    const rets = normalizePickReturns(pickState?.pick?.daily_returns);
    if (!rets.length) return;
    const pick = pickState.pick;
    const ctrl = getPickControls();
    const sim = simulatePickHorizon(
      rets, ctrl.investment, ctrl.days,
      pick.composite_score || 50, ctrl.leverage, 280,
    );
    if (!sim) return;

    const hOut = $("#pick-horizon-out");
    if (hOut) hOut.textContent = sim.label;
    const allocEl = $("#pick-alloc");
    if (allocEl && pick.allocation) {
      allocEl.textContent = `${fmtMoney(ctrl.investment)} (${ctrl.pct.toFixed(1)}% of ${fmtMoney(pick.allocation.equity)})`;
    }

    $("#pick-live-ret").textContent = signedPct(sim.return_pct.p50);
    $("#pick-live-port").textContent = fmtMoney(sim.portfolio_usd.p50);
    $("#pick-live-prob").textContent = sim.prob_positive_pct.toFixed(1) + "%";
    $("#pick-live-gain20").textContent = sim.prob_gain_20_pct.toFixed(1) + "%";

    if (pickReturnChart) {
      pickReturnChart.data.labels = ["P10", "P25", "P50", "P75", "P90"];
      pickReturnChart.data.datasets = [{
        label: sim.label + " return %",
        data: [sim.return_pct.p10, sim.return_pct.p25, sim.return_pct.p50, sim.return_pct.p75, sim.return_pct.p90],
        backgroundColor: ["rgba(239,68,68,0.55)", "rgba(245,158,11,0.55)", "rgba(34,197,94,0.75)", "rgba(59,130,246,0.55)", "rgba(59,130,246,0.75)"],
      }];
      pickReturnChart.update("none");
    }

    rebuildPickCurveMarker();
    pickState.liveSim = sim;
    pickState.controls = ctrl;
  }

  function rebuildPickCurve() {
    const rets = normalizePickReturns(pickState?.pick?.daily_returns);
    if (!rets.length) return;
    const pick = pickState.pick;
    const ctrl = getPickControls();
    pickState.curvePoints = simulatePickCurve(
      rets, ctrl.investment, pick.composite_score || 50, ctrl.leverage,
    );
    initPickCharts();
    if (!pickCurveChart || !pickState.curvePoints.length) return;
    pickCurveChart.data.labels = pickState.curvePoints.map((p) => p.label);
    pickCurveChart.data.datasets = [
      {
        label: "Median portfolio",
        data: pickState.curvePoints.map((p) => p.median_usd),
        borderColor: "rgba(34,197,94,0.9)",
        backgroundColor: "rgba(34,197,94,0.12)",
        fill: true,
        tension: 0.25,
        pointRadius: 0,
      },
      {
        label: "Selected horizon",
        data: pickState.curvePoints.map((p) => (p.days === ctrl.days ? p.median_usd : null)),
        pointRadius: 6,
        pointBackgroundColor: "#f59e0b",
        showLine: false,
      },
    ];
    pickCurveChart.update("none");
    updatePickLiveProjection();
  }

  function recLabel(rec) {
    return (rec || "").replace(/_/g, " ");
  }

  function initPickCharts() {
    const pctx = $("#pickPortfolioChart")?.getContext("2d");
    const rctx = $("#pickReturnChart")?.getContext("2d");
    const cctx = $("#pickCurveChart")?.getContext("2d");
    const baseOpts = {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: true, labels: { boxWidth: 12, font: { size: 11 } } } },
      scales: { x: { ticks: { maxTicksLimit: 8 } } },
    };
    if (!pickPortfolioChart && pctx) {
      pickPortfolioChart = new Chart(pctx, {
        type: "bar",
        data: { labels: [], datasets: [] },
        options: { ...baseOpts, scales: { ...baseOpts.scales, y: { ticks: { callback: (v) => "$" + v.toLocaleString() } } } },
      });
    }
    if (!pickReturnChart && rctx) {
      pickReturnChart = new Chart(rctx, {
        type: "bar",
        data: { labels: [], datasets: [] },
        options: { ...baseOpts, scales: { ...baseOpts.scales, y: { ticks: { callback: (v) => v + "%" } } } },
      });
    }
    if (!pickCurveChart && cctx) {
      pickCurveChart = new Chart(cctx, {
        type: "line",
        data: { labels: [], datasets: [] },
        options: {
          ...baseOpts,
          interaction: { mode: "index", intersect: false },
          scales: {
            x: { ticks: { maxTicksLimit: 10 } },
            y: { ticks: { callback: (v) => "$" + Number(v).toLocaleString() } },
          },
          onClick: (evt, elements) => {
            if (!elements.length || !pickState?.curvePoints) return;
            const idx = elements[0].index;
            const pt = pickState.curvePoints[idx];
            if (!pt) return;
            const slider = $("#pick-horizon-days");
            if (slider) {
              slider.value = String(pt.days);
              updatePickLiveProjection();
              rebuildPickCurveMarker();
            }
          },
        },
      });
    }
  }

  function rebuildPickCurveMarker() {
    if (!pickCurveChart || !pickState?.curvePoints) return;
    const ctrl = getPickControls();
    pickCurveChart.data.datasets[1] = {
      label: "Selected horizon",
      data: pickState.curvePoints.map((p) => (p.days === ctrl.days ? p.median_usd : null)),
      pointRadius: 6,
      pointBackgroundColor: "#f59e0b",
      showLine: false,
    };
    pickCurveChart.update("none");
  }

  function renderPickCharts(pick) {
    initPickCharts();
    const mode = $("#pick-projection-mode")?.value || "spot";
    const baseInv = pick.allocation?.suggested_amount || pick.allocation?.suggested_usd || 0;
    const ctrl = getPickControls();
    const raw = (pick.projections && pick.projections[mode]) || pick.horizons || [];
    const horizons = scaleHorizonsForInvestment(raw, baseInv, ctrl.investment);
    const labels = horizons.map((h) => h.label);
    if (pickPortfolioChart) {
      pickPortfolioChart.data.labels = labels;
      pickPortfolioChart.data.datasets = [
        { label: "P10", data: horizons.map((h) => h.portfolio_usd?.p10), backgroundColor: "rgba(239,68,68,0.55)" },
        { label: "P50 (median)", data: horizons.map((h) => h.portfolio_usd?.p50), backgroundColor: "rgba(34,197,94,0.75)" },
        { label: "P90", data: horizons.map((h) => h.portfolio_usd?.p90), backgroundColor: "rgba(59,130,246,0.55)" },
      ];
      pickPortfolioChart.update();
    }
  }

  function renderPickProbGrid(pick) {
    const grid = $("#pick-prob-grid");
    if (!grid) return;
    const mode = $("#pick-projection-mode")?.value || "spot";
    const baseInv = pick.allocation?.suggested_amount || pick.allocation?.suggested_usd || 0;
    const ctrl = getPickControls();
    const raw = (pick.projections && pick.projections[mode]) || pick.horizons || [];
    const horizons = scaleHorizonsForInvestment(raw, baseInv, ctrl.investment);
    const modeLabel = mode === "spot" ? "Spot" : mode.replace("leveraged_", "") + " leverage";
    grid.innerHTML = horizons.map((h) => `
      <div class="pick-prob-card">
        <h3>${h.label} <small class="muted">(${modeLabel})</small></h3>
        <div class="pick-prob-row"><span>Chance of profit</span><b>${h.prob_positive_pct ?? "—"}%</b></div>
        <div class="pick-prob-row"><span>Chance ≥ +20%</span><b>${h.prob_gain_20_pct ?? "—"}%</b></div>
        <div class="pick-prob-row"><span>Chance ≥ +50%</span><b>${h.prob_gain_50_pct ?? "—"}%</b></div>
        <div class="pick-prob-row"><span>Chance ≤ −20%</span><b class="neg">${h.prob_loss_20_pct ?? "—"}%</b></div>
        <div class="pick-prob-row"><span>Median portfolio</span><b>${h.portfolio_usd?.p50 != null ? fmtMoney(h.portfolio_usd.p50) : "—"}</b></div>
      </div>
    `).join("");
  }

  function renderPickFactors(factors) {
    const el = $("#pick-factors");
    if (!el) return;
    el.innerHTML = (factors || []).map((f) => `
      <div class="pick-factor">
        <div class="pick-factor-head"><span>${f.name}</span><b>${f.score?.toFixed?.(1) ?? f.score}</b></div>
        <div class="pick-factor-bar"><div style="width:${Math.min(100, f.score || 0)}%"></div></div>
        <div class="muted">${escapeHtml(f.detail || "")}</div>
      </div>
    `).join("");
  }

  function pickToRunnerSummary(pick) {
    const alloc = pick.allocation || {};
    return {
      symbol: pick.symbol,
      composite_score: pick.composite_score,
      recommendation: pick.recommendation,
      price: pick.price,
      regime: pick.regime,
      factors: pick.factors,
      confidence: pick.confidence,
      suggested_amount: alloc.suggested_amount ?? alloc.suggested_usd,
      suggested_usd: alloc.suggested_usd ?? alloc.suggested_amount,
      suggested_pct: alloc.suggested_pct,
      fundamentals: pick.fundamentals,
      overall_score: pick.overall_score,
      overall_recommendation: pick.overall_recommendation,
      fundamentals_available: pick.fundamentals_available,
    };
  }

  function renderPickDetail(pick) {
    const alloc = pick.allocation || {};
    $("#pick-hero")?.classList.remove("hidden");
    $("#pick-controls")?.classList.remove("hidden");
    $("#pick-invest-demo-btn")?.classList.remove("hidden");
    $("#pick-invest-live-btn")?.classList.remove("hidden");

    const investSlider = $("#pick-invest-pct");
    if (investSlider && alloc.suggested_pct != null) {
      investSlider.max = String(alloc.max_position_pct || 85);
      investSlider.value = String(alloc.suggested_pct);
    }
    const tf = pick.timeframe || {};
    const defaultDays = Math.round(((tf.months_min || 6) + (tf.months_max || 12)) / 2 * 30);
    const horizonSlider = $("#pick-horizon-days");
    if (horizonSlider) horizonSlider.value = String(Math.min(730, Math.max(30, defaultDays)));

    $("#pick-symbol").textContent = pick.symbol || "—";
    $("#pick-score").textContent = pick.composite_score != null ? pick.composite_score.toFixed(1) : "—";
    const recEl = $("#pick-rec");
    if (recEl) {
      recEl.textContent = recLabel(pick.recommendation);
      recEl.className = "pick-rec-pill " + (pick.recommendation || "").replace(/_/g, "-");
    }
    $("#pick-price").textContent = pick.price != null ? fmtMoney(pick.price) : "—";
    $("#pick-alloc").textContent = alloc.suggested_usd != null
      ? `${fmtMoney(alloc.suggested_usd)} (${alloc.suggested_pct}% of ${fmtMoney(alloc.equity)})`
      : "—";
    $("#pick-timeframe").textContent = pick.timeframe?.label || "—";
    $("#pick-confidence").textContent = pick.confidence || "—";
    const h6 = (pick.horizons || []).find((h) => h.label === "6 months");
    const h12 = (pick.horizons || []).find((h) => h.label === "12 months");
    $("#pick-prob-up").textContent = h6?.prob_positive_pct != null ? h6.prob_positive_pct + "%" : "—";
    $("#pick-med-ret").textContent = h12?.return_pct?.p50 != null
      ? signedPct(h12.return_pct.p50)
      : "—";
    renderPickCharts(pick);
    renderPickProbGrid(pick);
    renderPickFactors(pick.factors);
    requestAnimationFrame(() => {
      try {
        updatePickInvestmentDisplay();
        rebuildPickCurve();
        renderPickHistory(pick);
      } catch (e) { console.warn("Pick curve:", e); }
    });
  }

  function renderPickRunners(runners, scan) {
    const tbody = $("#pick-runners-table tbody");
    if (!tbody) return;
    if (!runners?.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="empty">No runners-up</td></tr>`;
      return;
    }
    tbody.innerHTML = runners.map((r, i) => `
      <tr class="row-click pick-runner-row" data-symbol="${escapeHtml(r.symbol)}" title="View full outlook for ${escapeHtml(r.symbol)}">
        <td>${i + 2}</td>
        <td><b>${escapeHtml(r.symbol)}</b></td>
        <td>${r.composite_score?.toFixed?.(1) ?? r.composite_score}</td>
        <td>${r.regime || "—"}</td>
        <td>${fmtMoney(r.suggested_usd)} <small class="muted">(${r.suggested_pct}%)</small></td>
        <td>${recLabel(r.recommendation)}</td>
      </tr>
    `).join("");
    const meta = $("#pick-scan-meta");
    if (meta && scan) meta.textContent = `${scan.symbols_scored}/${scan.symbols_requested} scored · click a row for details`;
  }

  async function selectCryptoPickRunner(runner) {
    if (!pickState?.pick || runner.symbol === pickState.pick.symbol) return;
    const status = $("#pick-status");
    if (status) status.textContent = `Loading ${runner.symbol}…`;
    try {
      const res = await api(`/research/daily-pick/outlook?symbol=${encodeURIComponent(runner.symbol)}`);
      if (!res.ok) throw new Error(res.error || "Outlook failed");
      const prev = pickState.pick;
      const runners = (pickState.runners_up || []).filter((r) => r.symbol !== runner.symbol);
      if (prev) runners.push(pickToRunnerSummary(prev));
      runners.sort((a, b) => (b.composite_score || 0) - (a.composite_score || 0));
      pickState.pick = res.pick;
      pickState.runners_up = runners;
      renderPickDetail(res.pick);
      renderPickRunners(pickState.runners_up, pickState.scan);
      $("#pick-hero")?.scrollIntoView({ behavior: "smooth", block: "start" });
      if (status) status.textContent = `Viewing ${runner.symbol}`;
    } catch (e) {
      if (status) status.textContent = "";
      toast("Could not load outlook: " + e.message, "error");
    }
  }

  function bindPickRunnersTable() {
    const tbody = $("#pick-runners-table tbody");
    if (!tbody || tbody.dataset.bound) return;
    tbody.dataset.bound = "1";
    tbody.addEventListener("click", (e) => {
      const row = e.target.closest("tr.pick-runner-row");
      if (!row) return;
      const runner = (pickState?.runners_up || []).find((r) => r.symbol === row.dataset.symbol);
      if (runner) selectCryptoPickRunner(runner);
    });
  }
  bindPickRunnersTable();

  function renderDailyPick(data) {
    if (!data?.ok) {
      toast(data?.error || "Daily pick scan failed", "error");
      return;
    }
    pickState = { ...data };
    $("#pick-generated").textContent = data.generated_at
      ? "Updated " + dateTimeOf(data.generated_at)
      : "";
    $("#pick-disclaimer").textContent = data.disclaimer || "";
    renderPickDetail(data.pick || {});
    renderPickRunners(data.runners_up, data.scan);
  }

  async function investDailyPick(tradeMode) {
    if (!pickState?.pick?.symbol) {
      toast("Run a scan first", "error");
      return;
    }
    const pick = pickState.pick;
    const ctrl = getPickControls();
    const marketType = ctrl.leverage > 1 ? "futures" : "spot";
    const modeLabel = tradeMode === "live" ? "LIVE" : "DEMO";
    const msg = `${modeLabel}: invest ${fmtMoney(ctrl.investment)} in ${pick.symbol} (${marketType}${ctrl.leverage > 1 ? ", " + ctrl.leverage + "x" : ""})?`;
    if (tradeMode === "live" && !confirm(msg + "\n\nReal money will be used.")) return;
    if (tradeMode === "demo" && !confirm(msg)) return;

    try {
      const res = await api("/research/daily-pick/invest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          symbol: pick.symbol,
          amount_usd: ctrl.investment,
          score: pick.composite_score,
          mode: tradeMode,
          market_type: marketType,
          leverage: ctrl.leverage,
        }),
      });
      toast(`${modeLabel}: ${res.action} ${pick.symbol} @ ${fmtMoney(res.amount_usd)}`, "success");
      refreshAll();
    } catch (e) {
      toast("Invest failed: " + e.message, "error");
    }
  }

  async function loadDailyPick(force) {
    const status = $("#pick-status");
    if (status) status.textContent = "Scanning KuCoin universe…";
    try {
      const url = "/research/daily-pick?limit=120" + (force ? "&refresh=true" : "");
      const data = await api(url);
      renderDailyPick(data);
      if (status) status.textContent = "Scan complete";
    } catch (e) {
      if (status) status.textContent = "";
      toast("Daily pick: " + e.message, "error");
    }
  }

  $("#pick-refresh-btn")?.addEventListener("click", () => loadDailyPick(true));
  $("#pick-invest-demo-btn")?.addEventListener("click", () => investDailyPick("demo"));
  $("#pick-invest-live-btn")?.addEventListener("click", () => investDailyPick("live"));

  let pickLiveTimer = null;
  function schedulePickLiveUpdate() {
    updatePickInvestmentDisplay();
    if (pickLiveTimer) clearTimeout(pickLiveTimer);
    pickLiveTimer = setTimeout(() => {
      rebuildPickCurve();
      if (pickState?.pick) {
        renderPickCharts(pickState.pick);
        renderPickProbGrid(pickState.pick);
        renderPickHistory(pickState.pick);
      }
    }, 40);
  }
  $("#pick-horizon-days")?.addEventListener("input", () => {
    updatePickLiveProjection();
    rebuildPickCurveMarker();
  });
  $("#pick-invest-pct")?.addEventListener("input", schedulePickLiveUpdate);
  $("#pick-projection-mode")?.addEventListener("change", schedulePickLiveUpdate);
  $("#pick-hist-window")?.addEventListener("change", () => {
    if (pickState?.pick) renderPickHistory(pickState.pick);
  });

  // ---------- PSX Pick (Pakistan Stock Exchange) ----------
  let psxPickState = null;
  let psxPortfolioChart, psxReturnChart, psxCurveChart;

  function psxGetControls() {
    const alloc = psxPickState?.pick?.allocation || {};
    const equity = alloc.equity || psxPickState?.equity || 0;
    const maxPct = alloc.max_position_pct || 85;
    const pct = parseFloat($("#psx-invest-pct")?.value || "50");
    const days = parseInt($("#psx-horizon-days")?.value || "180", 10);
    const investment = equity * pct / 100;
    return { equity, maxPct, pct, days, leverage: 1, investment };
  }

  function initPsxCharts() {
    const baseOpts = {
      responsive: true, maintainAspectRatio: false,
      plugins: { legend: { display: true, labels: { boxWidth: 12, font: { size: 11 } } } },
      scales: { x: { ticks: { maxTicksLimit: 8 } } },
    };
    const pctx = $("#psxPortfolioChart")?.getContext("2d");
    const rctx = $("#psxReturnChart")?.getContext("2d");
    const cctx = $("#psxCurveChart")?.getContext("2d");
    if (!psxPortfolioChart && pctx) {
      psxPortfolioChart = new Chart(pctx, {
        type: "bar", data: { labels: [], datasets: [] },
        options: { ...baseOpts, scales: { ...baseOpts.scales, y: { ticks: { callback: (v) => "Rs " + Number(v).toLocaleString() } } } },
      });
    }
    if (!psxReturnChart && rctx) {
      psxReturnChart = new Chart(rctx, {
        type: "bar", data: { labels: [], datasets: [] },
        options: { ...baseOpts, scales: { ...baseOpts.scales, y: { ticks: { callback: (v) => v + "%" } } } },
      });
    }
    if (!psxCurveChart && cctx) {
      psxCurveChart = new Chart(cctx, {
        type: "line", data: { labels: [], datasets: [] },
        options: {
          ...baseOpts,
          interaction: { mode: "index", intersect: false },
          scales: {
            x: { ticks: { maxTicksLimit: 10 } },
            y: { ticks: { callback: (v) => "Rs " + Number(v).toLocaleString() } },
          },
          onClick: (evt, elements) => {
            if (!elements.length || !psxPickState?.curvePoints) return;
            const pt = psxPickState.curvePoints[elements[0].index];
            if (!pt) return;
            const slider = $("#psx-horizon-days");
            if (slider) { slider.value = String(pt.days); updatePsxLiveProjection(); rebuildPsxCurveMarker(); }
          },
        },
      });
    }
  }

  function updatePsxInvestmentDisplay() {
    const ctrl = psxGetControls();
    if ($("#psx-invest-out")) $("#psx-invest-out").textContent = fmtPkr(ctrl.investment) + " (" + ctrl.pct.toFixed(1) + "%)";
    const allocEl = $("#psx-alloc");
    if (allocEl && psxPickState?.pick?.allocation) {
      allocEl.textContent = `${fmtPkr(ctrl.investment)} (${ctrl.pct.toFixed(1)}% of ${fmtPkr(ctrl.equity)})`;
    }
  }

  function updatePsxLiveProjection() {
    updatePsxInvestmentDisplay();
    const rets = normalizePickReturns(psxPickState?.pick?.daily_returns);
    if (!rets.length) return;
    const pick = psxPickState.pick;
    const ctrl = psxGetControls();
    const sim = simulatePickHorizon(rets, ctrl.investment, ctrl.days, pick.composite_score || 50, 1, 280);
    if (!sim) return;
    if ($("#psx-horizon-out")) $("#psx-horizon-out").textContent = sim.label;
    const allocEl = $("#psx-alloc");
    if (allocEl && pick.allocation) {
      allocEl.textContent = `${fmtPkr(ctrl.investment)} (${ctrl.pct.toFixed(1)}% of ${fmtPkr(pick.allocation.equity)})`;
    }
    $("#psx-live-ret").textContent = signedPct(sim.return_pct.p50);
    $("#psx-live-port").textContent = fmtPkr(sim.portfolio_usd.p50);
    $("#psx-live-prob").textContent = sim.prob_positive_pct.toFixed(1) + "%";
    $("#psx-live-gain20").textContent = sim.prob_gain_20_pct.toFixed(1) + "%";
    if (psxReturnChart) {
      psxReturnChart.data.labels = ["P10", "P25", "P50", "P75", "P90"];
      psxReturnChart.data.datasets = [{
        label: sim.label + " return %",
        data: [sim.return_pct.p10, sim.return_pct.p25, sim.return_pct.p50, sim.return_pct.p75, sim.return_pct.p90],
        backgroundColor: ["rgba(239,68,68,0.55)", "rgba(245,158,11,0.55)", "rgba(34,197,94,0.75)", "rgba(59,130,246,0.55)", "rgba(59,130,246,0.75)"],
      }];
      psxReturnChart.update("none");
    }
    rebuildPsxCurveMarker();
  }

  function rebuildPsxCurve() {
    const rets = normalizePickReturns(psxPickState?.pick?.daily_returns);
    if (!rets.length) return;
    const pick = psxPickState.pick;
    const ctrl = psxGetControls();
    psxPickState.curvePoints = simulatePickCurve(rets, ctrl.investment, pick.composite_score || 50, 1);
    initPsxCharts();
    if (!psxCurveChart || !psxPickState.curvePoints.length) return;
    psxCurveChart.data.labels = psxPickState.curvePoints.map((p) => p.label);
    psxCurveChart.data.datasets = [
      { label: "Median portfolio", data: psxPickState.curvePoints.map((p) => p.median_usd), borderColor: "rgba(34,197,94,0.9)", backgroundColor: "rgba(34,197,94,0.12)", fill: true, tension: 0.25, pointRadius: 0 },
      { label: "Selected horizon", data: psxPickState.curvePoints.map((p) => (p.days === ctrl.days ? p.median_usd : null)), pointRadius: 6, pointBackgroundColor: "#f59e0b", showLine: false },
    ];
    psxCurveChart.update("none");
    updatePsxLiveProjection();
  }

  function rebuildPsxCurveMarker() {
    if (!psxCurveChart || !psxPickState?.curvePoints) return;
    const ctrl = psxGetControls();
    psxCurveChart.data.datasets[1] = {
      label: "Selected horizon",
      data: psxPickState.curvePoints.map((p) => (p.days === ctrl.days ? p.median_usd : null)),
      pointRadius: 6, pointBackgroundColor: "#f59e0b", showLine: false,
    };
    psxCurveChart.update("none");
  }

  function renderPsxPickCharts(pick) {
    initPsxCharts();
    const baseInv = pick.allocation?.suggested_amount || pick.allocation?.suggested_usd || 0;
    const ctrl = psxGetControls();
    const horizons = scaleHorizonsForInvestment(pick.horizons || [], baseInv, ctrl.investment);
    if (psxPortfolioChart) {
      psxPortfolioChart.data.labels = horizons.map((h) => h.label);
      psxPortfolioChart.data.datasets = [
        { label: "P10", data: horizons.map((h) => h.portfolio_usd?.p10), backgroundColor: "rgba(239,68,68,0.55)" },
        { label: "P50 (median)", data: horizons.map((h) => h.portfolio_usd?.p50), backgroundColor: "rgba(34,197,94,0.75)" },
        { label: "P90", data: horizons.map((h) => h.portfolio_usd?.p90), backgroundColor: "rgba(59,130,246,0.55)" },
      ];
      psxPortfolioChart.update();
    }
  }

  function renderPsxProbGrid(pick) {
    const grid = $("#psx-prob-grid");
    if (!grid) return;
    const baseInv = pick.allocation?.suggested_amount || pick.allocation?.suggested_usd || 0;
    const ctrl = psxGetControls();
    const horizons = scaleHorizonsForInvestment(pick.horizons || [], baseInv, ctrl.investment);
    grid.innerHTML = horizons.map((h) => `
      <div class="pick-prob-card"><h3>${h.label}</h3>
        <div class="pick-prob-row"><span>Chance of profit</span><b>${h.prob_positive_pct ?? "—"}%</b></div>
        <div class="pick-prob-row"><span>Chance ≥ +20%</span><b>${h.prob_gain_20_pct ?? "—"}%</b></div>
        <div class="pick-prob-row"><span>Median portfolio</span><b>${h.portfolio_usd?.p50 != null ? fmtPkr(h.portfolio_usd.p50) : "—"}</b></div>
      </div>`).join("");
  }

  function renderPsxPickDetail(pick) {
    const alloc = pick.allocation || {};
    $("#psx-hero")?.classList.remove("hidden");
    $("#psx-controls")?.classList.remove("hidden");
    const investSlider = $("#psx-invest-pct");
    if (investSlider && alloc.suggested_pct != null) {
      investSlider.max = String(alloc.max_position_pct || 85);
      investSlider.value = String(alloc.suggested_pct);
    }
    const tf = pick.timeframe || {};
    const defaultDays = Math.round(((tf.months_min || 6) + (tf.months_max || 12)) / 2 * 30);
    const horizonSlider = $("#psx-horizon-days");
    if (horizonSlider) horizonSlider.value = String(Math.min(730, Math.max(30, defaultDays)));
    $("#psx-symbol").textContent = pick.symbol || "—";
    $("#psx-score").textContent = pick.composite_score != null ? pick.composite_score.toFixed(1) : "—";
    const recEl = $("#psx-rec");
    if (recEl) {
      // Headline recommendation reflects the blended (technical + fundamentals) verdict.
      const rec = pick.overall_recommendation || pick.recommendation;
      recEl.textContent = recLabel(rec);
      recEl.className = "pick-rec-pill " + (rec || "").replace(/_/g, "-");
      recEl.title = pick.fundamentals_available
        ? "Blended technical + fundamentals recommendation"
        : "Technical-only recommendation (fundamentals unavailable)";
    }
    $("#psx-price").textContent = pick.price != null ? fmtPkr(pick.price) : "—";
    const amt = alloc.suggested_amount ?? alloc.suggested_usd;
    $("#psx-alloc").textContent = amt != null ? `${fmtPkr(amt)} (${alloc.suggested_pct}% of ${fmtPkr(alloc.equity)})` : "—";
    $("#psx-timeframe").textContent = pick.timeframe?.label || "—";
    $("#psx-confidence").textContent = pick.confidence || "—";
    const h6 = (pick.horizons || []).find((h) => h.label === "6 months");
    const h12 = (pick.horizons || []).find((h) => h.label === "12 months");
    $("#psx-prob-up").textContent = h6?.prob_positive_pct != null ? h6.prob_positive_pct + "%" : "—";
    $("#psx-med-ret").textContent = h12?.return_pct?.p50 != null ? signedPct(h12.return_pct.p50) : "—";
    renderPsxPickCharts(pick);
    renderPsxProbGrid(pick);
    renderPickFactorsInto($("#psx-factors"), pick.factors);
    renderPsxFundamentals(pick);
    requestAnimationFrame(() => {
      try {
        updatePsxInvestmentDisplay();
        rebuildPsxCurve();
        renderPsxHistory(pick);
      } catch (e) { console.warn("PSX curve:", e); }
    });
  }

  function renderPsxRunners(runners, scan) {
    const tbody = $("#psx-runners-table tbody");
    if (!tbody) return;
    if (!runners?.length) {
      tbody.innerHTML = `<tr><td colspan="7" class="empty">No runners-up</td></tr>`;
      return;
    }
    tbody.innerHTML = runners.map((r, i) => {
      const fm = r.fundamentals && r.fundamentals.metrics;
      const valuation = r.fundamentals
        ? `<span class="fund-tag fund-${r.fundamentals.verdict || "unrated"}">${fundVerdictLabel(r.fundamentals.verdict)}</span>` +
          (fm && fm.pe_ttm != null ? ` <small class="muted">P/E ${Number(fm.pe_ttm).toFixed(1)}</small>` : "")
        : `<small class="muted">n/a</small>`;
      const overall = r.overall_score != null ? Number(r.overall_score).toFixed(1) : "—";
      const rec = r.overall_recommendation || r.recommendation;
      return `
      <tr class="row-click pick-runner-row" data-symbol="${escapeHtml(r.symbol)}" title="View full outlook for ${escapeHtml(r.symbol)}">
        <td>${i + 2}</td>
        <td><b>${escapeHtml(r.symbol)}</b></td>
        <td>${r.composite_score?.toFixed?.(1) ?? r.composite_score}</td>
        <td><b>${overall}</b></td>
        <td>${valuation}</td>
        <td>${fmtPkr(r.suggested_amount ?? r.suggested_usd)} <small class="muted">(${r.suggested_pct}%)</small></td>
        <td>${recLabel(rec)}</td>
      </tr>`;
    }).join("");
    const meta = $("#psx-scan-meta");
    if (meta && scan) meta.textContent = `${scan.symbols_scored}/${scan.symbols_requested} scored · click a row for details`;
  }

  async function selectPsxPickRunner(runner) {
    if (!psxPickState?.pick || runner.symbol === psxPickState.pick.symbol) return;
    const status = $("#psx-status");
    if (status) status.textContent = `Loading ${runner.symbol}…`;
    try {
      const res = await api(`/research/psx/daily-pick/outlook?symbol=${encodeURIComponent(runner.symbol)}`);
      if (!res.ok) throw new Error(res.error || "Outlook failed");
      const prev = psxPickState.pick;
      const runners = (psxPickState.runners_up || []).filter((r) => r.symbol !== runner.symbol);
      if (prev) runners.push(pickToRunnerSummary(prev));
      runners.sort((a, b) => (b.composite_score || 0) - (a.composite_score || 0));
      psxPickState.pick = res.pick;
      psxPickState.runners_up = runners;
      renderPsxPickDetail(res.pick);
      renderPsxRunners(psxPickState.runners_up, psxPickState.scan);
      $("#psx-hero")?.scrollIntoView({ behavior: "smooth", block: "start" });
      if (status) status.textContent = `Viewing ${runner.symbol}`;
    } catch (e) {
      if (status) status.textContent = "";
      toast("Could not load outlook: " + e.message, "error");
    }
  }

  function bindPsxRunnersTable() {
    const tbody = $("#psx-runners-table tbody");
    if (!tbody || tbody.dataset.bound) return;
    tbody.dataset.bound = "1";
    tbody.addEventListener("click", (e) => {
      const row = e.target.closest("tr.pick-runner-row");
      if (!row) return;
      const runner = (psxPickState?.runners_up || []).find((r) => r.symbol === row.dataset.symbol);
      if (runner) selectPsxPickRunner(runner);
    });
  }
  bindPsxRunnersTable();

  bindPsxRunnersTable();

  // ---------- PSX ChatGPT validation ----------
  let psxLlmState = null;

  async function loadOpenAiCredStatus() {
    try {
      const st = await api("/openai/credentials");
      const pill = $("#openai-status-pill");
      const removeBtn = $("#openai-remove-btn");
      const keyInput = $("#openai-api-key");
      if (pill) {
        if (st.configured) {
          pill.className = "pill pill-run";
          pill.textContent = `Connected (${st.masked_key})`;
        } else {
          pill.className = "pill pill-idle";
          pill.textContent = "Not connected";
        }
      }
      if (removeBtn) removeBtn.classList.toggle("hidden", !st.configured);
      if (keyInput && st.configured) keyInput.placeholder = st.masked_key || "sk-…";
      return st;
    } catch { return null; }
  }

  function renderPsxLlmCompare(data) {
    const el = $("#psx-llm-compare");
    if (!el || !data?.ok) return;
    psxLlmState = data;
    const cmp = data.comparison || {};
    const bot = data.bot_summary || {};
    const gpt = data.chatgpt || {};
    const ret12 = gpt.projected_return_pct_12m || {};
    const pt = gpt.price_target_pkr || {};
    const agreeClass = cmp.agreement === "agree" ? "tag-ok" : cmp.agreement === "disagree" ? "tag-warn" : "tag-warn";
    el.innerHTML = `
      <div class="psx-llm-agree">
        <span class="tag ${agreeClass}">${escapeHtml((cmp.agreement || "partial").toUpperCase())}</span>
        <strong>${escapeHtml(gpt.vs_bot || "")}</strong>
        ${data.cached ? `<small class="muted"> (cached)</small>` : ""}
      </div>
      <div class="psx-llm-grid">
        <div class="psx-llm-col">
          <h3>TradeBot pick</h3>
          <div class="psx-llm-row"><span>Symbol</span><b>${escapeHtml(bot.symbol)}</b></div>
          <div class="psx-llm-row"><span>Recommendation</span><b>${escapeHtml(cmp.bot_recommendation_label || "—")}</b></div>
          <div class="psx-llm-row"><span>Overall score</span><b>${bot.overall_score != null ? Number(bot.overall_score).toFixed(1) : "—"}</b></div>
          <div class="psx-llm-row"><span>12mo return (median)</span><b>${cmp.bot_return_12m_median_pct != null ? signedPct(cmp.bot_return_12m_median_pct) : "—"}</b></div>
          <div class="psx-llm-row"><span>P(profit) 6mo</span><b>${bot.prob_profit_6m_pct != null ? bot.prob_profit_6m_pct + "%" : "—"}</b></div>
          <div class="psx-llm-row"><span>P/E · E/P</span><b>${bot.pe_ttm != null ? Number(bot.pe_ttm).toFixed(1) : "—"} · ${bot.earnings_yield_pct != null ? bot.earnings_yield_pct + "%" : "—"}</b></div>
        </div>
        <div class="psx-llm-col">
          <h3>ChatGPT (${escapeHtml(gpt.model || "gpt")})</h3>
          <div class="psx-llm-row"><span>Recommendation</span><b>${escapeHtml(cmp.llm_recommendation_label || "—")}</b></div>
          <div class="psx-llm-row"><span>Confidence</span><b>${gpt.confidence_pct != null ? gpt.confidence_pct + "%" : "—"}</b></div>
          <div class="psx-llm-row"><span>12mo return (mid)</span><b>${ret12.mid != null ? signedPct(ret12.mid) : "—"}</b></div>
          <div class="psx-llm-row"><span>Return range</span><b>${ret12.low != null ? signedPct(ret12.low) : "—"} – ${ret12.high != null ? signedPct(ret12.high) : "—"}</b></div>
          <div class="psx-llm-row"><span>Price target (mid)</span><b>${pt.mid != null ? fmtPkr(pt.mid) : "—"}</b></div>
          <div class="psx-llm-row"><span>Horizon</span><b>${escapeHtml(gpt.horizon_months || "—")}</b></div>
        </div>
      </div>
      <p class="muted" style="margin-top:12px"><strong>Valuation:</strong> ${escapeHtml(gpt.valuation_view || "")}</p>
      <p class="muted"><strong>Rationale:</strong> ${escapeHtml(gpt.rationale || "")}</p>
      ${(gpt.key_risks || []).length ? `<p class="muted"><strong>Risks:</strong> ${gpt.key_risks.map(escapeHtml).join(" · ")}</p>` : ""}
      <p class="muted"><em>${escapeHtml(data.disclaimer || "")}</em></p>`;
  }

  async function runPsxLlmValidate(refresh) {
    const st = $("#psx-llm-status");
    const symbol = psxPickState?.pick?.symbol;
    if (!symbol) {
      toast("Load a PSX pick first", "error");
      return;
    }
    if (st) st.textContent = "Asking ChatGPT…";
    try {
      const data = await api("/research/psx/daily-pick/llm-validate", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ symbol, refresh: !!refresh }),
      });
      renderPsxLlmCompare(data);
      if (st) st.textContent = refresh ? "Refreshed" : "Done";
      toast(`ChatGPT review: ${data.comparison?.agreement || "done"}`, "ok");
    } catch (e) {
      if (st) st.textContent = "";
      toast("ChatGPT: " + e.message, "error");
    }
  }

  $("#psx-llm-validate-btn")?.addEventListener("click", () => runPsxLlmValidate(false));
  $("#psx-llm-refresh-btn")?.addEventListener("click", () => runPsxLlmValidate(true));

  $("#openai-save-btn")?.addEventListener("click", async () => {
    const msg = $("#openai-cred-msg");
    const key = $("#openai-api-key")?.value?.trim();
    if (!key) { toast("Enter an API key", "error"); return; }
    try {
      await api("/openai/credentials", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ api_key: key }),
      });
      if (msg) msg.textContent = "Saved";
      if ($("#openai-api-key")) $("#openai-api-key").value = "";
      await loadOpenAiCredStatus();
      toast("OpenAI key saved", "ok");
    } catch (e) {
      toast("Save failed: " + e.message, "error");
    }
  });

  $("#openai-test-btn")?.addEventListener("click", async () => {
    const msg = $("#openai-cred-msg");
    const key = $("#openai-api-key")?.value?.trim();
    if (!key) { toast("Enter an API key to test", "error"); return; }
    try {
      await api("/openai/credentials/test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ api_key: key }),
      });
      if (msg) msg.textContent = "Key is valid";
      toast("OpenAI key OK", "ok");
    } catch (e) {
      toast("Test failed: " + e.message, "error");
    }
  });

  $("#openai-remove-btn")?.addEventListener("click", async () => {
    try {
      await api("/openai/credentials", { method: "DELETE" });
      await loadOpenAiCredStatus();
      toast("OpenAI key removed", "ok");
    } catch (e) {
      toast("Remove failed: " + e.message, "error");
    }
  });

  function renderPsxDailyPick(data) {
    if (!data?.ok) { toast(data?.error || "PSX scan failed", "error"); return; }
    psxPickState = { ...data };
    $("#psx-generated").textContent = data.generated_at ? "Updated " + dateTimeOf(data.generated_at) : "";
    $("#psx-disclaimer").textContent = (data.disclaimer || "") + " PSX data via official PSX Data Portal; research only.";
    renderPsxPickDetail(data.pick || {});
    renderPsxRunners(data.runners_up, data.scan);
  }

  function renderPickFactorsInto(el, factors) {
    if (!el) return;
    el.innerHTML = (factors || []).map((f) => `
      <div class="pick-factor"><div class="pick-factor-head"><span>${f.name}</span><b>${f.score?.toFixed?.(1) ?? f.score}</b></div>
      <div class="pick-factor-bar"><div style="width:${Math.min(100, f.score || 0)}%"></div></div>
      <div class="muted">${escapeHtml(f.detail || "")}</div></div>`).join("");
  }

  const FUND_VERDICT_LABELS = {
    undervalued: "Undervalued",
    fairly_valued: "Fairly valued",
    richly_valued: "Richly valued",
    expensive: "Expensive",
    loss_making: "Loss-making",
    unrated: "Unrated",
  };

  function fundVerdictLabel(v) {
    return FUND_VERDICT_LABELS[v] || (v ? recLabel(v) : "—");
  }

  function fmtPkrCompact(v) {
    if (v == null || isNaN(v)) return "—";
    const a = Math.abs(v);
    if (a >= 1e12) return "Rs " + (v / 1e12).toFixed(2) + "T";
    if (a >= 1e9) return "Rs " + (v / 1e9).toFixed(2) + "B";
    if (a >= 1e6) return "Rs " + (v / 1e6).toFixed(1) + "M";
    return fmtPkr(v);
  }

  function fundStatTile(label, value) {
    return `<div class="card stat"><div class="stat-label">${label}</div><div class="stat-value">${value}</div></div>`;
  }

  // Fundamentals & valuation for a PSX pick (also drives the runner drill-down).
  // Degrades gracefully to a "technical-only" note when the portal is unreachable.
  function renderPsxFundamentals(pick) {
    const card = $("#psx-fundamentals-card");
    if (!card) return;
    card.classList.remove("hidden");
    const f = pick && pick.fundamentals;
    const verdictEl = $("#psx-fund-verdict");
    const metricsEl = $("#psx-fund-metrics");
    const factorsEl = $("#psx-fund-factors");
    const notesEl = $("#psx-fund-notes");
    const overallRec = pick.overall_recommendation || pick.recommendation;
    $("#psx-overall-score").textContent =
      pick.overall_score != null ? Number(pick.overall_score).toFixed(1) : "—";

    if (!f || !f.metrics) {
      $("#psx-fund-company").textContent = "";
      if (verdictEl) { verdictEl.textContent = "Technical-only"; verdictEl.className = "pick-rec-pill hold"; }
      if (metricsEl) metricsEl.innerHTML = "";
      if (factorsEl) factorsEl.innerHTML = "";
      if (notesEl) {
        notesEl.textContent = (pick.overall_notes && pick.overall_notes.length
          ? pick.overall_notes
          : ["Company fundamentals could not be fetched from the PSX portal right now — this recommendation is based on technical analysis only."]).join(" ");
      }
      return;
    }

    const m = f.metrics || {};
    $("#psx-fund-company").textContent = [m.company, m.sector].filter(Boolean).join(" · ");
    if (verdictEl) {
      verdictEl.textContent = fundVerdictLabel(f.verdict);
      verdictEl.className = "pick-rec-pill fund-" + (f.verdict || "unrated");
    }
    if (metricsEl) {
      metricsEl.innerHTML = [
        fundStatTile("P/E (TTM)", m.pe_ttm != null ? Number(m.pe_ttm).toFixed(2) : "—"),
        fundStatTile("EPS (TTM)", m.eps_ttm != null ? fmtPkr(m.eps_ttm) : "—"),
        fundStatTile("Earnings yield", m.earnings_yield_pct != null ? m.earnings_yield_pct.toFixed(1) + "%" : "—"),
        fundStatTile("P/B ratio", m.pb_ratio != null ? Number(m.pb_ratio).toFixed(2) : "—"),
        fundStatTile("Dividend yield", m.dividend_yield_pct != null ? m.dividend_yield_pct.toFixed(1) + "%" : "—"),
        fundStatTile("Market cap", fmtPkrCompact(m.market_cap)),
        fundStatTile("Overall rec", recLabel(overallRec)),
      ].join("");
    }
    renderPickFactorsInto(factorsEl, f.factors);
    if (notesEl) {
      const notes = (pick.overall_notes || []).slice();
      if (f.coverage != null) notes.push(`Fundamental data coverage: ${Math.round(f.coverage * 100)}%.`);
      notesEl.textContent = notes.join(" ");
    }
  }

  let psxPickLoading = false;
  async function loadPsxDailyPick(force) {
    if (psxPickLoading) return;
    psxPickLoading = true;
    const status = $("#psx-status");
    if (status) status.textContent = "Scanning PSX universe…";
    loadOpenAiCredStatus();
    try {
      const url = "/research/psx/daily-pick?limit=80" + (force ? "&refresh=true" : "");
      renderPsxDailyPick(await api(url));
      if (status) status.textContent = "Scan complete";
    } catch (e) {
      if (status) status.textContent = "";
      toast("PSX pick: " + e.message, "error");
    } finally {
      psxPickLoading = false;
    }
  }

  $("#psx-refresh-btn")?.addEventListener("click", () => loadPsxDailyPick(true));
  let psxLiveTimer = null;
  $("#psx-horizon-days")?.addEventListener("input", () => { updatePsxLiveProjection(); rebuildPsxCurveMarker(); });
  $("#psx-invest-pct")?.addEventListener("input", () => {
    updatePsxInvestmentDisplay();
    if (psxLiveTimer) clearTimeout(psxLiveTimer);
    psxLiveTimer = setTimeout(() => {
      rebuildPsxCurve();
      if (psxPickState?.pick) {
        renderPsxPickCharts(psxPickState.pick);
        renderPsxProbGrid(psxPickState.pick);
        renderPsxHistory(psxPickState.pick);
      }
    }, 40);
  });
  $("#psx-hist-window")?.addEventListener("change", () => {
    if (psxPickState?.pick) renderPsxHistory(psxPickState.pick);
  });

  // ---------- Trend AI ----------
  let trendReturnChart, trendProbChart, trendErrorChart, trendPollTimer;

  function fmtPct(n, d = 3) {
    if (n === null || n === undefined || isNaN(n)) return "—";
    return (n >= 0 ? "+" : "") + Number(n).toFixed(d) + "%";
  }

  function fmtPctPlain(n, d = 1) {
    if (n === null || n === undefined || isNaN(n)) return "—";
    return (Number(n) * 100).toFixed(d) + "%";
  }

  function getTrendConfig() {
    return {
      symbol: $("#trend-symbol")?.value || "BTC/USDT",
      timeframe: $("#trend-timeframe")?.value || "1m",
      days: parseInt($("#trend-days")?.value || "1095", 10),
    };
  }

  function trendConfigQuery(cfg) {
    const q = new URLSearchParams({
      symbol: cfg.symbol,
      timeframe: cfg.timeframe,
      days: String(cfg.days),
    });
    return q.toString();
  }

  function updateTrendChartTitle(cfg) {
    const el = $("#trend-chart-title");
    if (el) el.textContent = `${cfg.symbol} ${cfg.timeframe} — Forecast vs Actual`;
  }

  function trendEvaluatedPoints(points) {
    return (points || []).filter((p) => p.actual_next_close != null);
  }

  async function populateTrendControls() {
    const syms = state.symbols.length ? state.symbols : ["BTC/USDT", "ETH/USDT", "SOL/USDT"];
    const symSel = $("#trend-symbol");
    if (symSel && !symSel.options.length) {
      symSel.innerHTML = syms.map((s) => `<option>${s}</option>`).join("");
    }
    try {
      const res = await api("/trend/models");
      const models = res.models || [];
      const pick = $("#trend-model-pick");
      if (pick) {
        const cfg = getTrendConfig();
        const currentKey = `${cfg.symbol}|${cfg.timeframe}|${cfg.days}`;
        pick.innerHTML = `<option value="">— current selection —</option>` +
          models.map((m) => {
            const key = `${m.symbol}|${m.timeframe}|${m.days}`;
            const label = `${m.symbol} ${m.timeframe} · ${m.days}d`;
            return `<option value="${key}">${label}</option>`;
          }).join("");
        pick.value = models.some((m) => `${m.symbol}|${m.timeframe}|${m.days}` === currentKey) ? currentKey : "";
      }
    } catch {}
  }

  $("#trend-model-pick")?.addEventListener("change", (e) => {
    const val = e.target.value;
    if (!val) return;
    const [symbol, timeframe, days] = val.split("|");
    if ($("#trend-symbol")) $("#trend-symbol").value = symbol;
    if ($("#trend-timeframe")) $("#trend-timeframe").value = timeframe;
    if ($("#trend-days")) $("#trend-days").value = days;
    loadTrendAi();
  });

  ["trend-symbol", "trend-timeframe", "trend-days"].forEach((id) => {
    $("#" + id)?.addEventListener("change", () => {
      const pick = $("#trend-model-pick");
      if (pick) pick.value = "";
      updateTrendChartTitle(getTrendConfig());
      loadTrendAi();
    });
  });

  function errorToColorBps(absBps) {
    const t = Math.min(1, Math.abs(absBps) / 8);
    const r = Math.round(34 + t * 205);
    const g = Math.round(197 - t * 129);
    const b = Math.round(94 - t * 26);
    return `rgb(${r},${g},${b})`;
  }

  function probUpToColor(p) {
    p = Math.max(0, Math.min(1, p));
    if (p >= 0.5) {
      const t = (p - 0.5) * 2;
      return `rgb(${Math.round(245 - t * 120)},${Math.round(158 + t * 40)},${Math.round(11 + t * 20)})`;
    }
    const t = (0.5 - p) * 2;
    return `rgb(239,${Math.round(68 - t * 30)},${Math.round(68 - t * 20)})`;
  }

  function initTrendCharts() {
    if (trendReturnChart && trendProbChart && trendErrorChart) return;
    const rctx = $("#trendReturnChart")?.getContext("2d");
    const pctx = $("#trendProbChart")?.getContext("2d");
    const ectx = $("#trendErrorChart")?.getContext("2d");
    if (!rctx || !pctx || !ectx) return;

    const lineOpts = {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: "index", intersect: false },
      scales: { x: { ticks: { maxTicksLimit: 8 } } },
      plugins: { legend: { display: true, labels: { boxWidth: 12, font: { size: 11 } } } },
    };

    trendReturnChart = new Chart(rctx, {
      type: "line",
      data: {
        labels: [],
        datasets: [
          {
            label: "Actual next return %",
            data: [],
            borderColor: "#64748b",
            borderWidth: 1.5,
            pointRadius: 0,
            tension: 0.1,
          },
          {
            label: "Predicted return %",
            data: [],
            borderColor: "#22c55e",
            borderWidth: 2,
            pointRadius: 0,
            tension: 0.15,
          },
        ],
      },
      options: {
        ...lineOpts,
        scales: {
          x: { ticks: { maxTicksLimit: 8 } },
          y: { ticks: { callback: (v) => (v >= 0 ? "+" : "") + v.toFixed(3) + "%" } },
        },
        plugins: {
          ...lineOpts.plugins,
          title: { display: true, text: "Next-bar return (%)", color: "#8b97ad", font: { size: 12 } },
        },
      },
    });

    trendProbChart = new Chart(pctx, {
      type: "line",
      data: {
        labels: [],
        datasets: [
          {
            label: "Neutral 50%",
            data: [],
            borderColor: "rgba(148,163,184,0.45)",
            borderDash: [4, 4],
            borderWidth: 1,
            pointRadius: 0,
          },
          {
            label: "P(up) distribution",
            data: [],
            borderColor: "#f59e0b",
            borderWidth: 2,
            pointRadius: 0,
            tension: 0.15,
            fill: true,
            backgroundColor: "rgba(245,158,11,0.08)",
          },
          {
            label: "P(up) binary model",
            data: [],
            borderColor: "#22d3ee",
            borderWidth: 1.5,
            borderDash: [3, 3],
            pointRadius: 0,
            tension: 0.15,
          },
        ],
      },
      options: {
        ...lineOpts,
        scales: {
          x: { ticks: { maxTicksLimit: 8 } },
          y: { min: 0, max: 100, ticks: { callback: (v) => v + "%" } },
        },
        plugins: {
          ...lineOpts.plugins,
          title: { display: true, text: "Direction probability", color: "#8b97ad", font: { size: 12 } },
        },
      },
    });

    trendErrorChart = new Chart(ectx, {
      type: "line",
      data: {
        labels: [],
        datasets: [
          {
            label: "Zero",
            data: [],
            borderColor: "rgba(148,163,184,0.5)",
            borderWidth: 1,
            borderDash: [4, 4],
            pointRadius: 0,
          },
          {
            label: "Forecast error %",
            data: [],
            borderWidth: 2,
            pointRadius: 0,
            fill: true,
            backgroundColor: "rgba(34,197,94,0.08)",
            tension: 0.15,
          },
        ],
      },
      options: {
        ...lineOpts,
        scales: {
          x: { ticks: { maxTicksLimit: 8 } },
          y: { ticks: { callback: (v) => (v >= 0 ? "+" : "") + v.toFixed(3) + "%" } },
        },
        plugins: {
          ...lineOpts.plugins,
          title: { display: true, text: "Predicted − actual return (%)", color: "#8b97ad", font: { size: 12 } },
        },
      },
    });
  }

  function renderTrendTrainingMetrics(tm) {
    if (!tm || !Object.keys(tm).length) return;
    const set = (id, val) => { const el = $(id); if (el) el.textContent = val; };
    set("#trend-h-pup", tm.holdout_direction_prob_up != null ? fmtPctPlain(tm.holdout_direction_prob_up) : "—");
    set("#trend-h-bin", tm.holdout_direction_binary != null ? fmtPctPlain(tm.holdout_direction_binary) : "—");
    const conf = tm.holdout_direction_prob_up_confident ?? tm.holdout_direction_binary_confident;
    const confN = tm.holdout_direction_prob_up_confident_n ?? tm.holdout_direction_binary_confident_n;
    set("#trend-h-conf", conf != null ? fmtPctPlain(conf) + (confN ? ` (n=${confN})` : "") : "—");
    set("#trend-h-top1", tm.holdout_bin_top1 != null ? fmtPctPlain(tm.holdout_bin_top1) : "—");
    set("#trend-h-base", tm.base_rate_up != null ? fmtPctPlain(tm.base_rate_up) : "—");
    set("#trend-h-mae", tm.holdout_mean_abs_error_pct != null
      ? Math.abs(tm.holdout_mean_abs_error_pct).toFixed(3) + "%"
      : tm.holdout_mean_abs_error_bps != null ? tm.holdout_mean_abs_error_bps.toFixed(1) + " bps" : "—");
  }

  function renderTrendForecast(data) {
    initTrendCharts();
    const evalPts = trendEvaluatedPoints(data.points);
    const labels = evalPts.map((p) => timeOf(p.outcome_time || p.time));
    const predRet = evalPts.map((p) => p.predicted_return_pct);
    const actRet = evalPts.map((p) => p.actual_return_pct);
    const errPct = evalPts.map((p) => p.prediction_error_pct);
    const errColors = evalPts.map((p) => errorToColorBps(Math.abs(p.prediction_error_bps || 0)));
    const probUp = evalPts.map((p) => Math.round((p.prob_up || 0.5) * 1000) / 10);
    const binUp = evalPts.map((p) => Math.round((p.binary_prob_up || 0.5) * 1000) / 10);
    const probColors = evalPts.map((p) => probUpToColor(p.prob_up || 0.5));

    if (trendReturnChart) {
      trendReturnChart.data.labels = labels;
      trendReturnChart.data.datasets[0].data = actRet;
      trendReturnChart.data.datasets[1].data = predRet;
      trendReturnChart.update();
    }
    if (trendProbChart) {
      trendProbChart.data.labels = labels;
      trendProbChart.data.datasets[0].data = probUp.map(() => 50);
      trendProbChart.data.datasets[1].data = probUp;
      trendProbChart.data.datasets[1].borderColor = probColors;
      trendProbChart.data.datasets[1].segment = {
        borderColor: (ctx) => probColors[ctx.p1DataIndex] || "#f59e0b",
      };
      trendProbChart.data.datasets[2].data = binUp;
      trendProbChart.update();
    }
    if (trendErrorChart) {
      trendErrorChart.data.labels = labels;
      trendErrorChart.data.datasets[0].data = errPct.map(() => 0);
      trendErrorChart.data.datasets[1].data = errPct;
      trendErrorChart.data.datasets[1].borderColor = errColors;
      trendErrorChart.data.datasets[1].segment = {
        borderColor: (ctx) => errColors[ctx.p1DataIndex] || "#888",
      };
      trendErrorChart.update();
    }

    renderTrendTrainingMetrics(data.training_metrics || data.model_info);

    const latest = data.latest || {};
    const ev = data.evaluation || {};
    const pending = latest.actual_next_close == null;

    const set = (id, text, cls) => {
      const el = $(id);
      if (!el) return;
      el.textContent = text;
      if (cls !== undefined) el.className = "stat-value " + cls;
    };

    set("#trend-pup", latest.prob_up != null
      ? fmtPctPlain(latest.prob_up) + (latest.direction_predicted === "up" ? " ↑" : " ↓") + (pending ? " pending" : "")
      : "—");
    set("#trend-bin", latest.binary_prob_up != null
      ? fmtPctPlain(latest.binary_prob_up) + (latest.direction_binary === "up" ? " ↑" : " ↓")
      : "—");
    set("#trend-conf", ev.direction_accuracy_prob_up != null ? fmtPctPlain(ev.direction_accuracy_prob_up) : "—",
      ev.direction_accuracy_prob_up > 0.5 ? "pos" : ev.direction_accuracy_prob_up < 0.5 ? "neg" : "");
    set("#trend-dir-bin", ev.direction_accuracy_binary != null ? fmtPctPlain(ev.direction_accuracy_binary) : "—",
      ev.direction_accuracy_binary > 0.5 ? "pos" : ev.direction_accuracy_binary < 0.5 ? "neg" : "");
    const confAcc = ev.direction_accuracy_prob_up_confident ?? ev.direction_accuracy_binary_confident;
    const confN = ev.direction_accuracy_prob_up_confident_n ?? ev.direction_accuracy_binary_confident_n;
    set("#trend-conf-dir", confAcc != null
      ? fmtPctPlain(confAcc) + (confN ? ` (${confN})` : "")
      : "—", confAcc > 0.5 ? "pos" : confAcc < 0.5 ? "neg" : "");
    set("#trend-acc", ev.mean_abs_error_pct != null
      ? Math.abs(ev.mean_abs_error_pct).toFixed(3) + "%"
      : ev.mean_abs_error_bps != null ? ev.mean_abs_error_bps.toFixed(1) + " bps" : "—");
  }

  async function loadTrendStatus() {
    const cfg = getTrendConfig();
    const st = await api("/trend/status?" + trendConfigQuery(cfg));
    const job = st.train_job || {};
    const wrap = $("#trend-progress-wrap");
    const fill = $("#trend-progress-fill");
    const lbl = $("#trend-progress-label");
    const statusEl = $("#trend-train-status");

    if (job.status === "running") {
      wrap?.classList.remove("hidden");
      if (fill) fill.style.width = (job.progress_pct || 0) + "%";
      if (lbl) lbl.textContent = job.message || "Training…";
      if (statusEl) statusEl.textContent = "Training… " + (job.progress_pct || 0) + "%";
      if (!trendPollTimer) {
        trendPollTimer = setInterval(async () => {
          try {
            const s = await api("/trend/status?" + trendConfigQuery(getTrendConfig()));
            if (s.train_job?.status === "running") loadTrendStatusFrom(s);
            else {
              clearInterval(trendPollTimer);
              trendPollTimer = null;
              loadTrendAi();
            }
          } catch {}
        }, 2500);
      }
    } else {
      wrap?.classList.add("hidden");
      if (statusEl && job.status === "done") statusEl.textContent = "Training complete ✓";
      if (statusEl && job.status === "error") statusEl.textContent = job.error || "Training failed";
    }
    return st;
  }

  function loadTrendStatusFrom(st) {
    const job = st.train_job || {};
    const wrap = $("#trend-progress-wrap");
    const fill = $("#trend-progress-fill");
    const lbl = $("#trend-progress-label");
    if (job.status === "running") {
      wrap?.classList.remove("hidden");
      if (fill) fill.style.width = (job.progress_pct || 0) + "%";
      if (lbl) lbl.textContent = job.message || "Training…";
    }
  }

  async function loadTrendAi() {
    initTrendCharts();
    await populateTrendControls();
    const cfg = getTrendConfig();
    updateTrendChartTitle(cfg);
    try {
      const st = await loadTrendStatus();
      if (st.legacy_model) {
        ["#trend-pup", "#trend-bin", "#trend-conf", "#trend-dir-bin", "#trend-conf-dir", "#trend-acc"].forEach((id) => {
          if ($(id)) $(id).textContent = "—";
        });
        toast("Retrain this config — saved model uses old up/down format", "error");
        return;
      }
      if (!st.trained) {
        ["#trend-pup", "#trend-bin", "#trend-conf", "#trend-dir-bin", "#trend-conf-dir", "#trend-acc"].forEach((id) => {
          if ($(id)) $(id).textContent = "—";
        });
        return;
      }
      renderTrendTrainingMetrics(st.training_metrics);
      const fc = await api("/trend/forecast?" + trendConfigQuery(cfg) + "&limit=480");
      renderTrendForecast(fc);
    } catch (e) {
      toast("Trend AI: " + e.message, "error");
    }
  }

  $("#trend-train-btn")?.addEventListener("click", async () => {
    const st = $("#trend-train-status");
    const cfg = getTrendConfig();
    try {
      await api("/trend/train", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(cfg),
      });
      if (st) st.textContent = "Training started…";
      toast(`${cfg.symbol} ${cfg.timeframe} training started (${cfg.days}d history)`, "ok");
      loadTrendAi();
    } catch (e) {
      toast("Train failed: " + e.message, "error");
    }
  });

  $("#trend-refresh-btn")?.addEventListener("click", () => loadTrendAi());

  // ---------- evaluator assistant ----------
  let evalHistoryLoadedAt = 0;

  function ensureEvaluatorPoll() {
    if (evaluatorPollId) return;
    evaluatorPollId = setInterval(pollEvaluator, 2500);
  }

  function stopEvaluatorPoll() {
    if (evaluatorPollId) {
      clearInterval(evaluatorPollId);
      evaluatorPollId = null;
    }
  }

  function evalTierClass(tier) {
    return ({ strong: "tag-ok", moderate: "tag-warn", exploratory: "tag-warn", weak: "muted" }[tier] || "muted");
  }

  function evalReturnPillClass(grade) {
    return ({ strong: "pill-ret-strong", positive: "pill-ret-positive", flat: "pill-ret-flat", negative: "pill-ret-negative" }[grade] || "pill-idle");
  }

  function evalRiskPillClass(grade) {
    return ({ low: "pill-risk-low", moderate: "pill-risk-moderate", high: "pill-risk-high" }[grade] || "pill-idle");
  }

  function renderPlainSummaryBlock(el, block) {
    if (!el) return;
    if (!block || !block.one_liner) {
      el.innerHTML = `<div class="muted">No data yet.</div>`;
      return;
    }
    const details = (block.details || []).map((d) => `<li>${escapeHtml(d)}</li>`).join("");
    el.innerHTML = `
      <div class="lead">${escapeHtml(block.one_liner)}</div>
      ${details ? `<ul>${details}</ul>` : ""}`;
  }

  function renderEvaluatorPlainSummary(plain) {
    const ret = plain?.return || {};
    const risk = plain?.risk || {};
    const retPill = $("#eval-return-grade");
    const riskPill = $("#eval-risk-grade");
    if (retPill) {
      retPill.textContent = ret.label || "—";
      retPill.className = "pill " + evalReturnPillClass(ret.grade);
    }
    if (riskPill) {
      riskPill.textContent = risk.label || "—";
      riskPill.className = "pill " + evalRiskPillClass(risk.grade);
    }
    renderPlainSummaryBlock($("#eval-return-summary"), ret);
    renderPlainSummaryBlock($("#eval-risk-summary"), risk);

    const blCard = $("#eval-bottom-line-card");
    const bl = $("#eval-bottom-line");
    const vs = $("#eval-vs-current");
    const bmkEl = $("#eval-benchmark-line");
    if (plain?.bottom_line) {
      blCard?.classList.remove("hidden");
      if (bl) bl.textContent = plain.bottom_line;
      if (vs) vs.textContent = plain.vs_current || "";
      const bmk = plain.benchmark || {};
      if (bmkEl && bmk.one_liner) {
        bmkEl.textContent = bmk.one_liner;
        bmkEl.className = "eval-benchmark-line " + (bmk.target_status || "below-target");
      } else if (bmkEl) {
        bmkEl.textContent = "";
        bmkEl.className = "eval-benchmark-line";
      }
    } else {
      blCard?.classList.add("hidden");
    }
  }

  function renderEvaluatorSuggestion(sug, plain) {
    const el = $("#eval-suggestion");
    if (!el) return;
    if (!sug || !sug.tier || sug.tier === "none") {
      el.innerHTML = `<div class="muted">No suggestion yet — start the assistant.</div>`;
      return;
    }
    const steps = (sug.manual_steps || []).map((x) => `<li>${escapeHtml(x)}</li>`).join("");
    el.innerHTML = `
      <div class="eval-suggestion-head">
        <span class="tag ${evalTierClass(sug.tier)}">${escapeHtml(sug.tier).toUpperCase()}</span>
        <strong>${escapeHtml(plain?.headline || sug.headline || "")}</strong>
        <span class="muted">· ${sug.confidence_pct ?? 0}% confidence</span>
      </div>
      ${sug.hold_reason ? `<div class="eval-hold-reason"><span class="tag tag-warn">Why not auto-apply</span> ${escapeHtml(sug.hold_reason)}</div>` : ""}
      ${steps ? `<ul class="eval-steps">${steps}</ul>` : ""}`;
  }

  function renderEvaluatorObservations(obs) {
    const el = $("#eval-observations");
    if (!el) return;
    if (!obs || !obs.length) {
      el.innerHTML = `<div class="muted">No observations yet.</div>`;
      return;
    }
    el.innerHTML = obs.map((o) => `
      <div class="eval-obs eval-obs-${o.severity || "info"}">
        <div class="eval-obs-cat">${escapeHtml(o.category || "note")}</div>
        <div class="eval-obs-title">${escapeHtml(o.title || "")}</div>
        <div class="eval-obs-detail muted">${escapeHtml(o.detail || "")}</div>
      </div>`).join("");
  }

  function renderTradePatterns(tp) {
    const el = $("#eval-trade-patterns");
    if (!el) return;
    if (!tp || !tp.available) {
      el.innerHTML = `<div class="muted">${escapeHtml(tp?.summary || "No live trade data yet.")}</div>`;
      return;
    }
    const stratRows = (tp.by_strategy || []).map((r) =>
      `<tr><td>${escapeHtml(r.bucket)}</td><td>${r.trades}</td><td>${r.win_rate_pct}%</td><td class="${r.total_pnl >= 0 ? "pos" : "neg"}">${fmtMoney(r.total_pnl)}</td></tr>`
    ).join("");
    el.innerHTML = `
      <div class="muted" style="margin-bottom:8px">${escapeHtml(tp.summary || "")}</div>
      ${stratRows ? `<table class="table table-compact"><thead><tr><th>Strategy</th><th>Trades</th><th>Win%</th><th>PnL</th></tr></thead><tbody>${stratRows}</tbody></table>` : ""}
      ${(tp.insights || []).map((i) => `<div class="eval-pattern-insight">• ${escapeHtml(i)}</div>`).join("")}`;
  }

  async function loadEvaluatorHistory() {
    const now = Date.now();
    if (now - evalHistoryLoadedAt < 8000 && currentView !== "evaluator") return;
    evalHistoryLoadedAt = now;
    try {
      const data = await api("/evaluator/experiments?limit=25");
      const rows = data.experiments || [];
      const body = $("#eval-history-body");
      if (!body) return;
      if (!rows.length) {
        body.innerHTML = `<tr><td colspan="6" class="muted">No runs yet.</td></tr>`;
        return;
      }
      body.innerHTML = rows.map((r) => {
        const best = r.best || {};
        const cand = best.candidate || {};
        const agg = best.aggregate || {};
        const plain = r.plain_summary || {};
        const ret = plain.return || {};
        const risk = plain.risk || {};
        const sug = r.suggestion || {};
        return `<tr class="eval-hist-row" data-run-id="${escapeHtml(r.id)}">
          <td>${timeOf(r.ran_at)}</td>
          <td>${escapeHtml(cand.label || "—")}</td>
          <td><span class="pill ${evalReturnPillClass(ret.grade)}">${escapeHtml(ret.label || (agg.mean_return_pct != null ? Number(agg.mean_return_pct).toFixed(2) + "%" : "—"))}</span></td>
          <td><span class="pill ${evalRiskPillClass(risk.grade)}">${escapeHtml(risk.label || "—")}</span></td>
          <td class="${(agg.total_net_pnl_usd || 0) >= 0 ? "pos" : "neg"}">${agg.total_net_pnl_usd != null ? fmtMoney(agg.total_net_pnl_usd) : "—"}</td>
          <td><span class="tag ${evalTierClass(sug.tier)}">${escapeHtml(sug.tier || "—")}</span></td>
        </tr>`;
      }).join("");
      $$(".eval-hist-row").forEach((row) => {
        row.addEventListener("click", () => showEvaluatorRunDetail(row.dataset.runId));
      });
    } catch { /* ignore */ }
  }

  async function showEvaluatorRunDetail(runId) {
    if (!runId) return;
    try {
      const r = await api("/evaluator/experiments/" + encodeURIComponent(runId));
      const card = $("#eval-run-detail-card");
      const el = $("#eval-run-detail");
      if (!card || !el) return;
      card.classList.remove("hidden");
      const best = r.best || {};
      const agg = best.aggregate || {};
      const wf = best.walk_forward || {};
      const plain = r.plain_summary || {};
      const top = (r.top_5 || []).map((row, i) => {
        const c = row.candidate || {};
        const a = row.aggregate || {};
        return `<tr><td>${i + 1}</td><td>${escapeHtml(c.label)}</td><td>${Number(row.score || 0).toFixed(1)}</td>
          <td>${a.mean_return_pct != null ? Number(a.mean_return_pct).toFixed(2) + "%" : "—"}</td>
          <td>${a.total_trades ?? "—"}</td><td>${a.hit_rate_pct ?? "—"}%</td></tr>`;
      }).join("");
      const syms = (best.symbols || []).slice(0, 12).map((s) =>
        `<tr><td>${escapeHtml(s.symbol)}</td><td>${s.num_trades ?? "—"}</td>
          <td>${s.total_return_pct != null ? Number(s.total_return_pct).toFixed(2) + "%" : "—"}</td>
          <td>${s.net_pnl != null ? fmtMoney(s.net_pnl) : "—"}</td></tr>`
      ).join("");
      el.innerHTML = `
        <div class="muted">${escapeHtml(r.ran_at || "")} · ${r.months}mo · phase ${escapeHtml((r.search_phase || {}).name || "?")}</div>
        ${plain.bottom_line ? `<div class="eval-bottom-line" style="margin:12px 0">${escapeHtml(plain.bottom_line)}</div>` : ""}
        <div class="grid-2" style="margin:12px 0">
          <div class="card eval-summary-return"><div class="card-head"><h2>Return</h2></div><div class="eval-plain-summary">${plain.return ? `<div class="lead">${escapeHtml(plain.return.one_liner || "")}</div><ul>${(plain.return.details || []).map((d) => `<li>${escapeHtml(d)}</li>`).join("")}</ul>` : "—"}</div></div>
          <div class="card eval-summary-risk"><div class="card-head"><h2>Risk</h2></div><div class="eval-plain-summary">${plain.risk ? `<div class="lead">${escapeHtml(plain.risk.one_liner || "")}</div><ul>${(plain.risk.details || []).map((d) => `<li>${escapeHtml(d)}</li>`).join("")}</ul>` : "—"}</div></div>
        </div>
        <div class="cards" style="margin:12px 0">
          <div class="card stat"><div class="stat-label">Best</div><div class="stat-value eval-stat-config">${escapeHtml((best.candidate || {}).label || "—")}</div></div>
          <div class="card stat"><div class="stat-label">Return</div><div class="stat-value">${agg.mean_return_pct != null ? Number(agg.mean_return_pct).toFixed(2) + "%" : "—"}</div></div>
          <div class="card stat"><div class="stat-label">Trades</div><div class="stat-value">${agg.total_trades ?? "—"}</div></div>
          <div class="card stat"><div class="stat-label">WF folds +</div><div class="stat-value">${wf.positive_folds ?? "—"}/${wf.total_folds ?? "—"}</div></div>
        </div>
        <h3>Top 5 candidates</h3>
        <table class="table table-compact"><thead><tr><th>#</th><th>Config</th><th>Score</th><th>Return</th><th>Trades</th><th>Hit%</th></tr></thead><tbody>${top || "<tr><td colspan=6 class=muted>—</td></tr>"}</tbody></table>
        <h3>Per-symbol (best config)</h3>
        <table class="table table-compact"><thead><tr><th>Symbol</th><th>Trades</th><th>Return</th><th>PnL</th></tr></thead><tbody>${syms || "<tr><td colspan=4 class=muted>—</td></tr>"}</tbody></table>`;
      card.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch (e) {
      toast("Run detail: " + e.message, "error");
    }
  }

  $("#eval-run-detail-close")?.addEventListener("click", () => {
    $("#eval-run-detail-card")?.classList.add("hidden");
  });

  function renderEvaluator(s) {
    if (!s) return;
    evaluatorRunning = !!s.running;

    const pill = $("#eval-pill");
    if (pill) {
      pill.className = "pill " + (s.running ? "pill-run" : "pill-idle");
      pill.textContent = s.running ? "Running" : "Stopped";
    }
    const phasePill = $("#eval-phase-pill");
    if (phasePill) {
      phasePill.textContent = (s.search_phase && s.search_phase.label) || "Phase —";
      phasePill.className = "pill " + (s.search_phase?.statistical_mode ? "pill-warn" : "pill-idle");
    }

    const startBtn = $("#eval-start");
    const stopBtn = $("#eval-stop");
    if (startBtn) startBtn.disabled = !!s.running;
    if (stopBtn) stopBtn.disabled = !s.running;

    if ($("#eval-budget") && !s.running) $("#eval-budget").value = s.budget ?? 16;
    if ($("#eval-months") && !s.running) $("#eval-months").value = s.months ?? 6;
    if ($("#eval-pause") && !s.running) $("#eval-pause").value = s.pause_seconds ?? 45;
    if ($("#eval-auto-apply") && !s.running) $("#eval-auto-apply").checked = !!s.auto_apply;
    if ($("#eval-train-meta") && !s.running) $("#eval-train-meta").checked = s.train_meta !== false;

    $("#eval-stat-cycles").textContent = s.cycle_count ?? 0;
    const tp = s.trade_patterns || {};
    $("#eval-stat-live-trades").textContent = tp.closed_trades != null ? tp.closed_trades : "—";
    $("#eval-stat-best-score").textContent = s.best_score_ever != null ? Number(s.best_score_ever).toFixed(1) : "—";
    $("#eval-stat-best-config").textContent = s.best_candidate_label || "—";

    const lastBest = s.last_best || {};
    const ret = lastBest.mean_return_pct;
    const retEl = $("#eval-stat-last-return");
    if (retEl) {
      retEl.textContent = ret != null ? `${Number(ret).toFixed(2)}%` : "—";
      retEl.className = "stat-value " + (ret > 0 ? "pos" : ret < 0 ? "neg" : "");
    }
    const confEl = $("#eval-stat-confidence");
    if (confEl) {
      const c = (s.last_suggestion || {}).confidence_pct;
      confEl.textContent = c != null ? `${c}%` : "—";
    }

    renderEvaluatorSuggestion(s.last_suggestion, s.plain_summary);
    renderEvaluatorPlainSummary(s.plain_summary);
    renderEvaluatorObservations(s.observations);
    renderTradePatterns(s.trade_patterns);

    const log = $("#eval-log");
    if (log) {
      const lines = (s.events || []).slice().reverse();
      log.innerHTML = lines.length
        ? lines.map((e) =>
            `<div class="line"><span class="ts">${timeOf(e.ts)}</span><span class="lv-${e.level}">${escapeHtml(e.message)}</span></div>`
          ).join("")
        : `<div class="muted">No activity yet.</div>`;
      log.scrollTop = log.scrollHeight;
    }

    if (s.last_error) {
      const st = $("#eval-action-status");
      if (st) st.textContent = `Last error: ${s.last_error}`;
    }
  }

  async function pollEvaluator() {
    try {
      const s = await api("/evaluator/status");
      renderEvaluator(s);
      if (currentView === "evaluator") loadEvaluatorHistory();
      if (s.running) ensureEvaluatorPoll();
      else if (currentView !== "evaluator") stopEvaluatorPoll();
    } catch { /* ignore */ }
  }

  function loadEvaluator() {
    ensureEvaluatorPoll();
    pollEvaluator();
    loadEvaluatorHistory();
  }

  $("#eval-start")?.addEventListener("click", async () => {
    const st = $("#eval-action-status");
    try {
      const body = {
        budget: Number($("#eval-budget")?.value || 16),
        months: Number($("#eval-months")?.value || 6),
        pause_seconds: Number($("#eval-pause")?.value || 45),
        auto_apply: !!$("#eval-auto-apply")?.checked,
        train_meta: !!$("#eval-train-meta")?.checked,
      };
      const s = await api("/evaluator/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      renderEvaluator(s);
      ensureEvaluatorPoll();
      if (st) st.textContent = "Assistant started";
      toast("Strategy assistant running", "ok");
    } catch (e) {
      toast("Start failed: " + e.message, "error");
      if (st) st.textContent = "";
    }
  });

  $("#eval-stop")?.addEventListener("click", async () => {
    const st = $("#eval-action-status");
    try {
      const s = await api("/evaluator/stop", { method: "POST" });
      renderEvaluator(s);
      if (st) st.textContent = "Stop requested";
      toast("Assistant stopping after current cycle", "ok");
    } catch (e) {
      toast("Stop failed: " + e.message, "error");
    }
  });

  // ---------- data refresh ----------
  async function refreshAll() {
    try {
      const o = await api("/overview");
      renderOverview(o);
      const eq = await api("/equity?limit=300");
      updateEquityChart(eq);
    } catch (e) { /* ignore */ }
  }

  // ---------- websocket ----------
  let ws, wsTimer, equityTimer;
  function connectWs() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    ws = new WebSocket(`${proto}://${location.host}/api/ws`);
    ws.onopen = () => setConn(true);
    ws.onclose = () => { setConn(false); clearTimeout(wsTimer); wsTimer = setTimeout(connectWs, 3000); };
    ws.onerror = () => ws.close();
    ws.onmessage = (ev) => {
      try { renderOverview(JSON.parse(ev.data)); } catch {}
    };
  }
  function setConn(on) {
    $("#conn-dot").className = "dot " + (on ? "dot-on" : "dot-off");
    $("#conn-label").textContent = on ? "live" : "reconnecting…";
  }

  function escapeHtml(str) {
    return String(str || "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // ---------- boot ----------
  function init() {
    initEquityChart();
    initGauge();
    initTaChart();
    initBtEquityChart();
    loadStrategies();
    refreshAll();
    connectWs();
    // periodic equity refresh (chart not pushed via ws)
    equityTimer = setInterval(async () => {
      try { const eq = await api("/equity?limit=300"); updateEquityChart(eq); } catch {}
    }, 5000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
