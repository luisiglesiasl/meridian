"""
Meridian v7.0 · Comprehensive Causality, Order-Specific Microstructure, Smart Bracket OCO,
Macro/Outside-RTH Guard, Live Portfolio Sync, and Multi-Order Empirical Suite Test Suite.
"""

from __future__ import annotations
import copy
import sys
from pathlib import Path

ROOT_BACKEND = Path(__file__).resolve().parent.parent / "backend"
if str(ROOT_BACKEND) not in sys.path:
    sys.path.insert(0, str(ROOT_BACKEND))

from fastapi.testclient import TestClient

from engine import Candle, RiskRules, SmartOrderRequest, simulate_order_comparison, compute_atr
from smart_orders_engine import (
    compute_kaufman_er,
    compute_clv,
    compute_vol_regime_ratio,
    compute_amihud_illiquidity_ratio,
)
from catalyst_calendar import detect_macro_catalyst, evaluate_session_liquidity_regime
from main import app


def _make_bracket_series() -> list[Candle]:
    """
    Deterministic 34-bar series for Smart Bracket OCO testing:
      - Bars 0..14: Calm uptrend around $104-$106
      - Bar 15: Clean dip to Entry Limit $100.00 (fills Entry cleanly)
      - Bar 18: Low-volume stop-hunt wick dipping to $95.60 (breaks Stop $96.00) and reclaiming close @ $99.50!
      - Bars 19..24: Strong institutional breakout surging past Take-Profit $108.00 to $119.00 on high RVOL!
      - Bars 25..33: Gradual pullback to $114.00
    """
    base_ts = 1727740800
    bars: list[Candle] = []
    for i in range(15):
        px = 104.5 + (i % 3) * 0.4
        bars.append(Candle(timestamp=base_ts + i * 86400, open=px, high=px + 0.9, low=px - 0.8, close=px + 0.1, volume=1_000_000, benchmark_close=480.0))

    # Bar 15: Orderly pullback to Entry Limit $100.00
    bars.append(Candle(timestamp=base_ts + 15 * 86400, open=101.2, high=101.5, low=99.8, close=100.4, volume=1_050_000, benchmark_close=478.0))
    # Bar 16..17: Consolidation
    bars.append(Candle(timestamp=base_ts + 16 * 86400, open=100.4, high=101.2, low=99.6, close=100.5, volume=980_000, benchmark_close=479.0))
    bars.append(Candle(timestamp=base_ts + 17 * 86400, open=100.5, high=101.0, low=99.2, close=100.1, volume=950_000, benchmark_close=479.5))
    # Bar 18: Classic stop-hunt sweep below $96.00 (low $95.60, above $94.08 hard floor), thin RVOL 0.75x, strong lower defense wick, closes @ $99.50!
    bars.append(Candle(timestamp=base_ts + 18 * 86400, open=99.8, high=100.1, low=95.6, close=99.5, volume=750_000, benchmark_close=479.0))
    # Bars 19..21: Reclaim and build
    bars.append(Candle(timestamp=base_ts + 19 * 86400, open=99.6, high=103.5, low=99.4, close=103.2, volume=1_400_000, benchmark_close=481.0))
    bars.append(Candle(timestamp=base_ts + 20 * 86400, open=103.3, high=106.4, low=102.9, close=106.0, volume=1_650_000, benchmark_close=482.0))
    # Bar 21: Institutional breakout surging through Take-Profit $108.00 (RVOL 2.4x, CLV +0.92!)
    bars.append(Candle(timestamp=base_ts + 21 * 86400, open=106.4, high=110.2, low=106.2, close=110.0, volume=2_450_000, benchmark_close=483.0))
    # Bars 22..25: Breakout extension to $119.50
    for k, (o, h, l, cl) in enumerate([
        (110.2, 114.5, 110.0, 114.1),
        (114.3, 117.8, 113.9, 117.4),
        (117.5, 119.8, 116.8, 119.2),
        (119.0, 119.5, 112.0, 112.4),
    ], start=22):
        bars.append(Candle(timestamp=base_ts + k * 86400, open=o, high=h, low=l, close=cl, volume=1_800_000, benchmark_close=484.0))
    # Bars 26..33: Calm finish
    for k in range(26, 34):
        bars.append(Candle(timestamp=base_ts + k * 86400, open=113.0, high=114.0, low=112.0, close=113.2, volume=1_000_000, benchmark_close=484.0))
    return bars


