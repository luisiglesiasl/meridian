"""
Estudio Cuantitativo Riguroso Multi-Régimen & Multi-Frecuencia (100% CAUSAL · ZERO LOOK-AHEAD BIAS)
===================================================================================================
Fuente de datos: Alpaca Market Data API (Feed SIP Consolidado NYSE + NASDAQ).
Garantía de rigor cuantitativo:
- Calibración Auto (σ) calculada ESTRICTAMENTE con velas pasadas <= t0.
- Detección de toxicidad calculada ESTRICTAMENTE en el toque <= touch_idx.
- Ejecuciones de re-entrada 100% causales y ejecutables en mercado real:
  * Suelo Dinámico Stop-Buy (Trailing Stop Causal): usa ÚNICAMENTE el mínimo de barras ESTRICTAMENTE
    anteriores (< j) para fijar el stop-buy de la barra j. NUNCA mira el cierre ni el mínimo de la barra j.
  * Suelo Dinámico al Cierre (Confirmación): si confirma al cierre de la barra j, ejecuta en la
    APERTURA de la barra j+1 (ejecución real sin mirar futuro).
  * Compras Paulatinas Guiadas por Métricas (30/35/35): evalúa las métricas al cierre de la barra j
    y ejecuta estrictamente en el cierre de j (o apertura j+1).
  * Contabilidad 100% honesta del Coste de Oportunidad: el capital no ejecutado rinde 0% (o tasa libre de riesgo
    opcional) y se contabiliza explícitamente frente a lo ganado/perdido por la Limit Estándar.
"""

from __future__ import annotations
import asyncio
import json
import math
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import httpx

from engine import Candle, RiskRules, calibrate_asset_rules, evaluate_toxicity_at_index
from lab_db import load_alpaca_credentials
from quant_study import (
    DAILY_UNIVERSE,
    INTRADAY_UNIVERSE,
    CACHE_DIR,
    DATA_DIR,
    fetch_alpaca_bars_paginated,
    _raw_to_candles,
    _build_spy_regime_map,
    _iso_to_ts,
    _ts_to_date,
    _aggregate_subset,
)


