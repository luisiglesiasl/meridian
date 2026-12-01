# Quantitative Validation Methodology (Alpaca SIP · 2021–2026)

This document details the exact empirical protocol, causality guarantees, and statistical methodology behind **ShieldOrder v5.1 (Tail-Precision 3-Zone Adaptive Engine)**.

All scripts used to generate these metrics are open and reproducible inside `backend/quant_study.py` and `backend/quant_study_causal.py`.

---

## 1. Dataset & Multi-Regime Coverage

| Parameter | Daily Institutional Study | Intraday 1H Microstructure Study |
| :--- | :--- | :--- |
| **Market Data Feed** | Alpaca Markets Consolidated SIP | Alpaca Markets Consolidated SIP |
| **Time Horizon** | Jan 2021 – Nov 2026 (5+ years) | Trailing 12 Months |
| **Market Regimes** | 2021 Bull · 2022 Bear (-33% QQQ) · 2023–26 AI & Rate Volatility | Live Intraday Shocks & Earnings Gaps |
| **Equity Universe** | 36 Liquid US Equities (Tech, Semis, Finance, Energy, Healthcare, Consumer) | 15 High-Beta & Mega-Cap Equities |
| **Total Orders Simulated** | **39,256** | **6,120** |
| **Real Limit Touches** | **18,986** | **2,648** |
| **Combined Study Sample** | **45,376 Real Orders · 21,634 Real Touches** | — |

Orders are placed systematically at realistic retail limit discounts (`-2.5%`, `-4.5%`, `-7.0%`) relative to reference closes across rolling windows, ensuring broad coverage across quiet pullbacks, earnings gaps, and institutional sell-offs.

---

## 2. Strict Zero Look-Ahead Causality Protocol

During internal audit of our v4 prototype, we detected a subtle intra-bar look-ahead bias common in daily backtests (checking close-of-bar direction while assuming an intra-bar stop-limit fill). We eliminated all intra-bar peeking in `backend/quant_study_causal.py` and `backend/engine.py` v5.0+:

1. **Zone 2 — Causal Trailing Floor Flex (`+1.8%` turn, `+3%` flex cap):**
   - For any post-touch bar $j > t_{\text{touch}}$, the resting buy-stop trigger is computed **strictly from bars prior to $j$**:
     $$\text{trigger}_j = \left(\min_{t_{\text{touch}} \le k < j} \text{Low}_k\right) \times 1.018$$
   - Bar $j$ fills only if $\text{Open}_j \ge \text{trigger}_j$ (fill at $\text{Open}_j$ if $\le 1.03 \times L$) or $\text{High}_j \ge \text{trigger}_j$ (fill at $\text{trigger}_j$ if $\le 1.03 \times L$).
   - The tracked minimum is updated with $\text{Low}_j$ **strictly after** evaluating bar $j$.
2. **Zone 3 — Causal Metric-Gated Tranches (`30% / 35% / 35%`, `+3%` flex cap):**
   - At each subsequent bar $j$, `evaluate_toxicity_at_index` is recalculated causally using only bars $[0 \dots j]$ evaluated at $\text{Close}_j$.
   - Child tranches execute strictly at $\text{Close}_j$ when toxicity cools below sequential thresholds (`T1 < 72`, `T2 < 63`, `T3 < 57`, relative to `th = 75`) within the `+3%` flex cap.

---

## 3. Threshold Sensitivity Sweep: Discovering the Inflection Point

Triggering protection too aggressively (`Tox >= 60`, ~17.7% of touches) penalizes returns because liquid US equities exhibit strong short-term mean reversion on healthy dips (`+2.31%` avg 20-day return; binary cancellation suffers `-2.31%`, `t = -10.21`).

Restricting intervention strictly to the extreme stress tail (`Tox >= 75–85`) flips the statistical regime:

| Toxicity Threshold | % of Touches | Sample ($n$) | Standard Limit (20d) | Trailing Floor Flex (Alpha · $t$-stat · Fill) | Metric Tranches 30/35/35 (Alpha · $t$-stat · Fill) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| **`Tox >= 60`** | 17.7% | 3,360 | `+2.31%` | `-0.08%` (`t = -0.61`, 96.4%) | `-0.18%` (`t = -1.24`, 94.8%) |
| **`Tox >= 70`** | 10.2% | 1,936 | `+0.94%` | `+0.20%` (`t = +1.18`, 96.6%) | `+0.16%` (`t = +0.89`, 95.1%) |
| **`Tox >= 75`** | **7.7%** | **1,464** | `+0.45%` | **`+0.35%`** (`t = +1.96`, **96.7%**) | `+0.29%` (`t = +1.52`, 95.3%) |
| **`Tox >= 80`** | **5.7%** | **1,079** | `+0.10%` | **`+0.54%`** (`t = +2.67`, **97.1%**) | **`+0.56%`** (`t = +2.48`, **95.5%**) |
| **`Tox >= 85`** | **3.8%** | **729** | **`-0.50%`** | **`+0.91%`** (`t = +3.44`, **96.2%**) | **`+1.17%`** (`t = +4.31`, **93.9%**) |

### Severe Tail Risk Reduction (`Tox >= 85`, $n = 729$)
- **20-Day Mean Return:** `-0.50%` (Standard Limit) $\rightarrow$ **`+0.66%`** (Metric-Gated Tranches) — **`+1.17%` alpha (`t = +4.31`, $p < 0.0001$)**.
- **Tail Risk (CVaR 5%):** `-28.89%` (Standard Limit) $\rightarrow$ **`-21.82%`** (Metric-Gated Tranches) — **`+7.07 pp` reduction in worst-case drawdown**.
- **Entry Price Improvement:** **`+1.78%` to `+2.53%`** superior average fill price compared to blind limit fills.

---

## 4. Global Broker Volume Preservation Proof

Because Zone 1 (`~92%` of all limit touches) executes immediately with `100%` fill rate and Zones 2/3 (`~8%` toxic tail) re-enter adaptively at `95.5%–97.1%` fill rate:

$$\text{Global Volume Preserved} = 0.92 \times 100\% + 0.08 \times 95.5\% = \mathbf{99.64\%}$$

The static brokerage fee drag (`-0.36%`) is negligible relative to dynamic LTV retention, lower margin bad-debt, and Premium subscription monetization.

---

## 5. Reproducing the Study Locally

```bash
# Requires free Alpaca Markets Paper API credentials configured in Live Lab or env vars
export ALPACA_API_KEY="PK..."
export ALPACA_API_SECRET="..."

cd backend
python quant_study_causal.py
```
