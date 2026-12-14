const DATA_URL = "./data/candidates.json";
const EXCHANGE_META = {
  US: { name: "US", currency: "USD", symbol: "$", min: 3, max: 50 },
  SGX: { name: "SGX", currency: "SGD", symbol: "S$", min: 0.5, max: 30 },
  KLSE: { name: "KLSE", currency: "MYR", symbol: "RM", min: 0.5, max: 15 },
  IDX: { name: "IDX", currency: "IDR", symbol: "Rp", min: 100, max: 15000 },
};
const state = { data: null, candidates: [], filtered: [], sortKey: "score", sortDir: -1, chart: null };
const $ = (id) => document.getElementById(id);
const filterIds = ["exchange", "sector", "cap-type", "dividend", "min-yield", "min-price", "max-price", "min-turnover", "min-atr-pct", "min-atr", "min-range", "min-harvest", "grade", "max-adx", "min-intraday", "max-range-cv", "profit-target", "search"];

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
function value(id) { const raw = $(id).value; return raw === "" ? null : Number(raw); }
function validField(candidate, key, test) { return candidate[key] === null || candidate[key] === undefined || test(candidate[key]); }

function renderStatus(data) {
  if (data.updated_at) {
    const date = new Date(data.updated_at);
    $("updated-at").textContent = Number.isNaN(date.getTime()) ? data.updated_at : date.toLocaleString();
    $("data-age").textContent = `Last data build: ${date.toLocaleString()}`;
  } else {
    $("updated-at").textContent = "No scan yet";
    $("data-age").textContent = "Data status: waiting for first run";
  }
  const status = data.scan_status === "stale" ? "Showing previous scan · latest run had no candidates" :
    data.scan_status === "ok" ? "Daily scan complete" : data.scan_status === "empty" ? "Scan complete · no matches" : "Waiting for first scan";
  $("scan-status").textContent = status;
}

function filteredCandidates() {
  const exchange = $("exchange").value, sector = $("sector").value, capType = $("cap-type").value;
  const dividend = $("dividend").value, grade = $("grade").value, query = $("search").value.trim().toLowerCase();
  const minYield = value("min-yield"), minPrice = value("min-price"), maxPrice = value("max-price");
  const minTurnover = value("min-turnover"), minAtrPct = value("min-atr-pct"), minAtr = value("min-atr");
  const minRange = value("min-range"), minHarvest = value("min-harvest"), maxAdx = value("max-adx");
  const minIntraday = value("min-intraday"), maxRangeCv = value("max-range-cv");
  return state.candidates.filter((c) => {
    if (exchange !== "ALL" && c.exchange !== exchange) return false;
    if (sector !== "ALL" && c.sector !== sector) return false;
    if (capType === "UNKNOWN" ? c.cap_type != null : capType !== "ALL" && c.cap_type !== capType) return false;
    if (dividend === "PAYER" && c.dividend_payer !== true) return false;
    if (dividend === "NONE" && c.dividend_payer !== false) return false;
    if (minYield !== null && (c.dividend_yield_pct == null || Number(c.dividend_yield_pct) < minYield)) return false;
    if (minPrice !== null && Number(c.price) < minPrice) return false;
    if (maxPrice !== null && Number(c.price) > maxPrice) return false;
    if (minTurnover !== null && Number(c.avg_turnover) < minTurnover) return false;
    if (minAtrPct !== null && Number(c.atr_pct) < minAtrPct) return false;
    if (minAtr !== null && Number(c.atr_14) < minAtr) return false;
    if (minRange !== null && Number(c.avg_intraday_range) < minRange) return false;
    if (minHarvest !== null && Number(c.est_harvest_60) < minHarvest) return false;
    if (grade !== "ALL" && c.grade !== grade) return false;
    if (maxAdx !== null && Number(c.adx_14) > maxAdx) return false;
    if (minIntraday !== null && Number(c.intraday_ratio) < minIntraday) return false;
    if (maxRangeCv !== null && Number(c.range_cv) > maxRangeCv) return false;
    if (query && !`${c.ticker} ${c.name} ${c.exchange} ${c.sector ?? ""}`.toLowerCase().includes(query)) return false;
    return true;
  });
}

