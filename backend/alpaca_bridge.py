"""
Conector Real con Alpaca Markets Paper Trading API (Acciones EE.UU. · $100k virtuales gratis):
- Verifica credenciales y obtiene estado real de la cuenta ($ equity, cash, buying_power),
  reloj de mercado (NYSE/NASDAQ abierto o cerrado) y posiciones reales en Alpaca Paper.
- Obtiene cotizaciones reales (Bid/Ask/Spread real en bps) y velas reales desde Alpaca Market Data
  (con respaldo automático de Yahoo Finance cuando el mercado está cerrado o en plan IEX gratuito).
- Ejecuta y monitoriza Órdenes A/B Reales ("Shadow Orders"):
  * Retiene la orden como sintética en ShieldOrder (nunca la deja ciega en el libro de bolsa).
  * Registra el punto exacto donde una Limit Order Estándar se habría llenado.
  * Evalúa la toxicidad en el toque con spread real y decide:
    - Sano -> Envía la orden real a Alpaca Paper (`POST /v2/orders`) y guarda el `alpaca_order_id`.
    - Tóxico -> Aplica `INVALIDATE`, `SMART_TRANCHES` (envía tramos reales al estabilizarse),
      `TRAILING_FLOOR` (persigue la caída y compra en giro real) o `REQUIRE_CONFIRMATION`.
  * Calcula el ahorro real en $ y %, el volumen preservado para el bróker y genera recibo SHA-256.
"""

from __future__ import annotations
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple
import httpx

from engine import (
    Candle,
    RiskRules,
    evaluate_toxicity_at_index,
    get_preset_rules,
    build_mifid_audit_receipt,
    is_tail_precision_dangerous,
    resolve_execution_zone,
)
from market_data import fetch_real_market_data
from lab_db import (
    load_alpaca_credentials,
    save_alpaca_credentials,
    clear_alpaca_credentials,
    upsert_shadow_order,
    list_shadow_orders,
    get_shadow_orders_summary,
)

ALPACA_PAPER_BASE = "https://paper-api.alpaca.markets/v2"
ALPACA_DATA_BASE = "https://data.alpaca.markets/v2"

# Caché en memoria (6 horas) para detección gratuita de ventana de Earnings vía Yahoo Finance
_EARNINGS_CACHE: Dict[str, Tuple[float, bool, Optional[str]]] = {}


async def check_upcoming_earnings(symbol: str) -> Tuple[bool, Optional[str]]:
    """
    Comprueba gratuitamente si el activo tiene presentación de resultados (Earnings)
    en la ventana crítica [-1 día, +2 días] usando Yahoo Finance (con caché de 6h).
    """
    sym = symbol.strip().upper()
    now_ts = time.time()
    cached = _EARNINGS_CACHE.get(sym)
    if cached and (now_ts - cached[0]) < 21600:
        return cached[1], cached[2]

    url = f"https://query1.finance.yahoo.com/v7/finance/quote?symbols={sym}"
    try:
        async with httpx.AsyncClient(timeout=5.0, headers={"User-Agent": "Mozilla/5.0"}) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                results = (resp.json().get("quoteResponse") or {}).get("result") or []
                if results:
                    q = results[0]
                    earn_ts = q.get("earningsTimestamp") or q.get("earningsTimestampStart")
                    if earn_ts:
                        diff_days = (float(earn_ts) - now_ts) / 86400.0
                        if -1.0 <= diff_days <= 2.2:
                            dt_str = time.strftime("%Y-%m-%d", time.gmtime(float(earn_ts)))
                            lbl = f"Earnings Guard ({dt_str})"
                            _EARNINGS_CACHE[sym] = (now_ts, True, lbl)
                            return True, lbl
    except Exception:
        pass

    _EARNINGS_CACHE[sym] = (now_ts, False, None)
    return False, None


