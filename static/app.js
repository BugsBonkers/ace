const dot = document.getElementById("conn-dot");
const accountMode = document.getElementById("account-mode");
const portfolioValue = document.getElementById("portfolio-value");
const dailyChange = document.getElementById("daily-change");
const cashEl = document.getElementById("cash");
const buyingPowerEl = document.getElementById("buying-power");
const positionsList = document.getElementById("positions-list");
const ordersList = document.getElementById("orders-list");
const lastUpdated = document.getElementById("last-updated");
const refreshBtn = document.getElementById("refresh-btn");

const money = (n) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" }).format(n);

// ---------------- Feature flags ----------------
// One codebase ships in two shapes: the full build (research engines included)
// and the consumer build (engines stripped). The server reports which one is
// running via /api/features, and we hide what this install can't do rather than
// showing tabs that would only ever be empty. Defaults are `true` so that an
// older server without the endpoint behaves exactly as it always did.
const FEATURES = { research: true, ai: true };

async function applyFeatures() {
  try {
    const res = await fetch("/api/features");
    if (res.ok) Object.assign(FEATURES, await res.json());
  } catch (err) {
    console.warn("feature check failed — assuming full build", err);
  }

  // Branding is deliberately NOT in this payload. The house name and the
  // signature are fixed in index.html — there is no setting that changes them.

  // No research engines on disk → remove the tab and its panel outright.
  if (!FEATURES.research) {
    document.getElementById("tab-research")?.remove();
    document.querySelector('[data-tab="research"]')?.remove();
  }

  // No Claude API key → keep the Analyst and Chat tabs (so it's obvious the
  // features exist and what unlocks them) but swap in the "add a key" panel.
  const swap = (lockedId, liveId) => {
    document.getElementById(lockedId)?.classList.toggle("hidden", FEATURES.ai);
    document.getElementById(liveId)?.classList.toggle("hidden", !FEATURES.ai);
  };
  swap("analyst-locked", "analyst-live");
  swap("chat-locked", "chat-live");
  if (!FEATURES.ai) {
    document.getElementById("run-analysis-btn")?.classList.add("hidden");
    document.getElementById("chat-clear-btn")?.classList.add("hidden");
  }
}

// ---------------- Multi-account switcher ----------------
let currentAccount = "primary";
let accountsCache = [];
const acctQ = () => (currentAccount === "primary" ? "" : `?account=${currentAccount}`);

async function loadAccount() {
  const res = await fetch(`/api/account${acctQ()}`);
  if (!res.ok) throw new Error("account fetch failed");
  const data = await res.json();

  // Header stays a clean tagline; paper/live is shown per-account via the
  // pill badges. Only surface a header warning when the CURRENT view is a
  // real-money account, so live status is never missed.
  const acct = accountsCache.find((x) => x.id === currentAccount);
  if (acct && acct.live) {
    accountMode.innerHTML =
      'Autonomous Capital Engine · <span style="color:var(--down);font-weight:800">LIVE — REAL MONEY</span>';
  } else {
    accountMode.textContent = "Autonomous Capital Engine";
  }
  portfolioValue.textContent = money(data.portfolio_value);
  cashEl.textContent = money(data.cash);
  buyingPowerEl.textContent = money(data.buying_power);

  // Day change needs a valid baseline (prior close, or today's open as a
  // fallback the server supplies). Alpaca reports last_equity = 0 for a freshly
  // reset paper account with no prior close yet — in that case show a dash
  // instead of a bogus 0% or a "whole balance is profit" number.
  if (!data.last_equity || data.last_equity <= 0) {
    dailyChange.textContent = "— (baseline sets at next market close)";
    dailyChange.className = "change-pill neutral";
  } else {
    const change = data.equity - data.last_equity;
    const pct = (change / data.last_equity) * 100;
    // Outside regular hours this "today" figure is just pre/after-market or
    // overnight repricing of held positions — label it so a tiny off-hours
    // wobble (e.g. +0.5% → -0.5%) doesn't read as a real loss.
    const offhrs = { "pre-market": " · pre-market", "after-hours": " · after-hours",
                     "closed": " · market closed" };
    const suffix = marketSession === "open" ? " today" : (offhrs[marketSession] || " · off-hours");
    dailyChange.textContent = `${change >= 0 ? "+" : ""}${money(change)} (${pct.toFixed(2)}%)${suffix}`;
    dailyChange.className = "change-pill " + (marketSession !== "open" ? "neutral" : (change >= 0 ? "up" : "down"));
  }
}

async function loadPositions() {
  const res = await fetch(`/api/positions${acctQ()}`);
  if (!res.ok) throw new Error("positions fetch failed");
  const positions = await res.json();

  if (positions.length === 0) {
    positionsList.innerHTML = '<p class="empty">No open positions.</p>';
    return;
  }

  positionsList.innerHTML = positions
    .map(
      (p) => `
      <div class="row">
        <div>
          <div class="row-symbol">${p.symbol}</div>
          <div class="row-sub">${p.qty} shares @ ${money(p.avg_entry_price)}</div>
        </div>
        <div class="row-value" style="color:${p.unrealized_pl >= 0 ? "var(--up)" : "var(--down)"}">
          ${money(p.unrealized_pl)}<br>
          <span class="row-sub">${p.unrealized_plpc.toFixed(2)}%</span>
        </div>
      </div>`
    )
    .join("");
}

const ordersSearch = document.getElementById("orders-search");
const ordersCount = document.getElementById("orders-count");
let allOrders = [];

let lastRenderedOrders = [];

// Activity page shows the 3 most recent orders; the rest fold behind a
// "Show N more" button. The flag persists across the 30s auto-refresh so an
// expanded list doesn't collapse itself under the user.
const ORDERS_FOLD_AT = 3;
let ordersExpanded = false;

ordersList.addEventListener("click", (e) => {
  const t = e.target.closest(".orders-toggle");
  if (!t) return;
  ordersExpanded = t.dataset.exp === "1";
  renderOrders(lastRenderedOrders);
});

