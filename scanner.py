"""
ID_20/60/260 EMA SCANNER (LIVE) -> TELEGRAM
  LONG  : close > EMA20, close > EMA60, EMA60 > EMA260, sector in TOP 5 (vs NIFTY 50)
  SHORT : close < EMA20, close < EMA60, EMA60 < EMA260, sector in BOTTOM 5 (vs NIFTY 50)
  Sector ranking (a filter only): relative return vs NIFTY 50 (sector % - NIFTY %) over the last
                    5/10/15 trading days, weighted 57.14% / 28.57% / 14.29% (exponential decay 4:2:1).
                    Sectors are ranked high -> low; top 5 = long-eligible, bottom 5 = short-eligible.
                    Sector series = official NSE sector index; sectors without an index (and any index
                    that fails to load) use an equal-weight basket of their F&O stocks.
  Ranking : LONG -> most up days in last 10 (tie: furthest above EMA20)
            SHORT -> most down days in last 10 (tie: furthest below EMA20)
  Output  : top 10 LONG + top 10 SHORT (each stock appears once), live bar only -> Telegram.
  Data    : FYERS daily candles (primary, rate-limited) -> Yahoo Finance (optional fallback).
  Debug   : run the workflow with check_only = true to test ONLY the FYERS login + one data call.
"""
import base64, hashlib, html, io, json, os, re, sys, time
import datetime as dt
from zoneinfo import ZoneInfo

import pandas as pd
import requests

IST = ZoneInfo("Asia/Kolkata")


def _env(*names):
    for n in names:
        v = os.environ.get(n, "").strip()
        if v:
            return v
    return ""


def _plain(v):
    """Remove stray whitespace / quotes that sneak in when a secret is pasted."""
    return "".join((v or "").split()).strip("\"'")


def _token(v):
    """Clean a pasted FYERS token: drops quotes, 'NAME=' / 'Bearer ' prefixes, whitespace/newlines, 'APPID:' prefix."""
    v = (v or "").strip().strip("\"'").strip()
    v = re.sub(r"^(?:[A-Za-z_]+\s*=\s*|Bearer\s+)", "", v)
    v = "".join(v.split()).strip("\"'")
    if ":" in v:
        v = v.split(":", 1)[1]
    return v


# ---------------- SECRETS (GitHub Actions -> env) ----------------
BOT_TOKEN = _plain(_env("TELEGRAM_BOT_KEY", "TELEGRAM_BOT_TOKEN", "BOT_TOKEN"))
CHAT_ID = _plain(_env("TELEGRAM_CHAT_ID", "CHAT_ID"))
FYERS_CLIENT_ID = _plain(_env("FYERS_CLIENT_ID", "FYERS_APP_ID"))      # e.g. ABCD1234-100
FYERS_SECRET = _plain(_env("FYERS_SECRET_KEY"))
FYERS_PIN = re.sub(r"\D", "", _env("FYERS_PIN"))                       # digits only
FYERS_REFRESH = _token(_env("FYERS_REFRESH_TOKEN"))                    # valid ~15 days
FYERS_ACCESS = _token(_env("FYERS_ACCESS_TOKEN"))                      # optional, expires daily 06:30 IST
FORCE_RUN = _env("FORCE_RUN").lower() == "true"
CHECK_ONLY = _env("CHECK_ONLY").lower() == "true"

# ---------------- CONFIG ----------------
TITLE = "ID_20/60/260 EMA"
EMA_FAST, EMA_MID, EMA_SLOW = 20, 60, 260
WIN = 10                                   # up/down-day window used for ranking stocks
SECTOR_WEIGHTS = {5: 4 / 7, 10: 2 / 7, 15: 1 / 7}   # 57.14% / 28.57% / 14.29% (exponential decay)
SECTOR_TOP_N = 5                           # top N sectors -> LONG eligible, bottom N -> SHORT eligible
TOP_N = 10
MIN_BARS_SECTOR = 30
MIN_BARS_STOCK = 260                       # EMA260 needs ~1 year of daily bars
MIN_BASKET = 3                             # min live stocks needed to build a sector basket
ALWAYS_NOTIFY = True                       # True: also send a one-line message when there are no signals
FYERS_MAX_PER_MIN = int(_env("FYERS_MAX_PER_MIN") or 45)       # Fyers Standard plan: 50/min
FO_URL = "https://public.fyers.in/sym_details/NSE_FO.csv"
FUT_PAT = r"^NSE:([A-Z0-9&\-]+?)\d{2}[A-Z]{3}FUT$"
NON_STOCK = {"NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYNXT50", "NIFTYFPI"}

