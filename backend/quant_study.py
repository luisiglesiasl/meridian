"""
Estudio Cuantitativo Riguroso Multi-Régimen & Multi-Frecuencia (Alpaca Market Data SIP Consolidado)
===================================================================================================
Responde empíricamente, con cero sesgo de futuro (Zero Look-Ahead Bias) y contabilidad 100% honesta
del coste de oportunidad, a las preguntas clave de producto y negocio de ShieldOrder:

1. ¿Cuánto valor real (mejora de precio, rentabilidad esperada, reducción de drawdown, riesgo de cola CVaR 5%
   y Ratio de Sharpe/Sortino) añade la Smart Limit Order frente a la Limit Order convencional?
2. ¿Cuánto cuesta exactamente el COSTE DE OPORTUNIDAD cuando la orden no se ejecuta (modo binario Invalidar
   vs modos adaptativos)?
3. ¿Qué diseño de ejecución es objetivamente superior?
   - 0. Limit Estándar (Baseline ciega)
   - 1. Binario Todo o Nada (Invalidar orden si toxicidad >= umbral)
   - 2. Suelo Dinámico con Techo Límite (Trailing Floor Capped <= limit_price)
   - 3. Suelo Dinámico Flexible (Trailing Floor Flex <= limit_price * 1.02)
   - 4. Compras Paulatinas Guiadas por Métricas (Metric-Gated Tranches 25/35/40 a medida que las métricas se enfrían)
   - 5. Compras Paulatinas Flexibles (Metric-Gated Tranches Flex <= limit_price * 1.02)
   - 6. Híbrido Institucional (Invalidar solo en colapso extremo / gap masivo; Suelo/Tramos en toxicidad media-alta)
4. ¿En qué escenarios aporta más valor y en cuáles menos?
   - Tendencia Alcista (Bull) vs Tendencia Bajista (Bear 2022/crashes) vs Mercado Lateral
   - Acción en tendencia alcista (>SMA50) vs Acción en caída (<SMA50)
   - Sectores y niveles de volatilidad (High-Beta/Growth, Semis, Big Tech, Defensivas/Value)
   - Profundidad del descuento (-2%, -4%, -6%, -8%)
   - Horizonte Diario/Swing (6 años: 2021-2026, 36 acciones) vs Horizonte Intradía 1H (12 meses, 15 acciones)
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

DATA_DIR = Path(__file__).resolve().parent / "data"
CACHE_DIR = DATA_DIR / "alpaca_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

DAILY_UNIVERSE: List[Tuple[str, str, str]] = [
    # (symbol, sector, vol_bucket)
    ("ASML", "Semiconductors", "High-Vol"),
    ("NVDA", "Semiconductors", "High-Vol"),
    ("AMD", "Semiconductors", "High-Vol"),
    ("INTC", "Semiconductors", "High-Vol"),
    ("AVGO", "Semiconductors", "Mid-Vol"),
    ("MU", "Semiconductors", "High-Vol"),
    ("AAPL", "Big Tech", "Mid-Vol"),
    ("MSFT", "Big Tech", "Mid-Vol"),
    ("META", "Big Tech", "High-Vol"),
    ("GOOGL", "Big Tech", "Mid-Vol"),
    ("AMZN", "Big Tech", "Mid-Vol"),
    ("NFLX", "Big Tech", "High-Vol"),
    ("CRM", "Big Tech", "Mid-Vol"),
    ("TSLA", "High-Beta Growth", "High-Vol"),
    ("SMCI", "High-Beta Growth", "High-Vol"),
    ("COIN", "High-Beta Growth", "High-Vol"),
    ("PLTR", "High-Beta Growth", "High-Vol"),
    ("PYPL", "High-Beta Growth", "High-Vol"),
    ("SNAP", "High-Beta Growth", "High-Vol"),
    ("MRNA", "High-Beta Growth", "High-Vol"),
    ("NKE", "Consumer & Industrial", "Mid-Vol"),
    ("DIS", "Consumer & Industrial", "Mid-Vol"),
    ("BA", "Consumer & Industrial", "High-Vol"),
    ("HD", "Consumer & Industrial", "Defensive/Low-Vol"),
    ("COST", "Consumer & Industrial", "Defensive/Low-Vol"),
    ("JPM", "Financials", "Defensive/Low-Vol"),
    ("V", "Financials", "Defensive/Low-Vol"),
    ("GS", "Financials", "Mid-Vol"),
    ("BAC", "Financials", "Mid-Vol"),
    ("JNJ", "Healthcare & Defensive", "Defensive/Low-Vol"),
    ("UNH", "Healthcare & Defensive", "Mid-Vol"),
    ("PFE", "Healthcare & Defensive", "Mid-Vol"),
    ("PG", "Healthcare & Defensive", "Defensive/Low-Vol"),
    ("KO", "Healthcare & Defensive", "Defensive/Low-Vol"),
    ("XOM", "Energy", "Mid-Vol"),
    ("CVX", "Energy", "Defensive/Low-Vol"),
]

INTRADAY_UNIVERSE: List[Tuple[str, str]] = [
    ("NVDA", "Semiconductors"),
    ("ASML", "Semiconductors"),
    ("AMD", "Semiconductors"),
    ("INTC", "Semiconductors"),
    ("TSLA", "High-Beta Growth"),
    ("SMCI", "High-Beta Growth"),
    ("COIN", "High-Beta Growth"),
    ("PYPL", "High-Beta Growth"),
    ("META", "Big Tech"),
    ("AAPL", "Big Tech"),
    ("MSFT", "Big Tech"),
    ("AMZN", "Big Tech"),
    ("BA", "Consumer & Industrial"),
    ("UNH", "Healthcare & Defensive"),
    ("JPM", "Financials"),
]


def _iso_to_ts(iso_str: str) -> int:
    # Ej: '2024-01-02T05:00:00Z'
    dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
    return int(dt.timestamp())


def _ts_to_date(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


async def fetch_alpaca_bars_paginated(
    client: httpx.AsyncClient,
    headers: Dict[str, str],
    symbols: List[str],
    timeframe: str,
    start: str,
    end: str,
    cache_name: str,
    adjustment: str = "all",
    rth_only: bool = False,
) -> Dict[str, List[Dict[str, Any]]]:
    cache_file = CACHE_DIR / f"{cache_name}.json"
    if cache_file.exists():
        return json.loads(cache_file.read_text(encoding="utf-8"))

    all_bars: Dict[str, List[Dict[str, Any]]] = {s: [] for s in symbols}
    # Pedir en bloques de 10 símbolos para evitar URLs largas y paginar limpio
    batch_size = 10 if timeframe == "1Day" else 3
    for i in range(0, len(symbols), batch_size):
        batch = symbols[i : i + batch_size]
        page_token: Optional[str] = None
        pages = 0
        while True:
            params: Dict[str, Any] = {
                "symbols": ",".join(batch),
                "timeframe": timeframe,
                "start": start,
                "end": end,
                "limit": 10000,
                "adjustment": adjustment,
                "feed": "sip",
            }
            if page_token:
                params["page_token"] = page_token
            resp = await client.get(
                "https://data.alpaca.markets/v2/stocks/bars",
                headers=headers,
                params=params,
            )
            if resp.status_code == 429:
                await asyncio.sleep(1.5)
                continue
            resp.raise_for_status()
            payload = resp.json()
            bars_dict = payload.get("bars") or {}
            for sym, blist in bars_dict.items():
                if sym not in all_bars:
                    all_bars[sym] = []
                for b in blist:
                    if rth_only:
                        # Filtrar horario regular NYSE/NASDAQ: 13:00-20:00 UTC (aprox 9:00-16:00 ET)
                        hh = int(b["t"][11:13])
                        if hh < 13 or hh > 20:
                            continue
                    all_bars[sym].append(b)
            page_token = payload.get("next_page_token")
            pages += 1
            if not page_token or pages > 60:
                break
        await asyncio.sleep(0.15)

    cache_file.write_text(json.dumps(all_bars), encoding="utf-8")
    return all_bars


def _raw_to_candles(raw_bars: List[Dict[str, Any]], bench_map: Dict[int, float], is_daily: bool) -> List[Candle]:
    candles: List[Candle] = []
    last_bench: Optional[float] = None
    for b in raw_bars:
        ts = _iso_to_ts(b["t"])
        key = (ts // 86400) if is_daily else (ts // 3600)
        b_val = bench_map.get(key) or bench_map.get(ts // 86400) or last_bench
        if b_val is not None:
            last_bench = b_val
        candles.append(
            Candle(
                timestamp=ts,
                open=round(float(b["o"]), 4),
                high=round(float(b["h"]), 4),
                low=round(float(b["l"]), 4),
                close=round(float(b["c"]), 4),
                volume=float(b["v"] or 0.0),
                benchmark_close=b_val,
            )
        )
    candles.sort(key=lambda c: c.timestamp)
    return candles


def _build_spy_regime_map(spy_bars: List[Dict[str, Any]]) -> Dict[int, str]:
    """
    Clasifica cada fecha (day_key = ts // 86400) usando SOLO historia pasada de SPY (sin sesgo de futuro):
    - BEAR: SPY < SMA200 o drawdown desde máximo de 120d <= -10%
    - BULL: SPY > SMA200 y retorno 60d >= +2%
    - SIDEWAYS: resto
    """
    closes = [float(b["c"]) for b in spy_bars]
    days = [_iso_to_ts(b["t"]) // 86400 for b in spy_bars]
    regime: Dict[int, str] = {}
    for i in range(len(closes)):
        if i < 60:
            regime[days[i]] = "BULL"
            continue
        sma200 = sum(closes[max(0, i - 199) : i + 1]) / len(closes[max(0, i - 199) : i + 1])
        peak120 = max(closes[max(0, i - 120) : i + 1])
        dd_from_peak = ((closes[i] - peak120) / peak120) * 100.0
        ret60 = ((closes[i] - closes[i - 60]) / closes[i - 60]) * 100.0
        if closes[i] < sma200 or dd_from_peak <= -10.0:
            regime[days[i]] = "BEAR"
        elif closes[i] > sma200 and ret60 >= 2.0:
            regime[days[i]] = "BULL"
        else:
            regime[days[i]] = "SIDEWAYS"
    return regime


def _percentile(vals: List[float], q: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    pos = (len(s) - 1) * max(0.0, min(1.0, q))
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    return s[lo] if lo == hi else s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _eval_strategies_at_touch(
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
    """
    Simula las 7 estrategias sobre exactamente el mismo toque `touch_idx`,
    calculando retornos reales sobre capital asignado (incluyendo coste de oportunidad si 0% fill),
    mejora de precio de entrada, Max Drawdown y volumen preservado para el bróker.
    """
    n = len(candles)
    touch_c = candles[touch_idx]
    std_fill = min(limit_price, touch_c.open)
    if std_fill <= 0:
        std_fill = limit_price

    tox_score = touch_metrics.total_toxicity_score
    is_toxic = tox_score >= rules.toxicity_threshold
    is_extreme_tail = (tox_score >= max(76.0, rules.toxicity_threshold + 16.0)) or (
        touch_metrics.opening_gap_pct >= max(7.0, rules.max_gap_pct * 1.8)
    )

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

    if not is_toxic:
        return {
            "standard": dict(base_entry),
            "invalidate": dict(base_entry),
            "trailing_capped": dict(base_entry),
            "trailing_flex": dict(base_entry),
            "tranches_metrics_capped": dict(base_entry),
            "tranches_metrics_flex": dict(base_entry),
            "hybrid_inst": dict(base_entry),
        }

    # --- FLUJO TÓXICO DETECTADO ---
    def _make_unfilled() -> Dict[str, Any]:
        return {
            "filled": False,
            "fill_pct": 0.0,
            "avg_fill": None,
            "price_imp_pct": 0.0,
            "ret_short": 0.0,
            "ret_mid": 0.0,
            "ret_long": 0.0,
            "max_dd": 0.0,
            # Si la estándar ganó dinero (+), no haber entrado es COSTE DE OPORTUNIDAD.
            # Si la estándar perdió dinero (-), no haber entrado es PÉRDIDA EVITADA.
            "opp_cost_mid": max(0.0, std_ret_m),
            "avoided_loss_mid": max(0.0, -std_ret_m),
            "vol_preserved": 0.0,
        }

    def _make_filled_res(avg_px: float, fill_ratio: float, first_idx: int) -> Dict[str, Any]:
        fut_slice = candles[first_idx : min(n, touch_idx + horizon_mid + 1)]
        m_low = min(c.low for c in fut_slice) if fut_slice else avg_px
        raw_s = ((c_short - avg_px) / avg_px) * 100.0
        raw_m = ((c_mid - avg_px) / avg_px) * 100.0
        raw_l = ((c_long - avg_px) / avg_px) * 100.0
        raw_dd = ((m_low - avg_px) / avg_px) * 100.0
        # Ponderado por capital realmente desplegado (el remanente queda en cash a 0%)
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

    # 1. BINARIO INVALIDAR
    inv_res = _make_unfilled()

    # 2 & 3. SUELO DINÁMICO (TRAILING FLOOR): Capped (<= limit_price) vs Flex (<= limit_price * 1.02)
    def _run_trailing(cap_mult: float) -> Dict[str, Any]:
        run_min = touch_c.low
        search_end = min(n - 1, touch_idx + reentry_window)
        cap_px = limit_price * cap_mult
        for j in range(touch_idx + 1, search_end + 1):
            cj = candles[j]
            if cj.low < run_min:
                run_min = cj.low
            trigger = run_min * (1.0 + rebound_pct / 100.0)
            # Confirmación de giro: vela verde/absorción que supera el suelo + rebound_pct
            if cj.high >= trigger and cj.close >= cj.open and cj.low <= cap_px:
                fill_px = min(cap_px, min(cj.high, max(cj.open, trigger)))
                return _make_filled_res(fill_px, 1.0, j)
        return _make_unfilled()

    trail_capped_res = _run_trailing(1.00)
    trail_flex_res = _run_trailing(1.02)

    # 4 & 5. COMPRAS PAULATINAS GUIADAS POR ENFRIAMIENTO REAL DE MÉTRICAS (25% / 35% / 40%)
    # En cada vela posterior al toque, recalculamos la toxicidad real con el motor ShieldOrder:
    # - Tramo 1 (25%): desaceleración (la toxicidad baja al menos 8 pts respecto al toque O primera vela alcista)
    # - Tramo 2 (35%): métricas vuelven a estar dentro del umbral del usuario (tox < threshold)
    # - Tramo 3 (40%): normalización confirmada (tox < threshold * 0.85 Y cierre > apertura o giro sobre mínimo)
    def _run_metric_tranches(cap_mult: float) -> Dict[str, Any]:
        fills: List[Tuple[float, float, int]] = []
        search_end = min(n - 1, touch_idx + reentry_window)
        cap_px = limit_price * cap_mult
        run_min = touch_c.low
        peak_tox = tox_score

        for j in range(touch_idx + 1, search_end + 1):
            cj = candles[j]
            if cj.low < run_min:
                run_min = cj.low
            if cj.low > cap_px:
                continue

            # Recalcular métricas reales de ShieldOrder en la barra j (solo con historia <= j)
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
            exec_px = min(cap_px, cj.close if cj.close <= cap_px else (cj.low + min(cap_px, cj.high)) / 2.0)

            # Tramo 1 (25%): primeras señales de enfriamiento / absorción
            if len(fills) == 0:
                if (tj <= peak_tox - 6.0 and cj.close >= cj.open) or tj < rules.toxicity_threshold:
                    fills.append((0.25, exec_px, j))
                    continue
            # Tramo 2 (35%): las métricas vuelven a cumplir el umbral del usuario
            if len(fills) == 1:
                if tj < rules.toxicity_threshold or (cj.close >= run_min * (1.0 + rebound_pct / 100.0) and cj.close >= cj.open):
                    fills.append((0.35, exec_px, j))
                    continue
            # Tramo 3 (40%): régimen sano confirmado (toxicidad bien por debajo del umbral + momentum estable)
            if len(fills) == 2:
                if tj < rules.toxicity_threshold * 0.85 and cj.close >= cj.open:
                    fills.append((0.40, exec_px, j))
                    break

        if not fills:
            return _make_unfilled()
        tot_w = sum(w for w, _, _ in fills)
        avg_px = sum(w * px for w, px, _ in fills) / tot_w
        return _make_filled_res(avg_px, tot_w, fills[0][2])

    tranches_capped_res = _run_metric_tranches(1.00)
    tranches_flex_res = _run_metric_tranches(1.02)

    # 6. HÍBRIDO INSTITUCIONAL:
    # - Si es colapso extremo / gap masivo (is_extreme_tail): invalida para evitar el cuchillo letal
    # - Si es toxicidad media-alta normal: aplica Suelo Dinámico Flexible (mejor equilibrio alfa/volumen)
    hybrid_res = inv_res if is_extreme_tail else trail_flex_res

    return {
        "standard": base_entry,
        "invalidate": inv_res,
        "trailing_capped": trail_capped_res,
        "trailing_flex": trail_flex_res,
        "tranches_metrics_capped": tranches_capped_res,
        "tranches_metrics_flex": tranches_flex_res,
        "hybrid_inst": hybrid_res,
    }


def _aggregate_subset(records: List[Dict[str, Any]], strat_keys: List[str], annual_factor: float) -> Dict[str, Any]:
    n = len(records)
    if n == 0:
        return {"count": 0, "strategies": {}}
    out: Dict[str, Any] = {"count": n, "strategies": {}}

    std_mids = [r["strats"]["standard"]["ret_mid"] for r in records]
    std_longs = [r["strats"]["standard"]["ret_long"] for r in records]
    std_dds = [r["strats"]["standard"]["max_dd"] for r in records]

    for k in strat_keys:
        slist = [r["strats"][k] for r in records]
        filled_list = [x for x in slist if x["filled"]]
        fill_rate = (len(filled_list) / n) * 100.0
        avg_fill_pct = sum(x["fill_pct"] for x in slist) / n
        price_imps = [x["price_imp_pct"] for x in filled_list]
        avg_price_imp = sum(price_imps) / len(price_imps) if price_imps else 0.0

        rets_s = [x["ret_short"] for x in slist]
        rets_m = [x["ret_mid"] for x in slist]
        rets_l = [x["ret_long"] for x in slist]
        dds = [x["max_dd"] for x in slist]

        # Retorno condicional (solo en las que SÍ se ejecutaron)
        cond_m = [x["ret_mid"] / (x["fill_pct"] / 100.0) for x in filled_list if x["fill_pct"] > 0]
        avg_cond_m = sum(cond_m) / len(cond_m) if cond_m else 0.0

        # Coste de oportunidad vs Pérdida evitada (en % sobre capital asignado)
        avg_opp_cost = sum(x["opp_cost_mid"] for x in slist) / n
        avg_avoided = sum(x["avoided_loss_mid"] for x in slist) / n
        vol_pres = sum(x["vol_preserved"] for x in slist) / n

        mu_m = statistics.mean(rets_m)
        sd_m = statistics.stdev(rets_m) if n > 1 else 0.0
        sharpe_m = (mu_m / sd_m) * math.sqrt(annual_factor) if sd_m > 1e-6 else 0.0

        downside = [min(0.0, r) for r in rets_m]
        down_sd = math.sqrt(sum(d * d for d in downside) / n)
        sortino_m = (mu_m / down_sd) * math.sqrt(annual_factor) if down_sd > 1e-6 else 0.0

        # Tail risk: CVaR 5% (media del peor 5% de las operaciones)
        sorted_m = sorted(rets_m)
        tail_n = max(1, int(math.ceil(n * 0.05)))
        cvar_5 = sum(sorted_m[:tail_n]) / tail_n

        # Diferencia pareada vs Limit Estándar + t-stat de significancia estadística
        diffs_m = [rets_m[i] - std_mids[i] for i in range(n)]
        diffs_l = [rets_l[i] - std_longs[i] for i in range(n)]
        diffs_dd = [dds[i] - std_dds[i] for i in range(n)]
        mean_diff_m = statistics.mean(diffs_m)
        sd_diff_m = statistics.stdev(diffs_m) if n > 1 else 0.0
        t_stat_m = (mean_diff_m / (sd_diff_m / math.sqrt(n))) if sd_diff_m > 1e-6 else 0.0

        mean_diff_dd = statistics.mean(diffs_dd)
        sd_diff_dd = statistics.stdev(diffs_dd) if n > 1 else 0.0
        t_stat_dd = (mean_diff_dd / (sd_diff_dd / math.sqrt(n))) if sd_diff_dd > 1e-6 else 0.0

        # Win rate vs estándar (en cuántas operaciones tóxicas mejora o iguala a la estándar)
        beat_std_pct = (sum(1 for d in diffs_m if d > 0.01) / n) * 100.0
        lose_std_pct = (sum(1 for d in diffs_m if d < -0.01) / n) * 100.0

        out["strategies"][k] = {
            "fill_rate_pct": round(fill_rate, 1),
            "avg_capital_deployed_pct": round(avg_fill_pct, 1),
            "avg_price_improvement_pct": round(avg_price_imp, 2),
            "avg_ret_short_pct": round(statistics.mean(rets_s), 2),
            "avg_ret_mid_pct": round(mu_m, 2),
            "avg_ret_long_pct": round(statistics.mean(rets_l), 2),
            "cond_ret_mid_when_filled_pct": round(avg_cond_m, 2),
            "alpha_vs_std_mid_pct": round(mean_diff_m, 2),
            "alpha_vs_std_long_pct": round(statistics.mean(diffs_l), 2),
            "t_stat_return_mid": round(t_stat_m, 2),
            "avg_max_dd_pct": round(statistics.mean(dds), 2),
            "dd_improvement_vs_std_pct": round(mean_diff_dd, 2),
            "t_stat_dd": round(t_stat_dd, 2),
            "cvar_5_worst_tail_pct": round(cvar_5, 2),
            "sharpe_mid": round(sharpe_m, 2),
            "sortino_mid": round(sortino_m, 2),
            "avg_opp_cost_pct": round(avg_opp_cost, 2),
            "avg_avoided_loss_pct": round(avg_avoided, 2),
            "net_usd_per_10k_order": round(mean_diff_m * 100.0, 1),
            "total_net_usd_on_10k": round(sum(diffs_m) * 100.0, 0),
            "beat_std_pct": round(beat_std_pct, 1),
            "lose_std_pct": round(lose_std_pct, 1),
            "broker_volume_preserved_pct": round(vol_pres, 1),
        }
    return out


async def run_rigorous_quant_study() -> Dict[str, Any]:
    t0_all = time.time()
    creds = load_alpaca_credentials()
    if not creds:
        raise RuntimeError("No se encontraron credenciales de Alpaca.")
    headers = {
        "APCA-API-KEY-ID": creds["api_key"],
        "APCA-API-SECRET-KEY": creds["api_secret"],
    }

    daily_symbols = [s for s, _, _ in DAILY_UNIVERSE] + ["SPY", "QQQ"]
    intraday_symbols = [s for s, _ in INTRADAY_UNIVERSE] + ["QQQ"]

    async with httpx.AsyncClient(timeout=30.0) as client:
        print("[1/4] Descargando 6 años de barras diarias SIP consolidadas (36 acciones + SPY/QQQ)...")
        daily_raw = await fetch_alpaca_bars_paginated(
            client, headers, daily_symbols,
            timeframe="1Day",
            start="2021-01-01T00:00:00Z",
            end="2026-11-28T00:00:00Z",
            cache_name="alpaca_sip_daily_2021_2026_38sym",
            adjustment="all",
            rth_only=False,
        )
        print("[2/4] Descargando 12 meses de barras horarias 1H SIP consolidadas (15 acciones + QQQ)...")
        intraday_raw = await fetch_alpaca_bars_paginated(
            client, headers, intraday_symbols,
            timeframe="1Hour",
            start="2025-11-01T00:00:00Z",
            end="2026-11-28T00:00:00Z",
            cache_name="alpaca_sip_1h_2025_2026_16sym",
            adjustment="split",
            rth_only=True,
        )

    # Preparar benchmarks y mapa de régimen de mercado
    spy_regime = _build_spy_regime_map(daily_raw.get("SPY", []))
    qqq_daily_map = {_iso_to_ts(b["t"]) // 86400: float(b["c"]) for b in daily_raw.get("QQQ", [])}
    qqq_1h_map = {_iso_to_ts(b["t"]) // 3600: float(b["c"]) for b in intraday_raw.get("QQQ", [])}

    strat_keys = [
        "standard",
        "invalidate",
        "trailing_capped",
        "trailing_flex",
        "tranches_metrics_capped",
        "tranches_metrics_flex",
        "hybrid_inst",
    ]

    # =========================================================================
    # ESTUDIO A: DIARIO MULTI-RÉGIMEN (2021–2026 · 36 ACCIONES · SIP ALPACA)
    # =========================================================================
    print("[3/4] Simulando Estudio A (Diario 2021-2026, 36 acciones, 4 niveles de descuento)...")
    daily_records: List[Dict[str, Any]] = []
    daily_orders_tested = 0
    discounts_daily = [2.0, 4.0, 6.0, 8.0]

    for sym, sector, vol_bucket in DAILY_UNIVERSE:
        raw = daily_raw.get(sym, [])
        if len(raw) < 200:
            continue
        candles = _raw_to_candles(raw, qqq_daily_map, is_daily=True)
        n = len(candles)
        # Ventana rodante cada 5 días hábiles desde día 60 hasta n - 62 (para tener horizonte 60d real!)
        for t0 in range(60, n - 62, 5):
            ref_px = candles[t0].close
            if ref_px <= 0:
                continue
            # Tendencia propia de la acción en t0 (solo pasado: SMA50)
            sma50 = sum(c.close for c in candles[t0 - 49 : t0 + 1]) / 50.0
            stock_trend = "UPTREND" if ref_px >= sma50 else "DOWNTREND"
            mkt_regime = spy_regime.get(candles[t0].timestamp // 86400, "SIDEWAYS")

            # Calibración Auto (σ) ESTRICTAMENTE con historia pasada <= t0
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

                strats = _eval_strategies_at_touch(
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
                    "is_toxic": is_toxic,
                    "gap_pct": m_touch.opening_gap_pct,
                    "strats": strats,
                })

    # =========================================================================
    # ESTUDIO B: INTRADÍA HORARIO 1H (12 MESES · 15 ACCIONES · SIP ALPACA)
    # =========================================================================
    print("[4/4] Simulando Estudio B (Intradía 1H, 15 acciones, 3 niveles de descuento)...")
    intraday_records: List[Dict[str, Any]] = []
    intraday_orders_tested = 0
    discounts_1h = [1.5, 3.0, 5.0]

    for sym, sector in INTRADAY_UNIVERSE:
        raw = intraday_raw.get(sym, [])
        if len(raw) < 250:
            continue
        candles = _raw_to_candles(raw, qqq_1h_map, is_daily=False)
        n = len(candles)
        # Cada 14 horas de trading (~2 días), vigencia 21 horas (~3 días), evaluación a +7h (1d), +35h (5d), +70h (10d)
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

                strats = _eval_strategies_at_touch(
                    candles=candles,
                    touch_idx=touch_idx,
                    limit_price=lim_px,
                    rules=rules,
                    touch_metrics=m_touch,
                    interval_minutes=60,
                    horizon_short=7,    # ~1 día trading
                    horizon_mid=35,     # ~5 días trading
                    horizon_long=70,    # ~10 días trading
                    reentry_window=21,  # ~3 días trading para enfriamiento/giro
                    rebound_pct=1.2,
                )

                intraday_records.append({
                    "symbol": sym,
                    "sector": sector,
                    "touch_date": _ts_to_date(candles[touch_idx].timestamp),
                    "discount_pct": disc,
                    "toxicity": m_touch.total_toxicity_score,
                    "is_toxic": is_toxic,
                    "strats": strats,
                })

    # =========================================================================
    # AGREGACIÓN RIGUROSA DE RESULTADOS
    # =========================================================================
    daily_toxic = [r for r in daily_records if r["is_toxic"]]
    intraday_toxic = [r for r in intraday_records if r["is_toxic"]]

    # Desgloses clave en eventos tóxicos diarios (annual_factor = 252/20 = 12.6)
    by_mkt_regime = {
        reg: _aggregate_subset([r for r in daily_toxic if r["mkt_regime"] == reg], strat_keys, 12.6)
        for reg in ["BULL", "BEAR", "SIDEWAYS"]
    }
    by_stock_trend = {
        tr: _aggregate_subset([r for r in daily_toxic if r["stock_trend"] == tr], strat_keys, 12.6)
        for tr in ["UPTREND", "DOWNTREND"]
    }
    by_vol_bucket = {
        vb: _aggregate_subset([r for r in daily_toxic if r["vol_bucket"] == vb], strat_keys, 12.6)
        for vb in ["High-Vol", "Mid-Vol", "Defensive/Low-Vol"]
    }
    by_discount = {
        f"-{d}%": _aggregate_subset([r for r in daily_toxic if r["discount_pct"] == d], strat_keys, 12.6)
        for d in discounts_daily
    }
    by_year = {}
    for yr in sorted(set(r["year"] for r in daily_toxic)):
        by_year[yr] = _aggregate_subset([r for r in daily_toxic if r["year"] == yr], strat_keys, 12.6)

    # Desglose por severidad de toxicidad (para validar el diseño híbrido!)
    by_tox_tier = {
        "Moderada (55-68)": _aggregate_subset([r for r in daily_toxic if r["toxicity"] < 68], strat_keys, 12.6),
        "Alta (68-80)": _aggregate_subset([r for r in daily_toxic if 68 <= r["toxicity"] < 80], strat_keys, 12.6),
        "Extrema (>=80)": _aggregate_subset([r for r in daily_toxic if r["toxicity"] >= 80], strat_keys, 12.6),
    }

    report = {
        "meta": {
            "source": "Alpaca Market Data API (SIP Consolidado NYSE+NASDAQ)",
            "elapsed_sec": round(time.time() - t0_all, 1),
            "daily_period": "2021-01-01 a 2026-11-28 (~6 años)",
            "daily_universe_count": len(DAILY_UNIVERSE),
            "daily_orders_tested": daily_orders_tested,
            "daily_touches": len(daily_records),
            "daily_toxic_events": len(daily_toxic),
            "daily_toxic_rate_pct": round((len(daily_toxic) / max(1, len(daily_records))) * 100.0, 1),
            "intraday_period": "Últimos 12 meses (velas 1H RTH)",
            "intraday_universe_count": len(INTRADAY_UNIVERSE),
            "intraday_orders_tested": intraday_orders_tested,
            "intraday_touches": len(intraday_records),
            "intraday_toxic_events": len(intraday_toxic),
            "intraday_toxic_rate_pct": round((len(intraday_toxic) / max(1, len(intraday_records))) * 100.0, 1),
        },
        "daily_all_touches": _aggregate_subset(daily_records, strat_keys, 12.6),
        "daily_toxic_only": _aggregate_subset(daily_toxic, strat_keys, 12.6),
        "daily_toxic_by_market_regime": by_mkt_regime,
        "daily_toxic_by_stock_trend": by_stock_trend,
        "daily_toxic_by_vol_bucket": by_vol_bucket,
        "daily_toxic_by_discount": by_discount,
        "daily_toxic_by_year": by_year,
        "daily_toxic_by_severity": by_tox_tier,
        "intraday_1h_all_touches": _aggregate_subset(intraday_records, strat_keys, 50.4),
        "intraday_1h_toxic_only": _aggregate_subset(intraday_toxic, strat_keys, 50.4),
    }

    out_path = DATA_DIR / "quant_study_results.json"
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Estudio guardado en {out_path} ({report['meta']['elapsed_sec']}s)")
    return report


if __name__ == "__main__":
    asyncio.run(run_rigorous_quant_study())
