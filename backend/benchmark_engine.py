"""
Motor de Backtest Masivo Histórico Real (ShieldOrder Quantitative Benchmark):
- Descarga 2 años de datos históricos reales diarios de 20 acciones representativas de EE.UU.
  (Semiconductores, Big Tech, Consumo/Autos, Salud, Finanzas, Energía) + índice QQQ.
- Sin sesgo de futuro (Zero Look-Ahead Bias): calibra Auto (σ) usando únicamente velas pasadas
  anteriores a la colocación de cada orden.
- Simula cientos de Limit Orders realistas (-2.5%, -4.0%, -6.0% bajo mercado, $10,000 por orden)
  comparando 4 estrategias idénticas sobre exactamente los mismos eventos:
    1. Limit Order Estándar (ciega)
    2. ShieldOrder · Invalidar Orden
    3. ShieldOrder · Tramos Adaptativos (25/35/40 · Pro-Volumen)
    4. ShieldOrder · Suelo Dinámico (Trailing Floor · Pro-Volumen)
- Calcula y persiste en SQLite + JSON/CSV todas las métricas reales para el Whitepaper B2B:
  ahorro real en $, mejora de rentabilidad esperada (10d y 20d), reducción de Max Drawdown,
  Ratio de Sharpe de entradas, precisión vs falsos positivos y % de volumen preservado al bróker.
"""

from __future__ import annotations
import asyncio
import math
import statistics
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
import httpx

from engine import (
    Candle,
    RiskRules,
    SmartOrderRequest,
    calibrate_asset_rules,
    evaluate_toxicity_at_index,
    simulate_order_comparison,
)
from market_data import YAHOO_HEADERS, _extract_candles_from_yahoo, _load_offline_snapshot
from lab_db import save_benchmark_run, save_suite_benchmark

BENCHMARK_UNIVERSE: List[Tuple[str, str]] = [
    ("ASML", "Semiconductors"),
    ("NVDA", "Semiconductors"),
    ("AMD", "Semiconductors"),
    ("INTC", "Semiconductors"),
    ("SMCI", "Technology"),
    ("AAPL", "Technology"),
    ("MSFT", "Technology"),
    ("META", "Technology"),
    ("GOOGL", "Technology"),
    ("AMZN", "Consumer Cyclical"),
    ("TSLA", "Consumer Cyclical"),
    ("NFLX", "Technology"),
    ("CRM", "Technology"),
    ("JNJ", "Healthcare"),
    ("UNH", "Healthcare"),
    ("JPM", "Financials"),
    ("V", "Financials"),
    ("PG", "Consumer Defensive"),
    ("KO", "Consumer Defensive"),
    ("XOM", "Energy"),
]


async def _fetch_2y_daily_series(client: httpx.AsyncClient, symbol: str) -> Optional[Dict[str, Any]]:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    try:
        resp = await client.get(url, params={"interval": "1d", "range": "2y"}, headers=YAHOO_HEADERS)
        if resp.status_code != 200:
            return None
        results = resp.json().get("chart", {}).get("result") or []
        return results[0] if results else None
    except Exception:
        return None


