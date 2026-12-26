"""AI Quant Lab Service — Orchestrates 20-Strategy Parallel Classroom, Frozen Policy / Offline Learning Loop,
Strict-Causality Replay, Shadow Mode, Reward Hacking Demo, Deflated Sharpe, Monte Carlo, and /api/ai/health."""
import json
import sqlite3
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ai_lab import analytics_engine as AE
from ai_lab import strategies_20 as S20

IST = ZoneInfo("Asia/Kolkata")
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "ai_quant_lab.db"
_LOCK = threading.RLock()
_DB_READY = False
_CANDLE_CACHE = {}   # (sym, rng) -> (ts, candles)
_LAB_CACHE = {}      # (sym, rng, obj) -> (ts, payload)
_HEALTH = {
    "yahoo_history": {"ok": None, "last_ts": 0, "errors": 0, "note": "Idle"},
    "angel_options": {"ok": None, "last_ts": 0, "errors": 0, "note": "Shared with Options Lab"},
    "bse_filings":   {"ok": None, "last_ts": 0, "errors": 0, "note": "Shared with News Radar"},
    "news_rss":      {"ok": None, "last_ts": 0, "errors": 0, "note": "Shared with News Radar"},
}


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init_ai_db():
    global _DB_READY
    if _DB_READY:
        return
    with _LOCK:
        if _DB_READY:
            return
        c = _conn()
        try:
            c.execute("""CREATE TABLE IF NOT EXISTS shadow_signals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts INTEGER, day TEXT, time_ist TEXT, index_name TEXT,
                direction TEXT, strike REAL, entry_price REAL,
                reject_reason TEXT, score REAL, evaluated INTEGER DEFAULT 0,
                outcome_price REAL, simulated_pnl REAL
            )""")
            c.execute("""CREATE TABLE IF NOT EXISTS champion_state (
                k TEXT PRIMARY KEY, v TEXT
            )""")
            c.execute("INSERT OR IGNORE INTO champion_state(k,v) VALUES ('champion_id', '\"ema_cross\"')")
            c.execute("INSERT OR IGNORE INTO champion_state(k,v) VALUES ('objective', '\"risk_adjusted\"')")
            c.commit()
            _DB_READY = True
        finally:
            c.close()


