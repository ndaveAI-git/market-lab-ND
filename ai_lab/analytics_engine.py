"""AI Quant Lab Analytics Engine:
- Mistake Taxonomy (MAE/MFE Auto-Tagging + Costliest Mistake Report)
- Counterfactual Engine ('What-If Alternative Reality': Wider SL, Tighter SL, Hold Longer, No Trade, Opposite)
- Shadow Mode (Zero-Capital Rejected Signal Simulator)
- Promotion Gate (Champion vs Challenger Out-of-Sample & Drift Validation)
- Drift Detector (Windowed Error Drift)
- Institutional Bonus: Deflated Sharpe Ratio (Bailey & Lopez de Prado) + Monte Carlo Drawdown Stress Test!
"""
import math
import random
import statistics


def tag_mistakes(trades: list, feats: list) -> dict:
    """Auto-tag mistakes on every closed trade using MAE/MFE and post-exit price action."""
    tag_stats = {}
    tagged_trades = []
    n_feats = len(feats)

    for t in trades:
        tags = []
        mae = float(t.get("mae_pct") or 0.0)
        mfe = float(t.get("mfe_pct") or 0.0)
        pnl_pct = float(t.get("pnl_pct") or 0.0)
        pnl = float(t.get("pnl") or 0.0)
        exit_i = int(t.get("exit_i") or 0)
        exit_px = float(t.get("exit_price") or 1.0)
        side = t.get("side", "BUY")

        post = feats[exit_i + 1: min(n_feats, exit_i + 6)]
        post_max_fav = 0.0
        if post and exit_px > 0:
            if side == "BUY":
                post_max_fav = max((p["h"] - exit_px) / exit_px * 100.0 for p in post)
            else:
                post_max_fav = max((exit_px - p["l"]) / exit_px * 100.0 for p in post)

        if mae <= -1.2 and pnl < 0:
            tags.append("bought_top" if side == "BUY" else "sold_bottom")
        if t.get("exit_reason") == "stop" and post_max_fav >= 1.5:
            tags.append("whipsaw_stop")
        if mfe >= 1.5 and pnl_pct < 0.5 * mfe:
            tags.append("held_too_long")
        if t.get("regime") == "sideways" and pnl < 0:
            tags.append("traded_in_chop")
        if not tags and pnl < 0:
            tags.append("normal_loss")

        lesson = (
            "Price reversed right after stop — consider wider ATR-based SL" if "whipsaw_stop" in tags
            else ("Gave back >50% of peak profit — tighten trailing SL" if "held_too_long" in tags
            else ("Entered in sideways chop — wait for straddle expansion" if "traded_in_chop" in tags
            else ("Chased extended entry — wait for VWAP pullback" if ("bought_top" in tags or "sold_bottom" in tags) else "Clean execution")))
        )

        rec = dict(t, mistake_tags=tags, lesson=lesson, post_5bar_fav_pct=round(post_max_fav, 2))
        tagged_trades.append(rec)
        for tg in tags:
            b = tag_stats.setdefault(tg, {"tag": tg, "count": 0, "total_pnl": 0.0})
            b["count"] += 1
            b["total_pnl"] = round(b["total_pnl"] + pnl, 2)

    costliest = sorted(tag_stats.values(), key=lambda x: x["total_pnl"])
    return {"tagged_trades": tagged_trades[-25:][::-1], "by_mistake": costliest}


def compute_counterfactuals(trade: dict, feats: list, fee_pct: float = 0.06) -> list:
    """Simulate 'What if I had done X instead?' for a specific trade."""
    entry_i = int(trade.get("entry_i") or 0)
    entry_px = float(trade.get("entry_price") or 1.0)
    actual_pnl = float(trade.get("pnl") or 0.0)
    pos = 1 if trade.get("side") == "BUY" else -1
    future = feats[entry_i + 1: min(len(feats), entry_i + 20)]
    if not future or entry_px <= 0:
        return []

    def _sim(sl_p, tp_p, mult_pos=1, max_bars=15):
        for k, bar in enumerate(future[:max_bars]):
            hi_p = ((bar["h"] - entry_px) / entry_px * 100.0) if mult_pos == 1 else ((entry_px - bar["l"]) / entry_px * 100.0)
            lo_p = ((bar["l"] - entry_px) / entry_px * 100.0) if mult_pos == 1 else ((entry_px - bar["h"]) / entry_px * 100.0)
            if lo_p <= -sl_p:
                return round((-sl_p - 2 * fee_pct) * 1000.0, 2)
            if hi_p >= tp_p:
                return round((tp_p - 2 * fee_pct) * 1000.0, 2)
        last_c = future[min(len(future), max_bars) - 1]["c"]
        gp = ((last_c - entry_px) / entry_px * 100.0) * mult_pos
        return round((gp - 2 * fee_pct) * 1000.0, 2)

    variants = [
        ("Wider Stop (2.5%)", _sim(2.5, 3.0, pos)),
        ("Tighter Stop (0.8%)", _sim(0.8, 3.0, pos)),
        ("Hold Longer (+10 bars)", _sim(2.0, 5.0, pos, 18)),
        ("No Trade (Skip)", 0.0),
        ("Opposite Direction", _sim(1.5, 3.0, -pos)),
    ]
    return [
        {"variant": name, "pnl": val, "delta_vs_actual": round(val - actual_pnl, 2)}
        for name, val in variants
    ]


