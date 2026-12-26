"""Senior Quantitative Options Analyst Engine (v3):
1. Delta-Adjusted Premium Trap Detector (Spot moves >= 60 NIFTY / 200 SENSEX pts, but option premium lags Delta expectation -> IV Crush / Seller Trap).
2. Live ATM Straddle Decay Tracker (Sellers Control / Chop Shield vs Volatility Expansion).
3. 15-Min Rolling OI Velocity (Fresh Intraday Smart Money Flow).
4. Time-of-Day & Expiry Day Guardrails (Lunch Chop + Expiry Gamma Spike).
5. Senior Analyst Strike-by-Strike Buy Conviction % (0-100%) across 5 quantitative factors.
"""
import time
from collections import deque
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

# In-memory rolling 20-minute tick history per index for 15-min OI velocity & premium efficiency
# Each entry: {"ts": int, "spot": float, "straddle": float, "strikes": {strike: {"ce_ltp": f, "pe_ltp": f, "ce_oi": i, "pe_oi": i}}}
_HISTORY = {"NIFTY": deque(maxlen=120), "SENSEX": deque(maxlen=120)}
_STRADDLE_SESSION = {"NIFTY": {"day": "", "sum": 0.0, "cnt": 0, "open": 0.0, "high": 0.0, "low": 0.0},
                     "SENSEX": {"day": "", "sum": 0.0, "cnt": 0, "open": 0.0, "high": 0.0, "low": 0.0}}


def _is_expiry_today(expiry_str: str) -> bool:
    if not expiry_str:
        return False
    today_dmy = datetime.now(IST).strftime("%d%b%Y").upper()
    return today_dmy in str(expiry_str).upper().replace("-", "").replace(" ", "")


def compute_guardrails(expiry_str: str, base_threshold: float = 75.0) -> dict:
    now = datetime.now(IST)
    hhmm = now.hour * 100 + now.minute
    is_exp = _is_expiry_today(expiry_str)
    lunch_chop = 1130 <= hhmm <= 1315
    expiry_gamma = is_exp and hhmm >= 1330

    eff_threshold = float(base_threshold)
    warnings = []
    mode = "NORMAL"

    if lunch_chop:
        eff_threshold = max(eff_threshold, 80.0)
        mode = "LUNCH_CHOP"
        warnings.append("11:30–13:15 Lunch Chop Window: Auto-Buy threshold raised to 80+ to avoid low-volume theta bleed.")
    if expiry_gamma:
        eff_threshold = max(eff_threshold, 82.0)
        mode = "EXPIRY_GAMMA"
        warnings.append("Expiry Day Post-1:30 PM Gamma Zone: Avoid deep OTM lottery strikes; use tight SL & 1-lot cap.")

    return {
        "mode": mode,
        "is_expiry_day": is_exp,
        "lunch_chop": lunch_chop,
        "expiry_gamma": expiry_gamma,
        "effective_threshold": eff_threshold,
        "warnings": warnings,
    }


def _record_and_get_baseline(idx: str, spot: float, atm: float, chain: list, is_live: bool = True) -> tuple:
    now_ts = int(time.time())
    day_str = datetime.now(IST).strftime("%Y-%m-%d")
    snap_strikes = {}
    atm_straddle = 0.0

    for r in chain or []:
        st = float(r.get("strike") or 0)
        ce = r.get("ce") or {}
        pe = r.get("pe") or {}
        ce_ltp = float(ce.get("ltp") or 0)
        pe_ltp = float(pe.get("ltp") or 0)
        snap_strikes[st] = {
            "ce_ltp": ce_ltp,
            "pe_ltp": pe_ltp,
            "ce_oi": int(ce.get("oi") or 0),
            "pe_oi": int(pe.get("oi") or 0),
        }
        if abs(st - atm) < 1e-6:
            atm_straddle = round(ce_ltp + pe_ltp, 2)

    hist = _HISTORY[idx]
    if is_live and (not hist or (now_ts - hist[-1]["ts"] >= 12)):
        hist.append({"ts": now_ts, "spot": spot, "straddle": atm_straddle, "strikes": snap_strikes})

    # Track session straddle avg / high / low ONLY during live market (or single init)
    ss = _STRADDLE_SESSION[idx]
    if ss["day"] != day_str and atm_straddle > 0:
        ss.update({"day": day_str, "sum": atm_straddle, "cnt": 1, "open": atm_straddle, "high": atm_straddle, "low": atm_straddle})
    elif is_live and atm_straddle > 0:
        ss["sum"] += atm_straddle
        ss["cnt"] += 1
        ss["high"] = max(ss["high"], atm_straddle)
        ss["low"] = min(ss["low"], atm_straddle)

    # Pick ~15-min ago snapshot (or oldest available if >= 60s old)
    ref_snap = None
    target_ts = now_ts - 900
    for item in hist:
        if item["ts"] <= target_ts:
            ref_snap = item
        else:
            break
    if ref_snap is None and len(hist) >= 2 and (now_ts - hist[0]["ts"] >= 60):
        ref_snap = hist[0]

    return atm_straddle, dict(ss), ref_snap


