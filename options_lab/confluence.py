"""Confluence Score (0-100), No-Trade Gate (Anti-Trap Filter), Best Strike Picker & AI Co-Pilot Insight."""
from datetime import datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, float(v)))


def _read_market_lab_breadth() -> dict:
    """Safely read Market Lab's existing Smart Money / Sector state if loaded in memory."""
    sm_bull = 50.0
    sector_bull = 50.0
    note_parts = []
    try:
        from sm import market as SM
        st = getattr(SM, "STATE", None) or {}
        stocks = st.get("stocks") or []
        if stocks:
            up = sum(1 for x in stocks if float(x.get("pct") or x.get("chg_pct") or 0) > 0)
            sm_bull = (up / len(stocks)) * 100.0
            note_parts.append(f"Smart Money breadth: {up}/{len(stocks)} green")
    except Exception:
        pass
    try:
        from sx import market as SX
        sec = getattr(SX, "SECTORS", None) or {}
        if isinstance(sec, dict) and sec:
            vals = [float(v.get("pct", 0)) for v in sec.values() if isinstance(v, dict)]
            if vals:
                pos = sum(1 for v in vals if v > 0)
                sector_bull = (pos / len(vals)) * 100.0
                note_parts.append(f"Sectors green: {pos}/{len(vals)}")
    except Exception:
        pass
    return {"sm_bull": round(sm_bull, 1), "sector_bull": round(sector_bull, 1), "notes": note_parts}


