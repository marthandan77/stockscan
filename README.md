---
title: Volatility Harvest Scanner
emoji: 🔎
colorFrom: blue
colorTo: green
sdk: static
pinned: false
---

# Volatility Harvest Scanner

On-demand exchange screening for US, SGX, Bursa Malaysia, and Indonesia. The Hugging Face static dashboard calls the Python backend in `app.py`, which queries Yahoo Finance's exchange screener, downloads daily OHLCV history with yfinance, calculates range and volatility statistics, and returns matching candidates. Scan results are fetched on each scan, not read from cached JSON.

This is a research screener. It uses daily bars, which may be delayed, and does not provide a real-time streaming feed or a buy/sell signal.

## Live data flow

1. The selected exchange is screened through Yahoo Finance using its supported exchange code.
2. Up to 250 results, ordered by reported trading volume, are downloaded with yfinance.
3. The app calculates each symbol's 20-session daily volatility, typical daily range, average turnover, and scanner quality.
4. Price, volatility, and optional turnover bands are applied to the fresh result set.

Yahoo Finance coverage varies by exchange. A 250-symbol screen is not an exhaustive scan of every security listed on the exchange. Search results can be delayed or unavailable when Yahoo limits requests.

## Hosting

The dashboard is a Static Space and cannot run Python itself. The Python live endpoint must run on a separate server that supports Gradio Server mode. Do not put server credentials in the static page.

## Local run

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

Open `http://localhost:7860` and press **Scan Exchange Live**.

## Legacy batch snapshot

`scanner/run_scan.py` and `.github/workflows/daily_scan.yml` remain available for a manual cached snapshot. The live dashboard does not call that workflow. Only the legacy workflow needs `TWELVEDATA_API_KEY`, `ALPACA_API_KEY`, and `ALPACA_SECRET_KEY` GitHub Actions secrets.

## Metrics

- **Average daily range:** Mean high-low price difference over the latest 14 available sessions.
- **Daily volatility:** Mean of `(high - low) / close` over the latest 20 sessions.
- **Average turnover:** Mean of close multiplied by volume over the latest 20 sessions.
- **Score:** Existing range-consistency, ATR-normalized volatility, gap, and ADX-based quality score. ATR is only an internal scoring input; the interface has no ATR controls.

Yahoo Finance does not promise a specific scan completion time, data freshness, or availability. Results are for research and not a promise of profit.