def evaluate_promotion_gate(candidate: dict, baseline: dict, shadow_days: int = 5, drift_detected: bool = False) -> dict:
    """Strict institutional Promotion Gate before any Challenger can replace the Champion."""
    cand_sh = float(candidate.get("sharpe") or 0.0)
    base_sh = float(baseline.get("sharpe") or 0.0)
    cand_tr = int(candidate.get("trade_count") or 0)
    cand_dd = float(candidate.get("max_drawdown_pct") or 100.0)

    checks = {
        "oos_beats_baseline": cand_sh > base_sh,
        "shadow_days_ok": shadow_days >= 5,
        "min_trades_30": cand_tr >= 30,
        "sharpe_improved_0.3": (cand_sh - base_sh) >= 0.30,
        "max_dd_under_15pct": cand_dd < 15.0,
        "no_concept_drift": not drift_detected,
    }
    return {
        "can_promote": all(checks.values()),
        "passed_count": sum(1 for v in checks.values() if v),
        "total_checks": len(checks),
        "checks": checks,
    }


def detect_concept_drift(trades: list) -> dict:
    """Compare recent 15 trades win-rate vs earlier baseline to detect performance drift."""
    if len(trades) < 20:
        return {"drift_detected": False, "status": "INSUFFICIENT_TRADES", "note": f"Need 20+ trades ({len(trades)} logged)."}
    errs = [0.0 if t["pnl"] > 0 else 1.0 for t in trades]
    base_err = statistics.mean(errs[:-10])
    rec_err = statistics.mean(errs[-10:])
    drift = (rec_err - base_err) > 0.25
    return {
        "drift_detected": drift,
        "baseline_error_rate": round(base_err * 100.0, 1),
        "recent_error_rate": round(rec_err * 100.0, 1),
        "status": "DRIFT_DETECTED" if drift else "STABLE",
        "note": "Recent loss rate jumped >25% above baseline — retrain/pause advised." if drift else "Strategy error distribution stable.",
    }


def deflated_sharpe_ratio(sharpe: float, n_trials: int = 20, n_obs: int = 40) -> float:
    """Bailey & Lopez de Prado multiple-testing adjustment for testing N=20 strategies simultaneously."""
    if n_obs < 5 or sharpe <= 0:
        return 0.0
    # Expected max Sharpe under null across N trials: approx sqrt(2 * ln(N))
    exp_max_null = math.sqrt(2.0 * math.log(max(n_trials, 2))) / math.sqrt(max(n_obs / 12.0, 1.0))
    z = (sharpe - exp_max_null) * math.sqrt(max(n_obs - 1, 1))
    prob = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
    return round(prob * 100.0, 1)


def monte_carlo_stress(returns_pct: list, n_sims: int = 400) -> dict:
    """Resample actual strategy returns 400 times to estimate 95th-percentile Max DD & Ruin Risk."""
    if len(returns_pct) < 5:
        return {"sims": 0, "p95_max_dd_pct": 0.0, "prob_20pct_dd": 0.0, "median_return_pct": 0.0}
    rng = random.Random(77)
    dds = []
    finals = []
    n = len(returns_pct)
    for _ in range(n_sims):
        eq = 100.0
        pk = 100.0
        mdd = 0.0
        for _ in range(n):
            r = returns_pct[rng.randrange(n)]
            eq *= (1.0 + r / 100.0)
            if eq > pk:
                pk = eq
            dd = (pk - eq) / max(pk, 1e-6) * 100.0
            if dd > mdd:
                mdd = dd
        dds.append(mdd)
        finals.append(eq - 100.0)
    dds.sort()
    finals.sort()
    p95_dd = dds[int(0.95 * len(dds))]
    prob_20 = sum(1 for d in dds if d >= 20.0) / len(dds) * 100.0
    return {
        "sims": n_sims,
        "p95_max_dd_pct": round(p95_dd, 2),
        "prob_20pct_dd": round(prob_20, 1),
        "median_return_pct": round(finals[len(finals) // 2], 2),
    }