def evaluate_confluence(chain_data: dict, sl_pct: float = 12.0, t1_pct: float = 15.0, t2_pct: float = 25.0, top10: dict = None, macro: dict = None) -> dict:
    """Score bullish/bearish momentum, run anti-trap checks, pick best ATM/1-ITM strike, and draft AI insight."""
    spot = float(chain_data.get("spot") or 0.0)
    spot_chg_pct = float(chain_data.get("spot_chg_pct") or 0.0)
    atm = float(chain_data.get("atm") or spot)
    vix = float(chain_data.get("vix") or 13.0)
    is_expiry = bool(chain_data.get("is_expiry_day"))
    metrics = chain_data.get("metrics") or {}
    rows = chain_data.get("chain") or []

    pcr = float(metrics.get("pcr_oi") or 1.0)
    net_gex = float(metrics.get("net_gex_cr") or 0.0)
    zg_flip = float(metrics.get("zero_gamma_flip") or spot)

    ml = _read_market_lab_breadth()
    t10 = top10 or {}
    mac = macro or {}

    # Directional scores (0-100 where >50 = bullish CE bias, <50 = bearish PE bias)
    oi_score = _clamp(50.0 + (pcr - 1.0) * 65.0)

    # Real NIFTY Top-10 Weighted Breadth (replaces broken upstream SM/SX fallback)
    if t10.get("loaded", 0) >= 5:
        g_cnt = int(t10.get("green_count") or 0)
        tot_l = max(1, int(t10.get("loaded") or 10))
        w_mv = float(t10.get("weighted_move_pct") or 0.0)
        sm_score = _clamp(0.55 * (g_cnt / tot_l * 100.0) + 0.45 * _clamp(50.0 + w_mv * 28.0))
        ml["notes"].append(f"Top-10 Breadth: {g_cnt}/{tot_l} green ({w_mv:+.2f}%)")
    else:
        sm_score = ml["sm_bull"] if ml["notes"] else _clamp(50.0 + spot_chg_pct * 30.0)

    # Real Global/Macro Mood Flow
    g_tot = int(mac.get("global_total") or 0)
    if g_tot >= 3:
        g_up = int(mac.get("global_up") or 0)
        g_dn = int(mac.get("global_down") or 0)
        sec_score = _clamp(50.0 + ((g_up - g_dn) / g_tot) * 45.0)
        ml["notes"].append(f"Global Mood: {mac.get('global_mood', 'MIXED')} ({g_up}↑/{g_dn}↓)")
    else:
        sec_score = ml["sector_bull"] if ml["notes"] else _clamp(50.0 + spot_chg_pct * 25.0)
    gex_bias = 62.0 if spot >= zg_flip else 38.0
    if net_gex > 0 and spot >= zg_flip:
        gex_bias = _clamp(gex_bias + 12.0)
    elif net_gex < 0 and spot < zg_flip:
        gex_bias = _clamp(gex_bias - 12.0)
    mom_score = _clamp(50.0 + spot_chg_pct * 40.0)

    # Combined bullish probability (0-100)
    bull_pct = (
        0.25 * oi_score
        + 0.25 * sm_score
        + 0.20 * sec_score
        + 0.15 * gex_bias
        + 0.15 * mom_score
    )
    bull_pct = round(_clamp(bull_pct), 1)

    if bull_pct >= 50.0:
        direction = "CE"
        score = round(50.0 + (bull_pct - 50.0) * 1.8, 1)
    else:
        direction = "PE"
        score = round(50.0 + (50.0 - bull_pct) * 1.8, 1)
    score = round(_clamp(score), 1)

    # Pick Best Strike (ATM or 1-step ITM with tightest spread & liquidity)
    candidates = [r for r in rows if abs(float(r["strike"]) - atm) <= (100 if chain_data.get("index") == "NIFTY" else 200)]
    best_row = next((r for r in rows if r.get("is_atm")), candidates[0] if candidates else None)
    best_side = (best_row or {}).get("ce" if direction == "CE" else "pe") or {}

    # No-Trade Anti-Trap Filter checks
    now = datetime.now(IST)
    hm = now.hour * 100 + now.minute
    checks = []
    blockers = []

    in_open_spike = 915 <= hm < 920
    in_midday_chop = 1130 <= hm <= 1315
    after_entry_cutoff = hm > 1515
    spread = float(best_side.get("spread") or 0.0)
    ltp = float(best_side.get("ltp") or 0.0)
    spread_pct = round((spread / ltp) * 100.0, 2) if ltp > 0 else 0.0
    theta_hr = abs(float(best_side.get("theta_hr") or 0.0))
    # Expected 1-hr move proxy from VIX: spot * (VIX/100) / sqrt(252 * 6.25)
    exp_move_spot_hr = (spot * (vix / 100.0)) / (252.0 * 6.25) ** 0.5 if spot > 0 else 0.0
    delta_abs = abs(float(best_side.get("delta") or 0.5))
    exp_opt_move_hr = round(exp_move_spot_hr * delta_abs, 2)
    theta_ratio = round(theta_hr / exp_opt_move_hr, 2) if exp_opt_move_hr > 0 else 9.9

    if in_open_spike:
        blockers.append("Opening spike window (09:15–09:20 IST) — Auto-Buy blocked")
    if after_entry_cutoff:
        blockers.append("After 15:15 IST entry cutoff — Square-off only")
    if spread_pct > 2.5:
        blockers.append(f"Wide Bid-Ask spread ({spread_pct}%) — slippery fill")
    if theta_ratio > 0.85 and ltp > 0:
        blockers.append(f"High Theta trap (decay {theta_hr}/hr vs exp move {exp_opt_move_hr}/hr)")
    if in_midday_chop:
        checks.append("Midday chop warning (11:30–13:15 IST) — stay selective")
    if is_expiry:
        checks.append("Expiry Day: elevated Gamma & rapid Theta decay — use tighter SL")

    gate_pass = (len(blockers) == 0) and (score >= 60.0)

    if not gate_pass or score < 62.0:
        verdict = "THETA TRAP — NO TRADE"
        verdict_code = "WAIT"
    elif direction == "CE":
        verdict = "MOMENTUM CE · SCALP READY" if score >= 75 else "BULLISH CE · WATCH"
        verdict_code = "CE"
    else:
        verdict = "MOMENTUM PE · SCALP READY" if score >= 75 else "BEARISH PE · WATCH"
        verdict_code = "PE"

    best_strike = None
    if best_row and best_side.get("symbol"):
        entry = float(best_side.get("ask") or ltp)
        best_strike = {
            "symbol": best_side["symbol"],
            "token": best_side.get("token"),
            "exchange": best_side.get("exchange"),
            "opt_type": direction,
            "strike": best_row["strike"],
            "ltp": ltp,
            "bid": best_side.get("bid", 0.0),
            "ask": best_side.get("ask", 0.0),
            "spread": spread,
            "spread_pct": spread_pct,
            "delta": best_side.get("delta", 0.0),
            "gamma": best_side.get("gamma", 0.0),
            "theta_hr": best_side.get("theta_hr", 0.0),
            "iv": best_side.get("iv", 0.0),
            "oi_buildup": best_side.get("buildup", "Neutral"),
            "entry": round(entry, 2),
            "sl": round(entry * (1.0 - sl_pct / 100.0), 2),
            "target1": round(entry * (1.0 + t1_pct / 100.0), 2),
            "target2": round(entry * (1.0 + t2_pct / 100.0), 2),
            "rr_ratio": round(t2_pct / sl_pct, 2) if sl_pct > 0 else 0.0,
        }

    # Plain-language AI Co-Pilot Insight
    bias_word = "bullish (CE)" if direction == "CE" else "bearish (PE)"
    gex_pos = "above" if spot >= zg_flip else "below"
    insight_lines = [
        f"{chain_data.get('index')} spot is {gex_pos} Zero-Gamma Flip ({zg_flip:.0f}) with Net GEX {net_gex:+.1f} Cr and PCR {pcr:.2f}.",
        f"Confluence Score {score:.0f}/100 favors {bias_word} setup." if verdict_code != "WAIT"
        else f"Confluence Score {score:.0f}/100 is mixed or blocked by anti-trap filters — patience over forced trades.",
    ]
    if best_strike:
        insight_lines.append(
            f"Focus strike: {best_strike['strike']:.0f} {direction} | Theta {best_strike['theta_hr']:.2f}/hr vs est. move ₹{exp_opt_move_hr:.2f}/hr | Buildup: {best_strike['oi_buildup']}."
        )
    if ml["notes"]:
        insight_lines.append(" · ".join(ml["notes"]))

    return {
        "score": score,
        "bull_pct": bull_pct,
        "direction": direction,
        "verdict": verdict,
        "verdict_code": verdict_code,
        "gate_pass": gate_pass,
        "blockers": blockers,
        "warnings": checks,
        "factors": [
            {"name": "Smart Money Breadth", "score": round(sm_score, 1)},
            {"name": "Sector Flow", "score": round(sec_score, 1)},
            {"name": "OI & PCR Positioning", "score": round(oi_score, 1)},
            {"name": "GEX vs Flip Level", "score": round(gex_bias, 1)},
            {"name": "Spot Momentum", "score": round(mom_score, 1)},
        ],
        "theta_vs_move": {
            "theta_hr": round(theta_hr, 2),
            "expected_move_hr": exp_opt_move_hr,
            "ratio": theta_ratio,
            "status": "FAVORABLE" if theta_ratio <= 0.6 else ("CAUTION" if theta_ratio <= 0.85 else "THETA TRAP"),
        },
        "best_strike": best_strike,
        "insight": " ".join(insight_lines),
    }