def log_shadow_rejection(index_name: str, direction: str, strike: float, entry_price: float, reject_reason: str, score: float):
    """Record a rejected live signal at ₹0 capital for Shadow Mode learning."""
    init_ai_db()
    now = datetime.now(IST)
    with _LOCK:
        c = _conn()
        try:
            c.execute(
                """INSERT INTO shadow_signals (ts, day, time_ist, index_name, direction, strike, entry_price, reject_reason, score)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (int(time.time()), now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"),
                 index_name, direction, float(strike or 0), float(entry_price or 0), str(reject_reason)[:140], float(score or 0)),
            )
            c.commit()
        finally:
            c.close()


def _get_state(key: str, default):
    init_ai_db()
    with _LOCK:
        c = _conn()
        try:
            r = c.execute("SELECT v FROM champion_state WHERE k=?", (key,)).fetchone()
            return json.loads(r["v"]) if r else default
        finally:
            c.close()


def _set_state(key: str, val):
    init_ai_db()
    with _LOCK:
        c = _conn()
        try:
            c.execute("INSERT OR REPLACE INTO champion_state(k,v) VALUES (?,?)", (key, json.dumps(val)))
            c.commit()
        finally:
            c.close()


def fetch_historical_candles(symbol: str = "^NSEI", range_str: str = "2y", interval: str = "1d", force: bool = False) -> list:
    """Fetch real OHLCV candles from Yahoo Finance with retry + exponential backoff + TTL cache."""
    key = (symbol, range_str, interval)
    now = int(time.time())
    with _LOCK:
        if not force and key in _CANDLE_CACHE and (now - _CANDLE_CACHE[key][0] < 600):
            return _CANDLE_CACHE[key][1]

    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?interval={interval}&range={range_str}"
    last_err = ""
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                j = json.loads(resp.read().decode("utf-8", errors="ignore"))
            res = (j.get("chart", {}).get("result") or [None])[0]
            if not res:
                raise RuntimeError("Empty chart result")
            ts_list = res.get("timestamp") or []
            q = (res.get("indicators", {}).get("quote") or [{}])[0]
            opens, highs, lows, closes, vols = q.get("open") or [], q.get("high") or [], q.get("low") or [], q.get("close") or [], q.get("volume") or []
            candles = []
            for ts, o, h, l, c, v in zip(ts_list, opens, highs, lows, closes, vols):
                if c is None or o is None or h is None or l is None:
                    continue
                dt = datetime.fromtimestamp(ts, IST).strftime("%Y-%m-%d" if interval == "1d" else "%Y-%m-%d %H:%M")
                candles.append({"t": dt, "o": round(float(o), 2), "h": round(float(h), 2), "l": round(float(l), 2), "c": round(float(c), 2), "v": float(v or 1.0)})
            with _LOCK:
                _CANDLE_CACHE[key] = (now, candles)
                _HEALTH["yahoo_history"] = {"ok": True, "last_ts": now, "errors": 0, "note": f"{len(candles)} bars ({symbol} {range_str})"}
            return candles
        except Exception as e:
            last_err = str(e)
            time.sleep(0.5 * (2 ** attempt))

    with _LOCK:
        _HEALTH["yahoo_history"]["ok"] = False
        _HEALTH["yahoo_history"]["errors"] += 1
        _HEALTH["yahoo_history"]["note"] = f"Fetch error: {last_err[:80]}"
        cached = _CANDLE_CACHE.get(key)
        return cached[1] if cached else []


def get_health_status() -> dict:
    """Return real-time observability status across all data feeds."""
    init_ai_db()
    now = int(time.time())
    try:
        from options_lab import service as OPT_S
        nifty_live = OPT_S._CACHE.get("NIFTY")
        _HEALTH["angel_options"] = {
            "ok": bool(nifty_live and nifty_live.get("status") == "ok"),
            "last_ts": int((nifty_live or {}).get("ts") or 0),
            "errors": 0 if nifty_live else 1,
            "note": f"Spot {nifty_live.get('spot')} ({nifty_live.get('source')})" if nifty_live else "Awaiting first fetch",
        }
    except Exception:
        pass
    try:
        from options_lab import news_radar as NR
        nr = NR._CACHE.get("data") or {}
        _HEALTH["bse_filings"] = {
            "ok": bool(nr.get("bse_live_ok")),
            "last_ts": int(NR._CACHE.get("ts") or 0),
            "errors": 0,
            "note": "BSE Live Filings Connected" if nr.get("bse_live_ok") else "After-hours / Quiet (RSS active)",
        }
        _HEALTH["news_rss"] = {
            "ok": bool(NR._CACHE.get("ts")),
            "last_ts": int(NR._CACHE.get("ts") or 0),
            "errors": 0,
            "note": f"{nr.get('count', 0)} high-impact alerts cached",
        }
    except Exception:
        pass

    return {
        "status": "ok",
        "ts_ist": datetime.now(IST).strftime("%H:%M:%S IST"),
        "feeds": {
            k: {**v, "age_secs": (now - v["last_ts"]) if v.get("last_ts") else None}
            for k, v in _HEALTH.items()
        },
    }


def _list_shadow_signals(limit: int = 20) -> list:
    init_ai_db()
    with _LOCK:
        c = _conn()
        try:
            rows = c.execute("SELECT * FROM shadow_signals ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            c.close()


def get_ai_overview(symbol: str = "^NSEI", range_str: str = "2y", force: bool = False) -> dict:
    """Run all 20 Parallel Classroom strategies on shared features + Champion/Challenger Gate +
    Mistake Taxonomy + Counterfactuals + Reward Hacking Demo + Deflated Sharpe + Monte Carlo."""
    init_ai_db()
    objective = _get_state("objective", "risk_adjusted")
    champ_id = _get_state("champion_id", "ema_cross")
    key = (symbol, range_str, objective, champ_id)
    now = int(time.time())
    cached_res = None
    with _LOCK:
        if not force and key in _LAB_CACHE and (now - _LAB_CACHE[key][0] < 300):
            cached_res = dict(_LAB_CACHE[key][1])
    if cached_res is not None:
        cached_res["health"] = get_health_status()
        cached_res["shadow_signals"] = _list_shadow_signals(20)
        return cached_res

    candles = fetch_historical_candles(symbol=symbol, range_str=range_str, interval="1d", force=force)
    if len(candles) < 35:
        return {"status": "error", "error": f"Insufficient historical candles for {symbol} ({len(candles)} bars).", "health": get_health_status()}

    feats = S20.compute_shared_features(candles)
    meta_map = {sid: (name, stype, desc) for sid, name, stype, desc in S20.STRATEGY_CATALOG}

    leaderboard = []
    full_results = {}
    for sid, name, stype, desc in S20.STRATEGY_CATALOG:
        r = S20.run_strategy_on_features(sid, feats, reward_mode="risk_adjusted")
        dsr = AE.deflated_sharpe_ratio(r["sharpe"], n_trials=20, n_obs=max(r["trade_count"], 5))
        r_row = {
            "id": sid, "name": name, "type": stype, "desc": desc,
            "is_champion": sid == champ_id,
            "total_return_pct": r["total_return_pct"],
            "net_pnl": r["net_pnl"],
            "sharpe": r["sharpe"],
            "deflated_sharpe_prob": dsr,
            "max_drawdown_pct": r["max_drawdown_pct"],
            "win_rate_pct": r["win_rate_pct"],
            "profit_factor": r["profit_factor"],
            "trade_count": r["trade_count"],
            "avg_holding_bars": r["avg_holding_bars"],
            "fees_paid": r["fees_paid"],
            "high_conv_wr": r["high_conv_wr"],
            "regime_returns": r["regime_returns"],
        }
        leaderboard.append(r_row)
        full_results[sid] = r

    # Rank according to selected objective
    if objective == "low_drawdown":
        leaderboard.sort(key=lambda x: (x["sharpe"] - 0.15 * x["max_drawdown_pct"]), reverse=True)
    else:
        leaderboard.sort(key=lambda x: (x["sharpe"], x["total_return_pct"]), reverse=True)

    champ_row = next((x for x in leaderboard if x["id"] == champ_id), leaderboard[0])
    top_challenger = next((x for x in leaderboard if x["id"] != champ_row["id"] and x["type"] != "Baseline"), leaderboard[0])

    # Mistake Taxonomy, Drift & Counterfactuals on Champion (or Top Challenger if Champion has <3 trades)
    focus_sid = champ_row["id"] if full_results[champ_row["id"]]["trade_count"] >= 3 else top_challenger["id"]
    focus_trades = full_results[focus_sid]["trades"]
    mistakes = AE.tag_mistakes(focus_trades, feats)
    drift = AE.detect_concept_drift(focus_trades)
    promo_gate = AE.evaluate_promotion_gate(top_challenger, champ_row, shadow_days=5, drift_detected=drift["drift_detected"])
    mc_stress = AE.monte_carlo_stress([t["pnl_pct"] for t in focus_trades], n_sims=400)

    # Counterfactual on the most recent losing trade (or latest trade)
    sample_tr = next((t for t in reversed(focus_trades) if t["pnl"] < 0), focus_trades[-1] if focus_trades else None)
    counterfactual = {
        "trade": sample_tr,
        "variants": AE.compute_counterfactuals(sample_tr, feats) if sample_tr else [],
    }

    # RL Reward Hacking Demo: Compare Raw PnL DDQN vs Risk-Adjusted DDQN
    rl_raw = S20.run_strategy_on_features("rl_ddqn", feats, reward_mode="raw_pnl")
    rl_risk = full_results["rl_ddqn"]
    reward_demo = {
        "raw_pnl_agent": {
            "trades": rl_raw["trade_count"], "return_pct": rl_raw["total_return_pct"],
            "max_dd_pct": rl_raw["max_drawdown_pct"], "sharpe": rl_raw["sharpe"], "fees": rl_raw["fees_paid"],
        },
        "risk_adjusted_agent": {
            "trades": rl_risk["trade_count"], "return_pct": rl_risk["total_return_pct"],
            "max_dd_pct": rl_risk["max_drawdown_pct"], "sharpe": rl_risk["sharpe"], "fees": rl_risk["fees_paid"],
        },
    }

    payload = {
        "status": "ok",
        "updated_ist": datetime.now(IST).strftime("%H:%M:%S IST"),
        "symbol": symbol,
        "range": range_str,
        "bars": len(candles),
        "current_regime": feats[-1]["regime"],
        "objective": objective,
        "champion": champ_row,
        "top_challenger": top_challenger,
        "promotion_gate": promo_gate,
        "drift": drift,
        "monte_carlo": mc_stress,
        "leaderboard": leaderboard,
        "mistakes": mistakes,
        "counterfactual": counterfactual,
        "reward_hacking_demo": reward_demo,
        "shadow_signals": _list_shadow_signals(20),
        "health": get_health_status(),
    }
    with _LOCK:
        _LAB_CACHE[key] = (now, payload)
    return payload


def get_replay_stream(symbol: str = "^NSEI", range_str: str = "1y", strategy_id: str = "ema_cross") -> dict:
    """Return strict-causality step-by-step replay frames for the interactive 1x/10x/100x/Instant player."""
    candles = fetch_historical_candles(symbol=symbol, range_str=range_str, interval="1d")
    if len(candles) < 30:
        return {"status": "error", "error": "Insufficient candles for replay."}
    feats = S20.compute_shared_features(candles)
    res = S20.run_strategy_on_features(strategy_id, feats)
    tr_by_bar = {}
    for t in res["trades"]:
        tr_by_bar.setdefault(t["entry_i"], []).append({"event": "ENTRY", **t})
        tr_by_bar.setdefault(t["exit_i"], []).append({"event": "EXIT", **t})

    frames = []
    for i, f in enumerate(feats):
        frames.append({
            "i": i, "t": f["t"], "o": f["o"], "h": f["h"], "l": f["l"], "c": f["c"],
            "ema9": round(f["ema9"], 1), "ema21": round(f["ema21"], 1), "rsi": round(f["rsi"], 1),
            "regime": f["regime"], "events": tr_by_bar.get(i, []),
        })
    return {
        "status": "ok", "symbol": symbol, "strategy": strategy_id,
        "summary": {k: res[k] for k in ("total_return_pct", "sharpe", "win_rate_pct", "max_drawdown_pct", "trade_count")},
        "frames": frames,
    }


def handle_ai_post(path: str, body: dict) -> dict:
    if path == "/api/ai/config":
        obj = (body.get("objective") or "").strip()
        if obj in ("risk_adjusted", "low_drawdown"):
            _set_state("objective", obj)
        cid = (body.get("champion_id") or "").strip()
        valid_ids = {x[0] for x in S20.STRATEGY_CATALOG}
        if cid in valid_ids:
            _set_state("champion_id", cid)
        with _LOCK:
            _LAB_CACHE.clear()
        return {"ok": True, "objective": _get_state("objective", "risk_adjusted"), "champion_id": _get_state("champion_id", "ema_cross")}
    return {"ok": False, "error": "Unknown AI Lab endpoint"}
