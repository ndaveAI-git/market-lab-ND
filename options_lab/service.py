"""Two-Speed Background Polling Service & API Dispatcher for Market Lab — Options Scalp Lab (v5 Pro).
- Fast Lane (2.0s during live market): Angel One batch quotes (Spot + VIX + Option Chain) + Open Trade SL/Target management.
- Slow Lane (30s–90s independent thread): Top 10 Heavyweights, Global Macro, BSE/RSS News Radar (never blocks Option Chain!).
"""
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from options_lab import angel_options as AO
from options_lab import confluence as CF
from options_lab import macro_intel as MI
from options_lab import news_fii as NF
from options_lab import news_radar as NR
from options_lab import oi_traps as OT
from options_lab import options_analyst as OA
from options_lab import paper_trader as PT
from options_lab import storage as ST
from options_lab import top10_tracker as T10
from options_lab.charges import calc_charges, lot_size

IST = ZoneInfo("Asia/Kolkata")
_STATE_LOCK = threading.RLock()
_CACHE = {"NIFTY": None, "SENSEX": None}
_PREV_OI = {"NIFTY": {}, "SENSEX": {}}
_PREV_OI_DAY = {"NIFTY": "", "SENSEX": ""}
_LAST_LOG_MIN = {"NIFTY": "", "SENSEX": ""}
_SLOW_CACHE = {
    "top10": None,
    "macro": None,
    "news_radar": None,
    "top10_ts": 0,
    "macro_ts": 0,
    "news_ts": 0,
}
_ACTIVE_INDEX = "NIFTY"
_ACTIVE_EXPIRY = None
_STARTED = False


def _get_cached_slow() -> tuple:
    with _STATE_LOCK:
        return _SLOW_CACHE["top10"], _SLOW_CACHE["macro"], _SLOW_CACHE["news_radar"]


def _refresh_slow_once(force: bool = False):
    """Refresh Top 10, Global Macro, and News Radar independently (never blocks Fast Lane)."""
    now = int(time.time())
    st = ST.get_settings()
    with _STATE_LOCK:
        nifty_spot = float((_CACHE.get("NIFTY") or {}).get("spot") or 25000.0)
        t10_due = force or (_SLOW_CACHE["top10"] is None) or (now - _SLOW_CACHE["top10_ts"] >= 30)
        mac_due = force or (_SLOW_CACHE["macro"] is None) or (now - _SLOW_CACHE["macro_ts"] >= 90)
        news_due = force or (_SLOW_CACHE["news_radar"] is None) or (now - _SLOW_CACHE["news_ts"] >= 45)

    if t10_due:
        try:
            t10 = T10.get_top10_snapshot(nifty_spot=nifty_spot, extra_stocks=st.get("custom_stocks") or [], force=force)
            with _STATE_LOCK:
                _SLOW_CACHE["top10"] = t10
                _SLOW_CACHE["top10_ts"] = int(time.time())
        except Exception:
            pass

    if mac_due:
        try:
            mac = MI.get_macro_snapshot(extra_symbols=st.get("custom_macro") or [], force=force)
            with _STATE_LOCK:
                _SLOW_CACHE["macro"] = mac
                _SLOW_CACHE["macro_ts"] = int(time.time())
        except Exception:
            pass

    if news_due:
        try:
            with _STATE_LOCK:
                t10_cur = _SLOW_CACHE["top10"] or {}
            t10_stocks = (t10_cur.get("stocks") or []) + (t10_cur.get("custom_stocks") or [])
            nr = NR.get_news_radar(top10_stocks=t10_stocks, force=force)
            with _STATE_LOCK:
                _SLOW_CACHE["news_radar"] = nr
                _SLOW_CACHE["news_ts"] = int(time.time())
        except Exception:
            pass


