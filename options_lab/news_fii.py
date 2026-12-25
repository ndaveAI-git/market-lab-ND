"""Live News RSS fetcher (Google News) and NSE FII/DII Daily Activity fetcher (zero fabrication)."""
import json
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from http.cookiejar import CookieJar

_LOCK = threading.Lock()
_NEWS_CACHE = {}   # query -> (ts, items)
_FII_CACHE = {"ts": 0, "data": None}


def fetch_news(query: str, limit: int = 4) -> list:
    """Fetch latest headlines via free Google News RSS (cached 10 mins)."""
    q = (query or "").strip()
    if not q:
        return []
    now = int(time.time())
    with _LOCK:
        cached = _NEWS_CACHE.get(q.lower())
        if cached and (now - cached[0] < 600):
            return cached[1][:limit]

    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q)}&hl=en-IN&gl=IN&ceid=IN:en"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    items = []
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            xml_bytes = resp.read()
        root = ET.fromstring(xml_bytes)
        for item in root.findall(".//item")[: max(limit, 6)]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            src_el = item.find("source")
            src = (src_el.text or "").strip() if src_el is not None else ""
            if title:
                items.append({"title": title, "link": link, "published": pub[:22], "source": src})
    except Exception:
        items = []

    with _LOCK:
        _NEWS_CACHE[q.lower()] = (now, items)
    return items[:limit]


def fetch_macro_news() -> list:
    """Fetch combined macro headlines relevant to Indian options scalping (Crude, DXY, Nifty/RBI/Fed)."""
    return fetch_news("India stock market OR Nifty OR Brent crude OR US Dollar index DXY OR RBI Fed", limit=5)


def fetch_fii_dii(force: bool = False) -> dict:
    """Fetch official NSE FII/DII provisional cash activity (cached 30 mins; honest unavailable state if NSE blocks cloud IP)."""
    now = int(time.time())
    with _LOCK:
        if not force and _FII_CACHE["data"] and (now - _FII_CACHE["ts"] < 1800):
            return _FII_CACHE["data"]

    cj = CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
        "Accept": "application/json,text/html,*/*",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.nseindia.com/reports/fii-dii",
    }
    out = {
        "ok": False,
        "date": None,
        "fii": None,
        "dii": None,
        "net_combined": None,
        "note": "NSE FII/DII live API blocked on cloud IP — check directly on nseindia.com/reports/fii-dii",
    }
    try:
        req1 = urllib.request.Request("https://www.nseindia.com", headers=headers)
        with opener.open(req1, timeout=8):
            pass
        req2 = urllib.request.Request("https://www.nseindia.com/api/fiidiiTradeReact", headers=headers)
        with opener.open(req2, timeout=8) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        if isinstance(raw, list) and raw:
            fii_row = next((r for r in raw if "FII" in str(r.get("category", "")).upper()), None)
            dii_row = next((r for r in raw if "DII" in str(r.get("category", "")).upper()), None)
            def _clean(r):
                if not r:
                    return None
                return {
                    "category": r.get("category"),
                    "date": r.get("date"),
                    "buy": round(float(str(r.get("buyValue", 0)).replace(",", "")), 2),
                    "sell": round(float(str(r.get("sellValue", 0)).replace(",", "")), 2),
                    "net": round(float(str(r.get("netValue", 0)).replace(",", "")), 2),
                }
            fii = _clean(fii_row)
            dii = _clean(dii_row)
            if fii or dii:
                out = {
                    "ok": True,
                    "date": (fii or dii).get("date"),
                    "fii": fii,
                    "dii": dii,
                    "net_combined": round((fii["net"] if fii else 0.0) + (dii["net"] if dii else 0.0), 2),
                    "note": "Official NSE FII/DII provisional cash data (₹ Crores)",
                }
    except Exception:
        pass

    with _LOCK:
        _FII_CACHE["ts"] = now
        _FII_CACHE["data"] = out
    return out
