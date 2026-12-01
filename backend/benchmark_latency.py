"""
Deterministic Latency & Throughput Benchmark for ShieldOrder v5.1 Pre-Trade Sidecar.
Measures real p50 / p95 / p99 / max evaluation latency (ms) and throughput (orders/sec)
for the critical-path pipeline:
  1. 7-Signal Microstructure Toxicity Scoring (`evaluate_toxicity_at_index`)
  2. Tail-Precision 3-Zone Routing (`is_tail_precision_dangerous` + `resolve_execution_zone`)
  3. Canonical MiFID II SHA-256 Audit Receipt Generation (`build_mifid_audit_receipt`)
"""

from __future__ import annotations
import math
import time
from typing import List

from engine import (
    Candle,
    RiskRules,
    build_mifid_audit_receipt,
    evaluate_toxicity_at_index,
    is_tail_precision_dangerous,
    resolve_execution_zone,
)


def _synthetic_crash_window(n: int = 40) -> List[Candle]:
    candles: List[Candle] = []
    px = 140.0
    bench = 500.0
    base_ts = 1737900000
    for i in range(n):
        if i < n - 3:
            drift = 0.001 if i % 2 == 0 else -0.0008
            vol = 1_200_000.0
        else:
            drift = -0.032
            vol = 4_800_000.0
        nxt = px * (1.0 + drift)
        hi = max(px, nxt) * 1.004
        lo = min(px, nxt) * 0.994
        candles.append(
            Candle(
                timestamp=base_ts + i * 300,
                open=round(px, 2),
                high=round(hi, 2),
                low=round(lo, 2),
                close=round(nxt, 2),
                volume=vol,
                benchmark_close=round(bench * (1.0 - 0.002 * (i >= n - 3)), 2),
            )
        )
        px = nxt
    return candles


def _pct(sorted_vals: List[float], q: float) -> float:
    pos = (len(sorted_vals) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def run_benchmark(iterations: int = 5000) -> dict:
    candles = _synthetic_crash_window(40)
    rules = RiskRules(toxicity_threshold=75.0)
    eval_px = candles[-1].low
    idx = len(candles) - 1

    # Warm-up
    for _ in range(100):
        m = evaluate_toxicity_at_index(candles, idx, eval_px, 5, rules, side="BUY", spread_bps=8.5)
        dang = is_tail_precision_dangerous(m, rules, "AUTO_SIGMA", True)
        zone = resolve_execution_zone(m, rules, dang)
        build_mifid_audit_receipt("NVDA", "BUY", eval_px, 10.0, "ADAPTIVE_AUTO", zone, rules, m, 95.5, 0.0, zone)

    lat_ms: List[float] = []
    t_total_start = time.perf_counter()
    for _ in range(iterations):
        t0 = time.perf_counter_ns()
        m = evaluate_toxicity_at_index(candles, idx, eval_px, 5, rules, side="BUY", spread_bps=8.5)
        dang = is_tail_precision_dangerous(m, rules, "AUTO_SIGMA", True)
        zone = resolve_execution_zone(m, rules, dang)
        build_mifid_audit_receipt("NVDA", "BUY", eval_px, 10.0, "ADAPTIVE_AUTO", zone, rules, m, 95.5, 0.0, zone)
        t1 = time.perf_counter_ns()
        lat_ms.append((t1 - t0) / 1_000_000.0)
    total_sec = time.perf_counter() - t_total_start

    lat_ms.sort()
    summary = {
        "iterations": iterations,
        "p50_ms": round(_pct(lat_ms, 0.50), 4),
        "p95_ms": round(_pct(lat_ms, 0.95), 4),
        "p99_ms": round(_pct(lat_ms, 0.99), 4),
        "mean_ms": round(sum(lat_ms) / len(lat_ms), 4),
        "throughput_orders_per_sec": int(round(iterations / max(1e-6, total_sec))),
    }
    return summary


if __name__ == "__main__":
    res = run_benchmark(5000)
    print("=== ShieldOrder v5.1 Pre-Trade Sidecar Latency Benchmark (Single Core Python) ===")
    print(f"Iterations : {res['iterations']:,}")
    print(f"Mean       : {res['mean_ms']:.4f} ms")
    print(f"p50        : {res['p50_ms']:.4f} ms")
    print(f"p95        : {res['p95_ms']:.4f} ms")
    print(f"p99        : {res['p99_ms']:.4f} ms")
    print(f"Throughput : {res['throughput_orders_per_sec']:,} evaluations/sec (single thread)")
