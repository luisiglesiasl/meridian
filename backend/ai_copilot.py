"""
Meridian v6.0 · AI Order Copilot & MiFID II Post-Event Explainer (Google Gemini SDK)
Operates strictly outside the sub-millisecond deterministic execution path:
1. Natural-Language Rule Copilot: translates plain English or Spanish instructions into
   auditable parameters across all 5 Meridian Smart Order types (Smart Limit, Smart Stop-Loss,
   Smart Stop-Limit, Smart Take-Profit, Smart Trailing Stop).
2. Post-Event Audit Explainer: produces concise, institutional client notifications for
   every Smart Order decision.
"""

from __future__ import annotations
import json
import os
import re
from typing import Optional, Dict, Any
from pydantic import BaseModel

try:
    from google import genai
    from google.genai import types
    HAS_GENAI = True
except ImportError:
    HAS_GENAI = False


class CopilotParsedRules(BaseModel):
    order_type: str = "SMART_LIMIT"
    side: Optional[str] = None
    limit_price: Optional[float] = None
    stop_limit_price: Optional[float] = None
    bracket_stop_price: Optional[float] = None
    bracket_take_profit_price: Optional[float] = None
    trail_pct: Optional[float] = None
    max_stop_slippage_pct: Optional[float] = None
    protection_mode: str = "ADAPTIVE_AUTO"
    lookback_minutes: int = 60
    max_drop_pct: float = 4.0
    max_rvol: float = 2.5
    min_rsi: float = 28.0
    max_atr_multiple: float = 2.5
    max_benchmark_divergence_pct: float = 3.5
    max_gap_pct: float = 3.5
    toxicity_threshold: float = 75.0
    assistant_summary: str


def _resolve_api_key(provided_key: Optional[str]) -> Optional[str]:
    if provided_key and provided_key.strip():
        return provided_key.strip()
    env_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    return env_key.strip() if env_key else None


def parse_natural_language_order(
    prompt: str,
    default_limit_price: float = 90.0,
    api_key: Optional[str] = None,
) -> Dict[str, Any]:
    key = _resolve_api_key(api_key)
    if HAS_GENAI and key:
        try:
            client = genai.Client(api_key=key)
            sys_instruction = (
                "You are an institutional quantitative execution assistant embedded in Meridian Brokerage. "
                "Convert the user's trading instruction into exact deterministic parameters for Meridian v7.0. "
                "order_type must be one of: 'SMART_LIMIT', 'SMART_STOP_LOSS', 'SMART_STOP_LIMIT', "
                "'SMART_TAKE_PROFIT', 'SMART_TRAILING_STOP', or 'SMART_BRACKET'. "
                "protection_mode can be 'ADAPTIVE_AUTO' (recommended 3-Zone engine), 'SMART_TRANCHES', "
                "'TRAILING_FLOOR', 'INVALIDATE', 'REQUIRE_CONFIRMATION', 'CONFIRMATION_SHIELD', "
                "'STAGED_EXIT', 'ADAPTIVE_COLLAR', 'STAGED_RECOVERY', 'PROFIT_RATCHET', 'SCALED_EXIT', "
                "'WICK_FILTER', or 'TOXIC_TIGHTEN'. "
                "Write a concise, institutional English assistant_summary without emojis."
            )
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=f"Suggested reference price: {default_limit_price}. User instruction: {prompt}",
                config=types.GenerateContentConfig(
                    system_instruction=sys_instruction,
                    response_mime_type="application/json",
                    response_schema=CopilotParsedRules,
                    temperature=0.1,
                ),
            )
            parsed = json.loads(response.text)
            if not parsed.get("limit_price"):
                parsed["limit_price"] = default_limit_price
            parsed["engine_used"] = "Google Gemini (gemini-2.5-flash)"
            return parsed
        except Exception as exc:
            fallback = _heuristic_parse(prompt, default_limit_price)
            fallback["engine_used"] = f"Local Semantic Parser (Gemini API notice: {str(exc)[:80]})"
            return fallback

    res = _heuristic_parse(prompt, default_limit_price)
    res["engine_used"] = "Meridian Deterministic Parser (Connect Gemini API Key to enable Gemini 2.5 Flash)"
    return res