function renderOrders(orders) {
  lastRenderedOrders = orders;
  // Running total of realized P/L across the shown (filled, closing) trades.
  const totalPl = orders.reduce(
    (a, o) => a + (typeof o.realized_pl === "number" ? o.realized_pl : 0), 0);
  const hasPl = orders.some((o) => typeof o.realized_pl === "number");
  ordersCount.innerHTML = `${orders.length} order${orders.length === 1 ? "" : "s"}`
    + (hasPl ? ` · realized <span style="color:${totalPl >= 0 ? "var(--up)" : "var(--down)"}">`
        + `${totalPl >= 0 ? "+" : ""}${money(totalPl)}</span>` : "");
  if (orders.length === 0) {
    ordersList.innerHTML = '<p class="empty">No orders match.</p>';
    return;
  }
  const rows = orders
    .map((o) => {
      const qty = o.filled_qty != null ? o.filled_qty : parseFloat(o.qty);
      const px = o.filled_avg_price;
      const total = px && qty ? money(px * qty) : null;
      const fill = px
        ? `${qty} shares @ ${money(px)} = <strong>${total}</strong>`
        : `${o.qty} shares · not filled`;
      // Realized P/L on a closing (sell) trade, shown green/red.
      const pl = typeof o.realized_pl === "number"
        ? `<div class="row-value" style="color:${o.realized_pl >= 0 ? "var(--up)" : "var(--down)"}">`
          + `${o.realized_pl >= 0 ? "+" : ""}${money(o.realized_pl)}`
          + `${o.realized_pl_partial ? " <span class='row-sub'>(partial basis)</span>" : ""}</div>`
        : "";
      return `
      <div class="row">
        <div>
          <div class="row-symbol">${o.side.toUpperCase()} ${o.symbol}</div>
          <div class="row-sub">${fill}</div>
          <div class="row-sub">${o.type || ""} · ${o.status}</div>
        </div>
        <div style="text-align:right">
          ${pl}
          <div class="row-value row-sub">
            ${new Date(o.submitted_at).toLocaleString()}
            ${o.filled_at ? `<br>filled: ${new Date(o.filled_at).toLocaleTimeString()}` : ""}
          </div>
        </div>
      </div>`;
    });
  const extra = rows.length - ORDERS_FOLD_AT;
  if (ordersExpanded || rows.length <= ORDERS_FOLD_AT) {
    ordersList.innerHTML = rows.join("") + (rows.length > ORDERS_FOLD_AT
      ? `<button class="small-btn ghost orders-toggle" data-exp="0">Show less</button>` : "");
  } else {
    ordersList.innerHTML = rows.slice(0, ORDERS_FOLD_AT).join("")
      + `<button class="small-btn ghost orders-toggle" data-exp="1">`
      + `Show ${extra} more order${extra === 1 ? "" : "s"}</button>`;
  }
}

function applyOrdersSearch() {
  const q = ordersSearch.value.trim().toLowerCase();
  if (!q) {
    renderOrders(allOrders);
    return;
  }
  const terms = q.split(/\s+/); // every typed word must match somewhere (AND search)
  const filtered = allOrders.filter((o) => {
    // Search matches BOTH the raw ISO timestamps and the human-readable
    // local formats shown on screen — so "7/21/2026", "2026-07-21",
    // "10:45", or "jul" all work.
    const sub = new Date(o.submitted_at);
    const fil = o.filled_at ? new Date(o.filled_at) : null;
    const hay = [
      o.symbol, o.side, o.status, o.type,
      o.submitted_at, o.filled_at, o.qty, o.filled_avg_price,
      sub.toLocaleString(), sub.toLocaleDateString(), sub.toLocaleTimeString(),
      sub.toLocaleDateString(undefined, { month: "long" }),
      sub.toLocaleDateString(undefined, { weekday: "long" }),
      fil ? fil.toLocaleString() : "",
    ]
      .filter((v) => v !== null && v !== undefined && v !== "")
      .join(" ")
      .toLowerCase();
    return terms.every((t) => hay.includes(t));
  });
  renderOrders(filtered);
}

// Export the CURRENTLY FILTERED list as CSV (what you see is what you get).
document.getElementById("orders-export").addEventListener("click", () => {
  const rows = lastRenderedOrders.length ? lastRenderedOrders : allOrders;
  const head = ["submitted_at", "filled_at", "side", "symbol", "filled_qty",
                "filled_avg_price", "total_value", "realized_pl", "type", "status"];
  const csv = [head.join(",")].concat(rows.map((o) => {
    const qty = (o.filled_qty != null ? o.filled_qty : parseFloat(o.qty)) || "";
    const px = o.filled_avg_price || "";
    const total = qty && px ? (qty * px).toFixed(2) : "";
    const rpl = typeof o.realized_pl === "number" ? o.realized_pl : "";
    return [o.submitted_at, o.filled_at || "", o.side, o.symbol, qty,
            px, total, rpl, o.type || "", o.status]
      .map((v) => `"${String(v).replace(/"/g, '""')}"`).join(",");
  })).join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
  a.download = `ace_orders_${currentAccount}.csv`;
  a.click();
  URL.revokeObjectURL(a.href);
});

async function loadOrders() {
  const res = await fetch(`/api/orders${acctQ()}`);
  if (!res.ok) throw new Error("orders fetch failed");
  allOrders = await res.json();
  applyOrdersSearch(); // respects whatever search text is already typed
}

ordersSearch.addEventListener("input", applyOrdersSearch);

const analysisContent = document.getElementById("analysis-content");
const analysisMeta = document.getElementById("analysis-meta");
const runAnalysisBtn = document.getElementById("run-analysis-btn");

// Tiny markdown-to-HTML for the analyst report (headers, bold, lists).
function mdToHtml(md) {
  const esc = md.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  return esc
    .split("\n")
    .map((line) => {
      if (line.startsWith("## ")) return `<h3>${line.slice(3)}</h3>`;
      if (line.startsWith("# ")) return `<h3>${line.slice(2)}</h3>`;
      if (line.startsWith("- ") || line.startsWith("* "))
        return `<div class="md-li">• ${line.slice(2)}</div>`;
      if (/^\d+\.\s/.test(line)) return `<div class="md-li">${line}</div>`;
      if (line.trim() === "") return "";
      return `<p>${line}</p>`;
    })
    .join("")
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
}

async function loadAnalysis() {
  try {
    const res = await fetch("/api/analysis");
    if (!res.ok) return;
    const data = await res.json();
    if (!data.markdown) return; // no report yet
    analysisContent.innerHTML = mdToHtml(data.markdown);
    analysisMeta.textContent =
      `${data.model} · ${new Date(data.generated_at).toLocaleString()}`;
  } catch (err) {
    console.error(err);
  }
}

async function runAnalysis() {
  runAnalysisBtn.disabled = true;
  runAnalysisBtn.textContent = "Analyzing… (~30s)";
  try {
    const res = await fetch("/api/analysis/run", { method: "POST" });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      analysisContent.innerHTML =
        `<p class="empty">Run failed: ${err.detail || res.status}</p>`;
    }
    await loadAnalysis();
  } catch (err) {
    analysisContent.innerHTML = '<p class="empty">Run failed — is the server up?</p>';
  } finally {
    runAnalysisBtn.disabled = false;
    runAnalysisBtn.textContent = "Run AI Analysis";
  }
}

