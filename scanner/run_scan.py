"""Build a daily, multi-exchange stock research shortlist."""
from __future__ import annotations

import json
import logging
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests
import yaml

ROOT = Path(__file__).resolve().parents[1]
LOG = logging.getLogger("stockscan")
TWELVE_BASE = "https://api.twelvedata.com"
ALPACA_BASE = "https://data.alpaca.markets/v2/stocks"
LAST_TWELVEDATA_REQUEST = 0.0
SECRET_ALIASES = {
    "TWELVEDATA_API_KEY": ("TWELVEDATA_API_KEY",),
    "ALPACA_API_KEY": ("ALPACA_API_KEY", "ALPACA_API_KEY_ID"),
    "ALPACA_SECRET_KEY": ("ALPACA_SECRET_KEY", "ALPACA_API_SECRET_KEY"),
}


def load_config() -> dict[str, Any]:
    with (ROOT / "scanner" / "config.yaml").open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def exchange_symbol(raw: str) -> tuple[str, str]:
    """Return source ticker and TradingView exchange, e.g. SGX:S68 -> (S68, SGX)."""
    value = str(raw).strip()
    if ":" in value:
        exch, symbol = value.split(":", 1)
        return symbol.strip(), exch.strip().upper()
    return value, ""


def secret_value(name: str) -> str:
    """Read provider credentials from environment variables or Render Secret Files."""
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