def _heuristic_parse(prompt: str, default_limit_price: float) -> Dict[str, Any]:
    text = prompt.lower()

    # Detect order type (EN + ES)
    if any(w in text for w in ["bracket", "oco", "one cancels", "entry and stop", "stop and target"]):
        order_type = "SMART_BRACKET"
        side = "SELL" if any(w in text for w in ["short", "sell entry", "vender"]) else "BUY"
    elif any(w in text for w in ["trailing", "trail ", "rastro", "dinamic stop", "stop dinámico"]):
        order_type = "SMART_TRAILING_STOP"
        side = "BUY" if any(w in text for w in ["short", "cover", "buy"]) else "SELL"
    elif any(w in text for w in ["stop-limit", "stop limit", "gap recovery", "collar"]):
        order_type = "SMART_STOP_LIMIT"
        side = "BUY" if any(w in text for w in ["short", "cover", "buy stop"]) else "SELL"
    elif any(w in text for w in ["stop-loss", "stop loss", "stop ", "whipsaw", "stop-hunt", "stop hunt", "protect position"]):
        order_type = "SMART_STOP_LOSS"
        side = "BUY" if any(w in text for w in ["short", "cover", "buy stop"]) else "SELL"
    elif any(w in text for w in ["take-profit", "take profit", "profit target", "ratchet", "breakout", "scale out", "beneficio"]):
        order_type = "SMART_TAKE_PROFIT"
        side = "BUY" if any(w in text for w in ["short", "cover"]) else "SELL"
    else:
        order_type = "SMART_LIMIT"
        side = "SELL" if any(w in text for w in ["sell", "vender", "vende"]) else "BUY"

    price_match = re.search(r"(?:at|@|price|limit|stop|target|a|en|precio|l[ií]mite)\s*\$?\s*(\d+(?:[.,]\d+)?)", text)
    limit_price = float(price_match.group(1).replace(",", ".")) if price_match else default_limit_price

    pct_match = re.search(r"(\d+(?:[.,]\d+)?)\s*%", text)
    pct_val = float(pct_match.group(1).replace(",", ".")) if pct_match else None

    max_drop_pct = pct_val if (pct_val and order_type == "SMART_LIMIT") else 4.0
    trail_pct = max(0.8, min(15.0, pct_val)) if (pct_val and order_type == "SMART_TRAILING_STOP") else 4.0
    max_stop_slip = max(0.5, min(8.0, pct_val)) if (pct_val and order_type in ("SMART_STOP_LOSS", "SMART_STOP_LIMIT")) else 2.0

    lookback = 60
    min_match = re.search(r"(\d+)\s*min", text)
    hr_match = re.search(r"(\d+)\s*(?:hr|hour|hora)", text)
    if min_match:
        lookback = max(5, min(1440, int(min_match.group(1))))
    elif hr_match:
        lookback = max(15, min(1440, int(hr_match.group(1)) * 60))

    if order_type == "SMART_STOP_LOSS":
        if any(w in text for w in ["staged", "50/50", "half", "mitad"]):
            mode = "STAGED_EXIT"
            mode_desc = "50/50 Staged Defensive Exit"
        elif any(w in text for w in ["confirm", "shield", "whipsaw", "wick"]):
            mode = "CONFIRMATION_SHIELD"
            mode_desc = "Causal Confirmation Shield with Hard Safety Floor"
        else:
            mode = "ADAPTIVE_AUTO"
            mode_desc = "3-Zone Anti-Stop-Hunt Adaptive Router"
    elif order_type == "SMART_STOP_LIMIT":
        if any(w in text for w in ["collar", "spread"]):
            mode = "ADAPTIVE_COLLAR"
            mode_desc = "Adaptive Spread Collar"
        elif any(w in text for w in ["stage", "40/60", "recover"]):
            mode = "STAGED_RECOVERY"
            mode_desc = "40/60 Staged Liquidity Recovery"
        else:
            mode = "ADAPTIVE_AUTO"
            mode_desc = "3-Zone Gap-Through Liquidity Recovery"
    elif order_type == "SMART_TAKE_PROFIT":
        if any(w in text for w in ["scale", "40/30", "tranche", "tramo"]):
            mode = "SCALED_EXIT"
            mode_desc = "40/30/30 Scaled Breakout Exit"
        elif any(w in text for w in ["ratchet", "floor", "trail"]):
            mode = "PROFIT_RATCHET"
            mode_desc = "Profit-Floor Trailing Ratchet"
        else:
            mode = "ADAPTIVE_AUTO"
            mode_desc = "3-Zone Momentum-Ride Take-Profit"
    elif order_type == "SMART_TRAILING_STOP":
        if any(w in text for w in ["tighten", "compress", "crash"]):
            mode = "TOXIC_TIGHTEN"
            mode_desc = "Toxic Breakdown Trail Compression"
        elif any(w in text for w in ["wick", "noise", "cushion"]):
            mode = "WICK_FILTER"
            mode_desc = "Wick-Absorption Noise Cushion"
        else:
            mode = "ADAPTIVE_AUTO"
            mode_desc = "3-Zone Volatility-Adaptive Trailing Stop"
    else:
        if any(w in text for w in ["tranche", "tramo", "scale", "dca", "split", "divid"]):
            mode = "SMART_TRANCHES"
            mode_desc = "Metric-Gated Tranches (30/35/35)"
        elif any(w in text for w in ["floor", "suelo", "trailing"]):
            mode = "TRAILING_FLOOR"
            mode_desc = "Causal Trailing Floor Flex (+1.8%)"
        elif any(w in text for w in ["push", "mobile", "confirm", "avisa", "móvil"]):
            mode = "REQUIRE_CONFIRMATION"
            mode_desc = "Pause & Mobile Confirmation"
        elif any(w in text for w in ["cancel", "invalidat", "block", "cancela", "bloquea"]):
            mode = "INVALIDATE"
            mode_desc = "Invalidate Order on Toxic Flow"
        else:
            mode = "ADAPTIVE_AUTO"
            mode_desc = "3-Zone Adaptive Tail-Precision Router"

    strict = any(w in text for w in ["strict", "conservative", "tight", "estricto", "conservador"])
    max_rvol = 2.0 if strict else 2.5
    min_rsi = 32.0 if strict else 28.0
    threshold = 65.0 if strict else 75.0

    return {
        "order_type": order_type,
        "side": side,
        "limit_price": limit_price,
        "stop_limit_price": round(limit_price * (0.985 if side == "SELL" else 1.015), 2) if order_type == "SMART_STOP_LIMIT" else None,
        "bracket_stop_price": round(limit_price * (0.96 if side == "BUY" else 1.04), 2) if order_type == "SMART_BRACKET" else None,
        "bracket_take_profit_price": round(limit_price * (1.10 if side == "BUY" else 0.90), 2) if order_type == "SMART_BRACKET" else None,
        "trail_pct": trail_pct if order_type == "SMART_TRAILING_STOP" else None,
        "max_stop_slippage_pct": max_stop_slip,
        "protection_mode": mode,
        "lookback_minutes": lookback,
        "max_drop_pct": max_drop_pct,
        "max_rvol": max_rvol,
        "min_rsi": min_rsi,
        "max_atr_multiple": 2.5,
        "max_benchmark_divergence_pct": round(max(2.0, max_drop_pct * 0.8), 1),
        "max_gap_pct": round(max(2.0, max_drop_pct * 0.85), 1),
        "toxicity_threshold": threshold,
        "assistant_summary": (
            f"Configured {order_type.replace('_', ' ')} ({side}) @ ${limit_price:.2f} using {mode_desc}."
        ),
    }