def refresh_index(index_name: str, expiry: str = None, allow_auto: bool = False) -> dict:
    """Fast-lane refresh: ONLY fetches Angel One Option Chain + local Greeks/Confluence/Analyst (~300ms)."""
    t0 = time.time()
    idx = index_name.upper()
    if idx not in ("NIFTY", "SENSEX"):
        idx = "NIFTY"
    prev_oi = _PREV_OI.get(idx) or {}
    try:
        data = AO.fetch_option_chain(idx, expiry_override=expiry, prev_oi_map=prev_oi)
    except Exception as e:
        return {"status": "error", "index": idx, "error": str(e), "live": False}

    if data.get("status") != "ok":
        return data

    if _PREV_OI_DAY.get(idx) != data.get("day") or not _PREV_OI.get(idx):
        m = {}
        for r in data.get("chain") or []:
            for side in ("ce", "pe"):
                it = r.get(side) or {}
                if it.get("token"):
                    m[str(it["token"])] = int(it.get("oi") or 0)
        _PREV_OI[idx] = m
        _PREV_OI_DAY[idx] = data.get("day", "")

    st = ST.get_settings()
    t10_snap, mac_snap, _ = _get_cached_slow()

    conf = CF.evaluate_confluence(
        data,
        sl_pct=float(st.get("sl_pct", 12.0)),
        t1_pct=float(st.get("target1_pct", 15.0)),
        t2_pct=float(st.get("target2_pct", 25.0)),
        top10=t10_snap,
        macro=mac_snap,
    )
    data["confluence"] = conf
    data["best_strike"] = conf.get("best_strike")
    data["oi_traps"] = OT.detect_oi_traps(data)
    data["db_size_mb"] = ST.db_size_mb()

    # Senior Quantitative Options Analyst (Premium Trap + Straddle Decay + 15m OI Velocity + Per-Strike Buy %)
    base_thr = float(st.get("score_threshold", 75))
    analyst = OA.analyze_chain(data, base_threshold=base_thr)
    data["analyst"] = analyst
    data["fetch_ms"] = int((time.time() - t0) * 1000)

    bs = data["best_strike"]
    if bs and bs.get("entry", 0) > 0:
        data["charges_preview"] = calc_charges(
            idx, bs["entry"], bs["target1"], lot_size(idx), float(st.get("brokerage_per_order", 20.0))
        )
    else:
        data["charges_preview"] = None

    if not expiry:
        with _STATE_LOCK:
            _CACHE[idx] = data

    if AO.is_market_hours():
        PT.manage_open_trades(idx, data)
        hhmm = datetime.now(IST).strftime("%H:%M")
        if _LAST_LOG_MIN.get(idx) != hhmm:
            ST.save_snapshot(idx, data["day"], hhmm, data)
            _LAST_LOG_MIN[idx] = hhmm

        prem_trap_active = bool((analyst.get("premium_trap") or {}).get("trap_active"))
        straddle_sellers = (analyst.get("straddle") or {}).get("regime") == "SELLERS_CONTROL"
        eff_thr = float((analyst.get("guardrails") or {}).get("effective_threshold") or base_thr)

        if allow_auto and bool(st.get("auto_buy")) and bs:
            if prem_trap_active or straddle_sellers or not conf.get("gate_pass") or float(conf.get("score") or 0) < eff_thr:
                try:
                    from ai_lab.service import log_shadow_rejection
                    rej = (
                        "Premium Trap" if prem_trap_active
                        else ("Straddle Sellers Control" if straddle_sellers
                              else ("Gate Blocked" if not conf.get("gate_pass") else f"Score < {eff_thr}"))
                    )
                    log_shadow_rejection(idx, bs.get("opt_type", ""), bs.get("strike", 0), bs.get("ltp", 0), rej, float(conf.get("score") or 0))
                except Exception:
                    pass
        if allow_auto and bool(st.get("auto_buy")) and conf.get("gate_pass") and not prem_trap_active and not straddle_sellers:
            if float(conf.get("score") or 0) >= eff_thr and bs:
                opens = [t for t in PT.list_trades(20) if t["status"] == "OPEN" and t["index_name"] == idx]
                if not opens:
                    bs_with_exp = dict(bs, expiry=data.get("expiry"))
                    PT.open_paper_trade(
                        index_name=idx,
                        strike_info=bs_with_exp,
                        lots=int(st.get("default_lots", 1)),
                        source="AUTO",
                        entry_score=float(conf["score"]),
                        entry_reason=conf["insight"],
                        snapshot_meta={"spot": data["spot"], "vix": data["vix"], "pcr": data["metrics"]["pcr_oi"]},
                    )
    return data


def _fast_worker():
    """Fast-Lane 2.0s tick loop: prioritizes active index every 2s during live market."""
    tick_n = 0
    while True:
        try:
            is_live = AO.is_market_hours()
            with _STATE_LOCK:
                primary = _ACTIVE_INDEX
            secondary = "SENSEX" if primary == "NIFTY" else "NIFTY"

            refresh_index(primary, allow_auto=True)
            if (tick_n % 5 == 0) or (not is_live):
                refresh_index(secondary, allow_auto=True)

            tick_n += 1
            time.sleep(2.0 if is_live else 60.0)
        except Exception:
            time.sleep(5.0)


def _slow_worker():
    """Slow-Lane independent thread for Top 10 Stocks, Global Macro, and News Radar."""
    time.sleep(1.5)
    while True:
        try:
            _refresh_slow_once(force=False)
            time.sleep(15.0 if AO.is_market_hours() else 90.0)
        except Exception:
            time.sleep(30.0)


def start_background():
    global _STARTED
    if _STARTED:
        return
    ST.init_db()
    _STARTED = True
    threading.Thread(target=_fast_worker, name="options-lab-fast", daemon=True).start()
    threading.Thread(target=_slow_worker, name="options-lab-slow", daemon=True).start()