def discover_candidates(config: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Use TradingView's screener as a cheap prefilter; history calls are capped."""
    try:
        from tradingview_screener import Query, col
    except ImportError as exc:
        raise RuntimeError("tradingview-screener is required for universe discovery") from exc

    result: dict[str, list[dict[str, Any]]] = {}
    for code, rules in config["exchanges"].items():
        found: dict[str, dict[str, Any]] = {}
        for tv_exchange in rules["tradingview_exchanges"]:
            try:
                base_fields = ["name", "close", "volume", "market_cap_basic", "sector"]
                query_args = {
                    "exchange_filter": col("exchange") == tv_exchange,
                    "price_filter": col("close").between(rules["price_min"], rules["price_max"]),
                }
                def make_query(fields: list[str]):
                    return (Query().select(*fields)
                            .where(query_args["exchange_filter"], query_args["price_filter"])
                            .order_by("volume", ascending=False)
                            .limit(int(config["scan"]["max_symbols_per_exchange"])))
                try:
                    _, frame = make_query(base_fields + ["dividend_yield_recent"]).get_scanner_data()
                except Exception:
                    # Some exchanges do not publish dividend columns through the screener.
                    _, frame = make_query(base_fields).get_scanner_data()
                for row in frame.to_dict("records"):
                    raw = str(row.get("ticker", ""))
                    ticker, _ = exchange_symbol(raw)
                    if not ticker:
                        continue
                    close = number(row.get("close"))
                    volume = number(row.get("volume"))
                    turnover = close * volume if close is not None and volume is not None else None
                    if close is None or turnover is None or turnover < rules["min_turnover"]:
                        continue
                    found[ticker] = {
                        "ticker": ticker,
                        "name": row.get("name") or ticker,
                        "price_hint": close,
                        "turnover_hint": turnover,
                        "market_cap": number(row.get("market_cap_basic")),
                        "dividend_yield_pct": number(row.get("dividend_yield_recent")),
                        "sector": row.get("sector"),
                        "tv_exchange": tv_exchange,
                    }
            except Exception as exc:  # A single unavailable exchange must not block other markets.
                LOG.warning("TradingView discovery failed for %s/%s: %s", code, tv_exchange, exc)

        # If screening is unavailable, use the small config list as a connectivity fallback.
        if not found:
            LOG.warning("No screener results for %s; using configured fallback symbols", code)
            for symbol in rules.get("fallback_symbols", []):
                ticker, _ = exchange_symbol(symbol)
                found[ticker] = {"ticker": ticker, "name": ticker, "market_cap": None, "sector": None}
        candidates = list(found.values())
        candidates.sort(key=lambda item: item.get("turnover_hint") or 0, reverse=True)
        limit = int(config["scan"]["max_symbols_per_exchange"])
        result[code] = candidates[:limit]
        LOG.info("%s: %d symbols queued for history", code, len(result[code]))
    return result


def number(value: Any) -> float | None:
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def normalize_bars(rows: list[dict[str, Any]]) -> pd.DataFrame:
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame
    frame = frame.rename(columns={"datetime": "date", "timestamp": "date"})
    frame["date"] = pd.to_datetime(frame["date"], errors="coerce", utc=True).dt.date.astype("string")
    for key in ("open", "high", "low", "close", "volume"):
        if key not in frame:
            frame[key] = np.nan
        frame[key] = pd.to_numeric(frame[key], errors="coerce")
    frame = frame.dropna(subset=["date", "open", "high", "low", "close"]).sort_values("date")
    return frame.drop_duplicates("date", keep="last").reset_index(drop=True)


def fetch_twelvedata(symbol: str, exchange: str, currency: str, days: int, timeout: int,
                     min_interval: float) -> pd.DataFrame:
    global LAST_TWELVEDATA_REQUEST
    api_key = secret_value("TWELVEDATA_API_KEY")
    if not api_key:
        raise RuntimeError("TWELVEDATA_API_KEY is not configured")
    remaining = min_interval - (time.monotonic() - LAST_TWELVEDATA_REQUEST)
    if LAST_TWELVEDATA_REQUEST and remaining > 0:
        time.sleep(remaining)
    LAST_TWELVEDATA_REQUEST = time.monotonic()
    params = {
        "symbol": symbol,
        "interval": "1day",
        "outputsize": min(max(days, 60), 5000),
        "order": "ASC",
        "apikey": api_key,
    }
    if exchange:
        params["exchange"] = exchange
    try:
        response = requests.get(f"{TWELVE_BASE}/time_series", params=params, timeout=timeout)
    except requests.RequestException as exc:
        # Do not include requests' prepared URL because the API key is a query parameter.
        raise RuntimeError(f"Twelve Data request failed ({type(exc).__name__})") from None
    if response.status_code == 429:
        raise RuntimeError("Twelve Data rate limit reached")
    if not response.ok:
        try:
            error_payload = response.json()
            provider_message = str(error_payload.get("message", "")).strip()
        except (ValueError, AttributeError):
            provider_message = ""
        suffix = f": {provider_message[:160]}" if provider_message else ""
        raise RuntimeError(f"Twelve Data returned HTTP {response.status_code}{suffix}")
    payload = response.json()
    if payload.get("status") == "error" or "values" not in payload:
        raise RuntimeError(payload.get("message", "Twelve Data returned no values"))
    frame = normalize_bars(payload["values"])
    if not frame.empty:
        frame["volume"] = pd.to_numeric(frame["volume"], errors="coerce")
    return frame


def fetch_alpaca(symbol: str, days: int, timeout: int) -> pd.DataFrame:
    key = secret_value("ALPACA_API_KEY")
    secret = secret_value("ALPACA_SECRET_KEY")
    if not key or not secret:
        raise RuntimeError("Alpaca credentials are not configured")
    start = (datetime.now(timezone.utc) - timedelta(days=days + 20)).date().isoformat()
    response = requests.get(
        f"{ALPACA_BASE}/{symbol}/bars",
        params={"timeframe": "1Day", "start": start, "limit": 10000, "adjustment": "all", "feed": "iex"},
        headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret},
        timeout=timeout,
    )
    response.raise_for_status()
    payload = response.json()
    bars = payload.get("bars") or []
    normalized = [{"date": row.get("t"), "open": row.get("o"), "high": row.get("h"),
                   "low": row.get("l"), "close": row.get("c"), "volume": row.get("v")}
                  for row in bars]
    return normalize_bars(normalized)


def fetch_yfinance(symbol: str, suffix: str, days: int) -> pd.DataFrame:
    import yfinance as yf

    yf_symbol = symbol if symbol.upper().endswith(suffix.upper()) else f"{symbol}{suffix}"
    start = (datetime.now(timezone.utc) - timedelta(days=max(days, 60))).date().isoformat()
    data = yf.download(yf_symbol, start=start, interval="1d", auto_adjust=False,
                       actions=True, progress=False, threads=False, timeout=25)
    if data is None or data.empty:
        raise RuntimeError("yfinance returned no history")
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = data.columns.get_level_values(0)
    data = data.reset_index()
    data.columns = [str(c).lower().replace(" ", "_") for c in data.columns]
    date_col = "date" if "date" in data else "datetime"
    rows = []
    for row in data.to_dict("records"):
        rows.append({"date": row.get(date_col), "open": row.get("open"), "high": row.get("high"),
                     "low": row.get("low"), "close": row.get("close"), "volume": row.get("volume"),
                     "dividends": row.get("dividends", 0)})
    return normalize_bars(rows)


def wilder(values: pd.Series, period: int) -> pd.Series:
    return values.ewm(alpha=1 / period, min_periods=period, adjust=False).mean()


