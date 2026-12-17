"""Live Yahoo Finance screener and daily-history API for the Stockscanner Space."""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yfinance as yf
import requests
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from yfinance import EquityQuery

from scanner.run_scan import calculate_metrics, fetch_twelvedata, load_config, number

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("stockscanner.live")
MAX_SCREEN_RESULTS = max(1, min(int(os.getenv("SCAN_PAGE_SIZE", "50")), 250))  # Smaller pages reduce Yahoo rate-limit bursts.
HISTORY_BATCH_SIZE = 5
HISTORY_PERIOD = "6mo"
SCAN_LOCK = threading.Lock()
BAR_CACHE_SECONDS = 3600
BAR_CACHE: dict[str, tuple[float, Any]] = {}
SECRET_ALIASES = {
    "ALPACA_API_KEY": ("ALPACA_API_KEY", "ALPACA_API_KEY_ID"),
    "ALPACA_SECRET_KEY": ("ALPACA_SECRET_KEY", "ALPACA_API_SECRET_KEY"),
    "TWELVEDATA_API_KEY": ("TWELVEDATA_API_KEY",),
}
ALPACA_TRADING_API = "https://paper-api.alpaca.markets"
ALPACA_DATA_API = "https://data.alpaca.markets"

MARKETS = {
    "US": {"region": "us", "exchanges": ["NMS", "NYQ", "ASE"], "suffix": "", "label": "United States"},
    "SGX": {"region": "sg", "exchanges": ["SES"], "suffix": ".SI", "label": "Singapore (SGX)"},
    "KLSE": {"region": "my", "exchanges": ["KLS"], "suffix": ".KL", "label": "Malaysia (KLSE)"},
    "IDX": {"region": "id", "exchanges": ["JKT"], "suffix": ".JK", "label": "Indonesia (IDX)"},
}


def _extract_symbol_frame(data, symbol: str):
    """Extract one ticker from yfinance's one- or two-level download columns."""
    import pandas as pd

    if data is None or data.empty:
        return pd.DataFrame()
    frame = data
    if isinstance(data.columns, pd.MultiIndex):
        first = data.columns.get_level_values(0)
        second = data.columns.get_level_values(1)
        if symbol in first:
            frame = data[symbol]
        elif symbol in second:
            frame = data.xs(symbol, axis=1, level=1)
        else:
            return pd.DataFrame()
    frame = frame.rename(columns={column: str(column).lower().replace(" ", "_") for column in frame.columns})
    frame = frame.reset_index()
    frame.columns = [str(column).lower().replace(" ", "_") for column in frame.columns]
    date_key = "date" if "date" in frame else "datetime"
    rows = [{"date": row.get(date_key), "open": row.get("open"), "high": row.get("high"),
             "low": row.get("low"), "close": row.get("close"), "volume": row.get("volume")}
            for row in frame.to_dict("records")]
    from scanner.run_scan import normalize_bars
    return normalize_bars(rows)


def _secret_value(name: str) -> str:
    """Read a provider credential from a Render env var or mounted Secret File."""
    for alias in SECRET_ALIASES.get(name, (name,)):
        value = os.getenv(alias, "").strip()
        if value:
            return value
        for path in (Path("/etc/secrets") / alias, ROOT / alias):
            try:
                value = path.read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if value:
                return value
    return ""


def _alpaca_headers() -> dict[str, str]:
    key = _secret_value("ALPACA_API_KEY")
    secret = _secret_value("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise RuntimeError("Alpaca US data is not configured. Add ALPACA_API_KEY and ALPACA_SECRET_KEY to the Render service environment.")
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}


def _alpaca_json(url: str, *, headers: dict[str, str], params: dict[str, Any] | None = None) -> Any:
    response = requests.get(url, headers=headers, params=params, timeout=(8, 25))
    if response.status_code == 429:
        raise RuntimeError("Alpaca rate limit reached. Retry the scan shortly.")
    if response.status_code in (401, 403):
        raise RuntimeError("Alpaca rejected the API credentials or data feed access.")
    response.raise_for_status()
    return response.json()


