"""Paper Trading Engine (₹5L dummy fund, Bid-Ask fills, exact Angel One charges, Auto-Buy, Trailing SL, Journal)."""
import csv
import io
import json
import time
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

from options_lab.charges import calc_charges, lot_size
from options_lab.storage import _LOCK, _conn, get_settings, init_db

IST = ZoneInfo("Asia/Kolkata")


def _today_str() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d")


def _now_time_str() -> str:
    return datetime.now(IST).strftime("%H:%M:%S")


def send_telegram(text: str):
    st = get_settings()
    tok = (st.get("telegram_bot_token") or "").strip()
    cid = (st.get("telegram_chat_id") or "").strip()
    if not tok or not cid:
        return False
    try:
        url = f"https://api.telegram.org/bot{tok}/sendMessage"
        payload = json.dumps({"chat_id": cid, "text": text}).encode("utf-8")
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=8):
            return True
    except Exception:
        return False


def get_account_summary() -> dict:
    init_db()
    st = get_settings()
    today = _today_str()
    with _LOCK:
        c = _conn()
        try:
            closed_all = c.execute("SELECT net_pnl, gross_pnl, total_charges FROM paper_trades WHERE status='CLOSED'").fetchall()
            realized_net = round(sum(float(r["net_pnl"] or 0) for r in closed_all), 2)
            total_charges = round(sum(float(r["total_charges"] or 0) for r in closed_all), 2)
            open_all = c.execute("SELECT entry_price, qty FROM paper_trades WHERE status='OPEN'").fetchall()
            used_margin = round(sum(float(r["entry_price"] or 0) * int(r["qty"] or 0) for r in open_all), 2)

            today_rows = c.execute("SELECT status, net_pnl, exit_ts, exit_reason FROM paper_trades WHERE day=?", (today,)).fetchall()
            trades_today = len(today_rows)
            today_net = round(sum(float(r["net_pnl"] or 0) for r in today_rows if r["status"] == "CLOSED"), 2)

            last_sl = c.execute(
                "SELECT MAX(exit_ts) as ts FROM paper_trades WHERE day=? AND status='CLOSED' AND exit_reason='SL_HIT'",
                (today,),
            ).fetchone()
            cooldown_until = 0
            if last_sl and last_sl["ts"]:
                cooldown_until = int(last_sl["ts"]) + int(st.get("cooldown_mins", 12)) * 60
            cooldown_left = max(0, cooldown_until - int(time.time()))

            kill_switch = today_net <= -abs(float(st.get("max_daily_loss", 10000.0)))
            limit_reached = trades_today >= int(st.get("max_trades_per_day", 4))
        finally:
            c.close()

    starting = float(st.get("starting_capital", 500000.0))
    return {
        "starting_capital": starting,
        "used_margin": used_margin,
        "available_capital": round(max(0.0, starting + realized_net - used_margin), 2),
        "realized_net_pnl": realized_net,
        "total_charges_paid": total_charges,
        "today_net_pnl": today_net,
        "trades_today": trades_today,
        "max_trades_per_day": int(st.get("max_trades_per_day", 4)),
        "max_daily_loss": float(st.get("max_daily_loss", 10000.0)),
        "kill_switch_active": kill_switch,
        "limit_reached": limit_reached,
        "cooldown_secs_left": cooldown_left,
        "auto_buy": bool(st.get("auto_buy", False)),
    }


