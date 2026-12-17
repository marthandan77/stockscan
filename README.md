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

1. The selected exchange and share-price band are screened through Yahoo Finance using its supported exchange code.
2. Each request scans one page of up to 50 results, ordered by reported trading volume. The API downloads daily history in small batches to reduce Yahoo rate-limit bursts. **Scan Next** pages through remaining matches instead of requesting the whole exchange at once.
3. yfinance downloads daily history for that page. The app calculates each symbol's 20-session daily volatility, typical daily range, average turnover, and scanner quality.
4. Volatility and optional turnover bands are applied to the fresh result set. The coverage counter shows analyzed symbols against Yahoo's reported screen total.

Yahoo Finance coverage varies by exchange. A page of 50 symbols is not an exhaustive scan of every security listed on the exchange. Search results can be delayed or unavailable when Yahoo limits requests.

## Hosting

The dashboard is a Static Space and cannot run Python itself. `render.yaml` defines a small FastAPI service for the live endpoint. Render serves the Python runtime while the page stays on HF. The page sends requests to the backend URL configured in the HF Space's public `STOCKSCAN_API_URL` variable. The backend permits requests from this Space's static origin.

The Render Free web service sleeps after 15 minutes without a request, so the first scan after idle can take about a minute to wake. Yahoo may take additional time to scan and fetch history.

## Local run

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python app.py
```

In a second terminal, serve the page with `py -m http.server 8000 --directory site`. Open `http://localhost:8000/?api=http://127.0.0.1:7860`, then press **Scan Exchange Live**. Use **Scan Next** to move through additional volume-ranked pages.

## Deploy the live backend

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/marthandan77/stockscan)

Open the Blueprint above and approve the free `stockscanner-live-api` web service. After Render deploys, open the service URL ending in `onrender.com/health` and confirm it returns `{"status":"ok"}`. In Hugging Face Space **Settings → Variables**, set the public variable `STOCKSCAN_API_URL` to the service's base URL, without `/health` or `/api/scan`. Refresh the Static Space and scan an exchange. If the GitHub repository is private, authorize Render's GitHub app for this repository.

## Legacy batch snapshot

The legacy cached snapshot workflow is manual-only and is not used by the dashboard. The live scan does not require GitHub Actions, GitHub secrets, or a market-data API key; GitHub is used as the source repository for Render deployment.

## Metrics

- **Average daily range:** Mean high-low price difference over the latest 14 available sessions.
- **Daily volatility:** Mean of `(high - low) / close` over the latest 20 sessions.
- **Average turnover:** Mean of close multiplied by volume over the latest 20 sessions.
- **Score:** Existing range-consistency, ATR-normalized volatility, gap, and ADX-based quality score. ATR is only an internal scoring input; the interface has no ATR controls.

Yahoo Finance does not promise a specific scan completion time, data freshness, or availability. Results are for research and not a promise of profit.
