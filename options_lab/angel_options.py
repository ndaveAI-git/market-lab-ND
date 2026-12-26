"""Live NIFTY (NFO) & SENSEX (BFO) option chain fetcher using existing Angel One SmartAPI keys."""
import json
import threading
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from options_lab.charges import lot_size
from options_lab.greeks import enrich_chain

IST = ZoneInfo("Asia/Kolkata")
SCRIP_MASTER_URL = "https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json"
SCRIP_CACHE_DIR = Path(__file__).resolve().parent.parent / "data" / "opt_cache"
QUOTE_URL = "https://apiconnect.angelone.in/rest/secure/angelbroking/market/v1/quote/"
CANDLE_URL = "https://apiconnect.angelone.in/rest/secure/angelbroking/historical/v1/getCandleData"

INDEX_CONFIG = {
    "NIFTY": {"name": "NIFTY", "opt_exch": "NFO", "spot_exch": "NSE", "spot_token": "99926000", "step": 50},
    "SENSEX": {"name": "SENSEX", "opt_exch": "BFO", "spot_exch": "BSE", "spot_token": "99919000", "step": 100},
}
VIX_TOKEN = "99926017"

_LOCK = threading.Lock()
_SCRIP_INDEX = {"day": None, "NIFTY": {}, "SENSEX": {}}
_SESSION_MEMO = {"day": None, "jwt": None, "api_key": None}


def _now_ist() -> datetime:
    return datetime.now(IST)


def _today_str() -> str:
    return _now_ist().strftime("%Y-%m-%d")


# Official NSE Equity Derivatives Holidays (2026)
NSE_HOLIDAYS = {
    "2026-01-26", "2026-03-03", "2026-03-26", "2026-03-31", "2026-04-03",
    "2026-04-14", "2026-05-01", "2026-05-28", "2026-06-26", "2026-09-14",
    "2026-10-02", "2026-10-20", "2026-11-10", "2026-11-24", "2026-12-25",
}


def is_market_hours(dt: datetime = None) -> bool:
    dt = dt or _now_ist()
    if dt.weekday() >= 5:
        return False
    if dt.strftime("%Y-%m-%d") in NSE_HOLIDAYS:
        return False
    hm = dt.hour * 100 + dt.minute
    return 915 <= hm <= 1530


def _get_angel_auth(force_relogin: bool = False):
    """Reuse saved Angel One SmartAPI credentials & session from lab.prices / lab.brokers without printing keys."""
    from lab import brokers as B
    from lab import prices as P

    keys = P._keys("angel")
    if not keys:
        return None, None, "Angel One API keys are not saved yet. Connect Angel One from the top bar first."

    day = _today_str()
    if not force_relogin:
        sess = P._session("angel")
        if sess and sess.get("jwt"):
            return keys["api_key"], sess["jwt"], None

    with _LOCK:
        if not force_relogin and _SESSION_MEMO["day"] == day and _SESSION_MEMO["jwt"]:
            return _SESSION_MEMO["api_key"], _SESSION_MEMO["jwt"], None
        reg = getattr(B, "ALL", None) or getattr(B, "BROKERS", None) or {}
        b = reg.get("angel") if isinstance(reg, dict) else None
        if b is None and hasattr(B, "Angel"):
            b = B.Angel()
        if b is None:
            return None, None, "Angel One broker adapter unavailable in lab.brokers."
        s_tok = b.login(keys)
        P._keep("angel", s_tok)
        _SESSION_MEMO.update(day=day, jwt=s_tok["jwt"], api_key=keys["api_key"])
        return keys["api_key"], s_tok["jwt"], None


def _angel_headers(api_key: str, jwt: str) -> dict:
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-UserType": "USER",
        "X-SourceID": "WEB",
        "X-ClientLocalIP": "127.0.0.1",
        "X-ClientPublicIP": "127.0.0.1",
        "X-MACAddress": "00:00:00:00:00:00",
        "X-PrivateKey": api_key,
        "Authorization": f"Bearer {jwt}",
    }