def calculate_metrics(frame: pd.DataFrame, rules: dict[str, Any], scoring: dict[str, Any]) -> dict[str, Any] | None:
    bars = frame.copy().sort_values("date").reset_index(drop=True)
    if len(bars) < 30:
        return None
    prev_close = bars["close"].shift(1)
    tr = pd.concat([(bars["high"] - bars["low"]), (bars["high"] - prev_close).abs(),
                    (bars["low"] - prev_close).abs()], axis=1).max(axis=1)
    up = bars["high"].diff()
    down = -bars["low"].diff()
    plus_dm = up.where((up > down) & (up > 0), 0.0)
    minus_dm = down.where((down > up) & (down > 0), 0.0)
    atr = wilder(tr, 14)
    plus_di = 100 * wilder(plus_dm, 14) / atr.replace(0, np.nan)
    minus_di = 100 * wilder(minus_dm, 14) / atr.replace(0, np.nan)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    adx = wilder(dx, 14)

    atr14 = number(atr.iloc[-1])
    last_close = number(bars["close"].iloc[-1])
    adx14 = number(adx.iloc[-1])
    if not atr14 or not last_close or adx14 is None:
        return None
    ranges = (bars["high"] - bars["low"]).tail(20)
    mean_range = number(ranges.tail(14).mean())
    if mean_range is None or mean_range <= 0:
        return None
    range_mean20 = number(ranges.mean())
    range_cv = (number(ranges.std(ddof=0)) / range_mean20) if range_mean20 else None
    if range_cv is None:
        return None
    intraday_ratio = mean_range / atr14 if atr14 > 0 else 0
    atr_pct = atr14 / last_close * 100
    mean_turnover = number((bars["close"] * bars["volume"]).tail(20).mean())
    weights = (
        0.35 * min(max(intraday_ratio, 0.0), 1.0)
        + 0.30 * max(0.0, 1.0 - range_cv)
        + 0.20 * min(max(atr_pct / float(scoring["atr_pct_normalizer"]), 0.0), 1.0)
        + 0.15 * (1.0 if adx14 < scoring["adx_chop_threshold"] else
                  max(0.0, 1.0 - (adx14 - scoring["adx_chop_threshold"]) /
                      (scoring["adx_trend_threshold"] - scoring["adx_chop_threshold"])))
    )
    score = round(100 * weights, 1)
    grade = "A" if score >= scoring["grade_a"] else "B" if score >= scoring["grade_b"] else \
            "C" if score >= scoring["grade_c"] else "D"
    clean_history = []
    for row in bars.tail(20).to_dict("records"):
        clean_history.append({"date": str(row["date"]), **{k: rounded(number(row.get(k)), 6) for k in
                              ("open", "high", "low", "close")}})
    return {
        "price": rounded(last_close, 6),
        "atr_14": rounded(atr14, 6),
        "atr_pct": rounded(atr_pct, 4),
        "avg_intraday_range": rounded(mean_range, 6),
        "est_harvest_60": rounded(mean_range * 0.60, 6),
        "intraday_ratio": rounded(intraday_ratio, 4),
        "range_cv": rounded(range_cv, 4),
        "adx_14": rounded(adx14, 3),
        "avg_turnover": rounded(mean_turnover, 2),
        "score": score,
        "grade": grade,
        "history_20d": clean_history,
        "last_bar_date": str(bars["date"].iloc[-1]),
    }


def rounded(value: float | None, digits: int) -> float | None:
    return round(value, digits) if value is not None else None


def cap_category(market_cap: float | None, currency: str) -> str | None:
    if market_cap is None:
        return None
    # Approximate USD conversion is used only to assign the familiar size label.
    # The original value and local currency remain available in the output.
    usd_per_unit = {"USD": 1.0, "SGD": 0.74, "MYR": 0.23, "IDR": 0.000063}.get(currency, 1.0)
    usd_value = market_cap * usd_per_unit
    if usd_value < 300_000_000:
        return "Micro"
    if usd_value < 2_000_000_000:
        return "Small"
    if usd_value < 10_000_000_000:
        return "Mid"
    if usd_value < 200_000_000_000:
        return "Large"
    return "Mega"


