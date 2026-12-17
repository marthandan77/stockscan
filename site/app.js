const DATA_URL = "./data/candidates.json";
const EXCHANGE_META = {
  US: { currency: "USD", symbol: "$" },
  SGX: { currency: "SGD", symbol: "S$" },
  KLSE: { currency: "MYR", symbol: "RM" },
  IDX: { currency: "IDR", symbol: "Rp" },
};
const state = { data: null, candidates: [], filtered: [], applied: null, sortKey: "score", sortDir: -1, chart: null };
const $ = (id) => document.getElementById(id);
const filterIds = ["exchange", "min-price", "max-price", "min-volatility", "max-volatility", "min-turnover"];

function fmt(value, digits = 2) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
  return Number(value).toLocaleString(undefined, { maximumFractionDigits: digits });
}
function money(value, currency, compact = false) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
  const options = compact ? { notation: "compact", maximumFractionDigits: 1 } : { maximumFractionDigits: 2 };
  try { return `${currency || ""} ${Number(value).toLocaleString(undefined, options)}`.trim(); }
  catch { return `${currency || ""} ${fmt(value)}`.trim(); }
}
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
}
function inputNumber(id) { const raw = $(id).value; return raw === "" ? null : Number(raw); }
function dailyVolatility(candidate) {
  const history = candidate.history_20d || [];
  const values = history.map((bar) => Number(bar.close) > 0 ? (Number(bar.high) - Number(bar.low)) / Number(bar.close) * 100 : NaN).filter(Number.isFinite);
  if (values.length) return values.reduce((sum, value) => sum + value, 0) / values.length;
  return Number(candidate.price) > 0 ? Number(candidate.avg_intraday_range) / Number(candidate.price) * 100 : null;
}

function renderStatus(data) {
  const date = data.updated_at ? new Date(data.updated_at) : null;
  const formatted = date && !Number.isNaN(date.getTime()) ? date.toLocaleString() : (data.updated_at || "No scan yet");
  $("updated-at").textContent = formatted;
  $("data-age").textContent = `Latest market scan: ${formatted}`;
  $("stat-markets").textContent = date && !Number.isNaN(date.getTime()) ? date.toLocaleDateString() : "—";
  $("scan-status").textContent = data.scan_status === "stale" ? "Showing last successful daily scan" :
    data.scan_status === "ok" ? "Daily candidate data ready" : data.scan_status === "empty" ? "Latest scan found no candidates" : "Waiting for first scan";
}

function setExchangeDefaults() {
  const code = $("exchange").value;
  const market = state.data?.exchanges?.[code];
  const fallback = EXCHANGE_META[code];
  const currency = market?.currency || fallback?.currency || "local";
  $("currency-label").textContent = currency;
  $("currency-label-max").textContent = currency;
  $("turnover-currency").textContent = currency;
  if (market) {
    $("min-price").value = market.price_min ?? "";
    $("max-price").value = market.price_max ?? "";
  } else {
    $("min-price").value = "";
    $("max-price").value = "";
  }
}

function applySearch() {
  const exchange = $("exchange").value;
  if (!exchange) {
    $("empty-title").textContent = "Choose a stock exchange";
    $("empty-message").textContent = "Select an exchange before searching its candidates.";
    $("search-hint").textContent = "Choose a stock exchange and set your price and daily volatility bands.";
    $("candidate-rows").innerHTML = "";
    $("empty-state").hidden = false;
    $("result-count").textContent = "0";
    $("showing-count").textContent = "No search run";
    $("stat-count").textContent = "—";
    $("stat-volatility").textContent = "—";
    $("stat-range").textContent = "—";
    state.filtered = [];
    state.applied = null;
    return;
  }
  state.applied = {
    exchange,
    minPrice: inputNumber("min-price"), maxPrice: inputNumber("max-price"),
    minVolatility: inputNumber("min-volatility"), maxVolatility: inputNumber("max-volatility"),
    minTurnover: inputNumber("min-turnover"),
  };
  const f = state.applied;
  const list = state.candidates.filter((candidate) => {
    if (candidate.exchange !== f.exchange) return false;
    if (f.minPrice !== null && Number(candidate.price) < f.minPrice) return false;
    if (f.maxPrice !== null && Number(candidate.price) > f.maxPrice) return false;
    if (f.minTurnover !== null && Number(candidate.avg_turnover) < f.minTurnover) return false;
    const volatility = dailyVolatility(candidate);
    if (f.minVolatility !== null && (volatility === null || volatility < f.minVolatility)) return false;
    if (f.maxVolatility !== null && (volatility === null || volatility > f.maxVolatility)) return false;
    return true;
  }).map((candidate) => ({ ...candidate, volatility_pct: dailyVolatility(candidate) }));
  state.filtered = list;
  renderResults();
}

