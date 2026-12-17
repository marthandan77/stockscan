import { Client } from "https://cdn.jsdelivr.net/npm/@gradio/client/dist/index.min.js";

const EXCHANGES = {
  US: { currency: "USD", min: 3, max: 50 },
  SGX: { currency: "SGD", min: 0.5, max: 30 },
  KLSE: { currency: "MYR", min: 0.5, max: 15 },
  IDX: { currency: "IDR", min: 100, max: 15000 },
};
const state = { candidates: [], filtered: [], applied: null, result: null, sortKey: "score", sortDir: -1, chart: null, client: null };
const $ = (id) => document.getElementById(id);
const formatNumber = (value, digits = 2) => value == null || !Number.isFinite(Number(value))
  ? "-" : Number(value).toLocaleString(undefined, { maximumFractionDigits: digits });

function money(value, currency, compact = false) {
  if (value == null || !Number.isFinite(Number(value))) return "-";
  const options = compact ? { notation: "compact", maximumFractionDigits: 1 } : { maximumFractionDigits: 2 };
  try { return `${currency || ""} ${Number(value).toLocaleString(undefined, options)}`.trim(); }
  catch { return `${currency || ""} ${formatNumber(value)}`.trim(); }
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));
}

function inputNumber(id) {
  const raw = $(id).value;
  return raw === "" ? null : Number(raw);
}

function setExchangeDefaults() {
  const code = $("exchange").value;
  const market = EXCHANGES[code];
  $("currency-label").textContent = market?.currency || "local";
  $("currency-label-max").textContent = market?.currency || "local";
  $("turnover-currency").textContent = market?.currency || "local";
  $("min-price").value = market?.min ?? "";
  $("max-price").value = market?.max ?? "";
  if (code) $("search-hint").textContent = `Ready to scan ${code}. Click Scan Exchange Live to fetch current listings and daily history.`;
}

function renderStatus(result) {
  const date = result.updated_at ? new Date(result.updated_at) : new Date();
  const formatted = Number.isNaN(date.getTime()) ? "Just now" : date.toLocaleString();
  $("updated-at").textContent = formatted;
  $("data-age").textContent = `Live scan via Yahoo Finance / yfinance · ${formatted}`;
  $("stat-markets").textContent = `${result.analyzed || 0} / ${result.discovered || 0}`;
  $("scan-status").textContent = result.error ? "Live scan failed" : "Live scan complete";
  $("search-hint").textContent = result.message || "Live scan complete.";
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
  const code = state.applied?.exchange;
  const currency = EXCHANGES[code]?.currency || "";
  $("result-count").textContent = list.length;
  $("showing-count").textContent = `${list.length} candidate${list.length === 1 ? "" : "s"} · ${code || ""}`;
  $("empty-state").hidden = list.length > 0;
  $("empty-title").textContent = "No live matches";
  $("empty-message").textContent = state.result?.message || "Try wider price, volatility, or turnover limits and scan again.";
  $("candidate-rows").innerHTML = list.map(rowHtml).join("");
  $("stat-count").textContent = list.length;
  const median = (values) => {
    const sorted = values.filter(Number.isFinite).sort((a, b) => a - b);
    return sorted.length ? sorted[Math.floor(sorted.length / 2)] : null;
  };
  $("stat-volatility").textContent = median(list.map((row) => Number(row.volatility_pct))) == null
    ? "-" : `${formatNumber(median(list.map((row) => Number(row.volatility_pct))))}%`;
  $("stat-range").textContent = money(median(list.map((row) => Number(row.avg_intraday_range))), currency);
  document.querySelectorAll("th button[data-sort]").forEach((button) => {
    button.querySelector("i").textContent = button.dataset.sort === key ? (state.sortDir === 1 ? "↑" : "↓") : "";
  });
}

function rowHtml(row) {
  return `<tr data-ticker="${escapeHtml(row.ticker)}" data-exchange="${escapeHtml(row.exchange)}">
    <td>${escapeHtml(row.ticker)}<span class="ticker-sub">${escapeHtml(row.name)}</span></td>
    <td>${money(row.price, row.currency)}</td>
    <td class="positive">${money(row.avg_intraday_range, row.currency)}</td>
    <td>${formatNumber(row.volatility_pct)}%</td>
    <td>${money(row.avg_turnover, row.currency, true)}</td>
    <td><span class="grade grade-${escapeHtml(row.grade)}">${escapeHtml(row.grade)}</span></td>
    <td class="score">${formatNumber(row.score, 1)}</td></tr>`;
}