def _cached_bars(key: str, loader):
    cached = BAR_CACHE.get(key)
    if cached and time.monotonic() - cached[0] < BAR_CACHE_SECONDS:
        return cached[1].copy()
    bars = loader()
    BAR_CACHE[key] = (time.monotonic(), bars.copy())
    return bars


def _alpaca_us_scan(
    min_price: float | None,
    max_price: float | None,
    min_volatility: float | None,
    max_volatility: float | None,
    min_turnover: float | None,
    offset: int,
) -> dict[str, Any]:
    """Screen US listings from bulk Alpaca snapshots and fetch history only for one result page."""
    headers = _alpaca_headers()
    rules = load_config()["exchanges"]["US"]
    exchange_map = {"NASDAQ": "NMS", "NYSE": "NYQ", "AMEX": "ASE", "ARCA": "ASE", "NYSEARCA": "ASE", "BATS": "ASE", "TXSE": "NYQ"}
    response = _alpaca_json(
        f"{ALPACA_TRADING_API}/v2/assets", headers=headers,
        params={"status": "active", "asset_class": "us_equity"},
    )
    assets = [row for row in response if row.get("tradable") and row.get("symbol") and row.get("exchange") in exchange_map]
    symbols = list(dict.fromkeys(row["symbol"] for row in assets))
    names = {row["symbol"]: row.get("name") or row["symbol"] for row in assets}

    snapshots: dict[str, Any] = {}
    for start in range(0, len(symbols), 500):
        chunk = symbols[start:start + 500]
        data = _alpaca_json(
            f"{ALPACA_DATA_API}/v2/stocks/snapshots", headers=headers,
            params={"symbols": ",".join(chunk), "feed": "iex"},
        )
        if isinstance(data, dict):
            snapshots.update(data)

    liquid: list[tuple[str, str, float, float]] = []
    for symbol, snapshot in snapshots.items():
        daily = snapshot.get("dailyBar") or snapshot.get("prevDailyBar") or {}
        trade = snapshot.get("latestTrade") or {}
        price = number(daily.get("c")) or number(trade.get("p"))
        volume = number(daily.get("v")) or 0
        if price is None or price <= 0:
            continue
        if min_price is not None and price < min_price:
            continue
        if max_price is not None and price > max_price:
            continue
        liquid.append((symbol, names.get(symbol, symbol), price, volume))
    liquid.sort(key=lambda row: row[3], reverse=True)
    universe_total = len(liquid)
    page = liquid[offset:offset + MAX_SCREEN_RESULTS]
    next_offset = offset + len(page)
    if next_offset >= universe_total:
        next_offset = None
    page_symbols = [row[0] for row in page]
    bars_by_symbol: dict[str, list[dict[str, Any]]] = {symbol: [] for symbol in page_symbols}
    missing_history_symbols = [symbol for symbol in page_symbols if f"alpaca:{symbol}" not in BAR_CACHE or
                               time.monotonic() - BAR_CACHE[f"alpaca:{symbol}"][0] >= BAR_CACHE_SECONDS]
    if missing_history_symbols:
        start_date = (datetime.now(timezone.utc) - timedelta(days=280)).date().isoformat()
        page_token = None
        while True:
            params: dict[str, Any] = {
                "symbols": ",".join(missing_history_symbols), "timeframe": "1Day", "start": start_date,
                "limit": 10000, "feed": "iex", "adjustment": "all", "sort": "asc",
            }
            if page_token:
                params["page_token"] = page_token
            data = _alpaca_json(f"{ALPACA_DATA_API}/v2/stocks/bars", headers=headers, params=params)
            for symbol, rows in (data.get("bars") or {}).items():
                bars_by_symbol.setdefault(symbol, []).extend({
                    "date": row.get("t"), "open": row.get("o"), "high": row.get("h"),
                    "low": row.get("l"), "close": row.get("c"), "volume": row.get("v"),
                } for row in rows)
            page_token = data.get("next_page_token")
            if not page_token:
                break
        for symbol in missing_history_symbols:
            BAR_CACHE[f"alpaca:{symbol}"] = (time.monotonic(), normalize_bars(bars_by_symbol.get(symbol, [])).copy())
    for symbol in page_symbols:
        cached = BAR_CACHE.get(f"alpaca:{symbol}")
        if cached:
            bars_by_symbol[symbol] = cached[1].copy()

    config = load_config()
    found: list[dict[str, Any]] = []
    history_errors = 0
    for symbol, name, snapshot_price, _volume in page:
        bars = bars_by_symbol.get(symbol, [])
        if len(bars) < int(config["scan"]["min_history_bars"]):
            history_errors += 1
            continue
        metrics = calculate_metrics(bars, rules, config["scoring"])
        if not metrics:
            continue
        price = number(metrics.get("price")) or snapshot_price
        turnover = number(metrics.get("avg_turnover"))
        if price is None or turnover is None or (min_turnover is not None and turnover < min_turnover):
            continue
        if metrics.get("grade") not in config["scan"]["include_grades"]:
            continue
        history20 = metrics.get("history_20d", [])
        vols = [(float(item["high"]) - float(item["low"])) / float(item["close"]) * 100
                for item in history20 if number(item.get("high")) is not None and number(item.get("low")) is not None
                and number(item.get("close")) and float(item["close"]) > 0]
        volatility = sum(vols) / len(vols) if vols else None
        if volatility is None or (min_volatility is not None and volatility < min_volatility) or (max_volatility is not None and volatility > max_volatility):
            continue
        found.append({
            "ticker": symbol, "name": name, "exchange": "US", "exchange_name": rules["label"],
            "currency": rules["currency"], "source": "Alpaca IEX snapshots + daily history",
            "sector": None, "market_cap": None, "cap_type": None, "dividend_yield_pct": None,
            "dividend_payer": None, "volatility_pct": round(volatility, 4), **metrics,
        })
    found.sort(key=lambda row: (row["score"], row["avg_turnover"] or 0), reverse=True)
    return {
        "exchange": "US", "exchange_name": rules["label"], "provider": "Alpaca IEX",
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "discovered": len(page), "universe_total": universe_total, "offset": offset,
        "next_offset": next_offset, "analyzed": len(page) - history_errors,
        "history_unavailable": history_errors, "candidates": found,
        "message": f"Alpaca IEX scanned {len(page)} of {universe_total} liquid US listings at offset {offset}. IEX volume is a partial-market liquidity proxy.",
    }


