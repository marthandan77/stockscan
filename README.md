---
title: Volatility Harvest Scanner
emoji: 🔎
colorFrom: blue
colorTo: green
sdk: static
pinned: false
---

# Volatility Harvest Scanner

On-demand exchange screening for US, SGX, Bursa Malaysia, and Indonesia. The Hugging Face static dashboard calls the Python backend in `app.py`. It uses Alpaca bulk US market data when credentials are configured, Twelve Data's stock directory and daily history for supported international markets when configured, then Yahoo Finance as a fallback. Candidate lists are calculated for each scan. Only raw daily bars are briefly cached in backend memory to avoid re-downloading history on page changes.

This is a research screener. It uses daily bars, which may be delayed, and does not provide a real-time streaming feed or a buy/sell signal.

## Live data flow

1. The selected exchange is screened through its configured data source.
2. US scans use bulk Alpaca IEX snapshots to order listings by reported daily volume, then fetch history for one page. IEX volume is a partial-market liquidity measure.
3. International scans can use the Twelve Data stock directory and daily history. The default page contains four symbols to respect the free plan's eight API credits per minute. The key's plan must cover the selected exchange.
4. Yahoo Finance remains the fallback. It can rate-limit shared cloud addresses. The API returns the active provider and includes the available fallback status in `/health`.
5. **Scan Next** advances through the selected provider's symbol directory. The dashboard reports how many securities it analyzed.

Provider coverage, exchange entitlements and request limits differ. Each scan page covers part of the exchange. This scanner uses daily OHLCV bars, which may be delayed and may not include every venue or security.

## Hosting

The dashboard is a Static Space and cannot run Python itself. `render.yaml` defines a small FastAPI service for the live endpoint. Render serves the Python runtime while the page stays on HF. The page sends requests to the backend URL configured in the HF Space's public `STOCKSCAN_API_URL` variable. The backend permits requests from this Space's static origin.

The Render Free web service sleeps after inactivity. The Space calls `/health` when opened to wake the backend before a scan. A first request can still take about a minute while Render starts.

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

Open the Blueprint above and approve the free `stockscanner-live-api` web service. Add Alpaca and Twelve Data credentials in Render's Environment Variables or Secret Files. The backend reads `ALPACA_API_KEY` or `ALPACA_API_KEY_ID`, `ALPACA_SECRET_KEY` or `ALPACA_API_SECRET_KEY`, and `TWELVEDATA_API_KEY` from either location. For international scans, confirm the Twelve Data plan covers the selected exchange. Keys remain on Render and are not sent to the browser. The Blueprint declares environment-variable placeholders, but Render does not populate secret values when syncing an existing service. `/health` reports which providers are configured without exposing credentials. In Hugging Face Space **Settings → Variables**, set `STOCKSCAN_API_URL` to the backend base URL and refresh the Space.

## Legacy batch snapshot

The legacy cached snapshot workflow is manual-only and is not used by the dashboard. GitHub stores source code and deploys the Render backend.

## Metrics

- **Average daily range:** Mean high-low price difference over the latest 14 available sessions.
- **Daily volatility:** Mean of `(high - low) / close` over the latest 20 sessions.
- **Average turnover:** Mean of close multiplied by volume over the latest 20 sessions.
- **Score:** Existing range-consistency, ATR-normalized volatility, gap, and ADX-based quality score. ATR is only an internal scoring input; the interface has no ATR controls.

Yahoo Finance does not promise a specific scan completion time, data freshness, or availability. Results are for research and not a promise of profit.
