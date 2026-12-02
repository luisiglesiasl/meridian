"""
Meridian v7.0 · Deterministic Macro Catalyst & Session Liquidity Calendar
Zero-latency (<0.1 ms) calendar detector for binary jump risk windows:
  - FOMC Monetary Policy Decisions (Federal Reserve 2:00 PM ET)
  - US CPI Inflation Releases (BLS 8:30 AM ET)
  - US Non-Farm Payrolls / Employment Situation (First Friday 8:30 AM ET)
  - Quarterly Options / Futures Expiration ("Quad Witching" — 3rd Friday of Mar/Jun/Sep/Dec)
Also evaluates Extended-Hours (Pre-Market / After-Hours) liquidity regime adjustments.
"""

from __future__ import annotations
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple


# Official FOMC rate decision dates (2024-2027, UTC calendar dates)
FOMC_DATES = {
    "2024-01-31", "2024-03-20", "2024-05-01", "2024-06-12", "2024-07-31", "2024-09-18", "2024-11-07", "2024-12-18",
    "2025-01-29", "2025-03-19", "2025-05-07", "2025-06-18", "2025-07-30", "2025-09-17", "2025-10-29", "2025-12-10",
    "2026-01-28", "2026-03-18", "2026-04-29", "2026-06-17", "2026-07-29", "2026-09-16", "2026-10-28", "2026-12-09",
    "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-16", "2027-07-28", "2027-09-15", "2027-10-27", "2027-12-08",
}

# Key US CPI release dates (2024-2026)
CPI_DATES = {
    "2024-01-11", "2024-02-13", "2024-03-12", "2024-04-10", "2024-05-15", "2024-06-12",
    "2024-07-11", "2024-08-14", "2024-09-11", "2024-10-10", "2024-11-13", "2024-12-11",
    "2025-01-15", "2025-02-12", "2025-03-12", "2025-04-10", "2025-05-13", "2025-06-11",
    "2025-07-15", "2025-08-12", "2025-09-11", "2025-10-15", "2025-11-13", "2025-12-10",
    "2026-01-13", "2026-02-11", "2026-03-11", "2026-04-10", "2026-05-12", "2026-06-10",
    "2026-07-14", "2026-08-12", "2026-09-10", "2026-10-13", "2026-11-12", "2026-12-10",
}


def _is_first_friday(dt: datetime) -> bool:
    return dt.weekday() == 4 and 1 <= dt.day <= 7


def _is_quad_witching(dt: datetime) -> bool:
    return dt.month in (3, 6, 9, 12) and dt.weekday() == 4 and 15 <= dt.day <= 21


def detect_macro_catalyst(unix_ts: Optional[int] = None) -> Dict[str, Any]:
    """
    Strictly causal check of whether a given timestamp (or current UTC time) falls
    on a scheduled institutional macro catalyst session.
    """
    dt = datetime.fromtimestamp(unix_ts, tz=timezone.utc) if unix_ts else datetime.now(timezone.utc)
    d_str = dt.strftime("%Y-%m-%d")

    events: List[Dict[str, Any]] = []
    if d_str in FOMC_DATES:
        events.append({
            "type": "FOMC",
            "label": "FOMC Rate Decision",
            "severity": "HIGH",
            "vol_multiplier": 1.45,
            "spread_multiplier": 1.50,
        })
    if d_str in CPI_DATES:
        events.append({
            "type": "CPI",
            "label": "US CPI Inflation Print",
            "severity": "HIGH",
            "vol_multiplier": 1.38,
            "spread_multiplier": 1.40,
        })
    if _is_first_friday(dt):
        events.append({
            "type": "NFP",
            "label": "US Non-Farm Payrolls (NFP)",
            "severity": "MEDIUM_HIGH",
            "vol_multiplier": 1.25,
            "spread_multiplier": 1.30,
        })
    if _is_quad_witching(dt):
        events.append({
            "type": "QUAD_WITCHING",
            "label": "Quarterly Options Expiration (Quad Witching)",
            "severity": "MEDIUM",
            "vol_multiplier": 1.18,
            "spread_multiplier": 1.20,
        })

    if not events:
        return {
            "active": False,
            "date_utc": d_str,
            "primary_event": None,
            "label": None,
            "severity": "NONE",
            "vol_multiplier": 1.0,
            "spread_multiplier": 1.0,
            "events": [],
        }

    top = max(events, key=lambda e: e["vol_multiplier"])
    combined_lbl = " + ".join(e["label"] for e in events)
    return {
        "active": True,
        "date_utc": d_str,
        "primary_event": top["type"],
        "label": combined_lbl,
        "severity": top["severity"],
        "vol_multiplier": round(max(e["vol_multiplier"] for e in events), 2),
        "spread_multiplier": round(max(e["spread_multiplier"] for e in events), 2),
        "events": events,
    }


def evaluate_session_liquidity_regime(
    unix_ts: Optional[int],
    outside_rth: bool = False,
    symbol: str = "ASML",
) -> Dict[str, Any]:
    """
    Evaluates market-microstructure liquidity regime (Regular Trading Hours vs Extended Hours / Crypto 24x7).
    In Pre-Market / After-Hours, order books are 60-80% thinner and spreads widen 2x-4x, dramatically
    increasing false stop-hunt frequency and adverse-selection slippage.
    """
    is_crypto = symbol.upper().endswith("-USD") or symbol.upper().endswith("USDT")
    if is_crypto:
        return {
            "session": "CRYPTO_24X7",
            "is_thin_liquidity": False,
            "spread_multiplier": 1.15,
            "whipsaw_prior_boost": 4.0,
            "label": "24/7 Crypto Liquidity",
        }

    if outside_rth:
        return {
            "session": "EXTENDED_HOURS_RTH_OFF",
            "is_thin_liquidity": True,
            "spread_multiplier": 1.75,
            "whipsaw_prior_boost": 10.0,
            "label": "Extended Hours (Pre/Post-Market · Thin Book Guard)",
        }

    return {
        "session": "REGULAR_TRADING_HOURS",
        "is_thin_liquidity": False,
        "spread_multiplier": 1.0,
        "whipsaw_prior_boost": 0.0,
        "label": "Regular Trading Hours (NYSE/NASDAQ)",
    }