def generate_audit_explanation(
    symbol: str,
    sim_result: Dict[str, Any],
    api_key: Optional[str] = None,
) -> Dict[str, str]:
    if not sim_result.get("touched"):
        return {
            "headline": "Order Actively Monitoring",
            "body": sim_result.get("message", "Price has not reached the configured trigger level yet."),
            "generated_by": "Meridian Deterministic Engine",
        }

    smart = sim_result["smart_order"]
    std = sim_result["standard_order"]
    m = sim_result["metrics_at_touch"]
    status = smart["status"]
    otype = sim_result.get("order_type", "SMART_LIMIT")
    otype_pretty = otype.replace("_", " ").title()

    key = _resolve_api_key(api_key)
    if HAS_GENAI and key:
        try:
            client = genai.Client(api_key=key)
            prompt = (
                f"Write a concise, institutional English client notification (max 3 sentences, zero emojis) "
                f"for a Meridian {otype_pretty} order on {symbol}. "
                f"Decision: {status} ({smart['status_label']}). "
                f"Standard fill: ${std['fill_price']}; Meridian outcome: {smart.get('fill_price') or smart.get('retained_mark_price')}. "
                f"Metrics at trigger: move {m['drop_pct_in_window']}%, RVOL {m['rvol']}x, "
                f"RSI {m['rsi_14']}, Toxicity {m['total_toxicity_score']}/100. "
                f"Capital saved / alpha lift: ${smart['capital_saved_usd']} ({smart['value_added_pct']:+.2f}%)."
            )
            resp = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.2),
            )
            return {
                "headline": f"{otype_pretty} · {smart['status_label']}",
                "body": resp.text.strip(),
                "generated_by": "Google Gemini (gemini-2.5-flash)",
            }
        except Exception:
            pass

    # Deterministic institutional audit narrative per order type
    if otype in ("SMART_STOP_LOSS", "STOP_LOSS"):
        tel = sim_result.get("order_telemetry", {})
        if status == "WHIPSAW_AVOIDED":
            body = (
                f"Stop-Hunt Absorbed on {symbol}: price briefly swept ${std['fill_price']:.2f} with "
                f"{tel.get('defense_wick_pct', 0)}% defense wick absorption (Whipsaw Score {tel.get('primary_score', 0)}/100). "
                f"Meridian kept the Hard Safety Floor armed at ${tel.get('hard_safety_floor', 0):.2f} and retained the position "
                f"through the rebound to ${smart.get('retained_mark_price', std['final_price']):.2f} "
                f"(+${smart['capital_saved_usd']:.2f} / {smart['value_added_pct']:+.2f}% vs blind stop-out)."
            )
        elif status in ("EXECUTED_STAGED_STOP", "STAGED_WHIPSAW_SAVED"):
            body = (
                f"Ambiguous volatility touch on {symbol} @ ${std['fill_price']:.2f}: Meridian de-risked 50% immediately "
                f"and placed the remaining 50% under causal confirmation + Hard Safety Floor (${tel.get('hard_safety_floor', 0):.2f}), "
                f"achieving an effective outcome of ${smart['fill_price']:.2f} ({smart['value_added_pct']:+.2f}% vs blind exit)."
            )
        elif status == "EXECUTED_PROTECTIVE_EXIT":
            body = (
                f"Genuine structural breakdown confirmed on {symbol} @ ${std['fill_price']:.2f} "
                f"(RVOL {tel.get('bar_rvol', m['rvol'])}x, Whipsaw Score {tel.get('primary_score', 0)}/100). "
                f"Meridian routed 100% protective exit immediately with zero delay."
            )
        else:
            body = (
                f"Smart Stop-Loss on {symbol} engaged its Hard Safety Floor / Confirmation exit at ${smart['fill_price']:.2f}, "
                f"strictly bounding downside risk under MiFID II Best Execution rules."
            )
    elif otype in ("SMART_STOP_LIMIT", "STOP_LIMIT"):
        tel = sim_result.get("order_telemetry", {})
        if status in ("RESCUED_STAGED_RECOVERY", "RESCUED_ADAPTIVE_COLLAR"):
            body = (
                f"Gap-Through Rescue on {symbol}: market gapped {tel.get('gap_past_limit_pct', 0)}% past your Limit Floor "
                f"(${tel.get('stop_limit_floor', 0):.2f}), leaving a blind Stop-Limit stranded unfilled. "
                f"Meridian executed {smart['status_label']} (avg ${smart['fill_price']:.2f}), "
                f"saving +${smart['capital_saved_usd']:.2f} ({smart['value_added_pct']:+.2f}%) while preserving 100% broker volume."
            )
        else:
            body = (
                f"Orderly Stop-Limit on {symbol} executed cleanly inside the Stop–Limit band at ${std['fill_price']:.2f} with zero drag."
            )
    elif otype in ("SMART_TAKE_PROFIT", "TAKE_PROFIT"):
        tel = sim_result.get("order_telemetry", {})
        if status in ("EXECUTED_PROFIT_RATCHET", "EXECUTED_SCALED_TAKE_PROFIT"):
            body = (
                f"Institutional Breakout detected on {symbol} at target ${std['fill_price']:.2f} "
                f"(Momentum Score {tel.get('primary_score', 0)}/100, RVOL {tel.get('bar_rvol', m['rvol'])}x). "
                f"Meridian locked ${tel.get('hard_profit_floor', std['fill_price']):.2f} as a Hard Profit Floor and captured "
                f"an average exit of ${smart['fill_price']:.2f} (+${smart['capital_saved_usd']:.2f} / {smart['value_added_pct']:+.2f}% extra alpha)."
            )
        else:
            body = (
                f"Target reached on {symbol} @ ${std['fill_price']:.2f} with waning follow-through "
                f"(Momentum Score {tel.get('primary_score', 0)}/100). Meridian locked 100% of gains immediately."
            )
    elif otype in ("SMART_TRAILING_STOP", "TRAILING_STOP"):
        tel = sim_result.get("order_telemetry", {})
        body = (
            f"Meridian Smart Trailing Stop on {symbol} ({smart['execution_zone'].replace('_', ' ')}) exited at ${smart['fill_price']:.2f} "
            f"vs ${std['fill_price']:.2f} for a fixed {tel.get('base_trail_pct', 3.5)}% trail "
            f"({smart['value_added_pct']:+.2f}% / +${smart['capital_saved_usd']:.2f} improvement; "
            f"{tel.get('wick_sweeps_survived', 0)} noise sweep(s) absorbed)."
        )
    elif otype in ("SMART_BRACKET", "BRACKET"):
        tel = sim_result.get("order_telemetry", {})
        body = (
            f"Full 3-Leg Smart Bracket lifecycle on {symbol}: entered @ ${smart.get('entry_price', 0):.2f} and exited @ ${smart['fill_price']:.2f} "
            f"({tel.get('smart_r_multiple', 0):+.2f}R vs {tel.get('blind_r_multiple', 0):+.2f}R for Blind Bracket). "
            f"Absorbed {tel.get('whipsaws_survived', 0)} stop-hunt sweep(s) with Hard Safety Floor ${tel.get('hard_safety_floor', 0):.2f} "
            f"and generated {smart['value_added_pct']:+.2f}% (+${smart['capital_saved_usd']:.2f}) net lifecycle alpha."
        )
    elif status == "EXECUTED_SAFE":
        body = (
            f"Your {symbol} Smart Limit @ ${smart['fill_price']:.2f} executed immediately in Zone 1. "
            f"Meridian verified orderly flow ({m['drop_pct_in_window']}% move, RVOL {m['rvol']}x, "
            f"absorption {int(m.get('absorption_ratio', 0)*100)}%) with low toxicity ({m['total_toxicity_score']}/100)."
        )
    elif status == "EXECUTED_SMART_TRANCHES":
        n_tr = len(smart.get("tranches", []))
        vol_pct = smart.get("broker_volume_preserved_pct", 100.0)
        body = (
            f"Detected structural toxicity ({m['total_toxicity_score']}/100) at ${std['fill_price']:.2f}. "
            f"Meridian bypassed the blind entry and executed {n_tr}/3 metric-gated tranches at an average price of ${smart['fill_price']:.2f} "
            f"({smart['value_added_pct']:+.2f}% vs blind limit, preserving {vol_pct:.0f}% broker volume)."
        )
    elif status == "EXECUTED_TRAILING_FLOOR":
        body = (
            f"Detected toxic sell-off at ${std['fill_price']:.2f} (Toxicity {m['total_toxicity_score']}/100). "
            f"Meridian Trailing Floor tracked the drop causally until confirmed turn, filling at ${smart['fill_price']:.2f} "
            f"({smart['value_added_pct']:+.2f}% better than blind limit, 100% broker volume preserved)."
        )
    elif status == "INVALIDATED_PROTECTED":
        body = (
            f"Liquidity shielded: {symbol} limit @ ${std['fill_price']:.2f} invalidated upon detecting "
            f"{m['drop_pct_in_window']}% velocity shock with RVOL {m['rvol']}x (Toxicity {m['total_toxicity_score']}/100), "
            f"avoiding an estimated ${smart['capital_saved_usd']:.2f} adverse-selection loss."
        )
    elif status == "PAUSED_CONFIRMATION":
        body = (
            f"{symbol} touched ${std['fill_price']:.2f} under anomalous flow ({m['drop_pct_in_window']}%, RVOL {m['rvol']}x, "
            f"Toxicity {m['total_toxicity_score']}/100). Order paused pending explicit client push confirmation."
        )
    else:
        body = (
            f"Order held during severe adverse flow at ${std['fill_price']:.2f} (Toxicity {m['total_toxicity_score']}/100), "
            f"protecting ${smart['capital_saved_usd']:.2f} in client capital."
        )

    return {
        "headline": f"{otype_pretty} · {smart['status_label']}",
        "body": body,
        "generated_by": "Meridian MiFID II Auditable Engine",
    }
