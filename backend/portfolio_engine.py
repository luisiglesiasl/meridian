"""
Motor Cuantitativo Pre-Trade v4.0: Impacto en Cartera & Encaje con el Perfil del Inversor.
- Pesos ponderados por posición y por sector
- Rentabilidad esperada (CAPM / factorial), Volatilidad Markowitz, Beta, Sharpe, VaR 95%, Stress Test -10%
- Sobreescritura en vivo de volatilidad y beta real calculadas desde las velas del activo buscado
- Acoplamiento Cartera <-> ShieldOrder ("Portfolio-Aware Execution"): recomienda automáticamente
  Smart Position Sizing + endurecimiento de reglas y modo óptimo de protección según el perfil.
"""

from __future__ import annotations
import math
from typing import List, Dict, Any, Optional, Literal
from pydantic import BaseModel, Field

RISK_FREE_RATE = 4.25
MARKET_RISK_PREMIUM = 5.8

ASSET_METADATA: Dict[str, Dict[str, Any]] = {
    "ASML": {"name": "ASML Holding N.V.", "sector": "Semiconductors", "beta": 1.38, "vol": 34.5, "exp_ret": 14.2, "style": "GROWTH", "price_fallback": 1336.0},
    "NVDA": {"name": "NVIDIA Corp.", "sector": "Semiconductors", "beta": 1.68, "vol": 46.0, "exp_ret": 16.5, "style": "GROWTH", "price_fallback": 138.0},
    "AMD":  {"name": "AMD Inc.", "sector": "Semiconductors", "beta": 1.62, "vol": 44.0, "exp_ret": 15.2, "style": "GROWTH", "price_fallback": 145.0},
    "INTC": {"name": "Intel Corp.", "sector": "Semiconductors", "beta": 1.15, "vol": 38.0, "exp_ret": 9.8, "style": "VALUE", "price_fallback": 24.0},
    "SMCI": {"name": "Super Micro Computer", "sector": "Technology", "beta": 1.85, "vol": 62.0, "exp_ret": 17.0, "style": "GROWTH", "price_fallback": 42.0},
    "AAPL": {"name": "Apple Inc.", "sector": "Technology", "beta": 1.18, "vol": 24.0, "exp_ret": 11.4, "style": "QUALITY", "price_fallback": 230.0},
    "MSFT": {"name": "Microsoft Corp.", "sector": "Technology", "beta": 1.12, "vol": 23.5, "exp_ret": 11.8, "style": "QUALITY", "price_fallback": 425.0},
    "META": {"name": "Meta Platforms", "sector": "Technology", "beta": 1.35, "vol": 35.0, "exp_ret": 13.8, "style": "GROWTH", "price_fallback": 590.0},
    "GOOGL":{"name": "Alphabet Inc.", "sector": "Technology", "beta": 1.15, "vol": 26.0, "exp_ret": 11.6, "style": "GROWTH", "price_fallback": 175.0},
    "AMZN": {"name": "Amazon.com Inc.", "sector": "Consumer Cyclical", "beta": 1.28, "vol": 31.0, "exp_ret": 13.0, "style": "GROWTH", "price_fallback": 205.0},
    "TSLA": {"name": "Tesla Inc.", "sector": "Consumer Cyclical", "beta": 1.92, "vol": 56.0, "exp_ret": 16.8, "style": "GROWTH", "price_fallback": 385.0},
    "JNJ":  {"name": "Johnson & Johnson", "sector": "Healthcare", "beta": 0.56, "vol": 15.2, "exp_ret": 7.6, "style": "DIVIDEND", "price_fallback": 156.0},
    "UNH":  {"name": "UnitedHealth Group", "sector": "Healthcare", "beta": 0.68, "vol": 19.5, "exp_ret": 9.2, "style": "QUALITY", "price_fallback": 580.0},
    "JPM":  {"name": "JPMorgan Chase", "sector": "Financials", "beta": 1.06, "vol": 22.8, "exp_ret": 10.4, "style": "VALUE", "price_fallback": 240.0},
    "V":    {"name": "Visa Inc.", "sector": "Financials", "beta": 0.94, "vol": 19.8, "exp_ret": 10.8, "style": "QUALITY", "price_fallback": 305.0},
    "PG":   {"name": "Procter & Gamble", "sector": "Consumer Defensive", "beta": 0.48, "vol": 14.5, "exp_ret": 7.2, "style": "DIVIDEND", "price_fallback": 168.0},
    "KO":   {"name": "Coca-Cola Co.", "sector": "Consumer Defensive", "beta": 0.55, "vol": 15.0, "exp_ret": 7.4, "style": "DIVIDEND", "price_fallback": 64.0},
    "XOM":  {"name": "Exxon Mobil", "sector": "Energy", "beta": 0.85, "vol": 24.5, "exp_ret": 9.3, "style": "DIVIDEND", "price_fallback": 118.0},
    "SPY":  {"name": "SPDR S&P 500 ETF", "sector": "Index ETF", "beta": 1.00, "vol": 15.5, "exp_ret": 10.0, "style": "BALANCED", "price_fallback": 595.0},
    "QQQ":  {"name": "Invesco QQQ Trust", "sector": "Index ETF", "beta": 1.18, "vol": 21.0, "exp_ret": 11.8, "style": "GROWTH", "price_fallback": 505.0},
    "BTC-USD": {"name": "Bitcoin USD", "sector": "Crypto", "beta": 1.85, "vol": 58.0, "exp_ret": 19.0, "style": "GROWTH", "price_fallback": 94000.0},
    "ETH-USD": {"name": "Ethereum USD", "sector": "Crypto", "beta": 1.95, "vol": 64.0, "exp_ret": 18.5, "style": "GROWTH", "price_fallback": 3300.0},
    "SOL-USD": {"name": "Solana USD", "sector": "Crypto", "beta": 2.20, "vol": 78.0, "exp_ret": 21.0, "style": "GROWTH", "price_fallback": 215.0},
}


