"""
Automated Unit & Integration Test Suite for ShieldOrder v5.1.
Verifies:
  1. Tail-Precision 3-Zone Routing (Zone 1 Safe, Zone 2 Trailing Floor Flex, Zone 3 Metric Tranches 30/35/35)
  2. Strict Zero Look-Ahead Causality (Trailing Floor & Metric-Gated Tranches never peek into future bars)
  3. Integer 30/35/35 Tranche Allocation Invariants
  4. Deterministic SHA-256 MiFID II Art. 27 Compliance Receipts
  5. Broker Economics Model (99.64% Global Volume Preservation at 100% adaptive adoption)
  6. Pre-Trade OMS API Endpoints (`/api/v1/b2b/evaluate-order`, `/api/v1/b2b/roi-estimate`, `/api/v1/portfolio/impact`)
"""

from __future__ import annotations
import sys
from pathlib import Path
from typing import List

from fastapi.testclient import TestClient

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from alpaca_bridge import _split_tranche_quantities  # noqa: E402
from engine import (  # noqa: E402
    Candle,
    RiskRules,
    SmartOrderRequest,
    build_mifid_audit_receipt,
    evaluate_toxicity_at_index,
    is_tail_precision_dangerous,
    resolve_execution_zone,
    simulate_order_comparison,
)
from main import app  # noqa: E402


def _make_healthy_dip_series() -> List[Candle]:
    """Gentle 1.5% pullback with normal volume and low volatility -> must route to ZONE_1_SAFE."""
    candles: List[Candle] = []
    px = 100.0
    ts = 1730000000
    for i in range(35):
        if i < 20:
            nxt = px * 1.001
        elif i < 24:
            nxt = px * 0.995
        else:
            nxt = px * 1.004
        candles.append(
            Candle(
                timestamp=ts + i * 300,
                open=round(px, 2),
                high=round(max(px, nxt) * 1.002, 2),
                low=round(min(px, nxt) * 0.998, 2),
                close=round(nxt, 2),
                volume=1_000_000.0,
                benchmark_close=round(500.0 * (nxt / 100.0), 2),
            )
        )
        px = nxt
    return candles


def _make_structural_crash_series() -> List[Candle]:
    """Severe -11% opening gap + institutional volume surge -> must route to ZONE_3_METRIC_TRANCHES."""
    candles: List[Candle] = []
    px = 100.0
    ts = 1730000000
    for i in range(45):
        if i < 20:
            nxt = px * (1.001 if i % 2 == 0 else 0.999)
            candles.append(
                Candle(
                    timestamp=ts + i * 86400,
                    open=round(px, 2),
                    high=round(max(px, nxt) * 1.005, 2),
                    low=round(min(px, nxt) * 0.995, 2),
                    close=round(nxt, 2),
                    volume=1_000_000.0,
                    benchmark_close=500.0,
                )
            )
            px = nxt
        elif i == 20:
            # Structural -11% earnings gap crash
            gap_open = round(px * 0.89, 2)
            crash_close = round(px * 0.84, 2)
            candles.append(
                Candle(
                    timestamp=ts + i * 86400,
                    open=gap_open,
                    high=round(gap_open * 1.005, 2),
                    low=round(crash_close * 0.99, 2),
                    close=crash_close,
                    volume=6_500_000.0,
                    benchmark_close=498.0,
                )
            )
            px = crash_close
        elif i in (21, 22):
            # Continued sell-off
            nxt = round(px * 0.96, 2)
            candles.append(
                Candle(
                    timestamp=ts + i * 86400,
                    open=px,
                    high=round(px * 1.005, 2),
                    low=round(nxt * 0.99, 2),
                    close=nxt,
                    volume=3_800_000.0,
                    benchmark_close=497.0,
                )
            )
            px = nxt
        else:
            # Cooling & stabilization recovery
            nxt = round(px * 1.006, 2)
            candles.append(
                Candle(
                    timestamp=ts + i * 86400,
                    open=round(px * 0.999, 2),
                    high=round(nxt * 1.004, 2),
                    low=round(px * 0.997, 2),
                    close=nxt,
                    volume=1_050_000.0,
                    benchmark_close=502.0,
                )
            )
            px = nxt
    return candles


def test_zone_1_healthy_dip_executes_with_zero_drag():
    candles = _make_healthy_dip_series()
    req = SmartOrderRequest(
        symbol="AAPL",
        candle_interval_minutes=5,
        side="BUY",
        limit_price=100.5,
        quantity=10.0,
        protection_enabled=True,
        protection_mode="ADAPTIVE_AUTO",
        preset="AUTO_SIGMA",
    )
    res = simulate_order_comparison(candles, req)
    assert res["touched"] is True
    assert res["smart_order"]["execution_zone"] == "ZONE_1_SAFE"
    assert res["smart_order"]["status"] == "EXECUTED_SAFE"
    assert res["smart_order"]["broker_volume_preserved_pct"] == 100.0
    assert res["smart_order"]["fill_price"] == res["standard_order"]["fill_price"]