runAnalysisBtn.addEventListener("click", runAnalysis);

// ---------------- Portfolio progress chart ----------------
const chartCanvas = document.getElementById("portfolio-chart");
const chartMsg = document.getElementById("chart-msg");
const rangeBtns = document.querySelectorAll(".range-btn");
let portfolioChart = null;
let chartPeriod = "3M";

// Chart colors follow the CSS theme so the chart is readable in LIGHT mode too,
// not just dark — reads the same --muted/--border vars the rest of the UI uses.
function chartTheme() {
  const cs = getComputedStyle(document.documentElement);
  return {
    muted: cs.getPropertyValue("--muted").trim() || "#8a9a93",
    grid: cs.getPropertyValue("--border").trim() || "rgba(255,255,255,0.08)",
  };
}

async function loadPortfolioChart(period = chartPeriod) {
  chartPeriod = period;
  // The charting library loads separately (local file, CDN fallback). If it
  // isn't available yet, say so plainly instead of blaming the server — and
  // retry shortly in case it's still downloading.
  if (typeof Chart === "undefined") {
    chartMsg.textContent = "Chart library still loading…";
    setTimeout(() => loadPortfolioChart(period), 1500);
    return;
  }
  try {
    // Week view uses intraday (hourly) points for a smooth curve; longer
    // ranges use daily.
    const timeframe = period === "1W" ? "1H" : "1D";
    const res = await fetch(
      `/api/portfolio/history?period=${period}&timeframe=${timeframe}&account=${currentAccount}`);
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      chartMsg.textContent = "Chart unavailable: " + (err.detail || res.status);
      return;
    }
    const data = await res.json();
    const spyRaw = data.spy_equity || [];
    const points = (data.timestamp || [])
      .map((t, i) => ({ t: t * 1000, v: data.equity[i], s: spyRaw[i] }))
      .filter((p) => p.v !== null && p.v !== undefined);
    if (points.length === 0) {
      chartMsg.textContent = "No history yet for this range.";
      return;
    }
    // Append a LIVE "now" point so the chart ends at the current value
    // instead of the last completed bar (the 1W view otherwise lags hours).
    try {
      const ares = await fetch(`/api/account${acctQ()}`);
      if (ares.ok) {
        const a = await ares.json();
        const lastT = points[points.length - 1].t;
        if (a.equity && Date.now() - lastT > 5 * 60000) {
          const lastSpy = [...points].reverse().find((p) => p.s != null);
          // Prefer the LIVE SPY-equivalent the server computed from the current
          // SPY price; fall back to the last daily close only if it's absent.
          points.push({ t: Date.now(), v: a.equity,
                        s: (data.spy_now != null ? data.spy_now
                                                 : (lastSpy ? lastSpy.s : null)) });
        }
      }
    } catch (e) { /* live point is a nicety; chart works without it */ }
    // If the server couldn't build the SPY overlay, say so instead of the
    // line just silently not appearing.
    chartMsg.textContent = data.spy_error
      ? "SPY overlay unavailable: " + String(data.spy_error).slice(0, 80) : "";
    // Year-aware x labels: long ranges show the month + year, medium ranges
    // month + day, the week view a compact "Wed 10am" — so nothing jumbles.
    const spanDays = (points[points.length - 1].t - points[0].t) / 86400000;
    const fmtLabel = (t) => {
      const d = new Date(t);
      if (spanDays > 200) return d.toLocaleDateString(undefined, { month: "short", year: "2-digit" });
      if (spanDays > 8) return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
      const h = d.getHours();
      return d.toLocaleDateString(undefined, { weekday: "short" }) +
             " " + (h % 12 || 12) + (h < 12 ? "am" : "pm");
    };
    // Full date+time for the tooltip title, regardless of range.
    const fmtFull = (t) => new Date(t).toLocaleString(undefined,
      { month: "short", day: "numeric", year: "numeric",
        ...(spanDays <= 8 ? { hour: "numeric", minute: "2-digit" } : {}) });
    const labels = points.map((p) => fmtLabel(p.t));
    const fullLabels = points.map((p) => fmtFull(p.t));
    const values = points.map((p) => p.v);
    const spyValues = points.map((p) => (p.s !== undefined && p.s !== null ? p.s : null));

    // Drawdown stats for the loaded range.
    let peak = -Infinity, maxDd = 0;
    for (const v of values) {
      if (v > peak) peak = v;
      const dd = v / peak - 1;
      if (dd < maxDd) maxDd = dd;
    }
    const curDd = values[values.length - 1] / peak - 1;
    document.getElementById("chart-dd").textContent =
      `max drawdown (this range): ${(maxDd * 100).toFixed(2)}% · ` +
      `now ${(curDd * 100).toFixed(2)}% from peak` +
      (spyValues.some((s) => s != null) ? " · gray dashed = same $ in SPY" : "");

    if (portfolioChart) {
      portfolioChart.data.labels = labels;
      portfolioChart.$fullLabels = fullLabels;
      portfolioChart.data.datasets[0].data = values;
      portfolioChart.data.datasets[1].data = spyValues;
      portfolioChart.options.scales.x.ticks.maxTicksLimit = spanDays <= 8 ? 5 : 7;
      const _th = chartTheme();  // re-apply in case the system flipped light/dark
      portfolioChart.options.scales.x.ticks.color = _th.muted;
      portfolioChart.options.scales.y.ticks.color = _th.muted;
      portfolioChart.options.scales.y.grid.color = _th.grid;
      portfolioChart.options.plugins.legend.labels.color = _th.muted;
      portfolioChart.update();
      return;
    }
    portfolioChart = new Chart(chartCanvas, {
      type: "line",
      data: {
        labels,
        datasets: [
          {
            label: "Portfolio",
            data: values,
            borderColor: "#3ddc84",
            backgroundColor: "rgba(61,220,132,0.12)",
            borderWidth: 2,
            pointRadius: 0,
            pointHoverRadius: 5,
            tension: 0.15,
            fill: true,
          },
          {
            label: "Same $ in SPY",
            data: spyValues,
            borderColor: "#8a97a8",
            borderDash: [5, 4],
            borderWidth: 1.5,
            pointRadius: 0,
            pointHoverRadius: 4,
            tension: 0.15,
            fill: false,
          },
        ],
      },
      options: {
        responsive: true,
        // Hover ANYWHERE over the chart — snaps to the nearest date and shows
        // both lines. No need to land precisely on the line.
        interaction: { mode: "index", intersect: false, axis: "x" },
        hover: { mode: "index", intersect: false },
        plugins: {
          legend: { display: true, labels: { color: chartTheme().muted, boxWidth: 12,
            usePointStyle: true } },
          tooltip: {
            mode: "index", intersect: false,
            callbacks: {
              title: (items) => {
                const fl = portfolioChart && portfolioChart.$fullLabels;
                return fl && items.length ? fl[items[0].dataIndex] : "";
              },
              label: (item) => {
                const v = item.parsed.y;
                if (v == null) return null;
                return ` ${item.dataset.label}: ${money(v)}`;
              },
            },
          },
        },
        scales: {
          x: { ticks: { maxTicksLimit: 7, color: chartTheme().muted, maxRotation: 0,
                        autoSkip: true }, grid: { display: false } },
          y: {
            ticks: { color: chartTheme().muted, callback: (v) => money(v) },
            grid: { color: chartTheme().grid },
          },
        },
      },
    });
    portfolioChart.$fullLabels = fullLabels;
  } catch (err) {
    // Show the REAL reason instead of always blaming the server.
    chartMsg.textContent = "Chart error: " + (err && err.message ? err.message : err);
    console.error("portfolio chart:", err);
  }
}

