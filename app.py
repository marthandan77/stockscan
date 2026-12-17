"""Live Yahoo Finance screener and daily-history API for the Stockscanner Space."""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yfinance as yf
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from yfinance import EquityQuery

from scanner.run_scan import calculate_metrics, load_config, number

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger("stockscanner.live")
MAX_SCREEN_RESULTS = max(1, min(int(os.getenv("SCAN_PAGE_SIZE", "50")), 250))  # Smaller pages reduce Yahoo rate-limit bursts.
HISTORY_BATCH_SIZE = 5
HISTORY_PERIOD = "6mo"
SCAN_LOCK = threading.Lock()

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
            history_by_symbol[symbol] = _extract_symbol_frame(history, symbol)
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
    return {"status": "ok"}


@app.post("/api/scan")
def scan_endpoint(payload: ScanRequest):
    if payload.min_price is not None and payload.max_price is not None and payload.min_price > payload.max_price:
        raise HTTPException(status_code=422, detail="Minimum price cannot be greater than maximum price.")
    if payload.min_volatility is not None and payload.max_volatility is not None and payload.min_volatility > payload.max_volatility:
        raise HTTPException(status_code=422, detail="Minimum volatility cannot be greater than maximum volatility.")
    if not SCAN_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="A live scan is already running. Wait for it to finish, then retry.")
    try:
        return live_scan(**payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        LOG.exception("Live Yahoo Finance scan failed for %s", payload.exchange)
        raise HTTPException(status_code=502, detail=f"Yahoo Finance scan failed: {str(exc)[:240]}") from exc
    finally:
        SCAN_LOCK.release()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "7860")))