# official sector index -> (FYERS symbol, Yahoo symbol). Sectors NOT listed here use a stock basket.
NIFTY_INDEX = ("NSE:NIFTY50-INDEX", "^NSEI")
SECTOR_INDEX = {
    "BANK":    ("NSE:NIFTYBANK-INDEX",   "^NSEBANK"),
    "IT":      ("NSE:NIFTYIT-INDEX",     "^CNXIT"),
    "AUTO":    ("NSE:NIFTYAUTO-INDEX",   "^CNXAUTO"),
    "PHARMA":  ("NSE:NIFTYPHARMA-INDEX", "^CNXPHARMA"),
    "FMCG":    ("NSE:NIFTYFMCG-INDEX",   "^CNXFMCG"),
    "METAL":   ("NSE:NIFTYMETAL-INDEX",  "^CNXMETAL"),
    "ENERGY":  ("NSE:NIFTYENERGY-INDEX", "^CNXENERGY"),
    "REALTY":  ("NSE:NIFTYREALTY-INDEX", "^CNXREALTY"),
    "FINSVC":  ("NSE:FINNIFTY-INDEX",    "NIFTY_FIN_SERVICE.NS"),
    "PSUBANK": ("NSE:NIFTYPSUBANK-INDEX", "^CNXPSUBANK"),
}

# stock -> sector (edit freely; one sector per stock). Stocks not listed here are skipped and printed in the log.
_SECTOR_STOCKS = {
    "BANK": "HDFCBANK ICICIBANK KOTAKBANK AXISBANK INDUSINDBK FEDERALBNK IDFCFIRSTB BANDHANBNK AUBANK RBLBANK "
            "CUB KARURVYSYA UJJIVANSFB YESBANK",
    "PSUBANK": "SBIN BANKBARODA PNB CANBK UNIONBANK BANKINDIA INDIANB MAHABANK",
    "FINSVC": "BAJFINANCE BAJAJFINSV CHOLAFIN MUTHOOTFIN SHRIRAMFIN HDFCLIFE SBILIFE ICICIPRULI ICICIGI LICHSGFIN "
              "PFC RECLTD MANAPPURAM SBICARD HDFCAMC ABCAPITAL ICICILIFE IRFC JIOFIN LICI LTF MFSL PAYTM "
              "PNBHOUSING POLICYBZR",
    "IT": "TCS INFY WIPRO HCLTECH TECHM LTIM LTM PERSISTENT COFORGE MPHASIS OFSS KPITTECH NAUKRI SAGILITY TATAELXSI",
    "AUTO": "MARUTI TATAMOTORS TMPV TMCV M&M BAJAJ-AUTO EICHERMOT HEROMOTOCO TVSMOTOR ASHOKLEY BHARATFORG "
            "BOSCHLTD MOTHERSON BALKRISIND APOLLOTYRE MRF ATHERENERG FORCEMOT HYUNDAI SONACOMS TIINDIA UNOMINDA",
    "PHARMA": "SUNPHARMA DRREDDY CIPLA DIVISLAB LUPIN AUROPHARMA TORNTPHARM ZYDUSLIFE ALKEM BIOCON GLENMARK "
              "APOLLOHOSP ACUTAAS LAURUSLABS MANKIND FORTIS MAXHEALTH",
    "FMCG": "HINDUNILVR ITC NESTLEIND BRITANNIA DABUR GODREJCP MARICO COLPAL TATACONSUM UNITDSPR VBL UBL "
            "GODFRYPHLP PATANJALI RADICO",
    "METAL": "TATASTEEL JSWSTEEL HINDALCO VEDL SAIL JINDALSTEL NMDC NATIONALUM HINDZINC COALINDIA APLAPOLLO",
    "ENERGY": "RELIANCE ONGC NTPC POWERGRID BPCL IOC GAIL TATAPOWER ADANIGREEN ADANIENSOL PETRONET OIL "
              "HINDPETRO IGL ADANIPOWER JSWENERGY NHPC PREMIERENE WAAREEENER INOXWIND SUZLON",
    "REALTY": "DLF GODREJPROP OBEROIRLTY PRESTIGE LODHA PHOENIXLTD",
    # ---- sectors without an official index here -> equal-weight basket of these stocks ----
    "CAPGOODS": "ABB APARINDS BDL BEL BHEL CGPOWER COCHINSHIP CUMMINSIND DATAPATTNS ENRIN GVT&D HAL KAYNES KEI "
                "MAZDOCK POLYCAB POWERINDIA SIEMENS SOLARINDS SYRMA",
    "INFRA": "LT ADANIENT ADANIPORTS CONCOR DELHIVERY GMRAIRPORT INDIGO NBCC RVNL",
    "MATERIALS": "AMBUJACEM ULTRACEMCO SHREECEM GRASIM PIDILITIND PIIND SRF UPL NAVINFLUOR COROMANDEL ASTRAL "
                 "SUPREMEIND",
    "CONSDUR": "AMBER ASIANPAINT BLUESTARCO CROMPTON DIXON HAVELLS KALYANKJIL PGEL TITAN VOLTAS",
    "CONSUMER": "DMART ETERNAL INDHOTEL JUBLFOOD NYKAA PAGEIND SWIGGY TRENT VMM",
    "TELECOM": "BHARTIARTL IDEA INDUSTOWER",
    "CAPMKT": "360ONE ANANDRATHI ANGELONE BSE CAMS CDSL KFINTECH MCX MOTILALOFS NAM-INDIA",
}
STOCK_SECTOR = {}
for _sec, _names in _SECTOR_STOCKS.items():
    for _s in _names.split():
        assert _s not in STOCK_SECTOR, "duplicate sector mapping: " + _s
        STOCK_SECTOR[_s] = _sec