function showDetails(candidate) {
  if (!candidate) return;
  $("detail-title").textContent = `${candidate.ticker} · ${candidate.name}`;
  $("detail-exchange").textContent = `${candidate.exchange_name || candidate.exchange} · ${candidate.currency} · ${candidate.source || "yfinance"}`;
  const summary = [
    ["Last price", money(candidate.price, candidate.currency)],
    ["Typical daily range", money(candidate.avg_intraday_range, candidate.currency)],
    ["Daily volatility (20 sessions)", `${formatNumber(candidate.volatility_pct)}%`],
    ["Average daily turnover", money(candidate.avg_turnover, candidate.currency, true)],
    ["Scanner quality", `${candidate.grade} · ${formatNumber(candidate.score, 1)} / 100`],
    ["Sector", candidate.sector || "Unavailable"],
  ];
  $("detail-summary").innerHTML = summary.map(([label, value]) => `<div class="detail-cell"><span>${escapeHtml(label)}</span><b>${escapeHtml(value)}</b></div>`).join("");
  $("detail-note").textContent = `Last available daily bar: ${candidate.last_bar_date || "not provided"}. Volatility is the 20-session mean of (high - low) / close. Historical movement is not a guaranteed capturable move.`;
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

async function scanLive() {
  const exchange = $("exchange").value;
  if (!exchange) {
    $("search-hint").textContent = "Choose a stock exchange first.";
    return;
  }
  const button = $("search-candidates");
  const payload = {
    exchange,
    min_price: inputNumber("min-price"),
    max_price: inputNumber("max-price"),
    min_volatility: inputNumber("min-volatility"),
    max_volatility: inputNumber("max-volatility"),
    min_turnover: inputNumber("min-turnover"),
  };
  state.applied = payload;
  button.disabled = true;
  button.textContent = "SCANNING LIVE...";
  $("scan-status").textContent = `Scanning ${exchange}`;
  $("search-hint").textContent = "Requesting the live exchange screen and downloading daily history. This can take a short while.";
  try {
    const apiBase = window.huggingface?.variables?.STOCKSCAN_API_URL || window.LIVE_API_URL;
    if (!apiBase) throw new Error("No live scan server is connected. A Hugging Face Static page cannot run yfinance's Python scanner by itself.");
    if (!state.client) state.client = await Client.connect(apiBase);
    const response = await state.client.predict("/live_scan", payload);
    const result = Array.isArray(response.data) ? response.data[0] : response.data;
    if (!result || result.error) throw new Error(result?.message || "The live scan did not return data.");
    result.updated_at ||= new Date().toISOString();
    state.result = result;
    state.candidates = Array.isArray(result.candidates) ? result.candidates : [];
    state.filtered = state.candidates;
    renderStatus(result);
    renderResults();
  } catch (error) {
    state.result = { error: true, message: error.message || "Live scan failed." };
    state.candidates = [];
    state.filtered = [];
    renderStatus(state.result);
    renderResults();
  } finally {
    button.disabled = false;
    button.innerHTML = "SCAN EXCHANGE LIVE <span>→</span>";
  }
}

function exportCsv() {
  const columns = ["ticker", "name", "exchange", "currency", "price", "avg_intraday_range", "volatility_pct", "avg_turnover", "grade", "score", "last_bar_date"];
  const quote = (value) => `"${String(value ?? "").replaceAll('"', '""')}"`;
  const csv = [columns.join(","), ...state.filtered.map((row) => columns.map((key) => quote(row[key])).join(","))].join("\r\n");
  const url = URL.createObjectURL(new Blob([csv], { type: "text/csv;charset=utf-8" }));
  const anchor = document.createElement("a"); anchor.href = url; anchor.download = "live-volatility-candidates.csv"; anchor.click(); URL.revokeObjectURL(url);
}

function init() {
  $("exchange").addEventListener("change", setExchangeDefaults);
  $("search-candidates").addEventListener("click", scanLive);
  $("reset-filters").addEventListener("click", () => {
    ["min-volatility", "max-volatility", "min-turnover"].forEach((id) => { $(id).value = ""; });
    $("exchange").value = "";
    setExchangeDefaults();
    $("search-hint").textContent = "Choose an exchange, set your price and volatility bands, then start a live scan.";
  });
  document.querySelectorAll("th button[data-sort]").forEach((button) => button.addEventListener("click", () => {
    if (state.sortKey === button.dataset.sort) state.sortDir *= -1;
    else { state.sortKey = button.dataset.sort; state.sortDir = button.dataset.sort === "ticker" ? 1 : -1; }
    if (state.result) renderResults();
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