function renderResults() {
  const list = state.filtered.slice();
  const key = state.sortKey;
  list.sort((a, b) => {
    const av = a[key], bv = b[key];
    if (av == null) return bv == null ? 0 : 1;
    if (bv == null) return -1;
    return (typeof av === "string" ? av.localeCompare(bv) : Number(av) - Number(bv)) * state.sortDir;
  });
  const currency = EXCHANGE_META[state.applied?.exchange]?.currency || "";
  $("result-count").textContent = list.length;
  $("showing-count").textContent = `${list.length} candidate${list.length === 1 ? "" : "s"} · ${state.applied?.exchange || ""}`;
  $("empty-state").hidden = list.length > 0;
  $("empty-title").textContent = "No matches in this scan";
  $("empty-message").textContent = state.data?.scan_status === "stale"
    ? "The latest scheduled market scan was stale. Try a wider range after fresh data is published."
    : "Try widening the price or daily volatility range.";
  $("candidate-rows").innerHTML = list.map(rowHtml).join("");
  $("stat-count").textContent = list.length;
  const volatilities = list.map((candidate) => candidate.volatility_pct).filter(Number.isFinite).sort((a, b) => a - b);
  const ranges = list.map((candidate) => Number(candidate.avg_intraday_range)).filter(Number.isFinite).sort((a, b) => a - b);
  const median = (items) => items.length ? items[Math.floor(items.length / 2)] : null;
  $("stat-volatility").textContent = median(volatilities) === null ? "—" : `${fmt(median(volatilities), 2)}%`;
  $("stat-range").textContent = median(ranges) === null ? "—" : money(median(ranges), currency);
  const snapshotDate = state.data?.updated_at ? new Date(state.data.updated_at).toLocaleDateString() : "latest data";
  $("search-hint").textContent = `Found ${list.length} matches from the ${state.applied.exchange} daily scan · data ${snapshotDate}.`;
  document.querySelectorAll("th button[data-sort]").forEach((button) => {
    button.querySelector("i").textContent = button.dataset.sort === key ? (state.sortDir === 1 ? "↑" : "↓") : "";
  });
}

function rowHtml(candidate) {
  const currency = candidate.currency;
  return `<tr data-ticker="${escapeHtml(candidate.ticker)}" data-exchange="${escapeHtml(candidate.exchange)}">
    <td>${escapeHtml(candidate.ticker)}<span class="ticker-sub">${escapeHtml(candidate.name)}</span></td>
    <td>${money(candidate.price, currency)}</td>
    <td class="positive">${money(candidate.avg_intraday_range, currency)}</td>
    <td>${fmt(candidate.volatility_pct)}%</td>
    <td>${money(candidate.avg_turnover, currency, true)}</td>
    <td><span class="grade grade-${escapeHtml(candidate.grade)}">${escapeHtml(candidate.grade)}</span></td>
    <td class="score">${fmt(candidate.score, 1)}</td></tr>`;
}