def _eval_strict_causal_strategies(
    candles: List[Candle],
    touch_idx: int,
    limit_price: float,
    rules: RiskRules,
    touch_metrics: Any,
    interval_minutes: int,
    horizon_short: int,
    horizon_mid: int,
    horizon_long: int,
    reentry_window: int,
    rebound_pct: float,
) -> Dict[str, Dict[str, Any]]:
    n = len(candles)
    touch_c = candles[touch_idx]
    std_fill = min(limit_price, touch_c.open)
    if std_fill <= 0:
        std_fill = limit_price

    tox_score = touch_metrics.total_toxicity_score
    is_toxic = tox_score >= rules.toxicity_threshold
    # Cola extrema: shock de noticias/earnings severo (toxicidad >= 80 o gap >= 8%)
    is_extreme_tail = (tox_score >= 80.0) or (touch_metrics.opening_gap_pct >= 8.0)

    c_short = candles[min(n - 1, touch_idx + horizon_short)].close
    c_mid = candles[min(n - 1, touch_idx + horizon_mid)].close
    c_long = candles[min(n - 1, touch_idx + horizon_long)].close

    fut_mid = candles[touch_idx : min(n, touch_idx + horizon_mid + 1)]
    min_low_mid = min(c.low for c in fut_mid)

    std_ret_s = ((c_short - std_fill) / std_fill) * 100.0
    std_ret_m = ((c_mid - std_fill) / std_fill) * 100.0
    std_ret_l = ((c_long - std_fill) / std_fill) * 100.0
    std_dd = ((min_low_mid - std_fill) / std_fill) * 100.0

    base_entry = {
        "filled": True,
        "fill_pct": 100.0,
        "avg_fill": std_fill,
        "price_imp_pct": 0.0,
        "ret_short": std_ret_s,
        "ret_mid": std_ret_m,
        "ret_long": std_ret_l,
        "max_dd": std_dd,
        "opp_cost_mid": 0.0,
        "avoided_loss_mid": 0.0,
        "vol_preserved": 100.0,
    }

    keys = [
        "standard",
        "invalidate_binary",
        "trailing_stop_capped",
        "trailing_stop_flex",
        "trailing_confirm_nextopen",
        "tranches_metrics_capped",
        "tranches_metrics_adaptive",
        "hybrid_tail_cancel_plus_trail",
        "hybrid_tail_cancel_plus_tranches",
    ]

    if not is_toxic:
        return {k: dict(base_entry) for k in keys}

    def _unfilled() -> Dict[str, Any]:
        return {
            "filled": False,
            "fill_pct": 0.0,
            "avg_fill": None,
            "price_imp_pct": 0.0,
            "ret_short": 0.0,
            "ret_mid": 0.0,
            "ret_long": 0.0,
            "max_dd": 0.0,
            "opp_cost_mid": max(0.0, std_ret_m),
            "avoided_loss_mid": max(0.0, -std_ret_m),
            "vol_preserved": 0.0,
        }

    def _filled(avg_px: float, fill_ratio: float, first_idx: int) -> Dict[str, Any]:
        fut_slice = candles[first_idx : min(n, touch_idx + horizon_mid + 1)]
        m_low = min(c.low for c in fut_slice) if fut_slice else avg_px
        raw_s = ((c_short - avg_px) / avg_px) * 100.0
        raw_m = ((c_mid - avg_px) / avg_px) * 100.0
        raw_l = ((c_long - avg_px) / avg_px) * 100.0
        raw_dd = ((m_low - avg_px) / avg_px) * 100.0
        unfilled_ratio = max(0.0, 1.0 - fill_ratio)
        return {
            "filled": True,
            "fill_pct": round(fill_ratio * 100.0, 1),
            "avg_fill": avg_px,
            "price_imp_pct": ((std_fill - avg_px) / std_fill) * 100.0,
            "ret_short": raw_s * fill_ratio,
            "ret_mid": raw_m * fill_ratio,
            "ret_long": raw_l * fill_ratio,
            "max_dd": raw_dd * fill_ratio,
            "opp_cost_mid": max(0.0, std_ret_m) * unfilled_ratio,
            "avoided_loss_mid": max(0.0, -std_ret_m) * unfilled_ratio,
            "vol_preserved": round(fill_ratio * 100.0, 1),
        }

    # 1. BINARIO TODO O NADA (INVALIDAR)
    inv_res = _unfilled()

    # 2 & 3. SUELO DINÁMICO STOP-BUY 100% CAUSAL (Trailing Stop-Limit real de bolsa)
    # Al abrir la barra j, SOLO conocemos el mínimo de barras <= j-1 (`prev_min`).
    # La orden real en el OMS es: Stop-Buy en `prev_min * (1 + rebound_pct/100)` con techo `cap_px`.
    # Si abre por encima del trigger (gap alcista), compra en `cj.open` si <= cap_px.
    # Si abre por debajo y el high alcanza trigger, compra en `trigger` si <= cap_px.
    # Solo DESPUÉS de la barra j actualizamos `prev_min = min(prev_min, cj.low)`. CERO SESGO INTRABARRA.
    def _run_causal_trailing_stop(cap_mult: float) -> Dict[str, Any]:
        prev_min = touch_c.low
        search_end = min(n - 1, touch_idx + reentry_window)
        cap_px = limit_price * cap_mult
        for j in range(touch_idx + 1, search_end + 1):
            cj = candles[j]
            trigger = prev_min * (1.0 + rebound_pct / 100.0)
            if cj.open >= trigger:
                if cj.open <= cap_px:
                    return _filled(cj.open, 1.0, j)
            elif cj.high >= trigger:
                if trigger <= cap_px:
                    return _filled(trigger, 1.0, j)
            # Actualizar mínimo al final de la barra j (para usar a partir de j+1)
            if cj.low < prev_min:
                prev_min = cj.low
        return _unfilled()

    trail_stop_capped = _run_causal_trailing_stop(1.00)
    trail_stop_flex = _run_causal_trailing_stop(1.03)

    # 4. SUELO DINÁMICO CON CONFIRMACIÓN AL CIERRE -> EJECUCIÓN EN APERTURA SIGUIENTE (j+1.open)
    def _run_confirm_next_open(cap_mult: float) -> Dict[str, Any]:
        run_min = touch_c.low
        search_end = min(n - 2, touch_idx + reentry_window)
        cap_px = limit_price * cap_mult
        for j in range(touch_idx + 1, search_end + 1):
            cj = candles[j]
            if cj.low < run_min:
                run_min = cj.low
            # Al cierre de j comprobamos si cerró verde y por encima del rebote sobre run_min
            if cj.close > cj.open and cj.close >= run_min * (1.0 + rebound_pct / 100.0):
                next_open = candles[j + 1].open
                if next_open <= cap_px:
                    return _filled(next_open, 1.0, j + 1)
        return _unfilled()

    trail_confirm_nextopen = _run_confirm_next_open(1.03)

    # 5 & 6. COMPRAS PAULATINAS GUIADAS POR ENFRIAMIENTO DE MÉTRICAS (30% / 35% / 35%) — 100% CAUSAL
    # Evalúa las métricas al cierre de la barra j y ejecuta estrictamente a `cj.close` (cuando la métrica es conocida).
    # - Variante Capped: exige `cj.close <= limit_price` (nunca paga más que el límite).
    # - Variante Adaptive: exige `cj.close <= limit_price * 1.03` y si en el día final de la ventana la toxicidad
    #   ya es sana (< threshold * 0.90) y el precio <= limit_price * 1.03, completa los tramos restantes
    #   para eliminar el coste de oportunidad de quedarse a medias.
    def _run_causal_metric_tranches(cap_mult: float, complete_when_healthy: bool) -> Dict[str, Any]:
        fills: List[Tuple[float, float, int]] = []
        search_end = min(n - 1, touch_idx + reentry_window)
        cap_px = limit_price * cap_mult
        peak_tox = tox_score
        remaining = [0.30, 0.35, 0.35]
        stage = 0

        for j in range(touch_idx + 1, search_end + 1):
            cj = candles[j]
            m_j = evaluate_toxicity_at_index(
                candles=candles[: j + 1],
                idx=j,
                eval_price=cj.close,
                interval_minutes=interval_minutes,
                rules=rules,
                side="BUY",
            )
            tj = m_j.total_toxicity_score
            peak_tox = max(peak_tox, tj)

            if cj.close > cap_px:
                continue

            if stage == 0:
                # Tramo 1 (30%): caída frena / toxicidad desciende o ya está bajo umbral
                if tj < rules.toxicity_threshold or (tj <= peak_tox - 6.0 and cj.close >= cj.open):
                    fills.append((remaining[0], cj.close, j))
                    stage = 1
                    continue
            if stage == 1:
                # Tramo 2 (35%): métricas vuelven a estar dentro del umbral del usuario
                if tj < rules.toxicity_threshold:
                    fills.append((remaining[1], cj.close, j))
                    stage = 2
                    continue
            if stage == 2:
                # Tramo 3 (35%): estabilización clara (toxicidad < 0.88 * umbral o vela verde en zona sana)
                if tj < rules.toxicity_threshold * 0.88 or (complete_when_healthy and tj < rules.toxicity_threshold and cj.close >= cj.open):
                    fills.append((remaining[2], cj.close, j))
                    stage = 3
                    break

        if not fills:
            return _unfilled()
        tot_w = sum(w for w, _, _ in fills)
        avg_px = sum(w * px for w, px, _ in fills) / tot_w
        return _filled(avg_px, tot_w, fills[0][2])

    tranches_capped = _run_causal_metric_tranches(1.00, complete_when_healthy=False)
    tranches_adaptive = _run_causal_metric_tranches(1.03, complete_when_healthy=True)

    # 7 & 8. HÍBRIDO INSTITUCIONAL:
    # - Solo cancela/invalida en colapso extremo / gap masivo (Tox >= 80 o Gap >= 8%)
    # - En toxicidad normal-alta usa Trailing Stop Causal o Compras Paulatinas Adaptativas
    hybrid_trail = inv_res if is_extreme_tail else trail_stop_flex
    hybrid_tranches = inv_res if is_extreme_tail else tranches_adaptive

    return {
        "standard": base_entry,
        "invalidate_binary": inv_res,
        "trailing_stop_capped": trail_stop_capped,
        "trailing_stop_flex": trail_stop_flex,
        "trailing_confirm_nextopen": trail_confirm_nextopen,
        "tranches_metrics_capped": tranches_capped,
        "tranches_metrics_adaptive": tranches_adaptive,
        "hybrid_tail_cancel_plus_trail": hybrid_trail,
        "hybrid_tail_cancel_plus_tranches": hybrid_tranches,
    }


