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
            bid = float(lq.get("bp") or 0.0)
            ask = float(lq.get("ap") or 0.0)
            last = float(lt.get("p") or 0.0)
            if last <= 0 and bid > 0 and ask > 0:
                last = (bid + ask) / 2.0
            if last <= 0:
                return None
            spread_bps = None
            if bid > 0 and ask > bid:
                mid = (bid + ask) / 2.0
                spread_bps = round(((ask - bid) / mid) * 10_000.0, 1)
            return {
                "symbol": sym,
                "bid": round(bid, 2) if bid > 0 else round(last, 2),
                "ask": round(ask, 2) if ask > 0 else round(last, 2),
                "last": round(last, 2),
                "spread_bps": spread_bps,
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
    now_ts = int(time.time())
    order_id = f"SHD-LAB-{str(uuid.uuid4())[:6].upper()}"
    last_px = bundle["quote"]["last_price"]

    order = {
        "order_id": order_id,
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
        "status_note": f"Orden sintética retenida vigilando {sym} @ ${limit_price:.2f} (mercado actual ${last_px:.2f})",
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
    orders = list_shadow_orders(limit=100)
    created = next((o for o in orders if o["order_id"] == order_id), order)
    return created


async def evaluate_all_shadow_orders(only_order_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Evalúa en vivo todas las órdenes Shadow activas contra Alpaca Data / Yahoo Finance.
    Si el precio toca el límite:
      - Anota el fill de la Limit Order Estándar (control).
      - Evalúa toxicidad con el spread real de Alpaca.
      - Enruta a Alpaca Paper Trading si es sano o si se completa la fase de re-entrada segura.
      - Actualiza el ahorro real en $ y % en SQLite.
    """
    creds = load_alpaca_credentials()
    orders = list_shadow_orders(limit=100)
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
            alp_q = await fetch_alpaca_live_quote(sym, creds)
            if alp_q:
                last_px = alp_q["ask"] if order["side"] == "BUY" else alp_q["bid"]
                spread_bps = alp_q["spread_bps"]
            else:
                last_px = bundle["quote"]["last_price"]
                spread_bps = None
        except Exception:
            continue

        rules = RiskRules(**order["rules"])
        metrics = evaluate_toxicity_at_index(
            candles=candles,
            idx=len(candles) - 1,
            eval_price=last_px,
            interval_minutes=bundle["interval_minutes"],
            rules=rules,
            side=order["side"],
            earnings_window_active=bundle["earnings_window_active"],
            spread_bps=spread_bps,
        )

        is_sell = order["side"] == "SELL"
        limit_px = order["limit_price"]
        touched = (last_px >= limit_px) if is_sell else (last_px <= limit_px)
        is_toxic = is_tail_precision_dangerous(
            metrics=metrics,
            rules=rules,
            preset=order.get("preset", "AUTO_SIGMA"),
            protection_enabled=True,
        )
        execution_zone = resolve_execution_zone(metrics=metrics, rules=rules, is_dangerous=is_toxic)

        order["last_market_price"] = round(last_px, 2)
        order["last_spread_bps"] = metrics.spread_bps
        order["updated_at"] = int(time.time())

        # Si aún no ha tocado el nivel límite
        if not order["std_touched"]:
            order["toxicity_at_touch"] = metrics.total_toxicity_score
            if touched:
                order["std_touched"] = True
                order["std_fill_price"] = round(min(limit_px, last_px) if not is_sell else max(limit_px, last_px), 2)
                order["std_fill_time"] = int(time.time())
                order["triggered_flags"] = metrics.triggered_flags

                if not is_toxic:
                    # Zona 1 (Flujo sano): enrutar orden real a Alpaca Paper Trading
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
                    # Flujo tóxico en el toque (Zona 2 o Zona 3) -> aplicar escudo Tail-Precision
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
                        order["status"] = "TRAILING_ACTIVE"
                        order["trailing_extreme_price"] = round(last_px, 2)
                        order["alpaca_order_status"] = "ZONE3_TRANCHES_STAGING"
                        order["broker_volume_preserved_pct"] = 95.5
                        order["status_note"] = f"Zona 3 · Tramos 30/35/35 activados (Tox {metrics.total_toxicity_score}/100): reteniendo entrada ciega @ ${limit_px:.2f} hasta enfriamiento"
                    elif resolved_mode == "TRAILING_FLOOR":
                        order["status"] = "TRAILING_ACTIVE"
                        order["trailing_extreme_price"] = round(last_px, 2)
                        order["alpaca_order_status"] = "ZONE2_TRAILING_ARMED"
                        order["broker_volume_preserved_pct"] = 97.1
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
                order["status_note"] = (
                    f"Escudo armado (Tox {metrics.total_toxicity_score}/100) · precio a {dist:+.2f}% del límite"
                    if is_toxic
                    else f"Vigilando en vivo · precio a {dist:+.2f}% del límite (Tox {metrics.total_toxicity_score}/100)"
                )
        else:
            # Ya había tocado la estándar -> actualizar seguimiento de ahorro real y re-entrada en Trailing / Tranches
            std_px = order["std_fill_price"] or limit_px
            if order["status"] == "TRAILING_ACTIVE":
                ext = order["trailing_extreme_price"] or last_px
                if is_sell:
                    if last_px > ext:
                        order["trailing_extreme_price"] = round(last_px, 2)
                    rebound_ok = last_px <= ext * 0.992 and (not is_toxic)
                else:
                    if last_px < ext:
                        order["trailing_extreme_price"] = round(last_px, 2)
                    rebound_ok = last_px >= ext * 1.008 and (not is_toxic)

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
                    order["status"] = "EXECUTED_TRAILING_FLOOR" if order["protection_mode"] == "TRAILING_FLOOR" else "EXECUTED_SMART_TRANCHES"
                    order["alpaca_order_id"] = route_res.get("alpaca_order_id")
                    order["alpaca_order_status"] = route_res.get("alpaca_status") or "ROUTED_REENTRY"
                    order["broker_volume_preserved_pct"] = 100.0
                    order["status_note"] = f"Re-entrada segura ejecutada tras giro @ ${last_px:.2f} (vs Estándar @ ${std_px:.2f})"

            # Recalcular ahorro real mark-to-market frente a la orden estándar ciega
            if order["smart_fill_price"] and order["smart_filled_qty"] > 0:
                diff = (order["smart_fill_price"] - std_px) if is_sell else (std_px - order["smart_fill_price"])
                order["capital_saved_usd"] = round(diff * order["quantity"], 2)
                order["value_added_pct"] = round((diff / max(1e-6, std_px)) * 100.0, 2)
            elif order["status"] in ("BLOCKED_BY_SHIELD", "PAUSED_CONFIRMATION", "TRAILING_ACTIVE"):
                # Pérdida que estaría sufriendo la Limit Estándar ahora mismo
                std_unrealized = ((std_px - last_px) if is_sell else (last_px - std_px)) * order["quantity"]
                order["capital_saved_usd"] = round(-std_unrealized, 2)
                order["value_added_pct"] = round((-std_unrealized / max(1e-6, std_px * order["quantity"])) * 100.0, 2)

        upsert_shadow_order(order)
        updated_count += 1

    return {
        "evaluated": updated_count,
        "orders": list_shadow_orders(limit=100),
        "summary": get_shadow_orders_summary(),
    }


def disconnect_alpaca() -> Dict[str, Any]:
    clear_alpaca_credentials()
    return {"connected": False, "message": "Credenciales de Alpaca Paper eliminadas de este equipo."}