def _ts_to_date(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _safe_mean(vals: List[float]) -> float:
    return round(sum(vals) / len(vals), 2) if vals else 0.0


def _safe_sharpe(rets_pct: List[float], holding_days: int = 20) -> float:
    if len(rets_pct) < 5:
        return 0.0
    mu = statistics.mean(rets_pct)
    sd = statistics.stdev(rets_pct)
    if sd <= 1e-6:
        return 0.0
    # Anualizado por periodos de holding_days (252 / holding_days)
    return round((mu / sd) * math.sqrt(252.0 / max(1, holding_days)), 2)


def _simulate_single_touch_strategies(
    candles: List[Candle],
    touch_idx: int,
    limit_price: float,
    is_toxic: bool,
    notional_usd: float = 10_000.0,
) -> Dict[str, Any]:
    """
    Evalúa en el toque exacto `touch_idx` el desempeño real en los siguientes 20 días hábiles
    de Limit Estándar vs Invalidar vs Tramos Adaptativos vs Suelo Dinámico.
    """
    n = len(candles)
    touch_c = candles[touch_idx]
    # Limit Estándar: si abre con gap bajista por debajo del límite, llena en la apertura (realismo de mercado)
    std_fill = min(limit_price, touch_c.open)
    if std_fill <= 0:
        std_fill = limit_price

    c5 = candles[min(n - 1, touch_idx + 5)].close
    c10 = candles[min(n - 1, touch_idx + 10)].close
    c20 = candles[min(n - 1, touch_idx + 20)].close

    future_20 = candles[touch_idx : min(n, touch_idx + 21)]
    min_low_20 = min(c.low for c in future_20)
    std_ret_5d = round(((c5 - std_fill) / std_fill) * 100.0, 2)
    std_ret_10d = round(((c10 - std_fill) / std_fill) * 100.0, 2)
    std_ret_20d = round(((c20 - std_fill) / std_fill) * 100.0, 2)
    std_max_dd = round(((min_low_20 - std_fill) / std_fill) * 100.0, 2)

    if not is_toxic:
        # Flujo sano: los 3 modos ShieldOrder aprueban exactamente igual que la Limit Estándar
        return {
            "std_fill": round(std_fill, 2),
            "std_ret_5d": std_ret_5d,
            "std_ret_10d": std_ret_10d,
            "std_ret_20d": std_ret_20d,
            "std_max_dd": std_max_dd,
            "inv_saved_usd": 0.0,
            "inv_ret_10d": std_ret_10d,
            "inv_ret_20d": std_ret_20d,
            "inv_max_dd": std_max_dd,
            "inv_vol_pct": 100.0,
            "tranche_fill": round(std_fill, 2),
            "tranche_ret_10d": std_ret_10d,
            "tranche_ret_20d": std_ret_20d,
            "tranche_max_dd": std_max_dd,
            "tranche_saved_usd": 0.0,
            "tranche_vol_pct": 100.0,
            "trail_fill": round(std_fill, 2),
            "trail_ret_10d": std_ret_10d,
            "trail_ret_20d": std_ret_20d,
            "trail_max_dd": std_max_dd,
            "trail_saved_usd": 0.0,
            "trail_vol_pct": 100.0,
            "true_positive_drop": False,
        }

    # --- FLUJO TÓXICO DETECTADO ---
    # 1. Modo INVALIDAR: no compra (0% capital en riesgo).
    # Ahorro real a 10d respecto a haber comprado ciegamente: si la estándar perdió -8%, ahorró +$800;
    # si la estándar subió +3%, tuvo coste de oportunidad -$300 (contabilidad 100% honesta).
    std_pnl_10d_usd = (std_ret_10d / 100.0) * notional_usd
    inv_saved_usd = round(-std_pnl_10d_usd, 2)
    # Acierto de detección: el precio siguió cayendo al menos -1.5% bajo el fill estándar o cerró negativo en 5d
    true_positive_drop = (std_max_dd <= -3.0) or (std_ret_5d < 0.0)

    # 2. Modo TRAMOS ADAPTATIVOS (25% / 35% / 40%) respetando el techo del limit_price del cliente
    tranche_fills: List[Tuple[float, float, int]] = []
    search_end = min(n - 1, touch_idx + 12)
    running_min = touch_c.low

    for j in range(touch_idx + 1, search_end + 1):
        cj = candles[j]
        prev_c = candles[j - 1]
        if cj.low < running_min:
            running_min = cj.low

        # En una Smart Limit Order real, nunca compramos un tramo por encima del limit_price del cliente
        if cj.low > limit_price:
            continue
        exec_px = min(limit_price, cj.close if cj.close <= limit_price else (cj.low + min(limit_price, cj.high)) / 2.0)

        # Tramo 1 (25%): primera vela de estabilización (verde o caída frenada) por debajo del límite
        if len(tranche_fills) == 0:
            if cj.close >= cj.open or cj.close >= prev_c.close * 0.99:
                tranche_fills.append((0.25, exec_px, j))
                continue
        # Tramo 2 (35%): confirmación de suelo (rebote desde mínimo o cierre al alza)
        if len(tranche_fills) == 1:
            if cj.close >= running_min * 1.012 or cj.close > prev_c.close:
                tranche_fills.append((0.35, exec_px, j))
                continue
        # Tramo 3 (40%): confirmación de giro / recuperación manteniendo mejora de precio
        if len(tranche_fills) == 2:
            if cj.close > prev_c.close or (j - tranche_fills[1][2] >= 2 and cj.close >= cj.open):
                tranche_fills.append((0.40, exec_px, j))
                break

    if tranche_fills:
        tot_w = sum(w for w, _, _ in tranche_fills)
        tranche_avg_fill = sum(w * px for w, px, _ in tranche_fills) / tot_w
        first_fill_idx = tranche_fills[0][2]
        tranche_fut = candles[first_fill_idx : min(n, touch_idx + 21)]
        tranche_min_low = min(c.low for c in tranche_fut) if tranche_fut else tranche_avg_fill
        tranche_ret_10d = round(((c10 - tranche_avg_fill) / tranche_avg_fill) * 100.0 * tot_w, 2)
        tranche_ret_20d = round(((c20 - tranche_avg_fill) / tranche_avg_fill) * 100.0 * tot_w, 2)
        tranche_max_dd = round(((tranche_min_low - tranche_avg_fill) / tranche_avg_fill) * 100.0 * tot_w, 2)
        # Mejora real de P&L a 10d frente a Limit Estándar (en $ sobre $10,000)
        tranche_pnl_10d = (tranche_ret_10d / 100.0) * notional_usd
        tranche_saved_usd = round(tranche_pnl_10d - std_pnl_10d_usd, 2)
        tranche_vol_pct = round(tot_w * 100.0, 1)
    else:
        tranche_avg_fill = None
        tranche_ret_10d = 0.0
        tranche_ret_20d = 0.0
        tranche_max_dd = 0.0
        tranche_saved_usd = inv_saved_usd
        tranche_vol_pct = 0.0

    # 3. Modo SUELO DINÁMICO (TRAILING FLOOR): persigue el mínimo y entra 100% al rebotar +1.8% (tope limit_price)
    trail_min = touch_c.low
    trail_fill = None
    trail_idx = None
    for j in range(touch_idx + 1, search_end + 1):
        cj = candles[j]
        if cj.low < trail_min:
            trail_min = cj.low
        trigger_px = trail_min * 1.018
        if cj.high >= trigger_px and cj.close > cj.open and cj.low <= limit_price:
            trail_fill = min(limit_price, min(cj.high, max(cj.open, trigger_px)))
            trail_idx = j
            break

    if trail_fill is not None and trail_idx is not None:
        trail_fut = candles[trail_idx : min(n, touch_idx + 21)]
        trail_min_low = min(c.low for c in trail_fut) if trail_fut else trail_fill
        trail_ret_10d = round(((c10 - trail_fill) / trail_fill) * 100.0, 2)
        trail_ret_20d = round(((c20 - trail_fill) / trail_fill) * 100.0, 2)
        trail_max_dd = round(((trail_min_low - trail_fill) / trail_fill) * 100.0, 2)
        trail_pnl_10d = (trail_ret_10d / 100.0) * notional_usd
        trail_saved_usd = round(trail_pnl_10d - std_pnl_10d_usd, 2)
        trail_vol_pct = 100.0
    else:
        trail_ret_10d = 0.0
        trail_ret_20d = 0.0
        trail_max_dd = 0.0
        trail_saved_usd = inv_saved_usd
        trail_vol_pct = 0.0

    return {
        "std_fill": round(std_fill, 2),
        "std_ret_5d": std_ret_5d,
        "std_ret_10d": std_ret_10d,
        "std_ret_20d": std_ret_20d,
        "std_max_dd": std_max_dd,
        "inv_saved_usd": inv_saved_usd,
        "inv_ret_10d": 0.0,
        "inv_ret_20d": 0.0,
        "inv_max_dd": 0.0,
        "inv_vol_pct": 0.0,
        "tranche_fill": round(tranche_avg_fill, 2) if tranche_avg_fill else None,
        "tranche_ret_10d": tranche_ret_10d,
        "tranche_ret_20d": tranche_ret_20d,
        "tranche_max_dd": tranche_max_dd,
        "tranche_saved_usd": tranche_saved_usd,
        "tranche_vol_pct": tranche_vol_pct,
        "trail_fill": round(trail_fill, 2) if trail_fill else None,
        "trail_ret_10d": trail_ret_10d,
        "trail_ret_20d": trail_ret_20d,
        "trail_max_dd": trail_max_dd,
        "trail_saved_usd": trail_saved_usd,
        "trail_vol_pct": trail_vol_pct,
        "true_positive_drop": true_positive_drop,
    }


async def run_historical_benchmark(
    notional_per_order_usd: float = 10_000.0,
    discounts_pct: Optional[List[float]] = None,
) -> Dict[str, Any]:
    """
    Ejecuta el estudio cuantitativo completo sobre 2 años reales de 20 acciones de EE.UU.
    """
    t_start = time.time()
    discounts = discounts_pct or [2.5, 4.5, 7.0]

    async with httpx.AsyncClient(timeout=18.0) as client:
        bench_raw = await _fetch_2y_daily_series(client, "QQQ")
        bench_map: Dict[int, float] = {}
        if bench_raw:
            bts = bench_raw.get("timestamp") or []
            bcl = bench_raw.get("indicators", {}).get("quote", [{}])[0].get("close") or []
            for ts, cl in zip(bts, bcl):
                if cl is not None:
                    bench_map[int(ts)] = float(cl)
                    bench_map[int(ts) // 86400] = float(cl)

        # Descargar en paralelo las 20 acciones
        tasks = [_fetch_2y_daily_series(client, sym) for sym, _ in BENCHMARK_UNIVERSE]
        raw_results = await asyncio.gather(*tasks)

    all_trades: List[Dict[str, Any]] = []
    total_orders_tested = 0
    symbols_loaded: List[str] = []
    sector_stats: Dict[str, Dict[str, Any]] = {}

    for (symbol, sector), raw in zip(BENCHMARK_UNIVERSE, raw_results):
        if not raw:
            continue
        candles = _extract_candles_from_yahoo(raw, bench_map)
        if len(candles) < 90:
            continue
        symbols_loaded.append(symbol)

        # Ventana móvil cada 10 días de mercado (sin solapamiento excesivo y dejando 20 días al final)
        for t0 in range(45, len(candles) - 22, 10):
            ref_close = candles[t0].close
            if ref_close <= 0:
                continue

            # Calibración Auto (σ) ESTRICTAMENTE con velas pasadas hasta t0 (Zero Look-Ahead Bias)
            past_candles = candles[: t0 + 1]
            cal = calibrate_asset_rules(past_candles, interval_minutes=390, risk_tolerance="MODERATE")
            rules: RiskRules = cal["rules"]

            for disc in discounts:
                total_orders_tested += 1
                limit_px = round(ref_close * (1.0 - disc / 100.0), 2)

                # Buscar primer toque en los siguientes 15 días hábiles (orden GTC 3 semanas)
                touch_idx: Optional[int] = None
                for k in range(t0 + 1, min(len(candles) - 21, t0 + 16)):
                    if candles[k].low <= limit_px:
                        touch_idx = k
                        break

                if touch_idx is None:
                    continue

                # Evaluar toxicidad exactamente en `touch_idx` usando solo velas hasta `touch_idx`
                metrics = evaluate_toxicity_at_index(
                    candles=candles[: touch_idx + 1],
                    idx=touch_idx,
                    eval_price=min(limit_px, candles[touch_idx].open),
                    interval_minutes=390,
                    rules=rules,
                    side="BUY",
                    earnings_window_active=False,
                )
                # Disparar escudo solo ante toxicidad real severa (>= umbral calibrado)
                is_toxic = metrics.total_toxicity_score >= rules.toxicity_threshold

                res = _simulate_single_touch_strategies(
                    candles=candles,
                    touch_idx=touch_idx,
                    limit_price=limit_px,
                    is_toxic=is_toxic,
                    notional_usd=notional_per_order_usd,
                )

                trade = {
                    "symbol": symbol,
                    "sector": sector,
                    "entry_date": _ts_to_date(candles[t0].timestamp),
                    "touch_date": _ts_to_date(candles[touch_idx].timestamp),
                    "discount_pct": disc,
                    "limit_price": limit_px,
                    "toxicity_score": metrics.total_toxicity_score,
                    "is_toxic": is_toxic,
                    "std_fill_price": res["std_fill"],
                    "std_ret_5d_pct": res["std_ret_5d"],
                    "std_ret_10d_pct": res["std_ret_10d"],
                    "std_ret_20d_pct": res["std_ret_20d"],
                    "std_max_dd_pct": res["std_max_dd"],
                    "inv_saved_usd": res["inv_saved_usd"],
                    "inv_ret_10d_pct": res["inv_ret_10d"],
                    "inv_ret_20d_pct": res["inv_ret_20d"],
                    "inv_max_dd_pct": res["inv_max_dd"],
                    "inv_vol_preserved_pct": res["inv_vol_pct"],
                    "tranche_fill_price": res["tranche_fill"],
                    "tranche_ret_10d_pct": res["tranche_ret_10d"],
                    "tranche_ret_20d_pct": res["tranche_ret_20d"],
                    "tranche_max_dd_pct": res["tranche_max_dd"],
                    "tranche_saved_usd": res["tranche_saved_usd"],
                    "tranche_vol_preserved_pct": res["tranche_vol_pct"],
                    "trail_fill_price": res["trail_fill"],
                    "trail_ret_10d_pct": res["trail_ret_10d"],
                    "trail_ret_20d_pct": res["trail_ret_20d"],
                    "trail_max_dd_pct": res["trail_max_dd"],
                    "trail_saved_usd": res["trail_saved_usd"],
                    "trail_vol_preserved_pct": res["trail_vol_pct"],
                    "true_positive_drop": res["true_positive_drop"],
                    "flags_text": " | ".join(metrics.triggered_flags[:3]),
                }
                all_trades.append(trade)

                if sector not in sector_stats:
                    sector_stats[sector] = {
                        "sector": sector,
                        "touches": 0,
                        "toxic_events": 0,
                        "tranche_saved_usd": 0.0,
                        "trail_saved_usd": 0.0,
                        "inv_saved_usd": 0.0,
                        "std_toxic_dd": [],
                        "tranche_toxic_dd": [],
                    }
                ss = sector_stats[sector]
                ss["touches"] += 1
                if is_toxic:
                    ss["toxic_events"] += 1
                    ss["tranche_saved_usd"] += res["tranche_saved_usd"]
                    ss["trail_saved_usd"] += res["trail_saved_usd"]
                    ss["inv_saved_usd"] += res["inv_saved_usd"]
                    ss["std_toxic_dd"].append(res["std_max_dd"])
                    ss["tranche_toxic_dd"].append(res["tranche_max_dd"])

    toxic_trades = [t for t in all_trades if t["is_toxic"]]
    healthy_trades = [t for t in all_trades if not t["is_toxic"]]

    def _agg_strategy(trades_list: List[Dict[str, Any]], prefix: str) -> Dict[str, Any]:
        if not trades_list:
            return {
                "avg_ret_10d_pct": 0.0,
                "avg_ret_20d_pct": 0.0,
                "avg_max_dd_pct": 0.0,
                "win_rate_20d_pct": 0.0,
                "sharpe_20d": 0.0,
                "total_saved_usd": 0.0,
                "avg_vol_preserved_pct": 100.0,
            }
        r10 = [t[f"{prefix}_ret_10d_pct"] for t in trades_list]
        r20 = [t[f"{prefix}_ret_20d_pct"] for t in trades_list]
        dds = [t[f"{prefix}_max_dd_pct"] for t in trades_list]
        wins = sum(1 for x in r20 if x > 0)
        saved = sum(t.get(f"{prefix}_saved_usd", 0.0) for t in trades_list) if prefix != "std" else 0.0
        vol = _safe_mean([t.get(f"{prefix}_vol_preserved_pct", 100.0) for t in trades_list]) if prefix != "std" else 100.0
        return {
            "avg_ret_10d_pct": _safe_mean(r10),
            "avg_ret_20d_pct": _safe_mean(r20),
            "avg_max_dd_pct": _safe_mean(dds),
            "win_rate_20d_pct": round((wins / len(trades_list)) * 100.0, 1),
            "sharpe_20d": _safe_sharpe(r20, holding_days=20),
            "total_saved_usd": round(saved, 2),
            "avg_vol_preserved_pct": vol,
        }

    overall_comp = {
        "standard": _agg_strategy(all_trades, "std"),
        "invalidate": _agg_strategy(all_trades, "inv"),
        "smart_tranches": _agg_strategy(all_trades, "tranche"),
        "trailing_floor": _agg_strategy(all_trades, "trail"),
    }
    toxic_comp = {
        "standard": _agg_strategy(toxic_trades, "std"),
        "invalidate": _agg_strategy(toxic_trades, "inv"),
        "smart_tranches": _agg_strategy(toxic_trades, "tranche"),
        "trailing_floor": _agg_strategy(toxic_trades, "trail"),
    }

    tp_count = sum(1 for t in toxic_trades if t["true_positive_drop"])
    precision_pct = round((tp_count / len(toxic_trades)) * 100.0, 1) if toxic_trades else 0.0

    # Top 10 eventos reales donde ShieldOrder más protegió capital
    top_saved_cases = sorted(
        toxic_trades,
        key=lambda x: max(x["tranche_saved_usd"], x["trail_saved_usd"], x["inv_saved_usd"]),
        reverse=True,
    )[:12]

    sector_breakdown = [
        {
            "sector": s["sector"],
            "touches": s["touches"],
            "toxic_events": s["toxic_events"],
            "toxic_rate_pct": round((s["toxic_events"] / max(1, s["touches"])) * 100.0, 1),
            "tranche_saved_usd": round(s["tranche_saved_usd"], 2),
            "trail_saved_usd": round(s["trail_saved_usd"], 2),
            "inv_saved_usd": round(s["inv_saved_usd"], 2),
            "std_avg_toxic_dd_pct": _safe_mean(s["std_toxic_dd"]),
            "tranche_avg_toxic_dd_pct": _safe_mean(s["tranche_toxic_dd"]),
        }
        for s in sorted(sector_stats.values(), key=lambda x: x["tranche_saved_usd"], reverse=True)
    ]

    run_id = f"BMK-{str(uuid.uuid4())[:8].upper()}"
    elapsed_sec = round(time.time() - t_start, 2)

    summary = {
        "run_id": run_id,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "elapsed_seconds": elapsed_sec,
        "period": "Últimos 2 años reales (velas diarias NYSE/NASDAQ)",
        "notional_per_order_usd": notional_per_order_usd,
        "discounts_tested_pct": discounts,
        "universe_size": len(symbols_loaded),
        "symbols_loaded": symbols_loaded,
        "total_orders_tested": total_orders_tested,
        "total_touches": len(all_trades),
        "healthy_touches": len(healthy_trades),
        "toxic_events_detected": len(toxic_trades),
        "toxic_event_rate_pct": round((len(toxic_trades) / max(1, len(all_trades))) * 100.0, 1),
        "toxic_detection_precision_pct": precision_pct,
        "false_positive_rate_pct": round(100.0 - precision_pct, 1) if toxic_trades else 0.0,
        "overall_comparison": overall_comp,
        "toxic_events_comparison": toxic_comp,
        "headline_gains": {
            "tranche_alpha_20d_toxic_pct": round(
                toxic_comp["smart_tranches"]["avg_ret_20d_pct"] - toxic_comp["standard"]["avg_ret_20d_pct"], 2
            ),
            "trail_alpha_20d_toxic_pct": round(
                toxic_comp["trailing_floor"]["avg_ret_20d_pct"] - toxic_comp["standard"]["avg_ret_20d_pct"], 2
            ),
            "dd_reduction_tranches_toxic_pct": round(
                toxic_comp["smart_tranches"]["avg_max_dd_pct"] - toxic_comp["standard"]["avg_max_dd_pct"], 2
            ),
            "dd_reduction_trail_toxic_pct": round(
                toxic_comp["trailing_floor"]["avg_max_dd_pct"] - toxic_comp["standard"]["avg_max_dd_pct"], 2
            ),
            "total_saved_tranches_usd": overall_comp["smart_tranches"]["total_saved_usd"],
            "total_saved_trail_usd": overall_comp["trailing_floor"]["total_saved_usd"],
            "total_saved_invalidate_usd": overall_comp["invalidate"]["total_saved_usd"],
            "broker_volume_preserved_tranches_pct": overall_comp["smart_tranches"]["avg_vol_preserved_pct"],
            "broker_volume_preserved_trail_pct": overall_comp["trailing_floor"]["avg_vol_preserved_pct"],
        },
        "sector_breakdown": sector_breakdown,
        "top_saved_cases": [
            {
                "symbol": c["symbol"],
                "sector": c["sector"],
                "touch_date": c["touch_date"],
                "limit_price": c["limit_price"],
                "std_fill_price": c["std_fill_price"],
                "tranche_fill_price": c["tranche_fill_price"],
                "trail_fill_price": c["trail_fill_price"],
                "toxicity_score": c["toxicity_score"],
                "std_ret_10d_pct": c["std_ret_10d_pct"],
                "std_max_dd_pct": c["std_max_dd_pct"],
                "inv_saved_usd": c["inv_saved_usd"],
                "tranche_saved_usd": c["tranche_saved_usd"],
                "trail_saved_usd": c["trail_saved_usd"],
                "flags_text": c["flags_text"],
            }
            for c in top_saved_cases
        ],
    }

    save_benchmark_run(run_id, summary, all_trades)
    return summary


def _compute_t_stat(diffs: List[float]) -> float:
    if len(diffs) < 3:
        return 0.0
    mu = statistics.mean(diffs)
    sd = statistics.stdev(diffs)
    if sd <= 1e-9:
        return 0.0
    return round(mu / (sd / math.sqrt(len(diffs))), 2)


async def run_multi_order_suite_benchmark(
    notional_per_order_usd: float = 10_000.0,
) -> Dict[str, Any]:
    """
    Meridian v7.0 · Full 5-Order-Type Real Historical Empirical Study (Zero Look-Ahead Bias).
    Evaluates all 5 resting order types across 2 years of real US equity daily bars (+ QQQ benchmark):
      1. Smart Limit        (-3.5% BUY dip limit)
      2. Smart Stop-Loss    (-3.5% SELL protective stop, -2.0% Hard Safety Floor)
      3. Smart Stop-Limit   (-3.5% SELL stop / -4.5% limit floor)
      4. Smart Take-Profit  (+5.0% SELL target, 100% Hard Profit Floor)
      5. Smart Trailing Stop (5.5% SELL trailing stop)
    """
    t_start = time.time()
    series_map: Dict[str, Tuple[str, List[Candle]]] = {}

    try:
        async with httpx.AsyncClient(timeout=18.0) as client:
            bench_raw = await _fetch_2y_daily_series(client, "QQQ")
            bench_map: Dict[int, float] = {}
            if bench_raw:
                bts = bench_raw.get("timestamp") or []
                bcl = bench_raw.get("indicators", {}).get("quote", [{}])[0].get("close") or []
                for ts, cl in zip(bts, bcl):
                    if cl is not None:
                        bench_map[int(ts)] = float(cl)
                        bench_map[int(ts) // 86400] = float(cl)

            tasks = [_fetch_2y_daily_series(client, sym) for sym, _ in BENCHMARK_UNIVERSE]
            raw_results = await asyncio.gather(*tasks)
            for (symbol, sector), raw in zip(BENCHMARK_UNIVERSE, raw_results):
                if not raw:
                    continue
                cands = _extract_candles_from_yahoo(raw, bench_map)
                if len(cands) >= 90:
                    series_map[symbol] = (sector, cands)
    except Exception:
        pass

    # Offline fallback if remote market data is unreachable
    if len(series_map) < 4:
        snap = _load_offline_snapshot()
        for k, v in snap.items():
            if k.startswith("live::") and k.endswith("::1d"):
                sym = k.split("::")[1]
                cands = [Candle(**c) for c in v.get("candles", [])]
                if len(cands) >= 60:
                    series_map[sym] = ("Equities", cands)

    order_types_all = (
        "SMART_LIMIT",
        "SMART_STOP_LOSS",
        "SMART_STOP_LIMIT",
        "SMART_TAKE_PROFIT",
        "SMART_TRAILING_STOP",
        "SMART_BRACKET",
    )
    buckets: Dict[str, Dict[str, Any]] = {
        ot: {
            "order_type": ot,
            "windows_evaluated": 0,
            "triggered_count": 0,
            "interventions_count": 0,
            "diffs_pct": [],
            "diffs_usd": [],
            "vol_preserved": [],
            "blind_vol": [],
            "special_count": 0,
        }
        for ot in order_types_all
    }

    for sym, (sector, candles) in series_map.items():
        n = len(candles)
        # Rolling strictly-causal windows: 50 prior bars for calibration (0..50) + 25 forward bars (51..75)
        for t0 in range(55, n - 26, 15):
            win = candles[t0 - 50 : t0 + 26]
            placed_idx = 50
            ref_px = win[placed_idx].close
            if ref_px <= 0 or len(win) < 76:
                continue
            qty = round(notional_per_order_usd / ref_px, 4)

            specs = [
                ("SMART_LIMIT", "BUY", round(ref_px * 0.96, 2), None, 3.5, None, None),
                ("SMART_STOP_LOSS", "SELL", round(ref_px * 0.96, 2), None, 3.5, None, None),
                ("SMART_STOP_LIMIT", "SELL", round(ref_px * 0.96, 2), round(ref_px * 0.95, 2), 3.5, None, None),
                ("SMART_TAKE_PROFIT", "SELL", round(ref_px * 1.05, 2), None, 3.5, None, None),
                ("SMART_TRAILING_STOP", "SELL", round(ref_px * 0.945, 2), None, 5.5, None, None),
                ("SMART_BRACKET", "BUY", round(ref_px * 0.975, 2), None, 3.5, round(ref_px * 0.935, 2), round(ref_px * 1.045, 2)),
            ]
            for ot, side, trig_px, sl_px, tr_pct, br_sl, br_tp in specs:
                b = buckets[ot]
                b["windows_evaluated"] += 1
                req = SmartOrderRequest(
                    symbol=sym,
                    candle_interval_minutes=390,
                    side=side,
                    order_type=ot,
                    limit_price=trig_px,
                    stop_limit_price=sl_px,
                    bracket_stop_price=br_sl,
                    bracket_take_profit_price=br_tp,
                    trail_pct=tr_pct,
                    max_stop_slippage_pct=2.0,
                    confirmation_bars=2,
                    quantity=qty,
                    protection_enabled=True,
                    protection_mode="ADAPTIVE_AUTO",
                    preset="AUTO_SIGMA",
                    order_placed_index=placed_idx,
                )
                res = simulate_order_comparison(win, req)
                if not res.get("touched"):
                    continue
                b["triggered_count"] += 1
                sm = res["smart_order"]
                std = res["standard_order"]
                val_pct = float(sm.get("value_added_pct", 0.0))
                # Honest signed dollar impact (includes negative floor-bounded cases too!)
                if ot in ("SMART_LIMIT", "SMART_BRACKET"):
                    signed_usd = round(float(sm.get("final_pnl_usd", 0.0)) - float(std.get("final_pnl_usd", 0.0)), 2)
                else:
                    signed_usd = round((val_pct / 100.0) * notional_per_order_usd, 2)

                b["diffs_pct"].append(val_pct)
                b["diffs_usd"].append(signed_usd)
                b["vol_preserved"].append(float(sm.get("broker_volume_preserved_pct", 100.0)))
                b["blind_vol"].append(0.0 if std.get("stranded_unfilled") else 100.0)

                z = str(sm.get("execution_zone", ""))
                if not z.startswith("ZONE_1"):
                    b["interventions_count"] += 1

                if ot == "SMART_STOP_LOSS" and sm.get("whipsaw_avoided"):
                    b["special_count"] += 1
                elif ot == "SMART_STOP_LIMIT" and std.get("stranded_unfilled"):
                    b["special_count"] += 1
                elif ot == "SMART_TAKE_PROFIT" and val_pct > 0.1:
                    b["special_count"] += 1
                elif ot == "SMART_TRAILING_STOP" and z == "ZONE_3_TOXIC_COMPRESSION":
                    b["special_count"] += 1
                elif ot == "SMART_LIMIT" and val_pct > 0.1:
                    b["special_count"] += 1
                elif ot == "SMART_BRACKET" and val_pct > 0.1:
                    b["special_count"] += 1

    special_labels = {
        "SMART_LIMIT": "Toxic entries improved",
        "SMART_STOP_LOSS": "Stop-hunt whipsaws avoided",
        "SMART_STOP_LIMIT": "Stranded gap-throughs rescued",
        "SMART_TAKE_PROFIT": "Breakouts extended above target",
        "SMART_TRAILING_STOP": "Toxic breakdown compressions",
        "SMART_BRACKET": "Full-lifecycle OCO trades improved",
    }

    rows: List[Dict[str, Any]] = []
    total_triggered = 0
    total_net_usd = 0.0
    for ot in order_types_all:
        b = buckets[ot]
        trig = b["triggered_count"]
        total_triggered += trig
        net_usd = round(sum(b["diffs_usd"]), 2)
        total_net_usd += net_usd
        inter_diffs = [d for d in b["diffs_pct"] if abs(d) > 0.001]
        improved = sum(1 for d in inter_diffs if d > 0)
        rows.append({
            "order_type": ot,
            "order_label": ot.replace("_", " ").title(),
            "windows_evaluated": b["windows_evaluated"],
            "triggered_count": trig,
            "interventions_count": b["interventions_count"],
            "intervention_rate_pct": round((b["interventions_count"] / max(1, trig)) * 100.0, 1),
            "avg_alpha_all_pct": _safe_mean(b["diffs_pct"]),
            "avg_alpha_intervened_pct": _safe_mean(inter_diffs),
            "t_stat": _compute_t_stat(b["diffs_pct"]),
            "intervention_win_rate_pct": round((improved / max(1, len(inter_diffs))) * 100.0, 1) if inter_diffs else 0.0,
            "total_net_lift_usd": net_usd,
            "avg_vol_preserved_pct": _safe_mean(b["vol_preserved"]) if b["vol_preserved"] else 100.0,
            "blind_vol_pct": _safe_mean(b["blind_vol"]) if b["blind_vol"] else 100.0,
            "special_label": special_labels[ot],
            "special_count": b["special_count"],
        })

    run_id = f"SUITE-{str(uuid.uuid4())[:8].upper()}"
    summary = {
        "run_id": run_id,
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "elapsed_seconds": round(time.time() - t_start, 2),
        "universe_size": len(series_map),
        "symbols_loaded": sorted(series_map.keys()),
        "notional_per_order_usd": notional_per_order_usd,
        "total_orders_triggered": total_triggered,
        "total_net_lift_usd": round(total_net_usd, 2),
        "order_type_results": rows,
    }
    save_suite_benchmark(run_id, summary)
    return summary