def test_zone_3_structural_crash_routes_to_metric_tranches_and_improves_entry():
    candles = _make_structural_crash_series()
    req = SmartOrderRequest(
        symbol="NVDA",
        candle_interval_minutes=1440,
        side="BUY",
        limit_price=95.0,
        quantity=10.0,
        protection_enabled=True,
        protection_mode="ADAPTIVE_AUTO",
        preset="AUTO_SIGMA",
    )
    res = simulate_order_comparison(candles, req)
    assert res["touched"] is True
    assert res["smart_order"]["execution_zone"] == "ZONE_3_METRIC_TRANCHES"
    assert res["smart_order"]["status"] == "EXECUTED_SMART_TRANCHES"
    assert len(res["smart_order"]["tranches"]) >= 1
    assert res["smart_order"]["fill_price"] < res["standard_order"]["fill_price"]
    assert res["smart_order"]["final_pnl_pct"] > res["standard_order"]["final_pnl_pct"]
    assert res["smart_order"]["broker_volume_preserved_pct"] > 0.0


def test_causal_trailing_floor_never_peeks_into_future_bars():
    """Altering bars strictly AFTER bar j must not change a Trailing Floor trigger on bar j."""
    candles_a = _make_structural_crash_series()
    candles_b = [c.model_copy() for c in candles_a]
    # Mutate far-future bars (index 35+) radically in candles_b
    for i in range(35, len(candles_b)):
        candles_b[i].close *= 0.5
        candles_b[i].low *= 0.5
        candles_b[i].high *= 0.5

    req = SmartOrderRequest(
        symbol="NVDA",
        candle_interval_minutes=1440,
        side="BUY",
        limit_price=95.0,
        quantity=10.0,
        protection_enabled=True,
        protection_mode="TRAILING_FLOOR",
        preset="MODERATE",
    )
    res_a = simulate_order_comparison(candles_a, req)
    res_b = simulate_order_comparison(candles_b, req)
    assert res_a["smart_order"]["fill_index"] == res_b["smart_order"]["fill_index"]
    assert res_a["smart_order"]["fill_price"] == res_b["smart_order"]["fill_price"]


def test_tranche_integer_splitter_preserves_exact_total_quantity():
    for qty in range(1, 101):
        parts = _split_tranche_quantities(qty)
        assert len(parts) == 3
        assert sum(parts) == qty
        if qty >= 3:
            assert all(p >= 1 for p in parts)


def test_mifid_sha256_receipt_is_deterministic():
    candles = _make_healthy_dip_series()
    rules = RiskRules(toxicity_threshold=75.0)
    m = evaluate_toxicity_at_index(candles, 22, 100.5, 5, rules, side="BUY")
    dang = is_tail_precision_dangerous(m, rules, "AUTO_SIGMA", True)
    zone = resolve_execution_zone(m, rules, dang)
    r1 = build_mifid_audit_receipt("AAPL", "BUY", 100.5, 10.0, "ADAPTIVE_AUTO", "EXECUTED_SAFE", rules, m, 100.0, 0.0, zone)
    r2 = build_mifid_audit_receipt("AAPL", "BUY", 100.5, 10.0, "ADAPTIVE_AUTO", "EXECUTED_SAFE", rules, m, 100.0, 0.0, zone)
    assert len(r1["deterministic_sha256"]) == 64
    assert r1["deterministic_sha256"] == r2["deterministic_sha256"]
    assert r1["receipt_id"] == r2["receipt_id"]


def test_b2b_api_endpoints_and_99_64_volume_preservation():
    client = TestClient(app)

    # 1. Broker ROI model at 100% adaptive adoption -> exact 99.64% global volume preserved
    roi_resp = client.post("/api/v1/b2b/roi-estimate", json={"pro_volume_mode_adoption_pct": 100.0})
    assert roi_resp.status_code == 200
    roi_data = roi_resp.json()
    assert abs(roi_data["kpis"]["overall_volume_preserved_pct"] - 99.64) < 0.02
    assert roi_data["kpis"]["total_broker_net_impact_musd"] > 2.0

    # 2. Pre-trade OMS evaluation endpoint (<1 ms deterministic)
    crash_candles = [c.model_dump() for c in _make_structural_crash_series()[:21]]
    eval_resp = client.post(
        "/api/v1/b2b/evaluate-order",
        json={
            "broker_order_id": "CI-TEST-001",
            "symbol": "NVDA",
            "side": "BUY",
            "limit_price": 95.0,
            "quantity": 10.0,
            "candle_interval_minutes": 1440,
            "preset": "AUTO_SIGMA",
            "protection_mode": "ADAPTIVE_AUTO",
            "recent_candles": crash_candles,
        },
    )
    assert eval_resp.status_code == 200
    ev = eval_resp.json()
    assert ev["execution_zone"] == "ZONE_3_METRIC_TRANCHES"
    assert ev["oms_action"] == "SMART_TRANCHES"
    assert ev["broker_volume_preserved_pct"] == 95.5
    assert len(ev["compliance_receipt"]["deterministic_sha256"]) == 64

    # 3. Portfolio pre-trade impact endpoint
    pf_resp = client.post(
        "/api/v1/portfolio/impact",
        json={"symbol": "NVDA", "side": "BUY", "quantity": 10, "limit_price": 135.0},
    )
    assert pf_resp.status_code == 200
    pf = pf_resp.json()
    assert 0 <= pf["fit_score"] <= 100
    assert "order_advisor" in pf