def scan(config: dict[str, Any]) -> dict[str, Any]:
    universe = discover_candidates(config)
    scan_cfg = config["scan"]
    output: list[dict[str, Any]] = []
    counts: dict[str, dict[str, int]] = {}
    yfinance_budget = {code: int(scan_cfg["max_yfinance_fallbacks_per_exchange"]) for code in universe}
    for code, symbols in universe.items():
        rules = config["exchanges"][code]
        counts[code] = {"discovered": len(symbols), "analyzed": 0, "failed": 0, "kept": 0}
        for item in symbols:
            ticker = item["ticker"]
            frame = None
            errors = []
            try:
                frame = fetch_twelvedata(ticker, item.get("tv_exchange") or rules["twelvedata_exchange"], rules["currency"],
                                         int(scan_cfg["history_days"]), int(scan_cfg["request_timeout_seconds"]),
                                         float(scan_cfg["twelvedata_min_interval_seconds"]))
                source = "twelvedata"
            except Exception as exc:
                errors.append(f"Twelve Data: {exc}")
                if code == "US" and rules.get("alpaca"):
                    try:
                        frame = fetch_alpaca(ticker, int(scan_cfg["history_days"]),
                                             int(scan_cfg["request_timeout_seconds"]))
                        source = "alpaca"
                    except Exception as alpaca_exc:
                        errors.append(f"Alpaca: {alpaca_exc}")
            if (frame is None or len(frame) < int(scan_cfg["min_history_bars"])) and yfinance_budget[code] > 0:
                try:
                    frame = fetch_yfinance(ticker, rules["yf_suffix"], int(scan_cfg["history_days"]))
                    source = "yfinance"
                    yfinance_budget[code] -= 1
                except Exception as yf_exc:
                    errors.append(f"yfinance: {yf_exc}")
            if frame is None or len(frame) < int(scan_cfg["min_history_bars"]):
                counts[code]["failed"] += 1
                LOG.info("Skipping %s (%s bars): %s", ticker, len(frame) if frame is not None else 0,
                         " | ".join(errors)[-500:])
                continue
            metrics = calculate_metrics(frame, rules, config["scoring"])
            if not metrics:
                counts[code]["failed"] += 1
                continue
            counts[code]["analyzed"] += 1
            # Respect configured bounds and liquidity using the fetched bars, not a stale quote.
            if not rules["price_min"] <= metrics["price"] <= rules["price_max"]:
                continue
            if metrics["avg_turnover"] is None or metrics["avg_turnover"] < rules["min_turnover"]:
                continue
            if metrics["grade"] not in scan_cfg["include_grades"]:
                continue
            cap = item.get("market_cap")
            output.append({
                "ticker": ticker,
                "name": item.get("name") or ticker,
                "exchange": code,
                "exchange_name": rules["label"],
                "currency": rules["currency"],
                "source": source,
                "sector": item.get("sector"),
                "market_cap": rounded(number(cap), 2),
                "market_cap_currency": rules["currency"] if cap is not None else None,
                "cap_type": cap_category(number(cap), rules["currency"]),
                "dividend_yield_pct": item.get("dividend_yield_pct"),
                "dividend_payer": (item.get("dividend_yield_pct") > 0) if item.get("dividend_yield_pct") is not None else None,
                **metrics,
            })
            counts[code]["kept"] += 1

    output.sort(key=lambda row: (row["score"], row["avg_turnover"] or 0), reverse=True)
    return {
        "schema_version": 1,
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "scan_status": "ok" if output else "empty",
        "scan_counts": counts,
        "exchanges": {code: {"name": rules["label"], "currency": rules["currency"],
                             "price_min": rules["price_min"], "price_max": rules["price_max"],
                             "min_turnover": rules["min_turnover"]}
                      for code, rules in config["exchanges"].items()},
        "filter_options": {
            "cap_types": ["Micro", "Small", "Mid", "Large", "Mega"],
            "dividend_data_available": any(row.get("dividend_yield_pct") is not None for row in output),
            "notes": "Market cap and dividend yield come from the discovery screener when listed; values can be unavailable for some markets.",
        },
        "candidates": output,
    }


def main() -> int:
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")
    config = load_config()
    output_path = (ROOT / "scanner" / config["scan"]["output_file"]).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    previous = None
    if output_path.exists():
        try:
            previous = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    try:
        payload = scan(config)
    except Exception:
        LOG.exception("Scan setup failed")
        return 1
    scan_cfg_keep = config["scan"].get("keep_previous_data_on_total_failure", True)
    if payload["scan_status"] == "empty" and scan_cfg_keep:
        # Do not replace a useful published list with an empty file if providers are unavailable.
        if previous and previous.get("candidates"):
            payload["candidates"] = previous["candidates"]
            payload["scan_status"] = "stale"
            payload["attempted_at"] = payload["updated_at"]
            payload["updated_at"] = previous.get("updated_at")
            LOG.warning("No candidates produced; retaining previous data because keep_previous_data_on_total_failure=%s", scan_cfg_keep)
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    LOG.info("Wrote %d candidates to %s", len(payload["candidates"]), output_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