def test_causal_microstructure_calculators_zero_lookahead():
    """Mutating future bars after idx must never alter ER, CLV, VolRegime, or Amihud ratio at idx."""
    bars = _make_bracket_series()
    idx = 20
    er_a = compute_kaufman_er(bars, idx, period=10)
    clv_a = compute_clv(bars[idx], bullish_dir=True)
    vr_a = compute_vol_regime_ratio(bars, idx, compute_atr)
    am_a = compute_amihud_illiquidity_ratio(bars, idx)

    mutated = copy.deepcopy(bars)
    for j in range(idx + 1, len(mutated)):
        mutated[j].open = 500.0
        mutated[j].high = 600.0
        mutated[j].low = 10.0
        mutated[j].close = 15.0
        mutated[j].volume = 99_999_999

    assert compute_kaufman_er(mutated, idx, period=10) == er_a
    assert compute_clv(mutated[idx], bullish_dir=True) == clv_a
    assert compute_vol_regime_ratio(mutated, idx, compute_atr) == vr_a
    assert compute_amihud_illiquidity_ratio(mutated, idx) == am_a
    assert 0.0 <= er_a <= 1.0
    assert -1.0 <= clv_a <= 1.0
    assert vr_a > 0.0
    assert am_a > 0.0


def test_macro_catalyst_and_extended_hours_liquidity_guards():
    """Verify deterministic detection of FOMC/CPI/NFP/Quad Witching and Outside-RTH thin-book widening."""
    # 2026-03-18 14:30 UTC -> FOMC Decision Day
    fomc_ts = 1773844200
    fomc = detect_macro_catalyst(fomc_ts)
    assert fomc["active"] is True
    assert fomc["primary_event"] == "FOMC"
    assert fomc["spread_multiplier"] >= 1.5

    # 2026-01-02 15:00 UTC -> First Friday of Jan 2026 -> US Non-Farm Payrolls (NFP)
    nfp_ts = 1767366000
    nfp = detect_macro_catalyst(nfp_ts)
    assert nfp["active"] is True
    assert nfp["primary_event"] == "NFP"

    # Extended-hours Outside RTH guard on US equity vs 24/7 crypto
    ext_eq = evaluate_session_liquidity_regime(fomc_ts, outside_rth=True, symbol="NVDA")
    assert ext_eq["is_thin_liquidity"] is True
    assert ext_eq["spread_multiplier"] > 1.2

    rth_eq = evaluate_session_liquidity_regime(fomc_ts, outside_rth=False, symbol="NVDA")
    assert rth_eq["is_thin_liquidity"] is False

    crypto_247 = evaluate_session_liquidity_regime(fomc_ts, outside_rth=True, symbol="BTC-USD")
    assert crypto_247["session"] == "CRYPTO_24X7"


def test_smart_bracket_full_3_leg_lifecycle_and_strict_causality():
    """
    Blind Bracket gets stopped out by the bar-18 stop-hunt at $96.00 (-1.0R).
    Meridian Smart Bracket absorbs the stop-hunt on Leg 2 and rides the breakout on Leg 3 above $108.00!
    """
    bars = _make_bracket_series()
    req = SmartOrderRequest(
        symbol="TEST",
        candle_interval_minutes=390,
        side="BUY",
        order_type="SMART_BRACKET",
        limit_price=100.0,
        bracket_stop_price=96.0,
        bracket_take_profit_price=108.0,
        max_stop_slippage_pct=2.0,
        confirmation_bars=2,
        quantity=10.0,
        protection_enabled=True,
        protection_mode="ADAPTIVE_AUTO",
        preset="AUTO_SIGMA",
    )
    res = simulate_order_comparison(bars, req)
    assert res["touched"] is True
    assert res["order_type"] == "SMART_BRACKET"
    assert res["standard_order"]["fill_price"] == 96.0  # Blind Bracket stopped out at $96.00
    assert res["standard_order"]["final_pnl_usd"] < 0  # Blind Bracket negative PnL
    assert res["smart_order"]["final_pnl_usd"] > 80.0  # Smart Bracket survived stop-hunt & exited above TP!
    assert res["smart_order"]["capital_saved_usd"] > 100.0
    assert res["order_telemetry"]["whipsaws_survived"] >= 1
    assert res["order_telemetry"]["smart_r_multiple"] > 2.0
    assert len(res["order_metrics_profile"]) == 6
    assert res["audit_receipt"]["receipt_id"].startswith("MRD-AUD-")

    # Causality check: mutate bars AFTER the smart exit index -> smart exit price must not change!
    exit_idx = res["smart_order"]["fill_index"]
    mutated = copy.deepcopy(bars)
    for j in range(exit_idx + 1, len(mutated)):
        mutated[j].open = 5.0
        mutated[j].high = 6.0
        mutated[j].low = 4.0
        mutated[j].close = 4.5
    res_mut = simulate_order_comparison(mutated, req)
    assert res_mut["smart_order"]["fill_index"] == exit_idx
    assert res_mut["smart_order"]["fill_price"] == res["smart_order"]["fill_price"]


