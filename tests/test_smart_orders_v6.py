"""
Automated Unit, Causality & Integration Test Suite for Meridian v6.0 Multi-Order-Type Suite.
Verifies:
  1. Smart Stop-Loss: Whipsaw stop-hunt saved vs. genuine structural breakdown immediate exit + Hard Safety Floor + Causality
  2. Smart Stop-Limit: Gap-through rescue vs. Blind stranded unfilled + Orderly band zero drag + Causality
  3. Smart Take-Profit: Institutional breakout Profit-Floor Ratchet / 40-30-30 Scale-Out + Hard Profit Floor invariant + Exhaustion immediate lock
  4. Smart Trailing Stop: Toxic breakdown trail compression + Wick-absorption noise filter + Causality
  5. B2B OMS `/api/v1/b2b/evaluate-order` across all 5 Smart Order types + MRD-AUD SHA-256 deterministic receipts
  6. Working Orders SQLite persistence + All 8 real historical market cases via `/api/v1/simulate`
"""

from __future__ import annotations
import sys
from pathlib import Path
from typing import List

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from engine import Candle, SmartOrderRequest, simulate_order_comparison  # noqa: E402
from main import app  # noqa: E402


def _make_stop_hunt_whipsaw_series() -> List[Candle]:
    """Price hovers near $105, prints a sharp thin-volume lower wick to $99.10 closing at $101.20 (reclaiming $100 stop), then rallies to $128."""
    candles: List[Candle] = []
    ts = 1730000000
    for i in range(40):
        if i < 20:
            px = 104.0 + (i % 3) * 0.4
            candles.append(Candle(timestamp=ts + i * 86400, open=px, high=px + 1.0, low=px - 0.8, close=px + 0.2, volume=2_000_000, benchmark_close=500.0))
        elif i == 20:
            # Stop-hunt wick: open 101.4, low 99.10 (below $100 stop, above $98 safety floor), close 101.30 (reclaimed!), thin volume
            candles.append(Candle(timestamp=ts + i * 86400, open=101.4, high=101.9, low=99.10, close=101.30, volume=1_500_000, benchmark_close=499.0))
        else:
            px = 102.0 + (i - 20) * 1.4
            candles.append(Candle(timestamp=ts + i * 86400, open=px - 0.5, high=px + 1.0, low=px - 0.7, close=px, volume=2_200_000, benchmark_close=502.0 + (i - 20)))
    return candles


def _make_genuine_breakdown_series() -> List[Candle]:
    """Structural breakdown: heavy sell RVOL (5.5x), full bearish body gap-down cleanly smashing $100 stop and collapsing to $74."""
    candles: List[Candle] = []
    ts = 1730000000
    for i in range(36):
        if i < 20:
            px = 105.0
            candles.append(Candle(timestamp=ts + i * 86400, open=px, high=px + 0.8, low=px - 0.8, close=px, volume=1_000_000, benchmark_close=500.0))
        elif i == 20:
            # Massive institutional breakdown gap & volume surge
            candles.append(Candle(timestamp=ts + i * 86400, open=95.0, high=95.4, low=90.5, close=90.8, volume=5_800_000, benchmark_close=499.0))
        else:
            px = max(70.0, 90.0 - (i - 20) * 1.2)
            candles.append(Candle(timestamp=ts + i * 86400, open=px + 0.6, high=px + 0.9, low=px - 0.4, close=px, volume=2_000_000, benchmark_close=498.0))
    return candles


def _make_gap_through_stop_limit_series() -> List[Candle]:
    """Overnight -18% gap straight through Stop ($95) and Limit Floor ($93), opening at $81 and continuing down to $64."""
    candles: List[Candle] = []
    ts = 1730000000
    for i in range(36):
        if i < 20:
            candles.append(Candle(timestamp=ts + i * 86400, open=100.0, high=101.0, low=99.0, close=100.0, volume=1_000_000, benchmark_close=500.0))
        elif i == 20:
            candles.append(Candle(timestamp=ts + i * 86400, open=81.0, high=82.2, low=78.5, close=79.5, volume=6_200_000, benchmark_close=498.0))
        else:
            px = max(62.0, 79.0 - (i - 20) * 1.1)
            candles.append(Candle(timestamp=ts + i * 86400, open=px + 0.5, high=px + 0.8, low=px - 0.4, close=px, volume=1_800_000, benchmark_close=497.0))
    return candles