async def fetch_alpaca_clock(creds: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Consulta el reloj oficial NYSE/NASDAQ de Alpaca Paper Trading."""
    creds = creds or load_alpaca_credentials()
    if not creds:
        return {"is_open": False, "timestamp": None, "next_open": None, "next_close": None, "connected": False}
    headers = _alpaca_headers(creds["api_key"], creds["api_secret"])
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(f"{ALPACA_PAPER_BASE}/clock", headers=headers)
            if resp.status_code == 200:
                clk = resp.json()
                return {
                    "connected": True,
                    "is_open": bool(clk.get("is_open", False)),
                    "timestamp": clk.get("timestamp"),
                    "next_open": clk.get("next_open"),
                    "next_close": clk.get("next_close"),
                }
    except Exception:
        pass
    return {"is_open": False, "timestamp": None, "next_open": None, "next_close": None, "connected": False}


def _alpaca_headers(api_key: str, api_secret: str) -> Dict[str, str]:
    return {
        "APCA-API-KEY-ID": api_key.strip(),
        "APCA-API-SECRET-KEY": api_secret.strip(),
        "Accept": "application/json",
        "Content-Type": "application/json",
    }


async def verify_alpaca_connection(
    api_key: Optional[str] = None,
    api_secret: Optional[str] = None,
    persist: bool = False,
) -> Dict[str, Any]:
    """Valida la conexión real contra Alpaca Paper Trading y devuelve cuenta, reloj y órdenes."""
    creds = None
    if api_key and api_secret:
        creds = {"api_key": api_key.strip(), "api_secret": api_secret.strip(), "paper": True}
    else:
        creds = load_alpaca_credentials()

    if not creds:
        return {
            "connected": False,
            "mode": "DISCONNECTED",
            "message": "Sin claves configuradas. Conecta tu cuenta gratuita de Alpaca Paper Trading ($100,000 virtuales).",
            "shadow_summary": get_shadow_orders_summary(),
        }

    headers = _alpaca_headers(creds["api_key"], creds["api_secret"])
    async with httpx.AsyncClient(timeout=12.0) as client:
        acc_resp = await client.get(f"{ALPACA_PAPER_BASE}/account", headers=headers)
        if acc_resp.status_code == 401 or acc_resp.status_code == 403:
            return {
                "connected": False,
                "mode": "AUTH_ERROR",
                "message": "Credenciales de Alpaca Paper rechazadas (401/403). Verifica tu Key ID y Secret Key de Paper Trading.",
                "shadow_summary": get_shadow_orders_summary(),
            }
        acc_resp.raise_for_status()
        acc = acc_resp.json()

        clk_resp = await client.get(f"{ALPACA_PAPER_BASE}/clock", headers=headers)
        clk = clk_resp.json() if clk_resp.status_code == 200 else {}

        pos_resp = await client.get(f"{ALPACA_PAPER_BASE}/positions", headers=headers)
        positions = pos_resp.json() if pos_resp.status_code == 200 else []

        ord_resp = await client.get(
            f"{ALPACA_PAPER_BASE}/orders",
            headers=headers,
            params={"status": "all", "limit": 15, "direction": "desc"},
        )
        alpaca_orders = ord_resp.json() if ord_resp.status_code == 200 else []

    if persist and api_key and api_secret:
        save_alpaca_credentials(api_key, api_secret, paper=True)

    return {
        "connected": True,
        "mode": "ALPACA_PAPER_LIVE",
        "account": {
            "account_number": acc.get("account_number"),
            "status": acc.get("status"),
            "currency": acc.get("currency", "USD"),
            "equity": round(float(acc.get("equity", 0.0)), 2),
            "cash": round(float(acc.get("cash", 0.0)), 2),
            "buying_power": round(float(acc.get("buying_power", 0.0)), 2),
            "portfolio_value": round(float(acc.get("portfolio_value", 0.0)), 2),
            "daytrade_count": acc.get("daytrade_count", 0),
        },
        "clock": {
            "is_open": bool(clk.get("is_open", False)),
            "timestamp": clk.get("timestamp"),
            "next_open": clk.get("next_open"),
            "next_close": clk.get("next_close"),
        },
        "alpaca_positions": [
            {
                "symbol": p.get("symbol"),
                "qty": float(p.get("qty", 0)),
                "avg_entry_price": round(float(p.get("avg_entry_price", 0)), 2),
                "current_price": round(float(p.get("current_price", 0)), 2),
                "market_value": round(float(p.get("market_value", 0)), 2),
                "unrealized_pl": round(float(p.get("unrealized_pl", 0)), 2),
                "unrealized_plpc": round(float(p.get("unrealized_plpc", 0)) * 100.0, 2),
            }
            for p in positions[:15]
        ],
        "recent_alpaca_orders": [
            {
                "id": o.get("id"),
                "symbol": o.get("symbol"),
                "side": (o.get("side") or "").upper(),
                "qty": o.get("qty"),
                "type": o.get("type"),
                "limit_price": o.get("limit_price"),
                "filled_avg_price": o.get("filled_avg_price"),
                "status": o.get("status"),
                "created_at": o.get("created_at"),
            }
            for o in alpaca_orders[:15]
        ],
        "shadow_summary": get_shadow_orders_summary(),
    }


async def fetch_alpaca_live_quote(symbol: str, creds: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Obtiene Bid/Ask/Last y Spread real (bps) desde Alpaca Market Data API."""
    creds = creds or load_alpaca_credentials()
    if not creds:
        return None
    headers = _alpaca_headers(creds["api_key"], creds["api_secret"])
    sym = symbol.strip().upper()
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(
                f"{ALPACA_DATA_BASE}/stocks/{sym}/snapshot",
                headers=headers,
                params={"feed": "iex"},
            )
            if resp.status_code != 200:
                return None
            snap = resp.json()
            lq = snap.get("latestQuote") or {}
            lt = snap.get("latestTrade") or {}
            dbar = snap.get("dailyBar") or {}
            bid = float(lq.get("bp") or 0.0)
            ask = float(lq.get("ap") or 0.0)
            last = float(lt.get("p") or dbar.get("c") or 0.0)
            if last <= 0 and bid > 0 and ask > 0:
                last = (bid + ask) / 2.0
            if last <= 0:
                return None

            # Filtrar puntas Bid/Ask residuales o ilíquidas fuera de horario (spread > 150 bps o desvío > 2.5% vs último cruce)
            spread_bps = None
            quote_valid = False
            if bid > 0 and ask > bid:
                mid = (bid + ask) / 2.0
                cand_spread = round(((ask - bid) / mid) * 10_000.0, 1)
                if cand_spread <= 150.0 and abs(mid - last) / max(1e-6, last) <= 0.025:
                    spread_bps = cand_spread
                    quote_valid = True

            return {
                "symbol": sym,
                "bid": round(bid, 2) if quote_valid else round(last, 2),
                "ask": round(ask, 2) if quote_valid else round(last, 2),
                "last": round(last, 2),
                "spread_bps": spread_bps,
                "quote_valid": quote_valid,
                "source": "Alpaca IEX Live",
            }
    except Exception:
        return None


async def submit_alpaca_paper_order(
    symbol: str,
    side: str,
    qty: float,
    limit_price: Optional[float] = None,
    order_type: str = "limit",
    time_in_force: str = "day",
    creds: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Envía una orden real a la cuenta Paper Trading de Alpaca (`POST /v2/orders`)."""
    creds = creds or load_alpaca_credentials()
    if not creds:
        return {"routed": False, "reason": "Sin credenciales Alpaca configuradas (solo registro Shadow local)."}

    headers = _alpaca_headers(creds["api_key"], creds["api_secret"])
    safe_qty = max(1, int(round(qty)))
    payload: Dict[str, Any] = {
        "symbol": symbol.strip().upper(),
        "qty": str(safe_qty),
        "side": side.lower(),
        "type": order_type.lower(),
        "time_in_force": time_in_force.lower(),
    }
    if order_type.lower() == "limit" and limit_price is not None:
        payload["limit_price"] = f"{round(float(limit_price), 2):.2f}"

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(f"{ALPACA_PAPER_BASE}/orders", headers=headers, json=payload)
            if resp.status_code in (200, 201):
                data = resp.json()
                return {
                    "routed": True,
                    "alpaca_order_id": data.get("id"),
                    "alpaca_status": data.get("status"),
                    "raw": data,
                }
            return {
                "routed": False,
                "reason": f"Alpaca HTTP {resp.status_code}: {resp.text[:160]}",
            }
    except Exception as exc:
        return {"routed": False, "reason": f"Error de red Alpaca: {exc}"}


async def create_shadow_order(
    symbol: str,
    side: str,
    quantity: float,
    limit_price: float,
    protection_mode: str = "ADAPTIVE_AUTO",
    preset: str = "AUTO_SIGMA",
    custom_rules: Optional[RiskRules] = None,
    session_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Crea una orden sintética A/B (Shadow Order) persistida en SQLite y conectada a Alpaca Paper."""
    sym = symbol.strip().upper()
    bundle = await fetch_real_market_data(symbol=sym, timeframe="5m")
    candles = bundle["candles"]
    rules = get_preset_rules(
        preset,
        custom_rules or RiskRules(),
        candles=candles,
        interval_minutes=bundle["interval_minutes"],
    )
    earn_active, earn_lbl = await check_upcoming_earnings(sym)
    now_ts = int(time.time())
    order_id = f"SHD-LAB-{str(uuid.uuid4())[:6].upper()}"
    last_px = bundle["quote"]["last_price"]

    order = {
        "order_id": order_id,
        "session_id": session_id,
        "execution_zone": "PENDING",
        "earnings_active": bool(earn_active or bundle["earnings_window_active"]),
        "created_at": now_ts,
        "updated_at": now_ts,
        "symbol": sym,
        "side": "SELL" if side.upper() == "SELL" else "BUY",
        "quantity": float(quantity),
        "limit_price": round(float(limit_price), 2),
        "protection_mode": protection_mode,
        "preset": preset,
        "rules": rules.model_dump(),
        "status": "WORKING_MONITORING",
        "status_note": (
            f"Orden sintética retenida vigilando {sym} @ ${limit_price:.2f} (mercado ${last_px:.2f})"
            + (f" · {earn_lbl}" if earn_lbl else "")
        ),
        "alpaca_order_id": None,
        "alpaca_order_status": "SYNTHETIC_HELD",
        "std_touched": False,
        "std_fill_price": None,
        "std_fill_time": None,
        "smart_fill_price": None,
        "smart_filled_qty": 0.0,
        "tranches": [],
        "trailing_extreme_price": None,
        "last_market_price": last_px,
        "last_spread_bps": None,
        "toxicity_at_touch": bundle["live_toxicity"]["total_toxicity_score"],
        "triggered_flags": [],
        "capital_saved_usd": 0.0,
        "value_added_pct": 0.0,
        "broker_volume_preserved_pct": 100.0,
        "audit_receipt": None,
    }
    upsert_shadow_order(order)
    # Evaluar inmediatamente por si el límite ya está en zona de toque
    await evaluate_all_shadow_orders(only_order_id=order_id)
    orders = list_shadow_orders(limit=200)
    created = next((o for o in orders if o["order_id"] == order_id), order)
    return created


def _split_tranche_quantities(total_qty: float) -> List[int]:
    """Divide la cantidad total en 3 tramos enteros (30% / 35% / 35%) que suman exactamente total_qty."""
    tot = max(1, int(round(total_qty)))
    if tot == 1:
        return [1, 0, 0]
    if tot == 2:
        return [1, 1, 0]
    q1 = max(1, int(round(tot * 0.30)))
    q2 = max(1, int(round(tot * 0.35)))
    q3 = max(0, tot - q1 - q2)
    if q3 == 0 and q2 > 1:
        q2 -= 1
        q3 = 1
    return [q1, q2, q3]


async def evaluate_all_shadow_orders(only_order_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Evalúa en vivo todas las órdenes Shadow activas contra Alpaca Data / Yahoo Finance.
    Arquitectura v5.0 en vivo:
      - Zona 1 (Flujo Sano): enruta el 100% inmediatamente a Alpaca Paper.
      - Zona 2 (TRAILING_ACTIVE): persigue el extremo en vivo y enruta el 100% tras giro causal +1.8% (flex cap +3%).
      - Zona 3 (TRANCHES_ACTIVE): ejecuta tramos reales secuenciales 30% / 35% / 35% en Alpaca Paper
        conforme se enfría la toxicidad causal (flex cap +3%).
      - Calcula ahorro real en $ y %, volumen preservado y recibo SHA-256 MiFID II.
    """
    creds = load_alpaca_credentials()
    orders = list_shadow_orders(limit=200)
    updated_count = 0

    for order in orders:
        if only_order_id and order["order_id"] != only_order_id:
            continue
        if order["status"] in ("FILLED_LIVE_SAFE", "EXECUTED_TRAILING_FLOOR", "EXECUTED_SMART_TRANCHES"):
            continue

        sym = order["symbol"]
        try:
            bundle = await fetch_real_market_data(symbol=sym, timeframe="5m")
            candles = bundle["candles"]
            yf_px = float(bundle["quote"]["last_price"])
            alp_q = await fetch_alpaca_live_quote(sym, creds)
            if alp_q and alp_q.get("quote_valid") and abs(alp_q["last"] - yf_px) / max(1e-6, yf_px) <= 0.04:
                last_px = alp_q["ask"] if order["side"] == "BUY" else alp_q["bid"]
                spread_bps = alp_q["spread_bps"]
            elif alp_q and abs(alp_q["last"] - yf_px) / max(1e-6, yf_px) <= 0.03:
                last_px = alp_q["last"]
                spread_bps = alp_q["spread_bps"]
            else:
                last_px = yf_px
                spread_bps = None
        except Exception:
            continue

        earn_active, _ = await check_upcoming_earnings(sym)
        eff_earnings = bool(earn_active or bundle["earnings_window_active"] or order.get("earnings_active"))
        order["earnings_active"] = eff_earnings

        rules = RiskRules(**order["rules"])
        metrics = evaluate_toxicity_at_index(
            candles=candles,
            idx=len(candles) - 1,
            eval_price=last_px,
            interval_minutes=bundle["interval_minutes"],
            rules=rules,
            side=order["side"],
            earnings_window_active=eff_earnings,
            spread_bps=spread_bps,
        )

        is_sell = order["side"] == "SELL"
        limit_px = order["limit_price"]
        flex_cap = limit_px * (0.97 if is_sell else 1.03)
        touched = (last_px >= limit_px) if is_sell else (last_px <= limit_px)
        is_toxic = is_tail_precision_dangerous(
            metrics=metrics,
            rules=rules,
            preset=order.get("preset", "AUTO_SIGMA"),
            protection_enabled=True,
        )
        execution_zone = resolve_execution_zone(metrics=metrics, rules=rules, is_dangerous=is_toxic)

        now_ts = int(time.time())
        order["last_market_price"] = round(last_px, 2)
        order["last_spread_bps"] = metrics.spread_bps
        order["updated_at"] = now_ts

        # 1. Si aún no ha tocado el nivel límite
        if not order["std_touched"]:
            order["toxicity_at_touch"] = metrics.total_toxicity_score
            if touched:
                order["std_touched"] = True
                order["std_fill_price"] = round(min(limit_px, last_px) if not is_sell else max(limit_px, last_px), 2)
                order["std_fill_time"] = now_ts
                order["triggered_flags"] = metrics.triggered_flags
                order["execution_zone"] = execution_zone

                if not is_toxic:
                    # Zona 1 (Flujo sano): enrutar 100% inmediatamente a Alpaca Paper Trading
                    route_res = await submit_alpaca_paper_order(
                        symbol=sym,
                        side=order["side"],
                        qty=order["quantity"],
                        limit_price=limit_px,
                        order_type="limit",
                        creds=creds,
                    )
                    order["status"] = "FILLED_LIVE_SAFE"
                    order["smart_fill_price"] = order["std_fill_price"]
                    order["smart_filled_qty"] = order["quantity"]
                    order["broker_volume_preserved_pct"] = 100.0
                    order["alpaca_order_id"] = route_res.get("alpaca_order_id")
                    order["alpaca_order_status"] = route_res.get("alpaca_status") or ("ROUTED" if route_res.get("routed") else "SHADOW_ONLY")
                    order["status_note"] = (
                        f"Zona 1 · Flujo sano (Tox {metrics.total_toxicity_score}/100): orden enrutada a Alpaca Paper @ ${order['smart_fill_price']:.2f}"
                        if route_res.get("routed")
                        else f"Zona 1 · Flujo sano (Tox {metrics.total_toxicity_score}/100): aprobada @ ${order['smart_fill_price']:.2f} ({route_res.get('reason', '')})"
                    )
                    order["audit_receipt"] = build_mifid_audit_receipt(
                        symbol=sym, side=order["side"], limit_price=limit_px, quantity=order["quantity"],
                        protection_mode=order["protection_mode"], decision="ROUTE_TO_EXCHANGE",
                        rules=rules, metrics=metrics, broker_volume_preserved_pct=100.0, capital_saved_usd=0.0,
                        execution_zone=execution_zone,
                    )
                else:
                    # Flujo tóxico en el toque (Zona 2 o Zona 3) -> aplicar escudo Tail-Precision v5.0
                    mode = order["protection_mode"]
                    resolved_mode = (
                        ("SMART_TRANCHES" if execution_zone == "ZONE_3_METRIC_TRANCHES" else "TRAILING_FLOOR")
                        if mode == "ADAPTIVE_AUTO"
                        else mode
                    )
                    if resolved_mode == "INVALIDATE":
                        order["status"] = "BLOCKED_BY_SHIELD"
                        order["alpaca_order_status"] = "PREVENTED_BY_SHIELD"
                        order["broker_volume_preserved_pct"] = 0.0
                        order["status_note"] = f"ESCUDO ACTIVADO (Tox {metrics.total_toxicity_score}/100): orden bloqueada antes de entrar a bolsa @ ${last_px:.2f}"
                    elif resolved_mode == "SMART_TRANCHES":
                        order["status"] = "TRANCHES_ACTIVE"
                        order["trailing_extreme_price"] = round(last_px, 2)
                        order["alpaca_order_status"] = "ZONE3_TRANCHES_0_OF_3"
                        order["broker_volume_preserved_pct"] = 0.0
                        order["status_note"] = f"Zona 3 · Tramos 30/35/35 armados (Tox {metrics.total_toxicity_score}/100): esperando enfriamiento de métricas"
                    elif resolved_mode == "TRAILING_FLOOR":
                        order["status"] = "TRAILING_ACTIVE"
                        order["trailing_extreme_price"] = round(last_px, 2)
                        order["alpaca_order_status"] = "ZONE2_TRAILING_ARMED"
                        order["broker_volume_preserved_pct"] = 0.0
                        order["status_note"] = f"Zona 2 · Suelo Dinámico Flex armado (Tox {metrics.total_toxicity_score}/100): persiguiendo caída desde ${last_px:.2f}"
                    else:
                        order["status"] = "PAUSED_CONFIRMATION"
                        order["alpaca_order_status"] = "AWAITING_USER_CONFIRM"
                        order["broker_volume_preserved_pct"] = 45.0
                        order["status_note"] = f"Confirmación requerida (Tox {metrics.total_toxicity_score}/100): pausada antes de ejecutar @ ${last_px:.2f}"

                    order["audit_receipt"] = build_mifid_audit_receipt(
                        symbol=sym, side=order["side"], limit_price=limit_px, quantity=order["quantity"],
                        protection_mode=mode, decision=resolved_mode,
                        rules=rules, metrics=metrics,
                        broker_volume_preserved_pct=order["broker_volume_preserved_pct"],
                        capital_saved_usd=0.0,
                        execution_zone=execution_zone,
                    )
            else:
                order["status"] = "ARMED_SHIELD" if is_toxic else "WORKING_MONITORING"
                dist = round(((last_px - limit_px) / limit_px) * 100.0, 2)
                earn_tag = " · EARNINGS" if eff_earnings else ""
                order["status_note"] = (
                    f"Escudo armado (Tox {metrics.total_toxicity_score}/100{earn_tag}) · a {dist:+.2f}% del límite"
                    if is_toxic
                    else f"Vigilando en vivo · a {dist:+.2f}% del límite (Tox {metrics.total_toxicity_score}/100{earn_tag})"
                )
        else:
            # 2. Ya había tocado la estándar -> gestionar Zona 2 (Trailing Floor Flex) y Zona 3 (Tramos 30/35/35 reales)
            std_px = order["std_fill_price"] or limit_px
            within_cap = (last_px >= flex_cap) if is_sell else (last_px <= flex_cap)

            if order["status"] == "TRANCHES_ACTIVE":
                tranches = list(order.get("tranches") or [])
                stage = len(tranches)
                q_splits = _split_tranche_quantities(order["quantity"])
                pct_splits = [30, 35, 35]
                th_ref = rules.toxicity_threshold
                touch_tox = float(order.get("toxicity_at_touch") or th_ref)
                tox_now = metrics.total_toxicity_score
                last_tr_ts = int(tranches[-1]["timestamp"]) if tranches else int(order.get("std_fill_time") or 0)
                elapsed_since_last = now_ts - last_tr_ts

                should_fire = False
                reason = ""
                if stage < 3 and q_splits[stage] > 0 and within_cap:
                    if stage == 0:
                        if tox_now < max(62.0, th_ref - 3.0) or tox_now <= (touch_tox - 10.0):
                            should_fire = True
                            reason = f"Tramo 1 (30%): enfriamiento inicial (Tox {tox_now:.1f}/100)"
                    elif stage == 1 and elapsed_since_last >= 240:
                        if tox_now < max(56.0, th_ref - 12.0) or (elapsed_since_last >= 1800 and tox_now < max(62.0, th_ref - 6.0)):
                            should_fire = True
                            reason = f"Tramo 2 (35%): consolidación de métricas (Tox {tox_now:.1f}/100)"
                    elif stage == 2 and elapsed_since_last >= 240:
                        if tox_now < max(50.0, th_ref - 18.0) or (elapsed_since_last >= 1800 and tox_now < max(58.0, th_ref - 10.0)):
                            should_fire = True
                            reason = f"Tramo 3 (35%): normalización de flujo (Tox {tox_now:.1f}/100)"

                if should_fire:
                    child_qty = q_splits[stage]
                    route_res = await submit_alpaca_paper_order(
                        symbol=sym,
                        side=order["side"],
                        qty=child_qty,
                        limit_price=round(last_px * (0.998 if is_sell else 1.002), 2),
                        order_type="limit",
                        creds=creds,
                    )
                    tranches.append({
                        "tranche": stage + 1,
                        "pct": pct_splits[stage],
                        "qty": child_qty,
                        "price": round(last_px, 2),
                        "timestamp": now_ts,
                        "toxicity": tox_now,
                        "alpaca_order_id": route_res.get("alpaca_order_id"),
                        "alpaca_status": route_res.get("alpaca_status") or ("ROUTED" if route_res.get("routed") else "SHADOW_ONLY"),
                        "reason": reason,
                    })
                    order["tranches"] = tranches
                    tot_filled_qty = sum(float(t["qty"]) for t in tranches)
                    avg_px = round(sum(float(t["qty"]) * float(t["price"]) for t in tranches) / max(1e-6, tot_filled_qty), 2)
                    order["smart_filled_qty"] = tot_filled_qty
                    order["smart_fill_price"] = avg_px
                    order["broker_volume_preserved_pct"] = round(min(100.0, (tot_filled_qty / max(1e-6, order["quantity"])) * 100.0), 1)
                    if route_res.get("alpaca_order_id"):
                        order["alpaca_order_id"] = route_res["alpaca_order_id"]

                    remaining_stages = sum(1 for q in q_splits[len(tranches):] if q > 0)
                    if remaining_stages == 0:
                        order["status"] = "EXECUTED_SMART_TRANCHES"
                        order["alpaca_order_status"] = f"ZONE3_FILLED_{len(tranches)}_TRANCHES"
                        order["status_note"] = f"Zona 3 · Tramos completados ({len(tranches)}/3) @ prom. ${avg_px:.2f} (vs Estándar ${std_px:.2f})"
                    else:
                        order["alpaca_order_status"] = f"ZONE3_TRANCHES_{len(tranches)}_OF_3"
                        order["status_note"] = f"Zona 3 · {len(tranches)}/3 tramos ejecutados (prom. ${avg_px:.2f}) · esperando siguiente enfriamiento"

            elif order["status"] == "TRAILING_ACTIVE":
                ext = order["trailing_extreme_price"] or last_px
                # Trigger estrictamente causal calculado ANTES de actualizar ext con el tick actual
                if is_sell:
                    trigger_lvl = ext * 0.982  # -1.8% desde máximo previo
                    rebound_ok = (last_px <= trigger_lvl) and within_cap
                    if last_px > ext:
                        order["trailing_extreme_price"] = round(last_px, 2)
                else:
                    trigger_lvl = ext * 1.018  # +1.8% desde mínimo previo
                    rebound_ok = (last_px >= trigger_lvl) and within_cap
                    if last_px < ext:
                        order["trailing_extreme_price"] = round(last_px, 2)

                if rebound_ok:
                    route_res = await submit_alpaca_paper_order(
                        symbol=sym,
                        side=order["side"],
                        qty=order["quantity"],
                        limit_price=round(last_px * (0.998 if is_sell else 1.002), 2),
                        order_type="limit",
                        creds=creds,
                    )
                    order["smart_fill_price"] = round(last_px, 2)
                    order["smart_filled_qty"] = order["quantity"]
                    order["status"] = "EXECUTED_TRAILING_FLOOR"
                    order["alpaca_order_id"] = route_res.get("alpaca_order_id")
                    order["alpaca_order_status"] = route_res.get("alpaca_status") or "ZONE2_TRAILING_ROUTED"
                    order["broker_volume_preserved_pct"] = 100.0
                    order["status_note"] = f"Zona 2 · Suelo Dinámico ejecutado @ ${last_px:.2f} tras giro +1.8% desde ${ext:.2f} (vs Estándar ${std_px:.2f})"

            # 3. Recalcular ahorro real mark-to-market frente a la orden estándar ciega
            if order["smart_fill_price"] and order["smart_filled_qty"] > 0:
                filled_qty = float(order["smart_filled_qty"])
                unfilled_qty = max(0.0, float(order["quantity"]) - filled_qty)
                diff_filled = (order["smart_fill_price"] - std_px) if is_sell else (std_px - order["smart_fill_price"])
                # Para la fracción aún no ejecutada, ahorro mark-to-market frente a la pérdida de la orden estándar
                std_unfilled_pnl = ((std_px - last_px) if is_sell else (last_px - std_px)) * unfilled_qty
                total_saved = diff_filled * filled_qty - std_unfilled_pnl
                order["capital_saved_usd"] = round(total_saved, 2)
                order["value_added_pct"] = round((total_saved / max(1e-6, std_px * order["quantity"])) * 100.0, 2)
            elif order["status"] in ("BLOCKED_BY_SHIELD", "PAUSED_CONFIRMATION", "TRAILING_ACTIVE", "TRANCHES_ACTIVE"):
                std_unrealized = ((std_px - last_px) if is_sell else (last_px - std_px)) * order["quantity"]
                order["capital_saved_usd"] = round(-std_unrealized, 2)
                order["value_added_pct"] = round((-std_unrealized / max(1e-6, std_px * order["quantity"])) * 100.0, 2)

        upsert_shadow_order(order)
        updated_count += 1

    return {
        "evaluated": updated_count,
        "orders": list_shadow_orders(limit=200),
        "summary": get_shadow_orders_summary(),
    }


def disconnect_alpaca() -> Dict[str, Any]:
    clear_alpaca_credentials()
    return {"connected": False, "message": "Credenciales de Alpaca Paper eliminadas de este equipo."}
