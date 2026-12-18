"""
Servidor API B2B v5.0 · ShieldOrder Execution Suite (Tail-Precision 3-Zone Adaptive Engine):
- Arquitectura validada empíricamente sobre 45.376 órdenes límite reales (Alpaca SIP 2021-2026)
- Motor Adaptativo 3 Zonas (ADAPTIVE_AUTO): Zona 1 Flujo Sano, Zona 2 Suelo Dinámico Causal Flex,
  Zona 3 Tramos Graduales por Métricas (30/35/35) — 99.64% volumen global preservado para el bróker
- Simulador Cuantitativo Block-Bootstrap Monte Carlo + Frontera de Precio Óptimo
- Auto-Calibración por Régimen σ (umbral base Tail-Precision 75/100) + Acoplamiento Cartera <-> Protección
- Recibo Criptográfico MiFID II SHA-256 + Consola Ejecutiva B2B + Live Lab Alpaca Paper Trading
"""

from __future__ import annotations
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import time
import uuid
from pathlib import Path
from typing import List, Optional, Dict, Any
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from engine import (
    Candle,
    RiskRules,
    SmartOrderRequest,
    simulate_order_comparison,
    evaluate_toxicity_at_index,
    get_preset_rules,
    estimate_fill_probability,
    build_mifid_audit_receipt,
    is_tail_precision_dangerous,
    resolve_execution_zone,
    compute_atr,
)
from smart_orders_engine import (
    evaluate_stop_hunt_whipsaw_score,
    evaluate_breakout_momentum_score,
)
from catalyst_calendar import (
    detect_macro_catalyst,
    evaluate_session_liquidity_regime,
)
from market_data import (
    REAL_CRASH_CASES,
    POPULAR_TICKERS,
    fetch_real_market_data,
    search_tickers,
)
from ai_copilot import parse_natural_language_order, generate_audit_explanation
from portfolio_engine import (
    PortfolioState,
    PreTradeImpactRequest,
    get_default_portfolio,
    evaluate_pre_trade_impact,
)
from alpaca_bridge import (
    verify_alpaca_connection,
    create_shadow_order,
    evaluate_all_shadow_orders,
    disconnect_alpaca,
)
from lab_db import (
    list_shadow_orders,
    delete_shadow_order,
    get_shadow_orders_summary,
    get_latest_benchmark_run,
    export_latest_benchmark_csv,
    export_shadow_orders_csv,
    upsert_working_order,
    delete_working_order,
    list_working_orders,
    save_user_portfolio_json,
    load_user_portfolio_json,
    upsert_compliance_receipt,
    list_compliance_receipts,
    get_latest_suite_benchmark,
)
from benchmark_engine import run_historical_benchmark, run_multi_order_suite_benchmark
from forward_tester import forward_autopilot, launch_daily_forward_session


@asynccontextmanager
async def app_lifespan(app: FastAPI):
    await forward_autopilot.startup_if_enabled()
    try:
        yield
    finally:
        forward_autopilot.stop()


app = FastAPI(
    title="Meridian · Context-Aware Smart Order Suite & Pre-Trade OMS API",
    version="7.0.0",
    lifespan=app_lifespan,
    description=(
        "Deterministic (<1 ms) B2B pre-trade execution sidecar for retail brokerages across the complete 6-order resting suite: "
        "Smart Limit (3-Zone Adverse-Selection Shield), Smart Stop-Loss (Anti-Stop-Hunt + Hard Safety Floor), "
        "Smart Stop-Limit (Gap-Through Liquidity Recovery), Smart Take-Profit (Profit-Floor Momentum Ratchet), "
        "Smart Trailing Stop (Regime-Adaptive Compression), and Smart Bracket OCO (3-Leg Coordinated Lifecycle), "
        "backed by order-specific microstructure metrics, macro/RTH liquidity guards, empirical multi-order benchmarks, and SHA-256 MiFID II receipts."
    ),
)

