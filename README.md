# ID_20/60/260 EMA Scanner (NSE F&O) -> Telegram

Live LONG / SHORT signals at **09:30 IST** and **15:30 IST** (Mon-Fri), sent to Telegram.

This is a standalone project: use its own GitHub repo and its own set of secrets (see below).
It shares only your FYERS account's API limit (50 data calls/min) with any other FYERS project,
so avoid scheduling two FYERS projects at the same minute.

| Side | Rule |
|---|---|
| LONG  | close > EMA20, close > EMA60, EMA60 > EMA260, sector in the TOP 5 vs NIFTY 50 |
| SHORT | close < EMA20, close < EMA60, EMA60 < EMA260, sector in the BOTTOM 5 vs NIFTY 50 |

* Daily candles. EMA = exponential average, span N, adjust=False.
* Sector ranking (a filter only): (sector return - NIFTY 50 return) over the last 5, 10 and 15 trading days,
  weighted 57.14% / 28.57% / 14.29% (exponential decay 4:2:1). Sectors ranked high -> low:
  top 5 are long-eligible, bottom 5 are short-eligible.
* Sector series: official NSE sector index where available (BANK, IT, AUTO, PHARMA, FMCG, METAL, ENERGY,
  REALTY, FINSVC, PSUBANK). Sectors without an index (CAPGOODS, INFRA, MATERIALS, CONSDUR, CONSUMER,
  TELECOM, CAPMKT) use an equal-weight basket of their F&O stocks. If an index fails to load, its sector
  automatically falls back to the basket.
* Every F&O stock is mapped to one sector in `_SECTOR_STOCKS` inside scanner.py (edit it if you disagree).
  Stocks missing from the map are skipped and listed in the run log.
* Ranking: LONG -> most up days in last 10 (tie: furthest above EMA20);
  SHORT -> most down days in last 10 (tie: furthest below EMA20). Top 10 each, every stock listed once.
* Only the latest (live) bar is evaluated; stale/missing bars are skipped. Market holidays are detected
  automatically (no live NIFTY bar for today -> run skipped).
* Data: FYERS first (paced under the 50/min Standard-plan limit); Yahoo Finance is an optional fallback
  (needs `yfinance`, installed by requirements.txt). A "Scanner note" is sent to Telegram when it is used,
  and it states the exact reason FYERS was not used.

## GitHub secrets (Settings -> Secrets and variables -> Actions -> New repository secret)

| Secret | Value |
|---|---|
| TELEGRAM_BOT_KEY | Telegram bot token |
| TELEGRAM_CHAT_ID | Telegram chat id |
| FYERS_CLIENT_ID | FULL FYERS App ID, e.g. ABCD1234-100 |
| FYERS_SECRET_KEY | App secret of the SAME app |
| FYERS_PIN | FYERS login PIN |
| FYERS_REFRESH_TOKEN | the REFRESH token from `fyers_get_refresh_token.py` (valid ~15 days) |
| FYERS_ACCESS_TOKEN | optional: a same-day access token (expires 06:30 IST); only used if the refresh login fails |

Names must match exactly (no spaces). The client id, secret and refresh token must all come from the same FYERS app.

## Testing
* Actions -> ID 20-60-260 EMA Scanner -> Run workflow:
  * `check_only` ticked  -> tests ONLY the FYERS login + one data call (~30 s) and reports the result to Telegram.
  * `force_run` ticked   -> runs the full scan even when the market is closed.
* To test inside Databricks instead, first run `%pip install fyers-apiv3 yfinance` in a cell.