rangeBtns.forEach((btn) =>
  btn.addEventListener("click", () => {
    rangeBtns.forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    loadPortfolioChart(btn.dataset.period);
  })
);

// ---------------- Today's Signal card ----------------
const signalBadge = document.getElementById("signal-badge");
const signalDetail = document.getElementById("signal-detail");

async function loadSignal() {
  try {
    signalBadge.textContent = "…";
    const res = await fetch(`/api/signal${acctQ()}`);
    if (!res.ok) {
      const e = await res.json().catch(() => ({}));
      signalBadge.textContent = "?";
      signalDetail.innerHTML = `<p class="empty">${e.detail || res.status}</p>`;
      return;
    }
    const d = await res.json();
    if (d.strategy === "rotation") {
      signalBadge.textContent = `targets · ${d.month}`;
      signalBadge.className = "change-pill up";
      signalDetail.innerHTML =
        `<div class="row-sub"><strong>holding:</strong> ` +
        Object.entries(d.targets).map(([s, w]) => `${s} ${(w * 100).toFixed(0)}%`).join(", ") +
        `</div><div class="row-sub"><strong>ranking:</strong> ` +
        d.ranking.map((r) => `${r.symbol} ${r.trailing_pct >= 0 ? "+" : ""}${r.trailing_pct}%`).join(" · ") +
        `</div><div class="row-sub">${d.computed_now ? "computed just now" : "locked for this month"} · rebalances monthly</div>`;
      return;
    }
    signalBadge.textContent = d.signal;
    signalBadge.className = "change-pill " + (d.signal === "LONG" ? "up" : "down");
    let html = "";
    if (d.branches) {
      html += Object.entries(d.branches)
        .map(([k, v]) => `<div class="row-sub">${v ? "🟢" : "⚪"} ${k}</div>`)
        .join("");
    }
    if (d.reasons) {
      html += d.reasons.map((r) => `<div class="row-sub">${r}</div>`).join("");
    }
    if (d.metrics) {
      html += `<div class="row-sub">vol20 ${d.metrics.vol20_ann_pct}% · RSI ${d.metrics.rsi14}</div>`;
    }
    const asOf = d.intraday
      ? `as of ${d.as_of} · intraday, not yet closed`
      : `as of ${d.as_of} close`;
    html += `<div class="row-sub">${asOf} · ${d.symbol} ${money(d.latest_close)}</div>`;
    signalDetail.innerHTML = html;
  } catch (err) {
    console.error(err);
  }
}

// ---------------- Account pills + add form ----------------
const accountPills = document.getElementById("account-pills");
const addAccountCard = document.getElementById("add-account-card");
const acctStrategySel = document.getElementById("acct-strategy");
const acctMsg = document.getElementById("acct-msg");

function renderAccountPills() {
  const pills = accountsCache.map((a) => `
    <button class="pill ${a.id === currentAccount ? "active" : ""} ${a.live ? "pill-live" : ""}"
            data-acct="${a.id}">
      ${a.name}${a.live ? ' <span class="live-badge">LIVE</span>' : ""}
      <span class="pill-sub">${a.strategy_label || "—"}</span>
    </button>`);
  pills.push(`<button class="pill pill-add" data-acct="__add"
                title="Add an account">+ Add</button>`);
  // Non-add account pills carry a hint that double/right-click manages them.
  accountPills.innerHTML = pills.join("").replace(
    /(<button class="pill (?!pill-add)[^"]*"[^>]*)>/g,
    '$1 title="Click to view · double-click or right-click to manage">');

  async function openAddForm() {
    if (!stratMeta) {
      try { const r = await fetch("/api/strategy"); if (r.ok) stratMeta = await r.json(); }
      catch (e) { /* form still opens; select stays empty */ }
    }
    if (stratMeta) {
      acctStrategySel.innerHTML = Object.entries(stratMeta.available)
        .map(([k, v]) => `<option value="${k}">${v.label}</option>`).join("");
    }
    addAccountCard.style.display = "";
  }

  function selectAccount(id) {
    currentAccount = id;
    manageCard.style.display = "none";   // switching accounts closes the manager
    renderAccountPills();
    refreshAll();
    loadPortfolioChart(chartPeriod);
    loadSignal();
    updateStrategyCard();
  }

  accountPills.querySelectorAll(".pill").forEach((p) => {
    const id = p.dataset.acct;
    // Single click = view that account (manager stays closed).
    p.addEventListener("click", () => {
      if (id === "__add") return openAddForm();
      selectAccount(id);
    });
    if (id === "__add") return;
    // Double-click OR right-click = open the manager for that account.
    const manage = (e) => {
      e.preventDefault();
      if (id !== currentAccount) selectAccount(id);
      openManageCard(id);
    };
    p.addEventListener("dblclick", manage);
    p.addEventListener("contextmenu", manage);
  });
}

async function loadAccounts() {
  try {
    const res = await fetch("/api/accounts");
    if (!res.ok) return;
    accountsCache = await res.json();
    if (!accountsCache.some((a) => a.id === currentAccount)) currentAccount = "primary";
    renderAccountPills();
  } catch (err) {
    console.error(err);
  }
}

document.getElementById("acct-cancel-btn").addEventListener("click", () => {
  addAccountCard.style.display = "none";
  acctMsg.textContent = "";
  // Reset the form back to a safe default (paper, no live confirmation left over).
  const m = document.getElementById("acct-mode");
  if (m) m.value = "paper";
  const lw = document.getElementById("live-warning");
  if (lw) lw.style.display = "none";
  const lc = document.getElementById("acct-live-confirm");
  if (lc) lc.value = "";
});