def _mask(text):
    """Never let a secret reach the logs."""
    text = str(text)
    for secret in (BOT_TOKEN, FYERS_SECRET, FYERS_REFRESH, FYERS_ACCESS):
        if secret and len(secret) >= 8:
            text = text.replace(secret, "***")
    return text


# =====================================================================
# TELEGRAM
# =====================================================================
def send_telegram(text):
    if not BOT_TOKEN or not CHAT_ID:
        print("[ERROR] Telegram secrets missing (TELEGRAM_BOT_KEY / TELEGRAM_CHAT_ID). Message was:\n" + text)
        return False
    url = "https://api.telegram.org/bot%s/sendMessage" % BOT_TOKEN
    chunks, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > 4000:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        chunks.append(cur)
    ok = True
    for c in chunks:
        try:
            r = requests.post(url, data={"chat_id": CHAT_ID, "text": c, "parse_mode": "HTML"}, timeout=20)
            if not r.ok:
                ok = False
                print("[ERROR] Telegram:", r.status_code, _mask(r.text[:200]))
        except Exception as e:
            ok = False
            print("[ERROR] Telegram request failed:", _mask(str(e))[:120])
        time.sleep(0.4)
    return ok


def build_card(now, market_date, longs, shorts):
    head = now.strftime("%H:%M IST | %d-%b-%Y")
    if market_date != now.date():
        head += " (last session %s)" % market_date.strftime("%d-%b")
    lines = ["<b>%s</b>" % TITLE, head]
    for title, picked, key, label in (("LONG", longs, "up", "up"), ("SHORT", shorts, "dn", "down")):
        lines += ["", "<b>%s</b>" % title]
        if not picked:
            lines.append("No stocks")
        for i, r in enumerate(picked, 1):
            lines.append("%d. %s - %d %s days" % (i, html.escape(r["symbol"]), r[key], label))
    return "\n".join(lines)


