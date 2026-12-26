"""NIFTY 50 Top 10 Heavyweights (NSE Official Factsheet Nov 30, 2026) + Prev Day H/L/Open + Custom Watchlist Stocks."""
import json
import threading
import time
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_LOCK = threading.Lock()
_CACHE = {"ts": 0, "key": "", "data": None}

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
        opens = q.get("open") or []
        highs = q.get("high") or []
        lows = q.get("low") or []
        closes = q.get("close") or []
        vols = q.get("volume") or []

        valid_idx = [i for i, c in enumerate(closes) if c is not None]
        if not valid_idx:
            return {"ok": False}
        last_i = valid_idx[-1]
        prev_i = valid_idx[-2] if len(valid_idx) >= 2 else last_i

        price = meta.get("regularMarketPrice") or closes[last_i]
        prev = closes[prev_i] if len(valid_idx) >= 2 else (meta.get("previousClose") or meta.get("chartPreviousClose"))
        if price is None or not prev:
            return {"ok": False}

        p = float(price)
        pc = float(prev)
        chg_pct = ((p - pc) / pc) * 100.0
        day_open = float(opens[last_i]) if opens[last_i] is not None else p
        day_high = float(highs[last_i]) if highs[last_i] is not None else p
        day_low = float(lows[last_i]) if lows[last_i] is not None else p
        pdh = float(highs[prev_i]) if highs[prev_i] is not None else pc
        pdl = float(lows[prev_i]) if lows[prev_i] is not None else pc
        pdh_status = "ABOVE_PDH" if p > pdh else ("BELOW_PDL" if p < pdl else "INSIDE")

        valid_vols = [v for v in vols if v is not None and v > 0]
        vol_today = valid_vols[-1] if valid_vols else 0
        vol_avg = (sum(valid_vols[:-1]) / len(valid_vols[:-1])) if len(valid_vols) >= 2 else vol_today
        rvol = round(vol_today / vol_avg, 2) if vol_avg > 0 else 1.0

        return {
            "ok": True,
            "price": round(p, 2),
            "prev_close": round(pc, 2),
            "open": round(day_open, 2),
            "day_high": round(day_high, 2),
            "day_low": round(day_low, 2),
            "pdh": round(pdh, 2),
            "pdl": round(pdl, 2),
            "pdh_status": pdh_status,
            "chg_pct": round(chg_pct, 2),
            "volume": int(vol_today),
            "rvol": rvol,
            "vol_ok": rvol >= 1.0,
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


def compute_top10_summary(rows: list, nifty_spot: float = 25000.0, custom_rows: list = None) -> dict:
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
        r["contrib_pts"] = round((w / 100.0) * (cp / 100.0) * nifty_spot, 2)
        weighted_pct_sum += w * cp

    weighted_move_pct = round(weighted_pct_sum / total_w, 3) if total_w > 0 else 0.0
    net_pts = round(sum(float(r.get("contrib_pts") or 0) for r in rows), 2)

    divergence_warn = ""
    if green_cnt >= 7 and weighted_move_pct < 0:
        signal = "COUNT/WEIGHT DIVERGENCE — WATCH"
        vfx = "warn"
        divergence_warn = "7+ stocks are green by count, but heavyweights are dragging weighted contribution negative!"
    elif green_cnt >= 7:
        signal = "TOP-10 UPSIDE WATCH (7+ GREEN · VOL OK)" if vol_strong_cnt >= 4 else "TOP-10 UPSIDE WATCH (7+ GREEN · LOW VOL)"
        vfx = "bull_glow" if vol_strong_cnt >= 4 else "bull_soft"
    elif red_cnt >= 5:
        signal = "TOP-10 DOWNSIDE WATCH (5+ RED · HEAVY)" if weighted_move_pct <= -0.15 else "TOP-10 DOWNSIDE WATCH (5+ RED)"
        vfx = "bear_glow" if weighted_move_pct <= -0.15 else "bear_soft"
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
        "stocks": rows,
        "custom_stocks": custom_rows or [],
    }


def get_top10_snapshot(nifty_spot: float = 25000.0, extra_stocks: list = None, force: bool = False) -> dict:
    extra_stocks = [s.strip().upper() for s in (extra_stocks or []) if str(s).strip()]
    cache_key = ",".join(sorted(extra_stocks))
    now_ts = int(time.time())
    with _LOCK:
        if not force and _CACHE["data"] and _CACHE["key"] == cache_key and (now_ts - _CACHE["ts"] < 60):
            return _CACHE["data"]

    rows = [{**cfg, **_fetch_stock_yf(cfg["yf"]), "custom": False} for cfg in TOP10_NIFTY]
    top_syms = {x["symbol"] for x in TOP10_NIFTY}
    custom_rows = []
    for sym in extra_stocks:
        if sym in top_syms:
            continue
        yf_s = sym if (sym.endswith(".NS") or sym.endswith(".BO")) else f"{sym}.NS"
        custom_rows.append({
            "symbol": sym.replace(".NS", "").replace(".BO", ""),
            "name": sym, "weight": 0.0, "yf": yf_s, "sector": "Custom", "custom": True,
            **_fetch_stock_yf(yf_s),
        })

    snap = compute_top10_summary(rows, nifty_spot=nifty_spot if nifty_spot > 0 else 25000.0, custom_rows=custom_rows)
    with _LOCK:
        _CACHE["ts"] = now_ts
        _CACHE["key"] = cache_key
        _CACHE["data"] = snap
    return snap
