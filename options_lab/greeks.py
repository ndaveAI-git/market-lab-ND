"""Pure-Python Black-Scholes / Black-76 Greeks, IV Solver, GEX, Max Pain & OI analytics."""
import math

SQRT_2PI = math.sqrt(2.0 * math.pi)
RISK_FREE_RATE = 0.065  # ~6.5% India 91-day T-bill proxy


def _norm_pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / SQRT_2PI


def _norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_price(S: float, K: float, T: float, sigma: float, opt_type: str, r: float = RISK_FREE_RATE) -> float:
    if T <= 0 or sigma <= 0 or S <= 0 or K <= 0:
        return max(0.0, S - K) if opt_type == "CE" else max(0.0, K - S)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * math.sqrt(T))
    d2 = d1 - sigma * math.sqrt(T)
    if opt_type == "CE":
        return S * _norm_cdf(d1) - K * math.exp(-r * T) * _norm_cdf(d2)
    return K * math.exp(-r * T) * _norm_cdf(-d2) - S * _norm_cdf(-d1)


def solve_iv(price: float, S: float, K: float, T: float, opt_type: str, r: float = RISK_FREE_RATE) -> float:
    """Solve implied volatility (decimal, e.g. 0.14 = 14%) via bisection with fast convergence."""
    if price <= 0 or S <= 0 or K <= 0 or T <= 1e-6:
        return 0.0
    intrinsic = max(0.0, S - K) if opt_type == "CE" else max(0.0, K - S)
    if price <= intrinsic + 0.05:
        return 0.0
    lo, hi = 0.01, 2.50
    p_lo = bs_price(S, K, T, lo, opt_type, r)
    p_hi = bs_price(S, K, T, hi, opt_type, r)
    if price <= p_lo:
        return lo
    if price >= p_hi:
        return hi
    for _ in range(36):
        mid = 0.5 * (lo + hi)
        p_mid = bs_price(S, K, T, mid, opt_type, r)
        if abs(p_mid - price) < 0.01:
            return mid
        if p_mid < price:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def calc_greeks(S: float, K: float, T: float, sigma: float, opt_type: str, r: float = RISK_FREE_RATE) -> dict:
    """Return Delta, Gamma, Theta (per day & per trading hour), Vega (per 1% IV)."""
    if T <= 1e-6 or sigma <= 1e-4 or S <= 0 or K <= 0:
        itm = (S > K) if opt_type == "CE" else (S < K)
        return {
            "delta": round(1.0 if (itm and opt_type == "CE") else (-1.0 if itm else 0.0), 4),
            "gamma": 0.0,
            "theta_day": 0.0,
            "theta_hr": 0.0,
            "vega": 0.0,
        }
    sqrt_t = math.sqrt(T)
    d1 = (math.log(S / K) + (r + 0.5 * sigma * sigma) * T) / (sigma * sqrt_t)
    d2 = d1 - sigma * sqrt_t
    pdf = _norm_pdf(d1)
    disc = math.exp(-r * T)

    if opt_type == "CE":
        delta = _norm_cdf(d1)
        theta_ann = -(S * pdf * sigma) / (2.0 * sqrt_t) - r * K * disc * _norm_cdf(d2)
    else:
        delta = _norm_cdf(d1) - 1.0
        theta_ann = -(S * pdf * sigma) / (2.0 * sqrt_t) + r * K * disc * _norm_cdf(-d2)

    gamma = pdf / (S * sigma * sqrt_t)
    vega = (S * pdf * sqrt_t) / 100.0  # per 1% IV change
    theta_day = theta_ann / 365.0
    theta_hr = theta_day / 6.25  # 6.25 NSE/BSE trading hours/day

    return {
        "delta": round(delta, 4),
        "gamma": round(gamma, 6),
        "theta_day": round(theta_day, 2),
        "theta_hr": round(theta_hr, 2),
        "vega": round(vega, 2),
    }


def classify_oi_buildup(price_chg: float, oi_chg: float) -> str:
    if price_chg > 0 and oi_chg > 0:
        return "Long Buildup"
    if price_chg > 0 and oi_chg < 0:
        return "Short Covering"
    if price_chg < 0 and oi_chg > 0:
        return "Short Buildup"
    if price_chg < 0 and oi_chg < 0:
        return "Long Unwinding"
    return "Neutral"


def calc_max_pain(rows: list) -> float:
    """Compute Max Pain strike from rows containing strike, ce_oi, pe_oi."""
    if not rows:
        return 0.0
    strikes = [r["strike"] for r in rows]
    best_strike = strikes[0]
    min_pain = float("inf")
    for s in strikes:
        pain = 0.0
        for r in rows:
            k = r["strike"]
            if s > k:
                pain += (s - k) * float(r.get("ce_oi") or 0)
            if s < k:
                pain += (k - s) * float(r.get("pe_oi") or 0)
        if pain < min_pain:
            min_pain = pain
            best_strike = s
    return float(best_strike)