def _twelvedata_scan(
    code: str,
    min_price: float | None,
    max_price: float | None,
    min_volatility: float | None,
    max_volatility: float | None,
    min_turnover: float | None,
    offset: int,
) -> dict[str, Any]:
    """Use Twelve Data's live symbol directory and daily bars for an international exchange."""
    api_key = _secret_value("TWELVEDATA_API_KEY")
    if not api_key:
        raise RuntimeError("Twelve Data is not configured. Add TWELVEDATA_API_KEY to the Render service environment.")
    config = load_config()
    rules = config["exchanges"][code]
    countries = {"SGX": "Singapore", "KLSE": "Malaysia", "IDX": "Indonesia"}
    exchange = rules.get("twelvedata_exchange", "")
    params = {"country": countries[code], "apikey": api_key}
    try:
        response = requests.get("https://api.twelvedata.com/stocks", params=params, timeout=(8, 25))
    except requests.RequestException as exc:
        raise RuntimeError(f"Twelve Data symbol lookup failed ({type(exc).__name__}).") from None
    if response.status_code == 429:
        raise RuntimeError("Twelve Data quota reached. Retry after the provider quota resets.")
    if not response.ok:
        raise RuntimeError(f"Twelve Data symbol lookup returned HTTP {response.status_code}.")
    payload = response.json()
    if isinstance(payload, dict) and payload.get("status") == "error":
        raise RuntimeError(f"Twelve Data symbol lookup failed: {payload.get('message', 'provider error')}")
    directory = payload.get("data", []) if isinstance(payload, dict) else payload
    if not isinstance(directory, list):
        raise RuntimeError("Twelve Data returned an unexpected stock directory response.")
    wanted_country = countries[code].casefold()
    exchange_aliases = {
        "SGX": ("singapore exchange", "sgx", "ses", "xses"),
        "KLSE": ("bursa malaysia", "myx", "klse", "kls", "xkls"),
        "IDX": ("indonesia stock exchange", "idx", "jkt", "xidx"),
    }
    aliases = exchange_aliases[code]
    entries = []
    for item in directory:
        if not isinstance(item, dict) or not item.get("symbol"):
            continue
        country = str(item.get("country", "")).casefold()
        exch = str(item.get("exchange", "")).casefold()
        if wanted_country not in country and country not in (code.casefold(),):
            continue
        if exchange and not any(alias in exch for alias in aliases):
            continue
        entries.append({
            "symbol": str(item["symbol"]).strip(),
            "name": item.get("name") or item["symbol"],
            "provider_exchange": str(item.get("exchange") or exchange).strip(),
        })
    unique = {item["symbol"]: item for item in entries}
    priority = [str(symbol).strip().upper() for symbol in rules.get("fallback_symbols", [])]
    priority_index = {symbol: index for index, symbol in enumerate(priority)}
    listings = sorted(unique.values(), key=lambda item: (priority_index.get(item["symbol"].upper(), len(priority)), item["symbol"]))
    if not listings:
        raise RuntimeError(f"Twelve Data returned no {rules['label']} listings for this API key or exchange filter.")
    page_size = max(1, min(int(os.getenv("TWELVEDATA_SCAN_PAGE_SIZE", "4")), 8))
    page = listings[offset:offset + page_size]
    next_offset = offset + len(page)
    if next_offset >= len(listings):
        next_offset = None

    found = []
    history_errors = 0
    history_error_details = []
    min_interval = float(config["scan"].get("twelvedata_min_interval_seconds", 8))
    for item in page:
        try:
            cache_key = f"twelvedata:{code}:{item['symbol']}"
            provider_exchange = item["provider_exchange"]
            bars = _cached_bars(cache_key, lambda: fetch_twelvedata(item["symbol"], provider_exchange, rules["currency"], 180, 25, min_interval))
        except Exception as exc:
            history_errors += 1
            error_detail = f"{item['symbol']} ({item['provider_exchange']}): {str(exc)[:160]}"
            history_error_details.append(error_detail)
            LOG.warning("Twelve Data history failed for %s %s: %s", code, item["symbol"], exc)
            continue
        if len(bars) < int(config["scan"]["min_history_bars"]):
            history_errors += 1
            history_error_details.append(f"{item['symbol']}: only {len(bars)} daily bars, need {int(config['scan']['min_history_bars'])}")
            continue
        metrics = calculate_metrics(bars, rules, config["scoring"])
        if not metrics:
            continue
        price = number(metrics.get("price"))
        turnover = number(metrics.get("avg_turnover"))
        if price is None or turnover is None:
            continue
        if (min_price is not None and price < min_price) or (max_price is not None and price > max_price):
            continue
        if min_turnover is not None and turnover < min_turnover:
            continue
        if metrics.get("grade") not in config["scan"]["include_grades"]:
            continue
        history20 = metrics.get("history_20d", [])
        vols = [(float(bar["high"]) - float(bar["low"])) / float(bar["close"]) * 100
                for bar in history20 if number(bar.get("high")) is not None and number(bar.get("low")) is not None
                and number(bar.get("close")) and float(bar["close"]) > 0]
        volatility = sum(vols) / len(vols) if vols else None
        if volatility is None or (min_volatility is not None and volatility < min_volatility) or (max_volatility is not None and volatility > max_volatility):
            continue
        found.append({
            "ticker": item["symbol"], "name": item["name"], "exchange": code,
            "exchange_name": rules["label"], "currency": rules["currency"],
            "source": "Twelve Data daily history", "sector": None, "market_cap": None,
            "cap_type": None, "dividend_yield_pct": None, "dividend_payer": None,
            "volatility_pct": round(volatility, 4), **metrics,
        })
    found.sort(key=lambda row: (row["score"], row["avg_turnover"] or 0), reverse=True)
    return {
        "exchange": code, "exchange_name": rules["label"], "provider": "Twelve Data",
        "page_size": page_size,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "discovered": len(page), "universe_total": len(listings), "offset": offset,
        "next_offset": next_offset, "analyzed": len(page) - history_errors,
        "history_unavailable": history_errors, "history_error_details": history_error_details[:4], "candidates": found,
        "message": f"Twelve Data scanned {len(page)} symbols from a {len(listings)}-symbol {rules['label']} directory; {len(page) - history_errors} analyzed and {history_errors} histories unavailable. Calls are paced to respect provider limits.",
    }