class Holding(BaseModel):
    symbol: str
    shares: float = Field(gt=0)
    price: Optional[float] = None
    sector: Optional[str] = None


class InvestorProfile(BaseModel):
    risk_tolerance: Literal["CONSERVATIVE", "MODERATE", "AGGRESSIVE"] = "MODERATE"
    time_horizon: Literal["SHORT", "MEDIUM", "LONG"] = "LONG"
    target_annual_return_pct: float = Field(default=11.0, ge=3.0, le=30.0)
    max_portfolio_volatility_pct: float = Field(default=18.5, ge=8.0, le=38.0)
    max_drawdown_tolerance_pct: float = Field(default=15.0, ge=5.0, le=40.0)
    investment_style: Literal["GROWTH", "VALUE", "DIVIDEND", "BALANCED"] = "BALANCED"
    preferred_sectors: List[str] = Field(
        default_factory=lambda: ["Technology", "Semiconductors", "Healthcare", "Financials"]
    )
    max_single_position_pct: float = Field(default=15.0, ge=5.0, le=50.0)
    max_sector_weight_pct: float = Field(default=35.0, ge=10.0, le=80.0)


class PortfolioState(BaseModel):
    cash_usd: float = 18500.0
    holdings: List[Holding] = Field(default_factory=list)
    profile: InvestorProfile = Field(default_factory=InvestorProfile)


class PreTradeImpactRequest(BaseModel):
    symbol: str
    side: Literal["BUY", "SELL"] = "BUY"
    quantity: float = Field(gt=0)
    limit_price: float = Field(gt=0)
    current_market_price: Optional[float] = None
    shield_protection_index: float = Field(default=0.55, ge=0.0, le=1.0)
    earnings_window_active: bool = False
    portfolio: Optional[PortfolioState] = None
    live_asset_vol_pct: Optional[float] = None
    live_asset_beta: Optional[float] = None


def get_default_portfolio() -> PortfolioState:
    """Cartera realista de 8 acciones en Interactive Brokers + liquidez inicial."""
    return PortfolioState(
        cash_usd=18500.0,
        holdings=[
            Holding(symbol="AAPL", shares=55, price=230.0),
            Holding(symbol="MSFT", shares=30, price=425.0),
            Holding(symbol="NVDA", shares=75, price=138.0),
            Holding(symbol="JNJ", shares=70, price=156.0),
            Holding(symbol="JPM", shares=45, price=240.0),
            Holding(symbol="V", shares=35, price=305.0),
            Holding(symbol="PG", shares=55, price=168.0),
            Holding(symbol="XOM", shares=80, price=118.0),
        ],
        profile=InvestorProfile(),
    )


def get_asset_info(
    symbol: str,
    fallback_price: float = 100.0,
    live_vol_pct: Optional[float] = None,
    live_beta: Optional[float] = None,
) -> Dict[str, Any]:
    sym = symbol.strip().upper()
    if sym in ASSET_METADATA:
        info = dict(ASSET_METADATA[sym])
        info["symbol"] = sym
        info["data_calibrated"] = "Referencia + Mercado en vivo" if live_vol_pct else "Referencia cuantitativa"
    else:
        is_crypto = sym.endswith("-USD") or sym.endswith("USDT")
        info = {
            "symbol": sym,
            "name": sym,
            "sector": "Crypto" if is_crypto else "Equities / Other",
            "beta": 1.85 if is_crypto else 1.12,
            "vol": 60.0 if is_crypto else 27.5,
            "exp_ret": 17.5 if is_crypto else round(RISK_FREE_RATE + 1.12 * MARKET_RISK_PREMIUM, 1),
            "style": "GROWTH" if is_crypto else "BALANCED",
            "price_fallback": fallback_price,
            "data_calibrated": "Calibrado en vivo (velas reales)" if live_vol_pct else "Estimación sectorial",
        }

    if live_vol_pct and live_vol_pct > 5.0:
        info["vol"] = round(0.55 * float(live_vol_pct) + 0.45 * float(info["vol"]), 1)
    if live_beta and live_beta > 0.2:
        info["beta"] = round(0.50 * float(live_beta) + 0.50 * float(info["beta"]), 2)
        if sym not in ASSET_METADATA:
            info["exp_ret"] = round(RISK_FREE_RATE + info["beta"] * MARKET_RISK_PREMIUM, 1)
    return info


def _pair_correlation(sec_a: str, sec_b: str, sym_a: str, sym_b: str) -> float:
    if sym_a == sym_b:
        return 1.0
    if sec_a == "Cash" or sec_b == "Cash":
        return 0.0
    if sec_a == "Crypto" or sec_b == "Crypto":
        return 0.78 if sec_a == sec_b else 0.22
    tech_cluster = {"Technology", "Semiconductors"}
    if sec_a == sec_b:
        return 0.68
    if sec_a in tech_cluster and sec_b in tech_cluster:
        return 0.62
    defensive = {"Healthcare", "Consumer Defensive"}
    if sec_a in defensive and sec_b in defensive:
        return 0.48
    return 0.36