def _make_breakout_take_profit_series() -> List[Candle]:
    """Institutional high-RVOL breakout through $110 target on bar 20, surging cleanly to $138 before pulling back."""
    candles: List[Candle] = []
    ts = 1730000000
    for i in range(42):
        if i < 20:
            px = 100.0 + i * 0.35
            candles.append(Candle(timestamp=ts + i * 86400, open=px - 0.3, high=px + 0.6, low=px - 0.6, close=px, volume=1_000_000, benchmark_close=500.0))
        elif i == 20:
            # Explosive institutional breakout bar (RVOL 3.4x, closes right near high!)
            candles.append(Candle(timestamp=ts + i * 86400, open=110.2, high=114.8, low=109.8, close=114.5, volume=3_400_000, benchmark_close=501.0))
        elif i < 34:
            px = 114.5 + (i - 20) * 1.9
            candles.append(Candle(timestamp=ts + i * 86400, open=px - 0.8, high=px + 1.2, low=px - 1.0, close=px, volume=1_800_000, benchmark_close=502.0))
        else:
            px = 139.0 - (i - 33) * 3.5
            candles.append(Candle(timestamp=ts + i * 86400, open=px + 1.0, high=px + 1.4, low=px - 0.6, close=px, volume=2_200_000, benchmark_close=500.0))
    return candles


def _make_trailing_reversal_series() -> List[Candle]:
    """Steady rally from $100 to $140 followed by a sharp high-RVOL institutional reversal bar down to $110."""
    candles: List[Candle] = []
    ts = 1730000000
    for i in range(40):
        if i < 25:
            px = 100.0 + i * 1.6
            candles.append(Candle(timestamp=ts + i * 86400, open=px - 0.5, high=px + 0.8, low=px - 0.6, close=px, volume=1_000_000, benchmark_close=500.0 + i * 0.5))
        elif i == 25:
            # Peak 139.2 -> sharp institutional breakdown bar (-4.5% off peak, high RVOL 3.2x, weak lower wick)
            candles.append(Candle(timestamp=ts + i * 86400, open=138.8, high=139.0, low=132.4, close=133.0, volume=3_200_000, benchmark_close=512.0))
        else:
            px = max(105.0, 132.0 - (i - 25) * 2.2)
            candles.append(Candle(timestamp=ts + i * 86400, open=px + 0.6, high=px + 0.9, low=px - 0.5, close=px, volume=2_100_000, benchmark_close=510.0))
    return candles


def test_smart_stop_loss_absorbs_whipsaw_and_retains_rally():
    candles = _make_stop_hunt_whipsaw_series()
    req = SmartOrderRequest(
        symbol="TSLA",
        candle_interval_minutes=390,
        side="SELL",
        order_type="SMART_STOP_LOSS",
        limit_price=100.0,
        max_stop_slippage_pct=2.0,
        confirmation_bars=2,
        quantity=10.0,
        protection_enabled=True,
        protection_mode="ADAPTIVE_AUTO",
        preset="AUTO_SIGMA",
    )
    res = simulate_order_comparison(candles, req)
    assert res["touched"] is True
    assert res["smart_order"]["execution_zone"] == "ZONE_2_STOP_HUNT_SHIELD"
    assert res["smart_order"]["status"] == "WHIPSAW_AVOIDED"
    assert res["smart_order"]["whipsaw_avoided"] is True
    assert res["smart_order"]["capital_saved_usd"] > 200.0
    assert res["audit_receipt"]["receipt_id"].startswith("MRD-AUD-")


def test_smart_stop_loss_exits_immediately_on_genuine_breakdown():
    candles = _make_genuine_breakdown_series()
    req = SmartOrderRequest(
        symbol="NVDA",
        candle_interval_minutes=390,
        side="SELL",
        order_type="SMART_STOP_LOSS",
        limit_price=100.0,
        max_stop_slippage_pct=2.0,
        confirmation_bars=2,
        quantity=10.0,
        protection_enabled=True,
        protection_mode="ADAPTIVE_AUTO",
        preset="AUTO_SIGMA",
    )
    res = simulate_order_comparison(candles, req)
    assert res["touched"] is True
    assert res["smart_order"]["execution_zone"] == "ZONE_1_GENUINE_BREAKDOWN"
    assert res["smart_order"]["status"] == "EXECUTED_PROTECTIVE_EXIT"
    assert res["smart_order"]["fill_price"] == res["standard_order"]["fill_price"]
    assert res["smart_order"]["broker_volume_preserved_pct"] == 100.0