def live_scan(
    exchange: str,
    min_price: float | None = None,
    max_price: float | None = None,
    min_volatility: float | None = None,
    max_volatility: float | None = None,
    min_turnover: float | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    """Discover liquid listings now, download their history, and apply user filters."""
    code = str(exchange or "").upper()
    if code not in MARKETS:
        raise ValueError("Choose a supported stock exchange before scanning.")
    rules = load_config()["exchanges"][code]
    market = MARKETS[code]

    query_parts = [
        EquityQuery("eq", ["region", market["region"]]),
        EquityQuery("is-in", ["exchange", *market["exchanges"]]),
    ]
    if offset < 0:
        raise ValueError("Scan offset must be zero or greater.")
    if min_price is not None:
        query_parts.append(EquityQuery("gte", ["intradayprice", float(min_price)]))
    if max_price is not None:
        query_parts.append(EquityQuery("lte", ["intradayprice", float(max_price)]))

    screened = yf.screen(
        EquityQuery("and", query_parts),
        offset=int(offset),
        size=MAX_SCREEN_RESULTS,
        sortField="dayvolume",
        sortAsc=False,
    )
    quotes = screened.get("quotes", []) if isinstance(screened, dict) else []
    total_value = number(screened.get("total")) if isinstance(screened, dict) else None
    universe_total = int(total_value) if total_value is not None else len(quotes)
    next_offset = int(offset) + len(quotes)
    if next_offset >= universe_total:
        next_offset = None
    symbols = list(dict.fromkeys(str(row.get("symbol", "")).strip() for row in quotes if row.get("symbol")))
    if not symbols:
        return {"exchange": code, "candidates": [], "discovered": 0, "analyzed": 0,
                "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                "offset": offset, "next_offset": None, "universe_total": universe_total,
                "message": f"Yahoo Finance returned no symbols for {market['label']} at offset {offset}."}

    # Screener symbols generally contain the Yahoo suffix already. Add it only when missing.
    def yahoo_symbol(symbol: str) -> str:
        suffix = market["suffix"]
        return symbol if not suffix or symbol.upper().endswith(suffix.upper()) else symbol + suffix

    symbols = [yahoo_symbol(symbol) for symbol in symbols]
    history_by_symbol = {}
    for start in range(0, len(symbols), HISTORY_BATCH_SIZE):
        batch = symbols[start:start + HISTORY_BATCH_SIZE]
        history = None
        for attempt in range(2):
            try:
                history = yf.download(
                    tickers=batch,
                    period=HISTORY_PERIOD,
                    interval="1d",
                    auto_adjust=False,
                    actions=False,
                    group_by="ticker",
                    progress=False,
                    threads=2,
                    timeout=35,
                )
            except Exception as exc:
                LOG.warning("yfinance history batch failed (attempt %s/%s): %s", attempt + 1, 2, exc)
            if history is not None and not history.empty:
                break
            if attempt == 0:
                time.sleep(6)
        for symbol in batch:
            history_by_symbol[symbol] = _cached_bars(
                f"yahoo:{symbol}", lambda symbol=symbol: _extract_symbol_frame(history, symbol)
            )
        if start + HISTORY_BATCH_SIZE < len(symbols):
            # Space Yahoo requests to avoid a burst from the shared Render egress IP.
            time.sleep(1.5)

    config = load_config()
    found: list[dict[str, Any]] = []
    analyzed = 0
    history_errors = 0
    for symbol in symbols:
        bars = history_by_symbol.get(symbol)
        if len(bars) < int(config["scan"]["min_history_bars"]):
            history_errors += 1
            continue
        analyzed += 1
        metrics = calculate_metrics(bars, rules, config["scoring"])
        if not metrics:
            continue
        price = number(metrics.get("price"))
        turnover = number(metrics.get("avg_turnover"))
        if price is None or turnover is None:
            continue
        if min_price is not None and price < float(min_price):
            continue
        if max_price is not None and price > float(max_price):
            continue
        if min_turnover is not None and turnover < float(min_turnover):
            continue
        if metrics.get("grade") not in config["scan"]["include_grades"]:
            continue
        history20 = metrics.get("history_20d", [])
        vol_values = [
            (float(item["high"]) - float(item["low"])) / float(item["close"]) * 100
            for item in history20 if number(item.get("high")) is not None
            and number(item.get("low")) is not None and number(item.get("close"))
            and float(item["close"]) > 0
        ]
        volatility = sum(vol_values) / len(vol_values) if vol_values else None
        if volatility is None:
            continue
        if min_volatility is not None and volatility < float(min_volatility):
            continue
        if max_volatility is not None and volatility > float(max_volatility):
            continue
        found.append({
            "ticker": symbol,
            "name": next((item.get("shortName") or item.get("longName") for item in quotes
                          if yahoo_symbol(str(item.get("symbol", ""))) == symbol), symbol),
            "exchange": code,
            "exchange_name": rules["label"],
            "currency": rules["currency"],
            "source": "yfinance live screen + daily history",
            "sector": None,
            "market_cap": None,
            "cap_type": None,
            "dividend_yield_pct": None,
            "dividend_payer": None,
            "volatility_pct": round(volatility, 4),
            **metrics,
        })

    found.sort(key=lambda row: (row["score"], row["avg_turnover"] or 0), reverse=True)
    return {
        "exchange": code,
        "exchange_name": rules["label"],
        "provider": "Yahoo Finance via yfinance",
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "discovered": len(quotes),
        "universe_total": universe_total,
        "offset": int(offset),
        "next_offset": next_offset,
        "analyzed": analyzed,
        "history_unavailable": history_errors,
        "candidates": found,
        "message": (
            f"Live scan page {int(offset) // MAX_SCREEN_RESULTS + 1}: screened {len(quotes)} volume-ranked listings "
            f"at offset {offset} of {universe_total}; analyzed {analyzed}; "
            f"{history_errors} histories unavailable; {len(found)} matched. Yahoo Finance data may be delayed."
        ),
    }


app = FastAPI(title="Stockscanner Live API", version="1.0.0")
origins = [origin.strip() for origin in os.getenv("ALLOWED_ORIGINS", "https://marthandan77-stockscanner.static.hf.space,https://marthandan77-stockscanner.hf.space,https://huggingface.co,http://localhost:8000,http://127.0.0.1:8000").split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


class ScanRequest(BaseModel):
    exchange: str
    min_price: float | None = Field(default=None, ge=0)
    max_price: float | None = Field(default=None, ge=0)
    min_volatility: float | None = Field(default=None, ge=0)
    max_volatility: float | None = Field(default=None, ge=0)
    min_turnover: float | None = Field(default=None, ge=0)
    offset: int = Field(default=0, ge=0)


@app.get("/")
def health():
    return {"status": "ready", "service": "stockscanner-live-api"}


@app.get("/health")
def health_check():
    return {
        "status": "ok",
        "providers": {
            "alpaca_us": bool(_secret_value("ALPACA_API_KEY") and _secret_value("ALPACA_SECRET_KEY")),
            "twelvedata_global": bool(_secret_value("TWELVEDATA_API_KEY")),
            "yahoo_fallback": True,
        },
    }


@app.post("/api/scan")
def scan_endpoint(payload: ScanRequest):
    if payload.min_price is not None and payload.max_price is not None and payload.min_price > payload.max_price:
        raise HTTPException(status_code=422, detail="Minimum price cannot be greater than maximum price.")
    if payload.min_volatility is not None and payload.max_volatility is not None and payload.min_volatility > payload.max_volatility:
        raise HTTPException(status_code=422, detail="Minimum volatility cannot be greater than maximum volatility.")
    if not SCAN_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="A live scan is already running. Wait for it to finish, then retry.")
    provider_errors: list[str] = []
    try:
        code = payload.exchange.upper()
        scan_args = payload.model_dump(exclude={"exchange"})
        primary_provider = None
        if payload.exchange.upper() == "US" and _secret_value("ALPACA_API_KEY") and _secret_value("ALPACA_SECRET_KEY"):
            primary_provider = "Alpaca"
            try:
                result = _alpaca_us_scan(**scan_args)
                if result.get("discovered", 0) and result.get("analyzed", 0) == 0 and result.get("history_unavailable", 0) >= result.get("discovered", 0):
                    raise RuntimeError("Alpaca returned no usable price history for this scan page")
                return result
            except Exception as exc:
                provider_errors.append(f"Alpaca: {str(exc)[:180]}")
                LOG.exception("Alpaca scan failed")
        if payload.exchange.upper() in {"SGX", "KLSE", "IDX"} and _secret_value("TWELVEDATA_API_KEY"):
            primary_provider = "Twelve Data"
            try:
                result = _twelvedata_scan(**scan_args, code=code)
                if result.get("discovered", 0) and result.get("analyzed", 0) == 0 and result.get("history_unavailable", 0) >= result.get("discovered", 0):
                    details = "; ".join(result.get("history_error_details", [])[:2])
                    reason = f"all {result.get('discovered')} symbols lacked usable history"
                    if details:
                        reason += f" ({details})"
                    raise RuntimeError(reason[:260])
                return result
            except Exception as exc:
                provider_errors.append(f"Twelve Data: {str(exc)[:180]}")
                LOG.exception("Twelve Data scan failed for %s", payload.exchange)
        result = live_scan(**payload.model_dump())
        if provider_errors:
            result["fallback_from"] = primary_provider
            result["message"] = (
                f"{primary_provider} failed for this page; used Yahoo Finance fallback. "
                f"{'; '.join(provider_errors)}. {result.get('message', '')}"
            ).strip()
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        LOG.exception("Live scan failed for %s", payload.exchange)
        reason = str(exc)
        if "429" in reason or "Too Many Requests" in reason or "Rate limited" in reason:
            prefix = "Yahoo Finance is rate limiting this Render service."
            configured = health_check()["providers"]
            if not configured["alpaca_us"] and payload.exchange.upper() == "US":
                provider_errors.append("Alpaca bulk US fallback has no API credentials configured")
            if not configured["twelvedata_global"] and payload.exchange.upper() != "US":
                provider_errors.append("Twelve Data fallback has no API key configured")
            detail = f"{prefix} " + " ".join(provider_errors) + " Wait for Yahoo's limit to clear or configure a fallback provider in Render."
            raise HTTPException(status_code=503, detail=detail) from exc
        detail = "Live market scan failed. " + " ".join(provider_errors + [reason[:240]])
        raise HTTPException(status_code=502, detail=detail) from exc
    finally:
        SCAN_LOCK.release()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "7860")))