def _compute_straddle_tracker(atm: float, atm_straddle: float, ss: dict) -> dict:
    if atm_straddle <= 0 or ss.get("cnt", 0) == 0:
        return {
            "atm_strike": atm,
            "price": atm_straddle,
            "avg_price": 0.0,
            "change_vs_avg_pct": 0.0,
            "regime": "INSUFFICIENT_DATA",
            "label": "Straddle Tracking Initializing",
            "note": "Collecting intraday ATM CE+PE straddle baseline.",
        }
    avg_p = ss["sum"] / max(ss["cnt"], 1)
    chg_pct = ((atm_straddle - avg_p) / avg_p * 100.0) if avg_p > 0 else 0.0
    if chg_pct <= -3.5:
        regime = "SELLERS_CONTROL"
        label = "SELLERS CONTROL · THETA DECAY"
        note = f"ATM Straddle ₹{atm_straddle:.1f} is {chg_pct:.1f}% below intraday avg (₹{avg_p:.1f}) — premiums melting, avoid option buying."
    elif chg_pct >= 3.0:
        regime = "VOLATILITY_EXPANSION"
        label = "VOLATILITY EXPANSION · BUYERS ACTIVE"
        note = f"ATM Straddle ₹{atm_straddle:.1f} is +{chg_pct:.1f}% above intraday avg (₹{avg_p:.1f}) — momentum & IV expanding, favorable for buyers."
    else:
        regime = "BALANCED"
        label = "BALANCED STRADDLE"
        note = f"ATM Straddle ₹{atm_straddle:.1f} near intraday avg ₹{avg_p:.1f} ({chg_pct:+.1f}%)."
    return {
        "atm_strike": atm,
        "price": round(atm_straddle, 2),
        "avg_price": round(avg_p, 2),
        "open": round(ss.get("open", 0.0), 2),
        "high": round(ss.get("high", 0.0), 2),
        "low": round(ss.get("low", 0.0), 2),
        "change_vs_avg_pct": round(chg_pct, 2),
        "regime": regime,
        "label": label,
        "note": note,
    }