def _compute_portfolio_metrics(positions: List[Dict[str, Any]], cash_usd: float) -> Dict[str, Any]:
    equity_val = sum(p["value_usd"] for p in positions)
    total_nav = max(1.0, equity_val + max(0.0, cash_usd))

    all_nodes = []
    for p in positions:
        w = p["value_usd"] / total_nav
        all_nodes.append({**p, "weight": w})
    if cash_usd > 0:
        all_nodes.append({
            "symbol": "CASH",
            "sector": "Cash",
            "beta": 0.0,
            "vol": 0.5,
            "exp_ret": RISK_FREE_RATE,
            "weight": cash_usd / total_nav,
            "value_usd": cash_usd,
        })

    exp_return = sum(n["weight"] * n["exp_ret"] for n in all_nodes)
    beta = sum(n["weight"] * n["beta"] for n in all_nodes)

    variance = 0.0
    for a in all_nodes:
        for b in all_nodes:
            rho = _pair_correlation(a["sector"], b["sector"], a["symbol"], b["symbol"])
            variance += a["weight"] * b["weight"] * (a["vol"] / 100.0) * (b["vol"] / 100.0) * rho
    vol_pct = math.sqrt(max(0.0, variance)) * 100.0
    sharpe = (exp_return - RISK_FREE_RATE) / max(0.5, vol_pct)

    monthly_vol = (vol_pct / 100.0) / math.sqrt(12.0)
    monthly_mu = (exp_return / 100.0) / 12.0
    var_95_pct = max(0.0, (1.645 * monthly_vol - monthly_mu) * 100.0)
    var_95_usd = (var_95_pct / 100.0) * total_nav

    stress_10_pct = round(-10.0 * beta, 2)
    stress_10_usd = round((stress_10_pct / 100.0) * total_nav, 2)

    inv_weights = [p["value_usd"] / max(1.0, equity_val) for p in positions if p["value_usd"] > 0]
    hhi = sum(w * w for w in inv_weights) if inv_weights else 1.0
    effective_n = round(1.0 / max(1e-6, hhi), 2)

    sectors: Dict[str, float] = {}
    for n in all_nodes:
        sec = n["sector"]
        sectors[sec] = round(sectors.get(sec, 0.0) + n["weight"] * 100.0, 2)

    return {
        "total_nav_usd": round(total_nav, 2),
        "invested_usd": round(equity_val, 2),
        "cash_usd": round(cash_usd, 2),
        "cash_pct": round((cash_usd / total_nav) * 100.0, 2),
        "expected_return_pct": round(exp_return, 2),
        "volatility_pct": round(vol_pct, 2),
        "beta": round(beta, 2),
        "sharpe_ratio": round(sharpe, 2),
        "var_95_monthly_pct": round(var_95_pct, 2),
        "var_95_monthly_usd": round(var_95_usd, 2),
        "stress_mkt_minus10_pct": stress_10_pct,
        "stress_mkt_minus10_usd": stress_10_usd,
        "effective_n": effective_n,
        "sector_weights": sectors,
        "positions": [
            {
                "symbol": p["symbol"],
                "name": p["name"],
                "sector": p["sector"],
                "shares": round(p["shares"], 4),
                "price": round(p["price"], 2),
                "value_usd": round(p["value_usd"], 2),
                "weight_pct": round((p["value_usd"] / total_nav) * 100.0, 2),
                "beta": p["beta"],
                "vol": p["vol"],
                "exp_ret": p["exp_ret"],
            }
            for p in sorted(positions, key=lambda x: x["value_usd"], reverse=True)
        ],
    }