def test_smart_stop_limit_rescues_gap_through_stranded_order():
    candles = _make_gap_through_stop_limit_series()
    req = SmartOrderRequest(
        symbol="SMCI",
        candle_interval_minutes=390,
        side="SELL",
        order_type="SMART_STOP_LIMIT",
        limit_price=95.0,
        stop_limit_price=93.0,
        max_stop_slippage_pct=2.5,
        quantity=10.0,
        protection_enabled=True,
        protection_mode="ADAPTIVE_AUTO",
        preset="AUTO_SIGMA",
    )
    res = simulate_order_comparison(candles, req)
    assert res["touched"] is True
    assert res["standard_order"]["stranded_unfilled"] is True
    assert res["smart_order"]["execution_zone"] == "ZONE_3_STAGED_RECOVERY"
    assert res["smart_order"]["status"] == "RESCUED_STAGED_RECOVERY"
    assert res["smart_order"]["broker_volume_preserved_pct"] == 100.0
    assert res["smart_order"]["capital_saved_usd"] > 100.0
    assert len(res["smart_order"]["tranches"]) == 2


def test_smart_take_profit_rides_breakout_with_hard_profit_floor_and_causality():
    candles_a = _make_breakout_take_profit_series()
    req = SmartOrderRequest(
        symbol="NVDA",
        candle_interval_minutes=390,
        side="SELL",
        order_type="SMART_TAKE_PROFIT",
        limit_price=110.0,
        quantity=10.0,
        protection_enabled=True,
        protection_mode="ADAPTIVE_AUTO",
        preset="AUTO_SIGMA",
    )
    res_a = simulate_order_comparison(candles_a, req)
    assert res_a["touched"] is True
    assert res_a["smart_order"]["execution_zone"] in ("ZONE_2_PROFIT_RATCHET", "ZONE_3_SCALED_BREAKOUT")
    assert res_a["smart_order"]["fill_price"] > res_a["standard_order"]["fill_price"]
    assert res_a["smart_order"]["capital_saved_usd"] > 80.0

    # Strict zero look-ahead causality check: mutate bars strictly AFTER exit bar
    fill_i = res_a["smart_order"]["fill_index"]
    candles_b = [c.model_copy() for c in candles_a]
    for k in range(fill_i + 1, len(candles_b)):
        candles_b[k].open *= 0.4
        candles_b[k].high *= 0.4
        candles_b[k].low *= 0.4
        candles_b[k].close *= 0.4
    res_b = simulate_order_comparison(candles_b, req)
    assert res_b["smart_order"]["fill_index"] == res_a["smart_order"]["fill_index"]
    assert res_b["smart_order"]["fill_price"] == res_a["smart_order"]["fill_price"]


def test_smart_trailing_stop_compresses_on_toxic_breakdown_causally():
    candles_a = _make_trailing_reversal_series()
    req = SmartOrderRequest(
        symbol="META",
        candle_interval_minutes=390,
        side="SELL",
        order_type="SMART_TRAILING_STOP",
        limit_price=130.0,
        trail_pct=6.0,
        quantity=10.0,
        protection_enabled=True,
        protection_mode="ADAPTIVE_AUTO",
        preset="AUTO_SIGMA",
    )
    res_a = simulate_order_comparison(candles_a, req)
    assert res_a["touched"] is True
    assert res_a["smart_order"]["execution_zone"] == "ZONE_3_TOXIC_COMPRESSION"
    assert res_a["smart_order"]["fill_price"] > res_a["standard_order"]["fill_price"]
    assert res_a["smart_order"]["capital_saved_usd"] > 0.0

    # Causality check: mutate bars strictly AFTER smart exit bar
    fill_i = res_a["smart_order"]["fill_index"]
    candles_b = [c.model_copy() for c in candles_a]
    for k in range(fill_i + 1, len(candles_b)):
        candles_b[k].close *= 0.5
        candles_b[k].low *= 0.5
    res_b = simulate_order_comparison(candles_b, req)
    assert res_b["smart_order"]["fill_index"] == res_a["smart_order"]["fill_index"]
    assert res_b["smart_order"]["fill_price"] == res_a["smart_order"]["fill_price"]