def _detect_premium_trap(idx: str, data: dict, ref_snap: dict) -> dict:
    """Detect when Spot moves strongly (+/- 60+ NIFTY or 200+ SENSEX pts) but the directional option premium fails to expand as Delta predicts."""
    spot = float(data.get("spot") or 0)
    spot_day_chg = float(data.get("spot_chg") if data.get("spot_chg") is not None else (data.get("spot_change") or 0))
    spot_day_pct = float(data.get("spot_chg_pct") if data.get("spot_chg_pct") is not None else (data.get("spot_pct") or 0))
    atm = float(data.get("atm") or 0)
    chain = data.get("chain") or []

    min_pts = 60.0 if idx == "NIFTY" else 200.0
    window_label = "Day Move"
    spot_delta = spot_day_chg
    use_ref = False

    # Prefer 15-min intraday move if strong enough (catches live intraday traps immediately)
    if ref_snap and ref_snap.get("spot", 0) > 0:
        intra_delta = spot - float(ref_snap["spot"])
        if abs(intra_delta) >= (min_pts * 0.6):
            spot_delta = intra_delta
            window_label = "15m Intraday"
            use_ref = True

    side = "PE" if spot_delta < 0 else "CE"
    base_res = {
        "trap_active": False,
        "surge_active": False,
        "side": side,
        "window": window_label,
        "spot_move_pts": round(spot_delta, 1),
        "expected_pts": 0.0,
        "actual_pts": 0.0,
        "efficiency_pct": 100.0,
        "headline": "Normal Premium Response",
        "message": "Option premiums are tracking spot Delta normally.",
        "advice": "",
    }

    if abs(spot_delta) < min_pts and abs(spot_day_pct) < 0.28:
        return base_res

    # Find ATM strike row
    atm_row = None
    for r in chain:
        if abs(float(r.get("strike") or 0) - atm) < 1e-6:
            atm_row = r
            break
    if not atm_row:
        return base_res

    opt = atm_row.get("pe" if side == "PE" else "ce") or {}
    ltp = float(opt.get("ltp") or 0)
    delta = abs(float(opt.get("delta") or 0.5))
    if delta < 0.25:
        delta = 0.5
    gamma = float(opt.get("gamma") or 0.0)
    expected_pts = round(delta * abs(spot_delta) + 0.5 * gamma * (spot_delta ** 2), 1)
    if expected_pts < 5.0 or ltp <= 0:
        return base_res

    # Compute actual premium change
    actual_pts = None
    if use_ref and ref_snap and atm in (ref_snap.get("strikes") or {}):
        ref_ltp = float(ref_snap["strikes"][atm].get("pe_ltp" if side == "PE" else "ce_ltp") or 0)
        if ref_ltp > 0:
            actual_pts = round(ltp - ref_ltp, 1)
    if actual_pts is None:
        # Fallback to Angel One option day net_change / pct_change if present
        nc = opt.get("chg") if opt.get("chg") is not None else opt.get("net_change")
        if nc is not None and float(nc) != 0:
            actual_pts = round(float(nc), 1)
        elif opt.get("open") and float(opt.get("open")) > 0:
            actual_pts = round(ltp - float(opt.get("open")), 1)
        else:
            return base_res

    eff = (actual_pts / expected_pts) if expected_pts > 0 else 1.0
    eff_pct = round(eff * 100.0, 1)

    base_res.update({
        "expected_pts": expected_pts,
        "actual_pts": actual_pts,
        "efficiency_pct": eff_pct,
    })

    if eff < 0.55:
        dir_txt = f"{spot_delta:+.0f} pts"
        base_res.update({
            "trap_active": True,
            "headline": f"⚠️ PREMIUM TRAP ({side}) — Hamna shanti rakh, market ma entry karvi nahi!",
            "message": (
                f"{idx} {dir_txt} ({window_label}), pan ATM {int(atm)} {side} expected +{expected_pts:.1f} ni same "
                f"fakt {actual_pts:+.1f} pts halu chhe ({eff_pct:.0f}% Delta efficiency) — IV Crush / Seller Absorption Trap!"
            ),
            "advice": "Wait for premium to catch up or avoid fresh option buying until trap clears.",
        })
    elif eff >= 1.25 and actual_pts > 0:
        base_res.update({
            "surge_active": True,
            "headline": f"🚀 PREMIUM SURGE ({side}) — Smart Money Aggressive Buying",
            "message": (
                f"ATM {int(atm)} {side} moved {actual_pts:+.1f} pts vs expected +{expected_pts:.1f} ({eff_pct:.0f}% efficiency) "
                f"— strong IV expansion / institutional demand."
            ),
            "advice": "Momentum backed by premium expansion; follow risk rules.",
        })

    return base_res