function render() {
  const list = filteredCandidates();
  const key = state.sortKey;
  list.sort((a, b) => {
    const av = a[key], bv = b[key];
    if (av === bv) return 0;
    if (av == null) return 1;
    if (bv == null) return -1;
    return (typeof av === "string" ? av.localeCompare(bv) : Number(av) - Number(bv)) * state.sortDir;
  });
  state.filtered = list;
  $("result-count").textContent = list.length;
  $("showing-count").textContent = `${list.length} candidate${list.length === 1 ? "" : "s"}`;
  $("empty-state").hidden = list.length > 0;
  $("candidate-rows").innerHTML = list.map(rowHtml).join("");
  $("stat-count").textContent = list.length;
  const selectedMarket = $("exchange").value;
  const harvests = list.filter((c) => selectedMarket !== "ALL" || c.currency === list[0]?.currency).map((c) => Number(c.est_harvest_60)).filter(Number.isFinite);
  $("stat-harvest").textContent = selectedMarket === "ALL" && new Set(list.map((c) => c.currency)).size > 1 ? "Mixed" : harvests.length ? money(harvests.reduce((a, b) => a + b, 0) / harvests.length, list[0]?.currency) : "—";
  $("stat-grade-a").textContent = list.filter((c) => c.grade === "A").length;
  $("stat-markets").textContent = new Set(list.map((c) => c.exchange)).size;
  document.querySelectorAll("th button[data-sort]").forEach((button) => {
    button.querySelector("i").textContent = button.dataset.sort === key ? (state.sortDir === 1 ? "↑" : "↓") : "";
  });
}

function rowHtml(c) {
  const target = value("profit-target"), estShares = target && c.est_harvest_60 > 0 ? Math.ceil(target / c.est_harvest_60) : null;
  const capital = estShares === null ? null : estShares * c.price;
  const capValue = c.market_cap == null ? "—" : `${money(c.market_cap, c.market_cap_currency, true)} <span class="ticker-sub">${escapeHtml(c.cap_type || "Size n/a")}</span>`;
  return `<tr data-ticker="${escapeHtml(c.ticker)}" data-exchange="${escapeHtml(c.exchange)}">
    <td>${escapeHtml(c.ticker)}<span class="ticker-sub">${escapeHtml(c.name)}</span></td><td>${escapeHtml(c.exchange)}</td>
    <td>${money(c.price, c.currency)}</td><td>${capValue}</td><td>${money(c.atr_14, c.currency)}</td>
    <td>${fmt(c.atr_pct)}%</td><td>${money(c.avg_intraday_range, c.currency)}</td><td class="positive">${money(c.est_harvest_60, c.currency)}</td>
    <td>${money(c.avg_turnover, c.currency, true)}</td><td>${fmt(c.adx_14, 1)}</td><td>${estShares === null ? "—" : fmt(estShares, 0)}</td>
    <td>${capital === null ? "—" : money(capital, c.currency, true)}</td><td><span class="grade grade-${escapeHtml(c.grade)}">${escapeHtml(c.grade)}</span></td><td class="score">${fmt(c.score, 1)}</td></tr>`;
}

function updateCurrency() {
  const market = EXCHANGE_META[$("exchange").value];
  const label = market ? market.currency : "local";
  ["currency-label", "currency-label-max", "currency-label-atr", "currency-label-range", "currency-label-harvest"].forEach((id) => $(id).textContent = label);
  $("target-currency").textContent = market ? market.currency : "Local per row";
}

function setExchangeDefaults() {
  const market = EXCHANGE_META[$("exchange").value];
  if (market) {
    $("min-price").value = market.min;
    $("max-price").value = market.max;
  } else {
    $("min-price").value = "";
    $("max-price").value = "";
  }
  updateCurrency();
  render();
}

function populateSectors() {
  const sectors = [...new Set(state.candidates.map((c) => c.sector).filter(Boolean))].sort();
  $("sector").innerHTML = '<option value="ALL">All sectors</option>' + sectors.map((s) => `<option value="${escapeHtml(s)}">${escapeHtml(s)}</option>`).join("");
}

