# Volatility Harvest Scanner

A scheduled research scanner for US, SGX, Bursa Malaysia, and Indonesia equities. GitHub Actions discovers liquid candidates, downloads daily bars, calculates historical range metrics, and writes `site/data/candidates.json`. The static dashboard in `site/` is ready to connect to a Hugging Face Static Space later.

This is a screening and research tool. Its harvest estimate is a historical range statistic, not a promise of profit or a live buy/sell signal.

## Data flow

1. TradingView's stock screener provides a broad prefilter and metadata (price, volume, market cap, sector, and dividend yield where available). Results are capped by `scanner/config.yaml` before requesting historical bars.
2. Twelve Data is the primary historical OHLCV source across configured exchanges.
3. Alpaca is tried as a US-only fallback when Twelve Data fails.
4. yfinance is a limited last-resort fallback, capped per exchange.
5. The scanner keeps only A/B/C grades that satisfy each exchange's broad price and turnover bounds.
6. The Actions workflow commits the refreshed JSON. `site/index.html` reads it locally; no API key is exposed to the browser.

The scanner defaults to at most 80 historical symbol requests per exchange, or 320 across the four configured market groups. Adjust `max_symbols_per_exchange` and `max_yfinance_fallbacks_per_exchange` in `scanner/config.yaml` to fit your account quotas. TradingView discovery is a convenience prefilter, not a guaranteed data service; the scanner has small fallback ticker lists and records missing results.

## Add GitHub API secrets

In the repository, open **Settings → Secrets and variables → Actions → New repository secret** and add:

- `TWELVEDATA_API_KEY`
- `ALPACA_API_KEY`
- `ALPACA_SECRET_KEY`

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

The workflow is in `.github/workflows/daily_scan.yml`. It runs on weekdays and supports manual runs from **Actions → Daily stock scan → Run workflow**. It commits `site/data/candidates.json` only when the contents change. The scheduled UTC time is after the configured Asian market sessions; US history should also have a completed daily bar by then.

## Scanner metrics

- **ATR (14):** Wilder average true range in the instrument's trading currency.
- **ATR %:** ATR divided by the most recent close.
- **Average daily range:** Mean high-low range over the latest 14 sessions.
- **Intraday ratio:** Average high-low range divided by ATR; lower values suggest more of the movement came from gaps.
- **Range CV:** Standard deviation divided by mean of the last 20 daily high-low ranges; lower is more consistent.
- **ADX (14):** Wilder trend strength; lower ADX is favored for range-style research.
- **Harvest estimate:** 60% of average daily range, before spread, fees, slippage, and execution constraints.
- **Score:** Weighted combination of intraday ratio, range consistency, normalized ATR%, and an ADX-based chop preference. Grades: A ≥ 80, B ≥ 65, C ≥ 50, D below 50. Only A/B/C are emitted.

## Dashboard filters

Exchange, sector, market cap type, dividend status/yield, price band, average turnover, ATR, ATR%, average daily range, estimated harvest, grade, ADX, intraday ratio, range consistency, and ticker/company search. A profit target calculates rough shares and capital per row. Filters operate on the generated JSON and do not call any market-data API.

Market cap is kept with the exchange currency and converted approximately to USD only to assign the Micro/Small/Mid/Large/Mega tag. Missing fundamentals remain blank. Cap and dividend coverage depends on the discovery source's data for each exchange.

## Connect to Hugging Face later

The `site/` directory is already a standalone static app with a valid Space README. When ready, connect the Space to the repository or add a deployment step to the Actions workflow. No Hugging Face token or deployment secret is needed for the scanner itself.