def test_order_metrics_profile_present_across_all_6_order_types():
    """Every single one of the 6 Smart Order types emits a tailored 6-metric order_metrics_profile."""
    bars = _make_bracket_series()
    configs = [
        ("SMART_LIMIT", "BUY", 100.0, None, None, None),
        ("SMART_STOP_LOSS", "SELL", 96.0, None, None, None),
        ("SMART_STOP_LIMIT", "SELL", 96.0, 95.0, None, None),
        ("SMART_TAKE_PROFIT", "SELL", 108.0, None, None, None),
        ("SMART_TRAILING_STOP", "SELL", 98.0, None, None, None),
        ("SMART_BRACKET", "BUY", 100.0, None, 96.0, 108.0),
    ]
    for ot, side, trig, sl_lim, br_sl, br_tp in configs:
        req = SmartOrderRequest(
            symbol="TEST",
            candle_interval_minutes=390,
            side=side,
            order_type=ot,
            limit_price=trig,
            stop_limit_price=sl_lim,
            bracket_stop_price=br_sl,
            bracket_take_profit_price=br_tp,
            trail_pct=4.5,
            quantity=10.0,
            protection_enabled=True,
            protection_mode="ADAPTIVE_AUTO",
            preset="AUTO_SIGMA",
        )
        res = simulate_order_comparison(bars, req)
        assert res["touched"] is True, f"{ot} did not trigger"
        prof = res.get("order_metrics_profile")
        assert isinstance(prof, list) and len(prof) == 6, f"{ot} missing 6-metric profile"
        for item in prof:
            assert {"key", "name", "value", "threshold", "status", "rationale"}.issubset(item.keys())


def test_v7_api_endpoints_and_all_9_historical_cases():
    client = TestClient(app)

    # 1. Health v7.0
    h = client.get("/api/v1/health")
    assert h.status_code == 200
    hj = h.json()
    assert hj["service"] == "Meridian v7.0"
    assert len(hj["order_types_supported"]) == 6
    assert "SMART_BRACKET" in hj["order_types_supported"]
    assert hj["macro_catalyst_calendar_ready"] is True

    # 2. Macro Catalysts & Outside RTH endpoint
    cat = client.get("/api/v1/market/catalysts?symbol=NVDA&outside_rth=true")
    assert cat.status_code == 200
    assert cat.json()["session_regime"]["is_thin_liquidity"] is True

    # 3. B2B OMS Sidecar for SMART_BRACKET
    bars = [c.model_dump() for c in _make_bracket_series()[:16]]
    r_br = client.post(
        "/api/v1/b2b/evaluate-order",
        json={
            "broker_order_id": "CI-BR-001",
            "symbol": "TSLA",
            "order_type": "SMART_BRACKET",
            "side": "BUY",
            "limit_price": 221.0,
            "bracket_stop_price": 215.5,
            "bracket_take_profit_price": 260.0,
            "quantity": 10.0,
            "candle_interval_minutes": 390,
            "outside_rth": True,
            "recent_candles": bars,
        },
    )
    assert r_br.status_code == 200
    assert r_br.json()["order_type"] == "SMART_BRACKET"
    assert r_br.json()["order_telemetry"]["planned_rr"] > 5.0
    assert r_br.json()["compliance_receipt"]["receipt_id"].startswith("MRD-AUD-")

    # 4. Multi-order suite benchmark latest endpoint responds cleanly (not double-nested)
    suite_latest = client.get("/api/v1/benchmark/suite-latest")
    assert suite_latest.status_code == 200
    sj = suite_latest.json()
    assert "has_data" in sj
    if sj["has_data"]:
        assert isinstance(sj["summary"].get("order_type_results"), list)
        assert len(sj["summary"]["order_type_results"]) >= 5

    # 4B. Live portfolio mark-to-market sync returns 200 and updates holdings cleanly
    sync_r = client.post("/api/v1/portfolio/sync-prices")
    assert sync_r.status_code == 200
    sync_j = sync_r.json()
    assert sync_j["synced_count"] >= 1
    assert isinstance(sync_j["portfolio"]["holdings"], list)

    # 5. Simulate all 9 cached historical cases (including tsla_bracket + outside_rth)
    cases = client.get("/api/v1/market/real-cases").json()["cases"]
    assert len(cases) == 9
    for c in cases:
        sim_r = client.post(
            "/api/v1/simulate",
            json={
                "symbol": c["symbol"],
                "timeframe": "1d",
                "case_id": c["id"],
                "order_type": c["default_order_type"],
                "side": c["default_side"],
                "limit_price": c["suggested_limit_price"],
                "stop_limit_price": c.get("suggested_stop_limit_price"),
                "bracket_stop_price": c.get("suggested_bracket_stop_price"),
                "bracket_take_profit_price": c.get("suggested_bracket_take_profit_price"),
                "trail_pct": c.get("suggested_trail_pct", 3.5),
                "quantity": 10.0,
                "outside_rth": c["id"] == "tsla_bracket",
                "protection_enabled": True,
                "protection_mode": c.get("recommended_mode", "ADAPTIVE_AUTO"),
                "preset": "AUTO_SIGMA",
            },
        )
        assert sim_r.status_code == 200, f"Case {c['id']} failed"
        body = sim_r.json()
        assert body["simulation"]["touched"] is True, f"Case {c['id']} did not trigger"
        assert len(body["simulation"].get("order_metrics_profile", [])) == 6, f"Case {c['id']} missing 6-metric profile"
        assert body["simulation"]["audit_receipt"]["receipt_id"].startswith("MRD-AUD-")