def open_paper_trade(
    index_name: str,
    strike_info: dict,
    lots: int = 1,
    source: str = "MANUAL",
    entry_score: float = 0.0,
    entry_reason: str = "",
    snapshot_meta: dict = None,
) -> dict:
    init_db()
    st = get_settings()
    acct = get_account_summary()
    if acct["kill_switch_active"]:
        return {"ok": False, "error": "Daily Kill-Switch active (max daily paper loss reached)."}
    if source == "AUTO" and acct["limit_reached"]:
        return {"ok": False, "error": f"Daily trade limit reached ({acct['trades_today']}/{acct['max_trades_per_day']})."}
    if source == "AUTO" and acct["cooldown_secs_left"] > 0:
        return {"ok": False, "error": f"Cooldown active ({acct['cooldown_secs_left']}s left after SL hit)."}

    idx = index_name.upper()
    qty = int(lots) * lot_size(idx)
    ask = float(strike_info.get("ask") or 0.0)
    ltp = float(strike_info.get("ltp") or 0.0)
    entry_price = ask if ask > 0 else ltp
    fill_type = "ASK" if ask > 0 else "LTP"
    if entry_price <= 0:
        return {"ok": False, "error": "Invalid option price (cannot fill at 0)."}

    required_cap = entry_price * qty
    if required_cap > acct["available_capital"]:
        return {"ok": False, "error": f"Insufficient dummy fund: need ₹{required_cap:,.0f}, have ₹{acct['available_capital']:,.0f}."}

    sl_pct = float(st.get("sl_pct", 12.0))
    t1_pct = float(st.get("target1_pct", 15.0))
    t2_pct = float(st.get("target2_pct", 25.0))
    sl_price = round(entry_price * (1.0 - sl_pct / 100.0), 2)
    t1_price = round(entry_price * (1.0 + t1_pct / 100.0), 2)
    t2_price = round(entry_price * (1.0 + t2_pct / 100.0), 2)

    today = _today_str()
    ts = int(time.time())
    tstr = _now_time_str()

    with _LOCK:
        c = _conn()
        try:
            cur = c.execute(
                """INSERT INTO paper_trades
                (day, index_name, symbol, token, exchange, opt_type, strike, expiry, lots, qty,
                 entry_ts, entry_time, entry_price, entry_fill_type, sl_price, initial_sl,
                 target1_price, target2_price, source, status, entry_score, entry_reason, entry_snapshot_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?)""",
                (
                    today, idx, strike_info["symbol"], str(strike_info.get("token") or ""),
                    strike_info.get("exchange") or ("NFO" if idx == "NIFTY" else "BFO"),
                    strike_info["opt_type"], float(strike_info["strike"]), strike_info.get("expiry") or "",
                    int(lots), qty, ts, tstr, round(entry_price, 2), fill_type,
                    sl_price, sl_price, t1_price, t2_price, source,
                    float(entry_score or 0.0), entry_reason, json.dumps(snapshot_meta or {}),
                ),
            )
            c.commit()
            trade_id = cur.lastrowid
        finally:
            c.close()

    send_telegram(
        f"[Market Lab PAPER {source}] BUY {strike_info['symbol']} ({qty} qty) @ ₹{entry_price:.2f} ({fill_type})\n"
        f"SL: ₹{sl_price:.2f} | T1: ₹{t1_price:.2f} | T2: ₹{t2_price:.2f} | Score: {entry_score:.0f}/100"
    )
    return {"ok": True, "trade_id": trade_id, "entry_price": round(entry_price, 2), "fill_type": fill_type, "qty": qty}


def close_paper_trade(trade_id: int, exit_price: float, reason: str = "MANUAL") -> dict:
    init_db()
    st = get_settings()
    with _LOCK:
        c = _conn()
        try:
            row = c.execute("SELECT * FROM paper_trades WHERE id=? AND status='OPEN'", (int(trade_id),)).fetchone()
            if not row:
                return {"ok": False, "error": "Open trade not found."}
            ch = calc_charges(
                row["index_name"], float(row["entry_price"]), float(exit_price),
                int(row["qty"]), float(st.get("brokerage_per_order", 20.0)),
            )
            c.execute(
                """UPDATE paper_trades SET
                   exit_ts=?, exit_time=?, exit_price=?, exit_reason=?,
                   gross_pnl=?, total_charges=?, net_pnl=?, charges_json=?, status='CLOSED'
                   WHERE id=?""",
                (
                    int(time.time()), _now_time_str(), round(float(exit_price), 2), reason,
                    ch["gross_pnl"], ch["total_charges"], ch["net_pnl"], json.dumps(ch), int(trade_id),
                ),
            )
            c.commit()
            sym = row["symbol"]
        finally:
            c.close()

    send_telegram(
        f"[Market Lab PAPER EXIT] {sym} @ ₹{exit_price:.2f} ({reason})\n"
        f"Gross: ₹{ch['gross_pnl']:+,.2f} | Charges: ₹{ch['total_charges']:.2f} | Net: ₹{ch['net_pnl']:+,.2f}"
    )
    return {"ok": True, "trade_id": trade_id, "charges": ch}


