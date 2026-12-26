"""High-Impact Stock News Radar & Backend Movement Verification Engine (v3):
1. Polls BSE Corporate Announcements API (fastest free official exchange filings) + Economic Times / Moneycontrol / Google News RSS.
2. Classifies high-impact bullish & bearish catalysts (Order Win, USFDA, Results, Buyback, SEBI, Block Deal, Upgrade/Downgrade) while filtering generic noise.
3. Cross-verifies matched stocks against live intraday price, 5-min spike, RVOL, VWAP position, and PDH/PDL breakout to separate Confirmed Breakouts from 'Sell-the-News Traps' and 'Late Chasing Risk'.
"""
import json
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
_LOCK = threading.Lock()
_CACHE = {"ts": 0, "data": None}
_QUOTE_CACHE = {}  # symbol -> (ts, dict)

# Major NSE F&O / NIFTY 50 stock alias map -> NSE Symbol
STOCK_ALIASES = {
    "HDFC BANK": "HDFCBANK", "HDFCBANK": "HDFCBANK",
    "ICICI BANK": "ICICIBANK", "ICICIBANK": "ICICIBANK",
    "RELIANCE": "RELIANCE", "RIL": "RELIANCE",
    "BHARTI AIRTEL": "BHARTIARTL", "AIRTEL": "BHARTIARTL",
    "LARSEN": "LT", "L&T": "LT",
    "STATE BANK": "SBIN", "SBI": "SBIN",
    "INFOSYS": "INFY", "INFY": "INFY",
    "AXIS BANK": "AXISBANK",
    "KOTAK": "KOTAKBANK",
    "MAHINDRA & MAHINDRA": "M&M", "M&M": "M&M",
    "TCS": "TCS", "TATA CONSULTANCY": "TCS",
    "ITC": "ITC",
    "TATA MOTORS": "TATAMOTORS",
    "TATA STEEL": "TATASTEEL",
    "BAJAJ FINANCE": "BAJFINANCE",
    "BAJAJ FINSERV": "BAJAJFINSV",
    "HINDUSTAN UNILEVER": "HINDUNILVR", "HUL": "HINDUNILVR",
    "SUN PHARMA": "SUNPHARMA",
    "MARUTI": "MARUTI",
    "ASIAN PAINTS": "ASIANPAINT",
    "TITAN": "TITAN",
    "NTPC": "NTPC",
    "POWER GRID": "POWERGRID", "POWERGRID": "POWERGRID",
    "ONGC": "ONGC",
    "COAL INDIA": "COALINDIA",
    "ADANI ENTERPRISES": "ADANIENT",
    "ADANI PORTS": "ADANIPORTS",
    "JSW STEEL": "JSWSTEEL",
    "HINDALCO": "HINDALCO",
    "WIPRO": "WIPRO",
    "HCL TECH": "HCLTECH", "HCLTECH": "HCLTECH",
    "TECH MAHINDRA": "TECHM",
    "ULTRATECH": "ULTRACEMCO",
    "GRASIM": "GRASIM",
    "DR REDDY": "DRREDDY",
    "CIPLA": "CIPLA",
    "DIVIS LAB": "DIVISLAB", "DIVISLAB": "DIVISLAB",
    "INDUSIND": "INDUSINDBK",
    "TRENT": "TRENT",
    "BEL": "BEL", "BHARAT ELECTRONICS": "BEL",
    "HAL": "HAL", "HINDUSTAN AERONAUTICS": "HAL",
    "INDIGO": "INDIGO", "INTERGLOBE": "INDIGO",
    "ZOMATO": "ETERNAL", "ETERNAL": "ETERNAL",
    "JIO FINANCIAL": "JIOFIN",
    "DLF": "DLF",
    "SIEMENS": "SIEMENS",
    "ABB INDIA": "ABB",
    "BHEL": "BHEL",
    "IOC": "IOC", "INDIAN OIL": "IOC",
    "BPCL": "BPCL",
    "GAIL": "GAIL",
    "VEDANTA": "VEDL",
    "EICHER": "EICHERMOT",
    "HERO MOTOCORP": "HEROMOTOCO",
    "BAJAJ AUTO": "BAJAJ-AUTO",
    "NESTLE": "NESTLEIND",
    "BRITANNIA": "BRITANNIA",
    "APOLLO HOSPITALS": "APOLLOHOSP",
    "SHRIRAM FINANCE": "SHRIRAMFIN",
}

