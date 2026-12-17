---
title: Volatility Harvest Scanner
emoji: 🔎
colorFrom: blue
colorTo: green
sdk: static
pinned: false
---

# Volatility Harvest Scanner

A scheduled research scanner for US, SGX, Bursa Malaysia, and Indonesia equities. GitHub Actions discovers liquid candidates, downloads daily bars, calculates historical range metrics, and writes `site/data/candidates.json`. The same workflow can publish the static dashboard in `site/` to a Hugging Face Space.

This is a screening and research tool. Its harvest estimate is a historical range statistic, not a promise of profit or a live buy/sell signal.

## Data flow

1. TradingView's stock screener provides a broad prefilter and metadata (price, volume, market cap, sector, and dividend yield where available). Results are capped by `scanner/config.yaml` before requesting historical bars.
2. Twelve Data is the primary historical OHLCV source across configured exchanges.
3. Alpaca is tried as a US-only fallback when Twelve Data fails.
4. yfinance is a limited last-resort fallback, capped per exchange.
5. The scanner keeps only A/B/C grades that satisfy each exchange's broad price and turnover bounds.
6. The Actions workflow commits the refreshed JSON. `site/index.html` reads the latest snapshot locally; no API key is exposed to the browser. The page's **Search candidates** button applies exchange and range filters to that snapshot and does not launch a new provider scan.

The scanner defaults to at most 35 historical symbol requests per exchange, or 140 across the four configured market groups, paced at 8 seconds per Twelve Data request for Basic-plan rate limits. Adjust `max_symbols_per_exchange`, `twelvedata_min_interval_seconds`, and `max_yfinance_fallbacks_per_exchange` in `scanner/config.yaml` to fit your account quotas. TradingView discovery is a convenience prefilter, not a guaranteed data service; the scanner has small fallback ticker lists and records missing results.

## Add GitHub API secrets

In the repository, open **Settings → Secrets and variables → Actions → New repository secret** and add:

- `TWELVEDATA_API_KEY`
- `ALPACA_API_KEY`
- `ALPACA_SECRET_KEY`
- `HF_TOKEN` (optional; a Hugging Face write token to enable dashboard publishing)
- `HF_SPACE_ID` (optional; Space ID in `owner/space-name` form)

Keys are only passed to the Actions job. If a source key is absent, the source is skipped and configured fallbacks are attempted. Never put keys in `config.yaml`, `site/`, or committed files.

Check your Twelve Data plan for access to each exchange and its history endpoint. A public static site also publishes the generated data, so confirm your provider's display and redistribution terms before making the dashboard public.

## Run locally

Python 3.11 or newer is recommended.

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r scanner/requirements.txt
$env:TWELVEDATA_API_KEY = "your-key"
$env:ALPACA_API_KEY = "your-key"
$env:ALPACA_SECRET_KEY = "your-secret"
python scanner/run_scan.py
```

You can preview the dashboard with any local static server from the repository root, for example:

```powershell
py -m http.server 8000 --directory site
```

Then open `http://localhost:8000`. The included JSON is an empty initial dataset, not fabricated market results.

## Run on GitHub

The workflow is in `.github/workflows/daily_scan.yml`. It runs on weekdays, on relevant pushes to `main`, and supports manual runs from **Actions → Daily stock scan → Run workflow**. It commits `site/data/candidates.json` only when the contents change. The scheduled UTC time is after the configured Asian market sessions; US history should also have a completed daily bar by then. Push the two optional Hugging Face secrets to have every workflow run deploy the latest static page automatically. Without them, scanning and JSON updates still run and the deploy step safely skips.

## Scanner metrics

- **ATR (14):** Wilder average true range in the instrument's trading currency.
- **ATR %:** ATR divided by the most recent close.
- **Average daily range:** Mean high-low range over the latest 14 sessions.
- **Intraday ratio:** Average high-low range divided by ATR; lower values suggest more of the movement came from gaps.
- **Range CV:** Standard deviation divided by mean of the last 20 daily high-low ranges; lower is more consistent.
- **ADX (14):** Wilder trend strength; lower ADX is favored for range-style research.
- **Harvest estimate:** 60% of average daily range, before spread, fees, slippage, and execution constraints.
- **Score:** Weighted combination of intraday ratio, range consistency, normalized ATR%, and an ADX-based chop preference. Grades: A ≥ 80, B ≥ 65, C ≥ 50, D below 50. Only A/B/C are emitted.

## Dashboard search

Choose one exchange, set a local-currency share-price band and a daily volatility percentage band, optionally set a minimum average turnover, and press **Search Candidates**. Volatility is the mean of `(high - low) / close` over the latest 20 sessions. Results show ticker, price, typical daily range, volatility, average turnover, and scanner quality; selecting a row opens its recent range history. The exchange and price defaults use the limits in the latest data snapshot.

Search applies filters to the latest scheduled scan in `site/data/candidates.json`; it does not call a market-data API or start a fresh scan. To scan the selected exchange on demand from the page, the app needs a server-side endpoint that holds provider keys and runs the scanner. Do not place GitHub Actions secrets in this public static page.

Market cap is kept with the exchange currency and converted approximately to USD only to assign the Micro/Small/Mid/Large/Mega tag. Missing fundamentals remain blank. Cap and dividend coverage depends on the discovery source's data for each exchange.

## Hugging Face deployment

The `site/` directory is a standalone Static Space app with valid Space metadata. The Actions workflow creates the Space if needed and uploads the latest `site/` contents when both `HF_TOKEN` and `HF_SPACE_ID` are present. No Hugging Face secret is required to run the scanner itself.