function showDetails(candidate) {
  $("detail-title").textContent = `${candidate.ticker} · ${candidate.name}`;
  $("detail-exchange").textContent = `${candidate.exchange_name || candidate.exchange} · ${candidate.currency} · ${candidate.source || "daily data"}`;
  const summary = [
    ["Price", money(candidate.price, candidate.currency)], ["ATR (14)", money(candidate.atr_14, candidate.currency)],
    ["ATR %", `${fmt(candidate.atr_pct)}%`], ["Daily harvest estimate", money(candidate.est_harvest_60, candidate.currency)],
    ["Intraday ratio", fmt(candidate.intraday_ratio)], ["Range CV", fmt(candidate.range_cv)],
    ["ADX (14)", fmt(candidate.adx_14, 1)], ["Dividend yield", candidate.dividend_yield_pct == null ? "Unavailable" : `${fmt(candidate.dividend_yield_pct)}%`],
  ];
  $("detail-summary").innerHTML = summary.map(([label, value]) => `<div class="detail-cell"><span>${label}</span><b>${value}</b></div>`).join("");
  $("detail-note").textContent = `Last bar: ${candidate.last_bar_date || "not provided"}. The 60% harvest figure is a historical range estimate and excludes spread, fees, slippage, and execution risk.`;
  const history = candidate.history_20d || [];
  if (state.chart) state.chart.destroy();
  const canvas = $("history-chart");
  if (window.Chart && history.length) {
    state.chart = new Chart(canvas, { type: "bar", data: { labels: history.map((r) => r.date.slice(5)), datasets: [
      { type: "bar", label: "Daily range", data: history.map((r) => [r.low, r.high]), backgroundColor: "#49d5a166", borderColor: "#49d5a1", borderWidth: 1, borderRadius: 2 },
      { type: "line", label: "Close", data: history.map((r) => r.close), borderColor: "#91b9ff", backgroundColor: "#91b9ff", pointRadius: 1.5, borderWidth: 1.5, tension: .2, yAxisID: "y" },
    ] }, options: { responsive: true, maintainAspectRatio: false, interaction: { mode: "index", intersect: false }, plugins: { legend: { labels: { color: "#a7b8ca", boxWidth: 9, font: { size: 10 } } } }, scales: { x: { ticks: { color: "#7489a0", maxTicksLimit: 10 }, grid: { color: "#203047" } }, y: { ticks: { color: "#7489a0" }, grid: { color: "#203047" } } } } });
  }
  $("detail-dialog").showModal();
}

function exportCsv() {
  const columns = ["ticker", "name", "exchange", "currency", "price", "market_cap", "market_cap_currency", "cap_type", "dividend_yield_pct", "atr_14", "atr_pct", "avg_intraday_range", "est_harvest_60", "avg_turnover", "intraday_ratio", "range_cv", "adx_14", "score", "grade"];
  const quote = (v) => `"${String(v ?? "").replaceAll('"', '""')}"`;
  const csv = [columns.join(","), ...state.filtered.map((r) => columns.map((k) => quote(r[k])).join(","))].join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const anchor = document.createElement("a"); anchor.href = url; anchor.download = "harvest-candidates.csv"; anchor.click(); URL.revokeObjectURL(url);
}

async function init() {
  try {
    const response = await fetch(DATA_URL, { cache: "no-store" });
    if (!response.ok) throw new Error(`Could not load candidate data (${response.status})`);
    state.data = await response.json();
    state.candidates = Array.isArray(state.data.candidates) ? state.data.candidates : [];
    renderStatus(state.data); populateSectors();
    if (!state.candidates.length) $("empty-message").textContent = state.data.filter_options?.notes || "No candidates were emitted by the latest scan.";
  } catch (error) {
    $("scan-status").textContent = "Unable to load scan data";
    $("empty-message").textContent = error.message;
  }
  filterIds.forEach((id) => $(id).addEventListener(id === "search" ? "input" : "input", render));
  ["exchange", "sector", "cap-type", "dividend", "grade"].forEach((id) => $(id).addEventListener("change", id === "exchange" ? setExchangeDefaults : render));
  $("reset-filters").addEventListener("click", () => { filterIds.forEach((id) => $(id).value = ""); $("exchange").value = "ALL"; $("sector").value = "ALL"; $("cap-type").value = "ALL"; $("dividend").value = "ALL"; $("grade").value = "ALL"; updateCurrency(); render(); });
  document.querySelectorAll("th button[data-sort]").forEach((button) => button.addEventListener("click", () => { if (state.sortKey === button.dataset.sort) state.sortDir *= -1; else { state.sortKey = button.dataset.sort; state.sortDir = 1; } render(); }));
  $("candidate-rows").addEventListener("click", (event) => { const row = event.target.closest("tr[data-ticker]"); if (row) showDetails(state.candidates.find((c) => c.ticker === row.dataset.ticker && c.exchange === row.dataset.exchange)); });
  $("download-csv").addEventListener("click", exportCsv);
  $("close-dialog").addEventListener("click", () => $("detail-dialog").close());
  $("detail-dialog").addEventListener("click", (event) => { if (event.target === $("detail-dialog")) $("detail-dialog").close(); });
  render();
}
init();
