"""Exact Angel One Regulatory & Statutory Charges calculator for Options (NSE/BSE)."""

LOT_SIZES = {
    "NIFTY": 65,
    "SENSEX": 20,
}

# Verified from Angel One Regulatory & Statutory Charges schedule (Options)
EXCHANGE_RATES = {
    "NIFTY": {
        "exchange": "NFO",
        "txn_pct": 0.0355299 / 100.0,     # NSE Options: 0.0355299% Buy + Sell
        "stt_sell_pct": 0.15 / 100.0,     # NSE Options: 0.15% Sell side
        "stamp_buy_pct": 0.003 / 100.0,   # NSE Options: 0.003% Buy side
        "ipft_pct": 0.0000001 / 100.0,    # NSE Options: 0.0000001% Buy + Sell
        "sebi_pct": 10.0 / 1e7,           # ₹10 / crore (Buy + Sell)
        "gst_pct": 0.18,                  # 18% on Brokerage + Txn + SEBI + IPFT
        "clearing": 0.0,                  # ₹0
    },
    "SENSEX": {
        "exchange": "BFO",
        "txn_pct": 0.0325 / 100.0,        # BSE Sensex/Bankex Options: 0.0325% Buy + Sell
        "stt_sell_pct": 0.15 / 100.0,     # BSE Options: 0.15% Sell side
        "stamp_buy_pct": 0.003 / 100.0,   # BSE Options: 0.003% Buy side
        "ipft_pct": 0.0,                  # Not applicable / 0
        "sebi_pct": 10.0 / 1e7,           # ₹10 / crore (Buy + Sell)
        "gst_pct": 0.18,                  # 18% on Brokerage + Txn + SEBI + IPFT
        "clearing": 0.0,                  # ₹0
    },
}


def lot_size(index_name: str) -> int:
    return LOT_SIZES.get(index_name.upper(), 65)


def calc_charges(index_name: str, buy_price: float, sell_price: float, qty: int, brokerage_per_order: float = 20.0) -> dict:
    """Calculate exact round-trip Angel One options charges on premium turnover."""
    idx = index_name.upper()
    r = EXCHANGE_RATES.get(idx, EXCHANGE_RATES["NIFTY"])
    buy_val = max(0.0, float(buy_price)) * int(qty)
    sell_val = max(0.0, float(sell_price)) * int(qty)
    turnover = buy_val + sell_val

    brokerage = round(float(brokerage_per_order) * 2.0, 2)  # 1 buy + 1 sell order
    txn = round(turnover * r["txn_pct"], 2)
    stt = round(sell_val * r["stt_sell_pct"], 2)
    stamp = round(buy_val * r["stamp_buy_pct"], 2)
    ipft = round(turnover * r["ipft_pct"], 4)
    sebi = round(turnover * r["sebi_pct"], 2)
    gst = round((brokerage + txn + sebi + ipft) * r["gst_pct"], 2)
    clearing = 0.0

    total = round(brokerage + txn + stt + stamp + ipft + sebi + gst + clearing, 2)
    gross_pnl = round(sell_val - buy_val, 2)
    net_pnl = round(gross_pnl - total, 2)

    return {
        "buy_value": round(buy_val, 2),
        "sell_value": round(sell_val, 2),
        "turnover": round(turnover, 2),
        "brokerage": brokerage,
        "txn_charges": txn,
        "stt": stt,
        "stamp_duty": stamp,
        "ipft": round(ipft, 4),
        "sebi_charges": sebi,
        "gst": gst,
        "clearing": clearing,
        "total_charges": total,
        "gross_pnl": gross_pnl,
        "net_pnl": net_pnl,
        "breakeven_points": round(total / qty, 2) if qty > 0 else 0.0,
    }