def evaluate_pre_trade_impact(req: PreTradeImpactRequest) -> Dict[str, Any]:
    pf = req.portfolio or get_default_portfolio()
    profile = pf.profile
    target_sym = req.symbol.strip().upper()
    target_meta = get_asset_info(
        target_sym,
        fallback_price=req.limit_price,
        live_vol_pct=req.live_asset_vol_pct,
        live_beta=req.live_asset_beta,
    )
    order_value = round(req.quantity * req.limit_price, 2)

    # 1. Estado ANTES
    before_pos_map: Dict[str, Dict[str, Any]] = {}
    for h in pf.holdings:
        sym = h.symbol.strip().upper()
        is_target = sym == target_sym
        meta = get_asset_info(
            sym,
            fallback_price=h.price or 100.0,
            live_vol_pct=req.live_asset_vol_pct if is_target else None,
            live_beta=req.live_asset_beta if is_target else None,
        )
        px = float(h.price) if h.price and h.price > 0 else float(meta["price_fallback"])
        if is_target:
            px = req.limit_price
        before_pos_map[sym] = {
            "symbol": sym,
            "name": meta["name"],
            "sector": h.sector or meta["sector"],
            "shares": float(h.shares),
            "price": px,
            "value_usd": float(h.shares) * px,
            "beta": meta["beta"],
            "vol": meta["vol"],
            "exp_ret": meta["exp_ret"],
            "style": meta["style"],
        }

    before_metrics = _compute_portfolio_metrics(list(before_pos_map.values()), pf.cash_usd)

    # 2. Estado DESPUÉS
    after_pos_map = {k: dict(v) for k, v in before_pos_map.items()}
    if req.side == "BUY":
        after_cash = pf.cash_usd - order_value
        if target_sym in after_pos_map:
            after_pos_map[target_sym]["shares"] += req.quantity
            after_pos_map[target_sym]["price"] = req.limit_price
            after_pos_map[target_sym]["value_usd"] = after_pos_map[target_sym]["shares"] * req.limit_price
        else:
            after_pos_map[target_sym] = {
                "symbol": target_sym,
                "name": target_meta["name"],
                "sector": target_meta["sector"],
                "shares": req.quantity,
                "price": req.limit_price,
                "value_usd": order_value,
                "beta": target_meta["beta"],
                "vol": target_meta["vol"],
                "exp_ret": target_meta["exp_ret"],
                "style": target_meta["style"],
            }
    else:
        after_cash = pf.cash_usd + order_value
        if target_sym in after_pos_map:
            new_sh = max(0.0, after_pos_map[target_sym]["shares"] - req.quantity)
            if new_sh <= 0.0001:
                del after_pos_map[target_sym]
            else:
                after_pos_map[target_sym]["shares"] = new_sh
                after_pos_map[target_sym]["value_usd"] = new_sh * req.limit_price

    after_metrics = _compute_portfolio_metrics(list(after_pos_map.values()), after_cash)

    before_sym_weight = next((p["weight_pct"] for p in before_metrics["positions"] if p["symbol"] == target_sym), 0.0)
    after_sym_weight = next((p["weight_pct"] for p in after_metrics["positions"] if p["symbol"] == target_sym), 0.0)

    target_sector = target_meta["sector"]
    before_sec_weight = before_metrics["sector_weights"].get(target_sector, 0.0)
    after_sec_weight = after_metrics["sector_weights"].get(target_sector, 0.0)

    fit_score = 92
    warnings: List[str] = []
    positives: List[str] = []

    risk_caps = {
        "CONSERVATIVE": {"max_beta": 0.90, "max_vol": min(profile.max_portfolio_volatility_pct, 15.0)},
        "MODERATE": {"max_beta": 1.18, "max_vol": profile.max_portfolio_volatility_pct},
        "AGGRESSIVE": {"max_beta": 1.55, "max_vol": max(profile.max_portfolio_volatility_pct, 24.0)},
    }[profile.risk_tolerance]
    # Respetar siempre el techo explícito de volatilidad elegido por el usuario en su perfil
    risk_caps["max_vol"] = round(float(profile.max_portfolio_volatility_pct), 1)

    over_single = req.side == "BUY" and after_sym_weight > profile.max_single_position_pct
    over_sector = req.side == "BUY" and after_sec_weight > profile.max_sector_weight_pct
    over_beta = after_metrics["beta"] > risk_caps["max_beta"]
    over_vol = after_metrics["volatility_pct"] > risk_caps["max_vol"]

    if over_single:
        excess = round(after_sym_weight - profile.max_single_position_pct, 1)
        fit_score -= min(28, int(excess * 2.5 + 8))
        warnings.append(
            f"Sobreconcentración en {target_sym}: pasaría a pesar un {after_sym_weight:.1f}% de tu cartera (límite {profile.max_single_position_pct:.0f}%)."
        )
    elif req.side == "BUY":
        positives.append(
            f"Peso controlado en {target_sym} ({after_sym_weight:.1f}%), dentro de tu límite máximo del {profile.max_single_position_pct:.0f}%."
        )

    if over_sector:
        excess_s = round(after_sec_weight - profile.max_sector_weight_pct, 1)
        fit_score -= min(20, int(excess_s * 1.5 + 6))
        warnings.append(
            f"Exposición elevada al sector {target_sector}: sube de {before_sec_weight:.1f}% a {after_sec_weight:.1f}% (límite {profile.max_sector_weight_pct:.0f}%)."
        )

    if over_beta:
        fit_score -= 16
        warnings.append(
            f"Riesgo de mercado alto para perfil {profile.risk_tolerance}: la Beta sube a {after_metrics['beta']:.2f} (máx. recomendado {risk_caps['max_beta']:.2f})."
        )
    if over_vol:
        fit_score -= 14
        warnings.append(
            f"Volatilidad proyectada ({after_metrics['volatility_pct']:.1f}%) por encima del rango ideal (< {risk_caps['max_vol']:.1f}%)."
        )

    if req.side == "BUY" and profile.time_horizon == "SHORT" and target_meta["vol"] > 28.0:
        fit_score -= 15
        warnings.append(
            f"Desajuste temporal: {target_sym} tiene alta volatilidad ({target_meta['vol']:.0f}% anual) para horizonte corto plazo."
        )
    elif req.side == "BUY" and profile.time_horizon == "LONG" and target_meta["exp_ret"] >= profile.target_annual_return_pct:
        positives.append(
            f"Buen encaje con horizonte largo plazo: impulsa la rentabilidad hacia tu meta del {profile.target_annual_return_pct:.1f}%."
        )

    if req.side == "BUY" and profile.preferred_sectors and target_sector not in profile.preferred_sectors:
        fit_score -= 8
        warnings.append(
            f"El sector {target_sector} no figura entre tus sectores preferidos ({', '.join(profile.preferred_sectors[:3])})."
        )
    elif req.side == "BUY" and target_sector in profile.preferred_sectors:
        positives.append(f"Alineada con tu sector preferido ({target_sector}).")

    if after_cash < 0:
        fit_score -= 18
        warnings.append(
            f"Liquidez insuficiente: esta orden requiere ${abs(after_cash):,.2f} en margen (cash actual ${pf.cash_usd:,.2f})."
        )

    delta_ret = round(after_metrics["expected_return_pct"] - before_metrics["expected_return_pct"], 2)
    delta_vol = round(after_metrics["volatility_pct"] - before_metrics["volatility_pct"], 2)
    delta_beta = round(after_metrics["beta"] - before_metrics["beta"], 2)
    delta_sharpe = round(after_metrics["sharpe_ratio"] - before_metrics["sharpe_ratio"], 2)

    if delta_sharpe > 0:
        positives.append(f"Mejora la eficiencia riesgo/retorno de la cartera (Ratio de Sharpe +{delta_sharpe:.2f}).")
    if after_metrics["expected_return_pct"] >= profile.target_annual_return_pct:
        positives.append(
            f"Rentabilidad proyectada ({after_metrics['expected_return_pct']:.2f}%) cumple tu meta anual ({profile.target_annual_return_pct:.1f}%)."
        )

    fit_score = max(15, min(99, fit_score))
    if fit_score >= 78:
        fit_label = "Encaje Óptimo"
        fit_tone = "green"
    elif fit_score >= 55:
        fit_label = "Encaje Moderado (Revisar alertas)"
        fit_tone = "amber"
    else:
        fit_label = "Desalineado con tu Perfil"
        fit_tone = "red"

    # Smart Position Sizing (respeta peso máximo individual, peso sectorial, cash Y techo de volatilidad de cartera)
    nav_base = before_metrics["total_nav_usd"]
    current_sym_val = before_pos_map[target_sym]["value_usd"] if target_sym in before_pos_map else 0.0
    room_by_single = max(0.0, (profile.max_single_position_pct / 100.0) * nav_base - current_sym_val)
    room_by_sector = max(0.0, (profile.max_sector_weight_pct / 100.0) * nav_base - (before_sec_weight / 100.0) * nav_base)
    safe_budget = min(room_by_single, room_by_sector, max(0.0, pf.cash_usd))
    cap_qty = int(safe_budget // req.limit_price) if safe_budget >= req.limit_price else 0

    # Verificar además que cap_qty no exceda el techo de volatilidad máxima tolerable de la cartera
    suggested_qty = cap_qty
    vol_capped = False
    if req.side == "BUY" and cap_qty > 0 and before_metrics["volatility_pct"] < risk_caps["max_vol"]:
        for q_test in range(cap_qty, 0, -1):
            test_map = {k: dict(v) for k, v in before_pos_map.items()}
            test_cash = pf.cash_usd - q_test * req.limit_price
            if target_sym in test_map:
                test_map[target_sym]["shares"] += q_test
                test_map[target_sym]["value_usd"] = test_map[target_sym]["shares"] * req.limit_price
            else:
                test_map[target_sym] = {
                    "symbol": target_sym,
                    "name": target_meta["name"],
                    "sector": target_meta["sector"],
                    "shares": float(q_test),
                    "price": req.limit_price,
                    "value_usd": q_test * req.limit_price,
                    "beta": target_meta["beta"],
                    "vol": target_meta["vol"],
                    "exp_ret": target_meta["exp_ret"],
                    "style": target_meta["style"],
                }
            tm = _compute_portfolio_metrics(list(test_map.values()), test_cash)
            if tm["volatility_pct"] <= risk_caps["max_vol"] + 0.05:
                if q_test < cap_qty:
                    vol_capped = True
                suggested_qty = q_test
                break
        else:
            suggested_qty = 1
            vol_capped = True

    if req.side == "BUY" and suggested_qty > 0 and suggested_qty < req.quantity:
        cap_reason = (
            f"respeta tu techo de volatilidad ({risk_caps['max_vol']:.1f}%) y límites de concentración"
            if vol_capped
            else f"mantiene {target_sym} y {target_sector} dentro de tus límites sin usar margen"
        )
        sizing_advice = (
            f"Smart Sizing: ajustar a {suggested_qty} acc. (${suggested_qty * req.limit_price:,.0f}) {cap_reason}."
        )
    elif req.side == "BUY" and suggested_qty == 0 and (over_single or after_cash < 0):
        sizing_advice = (
            f"Smart Sizing: ya estás en tu límite de liquidez o exposición en {target_sector}; considera reducir otra posición."
        )
    else:
        suggested_qty = max(1, suggested_qty) if (req.side == "BUY" and suggested_qty > 0) else int(req.quantity)
        sizing_advice = f"Tamaño adecuado: {int(req.quantity)} acciones encajan dentro de tu presupuesto y límites."

    # ============================================================
    # 5B. ASESOR PRESCRIPTIVO DE ORDEN SEGÚN OBJETIVOS DE CARTERA
    # Recomienda tipo de orden, modo ShieldOrder, precio límite, TIF, tamaño y
    # condiciones exactas para las 5 métricas en función de la cartera del usuario.
    # ============================================================
    mkt_ref = float(req.current_market_price) if (req.current_market_price and req.current_market_price > 0) else req.limit_price
    asset_vol = float(target_meta["vol"])
    asset_beta = float(target_meta["beta"])
    asset_ret = float(target_meta["exp_ret"])
    vol_headroom = round(risk_caps["max_vol"] - before_metrics["volatility_pct"], 2)
    return_gap = round(profile.target_annual_return_pct - before_metrics["expected_return_pct"], 2)
    sector_mismatch = bool(profile.preferred_sectors and target_sector not in profile.preferred_sectors)
    style_mismatch = (
        (profile.investment_style == "DIVIDEND" and target_meta["style"] == "GROWTH" and asset_vol > 26.0)
        or (profile.investment_style == "VALUE" and asset_vol > 45.0)
    )

    mode_labels = {
        "ADAPTIVE_AUTO": "Auto Adaptativo (3 Zonas)",
        "INVALIDATE": "Invalidar Orden",
        "SMART_TRANCHES": "Tramos Adaptativos (30/35/35)",
        "TRAILING_FLOOR": "Suelo Dinámico Flex",
        "REQUIRE_CONFIRMATION": "Confirmación Móvil",
    }

    # Determinar Arquetipo Estratégico y Modo de Orden Óptimo
    if req.earnings_window_active or sector_mismatch or style_mismatch or after_cash < 0:
        adv_mode = "REQUIRE_CONFIRMATION"
        adv_order_type = "SMART_LIMIT"
        archetype_title = "Ejecución Supervisada · Confirmación Móvil"
        archetype_tag = "CONTROL DE MANDATO"
        strictness_mult = 0.84
        discount_pct = 2.2
        adv_tif = "GTC" if profile.time_horizon != "SHORT" else "Day"
    elif (
        profile.risk_tolerance == "CONSERVATIVE"
        or profile.max_drawdown_tolerance_pct <= 11.0
        or (profile.time_horizon == "SHORT" and asset_vol > 26.0)
        or vol_headroom <= 0.8
    ):
        adv_mode = "INVALIDATE"
        adv_order_type = "SMART_LIMIT"
        archetype_title = "Escudo Defensivo Estricto · Invalidar Caída"
        archetype_tag = "PRESERVACIÓN DE CAPITAL"
        strictness_mult = 0.74
        discount_pct = min(4.2, max(1.8, asset_vol * 0.085))
        adv_tif = "GTC" if profile.time_horizon == "LONG" else "Day"
    elif (
        profile.risk_tolerance == "AGGRESSIVE"
        and vol_headroom >= 3.0
        and asset_vol >= 28.0
        and (return_gap > 0.5 or profile.target_annual_return_pct >= 13.0)
    ):
        adv_mode = "TRAILING_FLOOR"
        adv_order_type = "SMART_LIMIT"
        archetype_title = "Caza de Suelo Asimétrica · Suelo Dinámico Flex"
        archetype_tag = "MAXIMIZACIÓN DE ALFA"
        strictness_mult = 1.12
        discount_pct = min(4.8, max(2.2, asset_vol * 0.095))
        adv_tif = "GTC"
    elif asset_vol < 20.0 and vol_headroom >= 3.5 and not over_single and not over_sector:
        adv_mode = "ADAPTIVE_AUTO"
        adv_order_type = "SMART_LIMIT"
        archetype_title = "Entrada Eficiente 3-Zonas · Alta Probabilidad"
        archetype_tag = "ACTIVO DEFENSIVO"
        strictness_mult = 1.18
        discount_pct = 1.1
        adv_tif = "GTC" if profile.time_horizon != "SHORT" else "Day"
    else:
        adv_mode = "ADAPTIVE_AUTO"
        adv_order_type = "SMART_LIMIT"
        archetype_title = "Motor Adaptativo 3 Zonas · Tail-Precision"
        archetype_tag = "EQUILIBRIO RIESGO / RETORNO"
        strictness_mult = 0.92 if (vol_headroom < 2.5 or over_single or over_sector) else 1.0
        discount_pct = min(3.4, max(1.5, asset_vol * 0.068))
        adv_tif = "GTC" if (profile.time_horizon in ("MEDIUM", "LONG") and discount_pct >= 1.8) else "Day"

    # Precio límite prescrito según lado de la orden y margen de seguridad del inversor
    if req.side == "BUY":
        rec_limit_price = round(mkt_ref * (1.0 - discount_pct / 100.0), 2)
    else:
        rec_limit_price = round(mkt_ref * (1.0 + discount_pct / 100.0), 2)

    # Recalcular tamaño óptimo al precio límite prescrito
    safe_qty_at_rec = int(safe_budget // rec_limit_price) if (req.side == "BUY" and safe_budget >= rec_limit_price) else int(req.quantity)
    rec_qty = max(1, min(suggested_qty, safe_qty_at_rec)) if (req.side == "BUY" and suggested_qty > 0 and safe_qty_at_rec > 0) else max(1, int(req.quantity))

    # Síntesis matemática de las 5 métricas recomendadas (calibradas al activo σ + objetivos de cartera)
    vol_factor = max(0.55, min(2.1, asset_vol / 28.0))
    dd_factor = max(0.75, min(1.25, profile.max_drawdown_tolerance_pct / 15.0))
    comb_mult = max(0.62, min(1.38, strictness_mult * (0.65 + 0.35 * dd_factor)))

    adv_max_drop = round(max(1.5, min(10.0, 3.6 * vol_factor * comb_mult)), 1)
    adv_max_rvol = round(max(1.5, min(4.2, 2.35 * (0.82 + 0.18 * comb_mult))), 1)
    adv_max_atr = round(max(1.4, min(4.0, 2.25 * (0.82 + 0.18 * comb_mult))), 1)
    adv_min_rsi = int(round(max(18.0, min(38.0, 30.0 - (comb_mult - 1.0) * 11.0 - (vol_factor - 1.0) * 3.0))))
    adv_max_div = round(max(1.4, min(8.0, adv_max_drop * 0.82)), 1)
    adv_tox_th = int(round(max(62.0, min(86.0, 75.0 + (comb_mult - 1.0) * 18.0))))

    adv_reasons: List[str] = []
    if vol_headroom <= 1.5:
        adv_reasons.append(
            f"Margen de volatilidad ajustado (actual {before_metrics['volatility_pct']:.1f}% vs techo {risk_caps['max_vol']:.1f}%): endurecemos Velocidad a {adv_max_drop}% y ATR a {adv_max_atr}x para frenar picos de riesgo."
        )
    else:
        adv_reasons.append(
            f"Tu cartera tiene +{vol_headroom:.1f}% de margen hasta tu techo de volatilidad ({risk_caps['max_vol']:.1f}%), permitiendo {mode_labels[adv_mode]} con filtros calibrados al {asset_vol:.0f}% de volatilidad de {target_sym}."
        )

    if req.side == "BUY" and rec_qty < req.quantity:
        adv_reasons.append(
            f"Restricción de peso y volatilidad: reducimos la posición de {int(req.quantity)} a {rec_qty} acc. (${rec_qty * rec_limit_price:,.0f}) para respetar tu límite del {profile.max_single_position_pct:.0f}% en {target_sym} y {profile.max_sector_weight_pct:.0f}% en {target_sector}."
        )
    else:
        adv_reasons.append(
            f"Tamaño de {rec_qty} acc. (${rec_qty * rec_limit_price:,.0f}) encaja en tu peso máximo ({profile.max_single_position_pct:.0f}%) y tolerancia a caídas ({profile.max_drawdown_tolerance_pct:.0f}%)."
        )

    if return_gap > 0.3 and asset_ret >= profile.target_annual_return_pct:
        adv_reasons.append(
            f"Buscas {profile.target_annual_return_pct:.1f}% anual (cartera actual {before_metrics['expected_return_pct']:.1f}%): fijar límite en ${rec_limit_price:.2f} (-{discount_pct:.1f}% vs mercado, {adv_tif}) aporta margen de seguridad y mejora la rentabilidad esperada."
        )
    elif req.earnings_window_active or sector_mismatch or style_mismatch:
        adv_reasons.append(
            f"Detectado desajuste de mandato o evento activo en {target_sym}: activamos Confirmación Móvil antes de ejecutar en condiciones anómalas."
        )
    else:
        adv_reasons.append(
            f"Horizonte {profile.time_horizon} y perfil {profile.risk_tolerance}: entrada en ${rec_limit_price:.2f} ({adv_tif}) optimiza el equilibrio entre probabilidad de ejecución y protección."
        )

    order_advisor = {
        "archetype_title": archetype_title,
        "archetype_tag": archetype_tag,
        "order_type": adv_order_type,
        "recommended_mode": adv_mode,
        "recommended_mode_label": mode_labels[adv_mode],
        "recommended_tif": adv_tif,
        "recommended_qty": rec_qty,
        "recommended_limit_price": rec_limit_price,
        "entry_discount_pct": round(discount_pct, 1),
        "vol_headroom_pct": vol_headroom,
        "recommended_rules": {
            "lookback_minutes": 60,
            "max_drop_pct": adv_max_drop,
            "max_rvol": adv_max_rvol,
            "max_atr_multiple": adv_max_atr,
            "min_rsi": adv_min_rsi,
            "max_benchmark_divergence_pct": adv_max_div,
            "toxicity_threshold": adv_tox_th,
        },
        "reasons": adv_reasons,
        "profile_snapshot": {
            "risk_tolerance": profile.risk_tolerance,
            "max_vol_pct": risk_caps["max_vol"],
            "max_drawdown_pct": profile.max_drawdown_tolerance_pct,
            "target_return_pct": profile.target_annual_return_pct,
            "max_single_pct": profile.max_single_position_pct,
            "time_horizon": profile.time_horizon,
        },
    }

    # ACOPLAMIENTO CARTERA <-> SHIELDORDER (compatibilidad con botón Combo del ticket)
    tightening_factor = round(max(0.70, min(1.15, strictness_mult)), 2)
    needs_action = (rec_qty < req.quantity) or (tightening_factor < 0.95)
    recommended_protection = {
        "needs_adjustment": needs_action,
        "recommended_qty": rec_qty,
        "recommended_preset": "CUSTOM",
        "recommended_mode": adv_mode,
        "recommended_mode_label": mode_labels[adv_mode],
        "tightening_factor": tightening_factor,
        "summary": (
            f"Asesor de Cartera: {rec_qty} acc. @ ${rec_limit_price:.2f} ({adv_tif}) · {mode_labels[adv_mode]} "
            f"(Vel {adv_max_drop}%, ATR {adv_max_atr}x, RSI {adv_min_rsi})."
        ),
    }

    all_sec_keys = sorted(set(list(before_metrics["sector_weights"].keys()) + list(after_metrics["sector_weights"].keys())))
    sector_comparison = [
        {
            "sector": sec,
            "before_pct": before_metrics["sector_weights"].get(sec, 0.0),
            "after_pct": after_metrics["sector_weights"].get(sec, 0.0),
            "delta_pct": round(after_metrics["sector_weights"].get(sec, 0.0) - before_metrics["sector_weights"].get(sec, 0.0), 2),
            "is_target_sector": sec == target_sector,
        }
        for sec in all_sec_keys
    ]
    sector_comparison.sort(key=lambda x: x["after_pct"], reverse=True)

    # 6. Bandas Dinámicas Proyectadas (12M) para los 4 subapartados de Impacto en Cartera
    # Incorpora sensibilidad real al descuento/prima del Limit Price y al nivel de protección ShieldOrder
    mkt_px = float(req.current_market_price) if (req.current_market_price and req.current_market_price > 0) else req.limit_price
    if req.side == "BUY":
        entry_discount_pct = max(-8.0, min(15.0, ((mkt_px - req.limit_price) / max(1e-6, mkt_px)) * 100.0))
    else:
        entry_discount_pct = max(-8.0, min(15.0, ((req.limit_price - mkt_px) / max(1e-6, mkt_px)) * 100.0))

    shield_idx = max(0.0, min(1.0, float(req.shield_protection_index)))
    pos_share = max(0.02, after_sym_weight / 100.0)

    # Efecto cuantitativo del precio de entrada + protección anti-caída sobre la posición añadida
    # - Mejor descuento de entrada y mayor protección mejoran la rentabilidad esperada y reducen la cola de volatilidad/beta
    entry_ret_boost = round((entry_discount_pct * 0.35 + shield_idx * 1.45) * pos_share, 2)
    tail_vol_relief = round((shield_idx * 3.8 + max(0.0, entry_discount_pct) * 0.14) * pos_share, 2)
    tail_beta_relief = round((shield_idx * 0.16 + max(0.0, entry_discount_pct) * 0.008) * pos_share, 3)

    adj_after_ret = round(after_metrics["expected_return_pct"] + entry_ret_boost, 2)
    adj_after_vol = round(max(2.0, after_metrics["volatility_pct"] - tail_vol_relief), 2)
    adj_after_beta = round(max(0.10, after_metrics["beta"] - tail_beta_relief), 2)

    horizons = ["Hoy", "3M", "6M", "9M", "12M"]
    t_steps = [0.0, 0.25, 0.5, 0.75, 1.0]
    band_relax = 1.28 - 0.56 * shield_idx  # Protección más estricta estrecha las bandas de incertidumbre

    # A) Peso del activo (% NAV)
    w_base = [round(before_sym_weight, 2)] * 5
    w_proj, w_lo, w_hi = [], [], []
    drift_w = (target_meta["exp_ret"] - after_metrics["expected_return_pct"]) / 100.0
    for t in t_steps:
        mid = after_sym_weight * (1.0 + drift_w * t * 0.55)
        spread = max(0.35, after_sym_weight * (target_meta["vol"] / 100.0) * math.sqrt(max(0.04, t)) * 0.38 * band_relax)
        w_proj.append(round(mid, 2))
        w_lo.append(round(max(0.0, mid - spread), 2))
        w_hi.append(round(min(100.0, mid + spread), 2))

    # B) Rentabilidad Esperada (% anualizada acumulada / trayectoria)
    r_base, r_proj, r_lo, r_hi = [], [], [], []
    for t in t_steps:
        rb = before_metrics["expected_return_pct"] * (0.35 + 0.65 * t)
        rp_val = adj_after_ret * (0.35 + 0.65 * t)
        # Banda asimétrica: la cola bajista se estrecha cuando ShieldOrder protege más
        up_sp = max(0.4, adj_after_vol * 0.28 * math.sqrt(max(0.05, t)))
        dn_sp = max(0.4, adj_after_vol * 0.34 * math.sqrt(max(0.05, t)) * band_relax)
        r_base.append(round(rb, 2))
        r_proj.append(round(rp_val, 2))
        r_lo.append(round(rp_val - dn_sp, 2))
        r_hi.append(round(rp_val + up_sp, 2))

    # C) Beta frente al Mercado
    b_base = [round(before_metrics["beta"], 2)] * 5
    b_proj, b_lo, b_hi = [], [], []
    for t in t_steps:
        mid = before_metrics["beta"] + (adj_after_beta - before_metrics["beta"]) * (0.55 + 0.45 * t)
        sp = max(0.03, (0.05 + 0.14 * pos_share) * math.sqrt(max(0.08, t)) * band_relax)
        b_proj.append(round(mid, 2))
        b_lo.append(round(max(0.1, mid - sp * 0.85), 2))
        b_hi.append(round(mid + sp, 2))

    # D) Volatilidad Esperada (% anual)
    v_base = [round(before_metrics["volatility_pct"], 2)] * 5
    v_proj, v_lo, v_hi = [], [], []
    for t in t_steps:
        mid = before_metrics["volatility_pct"] + (adj_after_vol - before_metrics["volatility_pct"]) * (0.55 + 0.45 * t)
        sp_dn = max(0.4, adj_after_vol * 0.11 * math.sqrt(max(0.08, t)))
        sp_up = max(0.5, adj_after_vol * 0.16 * math.sqrt(max(0.08, t)) * band_relax)
        v_proj.append(round(mid, 2))
        v_lo.append(round(max(1.0, mid - sp_dn), 2))
        v_hi.append(round(mid + sp_up, 2))

    dynamic_bands = {
        "horizons": horizons,
        "entry_discount_pct": round(entry_discount_pct, 2),
        "shield_protection_index": round(shield_idx, 2),
        "adjusted_after": {
            "expected_return_pct": adj_after_ret,
            "volatility_pct": adj_after_vol,
            "beta": adj_after_beta,
        },
        "weight": {
            "title": f"Peso de {target_sym} en Cartera",
            "unit": "%",
            "threshold": round(profile.max_single_position_pct, 1),
            "threshold_label": f"Límite {profile.max_single_position_pct:.0f}%",
            "threshold_dir": "max",
            "baseline": w_base,
            "projected": w_proj,
            "band_low": w_lo,
            "band_high": w_hi,
        },
        "expected_return": {
            "title": "Rentabilidad Esperada (12M)",
            "unit": "%",
            "threshold": round(profile.target_annual_return_pct, 1),
            "threshold_label": f"Meta {profile.target_annual_return_pct:.1f}%",
            "threshold_dir": "min",
            "baseline": r_base,
            "projected": r_proj,
            "band_low": r_lo,
            "band_high": r_hi,
        },
        "beta": {
            "title": "Beta frente al Mercado",
            "unit": "",
            "threshold": round(risk_caps["max_beta"], 2),
            "threshold_label": f"Máx. {risk_caps['max_beta']:.2f}",
            "threshold_dir": "max",
            "baseline": b_base,
            "projected": b_proj,
            "band_low": b_lo,
            "band_high": b_hi,
        },
        "volatility": {
            "title": "Volatilidad Esperada (Anual)",
            "unit": "%",
            "threshold": round(risk_caps["max_vol"], 1),
            "threshold_label": f"Máx. {risk_caps['max_vol']:.1f}%",
            "threshold_dir": "max",
            "baseline": v_base,
            "projected": v_proj,
            "band_low": v_lo,
            "band_high": v_hi,
        },
    }

    return {
        "symbol": target_sym,
        "asset_sector": target_sector,
        "asset_beta": target_meta["beta"],
        "asset_vol": target_meta["vol"],
        "asset_exp_ret": target_meta["exp_ret"],
        "asset_calibration_source": target_meta.get("data_calibrated", "Referencia"),
        "side": req.side,
        "quantity": req.quantity,
        "limit_price": req.limit_price,
        "order_value_usd": order_value,
        "before": before_metrics,
        "after": after_metrics,
        "deltas": {
            "symbol_weight_before_pct": before_sym_weight,
            "symbol_weight_after_pct": after_sym_weight,
            "symbol_weight_delta_pct": round(after_sym_weight - before_sym_weight, 2),
            "sector_weight_before_pct": before_sec_weight,
            "sector_weight_after_pct": after_sec_weight,
            "sector_weight_delta_pct": round(after_sec_weight - before_sec_weight, 2),
            "expected_return_delta_pct": delta_ret,
            "volatility_delta_pct": delta_vol,
            "beta_delta": delta_beta,
            "sharpe_delta": delta_sharpe,
            "var_95_delta_usd": round(after_metrics["var_95_monthly_usd"] - before_metrics["var_95_monthly_usd"], 2),
        },
        "sector_comparison": sector_comparison,
        "fit_score": fit_score,
        "fit_label": fit_label,
        "fit_tone": fit_tone,
        "warnings": warnings,
        "positives": positives,
        "suggested_optimal_qty": suggested_qty,
        "sizing_advice": sizing_advice,
        "recommended_protection": recommended_protection,
        "order_advisor": order_advisor,
        "dynamic_bands": dynamic_bands,
        "profile_used": profile.model_dump(),
    }