def _score_single_option(
    side: str,
    strike: float,
    opt: dict,
    opp_opt: dict,
    atm: float,
    step: float,
    atm_iv: float,
    vix: float,
    bias: str,
    max_ce_wall: float,
    max_pe_wall: float,
    oi_vel_15m: int,
    prem_trap: dict,
    straddle: dict,
    guardrails: dict,
) -> dict:
    ltp = float(opt.get("ltp") or 0)
    if ltp <= 0.5:
        return {"buy_pct": 0, "grade": "AVOID", "tag": "Illiquid / Zero LTP", "breakdown": {}, "is_top_pick": False}

    delta = abs(float(opt.get("delta") or 0))
    gamma = float(opt.get("gamma") or 0)
    theta = abs(float(opt.get("theta") or 0))
    iv = float(opt.get("iv") or 0)
    oi = int(opt.get("oi") or 0)
    doi = int(opt.get("oi_chg") if opt.get("oi_chg") is not None else (opt.get("oi_change") or 0))
    vol = int(opt.get("vol") if opt.get("vol") is not None else (opt.get("volume") or 0))
    bid = float(opt.get("bid") or 0)
    ask = float(opt.get("ask") or 0)

    # 1. Directional Alignment (0-25)
    if (side == "CE" and bias == "BULLISH") or (side == "PE" and bias == "BEARISH"):
        s_dir = 25
    elif bias == "NEUTRAL":
        s_dir = 12
    else:
        s_dir = 4

    # 2. Smart Money OI Flow & Wall Clearance (0-25)
    s_oi = 12
    reasons = []
    # Short-covering fuel on same strike (OI unwinding while in direction)
    if (doi < 0 or oi_vel_15m < 0) and s_dir >= 20:
        s_oi += 7
        reasons.append("Short-Covering Fuel")
    elif doi > 0 and s_dir >= 20:
        s_oi += 3
    # Wall clearance check
    if side == "CE" and max_ce_wall > 0:
        dist_wall = max_ce_wall - strike
        if dist_wall >= 2 * step:
            s_oi += 6
            reasons.append(f"Clear till {int(max_ce_wall)} Wall")
        elif 0 <= dist_wall <= step:
            s_oi -= 6
            reasons.append(f"Blocked by {int(max_ce_wall)} Call Wall")
    elif side == "PE" and max_pe_wall > 0:
        dist_wall = strike - max_pe_wall
        if dist_wall >= 2 * step:
            s_oi += 6
            reasons.append(f"Clear till {int(max_pe_wall)} Wall")
        elif 0 <= dist_wall <= step:
            s_oi -= 6
            reasons.append(f"Blocked by {int(max_pe_wall)} Put Wall")
    s_oi = max(0, min(25, s_oi))

    # 3. Buyer Greeks Sweet-Spot (0-20): Delta 0.45-0.65 + Gamma/Theta efficiency
    if 0.45 <= delta <= 0.65:
        s_grk = 14
        reasons.append(f"Sweet Delta {delta:.2f}")
    elif 0.35 <= delta < 0.45 or 0.65 < delta <= 0.78:
        s_grk = 9
    elif delta < 0.25:
        s_grk = 2
        reasons.append("Deep OTM Lottery Risk")
    else:
        s_grk = 6

    gt_ratio = (gamma * 1000.0) / max(theta, 1.0)
    if gt_ratio >= 0.08:
        s_grk += 6
    elif gt_ratio >= 0.04:
        s_grk += 3
    else:
        reasons.append("High Theta Bleed")
    if guardrails.get("expiry_gamma") and delta < 0.42:
        s_grk = max(0, s_grk - 6)
        reasons.append("Expiry OTM Risk")
    s_grk = max(0, min(20, s_grk))

    # 4. IV & Premium Valuation (0-15)
    iv_diff = (iv - atm_iv) if (iv > 0 and atm_iv > 0) else 0.0
    if 12 <= vix <= 18 and iv_diff <= 2.0:
        s_iv = 14
    elif vix < 12 and iv_diff <= 1.5:
        s_iv = 12
    elif vix > 24 or iv_diff > 4.5:
        s_iv = 5
        reasons.append("Inflated IV Crush Risk")
    else:
        s_iv = 10

    # 5. Liquidity & Spread Guard (0-15)
    spread_pct = ((ask - bid) / ltp * 100.0) if (ask > bid > 0 and ltp > 0) else 0.5
    s_liq = 0
    if vol >= 50000 or oi >= 200000:
        s_liq += 9
    elif vol >= 5000 or oi >= 30000:
        s_liq += 6
    else:
        s_liq += 2
    if spread_pct <= 0.8:
        s_liq += 6
    elif spread_pct <= 2.0:
        s_liq += 3
    else:
        reasons.append("Wide Spread")

    total = s_dir + s_oi + s_grk + s_iv + s_liq

    # Straddle decay penalty
    if straddle.get("regime") == "SELLERS_CONTROL":
        total = max(0, total - 12)
        reasons.insert(0, "Straddle Melting (Sellers Control)")
    elif straddle.get("regime") == "VOLATILITY_EXPANSION" and s_dir >= 20:
        total = min(98, total + 5)

    # Premium Trap hard cap!
    if prem_trap.get("trap_active") and prem_trap.get("side") == side:
        total = min(total, 44)
        reasons.insert(0, "⚠️ Premium Trap — Entry Hold")
    elif prem_trap.get("surge_active") and prem_trap.get("side") == side and s_dir >= 20:
        total = min(98, total + 6)
        reasons.insert(0, "🚀 Premium Surge")

    total = int(max(0, min(98, round(total))))
    if total >= 80:
        grade = "STRONG BUY"
    elif total >= 65:
        grade = "GOOD"
    elif total >= 50:
        grade = "WATCH"
    else:
        grade = "AVOID"

    breakeven = round(strike + ltp, 1) if side == "CE" else round(strike - ltp, 1)
    sl_px = round(ltp * 0.88, 2)
    t1_px = round(ltp * 1.15, 2)
    t2_px = round(ltp * 1.25, 2)

    return {
        "buy_pct": total,
        "grade": grade,
        "tag": " · ".join(reasons[:2]) if reasons else "Balanced Setup",
        "oi_vel_15m": oi_vel_15m,
        "breakeven": breakeven,
        "sl": sl_px,
        "t1": t1_px,
        "t2": t2_px,
        "is_top_pick": False,
        "breakdown": {
            "direction": s_dir,
            "oi_flow": s_oi,
            "greeks": s_grk,
            "iv_val": s_iv,
            "liquidity": s_liq,
        },
    }


