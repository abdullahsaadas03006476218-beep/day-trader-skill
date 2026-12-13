"""Read-only consistency check for Exness swap multiplier schedules.

This verifies only the weekly triple-swap day against Exness Help Center guidance.
It does not establish the units of the API swap_long/swap_short values, nor convert
those values into account-currency costs.
"""
import math

_EXPECTED_TRIPLE_DAY = {
    "BTCUSD": "FRI",  # non-cross cryptocurrency
    "XAUUSD": "WED",  # metals
    "EURUSD": "WED",  # forex
    "USDJPY": "WED",  # forex
    "GBPJPY": "WED",  # forex
}


def audit_swap_schedule(*, symbol, swap_multipliers):
    symbol = str(symbol or "").upper()
    if symbol not in _EXPECTED_TRIPLE_DAY:
        raise ValueError("Unsupported symbol for swap schedule audit.")
    expected = _EXPECTED_TRIPLE_DAY[symbol]
    if not isinstance(swap_multipliers, list) or not swap_multipliers:
        return {
            "status": "UNAVAILABLE",
            "schedule_verified": False,
            "expected_triple_swap_day": expected,
            "api_triple_swap_days": [],
            "note": "The account-specific instrument response did not provide swap multipliers.",
        }

    triple_days = []
    for item in swap_multipliers:
        if not isinstance(item, dict):
            return {
                "status": "INVALID_API_SCHEDULE",
                "schedule_verified": False,
                "expected_triple_swap_day": expected,
                "api_triple_swap_days": [],
                "note": "The API swap multiplier structure was malformed.",
            }
        day = str(item.get("day") or "").upper()
        try:
            multiplier = float(item.get("multiplier"))
        except (TypeError, ValueError):
            multiplier = float("nan")
        if not day or not math.isfinite(multiplier):
            return {
                "status": "INVALID_API_SCHEDULE",
                "schedule_verified": False,
                "expected_triple_swap_day": expected,
                "api_triple_swap_days": [],
                "note": "The API swap multiplier structure was incomplete or non-numeric.",
            }
        if multiplier == 3:
            triple_days.append(day)

    matched = triple_days == [expected]
    return {
        "status": "MATCH" if matched else "MISMATCH",
        "schedule_verified": matched,
        "expected_triple_swap_day": expected,
        "api_triple_swap_days": triple_days,
        "note": (
            "Weekly triple-swap day matches the instrument-group schedule published by Exness. "
            "Holiday exceptions and changes remain possible; current account-specific API data "
            "must be refreshed. This does not verify swap-rate units or monetary conversion."
        ),
        "rate_units_verified": False,
        "account_currency_cost_verified": False,
    }