function showDetails(candidate) {
  if (!candidate) return;
  $("detail-title").textContent = `${candidate.ticker} · ${candidate.name}`;
  $("detail-exchange").textContent = `${candidate.exchange_name || candidate.exchange} · ${candidate.currency} · ${candidate.source || "daily data"}`;
  const summary = [
    ["Last price", money(candidate.price, candidate.currency)],
    ["Typical daily range", money(candidate.avg_intraday_range, candidate.currency)],
    ["Daily volatility (20 sessions)", `${fmt(candidate.volatility_pct)}%`],
    ["Average daily turnover", money(candidate.avg_turnover, candidate.currency, true)],
    ["Scanner quality", `${candidate.grade} · ${fmt(candidate.score, 1)} / 100`],
    ["Sector", candidate.sector || "Unavailable"],
  ];
  $("detail-summary").innerHTML = summary.map(([label, value]) => `<div class="detail-cell"><span>${escapeHtml(label)}</span><b>${escapeHtml(value)}</b></div>`).join("");
  $("detail-note").textContent = `Last completed bar: ${candidate.last_bar_date || "not provided"}. Daily volatility is the 20-session mean of (high − low) / close. The range is historical, not a guaranteed capturable move.`;
  const history = candidate.history_20d || [];
  if (state.chart) state.chart.destroy();
  if (window.Chart && history.length) {
    state.chart = new Chart($("history-chart"), { type: "bar", data: { labels: history.map((bar) => bar.date.slice(5)), datasets: [
      { type: "bar", label: "Daily high-low range", data: history.map((bar) => [bar.low, bar.high]), backgroundColor: "#49d5a166", borderColor: "#49d5a1", borderWidth: 1, borderRadius: 2 },
      { type: "line", label: "Close", data: history.map((bar) => bar.close), borderColor: "#91b9ff", backgroundColor: "#91b9ff", pointRadius: 1.5, borderWidth: 1.5, tension: .2 },
    ] }, options: { responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { labels: { color: "#a7b8ca", boxWidth: 9, font: { size: 10 } } } }, scales: { x: { ticks: { color: "#7489a0", maxTicksLimit: 10 }, grid: { color: "#203047" } }, y: { ticks: { color: "#7489a0" }, grid: { color: "#203047" } } } } });
  }
  $("detail-dialog").showModal();
}

function exportCsv() {
  const columns = ["ticker", "name", "exchange", "currency", "price", "avg_intraday_range", "volatility_pct", "avg_turnover", "grade", "score", "last_bar_date"];
  const quote = (value) => `"${String(value ?? "").replaceAll('"', '""')}"`;
  const csv = [columns.join(","), ...state.filtered.map((row) => columns.map((key) => quote(row[key])).join(","))].join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const anchor = document.createElement("a"); anchor.href = url; anchor.download = "volatility-candidates.csv"; anchor.click(); URL.revokeObjectURL(url);
}

async function init() {
  try {
    const response = await fetch(DATA_URL, { cache: "no-store" });
    if (!response.ok) throw new Error(`Could not load candidate data (${response.status})`);
    state.data = await response.json();
    state.candidates = (Array.isArray(state.data.candidates) ? state.data.candidates : []).map((candidate) => ({ ...candidate, volatility_pct: dailyVolatility(candidate) }));
    renderStatus(state.data);
  } catch (error) {
    $("scan-status").textContent = "Unable to load candidate data";
    $("empty-message").textContent = error.message;
  }
  $("exchange").addEventListener("change", () => {
    setExchangeDefaults();
    // Show the cached exchange results as soon as a market is selected. The Search
    // button remains useful after the user edits price, volatility, or liquidity bands.
    applySearch();
  });
  $("search-candidates").addEventListener("click", applySearch);
  $("reset-filters").addEventListener("click", () => {
    filterIds.forEach((id) => { if (id !== "exchange") $(id).value = ""; });
    $("exchange").value = "";
    setExchangeDefaults();
    applySearch();
  });
  document.querySelectorAll("th button[data-sort]").forEach((button) => button.addEventListener("click", () => {
    if (state.sortKey === button.dataset.sort) state.sortDir *= -1;
    else { state.sortKey = button.dataset.sort; state.sortDir = button.dataset.sort === "ticker" ? 1 : -1; }
    if (state.applied) renderResults();
  }));
  $("candidate-rows").addEventListener("click", (event) => {
    const row = event.target.closest("tr[data-ticker]");
    if (row) showDetails(state.filtered.find((candidate) => candidate.ticker === row.dataset.ticker && candidate.exchange === row.dataset.exchange));
  });
  $("download-csv").addEventListener("click", exportCsv);
  $("close-dialog").addEventListener("click", () => $("detail-dialog").close());
  $("detail-dialog").addEventListener("click", (event) => { if (event.target === $("detail-dialog")) $("detail-dialog").close(); });
}
init();
