"""Global Macro, DXY, Brent Crude, US 10Y Yield, USD/INR, Metals & Sector Impact Engine (Yahoo Finance public data)."""
import json
import threading
import time
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_LOCK = threading.Lock()
_CACHE = {"ts": 0, "data": None}

# Verified Yahoo Finance public symbols (no API key required)
MACRO_SYMBOLS = [
    {"key": "sp500", "label": "S&P 500 (USA)", "sym": "^GSPC", "group": "global"},
    {"key": "nasdaq", "label": "Nasdaq (USA)", "sym": "^IXIC", "group": "global"},
    {"key": "nikkei", "label": "Nikkei 225 (Japan)", "sym": "^N225", "group": "global"},
    {"key": "kospi", "label": "KOSPI (S. Korea)", "sym": "^KS11", "group": "global"},
    {"key": "dax", "label": "DAX (Europe)", "sym": "^GDAXI", "group": "global"},
    {"key": "ftse", "label": "FTSE 100 (UK)", "sym": "^FTSE", "group": "global"},
    {"key": "dxy", "label": "Dollar Index (DXY)", "sym": "DX-Y.NYB", "group": "macro"},
    {"key": "brent", "label": "Brent Crude Oil", "sym": "BZ=F", "group": "macro"},
    {"key": "usdinr", "label": "USD / INR", "sym": "INR=X", "group": "macro"},
    {"key": "us10y", "label": "US 10Y Yield", "sym": "^TNX", "group": "macro"},
    {"key": "gold", "label": "Gold (COMEX)", "sym": "GC=F", "group": "commodity"},
    {"key": "copper", "label": "Copper (Metals)", "sym": "HG=F", "group": "commodity"},
    {"key": "indiavix", "label": "India VIX", "sym": "^INDIAVIX", "group": "india"},
]


def _fetch_yf_quote(sym: str, timeout: int = 8) -> dict:
    """Fetch latest price & previous close via Yahoo Finance public chart API."""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(sym)}?interval=1d&range=5d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        res = (d.get("chart") or {}).get("result") or []
        if not res:
            return {"ok": False, "price": None, "prev_close": None, "chg_pct": None}
        meta = res[0].get("meta") or {}
        closes = [c for c in ((res[0].get("indicators") or {}).get("quote") or [{}])[0].get("close", []) if c is not None]
        price = meta.get("regularMarketPrice")
        if price is None and closes:
            price = closes[-1]
        prev_close = meta.get("chartPreviousClose") or meta.get("previousClose")
        if prev_close is None and len(closes) >= 2:
            prev_close = closes[-2]
        if price is None or not prev_close:
            return {"ok": False, "price": None, "prev_close": None, "chg_pct": None}
        chg = float(price) - float(prev_close)
        chg_pct = (chg / float(prev_close)) * 100.0
        return {
            "ok": True,
            "price": round(float(price), 2),
            "prev_close": round(float(prev_close), 2),
            "chg": round(chg, 2),
            "chg_pct": round(chg_pct, 2),
        }
    except Exception as e:
        return {"ok": False, "price": None, "prev_close": None, "chg_pct": None, "error": str(e)}


def analyze_macro_impacts(quotes: dict) -> list:
    """Rule-based intermarket correlation alerts comparing current vs previous day close."""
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
            sev = "HIGH" if y_up else "WATCH"
            alerts.append({
                "factor": f"DXY +{dc:.2f}% (vs prev day)",
                "severity": sev,
                "bias": "BEARISH",
                "affected": "Metals (HINDALCO, TATASTEEL, JSWSTEEL, COALINDIA), NIFTY FII flow",
                "note": "Strong Dollar weighs on global metals & EM equities. Check USD/INR & US 10Y yield before taking CE scalps." + (" US 10Y also rising — stronger risk-off." if y_up else ""),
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
                "factor": f"Brent Crude +{bc:.2f}% (₹/Macro Stress)",
                "severity": "HIGH",
                "bias": "BEARISH",
                "affected": "Banks (HDFCBANK, ICICIBANK, SBIN, AXISBANK), ASIANPAINT, INDIGO",
                "note": "Sharp crude spike raises India inflation/import pressure — watch Banks, Paints & Aviation for weakness. Upstream oil (ONGC) may outperform.",
            })
        elif bc <= -2.0:
            alerts.append({
                "factor": f"Brent Crude {bc:.2f}% (Macro Tailwind)",
                "severity": "WATCH",
                "bias": "BULLISH",
                "affected": "ASIANPAINT, INDIGO, OMCs (BPCL, IOC) & Banks | Watch ONGC (-)",
                "note": "Lower crude eases margin pressure for Paints/Aviation/OMCs and inflation pressure for Banks; watch upstream oil stocks for softness.",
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


def get_macro_snapshot(force: bool = False) -> dict:
    now_ts = int(time.time())
    with _LOCK:
        if not force and _CACHE["data"] and (now_ts - _CACHE["ts"] < 180):
            return _CACHE["data"]

    quotes = {}
    global_items = []
    macro_items = []
    for cfg in MACRO_SYMBOLS:
        q = _fetch_yf_quote(cfg["sym"])
        item = {**cfg, **q}
        quotes[cfg["key"]] = item
        if cfg["group"] == "global":
            global_items.append(item)
        else:
            macro_items.append(item)

    # Simple global mood tally (only counting verified OK quotes)
    ok_g = [x for x in global_items if x.get("ok")]
    g_up = sum(1 for x in ok_g if float(x["chg_pct"]) > 0.1)
    g_dn = sum(1 for x in ok_g if float(x["chg_pct"]) < -0.1)
    if ok_g:
        mood = "RISK-ON" if g_up >= g_dn + 2 else ("RISK-OFF" if g_dn >= g_up + 2 else "MIXED")
    else:
        mood = "UNAVAILABLE"

    alerts = analyze_macro_impacts(quotes)
    snap = {
        "updated_ist": datetime.now(IST).strftime("%H:%M:%S IST"),
        "global_mood": mood,
        "global_up": g_up,
        "global_down": g_dn,
        "global_total": len(ok_g),
        "global_markets": global_items,
        "macro_indicators": macro_items,
        "alerts": alerts,
        "gift_nifty_note": "GIFT Nifty live feed is not on free Yahoo Finance — verify manually in pre-market (08:30–09:05 IST) or enter in Settings.",
    }
    with _LOCK:
        _CACHE["ts"] = now_ts
        _CACHE["data"] = snap
    return snap