// Reveal the red GO-LIVE confirmation only when Live is chosen.
const acctModeSel = document.getElementById("acct-mode");
const liveWarning = document.getElementById("live-warning");
acctModeSel.addEventListener("change", () => {
  liveWarning.style.display = acctModeSel.value === "live" ? "" : "none";
});

document.getElementById("acct-add-btn").addEventListener("click", async () => {
  const btn = document.getElementById("acct-add-btn");
  const mode = acctModeSel.value;
  const liveConfirm = (document.getElementById("acct-live-confirm").value || "").trim();
  // Extra client-side gate; the server enforces the same phrase independently.
  if (mode === "live" && liveConfirm.toUpperCase() !== "GO LIVE") {
    acctMsg.textContent = "type GO LIVE to confirm a real-money account";
    return;
  }
  if (mode === "live" &&
      !window.confirm("Add a REAL-MONEY live account? It will trade real funds automatically.")) {
    return;
  }
  btn.disabled = true;
  acctMsg.textContent = "verifying keys with Alpaca…";
  try {
    const res = await fetch("/api/accounts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: document.getElementById("acct-name").value,
        api_key: document.getElementById("acct-key").value,
        secret_key: document.getElementById("acct-secret").value,
        strategy: acctStrategySel.value,
        mode: mode,
        live_confirm: liveConfirm,
      }),
    });
    const body = await res.json().catch(() => ({}));
    if (res.ok) {
      acctMsg.textContent = "added ✓ — starts trading at the next scheduled run";
      document.getElementById("acct-key").value = "";
      document.getElementById("acct-secret").value = "";
      document.getElementById("acct-name").value = "";
      await loadAccounts();
      setTimeout(() => { addAccountCard.style.display = "none"; acctMsg.textContent = ""; }, 2500);
    } else {
      acctMsg.textContent = "rejected: " + (body.detail || res.status);
    }
  } catch (err) {
    acctMsg.textContent = "failed — server unreachable";
  } finally {
    btn.disabled = false;
  }
});

// ---------------- Manage account (rename / delete) ----------------
const manageCard = document.getElementById("manage-account-card");
const renameInput = document.getElementById("rename-input");
const renameBtn = document.getElementById("rename-btn");
const manageMsg = document.getElementById("manage-msg");
const deleteConfirm = document.getElementById("delete-confirm");
const deleteBtn = document.getElementById("delete-btn");

// Explicitly open the manager for an account (double/right-click gesture).
// Any account can be RENAMED, including Main. Only the Main (.env) base
// account can't be deleted — the delete zone is hidden for it.
function openManageCard(id) {
  const a = accountsCache.find((x) => x.id === id);
  if (!a) { manageCard.style.display = "none"; return; }
  manageCard.style.display = "";
  renameInput.value = a.name;
  manageMsg.textContent = "";
  deleteConfirm.value = "";
  deleteBtn.disabled = true;
  const isPrimary = id === "primary";
  document.getElementById("delete-zone").style.display = isPrimary ? "none" : "";
  document.getElementById("primary-note").style.display = isPrimary ? "" : "none";
  manageCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

// Delete stays disabled until the typed name EXACTLY matches (client-side
// gate; the server re-checks the same thing, so it's enforced twice).
deleteConfirm.addEventListener("input", () => {
  const a = accountsCache.find((x) => x.id === currentAccount);
  deleteBtn.disabled = !a || deleteConfirm.value.trim() !== a.name;
});

renameBtn.addEventListener("click", async () => {
  renameBtn.disabled = true;
  manageMsg.textContent = "renaming…";
  try {
    const res = await fetch(`/api/accounts/${currentAccount}/rename`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: renameInput.value }),
    });
    const body = await res.json().catch(() => ({}));
    if (res.ok) {
      manageMsg.textContent = "renamed ✓";
      await loadAccounts();
    } else {
      manageMsg.textContent = "error: " + (body.detail || res.status);
    }
  } catch (e) {
    manageMsg.textContent = "failed — server unreachable";
  } finally {
    renameBtn.disabled = false;
  }
});

deleteBtn.addEventListener("click", async () => {
  deleteBtn.disabled = true;
  manageMsg.textContent = "deleting…";
  try {
    const res = await fetch(`/api/accounts/${currentAccount}/delete`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm_name: deleteConfirm.value.trim() }),
    });
    const body = await res.json().catch(() => ({}));
    if (res.ok) {
      currentAccount = "primary";  // fall back to Main after deletion
      manageCard.style.display = "none";
      await loadAccounts();
      refreshAll();
      loadPortfolioChart(chartPeriod);
      loadSignal();
      updateStrategyCard();
    } else {
      manageMsg.textContent = "error: " + (body.detail || res.status);
      deleteBtn.disabled = false;
    }
  } catch (e) {
    manageMsg.textContent = "failed — server unreachable";
    deleteBtn.disabled = false;
  }
});

// Strategy card follows the selected account: primary uses the audited
// set_active path; added accounts use their per-account endpoint.
function updateStrategyCard() {
  if (currentAccount === "primary") {
    loadStrategy();
    return;
  }
  const a = accountsCache.find((x) => x.id === currentAccount);
  if (!a || !stratMeta) return;
  stratActive.textContent =
    `${a.name}: ${a.strategy_effective} ${JSON.stringify(a.params_effective || {})}`;
  stratSelect.innerHTML = Object.entries(stratMeta.available)
    .map(([k, v]) =>
      `<option value="${k}" ${k === a.strategy_effective ? "selected" : ""}>${v.label}</option>`)
    .join("");
  renderParamInputs(a.strategy_effective, a.params_effective);
}

async function refreshAll() {
  try {
    await Promise.all([loadAccount(), loadPositions(), loadOrders()]);
    dot.className = "dot dot-ok";
    lastUpdated.textContent = "Updated " + new Date().toLocaleTimeString();
  } catch (err) {
    dot.className = "dot dot-error";
    accountMode.textContent = "Connection error — check server / API keys";
    console.error(err);
  }
}

// ---------------- Chat ----------------
const chatMessages = document.getElementById("chat-messages");
const chatInput = document.getElementById("chat-input");
const chatSendBtn = document.getElementById("chat-send-btn");
const chatClearBtn = document.getElementById("chat-clear-btn");

function renderChat(history) {
  // A server with no Claude key returns an object, not an array — treat that
  // the same as an empty conversation instead of throwing on .map.
  if (!Array.isArray(history)) history = [];
  if (!history.length) {
    chatMessages.innerHTML =
      '<p class="empty">Ask about your strategies, positions, or ideas.</p>';
    return;
  }
  chatMessages.innerHTML = history
    .map((m) => `<div class="bubble ${m.role}">${mdToHtml(m.content)}</div>`)
    .join("");
  chatMessages.scrollTop = chatMessages.scrollHeight;
}