def manage_open_trades(index_name: str, chain_data: dict):
    """Evaluate SL, Auto Break-Even shift, Trailing SL, Target 2, and 15:20 Auto Square-off."""
    init_db()
    st = get_settings()
    now = datetime.now(IST)
    hm = now.hour * 100 + now.minute
    force_sqoff = hm >= 1520
    be_pct = float(st.get("trailing_be_pct", 10.0))

    # Build quick lookup by token
    quote_map = {}
    for r in chain_data.get("chain") or []:
        for side in ("ce", "pe"):
            item = r.get(side) or {}
            if item.get("token"):
                quote_map[str(item["token"])] = item

    with _LOCK:
        c = _conn()
        try:
            opens = c.execute("SELECT * FROM paper_trades WHERE status='OPEN' AND index_name=?", (index_name.upper(),)).fetchall()
        finally:
            c.close()

    for t in opens:
        tok = str(t["token"] or "")
        q = quote_map.get(tok)
        if not q and tok:
            # Fallback: fetch live quote even if strike moved outside ATM±10 or is on another expiry!
            try:
                from options_lab import angel_options as AO
                q = AO.fetch_single_quote(t["exchange"], tok)
            except Exception:
                q = None
        if not q:
            continue
        bid = float(q.get("bid") or 0.0)
        ltp = float(q.get("ltp") or 0.0)
        exit_px = bid if bid > 0 else ltp
        if exit_px <= 0:
            continue

        entry = float(t["entry_price"])
        sl = float(t["sl_price"])
        t2 = float(t["target2_price"])
        be_shifted = int(t["be_shifted"] or 0)

        if force_sqoff:
            close_paper_trade(t["id"], exit_px, "EOD_AUTO_SQOFF")
            continue
        if exit_px <= sl:
            close_paper_trade(t["id"], exit_px, "SL_HIT" if not be_shifted else "TRAIL_SL_HIT")
            continue
        if exit_px >= t2:
            close_paper_trade(t["id"], exit_px, "TARGET2_HIT")
            continue

        # Shift SL to Break-Even + Charges once +be_pct hit
        gain_pct = ((exit_px - entry) / entry) * 100.0 if entry > 0 else 0.0
        est_ch = calc_charges(t["index_name"], entry, exit_px, int(t["qty"]), float(st.get("brokerage_per_order", 20.0)))
        be_price = round(entry + est_ch["breakeven_points"] + 0.5, 2)
        if not be_shifted and gain_pct >= be_pct and be_price > sl:
            with _LOCK:
                c = _conn()
                try:
                    c.execute("UPDATE paper_trades SET sl_price=?, be_shifted=1 WHERE id=?", (be_price, t["id"]))
                    c.commit()
                finally:
                    c.close()
        elif be_shifted:
            trail_sl = round(exit_px * (1.0 - float(st.get("sl_pct", 12.0)) / 200.0), 2)
            if trail_sl > sl:
                with _LOCK:
                    c = _conn()
                    try:
                        c.execute("UPDATE paper_trades SET sl_price=? WHERE id=?", (trail_sl, t["id"]))
                        c.commit()
                    finally:
                        c.close()


