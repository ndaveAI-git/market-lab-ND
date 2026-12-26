"""Global Macro, DXY, Brent Crude, US 10Y Yield, USD/INR, Metals & Sector Impact Engine (with Prev Day OHLC & Custom Symbols)."""
import json
import threading
import time
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

from options_lab.news_fii import fetch_fii_dii, fetch_macro_news

IST = ZoneInfo("Asia/Kolkata")
_LOCK = threading.Lock()
_CACHE = {"ts": 0, "key": "", "data": None}

MACRO_SYMBOLS = [
    {"key": "sp500", "label": "S&P 500 (USA)", "sym": "^GSPC", "group": "global", "news_q": "S&P 500 stock market"},
    {"key": "nasdaq", "label": "Nasdaq (USA)", "sym": "^IXIC", "group": "global", "news_q": "Nasdaq US tech stocks"},
    {"key": "nikkei", "label": "Nikkei 225 (Japan)", "sym": "^N225", "group": "global", "news_q": "Nikkei 225 Japan market"},
    {"key": "kospi", "label": "KOSPI (S. Korea)", "sym": "^KS11", "group": "global", "news_q": "KOSPI South Korea market"},
    {"key": "dax", "label": "DAX (Europe)", "sym": "^GDAXI", "group": "global", "news_q": "DAX Europe stock market"},
    {"key": "ftse", "label": "FTSE 100 (UK)", "sym": "^FTSE", "group": "global", "news_q": "FTSE 100 UK market"},
    {"key": "dxy", "label": "Dollar Index (DXY)", "sym": "DX-Y.NYB", "group": "macro", "news_q": "US Dollar Index DXY"},
    {"key": "brent", "label": "Brent Crude Oil", "sym": "BZ=F", "group": "macro", "news_q": "Brent Crude oil price"},
    {"key": "usdinr", "label": "USD / INR", "sym": "INR=X", "group": "macro", "news_q": "USD INR Indian Rupee"},
    {"key": "us10y", "label": "US 10Y Yield", "sym": "^TNX", "group": "macro", "news_q": "US 10 year Treasury yield"},
    {"key": "gold", "label": "Gold (COMEX)", "sym": "GC=F", "group": "commodity", "news_q": "Gold price COMEX"},
    {"key": "copper", "label": "Copper (Metals)", "sym": "HG=F", "group": "commodity", "news_q": "Copper metals price"},
    {"key": "indiavix", "label": "India VIX", "sym": "^INDIAVIX", "group": "india", "news_q": "India VIX NSE volatility"},
]


