# Step-by-Step Visual Walkthrough: From Order Ticket to Audited Fill

This walkthrough illustrates how **ShieldOrder v5.1** handles real market scenarios across all three adaptive zones—without human intervention and without look-ahead bias.

---

## Step 1 · Client Places a Smart Limit Order
Instead of resting a blind limit order directly on an exchange book (where HFT and institutional sellers can sweep it during a flash crash), the broker's OMS holds the order synthetically with **Auto Adaptive (3 Zones)** enabled:
- **Asset Regime Auto-Calibration (`AUTO_SIGMA`):** Computes realized annualized volatility, empirical beta vs. index, and kurtosis to calibrate `2σ` thresholds per ticker (e.g., `JNJ` ~15% vol vs. `NVDA` ~64% vol) around the validated Tail-Precision anchor (`Tox >= 75/100`).
- **Pre-Trade Intelligence:** Runs a 260-path **Conditional Block-Bootstrap Monte Carlo** simulation estimating joint fill probability (`P(Touch ∩ Pass Filter)`), median Time-to-Fill, and portfolio impact (`Weight`, `Expected Return`, `Beta`, `Volatility` 12-month bands).

---

## Step 2 · Price Touches Limit → `<1 ms` 7-Signal Scoring
The exact millisecond the asset reaches the client's limit price, ShieldOrder evaluates 7 deterministic microstructure signals:
1. **Velocity & Acceleration (`ΔP/Δt`)** over the lookback window
2. **Institutional Relative Volume (`RVOL`)** vs. trailing 20-bar baseline
3. **Volatility Expansion (`ATR Multiple`)**
4. **Momentum Exhaustion (`RSI-14`)**
5. **Idiosyncratic Divergence** vs. market benchmark (`QQQ` / `SPY`)
6. **Catalyst & Opening Gap Guard** (automatic free Earnings window detection `[-1d, +2d]` + overnight gap %)
7. **L1/L2 Microstructure** (VWAP distance, wick absorption ratio, VPIN-lite toxic flow, live Bid/Ask spread bps)

---

## Step 3 · Real-World Routing Across the 3 Adaptive Zones

### Case A · Healthy Pullback (`AAPL` Control) → **Zone 1 (`EXECUTED_SAFE`)**
- **Telemetry at touch:** `Tox = 19.0/100` (`< 75`), `Gap = 0.1%`, normal volume.
- **Decision:** Routes **100% immediately** to the exchange.
- **Outcome:** `+11.76%` return (identical to Standard Limit · **`0.00%` drag** · **`100%` broker volume**).

### Case B · Intraday Earnings Shock (`ASML` Oct 2024, `-16%` Leaked Bookings) → **Zone 2 (`TRAILING_FLOOR`)**
- **Telemetry at touch (`$780.00`):** Active Earnings Guard + institutional volume surge (`RVOL 2.28x`).
- **Decision:** Holds blind fill, tracks the causal trough across subsequent bars, and executes **100%** upon a confirmed `+1.8%` rebound.
- **Outcome:** Improves return from `-11.97%` (Blind Limit) to **`-8.63%`** (**`+3.34%` alpha** · **`100%` broker volume preserved**).

### Case C · Structural Crash & Overnight Gap (`NVDA` DeepSeek `-17%` · `INTC` Aug 2024 `-26%`) → **Zone 3 (`SMART_TRANCHES 30/35/35`)**
- **Telemetry at touch:** `NVDA` (`Tox = 86.8/100`, `Gap = 12.5%`); `INTC` (`Tox = 98.0/100`, `Gap = 24.5%`).
- **Decision:** Blocks the blind catch of the falling knife and stages **3 sequential child orders (`30% / 35% / 35%`)** strictly as causal toxicity cools on subsequent bars (`<= +3%` flex cap).
- **Outcome:**
  - `NVDA DeepSeek`: `-5.83%` (Blind) $\rightarrow$ **`-2.60%`** (**`+3.23%` alpha** · `100%` volume preserved).
  - `INTC Aug 2024`: `+8.98%` (Blind) $\rightarrow$ **`+17.90%`** (**`+8.92%` alpha** · `100%` volume preserved).

---

## Step 4 · Live Out-of-Sample Forward Tracking (Alpaca Paper)
In **Live Lab (Alpaca)**, the automated daily forward runner (`backend/forward_tester.py`):
1. Watches the official NYSE/NASDAQ clock (`/v2/clock`).
2. Seeds a daily basket of liquid US equities (`NVDA`, `TSLA`, `AAPL`, `MSFT`, `META`, `ASML`, etc.) at realistic pullbacks (`-1.8%`).
3. Polls real Bid/Ask spreads (filtering illiquid after-hours stub quotes `>150 bps`) and routes real Zone 1 fills and Zone 3 `30/35/35` integer child orders directly to Alpaca Paper Trading.
4. Persists every decision, Alpaca Order ID, and SHA-256 receipt in SQLite with 1-click CSV export (`/api/v1/forward-test/export-csv`).