async function loadChat() {
  try {
    const res = await fetch("/api/chat");
    if (res.ok) renderChat(await res.json());
  } catch (err) {
    console.error(err);
  }
}

async function sendChat() {
  const message = chatInput.value.trim();
  if (!message) return;
  chatInput.value = "";
  chatSendBtn.disabled = true;
  chatMessages.innerHTML +=
    `<div class="bubble user">${mdToHtml(message)}</div>` +
    '<div class="bubble assistant thinking">…</div>';
  chatMessages.scrollTop = chatMessages.scrollHeight;
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      chatMessages.querySelector(".thinking").outerHTML =
        `<div class="bubble assistant">⚠ ${err.detail || "failed"}</div>`;
    } else {
      await loadChat();
    }
  } catch (err) {
    chatMessages.querySelector(".thinking").outerHTML =
      '<div class="bubble assistant">⚠ Server unreachable.</div>';
  } finally {
    chatSendBtn.disabled = false;
    chatInput.focus();
  }
}

chatSendBtn.addEventListener("click", sendChat);
chatInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") sendChat();
});
chatClearBtn.addEventListener("click", async () => {
  await fetch("/api/chat/clear", { method: "POST" });
  loadChat();
});

// ---------------- Live clock (ET = market time) ----------------
const liveClockEl = document.getElementById("live-clock");

function tickClock() {
  liveClockEl.textContent = new Date().toLocaleTimeString("en-US", {
    timeZone: "America/New_York",
    hour: "numeric", minute: "2-digit", second: "2-digit",
  }) + " ET";
}
tickClock();
setInterval(tickClock, 1000);

// ---------------- Market clock ----------------
const marketStatusEl = document.getElementById("market-status");
let marketSession = "closed";  // open / pre-market / after-hours / closed

async function loadClock() {
  try {
    const res = await fetch("/api/clock");
    if (!res.ok) return;
    const c = await res.json();
    const fmt = (iso) => {
      const d = new Date(iso);
      const t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
      return d.toDateString() === new Date().toDateString()
        ? t
        : d.toLocaleDateString([], { weekday: "short" }) + " " + t;
    };
    marketSession = c.session || (c.is_open ? "open" : "closed");
    if (c.session === "open" || c.is_open) {
      marketStatusEl.textContent = "OPEN · closes " + fmt(c.next_close);
      marketStatusEl.className = "market-pill open";
    } else if (c.session === "pre-market") {
      marketStatusEl.textContent = "PRE-MARKET · opens " + fmt(c.next_open);
      marketStatusEl.className = "market-pill premarket";
    } else if (c.session === "after-hours") {
      marketStatusEl.textContent = "AFTER-HOURS";
      marketStatusEl.className = "market-pill premarket";
    } else {
      marketStatusEl.textContent = "CLOSED · opens " + fmt(c.next_open);
      marketStatusEl.className = "market-pill closed";
    }
  } catch (err) {
    console.error(err);
  }
}

// ---------------- Tabs ----------------
document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) =>
      b.classList.toggle("active", b === btn));
    document.querySelectorAll("[data-tab]").forEach((sec) =>
      sec.classList.toggle("hidden", sec.dataset.tab !== btn.dataset.target));
    if (btn.dataset.target === "chat" && FEATURES.ai) chatInput.focus();
    if (btn.dataset.target === "system") loadSystem();
    if (btn.dataset.target === "research" && FEATURES.research) loadResearch();
  });
});

// ---------------- Collapsible cards (Today's Signal, Strategy) ----------------
// Click the card header to fold its body away. The choice is remembered per
// card in localStorage (guarded — never breaks the page if storage is off).
document.querySelectorAll(".collapsible").forEach((card) => {
  const toggle = card.querySelector(".collapse-toggle");
  if (!toggle) return;
  const key = "ace-collapse:" + (card.dataset.collapse || "");
  try { if (localStorage.getItem(key) === "1") card.classList.add("collapsed"); } catch (e) {}
  toggle.addEventListener("click", () => {
    card.classList.toggle("collapsed");
    try {
      localStorage.setItem(key, card.classList.contains("collapsed") ? "1" : "0");
    } catch (e) { /* private mode / storage disabled — fold still works, just isn't remembered */ }
  });
});

// ---------------- Kill switch ----------------
const tradingStatusEl = document.getElementById("trading-status");
const killBtn = document.getElementById("kill-btn");
let tradingPaused = null;
let killArmed = false;

let pauseDetail = null;

function renderKillSwitch() {
  if (tradingPaused === null) return;
  let label = "ACTIVE";
  if (tradingPaused) {
    label = "PAUSED";
    if (pauseDetail && pauseDetail.resume_at) {
      const t = new Date(pauseDetail.resume_at);
      label = "PAUSED until " + t.toLocaleString([], {
        weekday: "short", hour: "numeric", minute: "2-digit" });
    }
  }
  tradingStatusEl.textContent = label;
  tradingStatusEl.className = "change-pill " + (tradingPaused ? "down" : "up");
  if (tradingPaused) {
    killBtn.textContent = "Resume trading";
    killBtn.className = "small-btn";
  } else {
    killBtn.textContent = killArmed ? "Tap again to confirm" : "Pause trading";
    killBtn.className = "small-btn danger";
  }
}

async function loadTradingStatus() {
  try {
    const res = await fetch("/api/trading/status");
    if (!res.ok) return;
    const data = await res.json();
    tradingPaused = data.paused;
    pauseDetail = data.info;
    killArmed = false;
    renderKillSwitch();
  } catch (err) {
    console.error(err);
  }
}

killBtn.addEventListener("click", async () => {
  if (tradingPaused === null) return;
  if (tradingPaused) {
    await fetch("/api/trading/resume", { method: "POST" });
  } else if (!killArmed) {
    killArmed = true;
    renderKillSwitch();
    setTimeout(() => { killArmed = false; renderKillSwitch(); }, 4000);
    return;
  } else {
    await fetch("/api/trading/pause", { method: "POST" });
  }
  await loadTradingStatus();
});