# =====================================================================
# UNIVERSE (live F&O stock list from the FYERS symbol master)
# =====================================================================
def load_universe():
    try:
        r = requests.get(FO_URL, timeout=40, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        raw = pd.read_csv(io.StringIO(r.text), header=None, dtype=str)
        for c in raw.columns:
            col = raw[c].astype(str)
            if col.str.match(FUT_PAT, na=False).sum() > 20:
                und = col[col.str.match(FUT_PAT, na=False)].str.extract(FUT_PAT)[0]
                uni = sorted(set(und) - NON_STOCK)
                if len(uni) >= 50:
                    return uni, ""
        raise RuntimeError("futures ticker column not found / universe too small")
    except Exception as e:
        return sorted(STOCK_SECTOR), "F&O list fetch failed (%s); used built-in stock list." % str(e)[:80]


# =====================================================================
# FYERS LOGIN HELPERS
# =====================================================================
def jwt_info(tok):
    """Decode (WITHOUT verifying) a FYERS JWT -> (n_parts, sub, expiry|None). Never raises, never prints the token."""
    parts = tok.split(".")
    sub, exp = "", None
    try:
        p = parts[1] + "=" * (-len(parts[1]) % 4)
        d = json.loads(base64.urlsafe_b64decode(p.encode()))
        sub = str(d.get("sub", ""))
        if d.get("exp"):
            exp = dt.datetime.fromtimestamp(int(d["exp"]), IST)
    except Exception:
        pass
    return len(parts), sub, exp


def token_problems(tok, want_refresh):
    """Human-readable problems with a pasted token ([] if it looks fine)."""
    n, sub, exp = jwt_info(tok)
    out = []
    if n != 3:
        out.append("does not look like a FYERS token (expected 3 parts separated by dots - truncated or extra text pasted?)")
        return out
    if want_refresh and "access" in sub.lower():
        out.append("is an ACCESS token (valid for one day), not a refresh token")
    if exp and exp < dt.datetime.now(IST):
        out.append("expired on %s" % exp.strftime("%d-%b-%Y %H:%M IST"))
    return out


def refresh_access_token():
    """Exchange the refresh token for a fresh access token. Returns (token, error_text)."""
    app_hash = hashlib.sha256(("%s:%s" % (FYERS_CLIENT_ID, FYERS_SECRET)).encode()).hexdigest()
    last = ""
    for _ in range(2):
        try:
            r = requests.post("https://api-t1.fyers.in/api/v3/validate-refresh-token",
                              json={"grant_type": "refresh_token", "appIdHash": app_hash,
                                    "refresh_token": FYERS_REFRESH, "pin": FYERS_PIN}, timeout=20)
            j = r.json()
        except Exception as e:
            last = "network error: %s" % _mask(str(e))[:60]
            time.sleep(2)
            continue
        if j.get("s") == "ok" and j.get("access_token"):
            return j["access_token"], ""
        err = "FYERS code %s: %s" % (j.get("code"), _mask(j.get("message", ""))[:100])
        print("[FYERS] refresh response ->", err, "| HTTP", r.status_code)
        return "", err
    return "", last


def candles_to_series(candles):
    df = pd.DataFrame(candles, columns=["ts", "open", "high", "low", "close", "vol"])
    idx = (pd.to_datetime(df["ts"], unit="s", utc=True)
           .dt.tz_convert("Asia/Kolkata").dt.tz_localize(None).dt.normalize())
    s = pd.Series(df["close"].astype(float).values, index=pd.DatetimeIndex(idx))
    return s[~s.index.duplicated(keep="last")].sort_index()


# =====================================================================
# DATA FEED  (FYERS first, Yahoo optional fallback)
# =====================================================================
class Feed:
    def __init__(self):
        self.notes, self.fy, self.alive = [], None, False
        self.n_fyers = self.n_yahoo = 0
        self.src = {}                                  # key -> "fy" | "yf"
        self.last_err, self.errs_shown = "", 0
        self.gap = 60.0 / max(FYERS_MAX_PER_MIN, 1)
        self.last_call = 0.0
        self.end = dt.datetime.now(IST).date()
        self._init_fyers()

    def note(self, msg):
        if msg not in self.notes:
            self.notes.append(msg)

    def _init_fyers(self):
        flag = lambda v: "set" if v else "MISSING"
        print("[FYERS] secrets: client_id=%s secret_key=%s pin=%s refresh_token=%s access_token(optional)=%s"
              % (flag(FYERS_CLIENT_ID), flag(FYERS_SECRET), flag(FYERS_PIN), flag(FYERS_REFRESH), flag(FYERS_ACCESS)))
        if not FYERS_CLIENT_ID:
            self.note("FYERS_CLIENT_ID is missing in this repo's secrets - using Yahoo Finance.")
            return
        if not re.match(r"^[A-Za-z0-9]+-\d+$", FYERS_CLIENT_ID):
            self.note("FYERS_CLIENT_ID looks wrong: it must be the full App ID such as ABCD1234-100 (with the -100 part).")
        token, errs = "", []

        if FYERS_REFRESH:
            n, sub, exp = jwt_info(FYERS_REFRESH)
            print("[FYERS] refresh_token slot: parts=%d type=%s expires=%s"
                  % (n, sub or "?", exp.strftime("%d-%b-%Y %H:%M IST") if exp else "?"))
            probs = token_problems(FYERS_REFRESH, True)
            if "access" in sub.lower() and not (exp and exp < dt.datetime.now(IST)):
                token = FYERS_REFRESH                  # an access token was pasted into the refresh slot: still usable today
                self.note("FYERS_REFRESH_TOKEN contains an ACCESS token. It works only until %s; paste the "
                          "REFRESH token for daily runs." % (exp.strftime("%d-%b %H:%M IST") if exp else "06:30 IST tomorrow"))
            elif FYERS_SECRET and FYERS_PIN:
                token, err = refresh_access_token()
                if not token:
                    errs.append("login failed (%s)%s" % (err, ("; FYERS_REFRESH_TOKEN " + "; ".join(probs)) if probs else ""))
            else:
                errs.append("FYERS_SECRET_KEY and/or FYERS_PIN is missing")
        if not token and FYERS_ACCESS:
            probs = token_problems(FYERS_ACCESS, False)
            if probs:
                errs.append("FYERS_ACCESS_TOKEN " + "; ".join(probs))
            else:
                token = FYERS_ACCESS
        if not token:
            if not FYERS_REFRESH and not FYERS_ACCESS:
                errs.append("FYERS_REFRESH_TOKEN is missing")
            self.note("FYERS unavailable: %s - using Yahoo Finance." % "; ".join(errs))
            return
        try:
            from fyers_apiv3 import fyersModel
            self.fy = fyersModel.FyersModel(client_id=FYERS_CLIENT_ID, token=token, is_async=False, log_path="")
            self.alive = True
        except Exception as e:
            self.note("FYERS SDK error (%s) - using Yahoo Finance." % _mask(str(e))[:80])

    def _call(self, symbol, d_from, d_to):
        """One paced FYERS history call. Returns (series|None, 'ok'|'nodata'|'fatal')."""
        wait = self.gap - (time.monotonic() - self.last_call)
        if wait > 0:
            time.sleep(wait)
        self.last_call = time.monotonic()
        try:
            r = self.fy.history(data={"symbol": symbol, "resolution": "D", "date_format": "1",
                                      "range_from": d_from.strftime("%Y-%m-%d"),
                                      "range_to": d_to.strftime("%Y-%m-%d"), "cont_flag": "1"})
        except Exception as e:
            self.last_err = "exception: %s" % _mask(str(e))[:80]
            return None, "nodata"
        if r.get("s") == "ok" and r.get("candles"):
            return candles_to_series(r["candles"]), "ok"
        code, raw_msg = r.get("code"), str(r.get("message", ""))
        msg = raw_msg.lower()
        self.last_err = "code %s: %s" % (code, _mask(raw_msg)[:80])
        if self.errs_shown < 3:
            print("[FYERS] %s -> %s" % (symbol, self.last_err))
            self.errs_shown += 1
        if (isinstance(code, int) and code in (-360, -429, 429)) or "limit" in msg or "too many" in msg:
            self.alive = False
            self.note("FYERS rate limit hit (%s) - remaining symbols taken from Yahoo Finance." % self.last_err)
            return None, "fatal"
        if code == -352:
            self.alive = False
            self.note("FYERS says the App ID is invalid (%s) - check FYERS_CLIENT_ID. Remaining symbols from Yahoo Finance."
                      % self.last_err)
            return None, "fatal"
        if (isinstance(code, int) and code in (-8, -15, -16, -17, 401, 403)) or "token" in msg or "authenticate" in msg:
            self.alive = False
            self.note("FYERS rejected the access token (%s) - check FYERS_REFRESH_TOKEN, FYERS_SECRET_KEY and FYERS_PIN "
                      "belong to the SAME FYERS app. Remaining symbols from Yahoo Finance." % self.last_err)
            return None, "fatal"
        return None, "nodata"

    def yahoo_many(self, items):
        """items: {key: yahoo_ticker} -> {key: close Series}. Optional: skipped if yfinance is not installed."""
        out = {}
        tickers = sorted(set(items.values()))
        if not tickers:
            return out
        try:
            import yfinance as yf
        except ImportError:
            self.note("yfinance not installed - Yahoo fallback unavailable (pip install yfinance).")
            return out
        try:
            df = yf.download(tickers, period="3y", interval="1d", group_by="ticker",
                             auto_adjust=False, progress=False, threads=True)
        except Exception as e:
            print("[WARN] Yahoo download failed:", str(e)[:100])
            return out
        for key, t in items.items():
            try:
                sub = df[t] if (isinstance(df.columns, pd.MultiIndex) and t in df.columns.get_level_values(0)) else df
                s = sub["Close"].dropna()
                idx = pd.DatetimeIndex(s.index)
                if idx.tz is not None:
                    idx = idx.tz_convert("Asia/Kolkata").tz_localize(None)
                s = pd.Series(s.values.astype(float), index=idx.normalize())
                s = s[~s.index.duplicated(keep="last")].sort_index()
                if len(s):
                    out[key] = s
            except Exception:
                pass
        return out

    def fetch_many(self, items, days=350):
        """items: [(key, fyers_symbol, yahoo_symbol)] -> {key: close Series}  (FYERS max ~1 year per call)."""
        out, need_yf = {}, {}
        for key, fy_sym, yf_sym in items:
            s = None
            if self.alive:
                s, _ = self._call(fy_sym, self.end - dt.timedelta(days=days), self.end)
            if s is not None and len(s):
                out[key] = s
                self.src[key] = "fy"
                self.n_fyers += 1
            else:
                need_yf[key] = yf_sym
        if need_yf:
            got = self.yahoo_many(need_yf)
            for k in got:
                self.src[k] = "yf"
            self.n_yahoo += len(got)
            out.update(got)
        return out

    def extend_older(self, items, store):
        """Prepend the older year of history (days 351-700) for FYERS-sourced series. items: [(key, fyers_symbol)]."""
        for key, fy_sym in items:
            if not self.alive:
                break
            if self.src.get(key) != "fy":
                continue                                # Yahoo series already hold 3 years
            older, _ = self._call(fy_sym, self.end - dt.timedelta(days=700), self.end - dt.timedelta(days=351))
            if older is not None and len(older):
                merged = pd.concat([older, store[key]])
                store[key] = merged[~merged.index.duplicated(keep="last")].sort_index()


# =====================================================================
# SIGNAL LOGIC
# =====================================================================
def ema(close, n):
    return close.ewm(span=n, adjust=False).mean()


def updown(close, win):
    chg = close.diff().tail(win)
    return int((chg > 0).sum()), int((chg < 0).sum())


def basket_series(closes):
    """Equal-weight basket index from a list of close Series (average of daily returns, compounded)."""
    rets = pd.concat([c.pct_change() for c in closes], axis=1)
    r = rets.mean(axis=1, skipna=True).dropna()
    return (1 + r).cumprod() * 100


def sector_scores(sec_px, market_date):
    """Weighted relative strength vs NIFTY 50 (in % points) for each sector series."""
    nifty = sec_px["MARKET"]
    scores = {}
    for name, ser in sec_px.items():
        if name == "MARKET" or ser.index[-1].date() != market_date:
            continue                                        # stale / missing -> not ranked
        pair = pd.concat([ser.rename("s"), nifty.rename("n")], axis=1, join="inner").dropna()
        if len(pair) <= max(SECTOR_WEIGHTS):
            continue
        sc = 0.0
        for n, w in SECTOR_WEIGHTS.items():
            ret = pair.iloc[-1] / pair.iloc[-1 - n] - 1     # n-trading-day return of sector and NIFTY
            sc += w * float(ret["s"] - ret["n"]) * 100
        scores[name] = sc
    return scores


def sector_states(scores):
    """Rank sectors high -> low. Top N -> +1 (long eligible), bottom N -> -1 (short eligible), rest 0."""
    ranked = sorted(scores, key=lambda k: (-scores[k], k))
    k = min(SECTOR_TOP_N, len(ranked) // 2)                 # a sector can never be both top and bottom
    state = {n: 0 for n in ranked}
    for n in ranked[:k]:
        state[n] = 1
    for n in ranked[len(ranked) - k:]:
        state[n] = -1
    return state, ranked


def cheap_ok(close, st):
    """Quick EMA20 test (converges fast) - lets us skip the older-history call for non-candidates."""
    c, e = float(close.iloc[-1]), float(ema(close, EMA_FAST).iloc[-1])
    return (st == 1 and c > e) or (st == -1 and c < e)


def evaluate(close, st):
    """Return ('LONG'|'SHORT', row) or None. close needs >= MIN_BARS_STOCK bars."""
    c = float(close.iloc[-1])
    e20 = float(ema(close, EMA_FAST).iloc[-1])
    e60 = float(ema(close, EMA_MID).iloc[-1])
    e260 = float(ema(close, EMA_SLOW).iloc[-1])
    up, dn = updown(close, WIN)
    pct = c / e20 - 1
    if st == 1 and c > e20 and c > e60 and e60 > e260:
        return "LONG", {"up": up, "dn": dn, "pct": pct}
    if st == -1 and c < e20 and c < e60 and e60 < e260:
        return "SHORT", {"up": up, "dn": dn, "pct": pct}
    return None


def live_ok(ser, market_date):
    return ser is not None and len(ser) >= MIN_BARS_SECTOR and ser.index[-1].date() == market_date


def fyers_check():
    """check_only mode: test the FYERS login + one data call, report to Telegram, no scan."""
    feed = Feed()
    if feed.alive:
        s, _ = feed._call(NIFTY_INDEX[0], feed.end - dt.timedelta(days=30), feed.end)
        if s is not None and len(s):
            msg = "FYERS check OK: login worked and NIFTY 50 history returned %d daily bars (last bar %s)." % (
                len(s), s.index[-1].strftime("%d-%b-%Y"))
        else:
            msg = "FYERS check FAILED: login worked but the data call failed (%s)." % (feed.last_err or "no data")
    else:
        msg = "FYERS check FAILED. " + " ".join(feed.notes)
    for n in feed.notes:
        if feed.alive:
            msg += "\n- " + n
    print(msg)
    return 0 if send_telegram("<b>%s</b>\n%s" % (TITLE, html.escape(msg))) else 1


def main():
    if CHECK_ONLY:
        return fyers_check()
    now = dt.datetime.now(IST)
    if not FORCE_RUN and now.weekday() >= 5:
        print("Weekend - nothing to do.")
        return 0

    universe, uni_note = load_universe()
    universe = sorted(set(universe))                        # no duplicate symbols
    mapped = [s for s in universe if s in STOCK_SECTOR]
    unmapped = [s for s in universe if s not in STOCK_SECTOR]
    print("F&O stocks: %d | mapped to a sector: %d" % (len(universe), len(mapped)))
    if unmapped:
        print("No sector mapping (skipped - add to _SECTOR_STOCKS):", ", ".join(unmapped))
    fy_sym = lambda s: "NSE:%s-EQ" % s
    feed = Feed()
    if uni_note:
        feed.note(uni_note)

    # ---- A) NIFTY 50 + official sector indices ----
    sectors_used = sorted({STOCK_SECTOR[s] for s in mapped})
    items = [("MARKET",) + NIFTY_INDEX] + [(n,) + SECTOR_INDEX[n] for n in sectors_used if n in SECTOR_INDEX]
    sec_px = {n: s for n, s in feed.fetch_many(items, days=150).items() if len(s) >= MIN_BARS_SECTOR}
    if "MARKET" not in sec_px:
        send_telegram("%s scan error: NIFTY 50 data unavailable from FYERS and Yahoo." % TITLE)
        return 1

    market_date = sec_px["MARKET"].index[-1].date()
    if not FORCE_RUN and market_date != now.date():
        msg = "%s scan skipped: no live NIFTY bar for %s (market holiday or data delay)." % (TITLE, now.strftime("%d-%b-%Y"))
        print(msg)
        send_telegram(msg)
        return 0
    sec_px = {n: s for n, s in sec_px.items() if n == "MARKET" or s.index[-1].date() == market_date}
    basis = {n: "index" for n in sec_px if n != "MARKET"}

    # ---- B) equal-weight baskets for sectors without a (working) index ----
    px = {}
    basket_secs = [n for n in sectors_used if n not in sec_px]
    if basket_secs:
        px.update(feed.fetch_many([(s, fy_sym(s), s + ".NS") for s in mapped if STOCK_SECTOR[s] in basket_secs]))
        for n in basket_secs:
            cons = [px[s] for s in mapped if STOCK_SECTOR[s] == n and live_ok(px.get(s), market_date)]
            if len(cons) >= MIN_BASKET:
                sec_px[n] = basket_series(cons)
                basis[n] = "basket(%d)" % len(cons)
            else:
                print("Sector %s skipped: only %d live stocks for a basket." % (n, len(cons)))

    scores = sector_scores(sec_px, market_date)
    state, ranked = sector_states(scores)
    print("Sector ranking vs NIFTY 50 (weighted 5/10/15d relative %, high -> low):")
    for i, n in enumerate(ranked, 1):
        tag = "TOP -> LONG" if state[n] == 1 else "BOTTOM -> SHORT" if state[n] == -1 else "-"
        print("  %2d. %-9s %+7.2f  %-11s %s" % (i, n, scores[n], basis.get(n, ""), tag))
    if len(ranked) < len(sectors_used):
        feed.note("Sectors without usable data: %s." % ", ".join(sorted(set(sectors_used) - set(ranked))))

    # ---- C) daily data for stocks in top/bottom sectors ----
    elig = [s for s in mapped if state.get(STOCK_SECTOR[s], 0) != 0]
    print("Scanning %d of %d stocks (sector in top/bottom %d)" % (len(elig), len(mapped), SECTOR_TOP_N))
    px.update(feed.fetch_many([(s, fy_sym(s), s + ".NS") for s in elig if s not in px]))

    cand, missing, missing_names = [], 0, []
    for s in elig:
        ser = px.get(s)
        if not live_ok(ser, market_date):
            missing += 1                       # no data / stale bar -> never a historical signal
            missing_names.append(s)
        elif cheap_ok(ser, state[STOCK_SECTOR[s]]):
            cand.append(s)                     # passes the EMA20 side -> needs the full year for EMA260

    if missing_names:
        print("No live data for:", ", ".join(missing_names))

    # ---- D) older history for candidates only (EMA260) ----
    feed.extend_older([(s, fy_sym(s)) for s in cand], px)
    lacking = [s for s in cand if len(px[s]) < MIN_BARS_STOCK]
    if lacking and not feed.alive:
        got = feed.yahoo_many({s: s + ".NS" for s in lacking})
        for s, ser in got.items():
            if live_ok(ser, market_date):
                px[s] = ser
                feed.n_yahoo += 1

    long_rows, short_rows, short_hist = {}, {}, 0
    for s in cand:
        if len(px[s]) < MIN_BARS_STOCK:
            short_hist += 1                    # not enough history for EMA260
            continue
        res = evaluate(px[s], state[STOCK_SECTOR[s]])
        if res:
            side, row = res
            row["symbol"] = s
            (long_rows if side == "LONG" else short_rows)[s] = row     # dict -> one entry per stock

    longs = sorted(long_rows.values(), key=lambda r: (-r["up"], -r["pct"], r["symbol"]))[:TOP_N]
    shorts = sorted(short_rows.values(), key=lambda r: (-r["dn"], r["pct"], r["symbol"]))[:TOP_N]
    print("Data source: FYERS %d | Yahoo %d | missing/stale %d | short history %d"
          % (feed.n_fyers, feed.n_yahoo, missing, short_hist))
    print("Signals: LONG %d | SHORT %d (showing top %d each)" % (len(long_rows), len(short_rows), TOP_N))

    if elig and missing > 0.5 * len(elig):
        # most data is missing -> an (almost) empty card would be misleading; say so instead
        warn = ("<b>%s</b>\n%s\n\nScan INCOMPLETE: no live data for %d of %d stocks, so signals are not reliable."
                % (TITLE, now.strftime("%H:%M IST | %d-%b-%Y"), missing, len(elig)))
        if feed.notes:
            warn += "\n" + "\n".join("- " + html.escape(n) for n in feed.notes)
        print(warn)
        send_telegram(warn)
        return 1

    card = build_card(now, market_date, longs, shorts)
    print(card)
    ok = True
    if longs or shorts:
        ok = send_telegram(card)
    elif ALWAYS_NOTIFY:
        ok = send_telegram("<b>%s</b>\n%s\n\nNo signals this run." % (TITLE, now.strftime("%H:%M IST | %d-%b-%Y")))

    if elig and missing > 0.15 * len(elig):
        feed.note("%d of %d symbols had no live data today." % (missing, len(elig)))
    if short_hist:
        feed.note("%d symbols skipped: under 260 daily bars of history." % short_hist)
    if feed.notes:
        send_telegram("Scanner note:\n" + "\n".join("- " + html.escape(n) for n in feed.notes))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
