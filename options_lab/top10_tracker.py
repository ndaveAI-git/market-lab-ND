"""NIFTY 50 Top 10 Heavyweight Constituents Tracker (NSE Official Factsheet Nov 30, 2026).

Tracks BOTH:
1. Equal-count breadth (>=7 green VFX UP watch / >=5 red VFX DOWN watch) with volume check
2. Weighted Index Point Contribution (prevents small-weight green stocks masking HDFC/ICICI/Reliance dumps)
"""
import json
import threading
import time
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_LOCK = threading.Lock()
_CACHE = {"ts": 0, "data": None}

# Official NSE Indices NIFTY 50 Factsheet — November 30, 2026 (Total Top 10 weight = 54.66%)
TOP10_NIFTY = [
    {"symbol": "HDFCBANK",   "name": "HDFC Bank",           "weight": 11.09, "yf": "HDFCBANK.NS",   "sector": "Bank"},
    {"symbol": "ICICIBANK",  "name": "ICICI Bank",          "weight": 9.99,  "yf": "ICICIBANK.NS",  "sector": "Bank"},
    {"symbol": "RELIANCE",   "name": "Reliance Ind.",       "weight": 7.65,  "yf": "RELIANCE.NS",   "sector": "Oil & Gas"},
    {"symbol": "BHARTIARTL", "name": "Bharti Airtel",       "weight": 5.40,  "yf": "BHARTIARTL.NS", "sector": "Telecom"},
    {"symbol": "LT",         "name": "Larsen & Toubro",     "weight": 4.07,  "yf": "LT.NS",         "sector": "Infra"},
    {"symbol": "SBIN",       "name": "State Bank of India", "weight": 3.98,  "yf": "SBIN.NS",       "sector": "Bank"},
    {"symbol": "INFY",       "name": "Infosys",             "weight": 3.46,  "yf": "INFY.NS",       "sector": "IT"},
    {"symbol": "AXISBANK",   "name": "Axis Bank",           "weight": 3.31,  "yf": "AXISBANK.NS",   "sector": "Bank"},
    {"symbol": "KOTAKBANK",  "name": "Kotak Mahindra Bank", "weight": 3.12,  "yf": "KOTAKBANK.NS",  "sector": "Bank"},
    {"symbol": "M&M",        "name": "Mahindra & Mahindra", "weight": 2.59,  "yf": "M&M.NS",        "sector": "Auto"},
]

TOTAL_TOP10_WEIGHT = round(sum(x["weight"] for x in TOP10_NIFTY), 2)


def _fetch_stock_yf(yf_sym: str, timeout: int = 8) -> dict:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(yf_sym)}?interval=1d&range=10d"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        res = (d.get("chart") or {}).get("result") or []
        if not res:
            return {"ok": False}
        meta = res[0].get("meta") or {}
        q = ((res[0].get("indicators") or {}).get("quote") or [{}])[0]
        closes = [c for c in q.get("close", []) if c is not None]
        vols = [v for v in q.get("volume", []) if v is not None and v > 0]
        price = meta.get("regularMarketPrice") or (closes[-1] if closes else None)
        prev = meta.get("chartPreviousClose") or meta.get("previousClose") or (closes[-2] if len(closes) >= 2 else None)
        if price is None or not prev:
            return {"ok": False}
        chg_pct = ((float(price) - float(prev)) / float(prev)) * 100.0
        vol_today = vols[-1] if vols else 0
        vol_avg = (sum(vols[:-1]) / len(vols[:-1])) if len(vols) >= 2 else vol_today
        rvol = round(vol_today / vol_avg, 2) if vol_avg > 0 else 1.0
        return {
            "ok": True,
            "price": round(float(price), 2),
            "prev_close": round(float(prev), 2),
            "chg_pct": round(chg_pct, 2),
            "volume": int(vol_today),
            "rvol": rvol,
            "vol_ok": rvol >= 1.0,
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


def compute_top10_summary(rows: list, nifty_spot: float = 25000.0) -> dict:
    """Compute equal-count signal, VFX highlight level, weighted points, and divergence warning."""
    green_cnt = 0
    red_cnt = 0
    vol_strong_cnt = 0
    weighted_pct_sum = 0.0
    total_w = 0.0
    ok_cnt = 0

    for r in rows:
        if not r.get("ok"):
            r["contrib_pts"] = 0.0
            continue
        ok_cnt += 1
        cp = float(r["chg_pct"])
        w = float(r["weight"])
        total_w += w
        if cp > 0:
            green_cnt += 1
        elif cp < 0:
            red_cnt += 1
        if float(r.get("rvol") or 0) >= 1.1:
            vol_strong_cnt += 1
        # Approx NIFTY points contribution = (weight / 100) * (chg_pct / 100) * nifty_spot
        pts = (w / 100.0) * (cp / 100.0) * nifty_spot
        r["contrib_pts"] = round(pts, 2)
        weighted_pct_sum += w * cp

    weighted_move_pct = round(weighted_pct_sum / total_w, 3) if total_w > 0 else 0.0
    net_pts = round(sum(float(r.get("contrib_pts") or 0) for r in rows), 2)

    # User's watch-only threshold + VFX highlight + divergence protection
    divergence_warn = ""
    if green_cnt >= 7 and weighted_move_pct < 0:
        signal = "COUNT/WEIGHT DIVERGENCE — WATCH"
        vfx = "warn"
        divergence_warn = "7+ stocks are green by count, but heavyweights are dragging weighted contribution negative!"
    elif green_cnt >= 7:
        if vol_strong_cnt >= 4:
            signal = "TOP-10 UPSIDE WATCH (7+ GREEN · VOL OK)"
            vfx = "bull_glow"
        else:
            signal = "TOP-10 UPSIDE WATCH (7+ GREEN · LOW VOL)"
            vfx = "bull_soft"
    elif red_cnt >= 5:
        if weighted_move_pct <= -0.15:
            signal = "TOP-10 DOWNSIDE WATCH (5+ RED · HEAVY)"
            vfx = "bear_glow"
        else:
            signal = "TOP-10 DOWNSIDE WATCH (5+ RED)"
            vfx = "bear_soft"
    else:
        signal = "MIXED / NEUTRAL WATCH"
        vfx = "neutral"

    return {
        "updated_ist": datetime.now(IST).strftime("%H:%M:%S IST"),
        "source_factsheet": "NSE Indices NIFTY 50 Factsheet (Nov 30, 2026)",
        "total_top10_weight": TOTAL_TOP10_WEIGHT,
        "loaded": ok_cnt,
        "green_count": green_cnt,
        "red_count": red_cnt,
        "vol_strong_count": vol_strong_cnt,
        "weighted_move_pct": weighted_move_pct,
        "est_nifty_pts": net_pts,
        "signal": signal,
        "vfx": vfx,
        "divergence_warning": divergence_warn,
        "disclaimer": "Watch-only confluence signal (not trade confirmation).",
        "stocks": rows,
    }


def get_top10_snapshot(nifty_spot: float = 25000.0, force: bool = False) -> dict:
    now_ts = int(time.time())
    with _LOCK:
        if not force and _CACHE["data"] and (now_ts - _CACHE["ts"] < 60):
            return _CACHE["data"]

    rows = []
    for cfg in TOP10_NIFTY:
        q = _fetch_stock_yf(cfg["yf"])
        rows.append({**cfg, **q})

    snap = compute_top10_summary(rows, nifty_spot=nifty_spot if nifty_spot > 0 else 25000.0)
    with _LOCK:
        _CACHE["ts"] = now_ts
        _CACHE["data"] = snap
    return snap