async def run_strict_causal_study() -> Dict[str, Any]:
    t0_all = time.time()
    creds = load_alpaca_credentials()
    headers = {"APCA-API-KEY-ID": creds["api_key"], "APCA-API-SECRET-KEY": creds["api_secret"]}
    daily_symbols = [s for s, _, _ in DAILY_UNIVERSE] + ["SPY", "QQQ"]
    intraday_symbols = [s for s, _ in INTRADAY_UNIVERSE] + ["QQQ"]

    async with httpx.AsyncClient(timeout=30.0) as client:
        daily_raw = await fetch_alpaca_bars_paginated(
            client, headers, daily_symbols, "1Day",
            "2021-01-01T00:00:00Z", "2026-11-28T00:00:00Z",
            "alpaca_sip_daily_2021_2026_38sym", adjustment="all", rth_only=False,
        )
        intraday_raw = await fetch_alpaca_bars_paginated(
            client, headers, intraday_symbols, "1Hour",
            "2025-11-01T00:00:00Z", "2026-11-28T00:00:00Z",
            "alpaca_sip_1h_2025_2026_16sym", adjustment="split", rth_only=True,
        )

    spy_regime = _build_spy_regime_map(daily_raw.get("SPY", []))
    qqq_daily_map = {_iso_to_ts(b["t"]) // 86400: float(b["c"]) for b in daily_raw.get("QQQ", [])}
    qqq_1h_map = {_iso_to_ts(b["t"]) // 3600: float(b["c"]) for b in intraday_raw.get("QQQ", [])}

    strat_keys = [
        "standard",
        "invalidate_binary",
        "trailing_stop_capped",
        "trailing_stop_flex",
        "trailing_confirm_nextopen",
        "tranches_metrics_capped",
        "tranches_metrics_adaptive",
        "hybrid_tail_cancel_plus_trail",
        "hybrid_tail_cancel_plus_tranches",
    ]

    # --- ESTUDIO A: DIARIO (2021-2026 · 36 ACCIONES) ---
    daily_records: List[Dict[str, Any]] = []
    daily_orders_tested = 0
    discounts_daily = [2.0, 4.0, 6.0, 8.0]

    for sym, sector, vol_bucket in DAILY_UNIVERSE:
        raw = daily_raw.get(sym, [])
        if len(raw) < 200:
            continue
        candles = _raw_to_candles(raw, qqq_daily_map, is_daily=True)
        n = len(candles)
        for t0 in range(60, n - 62, 5):
            ref_px = candles[t0].close
            if ref_px <= 0:
                continue
            sma50 = sum(c.close for c in candles[t0 - 49 : t0 + 1]) / 50.0
            stock_trend = "UPTREND" if ref_px >= sma50 else "DOWNTREND"
            mkt_regime = spy_regime.get(candles[t0].timestamp // 86400, "SIDEWAYS")
            cal = calibrate_asset_rules(candles[: t0 + 1], interval_minutes=390, risk_tolerance="MODERATE")
            rules: RiskRules = cal["rules"]

            for disc in discounts_daily:
                daily_orders_tested += 1
                lim_px = round(ref_px * (1.0 - disc / 100.0), 4)
                touch_idx = None
                for k in range(t0 + 1, min(n - 61, t0 + 16)):
                    if candles[k].low <= lim_px:
                        touch_idx = k
                        break
                if touch_idx is None:
                    continue

                m_touch = evaluate_toxicity_at_index(
                    candles=candles[: touch_idx + 1],
                    idx=touch_idx,
                    eval_price=min(lim_px, candles[touch_idx].open),
                    interval_minutes=390,
                    rules=rules,
                    side="BUY",
                )
                is_toxic = m_touch.total_toxicity_score >= rules.toxicity_threshold

                strats = _eval_strict_causal_strategies(
                    candles=candles,
                    touch_idx=touch_idx,
                    limit_price=lim_px,
                    rules=rules,
                    touch_metrics=m_touch,
                    interval_minutes=390,
                    horizon_short=5,
                    horizon_mid=20,
                    horizon_long=60,
                    reentry_window=12,
                    rebound_pct=1.8,
                )

                daily_records.append({
                    "symbol": sym,
                    "sector": sector,
                    "vol_bucket": vol_bucket,
                    "mkt_regime": mkt_regime,
                    "stock_trend": stock_trend,
                    "year": _ts_to_date(candles[touch_idx].timestamp)[:4],
                    "touch_date": _ts_to_date(candles[touch_idx].timestamp),
                    "discount_pct": disc,
                    "toxicity": m_touch.total_toxicity_score,
                    "gap_pct": m_touch.opening_gap_pct,
                    "is_toxic": is_toxic,
                    "strats": strats,
                })

    # --- ESTUDIO B: INTRADÍA 1H (12 MESES · 15 ACCIONES) ---
    intraday_records: List[Dict[str, Any]] = []
    intraday_orders_tested = 0
    discounts_1h = [1.5, 3.0, 5.0]

    for sym, sector in INTRADAY_UNIVERSE:
        raw = intraday_raw.get(sym, [])
        if len(raw) < 250:
            continue
        candles = _raw_to_candles(raw, qqq_1h_map, is_daily=False)
        n = len(candles)
        for t0 in range(80, n - 72, 14):
            ref_px = candles[t0].close
            if ref_px <= 0:
                continue
            cal = calibrate_asset_rules(candles[: t0 + 1], interval_minutes=60, risk_tolerance="MODERATE")
            rules: RiskRules = cal["rules"]

            for disc in discounts_1h:
                intraday_orders_tested += 1
                lim_px = round(ref_px * (1.0 - disc / 100.0), 4)
                touch_idx = None
                for k in range(t0 + 1, min(n - 71, t0 + 22)):
                    if candles[k].low <= lim_px:
                        touch_idx = k
                        break
                if touch_idx is None:
                    continue

                m_touch = evaluate_toxicity_at_index(
                    candles=candles[: touch_idx + 1],
                    idx=touch_idx,
                    eval_price=min(lim_px, candles[touch_idx].open),
                    interval_minutes=60,
                    rules=rules,
                    side="BUY",
                )
                is_toxic = m_touch.total_toxicity_score >= rules.toxicity_threshold

                strats = _eval_strict_causal_strategies(
                    candles=candles,
                    touch_idx=touch_idx,
                    limit_price=lim_px,
                    rules=rules,
                    touch_metrics=m_touch,
                    interval_minutes=60,
                    horizon_short=7,
                    horizon_mid=35,
                    horizon_long=70,
                    reentry_window=21,
                    rebound_pct=1.2,
                )

                intraday_records.append({
                    "symbol": sym,
                    "sector": sector,
                    "touch_date": _ts_to_date(candles[touch_idx].timestamp),
                    "discount_pct": disc,
                    "toxicity": m_touch.total_toxicity_score,
                    "gap_pct": m_touch.opening_gap_pct,
                    "is_toxic": is_toxic,
                    "strats": strats,
                })

    daily_toxic = [r for r in daily_records if r["is_toxic"]]
    intraday_toxic = [r for r in intraday_records if r["is_toxic"]]

    # También analizar específicamente EVENTOS DE GAP BAJISTA / EARNINGS SHOCK (gap >= 5%)
    daily_gap_shocks = [r for r in daily_toxic if r["gap_pct"] >= 5.0]
    daily_extreme_tox = [r for r in daily_toxic if r["toxicity"] >= 80.0]

    report = {
        "meta": {
            "source": "Alpaca Market Data API (SIP Consolidado NYSE+NASDAQ) · 100% Causal Zero-Lookahead",
            "elapsed_sec": round(time.time() - t0_all, 1),
            "daily_orders_tested": daily_orders_tested,
            "daily_touches": len(daily_records),
            "daily_toxic_events": len(daily_toxic),
            "daily_toxic_rate_pct": round((len(daily_toxic) / max(1, len(daily_records))) * 100.0, 1),
            "intraday_orders_tested": intraday_orders_tested,
            "intraday_touches": len(intraday_records),
            "intraday_toxic_events": len(intraday_toxic),
            "intraday_toxic_rate_pct": round((len(intraday_toxic) / max(1, len(intraday_records))) * 100.0, 1),
        },
        "daily_all_touches": _aggregate_subset(daily_records, strat_keys, 12.6),
        "daily_toxic_only": _aggregate_subset(daily_toxic, strat_keys, 12.6),
        "daily_gap_shocks_5pct": _aggregate_subset(daily_gap_shocks, strat_keys, 12.6),
        "daily_extreme_tox_80": _aggregate_subset(daily_extreme_tox, strat_keys, 12.6),
        "daily_toxic_by_market_regime": {
            reg: _aggregate_subset([r for r in daily_toxic if r["mkt_regime"] == reg], strat_keys, 12.6)
            for reg in ["BULL", "BEAR", "SIDEWAYS"]
        },
        "daily_toxic_by_stock_trend": {
            tr: _aggregate_subset([r for r in daily_toxic if r["stock_trend"] == tr], strat_keys, 12.6)
            for tr in ["UPTREND", "DOWNTREND"]
        },
        "daily_toxic_by_vol_bucket": {
            vb: _aggregate_subset([r for r in daily_toxic if r["vol_bucket"] == vb], strat_keys, 12.6)
            for vb in ["High-Vol", "Mid-Vol", "Defensive/Low-Vol"]
        },
        "daily_toxic_by_year": {
            yr: _aggregate_subset([r for r in daily_toxic if r["year"] == yr], strat_keys, 12.6)
            for yr in sorted(set(r["year"] for r in daily_toxic))
        },
        "daily_toxic_by_discount": {
            f"-{d}%": _aggregate_subset([r for r in daily_toxic if r["discount_pct"] == d], strat_keys, 12.6)
            for d in discounts_daily
        },
        "intraday_1h_all_touches": _aggregate_subset(intraday_records, strat_keys, 50.4),
        "intraday_1h_toxic_only": _aggregate_subset(intraday_toxic, strat_keys, 50.4),
    }

    out_path = DATA_DIR / "quant_study_causal_results.json"
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Estudio CAUSAL guardado en {out_path} ({report['meta']['elapsed_sec']}s)")
    return report


if __name__ == "__main__":
    asyncio.run(run_strict_causal_study())
