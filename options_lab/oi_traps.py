"""Smart OI Institutional Trap & Big-OI Spike Scanner (Big Intuition Highlights)."""


def detect_oi_traps(chain_data: dict) -> list:
    """Detect trapped Call/Put writers and unusually large single-strike OI additions."""
    spot = float(chain_data.get("spot") or 0.0)
    atm = float(chain_data.get("atm") or spot)
    rows = chain_data.get("chain") or []
    metrics = chain_data.get("metrics") or {}
    res_k = float(metrics.get("resistance_strike") or 0.0)
    sup_k = float(metrics.get("support_strike") or 0.0)
    step = 50.0 if chain_data.get("index") == "NIFTY" else 100.0

    if not rows or spot <= 0:
        return []

    alerts = []

    # 1. Trapped Call Writer (Short Squeeze)
    if res_k > 0 and spot >= res_k - step * 0.4:
        r_res = next((r for r in rows if float(r["strike"]) == res_k), None)
        if r_res:
            ce = r_res.get("ce") or {}
            if float(ce.get("oi_chg") or 0) < 0:
                alerts.append({
                    "type": "CALL_TRAP",
                    "severity": "HIGH",
                    "bias": "BULLISH",
                    "strike": res_k,
                    "title": f"Call Writers Trapped @ {int(res_k)}",
                    "detail": f"Spot near/above max Call OI wall ({int(res_k)}) while CE OI dropped ({int(ce.get('oi_chg',0)):,}). Short-covering can fuel fast CE scalp.",
                })

    # 2. Trapped Put Writer (Long Liquidation / Flush)
    if sup_k > 0 and spot <= sup_k + step * 0.4:
        r_sup = next((r for r in rows if float(r["strike"]) == sup_k), None)
        if r_sup:
            pe = r_sup.get("pe") or {}
            if float(pe.get("oi_chg") or 0) < 0:
                alerts.append({
                    "type": "PUT_TRAP",
                    "severity": "HIGH",
                    "bias": "BEARISH",
                    "strike": sup_k,
                    "title": f"Put Writers Trapped @ {int(sup_k)}",
                    "detail": f"Spot near/below max Put OI wall ({int(sup_k)}) while PE OI dropped ({int(pe.get('oi_chg',0)):,}). Unwinding can trigger quick PE flush.",
                })

    # 3. Sudden Big-OI Addition Spike (near ATM ± 4 strikes)
    abs_changes = []
    for r in rows:
        abs_changes.append(abs(float((r.get("ce") or {}).get("oi_chg") or 0)))
        abs_changes.append(abs(float((r.get("pe") or {}).get("oi_chg") or 0)))
    nonzero = [x for x in abs_changes if x > 0]
    avg_chg = (sum(nonzero) / len(nonzero)) if nonzero else 0.0

    if avg_chg > 0:
        for r in rows:
            k = float(r["strike"])
            if abs(k - atm) > step * 4:
                continue
            for side, label in (("ce", "CE"), ("pe", "PE")):
                item = r.get(side) or {}
                oc = float(item.get("oi_chg") or 0)
                if oc >= avg_chg * 2.5:
                    buildup = item.get("buildup", "Fresh OI")
                    alerts.append({
                        "type": f"BIG_OI_{label}",
                        "severity": "WATCH",
                        "bias": "BEARISH" if (label == "CE" and buildup == "Short Buildup") else ("BULLISH" if (label == "PE" and buildup == "Short Buildup") else "NEUTRAL"),
                        "strike": k,
                        "title": f"Big {label} OI Spike @ {int(k)} (+{int(oc):,})",
                        "detail": f"{oc/avg_chg:.1f}× average strike OI change · Pattern: {buildup}.",
                    })

    return alerts[:6]
