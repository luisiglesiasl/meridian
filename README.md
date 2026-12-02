<p align="center">
  <img src="docs/assets/hero-banner.svg" alt="Meridian v5.1 — Tail-Precision Smart Limit Engine" width="100%" />
</p>

<p align="center">
  <a href="https://github.com/luisiglesiasl/meridian/actions/workflows/ci.yml">
    <img src="https://github.com/luisiglesiasl/meridian/actions/workflows/ci.yml/badge.svg" alt="Meridian CI" />
  </a>
  <a href="https://meridian-portal-8x1n.onrender.com">
    <img src="https://img.shields.io/badge/Live%20Portal-Render%20Cloud-059669?style=flat&logo=render&logoColor=white" alt="Live Portal" />
  </a>
  <a href="https://luisiglesiasl.github.io/meridian/">
    <img src="https://img.shields.io/badge/Interactive%20Showcase-GitHub%20Pages-1d4ed8?style=flat&logo=github&logoColor=white" alt="Interactive Showcase" />
  </a>
  <a href="https://meridian-portal-8x1n.onrender.com/docs">
    <img src="https://img.shields.io/badge/OMS%20API-OpenAPI%20Swagger-0f172a?style=flat&logo=fastapi&logoColor=white" alt="Swagger Docs" />
  </a>
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat&logo=python&logoColor=white" alt="Python 3.12" />
  <img src="https://img.shields.io/badge/Alpaca%20SIP-45%2C376%20Causal%20Orders-047857?style=flat" alt="Alpaca SIP Study" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-slate?style=flat" alt="MIT License" />
  </a>
</p>

<p align="center">
  <strong><a href="https://meridian-portal-8x1n.onrender.com">Launch Live Trading Portal</a></strong> &nbsp;&middot;&nbsp;
  <strong><a href="https://luisiglesiasl.github.io/meridian/">Interactive 3-Zone Simulator (Instant Load)</a></strong> &nbsp;&middot;&nbsp;
  <strong><a href="https://meridian-portal-8x1n.onrender.com/docs">B2B OMS Swagger API</a></strong> &nbsp;&middot;&nbsp;
  <strong><a href="docs/QUANTITATIVE_METHODOLOGY.md">Quantitative Methodology</a></strong>
</p>

---

## Executive Summary

**Meridian** is a deterministic (**`0.10 ms` mean · `0.17 ms` p99**) B2B pre-trade adverse-selection engine built to embed inside retail brokerage Order Management Systems (OMS).

Traditional resting limit orders are **price-aware but context-blind**: when institutional selling, leaked earnings, or macro shocks gap through a stock (`ASML -16%`, `NVDA DeepSeek -17%`, `INTC -26%`), retail limit orders fill blindly into toxic flow—triggering double-digit losses, margin liquidations, and account churn. Conversely, naive cancel-only shields miss healthy mean-reversion dips and cannibalize brokerage commissions.

Validated **100% causally (zero look-ahead bias)** across **45,376 real US equity limit orders (Alpaca Consolidated SIP, 2021–2026)**, Meridian v5.1 resolves both sides of the equation:

| Dimension | Verified Outcome | Business & Engineering Proof |
| :--- | :--- | :--- |
| **Broker Volume Preservation** | **`99.64%`** global volume retained | `92% Healthy × 100% + 8% Toxic × 95.5%` (`-0.36%` static drag) |
| **Severe-Tail Alpha (`Tox ≥ 85`)** | **`+1.17%`** 20-day excess return | `t = +4.31` (`p < 0.0001`), flips `-0.50%` blind fill to `+0.66%` |
| **Tail-Risk Reduction (CVaR 5%)** | **`+7.1 pp`** worst-case drawdown cut | Reduces severe 5% tail drawdown from `-28.89%` to `-21.82%` |
| **Broker P&L Unit Economics** | **`+$2.62M+ / yr`** net uplift | 250K-account broker model (LTV retention + margin relief + Pro ARR) |
| **Pre-Trade Sidecar Latency** | **`0.10 ms` mean · `0.17 ms` p99** | `9,627` evals/sec single-thread · Docker VPC sidecar · zero LLM in path |
| **Regulatory Auditability** | **MiFID II Art. 27 · SHA-256** | Deterministic `MRD-AUD-` cryptographic receipt emitted on every order decision |