BULLISH_KW = [
    ("order win", 35), ("bags order", 35), ("letter of award", 35), ("loa", 25), ("wins contract", 35),
    ("usfda approval", 40), ("eir", 30), ("nod", 25), ("approval", 22),
    ("buyback", 32), ("bonus issue", 30), ("stock split", 22), ("dividend", 18),
    ("profit jumps", 32), ("profit rises", 28), ("beats estimate", 35), ("strong q", 25), ("ebitda", 20),
    ("upgrade", 28), ("target hiked", 25), ("target raised", 25), ("outperform", 22),
    ("acquisition", 25), ("joint venture", 22), ("partnership", 20), ("launches", 16), ("expansion", 18),
]

BEARISH_KW = [
    ("sebi", 30), ("penalty", 30), ("show-cause", 35), ("raid", 40), ("ed", 35), ("probe", 32), ("fraud", 45),
    ("form 483", 38), ("import alert", 42), ("warning letter", 38), ("usfda observation", 35),
    ("profit falls", 30), ("profit drops", 30), ("net loss", 35), ("misses estimate", 35), ("guidance cut", 35),
    ("downgrade", 30), ("target cut", 28), ("underperform", 25),
    ("block deal", 20), ("stake sale", 28), ("promoter sells", 32), ("offloads", 28), ("discount", 18),
    ("resigns", 30), ("resignation", 30), ("plant shutdown", 32), ("fire at", 28), ("recall", 28),
]

NOISE_KW = [
    "stocks to watch", "market wrap", "closing bell", "opening bell", "sensex today", "nifty today",
    "gift nifty", "top gainers", "top losers", "buzzing stocks", "brokerage radar", "how to trade",
]


_ALIAS_PATTERNS = [
    (re.compile(r"(?<![A-Z0-9])" + re.escape(alias.strip()) + r"(?![A-Z0-9])", re.IGNORECASE), sym)
    for alias, sym in STOCK_ALIASES.items()
]
_BULL_PATTERNS = [
    (re.compile(r"(?<![a-z0-9])" + re.escape(kw.strip()) + r"(?![a-z0-9])", re.IGNORECASE), kw, pts)
    for kw, pts in BULLISH_KW
]
_BEAR_PATTERNS = [
    (re.compile(r"(?<![a-z0-9])" + re.escape(kw.strip()) + r"(?![a-z0-9])", re.IGNORECASE), kw, pts)
    for kw, pts in BEARISH_KW
]


def _match_symbol(title: str) -> str:
    for pat, sym in _ALIAS_PATTERNS:
        if pat.search(title):
            return sym
    return ""


def _classify_impact(title: str) -> tuple:
    low = title.lower()
    if any(n in low for n in NOISE_KW):
        return 0, "NEUTRAL", []
    bull_score, bear_score = 0, 0
    hits = []
    for pat, kw, pts in _BULL_PATTERNS:
        if pat.search(title):
            bull_score += pts
            hits.append(kw.upper())
    for pat, kw, pts in _BEAR_PATTERNS:
        if pat.search(title):
            bear_score += pts
            hits.append(kw.upper())
    if bull_score == 0 and bear_score == 0:
        return 0, "NEUTRAL", []
    if bull_score >= bear_score:
        return min(100, 40 + bull_score), "BULLISH", hits[:3]
    return min(100, 40 + bear_score), "BEARISH", hits[:3]


def _fetch_bse_announcements() -> list:
    """Fetch today's official BSE Corporate Announcements (fastest free exchange feed)."""
    today = datetime.now(IST).strftime("%Y%m%d")
    url = (
        f"https://api.bseindia.com/BseIndiaAPI/api/AnnSubCategoryGetData/w?"
        f"pageno=1&strCat=-1&strPrevDate={today}&strScrip=&strSearch=P&strToDate={today}&strType=C&subcategory=-1"
    )
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
            "Referer": "https://www.bseindia.com/",
            "Origin": "https://www.bseindia.com",
            "Accept": "application/json",
        },
    )
    out = []
    try:
        with urllib.request.urlopen(req, timeout=7) as resp:
            raw = json.loads(resp.read().decode("utf-8", errors="ignore"))
        for row in (raw.get("Table") or [])[:40]:
            comp = (row.get("SLONGNAME") or row.get("SHORT_NAME") or "").strip()
            subj = (row.get("NEWSSUB") or row.get("HEADLINE") or "").strip()
            dt = (row.get("NEWS_DT") or "").strip()
            att = (row.get("ATTACHMENTNAME") or "").strip()
            link = f"https://www.bseindia.com/xml-data/corpfiling/AttachLive/{att}" if att else "https://www.bseindia.com/corporates/ann.html"
            if subj:
                out.append({
                    "title": f"{comp}: {subj}" if comp and comp.lower() not in subj.lower() else subj,
                    "source": "BSE Filing",
                    "feed_type": "EXCHANGE_LIVE",
                    "published": dt[-8:] if len(dt) >= 8 else dt,
                    "link": link,
                })
    except Exception:
        pass
    return out