@app.get("/api/v1/health", tags=["0. System Health"])
async def api_health():
    snap_ok = (Path(__file__).resolve().parent / "data" / "offline_market_snapshot.json").exists()
    return {
        "status": "ok",
        "service": "Meridian v7.0",
        "order_types_supported": [
            "SMART_LIMIT",
            "SMART_STOP_LOSS",
            "SMART_STOP_LIMIT",
            "SMART_TAKE_PROFIT",
            "SMART_TRAILING_STOP",
            "SMART_BRACKET",
        ],
        "macro_catalyst_calendar_ready": True,
        "offline_resilience_ready": snap_ok,
    }

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def disable_static_cache(request, call_next):
    response = await call_next(request)
    if request.url.path in ("/", "/index.html", "/app.js", "/styles.css", "/liquid-glass.css", "/liquid-glass.js"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


def _hydrate_portfolio() -> PortfolioState:
    saved = load_user_portfolio_json()
    if saved:
        try:
            return PortfolioState(**saved)
        except Exception:
            pass
    return get_default_portfolio()


ACTIVE_ORDERS: List[Dict[str, Any]] = list_working_orders(limit=100)
USER_PORTFOLIO: PortfolioState = _hydrate_portfolio()
AUDIT_RECEIPTS_LOG: List[Dict[str, Any]] = list_compliance_receipts(limit=40)


def _record_audit_receipt(receipt: Optional[Dict[str, Any]]) -> None:
    if not receipt:
        return
    rid = receipt.get("receipt_id")
    upsert_compliance_receipt(receipt)
    if any(r.get("receipt_id") == rid for r in AUDIT_RECEIPTS_LOG):
        return
    AUDIT_RECEIPTS_LOG.insert(0, receipt)
    if len(AUDIT_RECEIPTS_LOG) > 40:
        del AUDIT_RECEIPTS_LOG[40:]


VALID_ORDER_TYPES = {
    "SMART_LIMIT", "LIMIT",
    "SMART_STOP_LOSS", "STOP_LOSS",
    "SMART_STOP_LIMIT", "STOP_LIMIT",
    "SMART_TAKE_PROFIT", "TAKE_PROFIT",
    "SMART_TRAILING_STOP", "TRAILING_STOP",
    "SMART_BRACKET", "BRACKET",
}

VALID_PROTECTION_MODES = {
    "ADAPTIVE_AUTO",
    "INVALIDATE",
    "SMART_TRANCHES",
    "TRAILING_FLOOR",
    "WAIT_FOR_BOUNCE",
    "REQUIRE_CONFIRMATION",
    "CONFIRMATION_SHIELD",
    "STAGED_EXIT",
    "ADAPTIVE_COLLAR",
    "STAGED_RECOVERY",
    "PROFIT_RATCHET",
    "SCALED_EXIT",
    "WICK_FILTER",
    "TOXIC_TIGHTEN",
}


class SimulationAPIRequest(BaseModel):
    symbol: str = "ASML"
    timeframe: str = "5m"
    case_id: Optional[str] = None
    order_type: str = "SMART_LIMIT"
    limit_price: float = 0.0
    stop_limit_price: Optional[float] = None
    bracket_stop_price: Optional[float] = None
    bracket_take_profit_price: Optional[float] = None
    trail_pct: float = Field(default=3.5, ge=0.4, le=20.0)
    max_stop_slippage_pct: float = Field(default=2.0, ge=0.4, le=12.0)
    confirmation_bars: int = Field(default=2, ge=1, le=5)
    quantity: float = 10.0
    side: str = "BUY"
    time_in_force: str = "Day"
    outside_rth: bool = False
    protection_enabled: bool = True
    protection_mode: str = "ADAPTIVE_AUTO"
    preset: str = "AUTO_SIGMA"
    rules: RiskRules = Field(default_factory=RiskRules)
    portfolio_tightening: float = Field(default=1.0, ge=0.65, le=1.25)
    earnings_window_override: Optional[bool] = None
    gemini_api_key: Optional[str] = None


class PlaceLiveOrderRequest(BaseModel):
    symbol: str
    side: str = "BUY"
    quantity: float = 10.0
    order_type: str = "SMART_LIMIT"
    limit_price: float
    stop_limit_price: Optional[float] = None
    bracket_stop_price: Optional[float] = None
    bracket_take_profit_price: Optional[float] = None
    trail_pct: float = Field(default=3.5, ge=0.4, le=20.0)
    max_stop_slippage_pct: float = Field(default=2.0, ge=0.4, le=12.0)
    confirmation_bars: int = Field(default=2, ge=1, le=5)
    time_in_force: str = "Day"
    outside_rth: bool = False
    protection_enabled: bool = True
    protection_mode: str = "ADAPTIVE_AUTO"
    preset: str = "AUTO_SIGMA"
    rules: RiskRules = Field(default_factory=RiskRules)


class CopilotAPIRequest(BaseModel):
    prompt: str
    default_limit_price: float = 90.0
    gemini_api_key: Optional[str] = None


class BrokerLiveCheckRequest(BaseModel):
    broker_order_id: str = "IBKR-994812"
    symbol: str = "ASML"
    order_type: str = "SMART_LIMIT"
    side: str = "BUY"
    limit_price: float = 1280.0
    stop_limit_price: Optional[float] = None
    bracket_stop_price: Optional[float] = None
    bracket_take_profit_price: Optional[float] = None
    trail_pct: float = Field(default=3.5, ge=0.4, le=20.0)
    max_stop_slippage_pct: float = Field(default=2.0, ge=0.4, le=12.0)
    quantity: float = 10.0
    candle_interval_minutes: int = 5
    outside_rth: bool = False
    preset: str = "AUTO_SIGMA"
    protection_mode: str = "ADAPTIVE_AUTO"
    earnings_window_active: bool = False
    bid: Optional[float] = None
    ask: Optional[float] = None
    spread_bps: Optional[float] = None
    order_book_imbalance: Optional[float] = None
    recent_candles: List[Candle]


class BrokerROISimulationRequest(BaseModel):
    active_retail_accounts: int = Field(default=250_000, ge=1_000, le=50_000_000)
    monthly_limit_volume_musd: float = Field(default=850.0, ge=1.0, le=500_000.0)
    avg_fee_bps: float = Field(default=6.5, ge=0.5, le=100.0)
    pro_volume_mode_adoption_pct: float = Field(default=85.0, ge=0.0, le=100.0)
    premium_tier_adoption_pct: float = Field(default=6.5, ge=0.0, le=40.0)
    premium_monthly_price_usd: float = Field(default=7.99, ge=1.0, le=50.0)
    margin_account_share_pct: float = Field(default=22.0, ge=0.0, le=100.0)


@app.get("/api/v1/market/search", tags=["1. Mercado Real"])
async def api_search_tickers(q: str = Query(default="")):
    return {"results": await search_tickers(q), "popular": POPULAR_TICKERS}


@app.get("/api/v1/market/real-cases", tags=["1. Mercado Real"])
async def api_real_cases():
    return {"cases": REAL_CRASH_CASES}


@app.get("/api/v1/market/catalysts", tags=["1. Mercado Real"])
async def api_market_catalysts(
    symbol: str = Query(default="ASML"),
    outside_rth: bool = Query(default=False),
):
    now_ts = int(time.time())
    return {
        "symbol": symbol.upper(),
        "timestamp_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "macro_catalyst": detect_macro_catalyst(now_ts),
        "session_regime": evaluate_session_liquidity_regime(now_ts, outside_rth=outside_rth, symbol=symbol.upper()),
    }


@app.get("/api/v1/market/quote", tags=["1. Mercado Real"])
async def api_market_quote(
    symbol: str = Query(default="ASML"),
    timeframe: str = Query(default="5m"),
    case_id: Optional[str] = Query(default=None),
):
    try:
        bundle = await fetch_real_market_data(symbol=symbol, timeframe=timeframe, case_id=case_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"No se pudo cargar {symbol}: {exc}")

    last_price = bundle["quote"]["last_price"]
    tox_score = bundle["live_toxicity"]["total_toxicity_score"]
    for order in ACTIVE_ORDERS:
        if order["symbol"] == bundle["symbol"] and order["status"] in ("WORKING_MONITORING", "ARMED_SHIELD"):
            otype = (order.get("order_type") or "SMART_LIMIT").upper()
            side = (order.get("side") or "BUY").upper()
            is_sell = side == "SELL"
            order["last_seen_price"] = last_price
            order["current_toxicity"] = tox_score

            # Dynamic trailing stop high-water-mark tracking
            if otype in ("SMART_TRAILING_STOP", "TRAILING_STOP"):
                trail_pct = float(order.get("trail_pct", 3.5))
                hwm = float(order.get("trailing_extreme") or last_price)
                if is_sell and last_price > hwm:
                    hwm = last_price
                elif (not is_sell) and last_price < hwm:
                    hwm = last_price
                order["trailing_extreme"] = round(hwm, 2)
                order["limit_price"] = round(hwm * (1.0 - trail_pct / 100.0 if is_sell else 1.0 + trail_pct / 100.0), 2)

            trig_px = float(order["limit_price"])
            dist_pct = round(((last_price - trig_px) / max(1e-6, trig_px)) * 100.0, 2)
            order["distance_pct"] = dist_pct
            threshold = order["rules"]["toxicity_threshold"]

            is_stop_fam = otype in ("SMART_STOP_LOSS", "STOP_LOSS", "SMART_STOP_LIMIT", "STOP_LIMIT", "SMART_TRAILING_STOP", "TRAILING_STOP")
            if is_stop_fam:
                touched = (last_price <= trig_px) if is_sell else (last_price >= trig_px)
            else:
                touched = (last_price >= trig_px) if is_sell else (last_price <= trig_px)

            if touched:
                if otype in ("SMART_STOP_LOSS", "SMART_TRAILING_STOP") and order["protection_enabled"]:
                    order["status"] = "ARMED_SHIELD"
                    order["status_note"] = f"Stop-Hunt Shield active @ ${last_price:.2f} (Safety floor armed · Tox {tox_score})"
                elif otype == "SMART_STOP_LIMIT" and order["protection_enabled"]:
                    sl_px = float(order.get("stop_limit_price") or trig_px * (0.985 if is_sell else 1.015))
                    gapped = (last_price < sl_px) if is_sell else (last_price > sl_px)
                    order["status"] = "FILLED_LIVE"
                    order["status_note"] = (
                        f"Gap-Through Collar Rescue @ ${last_price:.2f} (beyond ${sl_px:.2f})"
                        if gapped
                        else f"Orderly Stop-Limit filled @ ${last_price:.2f}"
                    )
                elif otype == "SMART_TAKE_PROFIT" and order["protection_enabled"]:
                    order["status"] = "ARMED_SHIELD"
                    order["status_note"] = f"Profit Floor locked @ ${trig_px:.2f} · Momentum Ratchet live"
                elif order["protection_enabled"] and tox_score >= threshold:
                    order["status"] = "BLOCKED_BY_SHIELD"
                    order["status_note"] = f"Shielded live @ ${last_price:.2f} ({order['protection_mode']} · Tox {tox_score})"
                else:
                    order["status"] = "FILLED_LIVE"
                    order["status_note"] = f"Executed live @ ${last_price:.2f} (Healthy flow {tox_score}/100)"
            elif order["protection_enabled"] and tox_score >= threshold:
                order["status"] = "ARMED_SHIELD"
                order["status_note"] = f"Shield armed · live toxicity {tox_score}/100 ({dist_pct:+.2f}% from trigger)"
            else:
                order["status"] = "WORKING_MONITORING"
                order["status_note"] = f"Monitoring live ({dist_pct:+.2f}% from trigger · Tox {tox_score}/100)"
            upsert_working_order(order)

    return {
        "symbol": bundle["symbol"],
        "timeframe": bundle["timeframe"],
        "interval_minutes": bundle["interval_minutes"],
        "data_source": bundle["source"],
        "case_info": bundle["case_info"],
        "quote": bundle["quote"],
        "suggested_limit_price": bundle["suggested_limit_price"],
        "asset_stats": bundle["asset_stats"],
        "earnings_window_active": bundle["earnings_window_active"],
        "earnings_label": bundle["earnings_label"],
        "live_toxicity": bundle["live_toxicity"],
        "candles": [c.model_dump() for c in bundle["candles"]],
        "active_orders": ACTIVE_ORDERS,
    }


@app.post("/api/v1/simulate", tags=["2. Simulación & Backtest Real"])
async def run_simulation(req: SimulationAPIRequest):
    try:
        bundle = await fetch_real_market_data(
            symbol=req.symbol,
            timeframe=req.timeframe,
            case_id=req.case_id,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Error obteniendo datos reales de {req.symbol}: {exc}")

    candles = bundle["candles"]
    safe_order_type = req.order_type.upper() if req.order_type.upper() in VALID_ORDER_TYPES else "SMART_LIMIT"
    safe_side = "SELL" if req.side.upper() == "SELL" else "BUY"
    spot_px = float(bundle["quote"]["last_price"])

    if req.limit_price > 0:
        effective_limit = req.limit_price
    elif bundle["case_info"]:
        effective_limit = float(bundle["suggested_limit_price"])
    else:
        # Context-aware default trigger price for live tickers based on order type & side
        if safe_order_type in ("SMART_STOP_LOSS", "STOP_LOSS", "SMART_STOP_LIMIT", "STOP_LIMIT"):
            effective_limit = round(spot_px * (0.975 if safe_side == "SELL" else 1.025), 2)
        elif safe_order_type in ("SMART_TAKE_PROFIT", "TAKE_PROFIT"):
            effective_limit = round(spot_px * (1.025 if safe_side == "SELL" else 0.975), 2)
        elif safe_order_type in ("SMART_TRAILING_STOP", "TRAILING_STOP"):
            effective_limit = round(spot_px * (1.0 - req.trail_pct / 100.0 if safe_side == "SELL" else 1.0 + req.trail_pct / 100.0), 2)
        else:
            effective_limit = float(bundle["suggested_limit_price"])

    effective_stop_limit = req.stop_limit_price
    if safe_order_type in ("SMART_STOP_LIMIT", "STOP_LIMIT") and (effective_stop_limit is None or effective_stop_limit <= 0):
        if bundle["case_info"] and bundle["case_info"].get("suggested_stop_limit_price"):
            effective_stop_limit = float(bundle["case_info"]["suggested_stop_limit_price"])
        else:
            effective_stop_limit = round(effective_limit * (0.985 if safe_side == "SELL" else 1.015), 2)

    effective_bracket_stop = req.bracket_stop_price
    effective_bracket_tp = req.bracket_take_profit_price
    if safe_order_type in ("SMART_BRACKET", "BRACKET"):
        is_short = safe_side == "SELL"
        if effective_bracket_stop is None or effective_bracket_stop <= 0:
            if bundle["case_info"] and bundle["case_info"].get("suggested_bracket_stop_price"):
                effective_bracket_stop = float(bundle["case_info"]["suggested_bracket_stop_price"])
            else:
                effective_bracket_stop = round(effective_limit * (1.04 if is_short else 0.96), 2)
        if effective_bracket_tp is None or effective_bracket_tp <= 0:
            if bundle["case_info"] and bundle["case_info"].get("suggested_bracket_take_profit_price"):
                effective_bracket_tp = float(bundle["case_info"]["suggested_bracket_take_profit_price"])
            else:
                effective_bracket_tp = round(effective_limit * (0.91 if is_short else 1.09), 2)

    earnings_active = (
        req.earnings_window_override
        if req.earnings_window_override is not None
        else bundle["earnings_window_active"]
    )

    safe_mode = req.protection_mode if req.protection_mode in VALID_PROTECTION_MODES else "ADAPTIVE_AUTO"
    valid_presets = {"AUTO_SIGMA", "CONSERVATIVE", "MODERATE", "AGGRESSIVE", "CUSTOM"}
    safe_preset = req.preset if req.preset in valid_presets else "AUTO_SIGMA"

    sim_req = SmartOrderRequest(
        symbol=bundle["symbol"],
        scenario_id=req.case_id or "live_market",
        candle_interval_minutes=bundle["interval_minutes"],
        side=safe_side,
        order_type=safe_order_type,
        limit_price=effective_limit,
        stop_limit_price=effective_stop_limit,
        bracket_stop_price=effective_bracket_stop,
        bracket_take_profit_price=effective_bracket_tp,
        trail_pct=req.trail_pct,
        max_stop_slippage_pct=req.max_stop_slippage_pct,
        confirmation_bars=req.confirmation_bars,
        quantity=req.quantity,
        time_in_force=req.time_in_force,
        outside_rth=req.outside_rth,
        protection_enabled=req.protection_enabled,
        protection_mode=safe_mode,
        preset=safe_preset,
        rules=req.rules,
        earnings_window_active=earnings_active,
        earnings_label=bundle["earnings_label"],
        portfolio_tightening=req.portfolio_tightening,
    )

    comparison = simulate_order_comparison(candles, sim_req)
    fill_prob = estimate_fill_probability(
        candles=candles,
        current_price=bundle["quote"]["last_price"],
        req=sim_req,
    )
    notification = generate_audit_explanation(
        symbol=bundle["symbol"],
        sim_result=comparison,
        api_key=req.gemini_api_key,
    )
    if comparison.get("audit_receipt"):
        _record_audit_receipt(comparison["audit_receipt"])

    ref_ts = candles[-1].timestamp if candles else int(time.time())
    session_regime = evaluate_session_liquidity_regime(ref_ts, outside_rth=req.outside_rth, symbol=bundle["symbol"])
    macro_catalyst = detect_macro_catalyst(ref_ts)

    return {
        "symbol": bundle["symbol"],
        "timeframe": bundle["timeframe"],
        "order_type": safe_order_type,
        "data_source": bundle["source"],
        "case_info": bundle["case_info"],
        "quote": bundle["quote"],
        "suggested_limit_price": bundle["suggested_limit_price"],
        "effective_limit_price": effective_limit,
        "effective_stop_limit_price": effective_stop_limit,
        "effective_bracket_stop_price": effective_bracket_stop,
        "effective_bracket_take_profit_price": effective_bracket_tp,
        "outside_rth": req.outside_rth,
        "session_regime": session_regime,
        "macro_catalyst": macro_catalyst,
        "asset_stats": bundle["asset_stats"],
        "earnings_window_active": earnings_active,
        "earnings_label": bundle["earnings_label"],
        "live_toxicity": bundle["live_toxicity"],
        "fill_probability": fill_prob,
        "candles": [c.model_dump() for c in candles],
        "simulation": comparison,
        "client_notification": notification,
    }


@app.get("/api/v1/orders", tags=["3. Órdenes Activas (Paper Live)"])
async def list_orders():
    return {"orders": ACTIVE_ORDERS}


@app.post("/api/v1/orders", tags=["3. Working Orders (Paper Live)"])
async def place_live_order(req: PlaceLiveOrderRequest):
    candles_for_cal = None
    interval_for_cal = 5
    if req.preset == "AUTO_SIGMA":
        try:
            bundle = await fetch_real_market_data(symbol=req.symbol.upper(), timeframe="5m")
            candles_for_cal = bundle["candles"]
            interval_for_cal = bundle["interval_minutes"]
        except Exception:
            pass
    rules = get_preset_rules(req.preset, req.rules, candles=candles_for_cal, interval_minutes=interval_for_cal)
    order_id = f"MRD-{str(uuid.uuid4())[:6].upper()}"
    otype = req.order_type.upper() if req.order_type.upper() in VALID_ORDER_TYPES else "SMART_LIMIT"
    is_stop_lim_order = otype in ("SMART_STOP_LIMIT", "STOP_LIMIT")
    is_bracket_order = otype in ("SMART_BRACKET", "BRACKET")
    order = {
        "order_id": order_id,
        "created_at": int(time.time()),
        "symbol": req.symbol.upper(),
        "side": req.side.upper(),
        "quantity": round(req.quantity, 4),
        "order_type": otype,
        "limit_price": round(req.limit_price, 2),
        "stop_limit_price": round(req.stop_limit_price, 2) if (is_stop_lim_order and req.stop_limit_price) else None,
        "bracket_stop_price": round(req.bracket_stop_price, 2) if (is_bracket_order and req.bracket_stop_price) else None,
        "bracket_take_profit_price": round(req.bracket_take_profit_price, 2) if (is_bracket_order and req.bracket_take_profit_price) else None,
        "trail_pct": req.trail_pct,
        "max_stop_slippage_pct": req.max_stop_slippage_pct,
        "confirmation_bars": req.confirmation_bars,
        "estimated_usd": round(req.limit_price * req.quantity, 2),
        "time_in_force": req.time_in_force,
        "outside_rth": req.outside_rth,
        "protection_enabled": req.protection_enabled,
        "protection_mode": req.protection_mode,
        "preset": req.preset,
        "rules": rules.model_dump(),
        "status": "WORKING_MONITORING",
        "status_note": f"{otype.replace('_', ' ').title()} monitoring live market flow",
        "current_toxicity": 0.0,
        "distance_pct": 0.0,
    }
    ACTIVE_ORDERS.insert(0, order)
    upsert_working_order(order)
    return {"order": order, "orders": ACTIVE_ORDERS}


@app.delete("/api/v1/orders/{order_id}", tags=["3. Working Orders (Paper Live)"])
async def cancel_order(order_id: str):
    global ACTIVE_ORDERS
    ACTIVE_ORDERS = [o for o in ACTIVE_ORDERS if o["order_id"] != order_id]
    delete_working_order(order_id)
    return {"orders": ACTIVE_ORDERS}


@app.post("/api/v1/ai/copilot", tags=["4. Google Gemini Copilot"])
async def ai_order_copilot(req: CopilotAPIRequest):
    return parse_natural_language_order(
        prompt=req.prompt,
        default_limit_price=req.default_limit_price,
        api_key=req.gemini_api_key,
    )


@app.post("/api/v1/b2b/evaluate-order", tags=["5. Broker OMS Sidecar (Production)"])
async def broker_oms_evaluate(req: BrokerLiveCheckRequest):
    if len(req.recent_candles) < 5:
        raise HTTPException(status_code=400, detail="At least 5 recent candles are required.")

    eff_spread = req.spread_bps
    if eff_spread is None and req.bid and req.ask and req.ask > req.bid and req.bid > 0:
        mid = (req.ask + req.bid) / 2.0
        eff_spread = round(((req.ask - req.bid) / mid) * 10_000.0, 1)

    otype = req.order_type.upper() if req.order_type.upper() in VALID_ORDER_TYPES else "SMART_LIMIT"
    rules = get_preset_rules(req.preset, RiskRules(), candles=req.recent_candles, interval_minutes=req.candle_interval_minutes)
    last_idx = len(req.recent_candles) - 1
    eval_side = ("BUY" if req.side.upper() == "SELL" else "SELL") if otype in ("SMART_STOP_LOSS", "STOP_LOSS", "SMART_STOP_LIMIT", "STOP_LIMIT", "SMART_TRAILING_STOP", "TRAILING_STOP") else req.side
    metrics = evaluate_toxicity_at_index(
        candles=req.recent_candles,
        idx=last_idx,
        eval_price=req.limit_price,
        interval_minutes=req.candle_interval_minutes,
        rules=rules,
        side=eval_side,
        earnings_window_active=req.earnings_window_active,
        spread_bps=eff_spread,
        order_book_imbalance=req.order_book_imbalance,
    )

    order_telemetry: Dict[str, Any] = {}
    custom_flags: Optional[List[str]] = None

    if otype in ("SMART_STOP_LOSS", "STOP_LOSS"):
        ws_score, ws_reasons, ws_sig = evaluate_stop_hunt_whipsaw_score(
            req.recent_candles, last_idx, req.limit_price, req.side, req.candle_interval_minutes, rules, metrics, compute_atr
        )
        order_telemetry = {"whipsaw_score": ws_score, "defense_wick_ratio": ws_sig["defense_wick_ratio"], "bar_rvol": ws_sig["bar_rvol"]}
        custom_flags = ws_reasons
        if ws_score >= 56.0:
            execution_zone = "ZONE_2_STOP_HUNT_SHIELD"
            action = "CONFIRMATION_SHIELD"
            vol_pres = 94.0
        elif ws_score >= 44.0:
            execution_zone = "ZONE_3_STAGED_DEFENSIVE"
            action = "STAGED_EXIT_50_50"
            vol_pres = 97.0
        else:
            execution_zone = "ZONE_1_GENUINE_BREAKDOWN"
            action = "ROUTE_PROTECTIVE_EXIT"
            vol_pres = 100.0
    elif otype in ("SMART_STOP_LIMIT", "STOP_LIMIT"):
        is_sell = req.side.upper() == "SELL"
        sl_px = req.stop_limit_price or round(req.limit_price * (0.985 if is_sell else 1.015), 2)
        c_last = req.recent_candles[last_idx]
        gapped = (c_last.open < sl_px and c_last.high < sl_px) if is_sell else (c_last.open > sl_px and c_last.low > sl_px)
        gap_past = round(max(0.0, ((sl_px - c_last.open) if is_sell else (c_last.open - sl_px)) / max(1e-6, sl_px) * 100.0), 2)
        order_telemetry = {"stop_limit_floor": sl_px, "gapped_through": gapped, "gap_past_limit_pct": gap_past}
        if not gapped:
            execution_zone = "ZONE_1_ORDERLY_BAND"
            action = "ROUTE_STOP_LIMIT"
            vol_pres = 100.0
        elif gap_past >= 4.0 or metrics.total_toxicity_score >= rules.toxicity_threshold:
            execution_zone = "ZONE_3_STAGED_RECOVERY"
            action = "STAGED_GAP_RECOVERY_40_60"
            vol_pres = 100.0
            custom_flags = [f"Severe gap-through ({gap_past:.1f}% past limit ${sl_px:.2f}) — staged liquidity recovery activated"]
        else:
            execution_zone = "ZONE_2_ADAPTIVE_COLLAR"
            action = "ADAPTIVE_SPREAD_COLLAR"
            vol_pres = 100.0
            custom_flags = [f"Mild gap-through ({gap_past:.1f}% past limit ${sl_px:.2f}) — adaptive spread collar engaged"]
    elif otype in ("SMART_TAKE_PROFIT", "TAKE_PROFIT"):
        mom_score, mom_reasons, mom_tel = evaluate_breakout_momentum_score(
            req.recent_candles, last_idx, req.limit_price, req.side, req.candle_interval_minutes, rules, metrics, compute_atr
        )
        order_telemetry = mom_tel
        custom_flags = mom_reasons
        if mom_score >= 70.0:
            execution_zone = "ZONE_3_SCALED_BREAKOUT"
            action = "SCALED_EXIT_40_30_30"
            vol_pres = 100.0
        elif mom_score >= 50.0:
            execution_zone = "ZONE_2_PROFIT_RATCHET"
            action = "PROFIT_FLOOR_RATCHET"
            vol_pres = 100.0
        else:
            execution_zone = "ZONE_1_PROFIT_LOCK"
            action = "ROUTE_PROFIT_LOCK"
            vol_pres = 100.0
    elif otype in ("SMART_TRAILING_STOP", "TRAILING_STOP"):
        is_sell = req.side.upper() == "SELL"
        c_last = req.recent_candles[last_idx]
        span = max(c_last.high - c_last.low, 1e-6)
        wick = max(0.0, (min(c_last.open, c_last.close) - c_last.low) if is_sell else (c_last.high - max(c_last.open, c_last.close))) / span
        order_telemetry = {"base_trail_pct": req.trail_pct, "defense_wick_ratio": round(wick, 2)}
        if metrics.total_toxicity_score >= max(54.0, rules.toxicity_threshold - 14.0) and wick < 0.36:
            execution_zone = "ZONE_3_TOXIC_COMPRESSION"
            action = "COMPRESS_TRAIL_58PCT"
            vol_pres = 100.0
        elif wick >= 0.36 and metrics.rvol <= 1.85:
            execution_zone = "ZONE_2_WICK_CUSHION"
            action = "WICK_ABSORPTION_CUSHION"
            vol_pres = 96.0
        else:
            execution_zone = "ZONE_1_STANDARD_TRAIL"
            action = "ROUTE_TRAILING_STOP"
            vol_pres = 100.0
    elif otype in ("SMART_BRACKET", "BRACKET"):
        is_short = req.side.upper() == "SELL"
        br_sl = req.bracket_stop_price or round(req.limit_price * (1.04 if is_short else 0.96), 2)
        br_tp = req.bracket_take_profit_price or round(req.limit_price * (0.91 if is_short else 1.09), 2)
        planned_rr = round(abs(br_tp - req.limit_price) / max(0.01, abs(req.limit_price - br_sl)), 2)
        is_dangerous = is_tail_precision_dangerous(metrics=metrics, rules=rules, preset=req.preset, protection_enabled=True)
        order_telemetry = {
            "entry_limit": req.limit_price,
            "bracket_stop_price": br_sl,
            "bracket_take_profit_price": br_tp,
            "planned_rr": planned_rr,
            "outside_rth": req.outside_rth,
        }
        if not is_dangerous:
            execution_zone = "ZONE_1_CLEAN_BRACKET"
            action = "ARM_SMART_BRACKET_OCO"
            vol_pres = 100.0
            custom_flags = [f"Smart Bracket OCO armed (Entry ${req.limit_price:.2f} / SL ${br_sl:.2f} / TP ${br_tp:.2f} · {planned_rr}:1 R:R)"]
        else:
            execution_zone = "ZONE_3_FULL_LIFECYCLE_ALPHA"
            action = "STAGE_BRACKET_ENTRY_AND_ARM_OCO"
            vol_pres = 96.5
            custom_flags = [f"Toxic entry flow ({metrics.total_toxicity_score}/100) — deferring Leg 1 entry via Trailing Floor before arming OCO"]
    else:
        is_dangerous = is_tail_precision_dangerous(
            metrics=metrics,
            rules=rules,
            preset=req.preset,
            protection_enabled=True,
        )
        execution_zone = resolve_execution_zone(metrics=metrics, rules=rules, is_dangerous=is_dangerous)
        if not is_dangerous:
            action = "ROUTE_TO_EXCHANGE"
            vol_pres = 100.0
        elif req.protection_mode == "ADAPTIVE_AUTO":
            if execution_zone == "ZONE_3_METRIC_TRANCHES":
                action = "SMART_TRANCHES"
                vol_pres = 95.5
            else:
                action = "TRAILING_FLOOR"
                vol_pres = 97.1
        else:
            action = req.protection_mode
            if action == "TRAILING_FLOOR":
                vol_pres = 97.1
            elif action == "SMART_TRANCHES":
                vol_pres = 95.5
            elif action == "REQUIRE_CONFIRMATION":
                vol_pres = 45.0
            else:
                vol_pres = 0.0

    receipt = build_mifid_audit_receipt(
        symbol=req.symbol,
        side=req.side,
        limit_price=req.limit_price,
        quantity=req.quantity,
        protection_mode=req.protection_mode,
        decision=action,
        rules=rules,
        metrics=metrics,
        broker_volume_preserved_pct=vol_pres,
        capital_saved_usd=0.0,
        execution_zone=execution_zone,
        order_type=otype,
        custom_flags=custom_flags,
    )
    _record_audit_receipt(receipt)

    return {
        "broker_order_id": req.broker_order_id,
        "symbol": req.symbol,
        "order_type": otype,
        "oms_action": action,
        "execution_zone": execution_zone,
        "broker_volume_preserved_pct": vol_pres,
        "toxicity_score": metrics.total_toxicity_score,
        "threshold": rules.toxicity_threshold,
        "order_telemetry": order_telemetry,
        "metrics": metrics.model_dump(),
        "compliance_receipt": receipt,
    }


@app.post("/api/v1/b2b/roi-estimate", tags=["5. Integración OMS Bróker (Producción)"])
async def broker_executive_roi(req: BrokerROISimulationRequest):
    """
    Simulador Financiero B2B v5.0 calibrado con el estudio causal Alpaca SIP (45.376 órdenes, 2021-2026):
    - Solo ~8.0% de los toques caen en la cola Tail-Precision (Tox >= 75); el 92.0% sano se ejecuta al 100%.
    - En la cola tóxica, los modos adaptativos (Suelo Dinámico Flex / Tramos 30/35/35) conservan ~95.5% del volumen,
      preservando hasta el 99.64% del volumen global del bróker (-0.36% estático frente a +4-8x en retención y LTV).
    """
    annual_limit_vol_usd = req.monthly_limit_volume_musd * 12.0 * 1_000_000.0
    annual_limit_rev_usd = annual_limit_vol_usd * (req.avg_fee_bps / 10_000.0)

    # Calibración empírica Alpaca SIP (2021-2026): 7.7%-8.0% de los toques reales activan el umbral Tox >= 75
    toxic_touch_share = 0.08
    toxic_vol_usd = annual_limit_vol_usd * toxic_touch_share

    # Capital protegido / mejora de ejecución en eventos tóxicos severos
    client_capital_protected_usd = toxic_vol_usd * 0.068

    # Resolución empírica de la objeción de volumen:
    # - Modos adaptativos pro-volumen (ADAPTIVE_AUTO / Tramos 30-35-35 / Suelo Dinámico) preservan 95.5% del volumen en cola tóxica
    # - Modos de pausa/invalidación preservan ~38% por re-colocación consciente posterior
    # -> Al 100% de adopción adaptativa: 92.0% * 100% + 8.0% * 95.5% = 99.64% de volumen global preservado
    pro_share = req.pro_volume_mode_adoption_pct / 100.0
    toxic_volume_retained_ratio = pro_share * 0.955 + (1.0 - pro_share) * 0.38
    overall_volume_preserved_pct = round(((1.0 - toxic_touch_share) + toxic_touch_share * toxic_volume_retained_ratio) * 100.0, 2)

    fee_drag_if_cancel_only_usd = annual_limit_rev_usd * toxic_touch_share * 0.62
    fee_recovered_by_pro_modes_usd = annual_limit_rev_usd * toxic_touch_share * (toxic_volume_retained_ratio - 0.38)

    # Reducción de Churn y Retención de LTV (clientes que no abandonan tras sufrir pérdidas súbitas)
    avg_annual_rev_per_account = max(35.0, (annual_limit_rev_usd / max(1, req.active_retail_accounts)) * 2.4)
    accounts_saved_from_blowup = int(req.active_retail_accounts * 0.022)
    retained_ltv_revenue_usd = accounts_saved_from_blowup * avg_annual_rev_per_account * 1.65

    # Ahorro en Margin Bad-Debt / Liquidaciones negativas
    margin_bad_debt_avoided_usd = client_capital_protected_usd * (req.margin_account_share_pct / 100.0) * 0.045

    # Upsell Tier Premium White-Label (ej. suscripción tipo Robinhood Gold / Ultra)
    premium_subscribers = int(req.active_retail_accounts * (req.premium_tier_adoption_pct / 100.0))
    premium_arr_usd = premium_subscribers * req.premium_monthly_price_usd * 12.0

    # Impacto neto total anual en P&L del bróker
    residual_cancel_fee_cost_usd = annual_limit_rev_usd * toxic_touch_share * (1.0 - toxic_volume_retained_ratio)
    total_broker_net_impact_usd = (
        retained_ltv_revenue_usd
        + margin_bad_debt_avoided_usd
        + premium_arr_usd
        - residual_cancel_fee_cost_usd
    )

    return {
        "inputs": req.model_dump(),
        "kpis": {
            "client_capital_protected_musd": round(client_capital_protected_usd / 1_000_000.0, 2),
            "overall_volume_preserved_pct": overall_volume_preserved_pct,
            "fee_recovered_by_pro_modes_kusd": round(fee_recovered_by_pro_modes_usd / 1_000.0, 1),
            "residual_cancel_fee_cost_kusd": round(residual_cancel_fee_cost_usd / 1_000.0, 1),
            "accounts_retained_yearly": accounts_saved_from_blowup,
            "retained_ltv_revenue_musd": round(retained_ltv_revenue_usd / 1_000_000.0, 2),
            "margin_bad_debt_avoided_kusd": round(margin_bad_debt_avoided_usd / 1_000.0, 1),
            "premium_subscribers": premium_subscribers,
            "premium_arr_musd": round(premium_arr_usd / 1_000_000.0, 2),
            "total_broker_net_impact_musd": round(total_broker_net_impact_usd / 1_000_000.0, 2),
            "fee_drag_avoided_vs_naive_cancel_kusd": round(fee_drag_if_cancel_only_usd / 1_000.0, 1),
        },
        "executive_thesis": (
            f"With Tail-Precision calibration (Tox >= 75, ~8% toxic touches) and {req.pro_volume_mode_adoption_pct:.0f}% "
            f"adoption of 3-Zone adaptive modes, the brokerage retains {overall_volume_preserved_pct:.2f}% of global "
            f"limit-order volume, shields ${round(client_capital_protected_usd / 1_000_000.0, 1)}M/yr in client capital, "
            f"and generates +${round(total_broker_net_impact_usd / 1_000_000.0, 2)}M/yr net P&L uplift across retained LTV, "
            f"avoided margin bad debt, and Premium tier ARR."
        ),
    }


@app.get("/api/v1/b2b/audit-log", tags=["5. Integración OMS Bróker (Producción)"])
async def get_compliance_audit_log():
    """Devuelve los últimos recibos criptográficos deterministas SHA-256 (MiFID II / Best Execution)."""
    return {"count": len(AUDIT_RECEIPTS_LOG), "receipts": AUDIT_RECEIPTS_LOG}


@app.get("/api/v1/portfolio", tags=["6. Cartera & Perfil del Inversor"])
async def get_portfolio():
    return {"portfolio": USER_PORTFOLIO.model_dump()}


@app.put("/api/v1/portfolio", tags=["6. Portfolio & Investor Profile"])
async def update_portfolio(portfolio: PortfolioState):
    global USER_PORTFOLIO
    USER_PORTFOLIO = portfolio
    save_user_portfolio_json(USER_PORTFOLIO.model_dump())
    return {"portfolio": USER_PORTFOLIO.model_dump()}


@app.post("/api/v1/portfolio/sync-prices", tags=["6. Portfolio & Investor Profile"])
async def sync_portfolio_live_prices():
    """Syncs live price for every holding in USER_PORTFOLIO from real market feeds and persists to SQLite."""
    global USER_PORTFOLIO
    if not USER_PORTFOLIO.holdings:
        return {"synced_count": 0, "updated_symbols": [], "portfolio": USER_PORTFOLIO.model_dump()}

    async def _fetch_last(sym: str) -> tuple[str, Optional[float]]:
        try:
            b = await fetch_real_market_data(symbol=sym, timeframe="1d")
            px = float(b["quote"]["last_price"])
            return sym, round(px, 2) if px > 0 else None
        except Exception:
            return sym, None

    results = await asyncio.gather(*[_fetch_last(h.symbol) for h in USER_PORTFOLIO.holdings])
    price_map = {sym: px for sym, px in results if px is not None}
    updated: List[Dict[str, Any]] = []
    for h in USER_PORTFOLIO.holdings:
        if h.symbol in price_map:
            old_px = h.price
            new_px = price_map[h.symbol]
            h.price = new_px
            updated.append({"symbol": h.symbol, "old_price": old_px, "new_price": new_px})

    save_user_portfolio_json(USER_PORTFOLIO.model_dump())
    return {
        "synced_count": len(updated),
        "updated_symbols": updated,
        "synced_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "portfolio": USER_PORTFOLIO.model_dump(),
    }


@app.post("/api/v1/portfolio/impact", tags=["6. Cartera & Perfil del Inversor"])
async def compute_pre_trade_portfolio_impact(req: PreTradeImpactRequest):
    if req.portfolio is None:
        req.portfolio = USER_PORTFOLIO
    return evaluate_pre_trade_impact(req)


class AlpacaConnectRequest(BaseModel):
    api_key: str
    api_secret: str
    persist: bool = True


class ShadowOrderCreateRequest(BaseModel):
    symbol: str = "NVDA"
    side: str = "BUY"
    quantity: float = Field(default=10.0, gt=0)
    limit_price: float = Field(gt=0)
    protection_mode: str = "ADAPTIVE_AUTO"
    preset: str = "AUTO_SIGMA"
    rules: RiskRules = Field(default_factory=RiskRules)


class BenchmarkRunRequest(BaseModel):
    notional_per_order_usd: float = Field(default=10000.0, ge=1000.0, le=1000000.0)


@app.get("/api/v1/alpaca/status", tags=["7. Alpaca Paper Trading & Shadow A/B Lab"])
async def api_alpaca_status():
    return await verify_alpaca_connection()


@app.post("/api/v1/alpaca/connect", tags=["7. Alpaca Paper Trading & Shadow A/B Lab"])
async def api_alpaca_connect(req: AlpacaConnectRequest):
    return await verify_alpaca_connection(
        api_key=req.api_key,
        api_secret=req.api_secret,
        persist=req.persist,
    )


@app.post("/api/v1/alpaca/disconnect", tags=["7. Alpaca Paper Trading & Shadow A/B Lab"])
async def api_alpaca_disconnect():
    return disconnect_alpaca()


@app.get("/api/v1/alpaca/shadow-orders", tags=["7. Alpaca Paper Trading & Shadow A/B Lab"])
async def api_list_shadow_orders():
    return {
        "orders": list_shadow_orders(limit=100),
        "summary": get_shadow_orders_summary(),
    }


@app.post("/api/v1/alpaca/shadow-orders", tags=["7. Alpaca Paper Trading & Shadow A/B Lab"])
async def api_create_shadow_order(req: ShadowOrderCreateRequest):
    try:
        order = await create_shadow_order(
            symbol=req.symbol,
            side=req.side,
            quantity=req.quantity,
            limit_price=req.limit_price,
            protection_mode=req.protection_mode,
            preset=req.preset,
            custom_rules=req.rules,
        )
        return {
            "order": order,
            "orders": list_shadow_orders(limit=100),
            "summary": get_shadow_orders_summary(),
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Error creando orden Shadow para {req.symbol}: {exc}")


@app.post("/api/v1/alpaca/shadow-orders/poll", tags=["7. Alpaca Paper Trading & Shadow A/B Lab"])
async def api_poll_shadow_orders():
    return await evaluate_all_shadow_orders()


@app.delete("/api/v1/alpaca/shadow-orders/{order_id}", tags=["7. Alpaca Paper Trading & Shadow A/B Lab"])
async def api_delete_shadow_order(order_id: str):
    delete_shadow_order(order_id)
    return {
        "orders": list_shadow_orders(limit=100),
        "summary": get_shadow_orders_summary(),
    }


@app.post("/api/v1/benchmark/run", tags=["8. Estudio Cuantitativo Histórico Real"])
async def api_run_benchmark(req: BenchmarkRunRequest = BenchmarkRunRequest()):
    try:
        summary = await run_historical_benchmark(notional_per_order_usd=req.notional_per_order_usd)
        return {"status": "completed", "summary": summary}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error ejecutando benchmark histórico: {exc}")


@app.get("/api/v1/benchmark/latest", tags=["8. Estudio Cuantitativo Histórico Real"])
async def api_latest_benchmark():
    latest = get_latest_benchmark_run()
    if not latest:
        return {"has_data": False, "summary": None}
    return {"has_data": True, **latest}


@app.get("/api/v1/benchmark/export-csv", tags=["8. Estudio Cuantitativo Histórico Real"])
async def api_export_benchmark_csv():
    csv_text = export_latest_benchmark_csv()
    if not csv_text:
        raise HTTPException(status_code=404, detail="Aún no hay ningún estudio ejecutado.")
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=meridian-real-benchmark.csv"},
    )


@app.post("/api/v1/benchmark/run-suite", tags=["8. Multi-Order Empirical Suite Benchmark (v7.0)"])
async def api_run_suite_benchmark(req: BenchmarkRunRequest = BenchmarkRunRequest()):
    try:
        summary = await run_multi_order_suite_benchmark(notional_per_order_usd=req.notional_per_order_usd)
        return {"status": "completed", "summary": summary}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Multi-order suite benchmark error: {exc}")


@app.get("/api/v1/benchmark/suite-latest", tags=["8. Multi-Order Empirical Suite Benchmark (v7.0)"])
async def api_latest_suite_benchmark():
    latest = get_latest_suite_benchmark()
    if not latest:
        return {"has_data": False, "summary": None}
    return {"has_data": True, **latest}


class ForwardSeedRequest(BaseModel):
    tickers: Optional[List[str]] = None
    discount_pct: float = Field(default=1.8, ge=0.2, le=15.0)
    notional_usd: float = Field(default=2000.0, ge=250.0, le=25000.0)
    protection_mode: str = "ADAPTIVE_AUTO"
    force: bool = False


class ForwardAutopilotRequest(BaseModel):
    enabled: bool = True
    auto_seed_daily: bool = True
    poll_interval_sec: int = Field(default=60, ge=15, le=900)
    discount_pct: float = Field(default=1.8, ge=0.2, le=15.0)
    notional_usd: float = Field(default=2000.0, ge=250.0, le=25000.0)
    protection_mode: str = "ADAPTIVE_AUTO"
    tickers: Optional[List[str]] = None


@app.get("/api/v1/forward-test/status", tags=["9. Forward Test Automatizado (Alpaca Paper)"])
async def api_forward_test_status():
    return await forward_autopilot.get_status()


@app.post("/api/v1/forward-test/seed-now", tags=["9. Forward Test Automatizado (Alpaca Paper)"])
async def api_forward_test_seed_now(req: ForwardSeedRequest = ForwardSeedRequest()):
    try:
        return await launch_daily_forward_session(
            tickers=req.tickers,
            discount_pct=req.discount_pct,
            notional_usd=req.notional_usd,
            protection_mode=req.protection_mode,
            force=req.force,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Error lanzando sesión de Forward Test: {exc}")


@app.post("/api/v1/forward-test/autopilot", tags=["9. Forward Test Automatizado (Alpaca Paper)"])
async def api_forward_test_autopilot(req: ForwardAutopilotRequest):
    return await forward_autopilot.configure(
        enabled=req.enabled,
        auto_seed_daily=req.auto_seed_daily,
        poll_interval_sec=req.poll_interval_sec,
        discount_pct=req.discount_pct,
        notional_usd=req.notional_usd,
        protection_mode=req.protection_mode,
        tickers=req.tickers,
    )


@app.get("/api/v1/forward-test/export-csv", tags=["9. Forward Test Automatizado (Alpaca Paper)"])
async def api_forward_test_export_csv():
    csv_text = export_shadow_orders_csv()
    return PlainTextResponse(
        content=csv_text,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=meridian-live-forward-test.csv"},
    )


FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
