# B2B OMS Integration & VPC Sidecar Guide

ShieldOrder is engineered as a **stateless, deterministic (`<1 ms`) pre-trade execution sidecar** that runs directly inside a brokerage's private VPC or on-premise Kubernetes cluster. Client order data never leaves the broker's perimeter.

---

## 1. One-Command VPC Deployment (Docker)

```bash
# Build and launch the isolated ShieldOrder sidecar on port 8000
docker compose up --build -d

# Verify health & interactive Swagger OpenAPI spec
curl http://127.0.0.1:8000/api/v1/market/real-cases
# OpenAPI Docs: http://127.0.0.1:8000/docs
```

---

## 2. Core Pre-Trade Evaluation Endpoint

**Endpoint:** `POST /api/v1/b2b/evaluate-order`  
**Protocol:** `smart-oms/v5.0` (Stateless REST/JSON · `<1 ms` deterministic evaluation · zero external LLM calls in the critical path)

### Request Payload (Sent by Broker OMS at Limit Touch)

```json
{
  "broker_order_id": "OMS-2026-994812",
  "symbol": "NVDA",
  "side": "BUY",
  "limit_price": 126.00,
  "quantity": 100,
  "candle_interval_minutes": 5,
  "preset": "AUTO_SIGMA",
  "protection_mode": "ADAPTIVE_AUTO",
  "earnings_window_active": false,
  "bid": 125.92,
  "ask": 126.00,
  "order_book_imbalance": -0.68,
  "recent_candles": [
    {"timestamp": 1737988200, "open": 135.2, "high": 135.5, "low": 134.8, "close": 135.0, "volume": 1200000, "benchmark_close": 520.1}
  ]
}
```

### Response Payload (Returned in `<1 ms` with SHA-256 Compliance Receipt)

```json
{
  "broker_order_id": "OMS-2026-994812",
  "symbol": "NVDA",
  "oms_action": "SMART_TRANCHES",
  "execution_zone": "ZONE_3_METRIC_TRANCHES",
  "broker_volume_preserved_pct": 95.5,
  "toxicity_score": 86.8,
  "threshold": 75.0,
  "metrics": {
    "drop_pct_in_window": 12.5,
    "rvol": 3.84,
    "rsi_14": 24.1,
    "atr_multiple": 3.42,
    "benchmark_divergence_pct": 10.9,
    "opening_gap_pct": 12.5,
    "spread_bps": 6.3,
    "vpin_lite": 0.78
  },
  "compliance_receipt": {
    "receipt_id": "SHD-AUD-A20D2723",
    "timestamp_utc": "2026-12-01T06:48:49Z",
    "regulation_framework": "MiFID II Art. 27 (Best Execution) · FCA Consumer Duty",
    "execution_zone": "ZONE_3_METRIC_TRANCHES",
    "decision": "SMART_TRANCHES",
    "deterministic_sha256": "a20d2723e0af31..."
  }
}
```

---

## 3. OMS Action Routing Contract

| `execution_zone` | `oms_action` | Broker OMS Behavior |
| :--- | :--- | :--- |
| **`ZONE_1_SAFE`** | `ROUTE_TO_EXCHANGE` | Route 100% of the resting limit order directly to the exchange/liquidity venue immediately. |
| **`ZONE_2_TRAILING_FLOOR`** | `TRAILING_FLOOR` | Hold blind fill; arm causal trailing buy-stop (`+1.8%` rebound from tracked low, capped at `1.03 × limit_price`). |
| **`ZONE_3_METRIC_TRANCHES`** | `SMART_TRANCHES` | Hold blind fill; stage 3 child orders (`30% / 35% / 35%`) executed as subsequent bars cool toxicity below thresholds (`<= 1.03 × limit_price`). |

---

## 4. MiFID II / Best-Execution Auditability

Every pre-trade decision generates a canonical JSON payload hashed with `SHA-256` (`deterministic_sha256`), capturing:
- Exact order parameters (`symbol`, `side`, `limit_price`, `quantity`, `protection_mode`)
- Applied `2σ` risk thresholds (`rules`)
- Computed toxicity score, execution zone, and all triggered risk flags

Compliance teams can verify any historical receipt deterministically offline or export the full audit ledger via `GET /api/v1/b2b/audit-log` and `GET /api/v1/forward-test/export-csv`.