def _fetch_rss_feed(url: str, source_name: str, limit: int = 18) -> list:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    out = []
    try:
        with urllib.request.urlopen(req, timeout=7) as resp:
            root = ET.fromstring(resp.read())
        for item in root.findall(".//item")[:limit]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            if title:
                out.append({
                    "title": title,
                    "source": source_name,
                    "feed_type": "RSS",
                    "published": pub[:22],
                    "link": link,
                })
    except Exception:
        pass
    return out


def _fetch_stock_intraday_check(sym: str, top10_map: dict) -> dict:
    """Backend live movement check: LTP, Day %, 5-min spike %, RVOL, VWAP position."""
    now = int(time.time())
    if sym in _QUOTE_CACHE and (now - _QUOTE_CACHE[sym][0] < 45):
        return _QUOTE_CACHE[sym][1]

    # Fast path if already in Top 10 snapshot
    base = top10_map.get(sym) or {}
    ltp = float(base.get("ltp") or 0)
    pct = float(base.get("pct_change") or 0)
    rvol = float(base.get("rvol") or 0)
    pdh = float(base.get("pdh") or 0)
    pdl = float(base.get("pdl") or 0)
    move_5m = 0.0
    above_vwap = None

    # Fetch 5-min Yahoo intraday chart for accurate 5m spike & VWAP check
    try:
        yf_sym = urllib.parse.quote(f"{sym}.NS")
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{yf_sym}?interval=5m&range=1d"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            j = json.loads(resp.read().decode("utf-8", errors="ignore"))
        res = (j.get("chart", {}).get("result") or [None])[0]
        if res:
            meta = res.get("meta") or {}
            prev_close = float(meta.get("chartPreviousClose") or meta.get("previousClose") or 0)
            q = (res.get("indicators", {}).get("quote") or [{}])[0]
            closes = [c for c in (q.get("close") or []) if c is not None]
            vols = [v or 0 for v in (q.get("volume") or [])]
            if closes:
                ltp = float(closes[-1])
                if prev_close > 0:
                    pct = round((ltp - prev_close) / prev_close * 100.0, 2)
                if len(closes) >= 2 and closes[-2] > 0:
                    move_5m = round((closes[-1] - closes[-2]) / closes[-2] * 100.0, 2)
                # Intraday VWAP
                tp_vol = 0.0
                tot_vol = 0.0
                for c, v in zip(q.get("close") or [], vols):
                    if c is not None and v > 0:
                        tp_vol += c * v
                        tot_vol += v
                if tot_vol > 0:
                    vwap = tp_vol / tot_vol
                    above_vwap = ltp >= vwap
                # RVOL (last bar vs avg bar)
                valid_v = [v for v in vols if v > 0]
                if len(valid_v) >= 4:
                    avg_v = sum(valid_v[:-1]) / max(len(valid_v) - 1, 1)
                    if avg_v > 0:
                        rvol = round(valid_v[-1] / avg_v, 2)
    except Exception:
        pass

    info = {
        "ltp": round(ltp, 2),
        "pct_change": round(pct, 2),
        "move_5m_pct": round(move_5m, 2),
        "rvol": round(rvol, 2),
        "above_vwap": above_vwap,
        "pdh_break": bool(pdh > 0 and ltp > pdh),
        "pdl_break": bool(pdl > 0 and ltp < pdl),
    }
    _QUOTE_CACHE[sym] = (now, info)
    return info