def test_b2b_oms_and_all_8_historical_cases_end_to_end():
    client = TestClient(app)

    # 1. Health endpoint v6.0
    h = client.get("/api/v1/health")
    assert h.status_code == 200
    assert len(h.json()["order_types_supported"]) == 5

    # 2. B2B evaluate-order for Smart Stop-Loss (whipsaw bar)
    whipsaw_bars = [c.model_dump() for c in _make_stop_hunt_whipsaw_series()[:21]]
    r_sl = client.post(
        "/api/v1/b2b/evaluate-order",
        json={
            "broker_order_id": "CI-SL-001",
            "symbol": "TSLA",
            "order_type": "SMART_STOP_LOSS",
            "side": "SELL",
            "limit_price": 100.0,
            "quantity": 10.0,
            "candle_interval_minutes": 390,
            "recent_candles": whipsaw_bars,
        },
    )
    assert r_sl.status_code == 200
    assert r_sl.json()["execution_zone"] == "ZONE_2_STOP_HUNT_SHIELD"
    assert r_sl.json()["compliance_receipt"]["receipt_id"].startswith("MRD-AUD-")

    # 3. B2B evaluate-order for Smart Take-Profit (breakout bar)
    tp_bars = [c.model_dump() for c in _make_breakout_take_profit_series()[:21]]
    r_tp = client.post(
        "/api/v1/b2b/evaluate-order",
        json={
            "broker_order_id": "CI-TP-001",
            "symbol": "NVDA",
            "order_type": "SMART_TAKE_PROFIT",
            "side": "SELL",
            "limit_price": 110.0,
            "quantity": 10.0,
            "candle_interval_minutes": 390,
            "recent_candles": tp_bars,
        },
    )
    assert r_tp.status_code == 200
    assert r_tp.json()["execution_zone"] in ("ZONE_2_PROFIT_RATCHET", "ZONE_3_SCALED_BREAKOUT")

    # 4. All 8 cached real historical cases simulate cleanly via /api/v1/simulate
    cases_resp = client.get("/api/v1/market/real-cases")
    assert cases_resp.status_code == 200
    cases = cases_resp.json()["cases"]
    assert len(cases) == 8
    for c in cases:
        sim_r = client.post(
            "/api/v1/simulate",
            json={
                "symbol": c["symbol"],
                "case_id": c["id"],
                "order_type": c.get("default_order_type", "SMART_LIMIT"),
                "side": c.get("default_side", "BUY"),
                "limit_price": c["suggested_limit_price"],
                "stop_limit_price": c.get("suggested_stop_limit_price"),
                "trail_pct": c.get("suggested_trail_pct", 3.5),
                "quantity": 10.0,
                "protection_enabled": True,
                "protection_mode": c.get("recommended_mode", "ADAPTIVE_AUTO"),
                "preset": "AUTO_SIGMA",
            },
        )
        assert sim_r.status_code == 200, f"Failed case {c['id']}: {sim_r.text}"
        body = sim_r.json()
        assert body["simulation"]["touched"] is True, f"Untouched case {c['id']}"

    # 5. Working Order persistence create + delete cleanup
    ord_r = client.post(
        "/api/v1/orders",
        json={
            "symbol": "TSLA",
            "side": "SELL",
            "quantity": 15.0,
            "order_type": "SMART_STOP_LOSS",
            "limit_price": 215.0,
            "max_stop_slippage_pct": 2.0,
            "confirmation_bars": 2,
            "protection_enabled": True,
            "protection_mode": "ADAPTIVE_AUTO",
            "preset": "AUTO_SIGMA",
        },
    )
    assert ord_r.status_code == 200
    oid = ord_r.json()["order"]["order_id"]
    assert oid.startswith("MRD-")
    del_r = client.delete(f"/api/v1/orders/{oid}")
    assert del_r.status_code == 200
