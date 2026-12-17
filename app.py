"""Live Yahoo Finance screener and daily-history API for the Stockscanner Space."""
from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import gradio as gr
import yfinance as yf
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from yfinance import EquityQuery

from scanner.run_scan import calculate_metrics, load_config, number

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "site"
LOG = logging.getLogger("stockscanner.live")
MAX_SCREEN_RESULTS = 250  # Yahoo Finance's documented maximum per screener request.
HISTORY_PERIOD = "6mo"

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
    if min_price is not None:
        query_parts.append(EquityQuery("gte", ["intradayprice", float(min_price)]))
    if max_price is not None:
        query_parts.append(EquityQuery("lte", ["intradayprice", float(max_price)]))

    screened = yf.screen(
        EquityQuery("and", query_parts),
        offset=0,
        size=MAX_SCREEN_RESULTS,
        sortField="dayvolume",
        sortAsc=False,
    )
    quotes = screened.get("quotes", []) if isinstance(screened, dict) else []
    symbols = list(dict.fromkeys(str(row.get("symbol", "")).strip() for row in quotes if row.get("symbol")))
    if not symbols:
        return {"exchange": code, "candidates": [], "discovered": 0, "analyzed": 0,
                "message": f"Yahoo Finance returned no symbols for {market['label']}."}

    # Screener symbols generally contain the Yahoo suffix already. Add it only when missing.
    def yahoo_symbol(symbol: str) -> str:
        suffix = market["suffix"]
        return symbol if not suffix or symbol.upper().endswith(suffix.upper()) else symbol + suffix

    symbols = [yahoo_symbol(symbol) for symbol in symbols]
    history = yf.download(
        tickers=symbols,
        period=HISTORY_PERIOD,
        interval="1d",
        auto_adjust=False,
        actions=False,
        group_by="ticker",
        progress=False,
        threads=True,
        timeout=35,
    )

    config = load_config()
    found: list[dict[str, Any]] = []
    analyzed = 0
    history_errors = 0
    for symbol in symbols:
        bars = _extract_symbol_frame(history, symbol)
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
        "analyzed": analyzed,
        "history_unavailable": history_errors,
        "candidates": found,
        "message": (
            f"Live scan: screened {len(quotes)} highest-volume listings; analyzed {analyzed} with daily history; "
            f"{len(found)} matched. Yahoo Finance data may be delayed."
        ),
    }


app = gr.Server()
origins = [origin.strip() for origin in os.getenv("ALLOWED_ORIGINS", "https://marthandan77-stockscanner.static.hf.space,http://localhost:8000,http://127.0.0.1:8000").split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
app.api(name="live_scan", concurrency_limit=1)(live_scan)


@app.get("/", include_in_schema=False)
async def homepage():
    return FileResponse(SITE / "index.html")


@app.get("/app.js", include_in_schema=False)
async def frontend_script():
    return FileResponse(SITE / "app.js", media_type="text/javascript")


@app.get("/styles.css", include_in_schema=False)
async def frontend_styles():
    return FileResponse(SITE / "styles.css", media_type="text/css")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    app.launch(server_name="0.0.0.0", server_port=int(os.getenv("PORT", "7860")))