// ---------------- Sell All (manual liquidation) ----------------
const liquidateBtn = document.getElementById("liquidate-btn");
const liquidateMsg = document.getElementById("liquidate-msg");
liquidateBtn.addEventListener("click", async () => {
  const acct = accountsCache.find((x) => x.id === currentAccount);
  const label = acct ? acct.name : "this account";
  const isLive = acct && acct.live;
  const warn = `Sell ALL positions in "${label}" right now and PAUSE trading?\n\n`
    + (isLive ? "⚠ This is a REAL-MONEY (LIVE) account — real positions will be sold.\n\n" : "")
    + "This places market sell orders immediately. It does not undo.";
  if (!window.confirm(warn)) return;
  // Live accounts get a second, typed gate.
  if (isLive) {
    const typed = window.prompt('Type "SELL ALL" to confirm liquidating a LIVE account:');
    if (!typed || typed.trim().toUpperCase() !== "SELL ALL") {
      liquidateMsg.textContent = "cancelled — confirmation text did not match";
      return;
    }
  }
  liquidateBtn.disabled = true;
  liquidateMsg.textContent = "selling all positions…";
  try {
    const res = await fetch(`/api/accounts/${currentAccount}/liquidate`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: "SELL ALL" }),
    });
    const body = await res.json().catch(() => ({}));
    if (res.ok) {
      const n = (body.closed || []).length;
      const errs = (body.errors || []);
      liquidateMsg.textContent = `sold ${n} position(s); trading paused`
        + (errs.length ? ` · issues: ${errs.join("; ")}` : "");
      await loadTradingStatus();
      refreshAll();
    } else {
      liquidateMsg.textContent = "failed: " + (body.detail || res.status);
    }
  } catch (e) {
    liquidateMsg.textContent = "failed — server unreachable";
  } finally {
    liquidateBtn.disabled = false;
  }
});

// ---------------- Strategy selector ----------------
const stratSelect = document.getElementById("strategy-select");
const stratActive = document.getElementById("strategy-active");
const stratDesc = document.getElementById("strategy-desc");
const paramInputs = document.getElementById("param-inputs");
const stratApply = document.getElementById("strategy-apply");
const stratMsg = document.getElementById("strategy-msg");
let stratMeta = null;

function renderParamInputs(key, currentParams) {
  const spec = stratMeta.available[key].params;
  stratDesc.textContent = stratMeta.available[key].description;
  paramInputs.innerHTML = Object.entries(spec)
    .map(([name, s]) => {
      const val = (currentParams && currentParams[name]) ?? s.default;
      return `<label class="param-label">${name}
        <input type="number" class="param-input" data-param="${name}"
               value="${val}" min="${s.min}" max="${s.max}"></label>`;
    })
    .join("");
}

async function loadStrategy() {
  try {
    const res = await fetch("/api/strategy");
    if (!res.ok) return;
    stratMeta = await res.json();
    const act = stratMeta.active;
    stratActive.textContent =
      `active: ${act.strategy} ${JSON.stringify(act.params)} on ${act.symbols.join(",")}`;
    stratSelect.innerHTML = Object.entries(stratMeta.available)
      .map(([k, v]) =>
        `<option value="${k}" ${k === act.strategy ? "selected" : ""}>${v.label}</option>`)
      .join("");
    renderParamInputs(act.strategy, act.params);
  } catch (err) {
    console.error(err);
  }
}

stratSelect.addEventListener("change", () =>
  renderParamInputs(stratSelect.value, null));

stratApply.addEventListener("click", async () => {
  const params = {};
  paramInputs.querySelectorAll(".param-input").forEach((inp) => {
    params[inp.dataset.param] = Number(inp.value);
  });
  stratApply.disabled = true;
  stratMsg.textContent = "applying…";
  try {
    const url = currentAccount === "primary"
      ? "/api/strategy"
      : `/api/accounts/${currentAccount}/strategy`;
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ strategy: stratSelect.value, params }),
    });
    if (res.ok) {
      stratMsg.textContent = "saved — effective next trading run";
      if (currentAccount === "primary") await loadStrategy();
      else { await loadAccounts(); updateStrategyCard(); }
    } else {
      const err = await res.json().catch(() => ({}));
      stratMsg.textContent = "rejected: " + (err.detail || res.status);
    }
  } catch (err) {
    stratMsg.textContent = "failed — server unreachable";
  } finally {
    stratApply.disabled = false;
  }
});

// ---------------- Research tab ----------------
const researchProgress = document.getElementById("research-progress");
const researchChampions = document.getElementById("research-champions");
const researchLeaderboard = document.getElementById("research-leaderboard");

function fmtGenome(g) {
  // GP genomes carry a human-readable rule; template genomes carry params.
  if (g.genome && g.genome.rule) return "GP: " + g.genome.rule;
  if (g.rule) return "GP: " + g.rule;
  const p = g.genome || {};
  const parts = Object.entries(p).map(([k, v]) => `${k}=${v}`).join(" ");
  return `${g.family}: ${parts}`;
}

async function loadResearch() {
  try {
    const res = await fetch("/api/research");
    if (!res.ok) return;
    const d = await res.json();
    if (d.status) {
      researchProgress.textContent = "idle";
      researchLeaderboard.innerHTML = `<p class="empty">${d.status}</p>`;
      researchChampions.innerHTML = "";
      return;
    }
    researchProgress.textContent =
      `${d.genomes_evaluated || 0} tested · gen ${d.generation || 0}`;
    researchProgress.className = "change-pill up";

    const champs = d.champions || [];
    researchChampions.innerHTML = champs.length
      ? `<div class="research-confirmed"><strong>✓ ${champs.length} confirmed
         champion(s)</strong>${champs.slice(0, 5).map((c) =>
          `<div class="sys-row"><span>${fmtGenome(c)}</span>
           <span class="row-sub">lockbox ${c.lockbox_cagr != null ? c.lockbox_cagr : "?"}%
           · p25 ${c.lockbox_p25 != null ? c.lockbox_p25 : "?"}%</span></div>`
        ).join("")}</div>`
      : `<p class="row-sub" style="color:var(--muted)">No confirmed champions yet —
         the bar (beat market out-of-sample + on holdout) is deliberately hard.</p>`;

    const lb = d.leaderboard || [];
    researchLeaderboard.innerHTML = lb.length
      ? lb.map((g) => {
          const sel = g.sel_p25 != null ? g.sel_p25 : g.fitness;
          const val = g.val_p25;
          const lock = g.lockbox_checked ? (g.lockbox_p25 + "%") : "not tested";
          // overfit = strong in training, weak in validation
          const overfit = val != null && sel != null && val < sel - 4;
          const tag = g.confirmed ? " ✓ CONFIRMED"
            : overfit ? " ⚠ overfit" : g.promising ? " • promising" : "";
          return `<div class="research-item">
            <div class="research-genome">${fmtGenome(g)}${tag}</div>
            <div class="row-sub">train ${sel != null ? sel.toFixed(1) + "%" : "?"}
            &nbsp;→&nbsp; validate ${val != null ? val.toFixed(1) + "%" : "?"}
            &nbsp;→&nbsp; lockbox ${lock}</div></div>`;
        }).join("")
      : '<p class="empty">No strategies scored yet.</p>';
  } catch (err) {
    console.error(err);
  }
}