def analyze_chain(data: dict, base_threshold: float = 75.0) -> dict:
    """Annotate every option in `data['chain']` with Senior Analyst Buy %, 15m OI velocity,
    Premium Trap detection, ATM Straddle Decay, and Time/Expiry Guardrails."""
    idx = (data.get("index") or "NIFTY").upper()
    spot = float(data.get("spot") or 0)
    atm = float(data.get("atm") or 0)
    step = float(data.get("step") or (50 if idx == "NIFTY" else 100))
    vix = float(data.get("vix") or 14.0)
    chain = data.get("chain") or []
    conf = data.get("confluence") or {}
    raw_dir = (conf.get("direction") or conf.get("bias") or "NEUTRAL").upper()
    bias = "BULLISH" if raw_dir in ("CE", "BULLISH") else ("BEARISH" if raw_dir in ("PE", "BEARISH") else "NEUTRAL")
    metrics = data.get("metrics") or {}
    max_ce_wall = float(metrics.get("resistance_strike") or metrics.get("max_call_oi_strike") or 0)
    max_pe_wall = float(metrics.get("support_strike") or metrics.get("max_put_oi_strike") or 0)

    atm_straddle, ss, ref_snap = _record_and_get_baseline(idx, spot, atm, chain, is_live=bool(data.get("live", False)))
    straddle = _compute_straddle_tracker(atm, atm_straddle, ss)
    guardrails = compute_guardrails(data.get("expiry", ""), base_threshold=base_threshold)
    prem_trap = _detect_premium_trap(idx, data, ref_snap)

    # Determine ATM IV
    atm_iv = 14.0
    for r in chain:
        if abs(float(r.get("strike") or 0) - atm) < 1e-6:
            c_iv = float((r.get("ce") or {}).get("iv") or 0)
            p_iv = float((r.get("pe") or {}).get("iv") or 0)
            if c_iv > 0 and p_iv > 0:
                atm_iv = (c_iv + p_iv) / 2.0
            elif c_iv > 0 or p_iv > 0:
                atm_iv = max(c_iv, p_iv)
            break

    ref_strikes = (ref_snap or {}).get("strikes") or {}
    ranked = []

    for r in chain:
        st = float(r.get("strike") or 0)
        ce = r.get("ce") or {}
        pe = r.get("pe") or {}
        ref_s = ref_strikes.get(st) or {}
        ce_vel = int(ce.get("oi") or 0) - int(ref_s.get("ce_oi") or int(ce.get("oi") or 0))
        pe_vel = int(pe.get("oi") or 0) - int(ref_s.get("pe_oi") or int(pe.get("oi") or 0))

        ce_a = _score_single_option(
            "CE", st, ce, pe, atm, step, atm_iv, vix, bias, max_ce_wall, max_pe_wall, ce_vel, prem_trap, straddle, guardrails
        )
        pe_a = _score_single_option(
            "PE", st, pe, ce, atm, step, atm_iv, vix, bias, max_ce_wall, max_pe_wall, pe_vel, prem_trap, straddle, guardrails
        )
        ce["analyst"] = ce_a
        pe["analyst"] = pe_a
        if ce_a["buy_pct"] >= 65:
            ranked.append((ce_a["buy_pct"], st, "CE", ce_a))
        if pe_a["buy_pct"] >= 65:
            ranked.append((pe_a["buy_pct"], st, "PE", pe_a))

    ranked.sort(key=lambda x: x[0], reverse=True)
    top_picks = []
    for score, st, side, aobj in ranked[:2]:
        aobj["is_top_pick"] = True
        top_picks.append({"strike": int(st), "side": side, "buy_pct": score, "grade": aobj["grade"], "tag": aobj["tag"]})

    return {
        "premium_trap": prem_trap,
        "straddle": straddle,
        "guardrails": guardrails,
        "top_picks": top_picks,
        "oi_velocity_active": bool(ref_snap),
    }
