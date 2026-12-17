const EXCHANGES = {
  US: { currency: "USD", min: 3, max: 50 },
  SGX: { currency: "SGD", min: 0.5, max: 30 },
  KLSE: { currency: "MYR", min: 0.5, max: 15 },
  IDX: { currency: "IDR", min: 100, max: 15000 },
};
const state = { candidates: [], filtered: [], applied: null, result: null, sortKey: "score", sortDir: -1, chart: null, nextOffset: null, pageSize: 50, covered: 0, discovered: 0, universeTotal: 0, scanning: false };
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

function apiBaseUrl() {
  return window.huggingface?.variables?.STOCKSCAN_API_URL
    || new URLSearchParams(location.search).get("api")
    || window.LIVE_API_URL;
}

async function warmBackend() {
  const apiBase = apiBaseUrl();
  if (!apiBase) {
    $("scan-status").textContent = "Live server URL is missing";
    return;
  }
  $("scan-status").textContent = "Waking live scan server…";
  try {
    const response = await fetch(`${apiBase.replace(/\/+$/, "")}/health`, { cache: "no-store" });
    if (!response.ok) throw new Error(`Health check returned ${response.status}`);
    const health = await response.json();
    const providers = health.providers || {};
    const configured = [providers.alpaca_us && "Alpaca US", providers.twelvedata_global && "Twelve Data"].filter(Boolean);
    $("scan-status").textContent = configured.length
      ? `Live server ready · ${configured.join(" + ")} + Yahoo fallback`
      : "Live server ready · Yahoo only, rate-limit fallback keys missing";
  } catch (error) {
    $("scan-status").textContent = "Live server waking or unavailable · scan to retry";
  }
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
  $("data-age").textContent = `Live scan via ${result.provider || "market data provider"} · ${formatted}`;
  $("stat-markets").textContent = `${state.covered || 0} / ${state.universeTotal || 0}`;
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
  $("empty-title").textContent = state.result?.error ? "Live scan unavailable" : "No live matches";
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

function updateNextPageButton() {
  const button = $("next-page-button");
  const hasMore = state.nextOffset !== null && state.nextOffset < state.universeTotal;
  button.disabled = !hasMore || state.scanning;
  button.textContent = hasMore ? `SCAN NEXT ${Math.min(state.pageSize, state.universeTotal - state.nextOffset)}` : "ALL PAGES SCANNED";
}

function filtersChanged() {
  if (!state.result || state.scanning) return;
  state.nextOffset = null;
  updateNextPageButton();
  $("search-hint").textContent = "Filters changed. Start a new scan to apply them.";
}

async function scanLive(loadNext = false) {
  const exchange = loadNext ? state.applied?.exchange : $("exchange").value;
  if (!exchange) {
    $("search-hint").textContent = "Choose a stock exchange first.";
    return;
  }
  if (loadNext && state.nextOffset === null) return;
  const button = $("search-candidates");
  const nextButton = $("next-page-button");
  const filters = loadNext ? state.applied : {
    exchange,
    min_price: inputNumber("min-price"),
    max_price: inputNumber("max-price"),
    min_volatility: inputNumber("min-volatility"),
    max_volatility: inputNumber("max-volatility"),
    min_turnover: inputNumber("min-turnover"),
  };
  if (!loadNext) {
    state.applied = filters;
    state.candidates = []; state.filtered = []; state.result = null;
    state.nextOffset = null; state.pageSize = 50; state.covered = 0; state.discovered = 0; state.universeTotal = 0;
    $("candidate-rows").innerHTML = ""; $("result-count").textContent = "0";
    $("stat-count").textContent = "-"; $("stat-volatility").textContent = "-"; $("stat-range").textContent = "-"; $("stat-markets").textContent = "-";
    $("empty-state").hidden = false;
  }
  const offset = loadNext ? state.nextOffset : 0;
  const payload = { ...filters, offset };
  state.scanning = true;
  button.disabled = true; nextButton.disabled = true;
  button.textContent = loadNext ? "SCANNING NEXT PAGE..." : "SCANNING LIVE...";
  $("scan-status").textContent = `Scanning ${exchange}`;
  $("search-hint").textContent = `Requesting live ${exchange} market data page ${Math.floor(offset / state.pageSize) + 1}.`;
  try {
    const apiBase = apiBaseUrl();
    if (!apiBase) throw new Error("STOCKSCAN_API_URL is not set in this Space's Variables. Deploy the Python backend and set that URL first; CORS is checked after the browser can reach it.");
    const controller = new AbortController();
    const requestTimeout = setTimeout(() => controller.abort(), 210000);
    let response;
    try {
      response = await fetch(`${apiBase.replace(/\/+$/, "")}/api/scan`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload), signal: controller.signal,
      });
    } finally { clearTimeout(requestTimeout); }
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || `Live scan failed (${response.status}).`);
    if (!result || !Array.isArray(result.candidates)) throw new Error("The live scan returned an invalid response.");
    state.covered += result.analyzed || 0;
    state.discovered += result.discovered || 0;
    state.universeTotal = result.universe_total || 0;
    state.pageSize = Number(result.page_size) > 0 ? Number(result.page_size) : 50;
    state.nextOffset = result.next_offset ?? null;
    const merged = new Map([...state.candidates, ...result.candidates].map((candidate) => [`${candidate.exchange}:${candidate.ticker}`, candidate]));
    state.candidates = [...merged.values()]; state.filtered = state.candidates;
    const finished = state.nextOffset === null;
    const providerDetails = Array.isArray(result.history_error_details) && result.history_error_details.length
      ? ` Provider details: ${result.history_error_details.join("; ")}.` : "";
    const allHistoryUnavailable = result.discovered > 0 && result.analyzed === 0 && result.history_unavailable > 0;
    state.result = { ...result, error: allHistoryUnavailable,
      message: `${result.message || "Live scan complete."} ${state.covered} securities analyzed so far; ${state.candidates.length} candidates found${finished ? ". Exchange scan complete." : ". Continue to scan the next page."}${providerDetails}` };
    renderStatus(state.result); renderResults(); updateNextPageButton();
  } catch (error) {
    if (!loadNext) {
      const message = error.name === "AbortError"
        ? "The scan exceeded 210 seconds. The backend may be waking or a data provider is slow. Try again shortly."
        : error instanceof TypeError && /fetch/i.test(error.message)
          ? "The browser could not reach the live scanner. Check the STOCKSCAN_API_URL Space variable, confirm the Render service is awake, and verify this Space URL is allowed in Render's ALLOWED_ORIGINS."
          : error.message || "Live scan failed.";
      state.result = { error: true, message };
      state.candidates = []; state.filtered = []; renderStatus(state.result); renderResults();
    } else {
      $("scan-status").textContent = "Live scan failed";
      $("search-hint").textContent = error.name === "AbortError" ? "The scan exceeded 210 seconds. Try the next page again shortly." : error.message || "Live scan failed. Try the next page again.";
    }
  } finally {
    state.scanning = false;
    button.disabled = false;
    button.innerHTML = "SCAN EXCHANGE LIVE <span>&rarr;</span>";
    updateNextPageButton();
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
  $("exchange").addEventListener("change", () => { setExchangeDefaults(); filtersChanged(); });
  ["min-price", "max-price", "min-volatility", "max-volatility", "min-turnover"].forEach((id) => $(id).addEventListener("input", filtersChanged));
  $("search-candidates").addEventListener("click", () => scanLive(false));
  $("next-page-button").addEventListener("click", () => scanLive(true));
  $("reset-filters").addEventListener("click", () => {
    ["min-volatility", "max-volatility", "min-turnover"].forEach((id) => { $(id).value = ""; });
    $("exchange").value = "";
    setExchangeDefaults();
    state.candidates = []; state.filtered = []; state.result = null; state.applied = null;
    state.nextOffset = null; state.covered = 0; state.discovered = 0; state.universeTotal = 0;
    $("candidate-rows").innerHTML = ""; $("result-count").textContent = "0"; $("showing-count").textContent = "No search run";
    $("stat-count").textContent = "-"; $("stat-volatility").textContent = "-"; $("stat-range").textContent = "-"; $("stat-markets").textContent = "-";
    $("empty-state").hidden = false;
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
  warmBackend();
}
init();