// ---------------- System tab ----------------
const sysNext = document.getElementById("sys-next");
const sysSchedule = document.getElementById("sys-schedule");
const sysJobs = document.getElementById("sys-jobs");
const sysNotifs = document.getElementById("sys-notifs");

const JOB_LABELS = {
  premarket: "Pre-market brief", morning: "Morning push",
  trader: "Trade run", analyst: "Analyst report", night: "Night brain",
  evolver: "Evolver research",
};

function nextScheduled(schedule) {
  // Find the next weekday schedule slot in ET relative to now.
  const nowET = new Date(new Date().toLocaleString("en-US", { timeZone: "America/New_York" }));
  let best = null;
  for (let d = 0; d < 5; d++) {
    for (const s of schedule) {
      const [h, m] = s.time_et.split(":").map(Number);
      const cand = new Date(nowET);
      cand.setDate(cand.getDate() + d);
      cand.setHours(h, m, 0, 0);
      const day = cand.getDay();
      if (day === 0 || day === 6) continue;       // skip weekends
      if (cand <= nowET) continue;
      if (!best || cand < best.when) best = { when: cand, job: s.job };
    }
  }
  return best;
}

async function loadSystem() {
  try {
    const res = await fetch("/api/system");
    if (!res.ok) {
      sysJobs.innerHTML =
        `<p class="empty">System API not available (status ${res.status}). ` +
        `Restart the server to enable this tab.</p>`;
      return;
    }
    const s = await res.json();

    const nxt = nextScheduled(s.schedule);
    if (nxt) {
      const mins = Math.round((nxt.when - new Date(
        new Date().toLocaleString("en-US", { timeZone: "America/New_York" }))) / 60000);
      const when = mins < 60 ? `${mins} min` :
        mins < 1440 ? `${Math.round(mins / 60)} hr` : `${Math.round(mins / 1440)} d`;
      sysNext.textContent = `${nxt.job} · in ${when}`;
      sysNext.className = "change-pill up";
    }
    sysSchedule.innerHTML =
      (s.build ? `<div class="sys-row"><span>Server build</span>
        <span class="row-sub">${s.build}</span></div>` : "") +
      s.schedule.map((x) =>
      `<div class="sys-row"><span>${x.time_et} ET ${x.days}</span>
       <span class="row-sub">${x.job}</span></div>`).join("");

    const r = s.research || {};
    if (r.genomes_evaluated != null || r.confirmed_champions != null) {
      sysSchedule.innerHTML +=
        `<div class="sys-row"><span>Research engine</span>
         <span class="row-sub">${r.genomes_evaluated || 0} strategies tested · ` +
        `${r.confirmed_champions || 0} confirmed</span></div>`;
    }

    sysJobs.innerHTML = Object.entries(s.last_runs).map(([job, info]) => {
      if (!info) return `<div class="sys-row"><span>${JOB_LABELS[job] || job}</span>
        <span class="row-sub">not run yet</span></div>`;
      const when = new Date(info.mtime * 1000).toLocaleString();
      // Only flag REAL failures — a Python traceback or an actual exception
      // line — not the words "failed/failures/error" appearing in normal
      // report CONTENT (e.g. "3 backtest failures"). That false-positive was
      // painting healthy jobs red.
      const failed = info.tail.some((l) =>
        /traceback \(most recent call last\)/i.test(l) ||
        /(^|\s)\w*(Error|Exception):/.test(l) ||
        /^\s*(error|fatal)\b/i.test(l));
      return `<div class="sys-row"><span>${JOB_LABELS[job] || job}
        <span class="sys-dot ${failed ? "bad" : "ok"}"></span></span>
        <span class="row-sub">${when}</span></div>`;
    }).join("");

    // Heartbeat liveness — green if it pinged within ~3× its interval, else red.
    const hb = s.heartbeat;
    if (hb && hb.at) {
      const ageSec = (Date.now() - new Date(hb.at).getTime()) / 1000;
      const stale = ageSec > Math.max(180, (hb.interval_sec || 30) * 3);
      const ago = ageSec < 90 ? `${Math.round(ageSec)}s ago`
        : ageSec < 5400 ? `${Math.round(ageSec / 60)} min ago`
        : `${Math.round(ageSec / 3600)} hr ago`;
      sysJobs.innerHTML =
        `<div class="sys-row"><span>Heartbeat
          <span class="sys-dot ${stale ? "bad" : "ok"}"></span></span>
          <span class="row-sub">last ping ${ago}</span></div>` + sysJobs.innerHTML;
    } else {
      sysJobs.innerHTML =
        `<div class="sys-row"><span>Heartbeat</span>
          <span class="row-sub">not configured / no ping yet</span></div>` + sysJobs.innerHTML;
    }

    if (s.recent_notifications && s.recent_notifications.length) {
      sysNotifs.innerHTML = s.recent_notifications.slice().reverse().map((n) =>
        `<div class="sys-row"><span class="row-sub">${
          new Date(n.at).toLocaleString()}</span><span>${
          (n.message || "").slice(0, 90)}</span></div>`).join("");
    }
  } catch (err) {
    sysJobs.innerHTML = '<p class="empty">Could not load system status.</p>';
    console.error(err);
  }
}

refreshBtn.addEventListener("click", refreshAll);
refreshAll();
loadTradingStatus(); // kill switch state
loadClock();         // market open/closed in header
loadStrategy();      // strategy selector
loadSystem();        // system status tab
loadPortfolioChart(); // portfolio progress chart
loadAccounts();      // multi-account switcher pills
loadSignal();        // today's signal card

// Feature-dependent loads wait for the flags, so a build without the research
// engines or without a Claude key never fires a request that can only 404/503.
applyFeatures().then(() => {
  if (FEATURES.ai) {
    loadAnalysis();  // show the latest saved report on page load
    loadChat();      // restore the saved conversation
  }
  if (FEATURES.research) {
    loadResearch();                    // research leaderboard
    setInterval(loadResearch, 45000);  // live while the Evolver runs
  }
});

setInterval(loadTradingStatus, 30000);
setInterval(() => loadPortfolioChart(chartPeriod), 5 * 60000); // refresh chart every 5 min
setInterval(loadSignal, 5 * 60000); // signal recheck every 5 min (hits data API)
setInterval(loadClock, 60000);
setInterval(loadSystem, 60000);
setInterval(refreshAll, 30000); // auto-refresh every 30 seconds