### Meridian v7.0 · Full 6-Order-Type Smart Execution Suite & Order-Specific Microstructure

Beyond Limit Orders, Meridian v7.0 evaluates **order-type-specific causal microstructure metrics** (`<1 ms`, zero look-ahead) across **all 6 resting/conditional retail order types** — backed by a 2-year, 20-equity strictly forward-causal empirical benchmark (**2,394 triggered orders, `+$110,819` net signed lift, `99.0%` average broker volume preserved**):

| Smart Order Type | Specialized Microstructure Metrics | 3-Zone Causal Engine | 2-Year Empirical Proof (20 US Equities) |
| :--- | :--- | :--- | :--- |
| **Smart Limit** (`SMART_LIMIT`) | Drop Velocity, RVOL, ATR Spike, RSI, Index Divergence, Opening Gap | Z1 Direct Fill · Z2 Causal Trailing Floor · Z3 Metric Tranches (30/35/35) | `68.9%` toxic entry win rate (`96.6%` vol) · `ASML Oct '24` (`+3.34%`) · `NVDA DeepSeek` (`+3.23%`) |
| **Smart Stop-Loss** (`SMART_STOP_LOSS`) | **Defense Wick Absorption**, **Breakdown RVOL**, **Close Reclaim (CLV)**, **Amihud Illiquidity Vacuum** | Z1 Genuine Breakdown Exit · Z2 Anti-Stop-Hunt Confirmation Shield + Hard Floor · Z3 50/50 De-Risk | **`+0.48%` all-order alpha (`t = +2.22`)**, `+$16,945` net lift · `TSLA Oct '24` (`+63.98%`) |
| **Smart Stop-Limit** (`SMART_STOP_LIMIT`) | **Gap-Past-Limit Severity**, **Shock RVOL**, **Volatility Regime (ATR5/20)**, **Rebound Trail** | Z1 Orderly Band · Z2 2-Bar Causal Adaptive Collar · Z3 40/60 Staged Gap Recovery | **`+4.44%` intervened alpha (`75%` win)**, `99.1%` fill rate vs `97.1%` blind · `SMCI Oct '24` (`+31.16%`) |
| **Smart Take-Profit** (`SMART_TAKE_PROFIT`) | **Breakout RVOL**, **Close Location Value (CLV)**, **Kaufman Trend Purity (ER)**, **Climax Rejection Wick** | Z1 Exhausted Profit Lock · Z2 Profit-Floor Ratchet (100% Hard Floor) · Z3 40/30/30 Scale-Out | **`+0.32%` all-order alpha (`t = +3.58`, `80.9%` win)**, `+$11,991` lift · `NVDA May '24` (`+7.96%`) |
| **Smart Trailing Stop** (`SMART_TRAILING_STOP`) | **Volatility Regime (ATR5/ATR20)**, **Kaufman ER**, **Wick-Absorption Cushion**, **Toxic Compression** | Z1 Calibrated Trail · Z2 Noise-Wick Cushion · Z3 Toxic Breakdown Compression (`0.58x`) | **`+0.97%` all-order alpha (`t = +6.75`, `81.1%` win)**, `+$54,212` lift · `META Jan '25` (`+2.68%`) |
| **Smart Bracket (OCO)** (`SMART_BRACKET`) | **Coordinated 3-Leg Entry + Anti-Stop-Hunt Stop + Momentum-Ride TP** (`Planned R:R` → `Realized R-Multiple`) | Leg 1 Smart Entry → Leg 2 Anti-Stop-Hunt OCO Stop → Leg 3 Profit-Ratchet OCO Target | **`+0.63%` all-order alpha (`t = +2.87`)**, `+$25,423` lift (`100%` vol) · `TSLA Oct '24` (`+5.81R`, `+16.61%`) |