def _fetch_yf_ohlc(sym: str, timeout: int = 8) -> dict:
    """Fetch latest price plus previous day's Open, High, Low, Close & breakout status."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(sym)}?interval=1d&range=5d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        res = (d.get("chart") or {}).get("result") or []
        if not res:
            return {"ok": False}
        meta = res[0].get("meta") or {}
        q = ((res[0].get("indicators") or {}).get("quote") or [{}])[0]
        opens = q.get("open") or []
        highs = q.get("high") or []
        lows = q.get("low") or []
        closes = q.get("close") or []
        valid_idx = [i for i, c in enumerate(closes) if c is not None]
        if not valid_idx:
            return {"ok": False}

        last_i = valid_idx[-1]
        prev_i = valid_idx[-2] if len(valid_idx) >= 2 else last_i

        price = meta.get("regularMarketPrice")
        if price is None:
            price = closes[last_i]
        prev_close = closes[prev_i] if len(valid_idx) >= 2 else (meta.get("previousClose") or meta.get("chartPreviousClose"))
        if price is None or not prev_close:
            return {"ok": False}

        p = float(price)
        pc = float(prev_close)
        po = float(opens[prev_i]) if opens[prev_i] is not None else pc
        ph = float(highs[prev_i]) if highs[prev_i] is not None else pc
        pl = float(lows[prev_i]) if lows[prev_i] is not None else pc
        chg = p - pc
        chg_pct = (chg / pc) * 100.0

        hl_status = "ABOVE_PDH" if p > ph else ("BELOW_PDL" if p < pl else "INSIDE")
        return {
            "ok": True,
            "price": round(p, 2),
            "prev_open": round(po, 2),
            "prev_high": round(ph, 2),
            "prev_low": round(pl, 2),
            "prev_close": round(pc, 2),
            "chg": round(chg, 2),
            "chg_pct": round(chg_pct, 2),
            "hl_status": hl_status,
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


def analyze_macro_impacts(quotes: dict) -> list:
    alerts = []
    dxy = quotes.get("dxy") or {}
    us10y = quotes.get("us10y") or {}
    brent = quotes.get("brent") or {}
    usdinr = quotes.get("usdinr") or {}
    copper = quotes.get("copper") or {}

    if dxy.get("ok"):
        dc = float(dxy["chg_pct"])
        y_up = us10y.get("ok") and float(us10y["chg_pct"]) > 0.5
        if dc >= 0.35:
            alerts.append({
                "factor": f"DXY +{dc:.2f}% (vs prev day)",
                "severity": "HIGH" if y_up else "WATCH",
                "bias": "BEARISH",
                "affected": "Metals (HINDALCO, TATASTEEL, JSWSTEEL, COALINDIA), NIFTY FII flow",
                "note": "Strong Dollar weighs on global metals & EM equities. Check USD/INR & US 10Y yield before CE scalps." + (" US 10Y also rising — stronger risk-off." if y_up else ""),
            })
        elif dc <= -0.35:
            alerts.append({
                "factor": f"DXY {dc:.2f}% (vs prev day)",
                "severity": "WATCH",
                "bias": "BULLISH",
                "affected": "Metals & EM Risk-On",
                "note": "Softer Dollar supports Metals & FII inflows into Indian large-caps.",
            })

    if brent.get("ok"):
        bc = float(brent["chg_pct"])
        if bc >= 2.0:
            alerts.append({
                "factor": f"Brent Crude +{bc:.2f}% (Macro Stress)",
                "severity": "HIGH",
                "bias": "BEARISH",
                "affected": "Banks (HDFCBANK, ICICIBANK, SBIN, AXISBANK), ASIANPAINT, INDIGO",
                "note": "Sharp crude spike raises India inflation/import pressure — watch Banks, Paints & Aviation for weakness; ONGC may outperform.",
            })
        elif bc <= -2.0:
            alerts.append({
                "factor": f"Brent Crude {bc:.2f}% (Macro Tailwind)",
                "severity": "WATCH",
                "bias": "BULLISH",
                "affected": "ASIANPAINT, INDIGO, OMCs & Banks | Watch ONGC (-)",
                "note": "Lower crude eases margin pressure for Paints/Aviation/OMCs and inflation pressure for Banks; watch upstream oil stocks.",
            })

    if usdinr.get("ok") and float(usdinr["chg_pct"]) >= 0.30:
        alerts.append({
            "factor": f"USD/INR +{usdinr['chg_pct']:.2f}% (Rupee Weak)",
            "severity": "WATCH",
            "bias": "BEARISH",
            "affected": "Banks / Broad NIFTY | IT (INFY, TCS) Mild Positive",
            "note": "Weakening INR can add FII selling pressure on banks while mildly cushioning IT exporters.",
        })

    if copper.get("ok") and abs(float(copper["chg_pct"])) >= 1.5:
        dir_w = "BULLISH" if copper["chg_pct"] > 0 else "BEARISH"
        alerts.append({
            "factor": f"Copper {copper['chg_pct']:+.2f}%",
            "severity": "WATCH",
            "bias": dir_w,
            "affected": "NIFTY Metal (HINDALCO, TATASTEEL, JSWSTEEL)",
            "note": f"Industrial metals cue is {dir_w.lower()} — confirm against DXY move.",
        })

    return alerts


def get_macro_snapshot(extra_symbols: list = None, force: bool = False) -> dict:
    extra_symbols = extra_symbols or []
    cache_key = json.dumps(extra_symbols, sort_keys=True)
    now_ts = int(time.time())
    with _LOCK:
        if not force and _CACHE["data"] and _CACHE["key"] == cache_key and (now_ts - _CACHE["ts"] < 180):
            return _CACHE["data"]

    quotes = {}
    global_items = []
    macro_items = []
    for cfg in MACRO_SYMBOLS:
        q = _fetch_yf_ohlc(cfg["sym"])
        item = {**cfg, **q, "custom": False}
        quotes[cfg["key"]] = item
        if cfg["group"] == "global":
            global_items.append(item)
        else:
            macro_items.append(item)

    # Custom user-added global/macro tickers
    seen_syms = {x["sym"].upper() for x in MACRO_SYMBOLS}
    for ex in extra_symbols:
        sym = (ex.get("sym") if isinstance(ex, dict) else str(ex)).strip()
        lbl = (ex.get("label") if isinstance(ex, dict) else sym).strip()
        if not sym or sym.upper() in seen_syms:
            continue
        seen_syms.add(sym.upper())
        q = _fetch_yf_ohlc(sym)
        global_items.append({
            "key": "c_" + sym, "label": lbl, "sym": sym, "group": "global",
            "news_q": lbl + " market", "custom": True, **q,
        })

    ok_g = [x for x in global_items if x.get("ok")]
    g_up = sum(1 for x in ok_g if float(x["chg_pct"]) > 0.1)
    g_dn = sum(1 for x in ok_g if float(x["chg_pct"]) < -0.1)
    mood = "RISK-ON" if (ok_g and g_up >= g_dn + 2) else ("RISK-OFF" if (ok_g and g_dn >= g_up + 2) else ("MIXED" if ok_g else "UNAVAILABLE"))

    snap = {
        "updated_ist": datetime.now(IST).strftime("%H:%M:%S IST"),
        "global_mood": mood,
        "global_up": g_up,
        "global_down": g_dn,
        "global_total": len(ok_g),
        "global_markets": global_items,
        "macro_indicators": macro_items,
        "alerts": analyze_macro_impacts(quotes),
        "macro_news": fetch_macro_news(),
        "fii_dii": fetch_fii_dii(force=force),
        "gift_nifty_note": "GIFT Nifty live feed is not on free Yahoo Finance — verify manually in pre-market (08:30–09:05 IST).",
    }
    with _LOCK:
        _CACHE["ts"] = now_ts
        _CACHE["key"] = cache_key
        _CACHE["data"] = snap
    return snap
