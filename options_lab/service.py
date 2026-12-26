"""Background polling service & API dispatcher for Market Lab — Options Scalp Lab (v3)."""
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
_STATE_LOCK = threading.Lock()
_CACHE = {"NIFTY": None, "SENSEX": None}
_PREV_OI = {"NIFTY": {}, "SENSEX": {}}
_PREV_OI_DAY = {"NIFTY": "", "SENSEX": ""}
_LAST_LOG_MIN = {"NIFTY": "", "SENSEX": ""}
_STARTED = False


def refresh_index(index_name: str, expiry: str = None, allow_auto: bool = False) -> dict:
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
    t10_snap = T10.get_top10_snapshot(nifty_spot=float(data.get("spot") or 25000.0), extra_stocks=st.get("custom_stocks") or [], force=False)
    mac_snap = MI.get_macro_snapshot(extra_symbols=st.get("custom_macro") or [], force=False)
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

    # v3 Senior Quantitative Options Analyst (Premium Trap + Straddle Decay + 15m OI Velocity + Per-Strike Buy %)
    base_thr = float(st.get("score_threshold", 75))
    analyst = OA.analyze_chain(data, base_threshold=base_thr)
    data["analyst"] = analyst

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

        # v3 Auto-Buy Safety Gates: block during Premium Trap or Straddle Sellers Control, and respect Lunch/Expiry threshold
        prem_trap_active = bool((analyst.get("premium_trap") or {}).get("trap_active"))
        straddle_sellers = (analyst.get("straddle") or {}).get("regime") == "SELLERS_CONTROL"
        eff_thr = float((analyst.get("guardrails") or {}).get("effective_threshold") or base_thr)

        if allow_auto and bool(st.get("auto_buy")) and bs:
            if prem_trap_active or straddle_sellers or not conf.get("gate_pass") or float(conf.get("score") or 0) < eff_thr:
                try:
                    from ai_lab.service import log_shadow_rejection
                    rej = "Premium Trap" if prem_trap_active else ("Straddle Sellers Control" if straddle_sellers else ("Gate Blocked" if not conf.get("gate_pass") else f"Score < {eff_thr}"))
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


def _worker():
    while True:
        try:
            wait_s = 15 if AO.is_market_hours() else 120
            for idx in ("NIFTY", "SENSEX"):
                refresh_index(idx, allow_auto=True)
            time.sleep(wait_s)
        except Exception:
            time.sleep(30)


def start_background():
    global _STARTED
    if _STARTED:
        return
    ST.init_db()
    _STARTED = True
    t = threading.Thread(target=_worker, name="options-lab-worker", daemon=True)
    t.start()


def get_live_state(index_name: str = "NIFTY", expiry: str = None, force: bool = False) -> dict:
    idx = index_name.upper()
    if idx not in ("NIFTY", "SENSEX"):
        idx = "NIFTY"
    if expiry or force:
        return refresh_index(idx, expiry=expiry, allow_auto=False)
    with _STATE_LOCK:
        cached = _CACHE.get(idx)
    if cached and (int(time.time()) - int(cached.get("ts") or 0) < 25):
        return cached
    return refresh_index(idx, allow_auto=False)


def get_overview(index_name: str = "NIFTY", expiry: str = None, force: bool = False) -> dict:
    data = get_live_state(index_name, expiry=expiry, force=force)
    st = ST.get_settings()
    nifty_spot = float(data.get("spot") or 25000.0) if data.get("index") == "NIFTY" else float((_CACHE.get("NIFTY") or {}).get("spot") or 25000.0)
    top10 = T10.get_top10_snapshot(nifty_spot=nifty_spot, extra_stocks=st.get("custom_stocks") or [], force=force)
    return {
        "market": data,
        "top10": top10,
        "macro": MI.get_macro_snapshot(extra_symbols=st.get("custom_macro") or [], force=force),
        "news_radar": NR.get_news_radar(top10_stocks=(top10.get("stocks") or []) + (top10.get("custom_stocks") or []), force=force),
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
        # Always resolve entry price server-side (never trust client-supplied prices)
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
        # Always resolve live server-side Bid/LTP (ignore client-supplied fake exit_price)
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
        return {"ok": True, "settings": ST.update_settings(body or {})}
    return {"ok": False, "error": "Unknown POST endpoint"}