**Additional v7.0 Production Capabilities:**
- **Macro Catalyst & Extended-Hours (`Outside RTH`) Liquidity Guard**: deterministic `<0.1 ms` calendar (`FOMC`, `CPI`, `NFP`, `Quad Witching`) + Pre/After-Hours thin-book spread & stop-hunt calibration (`GET /api/v1/market/catalysts`).
- **Live Mark-to-Market Portfolio Price Sync**: 1-click parallel live quote sync across all holdings in Portfolio Overview persisted to SQLite (`POST /api/v1/portfolio/sync-prices`).
- **6-Order-Type Live Lab Empirical Suite**: interactive multi-order benchmark (`POST /api/v1/benchmark/run-suite`, `GET /api/v1/benchmark/suite-latest`) persisted in SQLite.

---

## Step-by-Step Execution Architecture

<p align="center">
  <img src="docs/assets/architecture-3zone.svg" alt="Meridian Tail-Precision 3-Zone Architecture" width="100%" />
</p>

```mermaid
flowchart LR
    A["1. Retail Smart Limit Order<br/>(Held Synthetically in OMS)"] --> B["2. Touch Event → &lt;1ms Sidecar<br/>7 Microstructure Signals + 2σ Regime"]
    B -->|"Tox &lt; 75 (~92%)"| C["Zone 1 · Healthy Flow<br/>100% Immediate Exchange Fill"]
    B -->|"75 ≤ Tox &lt; 82 (~3%)"| D["Zone 2 · Moderate Stress<br/>Causal Trailing Floor (+1.8%, +3% Cap)"]
    B -->|"Tox ≥ 82 or Gap ≥ 6% (~5%)"| E["Zone 3 · Structural Crash<br/>Metric-Gated Tranches (30 / 35 / 35)"]
    C --> F["4. Execution + SHA-256 Receipt<br/>99.64% Global Volume Preserved"]
    D --> F
    E --> F
```

> Deep-dive walkthrough with real market examples: **[docs/STEP_BY_STEP_WALKTHROUGH.md](docs/STEP_BY_STEP_WALKTHROUGH.md)**

---

## Live Product Showcase