def get_live_state(index_name: str = "NIFTY", expiry: str = None, force: bool = False) -> dict:
    global _ACTIVE_INDEX, _ACTIVE_EXPIRY
    idx = index_name.upper()
    if idx not in ("NIFTY", "SENSEX"):
        idx = "NIFTY"
    with _STATE_LOCK:
        _ACTIVE_INDEX = idx
        _ACTIVE_EXPIRY = expiry
        cached = _CACHE.get(idx)

    if expiry or force:
        return refresh_index(idx, expiry=expiry, allow_auto=False)
    max_age = 4 if AO.is_market_hours() else 90
    if cached and (int(time.time()) - int(cached.get("ts") or 0) <= max_age):
        return cached
    return refresh_index(idx, allow_auto=False)


def get_fast_tick(index_name: str = "NIFTY", expiry: str = None) -> dict:
    """Ultra-lightweight 2-second tick payload (Chain + Analyst + Account + Open Trades only)."""
    t0 = time.time()
    data = get_live_state(index_name, expiry=expiry, force=False)
    open_trades = [t for t in PT.list_trades(30) if t["status"] == "OPEN"]
    return {
        "market": data,
        "account": PT.get_account_summary(),
        "open_trades": open_trades,
        "server_ts": int(time.time()),
        "tick_ms": int((time.time() - t0) * 1000),
    }


def get_overview(index_name: str = "NIFTY", expiry: str = None, force: bool = False) -> dict:
    data = get_live_state(index_name, expiry=expiry, force=force)
    st = ST.get_settings()
    t10, mac, nr = _get_cached_slow()
    if force or t10 is None or mac is None or nr is None:
        _refresh_slow_once(force=force)
        t10, mac, nr = _get_cached_slow()
    return {
        "market": data,
        "top10": t10 or {},
        "macro": mac or {},
        "news_radar": nr or {},
        "account": PT.get_account_summary(),
        "settings": st,
        "backtest": PT.compute_backtest_stats(),
        "trades": PT.list_trades(50),
    }


def get_news(query: str) -> dict:
    return {"query": query, "items": NF.fetch_news(query, limit=4)}


def handle_post(path: str, body: dict) -> dict:
    if path == "/api/opt/trade/buy":
        idx = (body.get("index") or "NIFTY").upper()
        lots = max(1, min(50, int(body.get("lots") or 1)))
        st_data = get_live_state(idx)
        req_si = body.get("strike_info") or {}
        req_tok = str(req_si.get("token") or "")
        strike_info = None
        if req_tok:
            for r in st_data.get("chain") or []:
                for side in ("ce", "pe"):
                    it = r.get(side) or {}
                    if str(it.get("token")) == req_tok:
                        strike_info = {
                            "symbol": it["symbol"], "token": it["token"], "exchange": it["exchange"],
                            "opt_type": side.upper(), "strike": r["strike"], "expiry": st_data.get("expiry", ""),
                            "ltp": it.get("ltp", 0.0), "bid": it.get("bid", 0.0), "ask": it.get("ask", 0.0),
                        }
                        break
        if not strike_info:
            strike_info = st_data.get("best_strike")
        if not strike_info:
            return {"ok": False, "error": "No strike available."}
        strike_info = dict(strike_info)
        strike_info.setdefault("expiry", st_data.get("expiry", ""))
        conf = st_data.get("confluence") or {}
        return PT.open_paper_trade(
            index_name=idx,
            strike_info=strike_info,
            lots=lots,
            source="MANUAL",
            entry_score=float(conf.get("score") or 0),
            entry_reason=conf.get("insight") or "Manual paper entry",
            snapshot_meta={"spot": st_data.get("spot"), "vix": st_data.get("vix")},
        )
    if path == "/api/opt/trade/close":
        tid = int(body.get("trade_id") or 0)
        exit_px = 0.0
        opens = [t for t in PT.list_trades(50) if t["id"] == tid and t["status"] == "OPEN"]
        if not opens:
            return {"ok": False, "error": "Open trade not found."}
        tr = opens[0]
        st_data = get_live_state(tr["index_name"])
        for r in st_data.get("chain") or []:
            for side in ("ce", "pe"):
                it = r.get(side) or {}
                if str(it.get("token")) == str(tr.get("token")):
                    exit_px = float(it.get("bid") or it.get("ltp") or 0)
        if exit_px <= 0 and tr.get("token"):
            sq = AO.fetch_single_quote(tr.get("exchange"), tr.get("token"))
            exit_px = float(sq.get("bid") or sq.get("ltp") or 0)
        if exit_px <= 0:
            return {"ok": False, "error": "Live exit price unavailable from broker feed."}
        return PT.close_paper_trade(tid, exit_px, body.get("reason") or "MANUAL_EXIT")
    if path == "/api/opt/settings":
        res = {"ok": True, "settings": ST.update_settings(body or {})}
        if "custom_stocks" in (body or {}) or "custom_macro" in (body or {}):
            threading.Thread(target=_refresh_slow_once, kwargs={"force": True}, daemon=True).start()
        return res
    return {"ok": False, "error": "Unknown POST endpoint"}
