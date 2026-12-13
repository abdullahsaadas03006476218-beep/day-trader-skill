"""Conservative JPY-to-USD conversion using a fresh Exness USDJPY quote.

This is arithmetic only. It never approves trades or sends orders.
"""
import math


def convert_jpy_to_usd(amount_jpy, *, usd_jpy_bid, usd_jpy_ask, quote_verified):
    """Convert signed JPY P/L using conservative executable-side rates.

    Positive JPY proceeds are converted at USDJPY ask (lower USD proceeds).
    Negative JPY liabilities are converted at USDJPY bid (higher USD cost).
    """
    try:
        amount = float(amount_jpy)
        bid = float(usd_jpy_bid)
        ask = float(usd_jpy_ask)
    except (TypeError, ValueError):
        raise ValueError("amount_jpy, USDJPY bid and ask must be numeric.")
    if not all(math.isfinite(x) for x in (amount, bid, ask)):
        raise ValueError("Conversion inputs must be finite.")
    if bid <= 0 or ask <= 0 or ask < bid:
        raise ValueError("A valid positive USDJPY bid/ask is required.")
    if not quote_verified:
        return {
            "status": "UNVERIFIED",
            "amount_jpy": amount,
            "amount_usd": None,
            "decision": "NO TRADE",
            "reason": "A fresh verified Exness USDJPY conversion quote is required.",
            "trade_execution": "disabled",
            "orders_placed": False,
        }
    rate = ask if amount >= 0 else bid
    converted = amount / rate
    return {
        "status": "CONVERTED",
        "amount_jpy": amount,
        "amount_usd": round(converted, 8),
        "conversion_rate": rate,
        "conversion_side": "ask_for_positive_proceeds" if amount >= 0 else "bid_for_negative_liability",
        "quote_symbol": "USDJPY",
        "quote_verified": True,
        "decision": "NO TRADE",
        "trade_execution": "disabled",
        "orders_placed": False,
    }