def _evaluate_verdict(direction: str, mv: dict) -> tuple:
    pct = float(mv.get("pct_change") or 0)
    m5 = float(mv.get("move_5m_pct") or 0)
    rvol = float(mv.get("rvol") or 0)
    above_vwap = mv.get("above_vwap")

    if direction == "BULLISH":
        if pct >= 3.5:
            return "LATE / CHASING RISK", "warn", f"Already +{pct:.1f}% up — avoid chasing top"
        if above_vwap is False and pct < -0.3:
            return "SELL THE NEWS / TRAP", "trap", f"Bullish news pan stock VWAP niche ({pct:+.1f}%) — trap alert!"
        if (above_vwap is True or pct >= 0.8) and (rvol >= 1.6 or m5 >= 0.4 or pct >= 1.2):
            return "CONFIRMED BREAKOUT", "bull", f"Price > VWAP ({pct:+.1f}%, 5m {m5:+.2f}%, RVOL {rvol:.1f}x)"
        return "WATCHING REACTION", "neutral", f"Awaiting volume/VWAP confirmation ({pct:+.1f}%)"

    if direction == "BEARISH":
        if pct <= -3.5:
            return "LATE / CHASING RISK", "warn", f"Already {pct:.1f}% down — avoid chasing bottom"
        if above_vwap is True and pct > 0.3:
            return "BEAR TRAP / ABSORBED", "trap", f"Bearish news pan stock VWAP upar ({pct:+.1f}%) — buyers absorbing!"
        if (above_vwap is False or pct <= -0.8) and (rvol >= 1.6 or m5 <= -0.4 or pct <= -1.2):
            return "CONFIRMED BREAKDOWN", "bear", f"Price < VWAP ({pct:+.1f}%, 5m {m5:+.2f}%, RVOL {rvol:.1f}x)"
        return "WATCHING REACTION", "neutral", f"Awaiting breakdown confirmation ({pct:+.1f}%)"

    return "WATCHING", "neutral", ""


def get_news_radar(top10_stocks: list = None, force: bool = False) -> dict:
    """Return High-Impact News Radar items + live backend stock movement confirmation (60s cache)."""
    now = int(time.time())
    with _LOCK:
        if not force and _CACHE["data"] and (now - _CACHE["ts"] < 60):
            return _CACHE["data"]

    raw_items = []
    bse_items = _fetch_bse_announcements()
    raw_items.extend(bse_items)
    raw_items.extend(_fetch_rss_feed(
        "https://economictimes.indiatimes.com/markets/stocks/rssfeeds/2146842.cms", "ET Markets", 15
    ))
    raw_items.extend(_fetch_rss_feed(
        "https://news.google.com/rss/search?q=NSE+stock+order+win+OR+USFDA+OR+results+OR+SEBI+OR+buyback&hl=en-IN&gl=IN&ceid=IN:en",
        "Google News",
        15,
    ))

    top10_map = {str(s.get("symbol") or "").upper(): s for s in (top10_stocks or [])}
    seen_keys = set()
    alerts = []

    for it in raw_items:
        title = it["title"]
        sym = _match_symbol(title)
        if not sym:
            continue
        impact_score, direction, hits = _classify_impact(title)
        if impact_score < 55:
            continue
        dedup = f"{sym}:{title[:45].lower()}"
        if dedup in seen_keys:
            continue
        seen_keys.add(dedup)

        mv = _fetch_stock_intraday_check(sym, top10_map)
        verdict, v_type, v_note = _evaluate_verdict(direction, mv)
        alerts.append({
            "id": dedup,
            "symbol": sym,
            "title": title,
            "source": it["source"],
            "feed_type": it["feed_type"],
            "published": it["published"],
            "link": it["link"],
            "direction": direction,
            "impact_score": impact_score,
            "keywords": hits,
            "movement": mv,
            "verdict": verdict,
            "verdict_type": v_type,
            "verdict_note": v_note,
        })
        if len(alerts) >= 12:
            break

    # Prioritize confirmed breakouts/breakdowns and highest impact score
    rank_map = {"bull": 3, "bear": 3, "trap": 2, "warn": 1, "neutral": 0}
    alerts.sort(key=lambda x: (rank_map.get(x["verdict_type"], 0), x["impact_score"]), reverse=True)

    top_popup = next((a for a in alerts if a["verdict_type"] in ("bull", "bear", "trap")), None)
    result = {
        "updated_ist": datetime.now(IST).strftime("%H:%M:%S IST"),
        "bse_live_ok": len(bse_items) > 0,
        "latency_note": (
            "BSE Corporate Filings (~15–60s) + ET/News RSS (~2–10m) · Backend verified with 5-min price, RVOL & VWAP"
            if len(bse_items) > 0
            else "RSS Feeds (~2–15m delay; BSE API quiet/after-hours) · Backend verified with 5-min price, RVOL & VWAP"
        ),
        "count": len(alerts),
        "top_popup": top_popup,
        "items": alerts,
    }
    with _LOCK:
        _CACHE["ts"] = now
        _CACHE["data"] = result
    return result