def list_trades(limit: int = 100) -> list:
    init_db()
    with _LOCK:
        c = _conn()
        try:
            rows = c.execute("SELECT * FROM paper_trades ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["charges"] = json.loads(d.pop("charges_json") or "{}")
                except Exception:
                    d["charges"] = {}
                d.pop("entry_snapshot_json", None)
                out.append(d)
            return out
        finally:
            c.close()


def compute_backtest_stats() -> dict:
    """100% honest stats computed strictly from recorded closed paper trades & snapshots."""
    init_db()
    with _LOCK:
        c = _conn()
        try:
            closed = c.execute("SELECT day, entry_time, net_pnl, gross_pnl, total_charges, exit_reason, opt_type, entry_score FROM paper_trades WHERE status='CLOSED' ORDER BY id ASC").fetchall()
            snap_cnt = c.execute("SELECT COUNT(*) as n FROM snapshots").fetchone()["n"]
        finally:
            c.close()

    n = len(closed)
    if n == 0:
        return {
            "sample_size": 0,
            "snapshots_logged": snap_cnt,
            "status": "COLLECTING_DATA",
            "message": "No closed paper trades yet. Live 1-min SQLite logger is ready to build verified history.",
        }

    pnls = [float(r["net_pnl"] or 0.0) for r in closed]
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p <= 0]
    win_rate = round((len(wins) / n) * 100.0, 2)
    sum_w = sum(wins)
    sum_l = abs(sum(losses))
    pf = round(sum_w / sum_l, 2) if sum_l > 0 else (99.9 if sum_w > 0 else 0.0)
    expectancy = round(sum(pnls) / n, 2)

    eq = 0.0
    peak = 0.0
    max_dd = 0.0
    for p in pnls:
        eq += p
        if eq > peak:
            peak = eq
        dd = peak - eq
        if dd > max_dd:
            max_dd = dd

    # Best/Worst hour window
    by_hr = {}
    for r in closed:
        hr = (r["entry_time"] or "09:00")[:2] + ":00"
        by_hr.setdefault(hr, []).append(float(r["net_pnl"] or 0.0))
    hr_summary = [{"hour": h, "trades": len(v), "net_pnl": round(sum(v), 2)} for h, v in sorted(by_hr.items())]

    # Time-slot analytics (Morning 09:15-11:30, Midday 11:30-13:15, Closing 13:15-15:30)
    slots = {"09:15–11:30 Morning": [], "11:30–13:15 Midday": [], "13:15–15:30 Closing": []}
    ce_pnls, pe_pnls = [], []
    disciplined = 0
    for r in closed:
        t = (r["entry_time"] or "09:30")[:5]
        p_val = float(r["net_pnl"] or 0.0)
        if t < "11:30":
            slots["09:15–11:30 Morning"].append(p_val)
        elif t < "13:15":
            slots["11:30–13:15 Midday"].append(p_val)
        else:
            slots["13:15–15:30 Closing"].append(p_val)
        if (r["opt_type"] or "").upper() == "CE":
            ce_pnls.append(p_val)
        else:
            pe_pnls.append(p_val)
        if float(r["entry_score"] or 0.0) >= 75.0:
            disciplined += 1

    slot_summary = [
        {
            "slot": k,
            "trades": len(v),
            "win_rate": round(sum(1 for x in v if x > 0) / len(v) * 100.0, 1) if v else 0.0,
            "net_pnl": round(sum(v), 2),
        }
        for k, v in slots.items()
    ]
    ce_wr = round(sum(1 for x in ce_pnls if x > 0) / len(ce_pnls) * 100.0, 1) if ce_pnls else 0.0
    pe_wr = round(sum(1 for x in pe_pnls if x > 0) / len(pe_pnls) * 100.0, 1) if pe_pnls else 0.0

    return {
        "sample_size": n,
        "snapshots_logged": snap_cnt,
        "status": "READY",
        "win_rate_pct": win_rate,
        "profit_factor": pf,
        "total_net_pnl": round(sum(pnls), 2),
        "total_charges": round(sum(float(r["total_charges"] or 0.0) for r in closed), 2),
        "expectancy_per_trade": expectancy,
        "max_drawdown": round(max_dd, 2),
        "by_hour": hr_summary,
        "by_slot": slot_summary,
        "ce_stats": {"trades": len(ce_pnls), "win_rate": ce_wr, "net_pnl": round(sum(ce_pnls), 2)},
        "pe_stats": {"trades": len(pe_pnls), "win_rate": pe_wr, "net_pnl": round(sum(pe_pnls), 2)},
        "discipline_pct": round((disciplined / n) * 100.0, 1),
    }


def export_trades_csv() -> str:
    init_db()
    with _LOCK:
        c = _conn()
        try:
            rows = c.execute("SELECT * FROM paper_trades ORDER BY id DESC").fetchall()
        finally:
            c.close()
    buf = io.StringIO()
    cols = [
        "id", "day", "index_name", "symbol", "opt_type", "strike", "expiry", "lots", "qty",
        "entry_time", "entry_price", "entry_fill_type", "sl_price", "target1_price", "target2_price",
        "exit_time", "exit_price", "exit_reason", "gross_pnl", "total_charges", "net_pnl",
        "source", "status", "entry_score", "entry_reason",
    ]
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    for r in rows:
        w.writerow({k: r[k] for k in cols})
    return buf.getvalue()