def enrich_chain(rows: list, spot: float, years_to_expiry: float, lot_sz: int) -> dict:
    """Enrich option chain rows with local Black-Scholes IV, Greeks, GEX, PCR, Max Pain, Zero-Gamma Flip."""
    total_ce_oi = 0.0
    total_pe_oi = 0.0
    total_ce_oi_chg = 0.0
    total_pe_oi_chg = 0.0
    net_gex_cr = 0.0
    cum_gex = []
    highest_ce_oi = (-1.0, 0.0)
    highest_pe_oi = (-1.0, 0.0)

    for r in rows:
        k = float(r["strike"])
        ce = r.get("ce") or {}
        pe = r.get("pe") or {}

        ce_ltp = float(ce.get("ltp") or 0.0)
        pe_ltp = float(pe.get("ltp") or 0.0)
        ce_oi = float(ce.get("oi") or 0.0)
        pe_oi = float(pe.get("oi") or 0.0)
        ce_oi_chg = float(ce.get("oi_chg") or 0.0)
        pe_oi_chg = float(pe.get("oi_chg") or 0.0)

        ce_iv = solve_iv(ce_ltp, spot, k, years_to_expiry, "CE") if ce_ltp > 0 else 0.0
        pe_iv = solve_iv(pe_ltp, spot, k, years_to_expiry, "PE") if pe_ltp > 0 else 0.0

        zero_g = {"delta": 0.0, "gamma": 0.0, "theta_day": 0.0, "theta_hr": 0.0, "vega": 0.0}
        ce_g = calc_greeks(spot, k, years_to_expiry, ce_iv, "CE") if (ce_ltp > 0 and ce_iv > 0) else zero_g
        pe_g = calc_greeks(spot, k, years_to_expiry, pe_iv, "PE") if (pe_ltp > 0 and pe_iv > 0) else zero_g

        # GEX in ₹ Crores per 1% move in spot (Angel One opnInterest is already in shares/qty, so lot_sz is already inside OI)
        scale = (spot * spot * 0.01) / 1e7
        ce_gex = round(ce_g["gamma"] * ce_oi * scale, 2) if ce_ltp > 0 else 0.0
        pe_gex = round(-pe_g["gamma"] * pe_oi * scale, 2) if pe_ltp > 0 else 0.0
        strike_net_gex = round(ce_gex + pe_gex, 2)

        ce.update({
            "iv": round(ce_iv * 100.0, 2),
            "delta": ce_g["delta"],
            "gamma": ce_g["gamma"],
            "theta": ce_g["theta_day"],
            "theta_hr": ce_g["theta_hr"],
            "vega": ce_g["vega"],
            "gex_cr": ce_gex,
            "buildup": classify_oi_buildup(float(ce.get("chg") or 0.0), ce_oi_chg),
        })
        pe.update({
            "iv": round(pe_iv * 100.0, 2),
            "delta": pe_g["delta"],
            "gamma": pe_g["gamma"],
            "theta": pe_g["theta_day"],
            "theta_hr": pe_g["theta_hr"],
            "vega": pe_g["vega"],
            "gex_cr": pe_gex,
            "buildup": classify_oi_buildup(float(pe.get("chg") or 0.0), pe_oi_chg),
        })
        r["ce"] = ce
        r["pe"] = pe
        r["net_gex_cr"] = strike_net_gex
        r["ce_oi"] = ce_oi
        r["pe_oi"] = pe_oi

        total_ce_oi += ce_oi
        total_pe_oi += pe_oi
        total_ce_oi_chg += ce_oi_chg
        total_pe_oi_chg += pe_oi_chg
        net_gex_cr += strike_net_gex
        cum_gex.append((k, strike_net_gex))

        if ce_oi > highest_ce_oi[0]:
            highest_ce_oi = (ce_oi, k)
        if pe_oi > highest_pe_oi[0]:
            highest_pe_oi = (pe_oi, k)

    # Zero-Gamma Flip: strike closest to spot where per-strike net GEX flips sign
    zero_gamma_flip = spot
    sorted_g = sorted(cum_gex, key=lambda x: x[0])
    crossings = []
    for i in range(1, len(sorted_g)):
        k0, g0 = sorted_g[i - 1]
        k1, g1 = sorted_g[i]
        if (g0 <= 0 < g1) or (g0 >= 0 > g1):
            frac = abs(g0) / max(abs(g0) + abs(g1), 1e-9)
            cross_k = round(k0 + frac * (k1 - k0), 1)
            crossings.append(cross_k)
    if crossings:
        zero_gamma_flip = min(crossings, key=lambda x: abs(x - spot))

    pcr_oi = round(total_pe_oi / total_ce_oi, 2) if total_ce_oi > 0 else 0.0
    if total_ce_oi_chg > 0:
        pcr_chg = round(total_pe_oi_chg / total_ce_oi_chg, 2)
    elif total_ce_oi_chg < 0 and total_pe_oi_chg > 0:
        pcr_chg = 2.0  # Strong bullish: Put writing + Call unwinding
    else:
        pcr_chg = 0.0
    max_pain = calc_max_pain(rows)

    return {
        "pcr_oi": pcr_oi,
        "pcr_chg": pcr_chg,
        "max_pain": max_pain,
        "net_gex_cr": round(net_gex_cr, 2),
        "zero_gamma_flip": zero_gamma_flip,
        "resistance_strike": highest_ce_oi[1],
        "support_strike": highest_pe_oi[1],
        "total_ce_oi": total_ce_oi,
        "total_pe_oi": total_pe_oi,
    }