*(Note: The live Render instance uses the free tier and may take ~30s to cold-start on first visit. For an instant interactive preview, use the **[GitHub Pages 3-Zone Showcase](https://luisiglesiasl.github.io/meridian/)**.)*

<table>
  <tr>
    <td width="50%">
      <a href="https://meridian-portal-8x1n.onrender.com/?case=nvda_deepseek">
        <img src="docs/assets/screen-trade-nvda-crash.png" alt="NVDA DeepSeek Crash Replay" />
      </a>
      <p align="center"><strong>1. Trade Portal &amp; NVDA DeepSeek (-17%) Replay</strong><br/><sub>Zone 3 Metric Tranches (30/35/35) vs. Blind Limit (+3.23% lift · 100% volume)</sub></p>
    </td>
    <td width="50%">
      <a href="https://meridian-portal-8x1n.onrender.com/?case=nvda_deepseek&view=pretrade">
        <img src="docs/assets/screen-pretrade-portfolio.png" alt="Pre-Trade Portfolio Impact Modal" />
      </a>
      <p align="center"><strong>2. Pre-Trade Portfolio Impact Overlay</strong><br/><sub>12M dynamic threshold bands for Weight, Expected Return, Beta &amp; Volatility</sub></p>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <a href="https://meridian-portal-8x1n.onrender.com/?view=executive">
        <img src="docs/assets/screen-b2b-executive.png" alt="B2B Executive ROI Console" />
      </a>
      <p align="center"><strong>3. B2B Executive ROI Console &amp; MiFID II Ledger</strong><br/><sub>Interactive CFO/CPO P&amp;L model + immutable SHA-256 audit receipts</sub></p>
    </td>
    <td width="50%">
      <a href="https://meridian-portal-8x1n.onrender.com/?view=livelab">
        <img src="docs/assets/screen-live-lab-alpaca.png" alt="Live Lab Alpaca Paper Forward Test" />
      </a>
      <p align="center"><strong>4. Live Lab · Automated Alpaca Paper Forward Test</strong><br/><sub>Daily out-of-sample A/B baskets, live Bid/Ask spreads, real 30/35/35 child orders</sub></p>
    </td>
  </tr>
</table>

---

## Empirical Validation (45,376 Real Alpaca SIP Orders)

<p align="center">
  <img src="docs/assets/threshold-inflection-chart.svg" alt="Alpaca SIP 45,376-Order Threshold Sensitivity Curve" width="100%" />
</p>

### Key Quantitative Finding: Why Naive Shields Destroy Value
Sweeping the intervention threshold across **39,256 daily orders** (36 US equities, 2021–2026) and **6,120 intraday 1H orders** revealed a sharp empirical inflection point:
- **Too aggressive (`Tox ≥ 60`, 17.7% of touches):** Liquid US stocks revert upward on normal pullbacks (`+2.31%` 20d return). Binary cancellation suffers `-2.31%` (`t = -10.21`) in opportunity cost.
- **Tail-Precision (`Tox ≥ 75–85`, top ~8% tail):** Standard limit returns collapse to **`-0.50%`** (`CVaR 5% = -28.89%`). Adaptive re-entry flips returns positive (`+0.66%`, **`+1.17%` alpha**, **`t = +4.31`**) while preserving **93.9%–97.1%** of event fills.

### Real Historical Crash Replays (`ADAPTIVE_AUTO` · Zero Look-Ahead)

| Real Market Event | Triggered Zone | Blind Limit PnL | Meridian v5.1 PnL | Client Lift | Broker Volume |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **AAPL** (Healthy Dip Control) | `ZONE_1_SAFE` | `+11.76%` | `+11.76%` | `0.00%` (zero drag) | `100.0%` |
| **ASML** (Oct 2024 · Leaked Bookings) | `ZONE_2_TRAILING_FLOOR` | `-11.97%` | **`-8.63%`** | **`+3.34%`** | `100.0%` |
| **NVDA** (Jan 2025 · DeepSeek -17%) | `ZONE_3_METRIC_TRANCHES` | `-5.83%` | **`-2.60%`** | **`+3.23%`** | `100.0%` |
| **INTC** (Aug 2024 · Earnings -26%) | `ZONE_3_METRIC_TRANCHES` | `+8.98%` | **`+17.90%`** | **`+8.92%`** | `100.0%` |
| **SMCI** (Oct 2024 · Auditor Exit) | `ZONE_3_METRIC_TRANCHES` | `+5.14%` | **`+6.26%`** | **`+1.12%`** | `100.0%` |

> Full statistical methodology and reproduction guide: **[docs/QUANTITATIVE_METHODOLOGY.md](docs/QUANTITATIVE_METHODOLOGY.md)**

---

## Broker Unit Economics: Solving Volume Cannibalization

<p align="center">
  <img src="docs/assets/broker-volume-economics.svg" alt="Broker Unit Economics — 99.64% Volume Preserved" width="100%" />
</p>

Because **92%** of limit touches execute untouched in Zone 1 and **95.5%** of the 8% toxic tail re-enters adaptively in Zones 2–3, static brokerage volume retention reaches **`99.64%`** (`-0.36%` static drag)—overwhelmed **5x–10x** by lower retail churn, reduced margin bad-debt, and white-label Premium subscription ARR (`+$2.62M+/yr` for a 250K-account brokerage).

---

## Performance Benchmark & Engineering Rigor

Measured locally via `python backend/benchmark_latency.py` across **5,000 consecutive full pre-trade evaluations** (7 microstructure signals + 3-Zone router + SHA-256 MiFID II receipt, single-thread Python 3.12):

```text
=== Meridian v5.1 Pre-Trade Sidecar Latency Benchmark (Single Core Python) ===
Iterations : 5,000
Mean       : 0.1031 ms
p50        : 0.0992 ms
p95        : 0.1389 ms
p99        : 0.1735 ms
Throughput : 9,627 evaluations/sec (single thread)
```

> B2B VPC sidecar deployment & OpenAPI contracts: **[docs/B2B_OMS_INTEGRATION.md](docs/B2B_OMS_INTEGRATION.md)**

---

## Quickstart

### 1. Run Locally (Python 3.12+)
```bash
git clone https://github.com/luisiglesiasl/meridian.git
cd meridian
pip install -r requirements.txt
cd backend && uvicorn main:app --host 127.0.0.1 --port 8000
# Open http://127.0.0.1:8000 (Portal) or http://127.0.0.1:8000/docs (OMS Swagger)
```

### 2. Run as Isolated B2B VPC Sidecar (Docker)
```bash
docker compose up --build -d
```

### 3. Run Automated Tests & Latency Benchmark
```bash
pip install pytest
pytest -v tests/test_engine_v5.py
python backend/benchmark_latency.py
```

### 4. Run Headless Daily Forward Test (Alpaca Paper Trading)
```bash
export ALPACA_API_KEY="PK..."
export ALPACA_API_SECRET="..."
cd backend
python forward_tester.py --seed --poll --export-csv live_track_record.csv
```

---

## Repository Structure

```text
meridian/
├── backend/
│   ├── engine.py                # Core v5.1 Tail-Precision 3-Zone Engine, Monte Carlo & SHA-256 receipts
│   ├── main.py                  # FastAPI B2B OMS API, ROI Simulator, Live Lab & Forward-Test endpoints
│   ├── alpaca_bridge.py         # Real Alpaca Paper Trading bridge, 30/35/35 child orders & Earnings Guard
│   ├── forward_tester.py        # Automated daily out-of-sample Forward-Test runner + Autopilot scheduler
│   ├── portfolio_engine.py      # Pre-trade Markowitz VaR, Beta, Concentration & Order Advisor
│   ├── market_data.py           # Live market data + 5 real historical institutional shock datasets
│   ├── ai_copilot.py            # Optional Gemini natural-language rule translator (off critical path)
│   ├── lab_db.py                # SQLite persistence & auditable CSV/JSON export
│   ├── quant_study_causal.py    # 45,376-order zero-look-ahead Alpaca SIP validation engine
│   └── benchmark_latency.py     # Sub-millisecond p50/p95/p99 pre-trade throughput benchmark
├── frontend/
│   ├── index.html               # IBKR-inspired minimalist Client Portal (Trade, Portfolio, B2B ROI, Live Lab)
│   ├── app.js                   # Interactive TradingView Lightweight Charts, SVG dynamic bands & deep links
│   └── styles.css               # Institutional design system (Roboto, SVG icons, zero emojis)
├── docs/
│   ├── index.html               # Interactive GitHub Pages 3-Zone Simulator & Visual Showcase
│   ├── QUANTITATIVE_METHODOLOGY.md
│   ├── B2B_OMS_INTEGRATION.md
│   ├── STEP_BY_STEP_WALKTHROUGH.md
│   └── assets/                  # Custom institutional SVG diagrams, empirical charts & live UI screenshots
├── tests/
│   └── test_engine_v5.py        # Pytest suite (causality, 3-zone routing, tranche splits, SHA-256, API)
├── .github/workflows/ci.yml     # GitHub Actions CI running pytest + latency benchmark on every push
├── Dockerfile                   # Stateless VPC sidecar container
├── docker-compose.yml           # One-command sidecar orchestration
└── render.yaml                  # Render cloud deployment blueprint
```

---

## Author

**Luis Iglesias** — Strategy, Operations, Data Analytics & FinTech Builder (San Francisco, CA / New York, NY)  
Business Consultant in Data Analytics, Lineage & AI for Financial Services (**Management Solutions**) · Ex-**Accenture** Strategy · M.Eng. **IIT** · M.S. Industrial Engineering **UPM** · FE Passed · CFA Level I Candidate.

- **LinkedIn:** [linkedin.com/in/luisiglesias2026](https://www.linkedin.com/in/luisiglesias2026/)
- **Live Portal:** [meridian-b2b-portal.onrender.com](https://meridian-portal-8x1n.onrender.com)
- **Email:** [luisiglesiaslinzoainusa@gmail.com](mailto:luisiglesiaslinzoainusa@gmail.com)