def _post_json(url: str, headers: dict, payload: dict, timeout: int = 15) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _load_scrip_index() -> dict:
    day = _today_str()
    if _SCRIP_INDEX["day"] == day and _SCRIP_INDEX["NIFTY"]:
        return _SCRIP_INDEX

    SCRIP_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = SCRIP_CACHE_DIR / f"opt_master_{day}.json"

    if cache_file.exists():
        try:
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            _SCRIP_INDEX.update(day=day, NIFTY=data.get("NIFTY", {}), SENSEX=data.get("SENSEX", {}))
            return _SCRIP_INDEX
        except Exception:
            pass

    req = urllib.request.Request(SCRIP_MASTER_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        raw = json.loads(resp.read().decode("utf-8"))

    parsed = {"NIFTY": {}, "SENSEX": {}}
    today_dt = _now_ist().date()

    for row in raw:
        exch = row.get("exch_seg")
        name = row.get("name")
        itype = row.get("instrumenttype")
        if not ((exch == "NFO" and name == "NIFTY" and itype == "OPTIDX") or
                (exch == "BFO" and name == "SENSEX" and itype == "OPTIDX")):
            continue
        exp_str = row.get("expiry") or ""
        sym = row.get("symbol") or ""
        if not exp_str or not (sym.endswith("CE") or sym.endswith("PE")):
            continue
        try:
            exp_dt = datetime.strptime(exp_str, "%d%b%Y").date()
        except Exception:
            continue
        if exp_dt < today_dt:
            continue
        try:
            strike_raw = float(row.get("strike") or 0)
            strike = round(strike_raw / 100.0, 2) if strike_raw > 0 else 0.0
        except Exception:
            continue
        if strike <= 0:
            continue
        opt_type = "CE" if sym.endswith("CE") else "PE"
        bucket = parsed[name].setdefault(exp_str, {})
        s_key = str(int(strike) if strike.is_integer() else strike)
        bucket.setdefault(s_key, {})[opt_type] = {
            "token": str(row.get("token")),
            "symbol": sym,
            "strike": strike,
            "exchange": exch,
        }

    # Cleanup older cache files
    for old in SCRIP_CACHE_DIR.glob("opt_master_*.json"):
        if old.name != cache_file.name:
            try:
                old.unlink()
            except Exception:
                pass
    cache_file.write_text(json.dumps(parsed), encoding="utf-8")
    _SCRIP_INDEX.update(day=day, NIFTY=parsed["NIFTY"], SENSEX=parsed["SENSEX"])
    return _SCRIP_INDEX


def _sorted_expiries(exp_map: dict) -> list:
    items = []
    for exp_str in exp_map.keys():
        try:
            dt = datetime.strptime(exp_str, "%d%b%Y").date()
            items.append((dt, exp_str))
        except Exception:
            continue
    items.sort(key=lambda x: x[0])
    return [x[1] for x in items]


def _years_to_expiry(exp_str: str) -> tuple:
    now = _now_ist()
    exp_date = datetime.strptime(exp_str, "%d%b%Y").date()
    exp_dt = datetime(exp_date.year, exp_date.month, exp_date.day, 15, 30, tzinfo=IST)
    secs = max(60.0, (exp_dt - now).total_seconds())
    is_expiry_day = (exp_date == now.date())
    return secs / (365.0 * 86400.0), is_expiry_day, round(secs / 86400.0, 2)


def _fetch_full_quotes(headers: dict, exchange_tokens: dict) -> dict:
    """Batch fetch FULL quotes (LTP, Bid, Ask, OI, Volume, Close) keyed by symbolToken."""
    out = {}
    for exch, tokens in exchange_tokens.items():
        # Angel One allows up to 50 tokens per quote call
        for i in range(0, len(tokens), 50):
            batch = tokens[i:i + 50]
            if not batch:
                continue
            resp = _post_json(QUOTE_URL, headers, {"mode": "FULL", "exchangeTokens": {exch: batch}})
            if not resp.get("status"):
                code = str(resp.get("errorcode") or "")
                msg = str(resp.get("message") or "")
                if code in ("AG8001", "AG8002", "AG8003") or "token" in msg.lower():
                    ak, njwt, aerr = _get_angel_auth(force_relogin=True)
                    if not aerr and njwt:
                        headers.update(_angel_headers(ak, njwt))
                        resp = _post_json(QUOTE_URL, headers, {"mode": "FULL", "exchangeTokens": {exch: batch}})
                if not resp.get("status"):
                    err = resp.get("message") or resp.get("errorcode") or "Quote fetch refused"
                    raise RuntimeError(str(err))
            fetched = (resp.get("data") or {}).get("fetched") or []
            for item in fetched:
                tok = str(item.get("symbolToken") or "")
                if tok:
                    out[tok] = item
    return out


def fetch_option_chain(index_name: str = "NIFTY", expiry_override: str = None, prev_oi_map: dict = None) -> dict:
    """Fetch live NIFTY/SENSEX option chain (ATM ± 10) with local Greeks, GEX, PCR, Max Pain."""
    idx = index_name.upper()
    if idx not in INDEX_CONFIG:
        idx = "NIFTY"
    cfg = INDEX_CONFIG[idx]
    prev_oi_map = prev_oi_map or {}

    api_key, jwt, auth_err = _get_angel_auth()
    if auth_err:
        return {"status": "error", "error": auth_err, "index": idx, "live": False}

    headers = _angel_headers(api_key, jwt)

    # 1. Fetch spot & India VIX first
    req_spot = {cfg["spot_exch"]: [cfg["spot_token"]]}
    if cfg["spot_exch"] == "NSE":
        req_spot["NSE"].append(VIX_TOKEN)
    else:
        req_spot["NSE"] = [VIX_TOKEN]
    spot_quotes = _fetch_full_quotes(headers, req_spot)

    spot_item = spot_quotes.get(cfg["spot_token"]) or {}
    vix_item = spot_quotes.get(VIX_TOKEN) or {}
    spot = float(spot_item.get("ltp") or 0.0)
    spot_close = float(spot_item.get("close") or spot)
    spot_chg = round(spot - spot_close, 2)
    spot_chg_pct = round((spot_chg / spot_close) * 100.0, 2) if spot_close > 0 else 0.0

    vix = float(vix_item.get("ltp") or 0.0)
    vix_close = float(vix_item.get("close") or vix)
    vix_chg_pct = round(((vix - vix_close) / vix_close) * 100.0, 2) if vix_close > 0 else 0.0

    if spot <= 0:
        return {"status": "error", "error": f"Spot quote unavailable for {idx}", "index": idx, "live": False}

    # 2. Resolve nearest expiry + ATM ± 10 strikes
    scrip = _load_scrip_index()
    exp_map = scrip.get(idx) or {}
    expiries = _sorted_expiries(exp_map)
    if not expiries:
        return {"status": "error", "error": f"No active {idx} expiries found in Scrip Master", "index": idx, "live": False}
    expiry = expiry_override if (expiry_override in exp_map) else expiries[0]

    step = cfg["step"]
    atm = round(spot / step) * step
    target_strikes = [atm + i * step for i in range(-10, 11)]
    strike_map = exp_map.get(expiry) or {}

    tokens = []
    meta_rows = []
    for k in target_strikes:
        s_key = str(int(k) if float(k).is_integer() else k)
        pair = strike_map.get(s_key)
        if not pair:
            continue
        ce_m = pair.get("CE")
        pe_m = pair.get("PE")
        if ce_m:
            tokens.append(ce_m["token"])
        if pe_m:
            tokens.append(pe_m["token"])
        meta_rows.append({"strike": float(k), "ce_m": ce_m, "pe_m": pe_m})

    opt_quotes = _fetch_full_quotes(headers, {cfg["opt_exch"]: tokens}) if tokens else {}

    def _pack(m):
        if not m:
            return {"ltp": 0.0, "bid": 0.0, "ask": 0.0, "oi": 0, "oi_chg": 0, "vol": 0, "chg": 0.0, "chg_pct": 0.0}
        q = opt_quotes.get(m["token"]) or {}
        ltp = float(q.get("ltp") or 0.0)
        close = float(q.get("close") or ltp)
        depth = q.get("depth") or {}
        buy_d = depth.get("buy") or []
        sell_d = depth.get("sell") or []
        bid = float(buy_d[0].get("price") or 0.0) if buy_d else 0.0
        ask = float(sell_d[0].get("price") or 0.0) if sell_d else 0.0
        oi = int(float(q.get("opnInterest") or 0))
        prev_oi = prev_oi_map.get(m["token"])
        oi_chg = int(oi - prev_oi) if prev_oi is not None else 0
        chg = round(ltp - close, 2)
        chg_pct = round((chg / close) * 100.0, 2) if close > 0 else 0.0
        return {
            "token": m["token"],
            "symbol": m["symbol"],
            "exchange": m["exchange"],
            "ltp": round(ltp, 2),
            "bid": round(bid, 2),
            "ask": round(ask, 2),
            "spread": round(max(0.0, ask - bid), 2) if (ask > 0 and bid > 0) else 0.0,
            "close": round(close, 2),
            "chg": chg,
            "chg_pct": chg_pct,
            "oi": oi,
            "oi_chg": oi_chg,
            "vol": int(float(q.get("tradeVolume") or 0)),
        }

    rows = [{"strike": mr["strike"], "is_atm": mr["strike"] == atm, "ce": _pack(mr["ce_m"]), "pe": _pack(mr["pe_m"])}
            for mr in meta_rows]

    t_yrs, is_exp_day, dte = _years_to_expiry(expiry)
    metrics = enrich_chain(rows, spot, t_yrs, lot_size(idx))
    now = _now_ist()

    return {
        "status": "ok",
        "index": idx,
        "exchange": cfg["opt_exch"],
        "lot_size": lot_size(idx),
        "live": is_market_hours(now),
        "source": "ANGEL_LIVE" if is_market_hours(now) else "ANGEL_LAST_QUOTE",
        "ts": int(time.time()),
        "time_ist": now.strftime("%H:%M:%S IST"),
        "day": now.strftime("%Y-%m-%d"),
        "expiry": expiry,
        "expiries": expiries[:4],
        "is_expiry_day": is_exp_day,
        "dte_days": dte,
        "spot": round(spot, 2),
        "spot_chg": spot_chg,
        "spot_chg_pct": spot_chg_pct,
        "atm": float(atm),
        "vix": round(vix, 2),
        "vix_chg_pct": vix_chg_pct,
        "metrics": metrics,
        "chain": rows,
    }


def fetch_option_candles(exchange: str, token: str, interval: str = "FIVE_MINUTE", days: int = 3) -> dict:
    """Fetch intraday candles for any clicked option strike via Angel One SmartAPI."""
    api_key, jwt, auth_err = _get_angel_auth()
    if auth_err:
        return {"status": "error", "error": auth_err, "candles": []}
    headers = _angel_headers(api_key, jwt)
    now = _now_ist()
    frm = (now - timedelta(days=days)).strftime("%Y-%m-%d 09:15")
    to = now.strftime("%Y-%m-%d 15:30")
    resp = _post_json(CANDLE_URL, headers, {
        "exchange": exchange,
        "symboltoken": str(token),
        "interval": interval,
        "fromdate": frm,
        "todate": to,
    })
    if not resp.get("status"):
        return {"status": "error", "error": str(resp.get("message") or "No candle data"), "candles": []}
    raw = resp.get("data") or []
    candles = [{"t": c[0], "o": c[1], "h": c[2], "l": c[3], "c": c[4], "v": c[5]} for c in raw]
    return {"status": "ok", "exchange": exchange, "token": str(token), "interval": interval, "candles": candles}


def fetch_single_quote(exchange: str, token: str) -> dict:
    """Fetch live Bid/Ask/LTP for a single option token (even if outside ATM±10 or on another expiry)."""
    if not exchange or not token:
        return {}
    try:
        api_key, jwt, auth_err = _get_angel_auth()
        if auth_err or not jwt:
            return {}
        headers = _angel_headers(api_key, jwt)
        qmap = _fetch_full_quotes(headers, {str(exchange): [str(token)]})
        q = qmap.get(str(token)) or {}
        if not q:
            return {}
        ltp = float(q.get("ltp") or 0.0)
        depth = q.get("depth") or {}
        buy_d = depth.get("buy") or []
        sell_d = depth.get("sell") or []
        bid = float(buy_d[0].get("price") or 0.0) if buy_d else 0.0
        ask = float(sell_d[0].get("price") or 0.0) if sell_d else 0.0
        return {"token": str(token), "exchange": str(exchange), "ltp": round(ltp, 2), "bid": round(bid, 2), "ask": round(ask, 2)}
    except Exception:
        return {}
