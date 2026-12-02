// Estado global · ShieldOrder B2B v5.0 (Tail-Precision 3-Zone Adaptive Engine + Live Lab Alpaca)
const state = {
  symbol: "ASML",
  timeframe: "5m",
  caseId: null,
  side: "BUY",
  uiMode: localStorage.getItem("shieldorder_ui_mode") || "standard", // "standard" | "pro"
  protectionEnabled: true,
  protectionMode: "ADAPTIVE_AUTO",
  preset: "AUTO_SIGMA",
  portfolioTightening: 1.0,
  enabledMetrics: {
    velocity: true,
    rvol: true,
    atr: true,
    rsi: true,
    divergence: true,
    gap: true,
    earnings: true,
  },
  portfolio: null,
  lastImpact: null,
  lastAssetStats: null,
  lastMarketPrice: 0,
  lastEarningsActive: false,
  metricLikelihoods: null,
  lastOptimalPrice: null,
  lastAuditLog: [],
  geminiKey: localStorage.getItem("shieldorder_gemini_key") || "",
  realCases: [],
  chart: null,
  candleSeries: null,
  volumeSeries: null,
  limitLine: null,
  livePollTimer: null,
};

document.addEventListener("DOMContentLoaded", async () => {
  const params = new URLSearchParams(window.location.search);
  const urlMode = params.get("mode");
  if (urlMode === "pro" || urlMode === "standard") {
    state.uiMode = urlMode;
  }
  applyUiMode(state.uiMode);
  initIBChart();
  bindEvents();
  bindPortfolioEvents();
  bindExecutiveEvents();
  bindLiveLabEvents();
  updateGeminiIndicator();
  await loadPortfolioState();
  await loadRealCases();

  const urlCase = params.get("case");
  if (urlCase) {
    const found = state.realCases.find((c) => c.id === urlCase);
    if (found) {
      state.caseId = found.id;
      state.symbol = found.symbol;
      state.protectionMode = "ADAPTIVE_AUTO";
      state.preset = "AUTO_SIGMA";
      syncModeButtons();
      syncPresetButtons();
      markRibbonActive(null, found.id);
    }
  }
  await loadMarketAndSimulate(true);
  await refreshBrokerROI();
  startLivePolling();

  const urlView = (params.get("view") || "").toLowerCase();
  if (urlView === "executive") activateSubtab("viewExecutive");
  else if (urlView === "livelab") activateSubtab("viewLiveLab");
  else if (urlView === "portfolio") activateSubtab("viewPortfolio");
  else if (urlView === "pretrade") openPreTradePopup();
});

function applyUiMode(mode) {
  state.uiMode = mode === "pro" ? "pro" : "standard";
  localStorage.setItem("shieldorder_ui_mode", state.uiMode);
  const isPro = state.uiMode === "pro";
  document.body.classList.toggle("pro-mode", isPro);
  const btnStd = document.getElementById("btnModeStandard");
  const btnPro = document.getElementById("btnModePro");
  if (btnStd) btnStd.classList.toggle("active", !isPro);
  if (btnPro) btnPro.classList.toggle("active", isPro);
}

function focusTicketRules() {
  const pop = document.getElementById("shieldPopoverPanel");
  const details = document.getElementById("ticketMetricsDetails");
  const box = document.getElementById("shieldPluginBox");
  if (pop) pop.classList.remove("hidden");
  const trig = document.getElementById("btnToggleShieldPopover");
  if (trig) trig.classList.add("open");
  if (details) details.open = true;
  if (box) {
    box.scrollIntoView({ behavior: "smooth", block: "center" });
    box.classList.remove("focus-pulse");
    void box.offsetWidth;
    box.classList.add("focus-pulse");
  }
}

function closeQuantPopup() {
  const m = document.getElementById("pfQuantPopupModal");
  if (m) m.classList.add("hidden");
}

function closeProfileModal() {
  const m = document.getElementById("pfProfileModal");
  if (m) m.classList.add("hidden");
}

function closeShieldPopover() {
  const pop = document.getElementById("shieldPopoverPanel");
  const trig = document.getElementById("btnToggleShieldPopover");
  if (pop) pop.classList.add("hidden");
  if (trig) trig.classList.remove("open");
}

function toggleShieldPopover() {
  const pop = document.getElementById("shieldPopoverPanel");
  const trig = document.getElementById("btnToggleShieldPopover");
  if (!pop) return;
  const opening = pop.classList.contains("hidden");
  pop.classList.toggle("hidden", !opening);
  if (trig) trig.classList.toggle("open", opening);
}

// ============================================================
// UTILIDADES DE GRADIENTE VERDE-AMARILLO-ROJO POR PROBABILIDAD
// ============================================================
const TICKET_PROB_IDS = {
  velocity: "probTickVelocity",
  rvol: "probTickRvol",
  atr: "probTickAtr",
  rsi: "probTickRsi",
  divergence: "probTickDivergence",
  gap: "probTickGap",
};

function zoneColorHex(zone) {
  if (zone === "green") return "#087f5b";
  if (zone === "amber") return "#d97706";
  return "#c92a2a";
}

function buildProbGradient(meta) {
  if (!meta || !meta.stops) {
    return "linear-gradient(90deg, #10b981 0%, #84cc16 25%, #f59e0b 52%, #ef4444 78%, #991b1b 100%)";
  }
  const [s0, s1, s2] = meta.stops;
  const m01 = ((s0 + s1) / 2).toFixed(1);
  const m12 = ((s1 + s2) / 2).toFixed(1);
  if (meta.reversed) {
    return `linear-gradient(90deg, #991b1b 0%, #dc2626 ${s0}%, #f97316 ${m01}%, #f59e0b ${s1}%, #84cc16 ${m12}%, #10b981 ${s2}%, #059669 100%)`;
  }
  return `linear-gradient(90deg, #059669 0%, #10b981 ${s0}%, #84cc16 ${m01}%, #f59e0b ${s1}%, #f97316 ${m12}%, #dc2626 ${s2}%, #991b1b 100%)`;
}

function evalLiveMetricProb(key, val) {
  const ml = state.metricLikelihoods;
  const meta = ml && ml.metrics ? ml.metrics[key] : null;
  const charVal = meta ? meta.char_val : (key === "rsi" ? 34.0 : 2.5);
  let prob = 50.0;
  if (key === "velocity") {
    prob = Math.exp(-Math.pow(val / Math.max(0.5, charVal), 1.35)) * 100.0;
  } else if (key === "rvol") {
    prob = Math.exp(-Math.pow(Math.max(0.05, val - 0.45) / Math.max(0.5, charVal), 1.35)) * 100.0;
  } else if (key === "atr") {
    prob = Math.exp(-Math.pow(Math.max(0.05, val - 0.35) / Math.max(0.5, charVal), 1.35)) * 100.0;
  } else if (key === "rsi") {
    prob = (1.0 / (1.0 + Math.exp(-(val - charVal) / 8.5))) * 100.0;
  } else if (key === "divergence") {
    prob = Math.exp(-Math.pow(val / Math.max(0.5, charVal), 1.30)) * 100.0;
  } else if (key === "gap") {
    prob = Math.exp(-Math.pow(val / Math.max(0.5, charVal), 1.30)) * 100.0;
  }
  prob = Math.max(2.0, Math.min(98.0, Math.round(prob * 10) / 10));
  const zone = prob >= 52.0 ? "green" : prob >= 20.0 ? "amber" : "red";
  const label = prob >= 52.0 ? "Likely" : prob >= 20.0 ? "Moderate" : "Low prob.";
  return { prob, zone, label, meta };
}

function applyGradientToInput(inputEl, key, val) {
  if (!inputEl) return;
  const info = evalLiveMetricProb(key, val);
  inputEl.style.setProperty("--grad", buildProbGradient(info.meta));
  inputEl.style.setProperty("--thumb-color", zoneColorHex(info.zone));

  const tickTagId = TICKET_PROB_IDS[key];
  const tickTag = tickTagId ? document.getElementById(tickTagId) : null;
  if (tickTag) {
    tickTag.textContent = `${Math.round(info.prob)}% · ${info.label}`;
    tickTag.className = `sl-prob-tag zone-${info.zone}`;
  }

  const inlineChip = document.querySelector(`.m-prob-chip[data-mkey="${key}"]`);
  if (inlineChip) {
    inlineChip.textContent = `Trigger prob: ${Math.round(info.prob)}% · ${info.label}`;
    inlineChip.className = `m-prob-chip zone-${info.zone}`;
  }
  const inlineRange = document.querySelector(`.m-inline-range[data-mkey="${key}"]`);
  if (inlineRange && inlineRange !== inputEl) {
    inlineRange.style.setProperty("--grad", buildProbGradient(info.meta));
    inlineRange.style.setProperty("--thumb-color", zoneColorHex(info.zone));
  }
}

function refreshAllTicketGradients() {
  const map = [
    ["velocity", "slDrop"],
    ["rvol", "slRvol"],
    ["atr", "slAtr"],
    ["rsi", "slRsi"],
    ["divergence", "slDiv"],
    ["gap", "slGap"],
  ];
  map.forEach(([key, id]) => {
    const el = document.getElementById(id);
    if (el) applyGradientToInput(el, key, parseFloat(el.value));
  });
}

function initIBChart() {
  const el = document.getElementById("ibChart");
  state.chart = LightweightCharts.createChart(el, {
    layout: {
      background: { type: "solid", color: "#ffffff" },
      textColor: "#726f67",
      fontFamily: "Inter, -apple-system, BlinkMacSystemFont, sans-serif",
    },
    grid: {
      vertLines: { color: "#f3f1eb" },
      horzLines: { color: "#f3f1eb" },
    },
    crosshair: { mode: LightweightCharts.CrosshairMode.Normal },
    rightPriceScale: { borderColor: "#e7e4dc" },
    timeScale: { borderColor: "#e7e4dc", timeVisible: true, secondsVisible: false },
  });

  state.candleSeries = state.chart.addCandlestickSeries({
    upColor: "#15803d",
    downColor: "#c2410c",
    borderVisible: false,
    wickUpColor: "#15803d",
    wickDownColor: "#c2410c",
  });

  state.volumeSeries = state.chart.addHistogramSeries({
    priceFormat: { type: "volume" },
    priceScaleId: "",
  });
  state.volumeSeries.priceScale().applyOptions({ scaleMargins: { top: 0.80, bottom: 0 } });

  state.chart.subscribeCrosshairMove((param) => {
    if (!param || !param.time) return;
    const bar = param.seriesData.get(state.candleSeries);
    const srcEl = document.getElementById("chartSourceLabel");
    if (bar && srcEl) {
      srcEl.innerHTML = `O <strong>${bar.open}</strong> &nbsp; H <strong>${bar.high}</strong> &nbsp; L <strong>${bar.low}</strong> &nbsp; C <strong>${bar.close}</strong>`;
    }
  });

  state.chart.subscribeClick((param) => {
    if (!param || !param.point) return;
    const clickedPrice = state.candleSeries.coordinateToPrice(param.point.y);
    if (clickedPrice && clickedPrice > 0) {
      document.getElementById("inputLimitPrice").value = clickedPrice.toFixed(2);
      updateEstTotal();
      loadMarketAndSimulate(false);
    }
  });

  window.addEventListener("resize", () => {
    state.chart.applyOptions({ width: el.clientWidth });
  });
}

async function loadRealCases() {
  const resp = await fetch("/api/v1/market/real-cases");
  const data = await resp.json();
  state.realCases = data.cases || [];

  const container = document.getElementById("realCasesContainer");
  state.realCases.forEach((c) => {
    const btn = document.createElement("button");
    btn.className = `ribbon-pill ${c.id === "aapl_healthy" ? "case-safe" : "case-pill"}`;
    btn.dataset.caseId = c.id;
    btn.textContent = `${c.symbol} · ${c.date_label}`;
    btn.title = c.title;
    btn.addEventListener("click", async () => {
      state.caseId = c.id;
      state.symbol = c.symbol;
      state.protectionMode = c.recommended_mode || "ADAPTIVE_AUTO";
      state.preset = "AUTO_SIGMA";
      syncModeButtons();
      syncPresetButtons();
      markRibbonActive(null, c.id);
      activateSubtab("viewQuote");
      await loadMarketAndSimulate(true);
    });
    container.appendChild(btn);
  });
}

function markRibbonActive(liveSym, caseId) {
  document.querySelectorAll(".ribbon-pill[data-live]").forEach((b) => {
    b.classList.toggle("active", !caseId && b.dataset.live === liveSym);
  });
  document.querySelectorAll(".ribbon-pill[data-case-id]").forEach((b) => {
    b.classList.toggle("active", Boolean(caseId) && b.dataset.caseId === caseId);
  });
}

function activateSubtab(viewId) {
  const isFullPage = viewId === "viewPortfolio" || viewId === "viewExecutive" || viewId === "viewLiveLab";
  document.body.classList.toggle("full-page-mode", isFullPage);

  document.querySelectorAll(".subtab-btn").forEach((b) => b.classList.toggle("active", b.dataset.view === viewId));
  ["viewQuote", "viewPortfolio", "viewOrders", "viewExecutive", "viewLiveLab", "viewOmsJson"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("hidden", viewId !== id);
  });

  // Sincronizar barra de navegación superior
  const navPf = document.getElementById("navPortfolio");
  const navTrade = document.getElementById("navLiveMode");
  const navCases = document.getElementById("navRealCases");
  const navExec = document.getElementById("navExecutive");
  const navLab = document.getElementById("navLiveLab");
  if (navPf) navPf.classList.toggle("active", viewId === "viewPortfolio");
  if (navExec) navExec.classList.toggle("active", viewId === "viewExecutive");
  if (navLab) navLab.classList.toggle("active", viewId === "viewLiveLab");
  if (navTrade) navTrade.classList.toggle("active", !isFullPage && !state.caseId);
  if (navCases) navCases.classList.toggle("active", !isFullPage && Boolean(state.caseId));

  if (!isFullPage && state.chart) {
    const chartEl = document.getElementById("ibChart");
    if (chartEl && chartEl.clientWidth > 0) {
      requestAnimationFrame(() => {
        state.chart.applyOptions({ width: chartEl.clientWidth });
        state.chart.timeScale().fitContent();
      });
    }
  }
  if (viewId === "viewExecutive") {
    refreshBrokerROI();
    loadAuditLog();
  }
  if (viewId === "viewPortfolio") {
    refreshPortfolioImpact();
  }
  if (viewId === "viewLiveLab") {
    loadAlpacaStatus();
    loadShadowOrders();
    loadForwardTestStatus();
    loadLatestBenchmark();
  }
}

function openPreTradePopup() {
  const modal = document.getElementById("preTradePopupModal");
  if (!modal) return;
  syncPopupQuickControls();
  updateLiveDynamicPortfolioCharts();
  modal.classList.remove("hidden");
}

function closePreTradePopup() {
  const modal = document.getElementById("preTradePopupModal");
  if (modal) modal.classList.add("hidden");
}

function syncPopupQuickControls() {
  const popQty = document.getElementById("popQty");
  const popPx = document.getElementById("popLimitPrice");
  const popDrop = document.getElementById("popSlDrop");
  const popDropLbl = document.getElementById("popDropLbl");
  const slDrop = document.getElementById("slDrop");
  if (popQty) popQty.value = document.getElementById("inputQty").value;
  if (popPx) popPx.value = document.getElementById("inputLimitPrice").value;
  if (popDrop && slDrop) {
    popDrop.value = slDrop.value;
    if (popDropLbl) popDropLbl.textContent = `${parseFloat(slDrop.value).toFixed(1)}%`;
    applyGradientToInput(popDrop, "velocity", parseFloat(slDrop.value));
  }
}

function bindEvents() {
  // Selector Modo Estándar / Pro
  document.getElementById("btnModeStandard").addEventListener("click", () => applyUiMode("standard"));
  document.getElementById("btnModePro").addEventListener("click", () => applyUiMode("pro"));
  const focusBtn = document.getElementById("btnFocusTicketRules");
  if (focusBtn) focusBtn.addEventListener("click", focusTicketRules);
  const editObjBtn = document.getElementById("btnEditObjectives");
  if (editObjBtn) editObjBtn.addEventListener("click", () => activateSubtab("viewPortfolio"));

  // Selector rápido de perfil dentro del Asesor de Orden según Cartera
  document.querySelectorAll("#advisorProfileSeg .adv-prof-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (!state.portfolio) return;
      const risk = btn.dataset.risk;
      const defaults = {
        CONSERVATIVE: { max_vol: 13.5, max_dd: 10.0, target_ret: 8.5, max_pos: 10.0 },
        MODERATE: { max_vol: 18.5, max_dd: 15.0, target_ret: 11.0, max_pos: 15.0 },
        AGGRESSIVE: { max_vol: 26.0, max_dd: 25.0, target_ret: 15.0, max_pos: 20.0 },
      }[risk];
      state.portfolio.profile.risk_tolerance = risk;
      if (defaults) {
        state.portfolio.profile.max_portfolio_volatility_pct = defaults.max_vol;
        state.portfolio.profile.max_drawdown_tolerance_pct = defaults.max_dd;
        state.portfolio.profile.target_annual_return_pct = defaults.target_ret;
        state.portfolio.profile.max_single_position_pct = defaults.max_pos;
      }
      syncProfileControlsFromState();
      savePortfolioAndRefresh();
    });
  });

  // Checkboxes únicos de activar/desactivar cada métrica dentro del Order Ticket
  document.querySelectorAll(".t-m-toggle").forEach((chk) => {
    chk.addEventListener("change", (e) => {
      const key = e.target.dataset.key;
      state.enabledMetrics[key] = e.target.checked;
      const item = e.target.closest(".sl-item");
      if (item) {
        item.classList.toggle("sl-disabled", !e.target.checked);
        const rng = item.querySelector("input[type='range']");
        if (rng) rng.disabled = !e.target.checked;
      }
      state.preset = "CUSTOM";
      syncPresetButtons();
      updateLiveDynamicPortfolioCharts();
      loadMarketAndSimulate(false);
    });
  });

  // Botones de retorno a Trade desde las interfaces separadas (Cartera / B2B Executive)
  const backPf = document.getElementById("btnBackToTradeFromPf");
  if (backPf) backPf.addEventListener("click", () => activateSubtab("viewQuote"));
  const backExec = document.getElementById("btnBackToTradeFromExec");
  if (backExec) backExec.addEventListener("click", () => activateSubtab("viewQuote"));

  // Pop-up minimalista interactivo de Impacto Pre-Trade en Cartera
  const btnOpenPt = document.getElementById("btnOpenPreTradePopup");
  if (btnOpenPt) btnOpenPt.addEventListener("click", openPreTradePopup);
  const btnClosePt = document.getElementById("btnClosePreTradePopup");
  if (btnClosePt) btnClosePt.addEventListener("click", closePreTradePopup);
  const btnClosePtDone = document.getElementById("btnClosePreTradePopupDone");
  if (btnClosePtDone) btnClosePtDone.addEventListener("click", closePreTradePopup);
  const ptOverlay = document.getElementById("preTradePopupModal");
  if (ptOverlay) {
    ptOverlay.addEventListener("click", (e) => {
      if (e.target === ptOverlay) closePreTradePopup();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      closePreTradePopup();
      closeShieldPopover();
      closeQuantPopup();
      closeProfileModal();
    }
  });

  // On-demand Portfolio Pop-ups (Quantitative Impact & Investor Mandate/Advisor)
  const openQuant = () => {
    const m = document.getElementById("pfQuantPopupModal");
    if (m) m.classList.remove("hidden");
  };
  const openProf = () => {
    const m = document.getElementById("pfProfileModal");
    if (m) m.classList.remove("hidden");
  };
  ["btnOpenQuantPopup", "btnOpenQuantPopup2"].forEach((id) => {
    const b = document.getElementById(id);
    if (b) b.addEventListener("click", openQuant);
  });
  ["btnCloseQuantPopup", "btnCloseQuantPopupDone"].forEach((id) => {
    const b = document.getElementById(id);
    if (b) b.addEventListener("click", closeQuantPopup);
  });
  const qOverlay = document.getElementById("pfQuantPopupModal");
  if (qOverlay) qOverlay.addEventListener("click", (e) => { if (e.target === qOverlay) closeQuantPopup(); });

  ["btnOpenProfileModal", "btnOpenProfileModal2"].forEach((id) => {
    const b = document.getElementById(id);
    if (b) b.addEventListener("click", openProf);
  });
  const btnClsProf = document.getElementById("btnCloseProfileModal");
  if (btnClsProf) btnClsProf.addEventListener("click", closeProfileModal);
  const pOverlay = document.getElementById("pfProfileModal");
  if (pOverlay) pOverlay.addEventListener("click", (e) => { if (e.target === pOverlay) closeProfileModal(); });

  const btnTogAdd = document.getElementById("btnToggleAddHolding");
  if (btnTogAdd) {
    btnTogAdd.addEventListener("click", () => {
      const comp = document.getElementById("addHoldingComposer");
      if (comp) comp.classList.toggle("hidden");
    });
  }

  // Floating anchored ShieldOrder Calibration Popover
  const btnTogPop = document.getElementById("btnToggleShieldPopover");
  if (btnTogPop) btnTogPop.addEventListener("click", (e) => { e.stopPropagation(); toggleShieldPopover(); });
  const btnClsPop = document.getElementById("btnCloseShieldPopover");
  if (btnClsPop) btnClsPop.addEventListener("click", closeShieldPopover);
  const btnDonePop = document.getElementById("btnDoneShieldPopover");
  if (btnDonePop) btnDonePop.addEventListener("click", closeShieldPopover);
  document.addEventListener("click", (e) => {
    const pop = document.getElementById("shieldPopoverPanel");
    if (pop && !pop.classList.contains("hidden") && !e.target.closest("#shieldPluginBox")) {
      closeShieldPopover();
    }
  });

  // Horizon selector (6M / 12M / 24M) for Portfolio Wealth Projection Lollipop Chart
  document.querySelectorAll("#pfHorizonToggle .pf-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#pfHorizonToggle .pf-seg-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.portfolioChartMonths = parseInt(btn.dataset.h || "12", 10);
      if (state.lastImpact) renderVeloraLollipopChart(state.lastImpact, state.portfolioChartMonths);
    });
  });

  // Controles rápidos dentro del Pop-up sincronizados en vivo 1:1 con el Order Ticket
  const popQty = document.getElementById("popQty");
  if (popQty) {
    popQty.addEventListener("input", () => {
      document.getElementById("inputQty").value = popQty.value;
      updateEstTotal();
      updateLiveDynamicPortfolioCharts();
      scheduleImpactRefresh();
    });
  }
  const popPx = document.getElementById("popLimitPrice");
  if (popPx) {
    popPx.addEventListener("input", () => {
      document.getElementById("inputLimitPrice").value = popPx.value;
      updateEstTotal();
      updateLiveDynamicPortfolioCharts();
      scheduleImpactRefresh();
    });
    popPx.addEventListener("change", () => loadMarketAndSimulate(false));
  }
  const popDrop = document.getElementById("popSlDrop");
  if (popDrop) {
    popDrop.addEventListener("input", () => {
      const v = parseFloat(popDrop.value);
      const sl = document.getElementById("slDrop");
      if (sl) sl.value = v;
      document.getElementById("lblDrop").textContent = `${v.toFixed(1)}%`;
      document.getElementById("popDropLbl").textContent = `${v.toFixed(1)}%`;
      state.preset = "CUSTOM";
      syncPresetButtons();
      applyGradientToInput(popDrop, "velocity", v);
      if (sl) applyGradientToInput(sl, "velocity", v);
      updateLiveDynamicPortfolioCharts();
    });
    popDrop.addEventListener("change", () => loadMarketAndSimulate(false));
  }

  // Botones rápidos de acciones en vivo
  document.querySelectorAll(".ribbon-pill[data-live]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.caseId = null;
      state.symbol = btn.dataset.live;
      state.portfolioTightening = 1.0;
      markRibbonActive(state.symbol, null);
      activateSubtab("viewQuote");
      await loadMarketAndSimulate(true);
    });
  });

  document.getElementById("btnReturnLive").addEventListener("click", async () => {
    state.caseId = null;
    markRibbonActive(state.symbol, null);
    await loadMarketAndSimulate(true);
  });

  document.getElementById("navLiveMode").addEventListener("click", async (e) => {
    e.preventDefault();
    state.caseId = null;
    markRibbonActive(state.symbol, null);
    activateSubtab("viewQuote");
    await loadMarketAndSimulate(true);
  });

  document.getElementById("navRealCases").addEventListener("click", async (e) => {
    e.preventDefault();
    if (state.realCases.length > 0) {
      const c = state.realCases[0];
      state.caseId = c.id;
      state.symbol = c.symbol;
      state.protectionMode = c.recommended_mode;
      syncModeButtons();
      markRibbonActive(null, c.id);
      activateSubtab("viewQuote");
      await loadMarketAndSimulate(true);
    }
  });

  document.getElementById("navExecutive").addEventListener("click", (e) => {
    e.preventDefault();
    activateSubtab("viewExecutive");
  });

  document.querySelectorAll("#tfGroup .tf-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.caseId = null;
      state.timeframe = btn.dataset.tf;
      document.querySelectorAll("#tfGroup .tf-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      markRibbonActive(state.symbol, null);
      await loadMarketAndSimulate(true);
    });
  });

  // Buscador global (Ctrl+K)
  const searchInput = document.getElementById("searchInput");
  const dropdown = document.getElementById("searchDropdown");
  let searchTimer = null;

  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      searchInput.focus();
    }
  });

  searchInput.addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(async () => {
      const q = searchInput.value.trim();
      const resp = await fetch(`/api/v1/market/search?q=${encodeURIComponent(q)}`);
      const data = await resp.json();
      const items = data.results || [];
      if (!items.length) {
        dropdown.classList.add("hidden");
        return;
      }
      dropdown.innerHTML = items
        .map(
          (it) => `
          <div class="search-item" data-sym="${it.symbol}">
            <div><strong>${it.symbol}</strong><span>${it.name}</span></div>
            <small>${it.exchange}</small>
          </div>`
        )
        .join("");
      dropdown.classList.remove("hidden");
      dropdown.querySelectorAll(".search-item").forEach((el) => {
        el.addEventListener("mousedown", async (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          state.caseId = null;
          state.symbol = el.dataset.sym;
          state.portfolioTightening = 1.0;
          searchInput.value = "";
          dropdown.classList.add("hidden");
          markRibbonActive(state.symbol, null);
          activateSubtab("viewQuote");
          await loadMarketAndSimulate(true);
        });
      });
    }, 220);
  });

  searchInput.addEventListener("keydown", async (e) => {
    if (e.key === "Enter" && searchInput.value.trim()) {
      state.caseId = null;
      state.symbol = searchInput.value.trim().toUpperCase();
      state.portfolioTightening = 1.0;
      searchInput.value = "";
      dropdown.classList.add("hidden");
      markRibbonActive(state.symbol, null);
      activateSubtab("viewQuote");
      await loadMarketAndSimulate(true);
    }
  });

  document.addEventListener("click", (e) => {
    if (!e.target.closest(".ib-search-wrap")) dropdown.classList.add("hidden");
  });

  document.querySelectorAll(".subtab-btn").forEach((btn) => {
    btn.addEventListener("click", () => activateSubtab(btn.dataset.view));
  });
  document.getElementById("navPortfolio").addEventListener("click", (e) => {
    e.preventDefault();
    activateSubtab("viewPortfolio");
  });
  document.getElementById("btnOpenPortfolioTab").addEventListener("click", () => {
    closePreTradePopup();
    activateSubtab("viewPortfolio");
  });

  // Buy / Sell
  const setSide = (side) => {
    state.side = side;
    const isBuy = side === "BUY";
    document.getElementById("tabBuy").classList.toggle("active", isBuy);
    document.getElementById("tabSell").classList.toggle("active", !isBuy);
    document.getElementById("quickBuyBtn").classList.toggle("active", isBuy);
    document.getElementById("quickSellBtn").classList.toggle("active", !isBuy);
    document.querySelector(".ticket-blue-header").classList.toggle("sell-mode", !isBuy);
    const cta = document.getElementById("btnPlaceLiveOrder");
    cta.textContent = isBuy ? "Buy Order" : "Sell Order";
    cta.classList.toggle("sell-btn", !isBuy);
    const actLbl = document.getElementById("shieldActionLabel");
    if (actLbl) {
      actLbl.textContent = isBuy
        ? "On anomalous sell-off touch:"
        : "On anomalous upside spike touch:";
    }
    loadMarketAndSimulate(false);
  };
  document.getElementById("tabBuy").addEventListener("click", () => setSide("BUY"));
  document.getElementById("tabSell").addEventListener("click", () => setSide("SELL"));
  document.getElementById("quickBuyBtn").addEventListener("click", () => setSide("BUY"));
  document.getElementById("quickSellBtn").addEventListener("click", () => setSide("SELL"));

  document.getElementById("btnExportPdf").addEventListener("click", () => window.print());

  // Steppers
  document.getElementById("qtyMinus").addEventListener("click", () => {
    const el = document.getElementById("inputQty");
    el.value = Math.max(1, parseInt(el.value || "1", 10) - 5);
    updateEstTotal();
    refreshPortfolioImpact();
  });
  document.getElementById("qtyPlus").addEventListener("click", () => {
    const el = document.getElementById("inputQty");
    el.value = parseInt(el.value || "1", 10) + 5;
    updateEstTotal();
    refreshPortfolioImpact();
  });
  document.getElementById("priceMinus").addEventListener("click", () => {
    const el = document.getElementById("inputLimitPrice");
    const v = parseFloat(el.value || "0");
    const step = v > 200 ? 5.0 : v > 50 ? 1.0 : 0.5;
    el.value = Math.max(0.1, v - step).toFixed(2);
    updateEstTotal();
    loadMarketAndSimulate(false);
  });
  document.getElementById("pricePlus").addEventListener("click", () => {
    const el = document.getElementById("inputLimitPrice");
    const v = parseFloat(el.value || "0");
    const step = v > 200 ? 5.0 : v > 50 ? 1.0 : 0.5;
    el.value = (v + step).toFixed(2);
    updateEstTotal();
    loadMarketAndSimulate(false);
  });

  document.getElementById("inputQty").addEventListener("input", () => {
    updateEstTotal();
    updateLiveDynamicPortfolioCharts();
    scheduleImpactRefresh();
  });
  document.getElementById("inputLimitPrice").addEventListener("input", () => {
    updateEstTotal();
    updateLiveDynamicPortfolioCharts();
    scheduleImpactRefresh();
  });
  document.getElementById("inputLimitPrice").addEventListener("change", () => loadMarketAndSimulate(false));
  document.getElementById("selectTif").addEventListener("change", () => loadMarketAndSimulate(false));

  // Botón 1 clic para aplicar el Precio Límite Óptimo sugerido por Monte Carlo
  document.getElementById("btnApplyOptimalPrice").addEventListener("click", () => {
    if (!state.lastOptimalPrice) return;
    document.getElementById("inputLimitPrice").value = Number(state.lastOptimalPrice).toFixed(2);
    updateEstTotal();
    updateLiveDynamicPortfolioCharts();
    loadMarketAndSimulate(false);
  });

  const syncShieldToggle = (enabled) => {
    state.protectionEnabled = enabled;
    document.getElementById("chkShieldEnabled").checked = enabled;
    document.getElementById("selectOrderType").value = enabled ? "SMART_LIMIT" : "LIMIT";
    document.getElementById("shieldControlsBody").classList.toggle("hidden", !enabled);
    const trig = document.getElementById("btnToggleShieldPopover");
    if (trig) trig.disabled = !enabled;
    if (!enabled) closeShieldPopover();
    const lbl = document.getElementById("shieldCompactModeLbl");
    if (lbl) lbl.textContent = enabled ? getModeDisplayLabel(state.protectionMode) : "Protection disabled (Standard Limit)";
    updateLiveDynamicPortfolioCharts();
  };
  document.getElementById("chkShieldEnabled").addEventListener("change", (e) => {
    syncShieldToggle(e.target.checked);
    loadMarketAndSimulate(false);
  });
  document.getElementById("selectOrderType").addEventListener("change", (e) => {
    syncShieldToggle(e.target.value === "SMART_LIMIT");
    loadMarketAndSimulate(false);
  });

  document.querySelectorAll("#modeSeg .seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.protectionMode = btn.dataset.mode;
      syncModeButtons();
      updateLiveDynamicPortfolioCharts();
      loadMarketAndSimulate(false);
    });
  });

  document.querySelectorAll("#presetSeg .pseg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.preset = btn.dataset.preset;
      if (state.preset === "CUSTOM") {
        const td = document.getElementById("ticketMetricsDetails");
        if (td) td.open = true;
      } else if (state.preset !== "AUTO_SIGMA") {
        applyPresetToSliders(state.preset);
      }
      syncPresetButtons();
      refreshAllTicketGradients();
      updateLiveDynamicPortfolioCharts();
      loadMarketAndSimulate(false);
    });
  });

  const wireSlider = (id, mkey, cb) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("input", (e) => {
      state.preset = "CUSTOM";
      syncPresetButtons();
      cb(e);
      if (mkey) {
        const val = parseFloat(e.target.value);
        applyGradientToInput(e.target, mkey, val);
      }
      // Actualiza en vivo a 60fps los 4 gráficos dinámicos de impacto en cartera
      updateLiveDynamicPortfolioCharts();
    });
    el.addEventListener("change", () => loadMarketAndSimulate(false));
  };
  wireSlider("slDrop", "velocity", (e) => (document.getElementById("lblDrop").textContent = `${parseFloat(e.target.value).toFixed(1)}%`));
  wireSlider("slWin", null, (e) => {
    document.getElementById("lblWin").textContent = e.target.value;
    document.getElementById("lblWinVal").textContent = `${e.target.value} min`;
  });
  wireSlider("slRvol", "rvol", (e) => (document.getElementById("lblRvol").textContent = `${parseFloat(e.target.value).toFixed(1)}x`));
  wireSlider("slAtr", "atr", (e) => (document.getElementById("lblAtr").textContent = `${parseFloat(e.target.value).toFixed(1)}x`));
  wireSlider("slRsi", "rsi", (e) => (document.getElementById("lblRsi").textContent = e.target.value));
  wireSlider("slDiv", "divergence", (e) => (document.getElementById("lblDiv").textContent = `${parseFloat(e.target.value).toFixed(1)}%`));
  wireSlider("slGap", "gap", (e) => (document.getElementById("lblGap").textContent = `${parseFloat(e.target.value).toFixed(1)}%`));
  wireSlider("slTox", null, (e) => (document.getElementById("lblTox").textContent = `${e.target.value}/100`));

  document.getElementById("chkEarningsGuard").addEventListener("change", (e) => {
    state.enabledMetrics.earnings = e.target.checked;
    state.preset = "CUSTOM";
    syncPresetButtons();
    loadMarketAndSimulate(false);
  });

  document.getElementById("btnPreviewBacktest").addEventListener("click", () => loadMarketAndSimulate(false));
  document.getElementById("btnPlaceLiveOrder").addEventListener("click", placeLiveOrder);
  document.getElementById("btnRefreshLive").addEventListener("click", refreshLiveQuoteOnly);
  document.getElementById("btnRunCopilot").addEventListener("click", runCopilot);

  document.getElementById("btnOpenGemini").addEventListener("click", () => {
    document.getElementById("inputGeminiKey").value = state.geminiKey;
    document.getElementById("geminiModal").classList.remove("hidden");
  });
  document.getElementById("btnCloseGemini").addEventListener("click", () => {
    document.getElementById("geminiModal").classList.add("hidden");
  });
  document.getElementById("btnSaveGemini").addEventListener("click", () => {
    state.geminiKey = document.getElementById("inputGeminiKey").value.trim();
    localStorage.setItem("shieldorder_gemini_key", state.geminiKey);
    updateGeminiIndicator();
    document.getElementById("geminiModal").classList.add("hidden");
  });
}

function getModeDisplayLabel(mode) {
  const map = {
    ADAPTIVE_AUTO: "Adaptive Auto (3-Zone)",
    SMART_TRANCHES: "Metric Tranches 30/35/35",
    TRAILING_FLOOR: "Trailing Floor Flex",
    INVALIDATE: "Invalidate Order",
    REQUIRE_CONFIRMATION: "Mobile Confirmation",
  };
  return map[mode] || mode;
}

function syncModeButtons() {
  document.querySelectorAll("#modeSeg .seg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.mode === state.protectionMode);
  });
  const lbl = document.getElementById("shieldCompactModeLbl");
  if (lbl && state.protectionEnabled) {
    lbl.textContent = getModeDisplayLabel(state.protectionMode);
  }
}

function syncSlidersFromRules(r) {
  if (!r) return;
  document.getElementById("slDrop").value = r.max_drop_pct;
  document.getElementById("lblDrop").textContent = `${Number(r.max_drop_pct).toFixed(1)}%`;
  document.getElementById("slWin").value = r.lookback_minutes;
  document.getElementById("lblWin").textContent = r.lookback_minutes;
  document.getElementById("lblWinVal").textContent = `${r.lookback_minutes} min`;
  document.getElementById("slRvol").value = r.max_rvol;
  document.getElementById("lblRvol").textContent = `${Number(r.max_rvol).toFixed(1)}x`;
  document.getElementById("slAtr").value = r.max_atr_multiple;
  document.getElementById("lblAtr").textContent = `${Number(r.max_atr_multiple).toFixed(1)}x`;
  document.getElementById("slRsi").value = r.min_rsi;
  document.getElementById("lblRsi").textContent = Math.round(r.min_rsi);
  document.getElementById("slDiv").value = r.max_benchmark_divergence_pct;
  document.getElementById("lblDiv").textContent = `${Number(r.max_benchmark_divergence_pct).toFixed(1)}%`;
  if (r.max_gap_pct !== undefined) {
    document.getElementById("slGap").value = r.max_gap_pct;
    document.getElementById("lblGap").textContent = `${Number(r.max_gap_pct).toFixed(1)}%`;
  }
  document.getElementById("slTox").value = r.toxicity_threshold;
  document.getElementById("lblTox").textContent = `${Math.round(r.toxicity_threshold)}/100`;
}

function applyPresetToSliders(preset) {
  const presets = {
    CONSERVATIVE: { max_drop_pct: 2.8, lookback_minutes: 60, max_rvol: 2.0, max_atr_multiple: 2.0, min_rsi: 32, max_benchmark_divergence_pct: 2.5, max_gap_pct: 2.5, toxicity_threshold: 65 },
    MODERATE: { max_drop_pct: 4.0, lookback_minutes: 60, max_rvol: 2.5, max_atr_multiple: 2.5, min_rsi: 28, max_benchmark_divergence_pct: 3.5, max_gap_pct: 3.5, toxicity_threshold: 75 },
    AGGRESSIVE: { max_drop_pct: 6.0, lookback_minutes: 45, max_rvol: 3.5, max_atr_multiple: 3.2, min_rsi: 22, max_benchmark_divergence_pct: 5.0, max_gap_pct: 5.0, toxicity_threshold: 85 },
  };
  if (presets[preset]) syncSlidersFromRules(presets[preset]);
}

function syncPresetButtons() {
  document.querySelectorAll("#presetSeg .pseg-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.preset === state.preset);
  });
  const badge = document.getElementById("ticketMetricsBadge");
  if (badge) {
    const labels = {
      AUTO_SIGMA: "Auto (σ)",
      CONSERVATIVE: "Conserv.",
      MODERATE: "Moderate",
      AGGRESSIVE: "Aggressive",
      CUSTOM: "Manual",
    };
    badge.textContent = labels[state.preset] || state.preset;
  }
}

function updateGeminiIndicator() {
  document.getElementById("geminiDot").className = state.geminiKey ? "status-dot dot-green" : "status-dot dot-amber";
}

function updateEstTotal() {
  const qty = parseFloat(document.getElementById("inputQty").value || "0");
  const price = parseFloat(document.getElementById("inputLimitPrice").value || "0");
  const total = qty * price;
  document.getElementById("estOrderTotal").textContent = `~ ${total.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })} USD`;
}

function getRulesPayload() {
  return {
    lookback_minutes: parseInt(document.getElementById("slWin").value, 10),
    max_drop_pct: parseFloat(document.getElementById("slDrop").value),
    max_rvol: parseFloat(document.getElementById("slRvol").value),
    min_rsi: parseFloat(document.getElementById("slRsi").value),
    max_atr_multiple: parseFloat(document.getElementById("slAtr").value),
    max_benchmark_divergence_pct: parseFloat(document.getElementById("slDiv").value),
    max_gap_pct: parseFloat(document.getElementById("slGap").value),
    toxicity_threshold: parseFloat(document.getElementById("slTox").value),
    enable_velocity: state.enabledMetrics.velocity,
    enable_rvol: state.enabledMetrics.rvol,
    enable_atr: state.enabledMetrics.atr,
    enable_rsi: state.enabledMetrics.rsi,
    enable_divergence: state.enabledMetrics.divergence,
    enable_gap_guard: state.enabledMetrics.gap,
    enable_earnings_guard: state.enabledMetrics.earnings,
  };
}

async function loadMarketAndSimulate(useSuggestedPrice = false) {
  const overlay = document.getElementById("chartLoadingOverlay");
  if (overlay) {
    overlay.textContent = `Loading live bars for ${state.symbol} (${state.caseId ? "1D Historical" : state.timeframe})...`;
    overlay.classList.remove("hidden");
  }
  const limitVal = useSuggestedPrice ? 0 : parseFloat(document.getElementById("inputLimitPrice").value || "0");
  const qtyVal = parseFloat(document.getElementById("inputQty").value || "10");

  try {
    const resp = await fetch("/api/v1/simulate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        symbol: state.symbol,
        timeframe: state.timeframe,
        case_id: state.caseId,
        limit_price: limitVal,
        quantity: qtyVal,
        side: state.side,
        time_in_force: document.getElementById("selectTif").value || "Day",
        protection_enabled: state.protectionEnabled,
        protection_mode: state.protectionMode,
        preset: state.preset,
        rules: getRulesPayload(),
        portfolio_tightening: state.portfolioTightening,
        gemini_api_key: state.geminiKey || null,
      }),
    });

    if (!resp.ok) {
      const err = await resp.json();
      alert(err.detail || `Error loading ${state.symbol}`);
      return;
    }

    const data = await resp.json();
    state.lastAssetStats = data.asset_stats || null;
    state.lastMarketPrice = data.quote ? Number(data.quote.last_price) : 0;
    state.lastEarningsActive = Boolean(data.earnings_window_active);
    if (useSuggestedPrice || limitVal <= 0) {
      document.getElementById("inputLimitPrice").value = Number(data.effective_limit_price).toFixed(2);
    }
    if (data.simulation && data.simulation.applied_rules && state.preset === "AUTO_SIGMA") {
      syncSlidersFromRules(data.simulation.applied_rules);
      refreshAllTicketGradients();
    }
    updateEstTotal();
    renderAll(data);
    await loadActiveOrders();
    await refreshPortfolioImpact();
  } finally {
    if (overlay) overlay.classList.add("hidden");
  }
}

async function refreshLiveQuoteOnly() {
  if (state.caseId) return;
  try {
    const resp = await fetch(`/api/v1/market/quote?symbol=${encodeURIComponent(state.symbol)}&timeframe=${encodeURIComponent(state.timeframe)}`);
    if (!resp.ok) return;
    const data = await resp.json();
    renderQuoteHeader(data.quote, data.live_toxicity, data.case_info, data.asset_stats, data.earnings_label);
    renderOrdersTable(data.active_orders || []);
  } catch (e) {}
}

function startLivePolling() {
  if (state.livePollTimer) clearInterval(state.livePollTimer);
  state.livePollTimer = setInterval(refreshLiveQuoteOnly, 15000);
}

function renderQuoteHeader(q, liveTox, caseInfo, assetStats, earningsLabel) {
  document.getElementById("qSymbol").textContent = q.symbol;
  document.getElementById("ticketSymBadge").textContent = q.symbol;
  document.getElementById("qName").textContent = q.short_name;
  document.getElementById("qExchange").textContent = q.exchange;
  document.getElementById("qPrice").textContent = q.last_price.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  document.getElementById("qCurrency").textContent = q.currency;

  const sign = q.change >= 0 ? "+" : "";
  const chEl = document.getElementById("qChange");
  chEl.textContent = `${sign}${q.change.toFixed(2)} (${sign}${q.change_pct.toFixed(2)}%)`;
  chEl.className = `q-change ${q.change >= 0 ? "txt-green" : "txt-red"}`;

  document.getElementById("qAsk").textContent = q.ask.toFixed(2);
  document.getElementById("qBid").textContent = q.bid.toFixed(2);

  const pill = document.getElementById("qModePill");
  if (caseInfo) {
    pill.textContent = `HISTORICAL · ${caseInfo.date_label.toUpperCase()}`;
    pill.className = "q-live-pill hist";
    document.getElementById("caseBanner").classList.remove("hidden");
    document.getElementById("caseBannerTitle").textContent = caseInfo.title;
    document.getElementById("caseBannerDesc").textContent = caseInfo.description;
  } else {
    pill.textContent = "LIVE · AUTO 15s";
    pill.className = "q-live-pill";
    document.getElementById("caseBanner").classList.add("hidden");
  }

  const catPill = document.getElementById("qCatalystPill");
  if (catPill) {
    if (earningsLabel) {
      catPill.textContent = earningsLabel.toUpperCase();
      catPill.classList.remove("hidden");
    } else {
      catPill.classList.add("hidden");
    }
  }

  if (assetStats) {
    const regEl = document.getElementById("qRegimeVal");
    if (regEl) regEl.textContent = `${assetStats.vol_tier} (${assetStats.annual_vol_pct}% · β ${assetStats.empirical_beta})`;
  }

  if (liveTox) {
    const score = liveTox.total_toxicity_score;
    const toxEl = document.getElementById("qLiveToxVal");
    toxEl.textContent = `${score}/100`;
    if (score >= 60) {
      toxEl.style.background = "#fef2f2";
      toxEl.style.color = "#d92d20";
    } else if (score >= 40) {
      toxEl.style.background = "#fffbeb";
      toxEl.style.color = "#d97706";
    } else {
      toxEl.style.background = "#ecfdf5";
      toxEl.style.color = "#00894c";
    }
  }
}

function renderAll(data) {
  renderQuoteHeader(data.quote, data.live_toxicity, data.case_info, data.asset_stats, data.earnings_label);
  renderFillProbability(data.fill_probability);
  const srcEl = document.getElementById("chartSourceLabel");
  if (srcEl) srcEl.textContent = data.data_source;

  // Auto-sigma hint in Order Ticket
  const cal = data.simulation && data.simulation.calibration_info;
  const sigmaHint = document.getElementById("autoSigmaHint");
  if (sigmaHint && cal) {
    if (state.preset === "AUTO_SIGMA") {
      sigmaHint.innerHTML = `Auto-calibrated to <strong>${cal.vol_tier}</strong> volatility (${cal.annual_vol_pct}%/yr)${state.portfolioTightening < 0.98 ? ` · <strong>Portfolio Guard active</strong>` : ""}.`;
    } else {
      sigmaHint.innerHTML = `Profile <strong>${state.preset}</strong> active on ${data.symbol} (Realized vol ${cal.annual_vol_pct}%/yr).`;
    }
  }

  // 1. Gráfico de Velas y Volumen
  const dedupMap = new Map();
  (data.candles || []).forEach((c) => dedupMap.set(Number(c.timestamp), c));
  const sortedRaw = Array.from(dedupMap.values()).sort((a, b) => a.timestamp - b.timestamp);

  const candles = sortedRaw.map((c) => ({
    time: Number(c.timestamp),
    open: Number(c.open),
    high: Number(c.high),
    low: Number(c.low),
    close: Number(c.close),
  }));
  const volumes = sortedRaw.map((c) => ({
    time: Number(c.timestamp),
    value: Number(c.volume || 0),
    color: c.close >= c.open ? "rgba(0, 137, 76, 0.28)" : "rgba(217, 45, 32, 0.30)",
  }));

  state.chart.timeScale().applyOptions({ timeVisible: data.timeframe !== "1d", secondsVisible: false });
  state.candleSeries.setMarkers([]);
  state.candleSeries.setData(candles);
  state.volumeSeries.setData(volumes);
  state.chart.priceScale("right").applyOptions({ autoScale: true });
  state.chart.timeScale().fitContent();

  if (state.limitLine) state.candleSeries.removePriceLine(state.limitLine);
  state.limitLine = state.candleSeries.createPriceLine({
    price: data.effective_limit_price,
    color: "#111110",
    lineWidth: 1.5,
    lineStyle: LightweightCharts.LineStyle.Dashed,
    axisLabelVisible: true,
    title: `Limit $${data.effective_limit_price}`,
  });

  const sim = data.simulation;
  if (sim && sim.metric_likelihoods) {
    state.metricLikelihoods = sim.metric_likelihoods;
    refreshAllTicketGradients();
  }
  const untouched = document.getElementById("untouchedNotice");

  if (!sim.touched) {
    untouched.textContent = `${sim.message} Click any level on the chart to set your Limit Price within range.`;
    untouched.classList.remove("hidden");
    state.candleSeries.setMarkers([]);
    state.chart.timeScale().fitContent();
    return;
  }
  untouched.classList.add("hidden");

  // 2. Chart Markers
  const markers = [
    {
      time: sim.standard_order.fill_timestamp,
      position: "aboveBar",
      color: "#b91c1c",
      shape: "arrowDown",
      text: `Blind Limit $${sim.standard_order.fill_price}`,
    },
  ];
  (sim.chart_events || []).forEach((ev) => {
    const goodFill = ev.type === "SMART_FILL" || ev.type === "SMART_BOUNCE_FILL";
    markers.push({
      time: ev.timestamp,
      position: "belowBar",
      color: goodFill ? "#0f766e" : "#111110",
      shape: goodFill ? "arrowUp" : "circle",
      text: ev.label,
    });
  });
  markers.sort((a, b) => a.time - b.time);
  state.candleSeries.setMarkers(markers);
  state.chart.timeScale().fitContent();

  // 3. Microstructure Telemetry (Pro Mode) & OMS JSON
  const m = sim.metrics_at_touch;
  const setTxt = (id, txt) => {
    const el = document.getElementById(id);
    if (el) el.textContent = txt;
  };
  setTxt("mcVwap", `${m.vwap_distance_pct >= 0 ? "+" : ""}${m.vwap_distance_pct}%`);
  setTxt("mcAbsorb", `${Math.round((m.absorption_ratio || 0) * 100)}% wick`);
  setTxt("mcVpin", `${Math.round((m.vpin_lite || 0) * 100)}%`);
  setTxt("mcGap", `${m.opening_gap_pct}%`);
  setTxt("mcSpread", `${m.spread_bps} bps`);
  setTxt("mcImbal", `${m.order_book_imbalance >= 0 ? "+" : ""}${m.order_book_imbalance}`);
  setTxt("omsJsonPre", JSON.stringify(sim.b2b_webhook_payload, null, 2));
}

function renderFillProbability(fp) {
  if (!fp) return;
  const pct = Number(fp.smart_limit_prob_pct || 0);
  const pillCls = fp.tone === "green" ? "pill-green" : fp.tone === "amber" ? "pill-amber" : "pill-red";
  const barCol = fp.tone === "green" ? "#087f5b" : fp.tone === "amber" ? "#b45309" : "#c92a2a";

  const mainEl = document.getElementById("fpMainPct");
  mainEl.textContent = `${pct.toFixed(1)}% · ${fp.horizon_label}`;
  mainEl.className = `pill ${pillCls}`;

  const bar = document.getElementById("fpBarFill");
  bar.style.width = `${Math.min(100, Math.max(3, pct))}%`;
  bar.style.background = barCol;

  document.getElementById("fpTtfVal").textContent = fp.expected_time_to_fill || "--";
  const gSign = fp.gap_pct > 0 ? "+" : "";
  document.getElementById("fpGapVolLbl").textContent = `Gap ${gSign}${fp.gap_pct}% · Vol ${fp.realized_annual_vol_pct}%`;
  document.getElementById("fpTouchPct").textContent = `${fp.standard_limit_prob_pct}%`;
  document.getElementById("fpPassPct").textContent = `${fp.filter_pass_rate_pct}%`;

  if (fp.horizons) {
    document.getElementById("fpDayPct").textContent = `${fp.horizons.day_pct}%`;
    document.getElementById("fpWeekPct").textContent = `${fp.horizons.week_pct}%`;
    document.getElementById("fpMonthPct").textContent = `${fp.horizons.month_pct}%`;
  }

  const optBox = document.getElementById("fpOptimalBox");
  const opt = fp.optimal_price_suggestion;
  if (opt && opt.suggested_price) {
    state.lastOptimalPrice = opt.suggested_price;
    document.getElementById("fpOptimalMsg").textContent = opt.summary;
    document.getElementById("btnApplyOptimalPrice").textContent = `Use $${Number(opt.suggested_price).toFixed(2)}`;
    optBox.classList.remove("hidden");
  } else {
    state.lastOptimalPrice = null;
    optBox.classList.add("hidden");
  }

  document.getElementById("fpBottleneck").textContent = fp.bottleneck || "";
  if (fp.simulation_meta) {
    const sm = fp.simulation_meta;
    document.getElementById("fpMcMeta").textContent = `${sm.model} (${sm.paths} paths) · ${sm.tail_regime} · Correlation drag: -${sm.correlation_drag_pct}%`;
  }
}

async function placeLiveOrder() {
  const limitPrice = parseFloat(document.getElementById("inputLimitPrice").value || "0");
  const qty = parseFloat(document.getElementById("inputQty").value || "10");
  if (limitPrice <= 0) return;

  const resp = await fetch("/api/v1/orders", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      symbol: state.symbol,
      side: state.side,
      quantity: qty,
      order_type: state.protectionEnabled ? "SMART_LIMIT" : "LIMIT",
      limit_price: limitPrice,
      time_in_force: document.getElementById("selectTif").value,
      outside_rth: document.getElementById("selectRth").value === "Yes",
      protection_enabled: state.protectionEnabled,
      protection_mode: state.protectionMode,
      preset: state.preset,
      rules: getRulesPayload(),
    }),
  });
  const data = await resp.json();
  renderOrdersTable(data.orders || []);

  const toast = document.getElementById("orderConfirmToast");
  toast.textContent = `Order ${data.order.order_id} submitted: ${data.order.side} ${data.order.quantity} ${data.order.symbol} @ $${data.order.limit_price} (${data.order.protection_mode}).`;
  toast.classList.remove("hidden");
  setTimeout(() => toast.classList.add("hidden"), 5000);
}

async function loadActiveOrders() {
  const resp = await fetch("/api/v1/orders");
  const data = await resp.json();
  renderOrdersTable(data.orders || []);
}

function renderOrdersTable(orders) {
  document.getElementById("ordersCountBadge").textContent = orders.length;
  const wrap = document.getElementById("ordersTableWrap");
  if (!orders.length) {
    wrap.innerHTML = `<p class="empty-state">No working orders yet. Configure the Order Ticket on the right and click <strong>Buy Order</strong>.</p>`;
    return;
  }
  wrap.innerHTML = `
    <table class="orders-table">
      <thead>
        <tr>
          <th>ID</th><th>Asset</th><th>Type</th><th>Qty</th><th>Limit Price</th><th>ShieldOrder Mode</th><th>Live Status</th><th></th>
        </tr>
      </thead>
      <tbody>
        ${orders
          .map(
            (o) => `
          <tr>
            <td><code>${o.order_id}</code></td>
            <td><strong>${o.symbol}</strong> (${o.side})</td>
            <td>${o.order_type}</td>
            <td>${o.quantity}</td>
            <td><strong>$${Number(o.limit_price).toFixed(2)}</strong></td>
            <td>${o.protection_enabled ? `${o.protection_mode} (${o.preset})` : "Unprotected"}</td>
            <td><span class="pill ${o.status === "BLOCKED_BY_SHIELD" ? "pill-red" : "pill-green"}">${o.status_note}</span></td>
            <td><button class="ib-btn-outline-sm" onclick="cancelLiveOrder('${o.order_id}')">Cancel</button></td>
          </tr>`
          )
          .join("")}
      </tbody>
    </table>`;
}

window.cancelLiveOrder = async function (orderId) {
  const resp = await fetch(`/api/v1/orders/${orderId}`, { method: "DELETE" });
  const data = await resp.json();
  renderOrdersTable(data.orders || []);
};

async function runCopilot() {
  const prompt = document.getElementById("txtCopilot").value.trim();
  if (!prompt) return;
  const btn = document.getElementById("btnRunCopilot");
  btn.textContent = "Analyzing...";
  btn.disabled = true;

  try {
    const resp = await fetch("/api/v1/ai/copilot", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        prompt,
        default_limit_price: parseFloat(document.getElementById("inputLimitPrice").value || "0"),
        gemini_api_key: state.geminiKey || null,
      }),
    });
    const parsed = await resp.json();
    if (parsed.limit_price) document.getElementById("inputLimitPrice").value = Number(parsed.limit_price).toFixed(2);
    state.protectionMode = parsed.protection_mode || "ADAPTIVE_AUTO";
    state.preset = "CUSTOM";
    syncModeButtons();
    syncPresetButtons();
    syncSlidersFromRules(parsed);

    const msg = document.getElementById("copilotMsg");
    msg.textContent = parsed.assistant_summary;
    msg.classList.remove("hidden");
    updateEstTotal();
    await loadMarketAndSimulate(false);
  } finally {
    btn.textContent = "Translate to Parameters";
    btn.disabled = false;
  }
}

// ============================================================
// MÓDULO PRE-TRADE: CARTERA & PERFIL + ACOPLAMIENTO PROTECCIÓN
// ============================================================
const ALL_SECTORS = ["Technology", "Semiconductors", "Healthcare", "Financials", "Consumer Defensive", "Consumer Cyclical", "Energy", "Crypto"];

let impactDebounceTimer = null;
function scheduleImpactRefresh() {
  clearTimeout(impactDebounceTimer);
  impactDebounceTimer = setTimeout(refreshPortfolioImpact, 220);
}

async function loadPortfolioState() {
  const resp = await fetch("/api/v1/portfolio");
  const data = await resp.json();
  state.portfolio = data.portfolio;
  syncProfileControlsFromState();
}

async function savePortfolioAndRefresh() {
  if (!state.portfolio) return;
  await fetch("/api/v1/portfolio", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(state.portfolio),
  });
  await refreshPortfolioImpact();
}

function syncProfileControlsFromState() {
  if (!state.portfolio) return;
  const p = state.portfolio.profile;
  document.getElementById("pfRisk").value = p.risk_tolerance;
  document.getElementById("pfHorizon").value = p.time_horizon;
  document.getElementById("pfStyle").value = p.investment_style;
  document.getElementById("pfTargetRet").value = p.target_annual_return_pct;
  document.getElementById("lblPfTargetRet").textContent = `${Number(p.target_annual_return_pct).toFixed(1)}%`;
  document.getElementById("pfMaxPos").value = p.max_single_position_pct;
  document.getElementById("lblPfMaxPos").textContent = `${Math.round(p.max_single_position_pct)}%`;
  document.getElementById("pfMaxSec").value = p.max_sector_weight_pct;
  document.getElementById("lblPfMaxSec").textContent = `${Math.round(p.max_sector_weight_pct)}%`;
  const maxVolVal = p.max_portfolio_volatility_pct !== undefined ? p.max_portfolio_volatility_pct : 18.5;
  const maxDdVal = p.max_drawdown_tolerance_pct !== undefined ? p.max_drawdown_tolerance_pct : 15.0;
  const volEl = document.getElementById("pfMaxVol");
  const ddEl = document.getElementById("pfMaxDd");
  if (volEl) {
    volEl.value = maxVolVal;
    document.getElementById("lblPfMaxVol").textContent = `${Number(maxVolVal).toFixed(1)}%`;
  }
  if (ddEl) {
    ddEl.value = maxDdVal;
    document.getElementById("lblPfMaxDd").textContent = `${Math.round(maxDdVal)}%`;
  }
  document.getElementById("pfCashInput").value = Math.round(state.portfolio.cash_usd);
  document.querySelectorAll("#advisorProfileSeg .adv-prof-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.risk === p.risk_tolerance);
  });

  const chipsWrap = document.getElementById("pfSectorsChips");
  chipsWrap.innerHTML = ALL_SECTORS.map((sec) => {
    const active = (p.preferred_sectors || []).includes(sec);
    return `<button type="button" class="sec-chip ${active ? "active" : ""}" data-sec="${sec}">${sec}</button>`;
  }).join("");

  chipsWrap.querySelectorAll(".sec-chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sec = btn.dataset.sec;
      const list = state.portfolio.profile.preferred_sectors || [];
      state.portfolio.profile.preferred_sectors = list.includes(sec) ? list.filter((s) => s !== sec) : [...list, sec];
      btn.classList.toggle("active");
      savePortfolioAndRefresh();
    });
  });
}

function bindPortfolioEvents() {
  const onProfileChange = () => {
    if (!state.portfolio) return;
    const p = state.portfolio.profile;
    p.risk_tolerance = document.getElementById("pfRisk").value;
    p.time_horizon = document.getElementById("pfHorizon").value;
    p.investment_style = document.getElementById("pfStyle").value;
    p.target_annual_return_pct = parseFloat(document.getElementById("pfTargetRet").value);
    p.max_single_position_pct = parseFloat(document.getElementById("pfMaxPos").value);
    p.max_sector_weight_pct = parseFloat(document.getElementById("pfMaxSec").value);
    if (document.getElementById("pfMaxVol")) {
      p.max_portfolio_volatility_pct = parseFloat(document.getElementById("pfMaxVol").value);
      document.getElementById("lblPfMaxVol").textContent = `${p.max_portfolio_volatility_pct.toFixed(1)}%`;
    }
    if (document.getElementById("pfMaxDd")) {
      p.max_drawdown_tolerance_pct = parseFloat(document.getElementById("pfMaxDd").value);
      document.getElementById("lblPfMaxDd").textContent = `${Math.round(p.max_drawdown_tolerance_pct)}%`;
    }
    document.getElementById("lblPfTargetRet").textContent = `${p.target_annual_return_pct.toFixed(1)}%`;
    document.getElementById("lblPfMaxPos").textContent = `${Math.round(p.max_single_position_pct)}%`;
    document.getElementById("lblPfMaxSec").textContent = `${Math.round(p.max_sector_weight_pct)}%`;
    document.querySelectorAll("#advisorProfileSeg .adv-prof-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.risk === p.risk_tolerance);
    });
    savePortfolioAndRefresh();
  };

  ["pfRisk", "pfHorizon", "pfStyle"].forEach((id) => document.getElementById(id).addEventListener("change", onProfileChange));
  ["pfTargetRet", "pfMaxPos", "pfMaxSec", "pfMaxVol", "pfMaxDd"].forEach((id) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("input", () => {
      document.getElementById("lblPfTargetRet").textContent = `${parseFloat(document.getElementById("pfTargetRet").value).toFixed(1)}%`;
      document.getElementById("lblPfMaxPos").textContent = `${Math.round(parseFloat(document.getElementById("pfMaxPos").value))}%`;
      document.getElementById("lblPfMaxSec").textContent = `${Math.round(parseFloat(document.getElementById("pfMaxSec").value))}%`;
      if (document.getElementById("pfMaxVol")) {
        document.getElementById("lblPfMaxVol").textContent = `${parseFloat(document.getElementById("pfMaxVol").value).toFixed(1)}%`;
      }
      if (document.getElementById("pfMaxDd")) {
        document.getElementById("lblPfMaxDd").textContent = `${Math.round(parseFloat(document.getElementById("pfMaxDd").value))}%`;
      }
    });
    el.addEventListener("change", onProfileChange);
  });

  document.getElementById("pfCashInput").addEventListener("change", (e) => {
    if (!state.portfolio) return;
    state.portfolio.cash_usd = Math.max(0, parseFloat(e.target.value || "0"));
    savePortfolioAndRefresh();
  });

  document.getElementById("btnAddHolding").addEventListener("click", () => {
    if (!state.portfolio) return;
    const sym = document.getElementById("addHoldSym").value.trim().toUpperCase();
    const shares = parseFloat(document.getElementById("addHoldShares").value || "0");
    const price = parseFloat(document.getElementById("addHoldPrice").value || "0");
    if (!sym || shares <= 0 || price <= 0) return;
    const existing = state.portfolio.holdings.find((h) => h.symbol.toUpperCase() === sym);
    if (existing) {
      existing.shares += shares;
      existing.price = price;
    } else {
      state.portfolio.holdings.push({ symbol: sym, shares, price });
    }
    document.getElementById("addHoldSym").value = "";
    savePortfolioAndRefresh();
  });

  // Aplicar en 1 clic la receta completa del Asesor al Order Ticket (Tipo, Modo, Cantidad, Limit Price, TIF y 5 métricas)
  const applyAdvisorRecipe = (includePriceAndTif = true) => {
    if (!state.lastImpact) return;
    const adv = state.lastImpact.order_advisor;
    if (!adv) return;

    document.getElementById("inputQty").value = adv.recommended_qty;
    if (includePriceAndTif && adv.recommended_limit_price > 0) {
      document.getElementById("inputLimitPrice").value = Number(adv.recommended_limit_price).toFixed(2);
    }
    if (includePriceAndTif && adv.recommended_tif) {
      document.getElementById("selectTif").value = adv.recommended_tif;
    }

    state.protectionEnabled = true;
    document.getElementById("chkShieldEnabled").checked = true;
    document.getElementById("selectOrderType").value = "SMART_LIMIT";
    document.getElementById("shieldControlsBody").classList.remove("hidden");

    state.protectionMode = adv.recommended_mode;
    state.preset = "CUSTOM";
    syncModeButtons();
    syncPresetButtons();

    if (adv.recommended_rules) {
      syncSlidersFromRules(adv.recommended_rules);
      refreshAllTicketGradients();
    }

    // Asegurar las 5 métricas activas para la receta aplicada
    ["velocity", "rvol", "atr", "rsi", "divergence"].forEach((k) => {
      state.enabledMetrics[k] = true;
      const chk = document.querySelector(`.t-m-toggle[data-key="${k}"]`);
      if (chk) chk.checked = true;
      const item = chk ? chk.closest(".sl-item") : null;
      if (item) {
        item.classList.remove("sl-disabled");
        const rng = item.querySelector("input[type='range']");
        if (rng) rng.disabled = false;
      }
    });

    updateEstTotal();
    updateLiveDynamicPortfolioCharts();

    const toast = document.getElementById("advAppliedToast");
    if (toast) {
      toast.classList.remove("hidden");
      setTimeout(() => toast.classList.add("hidden"), 4500);
    }
    const box = document.getElementById("shieldPluginBox");
    if (box) {
      box.classList.remove("focus-pulse");
      void box.offsetWidth;
      box.classList.add("focus-pulse");
    }
    loadMarketAndSimulate(false);
  };

  const btnAdv = document.getElementById("btnApplyAdvisorRecipe");
  if (btnAdv) {
    btnAdv.addEventListener("click", () => {
      applyAdvisorRecipe(true);
      closeProfileModal();
      activateSubtab("viewQuote");
    });
  }
  document.getElementById("btnApplyOptimalTicket").addEventListener("click", () => {
    applyAdvisorRecipe(true);
    closePreTradePopup();
  });
  document.getElementById("btnApplyOptimalFull").addEventListener("click", () => {
    applyAdvisorRecipe(true);
    activateSubtab("viewQuote");
  });
  const btnDarkApply = document.getElementById("btnDarkApplyRecipe");
  if (btnDarkApply) {
    btnDarkApply.addEventListener("click", () => {
      applyAdvisorRecipe(true);
      activateSubtab("viewQuote");
    });
  }
}

async function refreshPortfolioImpact() {
  const limitPrice = parseFloat(document.getElementById("inputLimitPrice").value || "0");
  const qty = parseFloat(document.getElementById("inputQty").value || "1");
  if (limitPrice <= 0 || qty <= 0) return;

  try {
    const resp = await fetch("/api/v1/portfolio/impact", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        symbol: state.symbol,
        side: state.side,
        quantity: qty,
        limit_price: limitPrice,
        current_market_price: state.lastMarketPrice > 0 ? state.lastMarketPrice : limitPrice,
        shield_protection_index: computeShieldProtectionIndex(),
        earnings_window_active: state.lastEarningsActive,
        portfolio: state.portfolio,
        live_asset_vol_pct: state.lastAssetStats ? state.lastAssetStats.annual_vol_pct : null,
        live_asset_beta: state.lastAssetStats ? state.lastAssetStats.empirical_beta : null,
      }),
    });
    if (!resp.ok) return;
    const imp = await resp.json();
    state.lastImpact = imp;
    renderPortfolioImpact(imp);
  } catch (e) {}
}

// ============================================================
// 4 GRÁFICOS DINÁMICOS DE CARTERA CON BANDAS DE UMBRALES (SVG)
// ============================================================
function computeShieldProtectionIndex() {
  if (!state.protectionEnabled) return 0.0;
  const rules = getRulesPayload();
  const modeBonus = {
    ADAPTIVE_AUTO: 0.94,
    INVALIDATE: 1.0,
    SMART_TRANCHES: 0.90,
    TRAILING_FLOOR: 0.88,
    REQUIRE_CONFIRMATION: 0.90,
    WAIT_FOR_BOUNCE: 0.86,
  }[state.protectionMode] || 0.85;

  // Cuanto más estrictas las reglas activas (mayor probabilidad de activarse ante caídas bruscas), mayor protección de cola
  const activeProbs = [];
  if (state.enabledMetrics.velocity) activeProbs.push(evalLiveMetricProb("velocity", rules.max_drop_pct).prob / 100.0);
  if (state.enabledMetrics.rvol) activeProbs.push(evalLiveMetricProb("rvol", rules.max_rvol).prob / 100.0);
  if (state.enabledMetrics.atr) activeProbs.push(evalLiveMetricProb("atr", rules.max_atr_multiple).prob / 100.0);
  if (state.enabledMetrics.rsi) activeProbs.push(evalLiveMetricProb("rsi", rules.min_rsi).prob / 100.0);
  if (state.enabledMetrics.divergence) activeProbs.push(evalLiveMetricProb("divergence", rules.max_benchmark_divergence_pct).prob / 100.0);

  if (!activeProbs.length) return 0.05;
  const avgStrictness = activeProbs.reduce((a, b) => a + b, 0) / activeProbs.length;
  const coverage = Math.min(1.0, activeProbs.length / 5.0);
  return Math.max(0.05, Math.min(1.0, Number((avgStrictness * coverage * modeBonus * 1.35).toFixed(3))));
}

function buildLiveDynamicBandsFromState() {
  const imp = state.lastImpact;
  if (!imp || !imp.dynamic_bands) return null;

  const limitPrice = parseFloat(document.getElementById("inputLimitPrice").value || String(imp.limit_price));
  const qty = parseFloat(document.getElementById("inputQty").value || String(imp.quantity));
  if (!(limitPrice > 0) || !(qty > 0)) return imp.dynamic_bands;

  const mktPx = state.lastMarketPrice > 0 ? state.lastMarketPrice : limitPrice;
  const isBuy = state.side === "BUY";
  const rawDisc = isBuy ? ((mktPx - limitPrice) / mktPx) * 100.0 : ((limitPrice - mktPx) / mktPx) * 100.0;
  const entryDiscountPct = Math.max(-8.0, Math.min(15.0, rawDisc));
  const shieldIdx = computeShieldProtectionIndex();

  const b = imp.before;
  const baseAfter = imp.after;
  const nav = Math.max(1.0, b.total_nav_usd);
  const oldVal = imp.quantity * imp.limit_price;
  const newVal = qty * limitPrice;
  const deltaWeight = ((newVal - oldVal) / nav) * 100.0 * (isBuy ? 1 : -1);

  const afterWeight = Math.max(0.0, Math.min(95.0, imp.deltas.symbol_weight_after_pct + deltaWeight));
  const posShare = Math.max(0.02, afterWeight / 100.0);
  const scaleRatio = Math.max(0.2, Math.min(3.0, newVal / Math.max(1.0, oldVal)));

  const baseDeltaRet = baseAfter.expected_return_pct - b.expected_return_pct;
  const baseDeltaVol = baseAfter.volatility_pct - b.volatility_pct;
  const baseDeltaBeta = baseAfter.beta - b.beta;

  const entryRetBoost = (entryDiscountPct * 0.35 + shieldIdx * 1.45) * posShare;
  const tailVolRelief = (shieldIdx * 3.8 + Math.max(0.0, entryDiscountPct) * 0.14) * posShare;
  const tailBetaRelief = (shieldIdx * 0.16 + Math.max(0.0, entryDiscountPct) * 0.008) * posShare;

  const adjRet = Number((b.expected_return_pct + baseDeltaRet * scaleRatio + entryRetBoost).toFixed(2));
  const adjVol = Number(Math.max(2.0, b.volatility_pct + baseDeltaVol * scaleRatio - tailVolRelief).toFixed(2));
  const adjBeta = Number(Math.max(0.1, b.beta + baseDeltaBeta * scaleRatio - tailBetaRelief).toFixed(2));

  const tSteps = [0.0, 0.25, 0.5, 0.75, 1.0];
  const bandRelax = 1.28 - 0.56 * shieldIdx;
  const assetVol = imp.asset_vol || 30.0;
  const driftW = ((imp.asset_exp_ret || 12.0) - adjRet) / 100.0;

  const wProj = [], wLo = [], wHi = [];
  const rBase = [], rProj = [], rLo = [], rHi = [];
  const bProj = [], bLo = [], bHi = [];
  const vProj = [], vLo = [], vHi = [];

  tSteps.forEach((t) => {
    // 1. Peso
    const wm = afterWeight * (1.0 + driftW * t * 0.55);
    const wsp = Math.max(0.35, afterWeight * (assetVol / 100.0) * Math.sqrt(Math.max(0.04, t)) * 0.38 * bandRelax);
    wProj.push(Number(wm.toFixed(2)));
    wLo.push(Number(Math.max(0, wm - wsp).toFixed(2)));
    wHi.push(Number(Math.min(100, wm + wsp).toFixed(2)));

    // 2. Rentabilidad Esperada
    const rb = b.expected_return_pct * (0.35 + 0.65 * t);
    const rp = adjRet * (0.35 + 0.65 * t);
    const upR = Math.max(0.4, adjVol * 0.28 * Math.sqrt(Math.max(0.05, t)));
    const dnR = Math.max(0.4, adjVol * 0.34 * Math.sqrt(Math.max(0.05, t)) * bandRelax);
    rBase.push(Number(rb.toFixed(2)));
    rProj.push(Number(rp.toFixed(2)));
    rLo.push(Number((rp - dnR).toFixed(2)));
    rHi.push(Number((rp + upR).toFixed(2)));

    // 3. Beta
    const bm = b.beta + (adjBeta - b.beta) * (0.55 + 0.45 * t);
    const bsp = Math.max(0.03, (0.05 + 0.14 * posShare) * Math.sqrt(Math.max(0.08, t)) * bandRelax);
    bProj.push(Number(bm.toFixed(2)));
    bLo.push(Number(Math.max(0.1, bm - bsp * 0.85).toFixed(2)));
    bHi.push(Number((bm + bsp).toFixed(2)));

    // 4. Volatilidad
    const vm = b.volatility_pct + (adjVol - b.volatility_pct) * (0.55 + 0.45 * t);
    const vDn = Math.max(0.4, adjVol * 0.11 * Math.sqrt(Math.max(0.08, t)));
    const vUp = Math.max(0.5, adjVol * 0.16 * Math.sqrt(Math.max(0.08, t)) * bandRelax);
    vProj.push(Number(vm.toFixed(2)));
    vLo.push(Number(Math.max(1.0, vm - vDn).toFixed(2)));
    vHi.push(Number((vm + vUp).toFixed(2)));
  });

  const src = imp.dynamic_bands;
  return {
    horizons: src.horizons,
    entry_discount_pct: Number(entryDiscountPct.toFixed(2)),
    shield_protection_index: shieldIdx,
    adjusted_after: { expected_return_pct: adjRet, volatility_pct: adjVol, beta: adjBeta, weight_pct: Number(afterWeight.toFixed(1)) },
    weight: { ...src.weight, projected: wProj, band_low: wLo, band_high: wHi },
    expected_return: { ...src.expected_return, baseline: rBase, projected: rProj, band_low: rLo, band_high: rHi },
    beta: { ...src.beta, projected: bProj, band_low: bLo, band_high: bHi },
    volatility: { ...src.volatility, projected: vProj, band_low: vLo, band_high: vHi },
  };
}

// Smooth Catmull-Rom Cubic Bezier path helper for institutional-grade SVG curves
function smoothSplinePath(pts) {
  if (!pts.length) return "";
  if (pts.length === 1) return `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
  let d = `M${pts[0][0].toFixed(1)},${pts[0][1].toFixed(1)}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[Math.max(0, i - 1)];
    const p1 = pts[i];
    const p2 = pts[i + 1];
    const p3 = pts[Math.min(pts.length - 1, i + 2)];
    const cp1x = p1[0] + (p2[0] - p0[0]) / 6;
    const cp1y = p1[1] + (p2[1] - p0[1]) / 6;
    const cp2x = p2[0] - (p3[0] - p1[0]) / 6;
    const cp2y = p2[1] - (p3[1] - p1[1]) / 6;
    d += ` C${cp1x.toFixed(1)},${cp1y.toFixed(1)} ${cp2x.toFixed(1)},${cp2y.toFixed(1)} ${p2[0].toFixed(1)},${p2[1].toFixed(1)}`;
  }
  return d;
}

function smoothBandAreaPath(hiPts, loPts) {
  if (!hiPts.length || !loPts.length) return "";
  const topD = smoothSplinePath(hiPts);
  const revLo = loPts.slice().reverse();
  const botStart = ` L${revLo[0][0].toFixed(1)},${revLo[0][1].toFixed(1)}`;
  let botRest = "";
  for (let i = 0; i < revLo.length - 1; i++) {
    const p0 = revLo[Math.max(0, i - 1)];
    const p1 = revLo[i];
    const p2 = revLo[i + 1];
    const p3 = revLo[Math.min(revLo.length - 1, i + 2)];
    const cp1x = p1[0] + (p2[0] - p0[0]) / 6;
    const cp1y = p1[1] + (p2[1] - p0[1]) / 6;
    const cp2x = p2[0] - (p3[0] - p1[0]) / 6;
    const cp2y = p2[1] - (p3[1] - p1[1]) / 6;
    botRest += ` C${cp1x.toFixed(1)},${cp1y.toFixed(1)} ${cp2x.toFixed(1)},${cp2y.toFixed(1)} ${p2[0].toFixed(1)},${p2[1].toFixed(1)}`;
  }
  return `${topD}${botStart}${botRest} Z`;
}

function renderSingleBandChartCard(chartKey, series, horizons, highlightKey, uidPrefix = "pf") {
  const W = 380;
  const H = 136;
  const padL = 40;
  const padR = 16;
  const padT = 18;
  const padB = 22;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  // Build outer P5-P95 envelope around the P15-P85 core band for institutional depth
  const outerHi = series.band_high.map((v, i) => v + (v - series.projected[i]) * 0.42);
  const outerLo = series.band_low.map((v, i) => Math.max(0, v - (series.projected[i] - v) * 0.42));

  const allVals = [
    ...series.baseline,
    ...series.projected,
    ...outerLo,
    ...outerHi,
    series.threshold,
  ];
  const rawMin = Math.min(...allVals);
  const rawMax = Math.max(...allVals);
  const span = Math.max(0.3, rawMax - rawMin);
  const yMin = rawMin - span * 0.14;
  const yMax = rawMax + span * 0.16;

  const xAt = (i) => padL + (i / Math.max(1, horizons.length - 1)) * plotW;
  const yAt = (v) => padT + (1 - (v - yMin) / Math.max(1e-6, yMax - yMin)) * plotH;

  const baseEnd = series.baseline[series.baseline.length - 1];
  const endVal = series.projected[series.projected.length - 1];
  const endLo = series.band_low[series.band_low.length - 1];
  const endHi = series.band_high[series.band_high.length - 1];
  const deltaVal = endVal - baseEnd;

  const isMaxCap = series.threshold_dir === "max";
  const breached = isMaxCap ? endVal > series.threshold : endVal < series.threshold;
  const bandTouchesCap = isMaxCap ? endHi > series.threshold : endLo < series.threshold;

  const strokeCol = breached ? "#b91c1c" : "#0f766e";
  const gradMain = breached ? "#b91c1c" : "#0f766e";
  const pillCls = breached ? "zone-red" : bandTouchesCap ? "zone-amber" : "zone-green";
  const deltaCls = Math.abs(deltaVal) < 0.01 ? "neu" : (isMaxCap ? (deltaVal <= 0 ? "pos" : breached ? "neg" : "neu") : (deltaVal >= 0 ? "pos" : "neg"));

  const thY = yAt(series.threshold);
  const thLineCol = isMaxCap ? "#b91c1c" : "#0f766e";

  const ptsOuterHi = outerHi.map((v, i) => [xAt(i), yAt(v)]);
  const ptsOuterLo = outerLo.map((v, i) => [xAt(i), yAt(v)]);
  const ptsCoreHi = series.band_high.map((v, i) => [xAt(i), yAt(v)]);
  const ptsCoreLo = series.band_low.map((v, i) => [xAt(i), yAt(v)]);
  const ptsBase = series.baseline.map((v, i) => [xAt(i), yAt(v)]);
  const ptsProj = series.projected.map((v, i) => [xAt(i), yAt(v)]);

  const gid = `g_${uidPrefix}_${chartKey}`;
  const yTicks = [yMin + (yMax - yMin) * 0.16, (yMin + yMax) / 2, yMax - (yMax - yMin) * 0.14];
  const fmtV = (v) => (series.unit === "%" ? `${v.toFixed(1)}%` : v.toFixed(2));
  const fmtDelta = (d) => `${d >= 0 ? "+" : ""}${series.unit === "%" ? d.toFixed(1) + "%" : d.toFixed(2)}`;

  const hlCls = highlightKey === chartKey ? "chart-highlight" : "";
  const statusTxt = isMaxCap
    ? breached
      ? `Exceeds ${series.threshold_label}`
      : `Within ${series.threshold_label}`
    : breached
      ? `Below ${series.threshold_label}`
      : `Meets ${series.threshold_label}`;

  const endPt = ptsProj[ptsProj.length - 1];
  const thPillW = Math.max(58, series.threshold_label.length * 6.2 + 14);
  const thPillY = Math.max(padT + 2, Math.min(H - padB - 18, thY - 9));

  return `
    <div class="pf-band-card ${hlCls}" data-chart-key="${chartKey}">
      <div class="pf-band-head">
        <span class="pf-band-title">${series.title}</span>
        <span class="pf-band-range-pill ${pillCls}">12M Band ${fmtV(endLo)}–${fmtV(endHi)}</span>
      </div>
      <div class="pf-band-metric-row">
        <div class="pf-band-big-wrap">
          <strong class="pf-band-big">${fmtV(endVal)}</strong>
          <span class="pf-band-delta ${deltaCls}">${fmtDelta(deltaVal)}</span>
        </div>
        <span class="pf-band-range-pill ${pillCls}">${statusTxt}</span>
      </div>
      <svg class="pf-band-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="${series.title}">
        <defs>
          <linearGradient id="${gid}_core" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="${gradMain}" stop-opacity="0.24"/>
            <stop offset="100%" stop-color="${gradMain}" stop-opacity="0.03"/>
          </linearGradient>
          <linearGradient id="${gid}_outer" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="${gradMain}" stop-opacity="0.09"/>
            <stop offset="100%" stop-color="${gradMain}" stop-opacity="0.01"/>
          </linearGradient>
          <linearGradient id="${gid}_zone" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="${thLineCol}" stop-opacity="0.09"/>
            <stop offset="100%" stop-color="${thLineCol}" stop-opacity="0.01"/>
          </linearGradient>
        </defs>

        <rect x="${padL}" y="${padT}" width="${plotW}" height="${Math.max(0, thY - padT).toFixed(1)}" fill="url(#${gid}_zone)" rx="3"/>

        ${yTicks
          .map((tv) => {
            const ty = yAt(tv).toFixed(1);
            return `
              <line x1="${padL}" y1="${ty}" x2="${W - padR}" y2="${ty}" stroke="#f0ede6" stroke-width="1" />
              <text x="${padL - 7}" y="${(Number(ty) + 3).toFixed(1)}" text-anchor="end" font-size="9" fill="#8b877d" font-family="JetBrains Mono,monospace">${fmtV(tv)}</text>`;
          })
          .join("")}

        <!-- Outer P5-P95 & Core P15-P85 Smooth Gradient Cones -->
        <path d="${smoothBandAreaPath(ptsOuterHi, ptsOuterLo)}" fill="url(#${gid}_outer)" />
        <path d="${smoothBandAreaPath(ptsCoreHi, ptsCoreLo)}" fill="url(#${gid}_core)" />
        <path d="${smoothSplinePath(ptsCoreHi)}" fill="none" stroke="${strokeCol}" stroke-opacity="0.22" stroke-width="1" />
        <path d="${smoothSplinePath(ptsCoreLo)}" fill="none" stroke="${strokeCol}" stroke-opacity="0.22" stroke-width="1" />

        <!-- Baseline Curve -->
        <path d="${smoothSplinePath(ptsBase)}" fill="none" stroke="#a8a29e" stroke-width="1.35" stroke-dasharray="4 3" />

        <!-- Mandate Threshold Line + Crisp Pill Label (Left-anchored so it never overlaps 12M terminal spline) -->
        <line x1="${(padL + thPillW + 8).toFixed(1)}" y1="${thY.toFixed(1)}" x2="${(W - padR).toFixed(1)}" y2="${thY.toFixed(1)}" stroke="${thLineCol}" stroke-opacity="0.65" stroke-width="1.15" stroke-dasharray="3 3" />
        <rect x="${(padL + 2).toFixed(1)}" y="${thPillY.toFixed(1)}" width="${thPillW.toFixed(1)}" height="17" rx="8.5" fill="#ffffff" stroke="${thLineCol}" stroke-opacity="0.45" stroke-width="1"/>
        <text x="${(padL + 2 + thPillW / 2).toFixed(1)}" y="${(thPillY + 11.5).toFixed(1)}" text-anchor="middle" font-size="8.5" font-weight="600" fill="${thLineCol}" font-family="JetBrains Mono,monospace">${series.threshold_label}</text>

        <!-- Primary Smooth Projected Spline -->
        <path d="${smoothSplinePath(ptsProj)}" fill="none" stroke="${strokeCol}" stroke-width="2.4" stroke-linecap="round" />

        <!-- Single Glowing Terminal Anchor at 12M + Interactive Invisible Hover Nodes -->
        <circle cx="${endPt[0].toFixed(1)}" cy="${endPt[1].toFixed(1)}" r="8" fill="${strokeCol}" fill-opacity="0.14"/>
        <circle cx="${endPt[0].toFixed(1)}" cy="${endPt[1].toFixed(1)}" r="4" fill="${strokeCol}" stroke="#ffffff" stroke-width="2"/>
        ${ptsProj
          .map(
            (pt, i) =>
              `<circle cx="${pt[0].toFixed(1)}" cy="${pt[1].toFixed(1)}" r="8" fill="transparent"><title>${horizons[i]}: ${fmtV(series.projected[i])} (P15–P85: ${fmtV(series.band_low[i])} – ${fmtV(series.band_high[i])})</title></circle>`
          )
          .join("")}

        ${horizons
          .map(
            (lbl, i) =>
              `<text x="${xAt(i).toFixed(1)}" y="${H - 5}" text-anchor="middle" font-size="9" fill="${i === horizons.length - 1 ? "#111110" : "#8b877d"}" font-weight="${i === horizons.length - 1 ? "600" : "500"}" font-family="JetBrains Mono,monospace">${lbl}</text>`
          )
          .join("")}
      </svg>
      <div class="pf-band-foot">
        <span>Baseline <strong>${fmtV(baseEnd)}</strong> &rarr; Projected <strong style="color:${strokeCol}">${fmtV(endVal)}</strong></span>
        <span>P15–P85 Stochastic</span>
      </div>
    </div>`;
}

function renderDynamicBandCharts(bands, highlightKey = null) {
  if (!bands) return;
  const keys = ["weight", "expected_return", "beta", "volatility"];
  const horizons = bands.horizons || ["Today", "3M", "6M", "9M", "12M"];
  const ticketWrap = document.getElementById("ticketDynamicCharts");
  if (ticketWrap) {
    ticketWrap.innerHTML = keys
      .map((k) => (bands[k] ? renderSingleBandChartCard(k, bands[k], horizons, highlightKey, "pop") : ""))
      .join("");
  }
  const pfWrap = document.getElementById("pfDynamicCharts");
  if (pfWrap) {
    pfWrap.innerHTML = keys
      .map((k) => (bands[k] ? renderSingleBandChartCard(k, bands[k], horizons, highlightKey, "pf") : ""))
      .join("");
  }
}

function updateLiveDynamicPortfolioCharts(highlightKey = null) {
  const liveBands = buildLiveDynamicBandsFromState();
  if (!liveBands) return;
  renderDynamicBandCharts(liveBands, highlightKey);

  const imp = state.lastImpact;
  if (imp && liveBands.adjusted_after) {
    renderPreTradeInstitutionalCharts(imp, liveBands);
    const b = imp.before;
    const adj = liveBands.adjusted_after;
    const dRet = Number((adj.expected_return_pct - b.expected_return_pct).toFixed(2));
    const rSign = dRet >= 0 ? "+" : "";
    document.getElementById("tiWeightVal").textContent = `${imp.deltas.symbol_weight_before_pct.toFixed(1)}% → ${adj.weight_pct.toFixed(1)}%`;
    document.getElementById("tiRetVal").textContent = `${b.expected_return_pct}% → ${adj.expected_return_pct}% (${rSign}${dRet}%)`;
    document.getElementById("tiBetaVal").textContent = `${b.beta.toFixed(2)} → ${adj.beta.toFixed(2)}`;
    document.getElementById("tiVolVal").textContent = `${b.volatility_pct}% → ${adj.volatility_pct}%`;
    const ptSub = document.getElementById("ptModalSub");
    if (ptSub) {
      const qLive = parseFloat(document.getElementById("inputQty").value || String(imp.quantity));
      const pLive = parseFloat(document.getElementById("inputLimitPrice").value || String(imp.limit_price));
      ptSub.textContent = `${state.side} ${qLive} ${state.symbol} @ $${pLive.toFixed(2)} (~$${Math.round(qLive * pLive).toLocaleString("en-US")}) · Drag quantity, price or velocity to update bands live`;
    }
  }
}

function renderQuantImpactVisualCards(imp) {
  const wrap = document.getElementById("pfQuantVisualCards");
  if (!wrap || !imp) return;
  const b = imp.before;
  const a = imp.after;
  const d = imp.deltas;
  const p = imp.profile_used || {};

  const fitBadge = document.getElementById("pfQuantFitBadge");
  if (fitBadge) {
    fitBadge.textContent = `Fit ${imp.fit_score}/100`;
    fitBadge.className = `pill ${imp.fit_tone === "green" ? "pill-green" : imp.fit_tone === "amber" ? "pill-amber" : "pill-red"}`;
  }

  const maxSingle = Number(p.max_single_position_pct || 15);
  const maxVol = Number(p.max_portfolio_volatility_pct || 18.5);
  const targetRet = Number(p.target_annual_return_pct || 11);

  const wPct = Math.min(100, (d.symbol_weight_after_pct / Math.max(1, maxSingle)) * 100);
  const vPct = Math.min(100, (a.volatility_pct / Math.max(1, maxVol)) * 100);
  const rPct = Math.min(100, (a.expected_return_pct / Math.max(1, targetRet * 1.25)) * 100);

  const pill = (val, unit, invertGood = false) => {
    const s = val >= 0 ? "+" : "";
    const good = invertGood ? val <= 0 : val >= 0;
    const cls = Math.abs(val) < 0.01 ? "pill-slate" : good ? "pill-green" : "pill-red";
    return `<span class="pill ${cls}">${s}${val.toFixed(2)}${unit}</span>`;
  };

  wrap.innerHTML = `
    <div class="q-vcard">
      <div class="qv-head">
        <span>${imp.symbol} Position Weight</span>
        ${pill(d.symbol_weight_delta_pct, "%", d.symbol_weight_after_pct > maxSingle)}
      </div>
      <div class="qv-vals">
        <span class="qv-before">${d.symbol_weight_before_pct.toFixed(1)}%</span>
        <span class="qv-arrow">&rarr;</span>
        <strong class="qv-after">${d.symbol_weight_after_pct.toFixed(1)}%</strong>
      </div>
      <div class="qv-bar-track"><div class="qv-bar-fill ${d.symbol_weight_after_pct > maxSingle ? "warn" : ""}" style="width:${wPct.toFixed(1)}%"></div></div>
      <div class="qv-foot"><span>Single-name cap: ${maxSingle.toFixed(0)}%</span><span>${d.symbol_weight_after_pct > maxSingle ? "Exceeds cap" : "Within cap"}</span></div>
    </div>

    <div class="q-vcard">
      <div class="qv-head">
        <span>Annualized Volatility</span>
        ${pill(d.volatility_delta_pct, "%", true)}
      </div>
      <div class="qv-vals">
        <span class="qv-before">${b.volatility_pct.toFixed(1)}%</span>
        <span class="qv-arrow">&rarr;</span>
        <strong class="qv-after">${a.volatility_pct.toFixed(1)}%</strong>
      </div>
      <div class="qv-bar-track"><div class="qv-bar-fill ${a.volatility_pct > maxVol ? "warn" : ""}" style="width:${vPct.toFixed(1)}%"></div></div>
      <div class="qv-foot"><span>Volatility cap: ${maxVol.toFixed(1)}%</span><span>${a.volatility_pct > maxVol ? "Above limit" : "Controlled"}</span></div>
    </div>

    <div class="q-vcard">
      <div class="qv-head">
        <span>Expected 12M Return</span>
        ${pill(d.expected_return_delta_pct, "%", false)}
      </div>
      <div class="qv-vals">
        <span class="qv-before">${b.expected_return_pct.toFixed(1)}%</span>
        <span class="qv-arrow">&rarr;</span>
        <strong class="qv-after">${a.expected_return_pct.toFixed(1)}%</strong>
      </div>
      <div class="qv-bar-track"><div class="qv-bar-fill" style="width:${rPct.toFixed(1)}%"></div></div>
      <div class="qv-foot"><span>Annual target: ${targetRet.toFixed(1)}%</span><span>${a.expected_return_pct >= targetRet ? "On target" : "Below target"}</span></div>
    </div>

    <div class="q-vcard">
      <div class="qv-head">
        <span>Market Beta &amp; Sharpe Efficiency</span>
        ${pill(d.sharpe_delta, " SR", false)}
      </div>
      <div class="qv-pair-grid">
        <div class="qv-sub-box">
          <small>Beta (vs S&amp;P 500)</small>
          <div class="qv-vals" style="font-size:13px;"><span class="qv-before">${b.beta.toFixed(2)}</span><span class="qv-arrow">&rarr;</span><strong class="qv-after" style="font-size:16px;">${a.beta.toFixed(2)}</strong></div>
        </div>
        <div class="qv-sub-box">
          <small>Sharpe Ratio</small>
          <div class="qv-vals" style="font-size:13px;"><span class="qv-before">${b.sharpe_ratio.toFixed(2)}</span><span class="qv-arrow">&rarr;</span><strong class="qv-after" style="font-size:16px;">${a.sharpe_ratio.toFixed(2)}</strong></div>
        </div>
      </div>
    </div>

    <div class="q-vcard span-2">
      <div class="qv-head">
        <span>Downside Risk &amp; Liquidity Reserve</span>
        <span class="pill ${a.cash_usd < 0 ? "pill-red" : "pill-slate"}">Cash ${a.cash_pct}% NAV</span>
      </div>
      <div class="qv-pair-grid" style="grid-template-columns:repeat(3,1fr);">
        <div class="qv-sub-box">
          <small>Monthly VaR (95%)</small>
          <div class="qv-vals"><span class="qv-before">-$${Math.round(b.var_95_monthly_usd).toLocaleString("en-US")}</span><span class="qv-arrow">&rarr;</span><strong class="qv-after" style="font-size:15px;">-$${Math.round(a.var_95_monthly_usd).toLocaleString("en-US")}</strong></div>
        </div>
        <div class="qv-sub-box">
          <small>-10% Market Stress</small>
          <div class="qv-vals"><span class="qv-before">${b.stress_mkt_minus10_pct}%</span><span class="qv-arrow">&rarr;</span><strong class="qv-after" style="font-size:15px;">${a.stress_mkt_minus10_pct}%</strong></div>
        </div>
        <div class="qv-sub-box">
          <small>Available Cash</small>
          <div class="qv-vals"><span class="qv-before">$${Math.round(b.cash_usd).toLocaleString("en-US")}</span><span class="qv-arrow">&rarr;</span><strong class="qv-after ${a.cash_usd < 0 ? "txt-red" : ""}" style="font-size:15px;">$${Math.round(a.cash_usd).toLocaleString("en-US")}</strong></div>
        </div>
      </div>
    </div>`;
}

function renderPortfolioImpact(imp) {
  const b = imp.before;
  const a = imp.after;
  const d = imp.deltas;
  const rp = imp.recommended_protection;
  const maxSingle = Number((imp.profile_used && imp.profile_used.max_single_position_pct) || 15);

  const pillCls = imp.fit_tone === "green" ? "pill-green" : imp.fit_tone === "amber" ? "pill-amber" : "pill-red";
  const tiFit = document.getElementById("tiFitPill");
  if (tiFit) {
    tiFit.textContent = `Fit ${imp.fit_score}/100`;
    tiFit.className = `pill ${pillCls}`;
  }
  const trigFit = document.getElementById("ptTriggerFitPill");
  if (trigFit) {
    trigFit.textContent = `Fit ${imp.fit_score}/100`;
    trigFit.className = `pill ${pillCls}`;
  }
  const ptSub = document.getElementById("ptModalSub");
  if (ptSub) {
    ptSub.textContent = `${imp.side} ${imp.quantity} ${imp.symbol} @ $${Number(imp.limit_price).toFixed(2)} (~$${imp.order_value_usd.toLocaleString("en-US")}) · Drag quantity, price or velocity to update bands live`;
  }
  const pfPill = document.getElementById("pfActiveOrderPill");
  if (pfPill) {
    pfPill.textContent = `Active Order: ${imp.side} ${imp.quantity} ${imp.symbol} @ $${Number(imp.limit_price).toFixed(2)}`;
  }

  const adjAfter = imp.dynamic_bands && imp.dynamic_bands.adjusted_after ? imp.dynamic_bands.adjusted_after : a;
  const adjRetDelta = Number((adjAfter.expected_return_pct - b.expected_return_pct).toFixed(2));
  document.getElementById("tiSymLbl").textContent = imp.symbol;
  document.getElementById("tiWeightVal").textContent = `${d.symbol_weight_before_pct.toFixed(1)}% → ${d.symbol_weight_after_pct.toFixed(1)}%`;
  const rSign = adjRetDelta >= 0 ? "+" : "";
  document.getElementById("tiRetVal").textContent = `${b.expected_return_pct}% → ${adjAfter.expected_return_pct}% (${rSign}${adjRetDelta}%)`;
  document.getElementById("tiBetaVal").textContent = `${b.beta.toFixed(2)} → ${adjAfter.beta.toFixed(2)}`;
  document.getElementById("tiVolVal").textContent = `${b.volatility_pct}% → ${adjAfter.volatility_pct}%`;

  if (imp.dynamic_bands) {
    renderDynamicBandCharts(imp.dynamic_bands);
    renderPreTradeInstitutionalCharts(imp, imp.dynamic_bands);
  }
  if (imp.order_advisor) {
    renderOrderAdvisor(imp);
  }
  renderVeloraPortfolioDashboard(imp);
  renderQuantImpactVisualCards(imp);

  const showCombo = imp.side === "BUY" && rp && rp.needs_adjustment;
  const sizingRow = document.getElementById("tiSizingRow");
  if (showCombo) {
    document.getElementById("tiSizingMsg").textContent = rp.summary;
    document.getElementById("btnApplyOptimalTicket").textContent = "Apply Recipe";
    sizingRow.classList.remove("hidden");
  } else {
    sizingRow.classList.add("hidden");
  }

  const ring = document.getElementById("pfScoreRing");
  ring.textContent = imp.fit_score;
  ring.className = `pf-score-ring ${imp.fit_tone === "green" ? "" : imp.fit_tone}`;
  document.getElementById("pfFitLabel").textContent = `${imp.fit_label} (${imp.fit_score}/100)`;
  document.getElementById("pfAssetMetaBadge").textContent = `${imp.symbol} · ${imp.asset_sector} · β ${imp.asset_beta} · Vol ${imp.asset_vol}%`;
  document.getElementById("pfSizingAdvice").textContent = imp.sizing_advice;
  document.getElementById("pfProtectionLinkText").textContent = rp ? rp.summary : "";

  const optFullBtn = document.getElementById("btnApplyOptimalFull");
  if (showCombo) {
    optFullBtn.textContent = `Apply ${rp.recommended_qty} sh + ${rp.recommended_mode_label}`;
    optFullBtn.classList.remove("hidden");
  } else {
    optFullBtn.classList.add("hidden");
  }

  const ordSummary = document.getElementById("pfOrderSummaryLbl");
  if (ordSummary) {
    ordSummary.textContent = `${imp.side} ${imp.quantity} ${imp.symbol} @ $${imp.limit_price.toFixed(2)} ($${imp.order_value_usd.toLocaleString("en-US")})`;
  }

  document.getElementById("pfWarningsList").innerHTML = imp.warnings.map((w) => `<li><strong>RISK:</strong> ${w}</li>`).join("");
  document.getElementById("pfPositivesList").innerHTML = imp.positives.map((posMsg) => `<li class="ok-flag"><strong>OK:</strong> ${posMsg}</li>`).join("");

  // VISUAL PORTFOLIO HOLDINGS GALLERY (REPLACES EXCEL TABLE)
  const beforeWeightMap = {};
  b.positions.forEach((pos) => (beforeWeightMap[pos.symbol] = pos.weight_pct));
  const maxBarScale = Math.max(30, maxSingle * 1.5, ...a.positions.map((pos) => pos.weight_pct));
  const capTickPct = Math.min(96, (maxSingle / maxBarScale) * 100);

  const cardsHtml = a.positions
    .map((pos) => {
      const bw = beforeWeightMap[pos.symbol] || 0;
      const isTarget = pos.symbol === imp.symbol;
      const overCap = pos.weight_pct > maxSingle;
      const barW = Math.min(100, (pos.weight_pct / maxBarScale) * 100);
      const holdingObj = state.portfolio ? state.portfolio.holdings.find((h) => h.symbol.toUpperCase() === pos.symbol) : null;
      return `
        <div class="holding-vcard ${isTarget ? "is-target" : ""}">
          <div class="hv-top">
            <div class="hv-id">
              <span class="hv-avatar">${pos.symbol.slice(0, 4)}</span>
              <div>
                <strong>${pos.symbol} ${isTarget ? '<span class="pill pill-green">Active Order</span>' : ""}</strong>
                <small>${pos.sector}</small>
              </div>
            </div>
            <div class="hv-val">
              <strong>$${Math.round(pos.value_usd).toLocaleString("en-US")}</strong>
              <small>$${pos.price.toFixed(2)} / sh</small>
            </div>
          </div>

          <div class="hv-bar-wrap">
            <div class="hv-bar-head">
              <span>Weight: ${bw.toFixed(1)}% &rarr; <strong class="${overCap ? "txt-red" : ""}">${pos.weight_pct.toFixed(1)}%</strong></span>
              <span>Cap ${maxSingle.toFixed(0)}%</span>
            </div>
            <div class="hv-bar-track">
              <div class="hv-bar-fill ${overCap ? "over-cap" : ""}" style="width:${barW.toFixed(1)}%"></div>
              <span class="hv-cap-tick" style="left:${capTickPct.toFixed(1)}%" title="Single-stock cap (${maxSingle}%)"></span>
            </div>
          </div>

          <div class="hv-foot">
            <div class="hv-meta-tags">
              <span>β ${pos.beta.toFixed(2)}</span>
              <span>&middot;</span>
              <span>${holdingObj ? `${holdingObj.shares} sh` : `0 → ${pos.shares} sh`}</span>
            </div>
            <div class="hv-edit-grp">
              ${holdingObj ? `<input type="number" min="1" step="1" value="${holdingObj.shares}" class="hv-sh-input pf-sh-edit" data-sym="${pos.symbol}" title="Edit share count" />` : ""}
              ${holdingObj ? `<button type="button" class="hv-del-btn pf-del-btn" data-sym="${pos.symbol}" title="Remove position">&times;</button>` : ""}
            </div>
          </div>
        </div>`;
    })
    .join("");

  const cashBarW = Math.min(100, Math.max(0, (a.cash_pct / maxBarScale) * 100));
  const cashCardHtml = `
    <div class="holding-vcard is-cash">
      <div class="hv-top">
        <div class="hv-id">
          <span class="hv-avatar">USD</span>
          <div>
            <strong>Cash Reserve</strong>
            <small>Unencumbered liquidity</small>
          </div>
        </div>
        <div class="hv-val">
          <strong class="${a.cash_usd < 0 ? "txt-red" : ""}">$${Math.round(a.cash_usd).toLocaleString("en-US")}</strong>
          <small>${a.cash_pct}% NAV</small>
        </div>
      </div>
      <div class="hv-bar-wrap">
        <div class="hv-bar-head">
          <span>Before: ${b.cash_pct}% &rarr; <strong>${a.cash_pct}%</strong></span>
          <span>Dry Powder</span>
        </div>
        <div class="hv-bar-track">
          <div class="hv-bar-fill" style="width:${cashBarW.toFixed(1)}%;background:#e59a3c;"></div>
        </div>
      </div>
      <div class="hv-foot">
        <div class="hv-meta-tags"><span>β 0.00</span><span>&middot;</span><span>Zero vol</span></div>
        <span class="pill ${a.cash_usd < 0 ? "pill-red" : "pill-slate"}">${a.cash_usd < 0 ? "Margin Used" : "Funded"}</span>
      </div>
    </div>`;

  const holdWrap = document.getElementById("pfHoldingsTableWrap");
  if (holdWrap) {
    holdWrap.innerHTML = cardsHtml + cashCardHtml;
    holdWrap.querySelectorAll(".pf-sh-edit").forEach((inp) => {
      inp.addEventListener("change", (e) => {
        const sym = e.target.dataset.sym;
        const h = state.portfolio.holdings.find((x) => x.symbol.toUpperCase() === sym);
        if (h) {
          h.shares = Math.max(1, parseFloat(e.target.value || "1"));
          savePortfolioAndRefresh();
        }
      });
    });
    holdWrap.querySelectorAll(".pf-del-btn").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        const sym = e.target.dataset.sym;
        state.portfolio.holdings = state.portfolio.holdings.filter((x) => x.symbol.toUpperCase() !== sym);
        savePortfolioAndRefresh();
      });
    });
  }
}

// ============================================================
// CONSOLA EJECUTIVA B2B (ROI BRÓKER & AUDITORÍA MiFID II)
// ============================================================
function bindExecutiveEvents() {
  ["roiAccounts", "roiVolMusd", "roiFeeBps"].forEach((id) => {
    document.getElementById(id).addEventListener("change", refreshBrokerROI);
  });
  ["roiProPct", "roiPremPct", "roiMarginPct"].forEach((id) => {
    const el = document.getElementById(id);
    el.addEventListener("input", () => {
      document.getElementById("lblRoiProPct").textContent = `${document.getElementById("roiProPct").value}%`;
      document.getElementById("lblRoiPremPct").textContent = `${parseFloat(document.getElementById("roiPremPct").value).toFixed(1)}%`;
      document.getElementById("lblRoiMarginPct").textContent = `${document.getElementById("roiMarginPct").value}%`;
    });
    el.addEventListener("change", refreshBrokerROI);
  });

  document.getElementById("btnExportAuditJson").addEventListener("click", () => {
    const blob = new Blob([JSON.stringify(state.lastAuditLog, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `shieldorder-mifid2-audit-${Date.now()}.json`;
    a.click();
    URL.revokeObjectURL(url);
  });
}

async function refreshBrokerROI() {
  try {
    const resp = await fetch("/api/v1/b2b/roi-estimate", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        active_retail_accounts: parseInt(document.getElementById("roiAccounts").value || "250000", 10),
        monthly_limit_volume_musd: parseFloat(document.getElementById("roiVolMusd").value || "850"),
        avg_fee_bps: parseFloat(document.getElementById("roiFeeBps").value || "6.5"),
        pro_volume_mode_adoption_pct: parseFloat(document.getElementById("roiProPct").value || "68"),
        premium_tier_adoption_pct: parseFloat(document.getElementById("roiPremPct").value || "6.5"),
        margin_account_share_pct: parseFloat(document.getElementById("roiMarginPct").value || "22"),
      }),
    });
    if (!resp.ok) return;
    const data = await resp.json();
    const k = data.kpis;
    document.getElementById("kpiNetImpact").textContent = `+$${k.total_broker_net_impact_musd.toFixed(2)}M/yr`;
    document.getElementById("kpiVolPreserved").textContent = `${k.overall_volume_preserved_pct}%`;
    document.getElementById("kpiFeeRecovered").textContent = `+$${k.fee_recovered_by_pro_modes_kusd.toFixed(0)}K fees recovered vs. blind cancel`;
    document.getElementById("kpiClientSaved").textContent = `$${k.client_capital_protected_musd.toFixed(1)}M`;
    document.getElementById("kpiAccountsSaved").textContent = `~${k.accounts_retained_yearly.toLocaleString("en-US")} accounts retained/yr (+$${k.retained_ltv_revenue_musd}M LTV)`;
    document.getElementById("kpiArrAndMargin").textContent = `$${(k.premium_arr_musd + k.margin_bad_debt_avoided_kusd / 1000).toFixed(2)}M`;
    document.getElementById("kpiPremSubs").textContent = `${k.premium_subscribers.toLocaleString("en-US")} subscribers ($${k.premium_arr_musd}M ARR) + $${k.margin_bad_debt_avoided_kusd}K margin`;
    document.getElementById("execThesisBox").textContent = data.executive_thesis;
  } catch (e) {}
}

async function loadAuditLog() {
  try {
    const resp = await fetch("/api/v1/b2b/audit-log");
    if (!resp.ok) return;
    const data = await resp.json();
    state.lastAuditLog = data.receipts || [];
    const wrap = document.getElementById("auditLogTableWrap");
    if (!state.lastAuditLog.length) {
      wrap.innerHTML = `<p class="empty-state">Run a simulation to log MiFID II receipts.</p>`;
      return;
    }
    wrap.innerHTML = `
      <table class="orders-table">
        <thead>
          <tr><th>Receipt ID</th><th>UTC</th><th>Asset</th><th>Mode</th><th>Decision</th><th>Toxicity</th><th>Vol. Retained</th><th>SHA-256</th></tr>
        </thead>
        <tbody>
          ${state.lastAuditLog
            .map(
              (r) => `
            <tr>
              <td><code>${r.receipt_id}</code></td>
              <td>${r.timestamp_utc.slice(11, 19)}</td>
              <td><strong>${r.symbol}</strong> (${r.side})</td>
              <td>${r.protection_mode}</td>
              <td><span class="pill ${r.decision.includes("INVALIDATED") ? "pill-amber" : "pill-green"}">${r.decision}</span></td>
              <td>${r.toxicity_score}/100</td>
              <td><strong>${r.broker_volume_preserved_pct}%</strong></td>
              <td><code>${r.deterministic_sha256.slice(0, 14)}...</code></td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>`;
  } catch (e) {}
}


// ============================================================
// PRESCRIPTIVE PORTFOLIO-DRIVEN ORDER ADVISOR RENDERER
// ============================================================
function renderOrderAdvisor(imp) {
  const adv = imp.order_advisor;
  if (!adv) return;
  const ps = adv.profile_snapshot || {};
  const r = adv.recommended_rules || {};

  document.querySelectorAll("#advisorProfileSeg .adv-prof-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.risk === ps.risk_tolerance);
  });

  const goalsEl = document.getElementById("advGoalsStrip");
  if (goalsEl) {
    goalsEl.innerHTML =
      `Your mandate: <strong>Max Vol ${ps.max_vol_pct}%</strong> · ` +
      `<strong>Max Weight ${Math.round(ps.max_single_pct)}%</strong> · ` +
      `<strong>Target ${Number(ps.target_return_pct).toFixed(1)}%/yr</strong> · ` +
      `<strong>Drawdown ≤${Math.round(ps.max_drawdown_pct)}%</strong>`;
  }

  document.getElementById("advArchetypeTag").textContent = adv.archetype_tag;
  document.getElementById("advArchetypeTitle").textContent = adv.archetype_title;
  document.getElementById("advRecMode").textContent = `Smart Limit · ${adv.recommended_mode_label}`;
  const estVal = Math.round(adv.recommended_qty * adv.recommended_limit_price);
  document.getElementById("advRecQty").textContent = `${adv.recommended_qty} sh (~$${estVal.toLocaleString("en-US")})`;
  const dirSign = imp.side === "BUY" ? "-" : "+";
  document.getElementById("advRecPriceTif").textContent = `$${Number(adv.recommended_limit_price).toFixed(2)} (${dirSign}${adv.entry_discount_pct}%) · ${adv.recommended_tif}`;

  const hEl = document.getElementById("advVolHeadroom");
  const hr = Number(adv.vol_headroom_pct || 0);
  hEl.textContent = `${hr >= 0 ? "+" : ""}${hr.toFixed(1)}% below ${ps.max_vol_pct}% cap`;
  hEl.className = hr < 1.0 ? "txt-red" : hr < 2.5 ? "" : "txt-green";

  const chipsEl = document.getElementById("advRulesChips");
  if (chipsEl) {
    chipsEl.innerHTML = [
      `Velocity ≤ ${r.max_drop_pct}%`,
      `RVOL ≤ ${r.max_rvol}x`,
      `ATR ≤ ${r.max_atr_multiple}x`,
      `RSI ≥ ${r.min_rsi}`,
      `Divergence ≤ ${r.max_benchmark_divergence_pct}%`,
    ]
      .map((txt) => `<span class="adv-rule-chip">${txt}</span>`)
      .join("");
  }

  const reasonsEl = document.getElementById("advReasonsList");
  if (reasonsEl) {
    reasonsEl.innerHTML = (adv.reasons || []).map((txt) => `<li>${txt}</li>`).join("");
  }
}


// ============================================================
// LIVE LAB: ALPACA PAPER TRADING & BENCHMARK HISTÓRICO REAL
// ============================================================
function bindLiveLabEvents() {
  const navLab = document.getElementById("navLiveLab");
  if (navLab) {
    navLab.addEventListener("click", (e) => {
      e.preventDefault();
      activateSubtab("viewLiveLab");
    });
  }
  const btnBack = document.getElementById("btnBackTradeFromLab");
  if (btnBack) {
    btnBack.addEventListener("click", () => activateSubtab("viewQuote"));
  }

  const btnConnect = document.getElementById("btnConnectAlpaca");
  if (btnConnect) {
    btnConnect.addEventListener("click", async () => {
      const apiKey = (document.getElementById("inpAlpacaKey").value || "").trim();
      const apiSecret = (document.getElementById("inpAlpacaSecret").value || "").trim();
      const msgEl = document.getElementById("alpacaConnectMsg");
      if (!apiKey || !apiSecret) {
        msgEl.textContent = "Enter both your Alpaca Paper API Key ID and Secret Key.";
        return;
      }
      btnConnect.disabled = true;
      btnConnect.textContent = "Connecting...";
      try {
        const resp = await fetch("/api/v1/alpaca/connect", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ api_key: apiKey, api_secret: apiSecret, persist: true }),
        });
        const data = await resp.json();
        renderAlpacaStatus(data);
      } catch (err) {
        msgEl.textContent = `Error connecting to Alpaca: ${err}`;
      } finally {
        btnConnect.disabled = false;
        btnConnect.textContent = "Connect Alpaca Paper";
      }
    });
  }

  const btnDisc = document.getElementById("btnDisconnectAlpaca");
  if (btnDisc) {
    btnDisc.addEventListener("click", async () => {
      await fetch("/api/v1/alpaca/disconnect", { method: "POST" });
      document.getElementById("inpAlpacaKey").value = "";
      document.getElementById("inpAlpacaSecret").value = "";
      loadAlpacaStatus();
    });
  }

  const btnCreate = document.getElementById("btnCreateShadowOrder");
  if (btnCreate) {
    btnCreate.addEventListener("click", async () => {
      const sym = (document.getElementById("labSym").value || "NVDA").trim().toUpperCase();
      const side = document.getElementById("labSide").value || "BUY";
      const qty = parseFloat(document.getElementById("labQty").value || "10");
      const px = parseFloat(document.getElementById("labLimitPx").value || "100");
      const mode = document.getElementById("labMode").value || "ADAPTIVE_AUTO";
      btnCreate.disabled = true;
      btnCreate.textContent = "Logging...";
      try {
        const resp = await fetch("/api/v1/alpaca/shadow-orders", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            symbol: sym,
            side,
            quantity: qty,
            limit_price: px,
            protection_mode: mode,
            preset: "AUTO_SIGMA",
          }),
        });
        if (resp.ok) {
          const data = await resp.json();
          renderShadowOrders(data.orders || [], data.summary || {});
        }
      } finally {
        btnCreate.disabled = false;
        btnCreate.textContent = "Launch A/B Experiment";
      }
    });
  }

  const btnPoll = document.getElementById("btnPollShadowOrders");
  if (btnPoll) {
    btnPoll.addEventListener("click", async () => {
      btnPoll.disabled = true;
      btnPoll.textContent = "Evaluating...";
      try {
        const resp = await fetch("/api/v1/alpaca/shadow-orders/poll", { method: "POST" });
        if (resp.ok) {
          const data = await resp.json();
          renderShadowOrders(data.orders || [], data.summary || {});
          loadForwardTestStatus();
        }
      } finally {
        btnPoll.disabled = false;
        btnPoll.textContent = "Evaluate Orders Now";
      }
    });
  }

  const readForwardForm = () => {
    const rawTickers = (document.getElementById("fwdTickers")?.value || "").split(",").map((s) => s.trim().toUpperCase()).filter(Boolean);
    return {
      notional_usd: parseFloat(document.getElementById("fwdNotional")?.value || "2000"),
      discount_pct: parseFloat(document.getElementById("fwdDiscount")?.value || "1.8"),
      poll_interval_sec: parseInt(document.getElementById("fwdPollSec")?.value || "60", 10),
      protection_mode: document.getElementById("fwdMode")?.value || "ADAPTIVE_AUTO",
      auto_seed_daily: Boolean(document.getElementById("chkFwdAutoSeed")?.checked),
      tickers: rawTickers.length ? rawTickers : null,
    };
  };

  const btnToggleAuto = document.getElementById("btnToggleAutopilot");
  if (btnToggleAuto) {
    btnToggleAuto.addEventListener("click", async () => {
      const currentlyEnabled = btnToggleAuto.dataset.enabled === "1";
      const cfg = readForwardForm();
      btnToggleAuto.disabled = true;
      try {
        const resp = await fetch("/api/v1/forward-test/autopilot", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ enabled: !currentlyEnabled, ...cfg }),
        });
        if (resp.ok) {
          const data = await resp.json();
          renderForwardTestStatus(data);
        }
      } finally {
        btnToggleAuto.disabled = false;
      }
    });
  }

  const btnSeedNow = document.getElementById("btnSeedForwardNow");
  if (btnSeedNow) {
    btnSeedNow.addEventListener("click", async () => {
      const cfg = readForwardForm();
      const msgEl = document.getElementById("fwdStatusMsg");
      btnSeedNow.disabled = true;
      btnSeedNow.textContent = "Seeding basket...";
      if (msgEl) msgEl.textContent = "Fetching live Alpaca/Market prices and seeding daily A/B basket...";
      try {
        const resp = await fetch("/api/v1/forward-test/seed-now", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            tickers: cfg.tickers,
            discount_pct: cfg.discount_pct,
            notional_usd: cfg.notional_usd,
            protection_mode: cfg.protection_mode,
            force: false,
          }),
        });
        if (resp.ok) {
          const data = await resp.json();
          renderShadowOrders(data.orders || [], data.summary || {});
          await loadForwardTestStatus();
          if (msgEl && data.session) {
            msgEl.textContent = `Session ${data.session.session_id} (${data.session.session_date}): ${data.session.notes}.`;
          }
        }
      } finally {
        btnSeedNow.disabled = false;
        btnSeedNow.textContent = "Seed Basket Today";
      }
    });
  }

  const btnRunBmk = document.getElementById("btnRunBenchmark");
  if (btnRunBmk) {
    btnRunBmk.addEventListener("click", async () => {
      const msgEl = document.getElementById("benchmarkStatusMsg");
      btnRunBmk.disabled = true;
      btnRunBmk.textContent = "Downloading 2Y data...";
      msgEl.textContent = "Running causal backtest across 20 US equities (2 years daily bars + QQQ, zero look-ahead)... this may take 10–20 seconds.";
      try {
        const resp = await fetch("/api/v1/benchmark/run", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ notional_per_order_usd: 10000 }),
        });
        if (resp.ok) {
          const data = await resp.json();
          renderBenchmarkSummary(data.summary);
        } else {
          msgEl.textContent = "Error running historical benchmark.";
        }
      } catch (err) {
        msgEl.textContent = `Network error running benchmark: ${err}`;
      } finally {
        btnRunBmk.disabled = false;
        btnRunBmk.textContent = "Run Historical Benchmark";
      }
    });
  }
}

async function loadAlpacaStatus() {
  try {
    const resp = await fetch("/api/v1/alpaca/status");
    if (!resp.ok) return;
    const data = await resp.json();
    renderAlpacaStatus(data);
  } catch (e) {}
}

function renderAlpacaStatus(data) {
  const pill = document.getElementById("alpacaStatusPill");
  const strip = document.getElementById("alpacaAccountStrip");
  const msgEl = document.getElementById("alpacaConnectMsg");
  const btnDisc = document.getElementById("btnDisconnectAlpaca");
  if (!pill) return;

  if (data.connected && data.account) {
    const a = data.account;
    const c = data.clock || {};
    pill.textContent = "ALPACA PAPER CONNECTED";
    pill.className = "pill pill-green";
    strip.classList.remove("hidden");
    if (btnDisc) btnDisc.classList.remove("hidden");
    document.getElementById("alpEquity").textContent = `$${Number(a.equity).toLocaleString("en-US", { minimumFractionDigits: 2 })}`;
    document.getElementById("alpAccountNum").textContent = `Account ${a.account_number || ""} · ${a.status || "ACTIVE"}`;
    document.getElementById("alpCash").textContent = `$${Number(a.buying_power).toLocaleString("en-US", { minimumFractionDigits: 2 })}`;
    document.getElementById("alpClockLbl").textContent = c.is_open ? "NYSE/NASDAQ: OPEN" : "NYSE/NASDAQ: CLOSED (after-hours)";
    msgEl.textContent = "Live connection verified against paper-api.alpaca.markets. ShieldOrder-approved orders route directly to your Paper Trading account.";
  } else {
    pill.textContent = data.mode === "AUTH_ERROR" ? "INVALID KEYS" : "DISCONNECTED";
    pill.className = data.mode === "AUTH_ERROR" ? "pill pill-red" : "pill pill-amber";
    strip.classList.add("hidden");
    if (btnDisc) btnDisc.classList.add("hidden");
    msgEl.textContent = data.message || "Connect your free Alpaca Paper Trading keys at app.alpaca.markets.";
  }
  if (data.shadow_summary) {
    updateShadowSummaryKpis(data.shadow_summary);
  }
}

function updateShadowSummaryKpis(s) {
  const elC = document.getElementById("alpShadowCount");
  if (elC) elC.textContent = String(s.total_shadow_orders || 0);
  const elR = document.getElementById("alpRoutedCount");
  if (elR) elR.textContent = `${s.alpaca_orders_routed || 0} routed to Alpaca · ${s.protected_events_count || 0} protected`;
  const elS = document.getElementById("alpTotalSaved");
  if (elS) {
    const val = Number(s.total_capital_saved_usd || 0);
    elS.textContent = `${val >= 0 ? "+" : ""}$${val.toFixed(2)}`;
  }
  const elV = document.getElementById("alpAvgVolPres");
  if (elV) elV.textContent = `Broker vol. retained: ${s.avg_broker_volume_preserved_pct || 100}%`;
}

async function loadShadowOrders() {
  try {
    const resp = await fetch("/api/v1/alpaca/shadow-orders");
    if (!resp.ok) return;
    const data = await resp.json();
    renderShadowOrders(data.orders || [], data.summary || {});
  } catch (e) {}
}

function renderShadowOrders(orders, summary) {
  updateShadowSummaryKpis(summary || {});
  const wrap = document.getElementById("shadowOrdersTableWrap");
  if (!wrap) return;
  if (!orders.length) {
    wrap.innerHTML = `<p class="empty-state">No A/B experiments logged yet. Submit an order above or seed a daily Forward Test basket.</p>`;
    return;
  }
  const zoneBadge = (z) => {
    if (z === "ZONE_1_SAFE") return `<span class="zone-tag z1">Z1 Safe</span>`;
    if (z === "ZONE_2_TRAILING_FLOOR") return `<span class="zone-tag z2">Z2 Floor</span>`;
    if (z === "ZONE_3_METRIC_TRANCHES") return `<span class="zone-tag z3">Z3 Tranches</span>`;
    return `<span class="zone-tag zp">Watching</span>`;
  };
  wrap.innerHTML = `
    <table class="orders-table">
      <thead>
        <tr>
          <th>ID / Session</th><th>Asset</th><th>Limit / Spot</th><th>Zone / Mode</th><th>Status &amp; Tranches (30/35/35)</th>
          <th>Alpaca OMS</th><th>Tox / Spread</th><th>A/B Savings ($)</th><th>Broker Vol.</th><th></th>
        </tr>
      </thead>
      <tbody>
        ${orders
          .map((o) => {
            const saved = Number(o.capital_saved_usd || 0);
            const savedCls = saved > 0 ? "txt-green" : saved < 0 ? "txt-red" : "";
            const stCls =
              o.status === "BLOCKED_BY_SHIELD" || o.status === "ARMED_SHIELD" || o.status === "TRANCHES_ACTIVE" || o.status === "TRAILING_ACTIVE"
                ? "pill-amber"
                : o.status.includes("FILLED") || o.status.includes("EXECUTED")
                ? "pill-green"
                : "pill-slate";
            const trHtml = (o.tranches || []).length
              ? `<div>${o.tranches.map((t) => `<span class="tranche-tag">T${t.tranche} (${t.pct}%): ${t.qty}@$${Number(t.price).toFixed(2)}</span>`).join("")}</div>`
              : "";
            const earnBadge = o.earnings_active ? `<span class="zone-tag z2">EARNINGS</span>` : "";
            const spreadTxt = o.last_spread_bps != null ? `${o.last_spread_bps} bps` : "--";
            return `
              <tr>
                <td><code>${o.order_id}</code>${o.session_id ? `<br><small class="muted-sm">${o.session_id}</small>` : ""}</td>
                <td><strong>${o.symbol}</strong> (${o.side} ${o.quantity}) ${earnBadge}</td>
                <td>$${Number(o.limit_price).toFixed(2)} / <small>$${o.last_market_price ? Number(o.last_market_price).toFixed(2) : "--"}</small></td>
                <td>${zoneBadge(o.execution_zone)}<br><small class="muted-sm">${o.protection_mode}</small></td>
                <td><span class="pill ${stCls}">${o.status}</span>${trHtml}<br><small class="muted-sm">${o.status_note || ""}</small></td>
                <td><code>${o.alpaca_order_id ? o.alpaca_order_id.slice(0, 10) : (o.alpaca_order_status || "SYNTHETIC")}</code></td>
                <td>${o.toxicity_at_touch != null ? `${o.toxicity_at_touch}/100` : "--"}<br><small class="muted-sm">${spreadTxt}</small></td>
                <td class="${savedCls}"><strong>${saved >= 0 ? "+" : ""}$${saved.toFixed(2)}</strong></td>
                <td><strong>${o.broker_volume_preserved_pct}%</strong></td>
                <td><button class="ib-btn-outline-sm lab-del-shadow" data-id="${o.order_id}">X</button></td>
              </tr>`;
          })
          .join("")}
      </tbody>
    </table>`;

  wrap.querySelectorAll(".lab-del-shadow").forEach((btn) => {
    btn.addEventListener("click", async (e) => {
      const id = e.target.dataset.id;
      const resp = await fetch(`/api/v1/alpaca/shadow-orders/${id}`, { method: "DELETE" });
      if (resp.ok) {
        const data = await resp.json();
        renderShadowOrders(data.orders || [], data.summary || {});
        loadForwardTestStatus();
      }
    });
  });
}

async function loadForwardTestStatus() {
  try {
    const resp = await fetch("/api/v1/forward-test/status");
    if (!resp.ok) return;
    const data = await resp.json();
    renderForwardTestStatus(data);
  } catch (e) {}
}

function renderForwardTestStatus(data) {
  if (!data) return;
  const cfg = data.config || {};
  const s = data.summary || {};
  const clk = data.clock || {};
  const pill = document.getElementById("fwdAutopilotPill");
  const btn = document.getElementById("btnToggleAutopilot");
  const msgEl = document.getElementById("fwdStatusMsg");

  if (pill && btn) {
    const active = Boolean(cfg.enabled && data.autopilot_running);
    pill.textContent = active ? "AUTOPILOT ACTIVE" : "AUTOPILOT PAUSED";
    pill.className = active ? "pill pill-green" : "pill pill-slate";
    btn.dataset.enabled = active ? "1" : "0";
    btn.textContent = active ? "Pause Autopilot" : "Enable Autopilot";
  }

  if (document.getElementById("fwdNotional") && document.activeElement?.id !== "fwdNotional") {
    document.getElementById("fwdNotional").value = cfg.notional_usd || 2000;
  }
  if (document.getElementById("fwdDiscount") && document.activeElement?.id !== "fwdDiscount") {
    document.getElementById("fwdDiscount").value = cfg.discount_pct || 1.8;
  }
  if (document.getElementById("fwdPollSec") && document.activeElement?.id !== "fwdPollSec") {
    document.getElementById("fwdPollSec").value = cfg.poll_interval_sec || 60;
  }
  if (document.getElementById("fwdMode")) {
    document.getElementById("fwdMode").value = cfg.protection_mode || "ADAPTIVE_AUTO";
  }
  if (document.getElementById("chkFwdAutoSeed")) {
    document.getElementById("chkFwdAutoSeed").checked = Boolean(cfg.auto_seed_daily);
  }
  if (document.getElementById("fwdTickers") && document.activeElement?.id !== "fwdTickers" && Array.isArray(cfg.tickers)) {
    document.getElementById("fwdTickers").value = cfg.tickers.join(", ");
  }

  const elSess = document.getElementById("fwdSessionsCount");
  if (elSess) elSess.textContent = String(data.sessions_count || 0);
  const elPoll = document.getElementById("fwdLastPollLbl");
  if (elPoll) {
    elPoll.textContent = cfg.last_poll_at
      ? `Last poll: ${new Date(cfg.last_poll_at * 1000).toLocaleTimeString()} (${data.cycles_completed || 0} cycles)`
      : "No automated polls yet";
  }
  const z = s.zone_breakdown || {};
  const elZ = document.getElementById("fwdZonesBreakdown");
  if (elZ) elZ.textContent = `Z1: ${z.zone_1_safe || 0} · Z2: ${z.zone_2_trailing || 0} · Z3: ${z.zone_3_tranches || 0}`;
  const elT = document.getElementById("fwdTouchedLbl");
  if (elT) elT.textContent = `${s.touched_count || 0} live touches · ${s.monitoring_count || 0} watching`;
  const elTr = document.getElementById("fwdTranchesTotal");
  if (elTr) elTr.textContent = String(s.tranches_executed_total || 0);
  const elSp = document.getElementById("fwdAvgSpreadLbl");
  if (elSp) elSp.textContent = s.avg_spread_bps != null ? `Avg live spread: ${s.avg_spread_bps} bps` : "Avg live spread: awaiting touch";
  const elSv = document.getElementById("fwdNetSaved");
  if (elSv) {
    const val = Number(s.total_capital_saved_usd || 0);
    elSv.textContent = `${val >= 0 ? "+" : ""}$${val.toFixed(2)}`;
  }
  const elVp = document.getElementById("fwdVolPreservedLbl");
  if (elVp) elVp.textContent = `Broker vol. retained: ${s.avg_broker_volume_preserved_pct || 100}% · ${s.alpaca_orders_routed || 0} Alpaca orders`;

  if (msgEl) {
    const mktStr = clk.is_open ? "NYSE/NASDAQ OPEN" : "NYSE/NASDAQ CLOSED";
    const errStr = data.last_error ? ` · Notice: ${data.last_error}` : "";
    msgEl.textContent = `Alpaca Clock: ${mktStr} · Last daily seed: ${cfg.last_seed_date || "none"} · Mode ${cfg.protection_mode || "ADAPTIVE_AUTO"}${errStr}.`;
  }

  const sessWrap = document.getElementById("fwdSessionsTableWrap");
  const sessions = data.sessions || [];
  if (sessWrap) {
    if (!sessions.length) {
      sessWrap.innerHTML = "";
    } else {
      sessWrap.innerHTML = `
        <table class="orders-table">
          <thead>
            <tr><th>Session</th><th>UTC Date</th><th>Mode</th><th>Discount / Notional</th><th>Orders Seeded</th><th>Notes</th></tr>
          </thead>
          <tbody>
            ${sessions.slice(0, 8).map((ss) => `
              <tr>
                <td><code>${ss.session_id}</code></td>
                <td>${ss.session_date}</td>
                <td>${ss.protection_mode}</td>
                <td>-${ss.discount_pct}% / $${Number(ss.notional_usd).toLocaleString("en-US")}</td>
                <td><strong>${ss.orders_created}</strong></td>
                <td><small class="muted-sm">${ss.notes || ""}</small></td>
              </tr>`).join("")}
          </tbody>
        </table>`;
    }
  }
}

async function loadLatestBenchmark() {
  try {
    const resp = await fetch("/api/v1/benchmark/latest");
    if (!resp.ok) return;
    const data = await resp.json();
    if (data.has_data && data.summary) {
      renderBenchmarkSummary(data.summary);
    } else {
      document.getElementById("benchmarkStatusMsg").textContent =
        "No study stored yet. Click 'Run Historical Benchmark' to evaluate 2 years of live bars across 20 US equities.";
    }
  } catch (e) {}
}

function renderBenchmarkSummary(s) {
  if (!s) return;
  document.getElementById("benchmarkResultsWrap").classList.remove("hidden");
  document.getElementById("benchmarkStatusMsg").textContent =
    `Run ${s.run_id} · Generated ${s.generated_at_utc} (${s.elapsed_seconds}s) · ${s.universe_size} US equities (${s.period}) · Notional $${Number(s.notional_per_order_usd).toLocaleString("en-US")}/order.`;

  const g = s.headline_gains || {};
  document.getElementById("bmkTotalOrders").textContent = `${s.total_orders_tested.toLocaleString("en-US")} orders`;
  document.getElementById("bmkTouchesLbl").textContent = `${s.total_touches} real touches · ${s.toxic_events_detected} toxic events (${s.toxic_event_rate_pct}%)`;

  const bestProSaved = Math.max(g.total_saved_tranches_usd || 0, g.total_saved_trail_usd || 0);
  document.getElementById("bmkSavedPro").textContent = `${bestProSaved >= 0 ? "+" : ""}$${bestProSaved.toLocaleString("en-US", { minimumFractionDigits: 0 })}`;
  document.getElementById("bmkSavedInv").textContent = `Tranches: ${g.total_saved_tranches_usd >= 0 ? "+" : ""}$${Math.round(g.total_saved_tranches_usd)} · Floor: ${g.total_saved_trail_usd >= 0 ? "+" : ""}$${Math.round(g.total_saved_trail_usd)} · Invalidate: ${g.total_saved_invalidate_usd >= 0 ? "+" : ""}$${Math.round(g.total_saved_invalidate_usd)}`;

  const bestAlpha = Math.max(g.tranche_alpha_20d_toxic_pct || 0, g.trail_alpha_20d_toxic_pct || 0);
  document.getElementById("bmkAlpha20d").textContent = `${bestAlpha >= 0 ? "+" : ""}${bestAlpha.toFixed(2)}%`;
  document.getElementById("bmkDdRed").textContent = `Max Drawdown lift: Tranches ${g.dd_reduction_tranches_toxic_pct >= 0 ? "+" : ""}${g.dd_reduction_tranches_toxic_pct}% · Floor ${g.dd_reduction_trail_toxic_pct >= 0 ? "+" : ""}${g.dd_reduction_trail_toxic_pct}%`;

  document.getElementById("bmkVolPres").textContent = `${g.broker_volume_preserved_tranches_pct}% / ${g.broker_volume_preserved_trail_pct}%`;
  document.getElementById("bmkPrecision").textContent = `Toxic detection precision: ${s.toxic_detection_precision_pct}% (False pos.: ${s.false_positive_rate_pct}%)`;

  const buildCompTable = (comp) => {
    const rows = [
      ["Standard Limit (Blind)", comp.standard],
      ["ShieldOrder · Metric Tranches", comp.smart_tranches],
      ["ShieldOrder · Trailing Floor", comp.trailing_floor],
      ["ShieldOrder · Invalidate Order", comp.invalidate],
    ];
    return `
      <table class="orders-table">
        <thead>
          <tr><th>Strategy</th><th>10D Ret</th><th>20D Ret</th><th>Max DD</th><th>Sharpe</th><th>Savings ($)</th><th>Broker Vol.</th></tr>
        </thead>
        <tbody>
          ${rows
            .map(
              ([name, m], idx) => `
            <tr style="${idx === 1 || idx === 2 ? "background:#edf7f0;" : ""}">
              <td><strong>${name}</strong></td>
              <td>${m.avg_ret_10d_pct >= 0 ? "+" : ""}${m.avg_ret_10d_pct}%</td>
              <td><strong>${m.avg_ret_20d_pct >= 0 ? "+" : ""}${m.avg_ret_20d_pct}%</strong></td>
              <td class="txt-red">${m.avg_max_dd_pct}%</td>
              <td>${m.sharpe_20d}</td>
              <td class="${m.total_saved_usd >= 0 ? "txt-green" : "txt-red"}"><strong>${m.total_saved_usd >= 0 ? "+" : ""}$${Math.round(m.total_saved_usd).toLocaleString("en-US")}</strong></td>
              <td><strong>${m.avg_vol_preserved_pct}%</strong></td>
            </tr>`
            )
            .join("")}
        </tbody>
      </table>`;
  };

  document.getElementById("bmkToxicCompWrap").innerHTML = buildCompTable(s.toxic_events_comparison);
  document.getElementById("bmkOverallCompWrap").innerHTML = buildCompTable(s.overall_comparison);

  const cases = s.top_saved_cases || [];
  document.getElementById("bmkTopCasesWrap").innerHTML = `
    <table class="orders-table">
      <thead>
        <tr>
          <th>Date</th><th>Ticker</th><th>Sector</th><th>Limit / Blind Fill</th><th>Tranches / Floor Fill</th>
          <th>Toxicity</th><th>Blind Max DD</th><th>Tranches Saved</th><th>Floor Saved</th><th>Invalidate Saved</th>
        </tr>
      </thead>
      <tbody>
        ${cases
          .map(
            (c) => `
          <tr>
            <td>${c.touch_date}</td>
            <td><strong>${c.symbol}</strong></td>
            <td>${c.sector}</td>
            <td>$${c.limit_price} / $${c.std_fill_price}</td>
            <td>${c.tranche_fill_price ? `$${c.tranche_fill_price}` : "No fill"} / ${c.trail_fill_price ? `$${c.trail_fill_price}` : "No fill"}</td>
            <td><strong>${c.toxicity_score}/100</strong></td>
            <td class="txt-red">${c.std_max_dd_pct}%</td>
            <td class="txt-green"><strong>+$${Math.round(c.tranche_saved_usd)}</strong></td>
            <td class="txt-green"><strong>+$${Math.round(c.trail_saved_usd)}</strong></td>
            <td class="txt-green"><strong>+$${Math.round(c.inv_saved_usd)}</strong></td>
          </tr>`
          )
          .join("")}
      </tbody>
    </table>`;
}


// ============================================================
// GRÁFICAS INSTITUCIONALES DEL POP-UP PRE-TRADE (CONO MONTE CARLO + CVaR 5%)
// ============================================================
function renderPreTradeInstitutionalCharts(imp, bands) {
  if (!imp) return;
  const b = imp.before;
  const adj = (bands && bands.adjusted_after) ? bands.adjusted_after : imp.after;
  const nav = Math.max(1000, Number(b.total_nav_usd || 100000));
  const retAfter = Number(adj.expected_return_pct || b.expected_return_pct || 9.5);
  const retBase = Number(b.expected_return_pct || 9.0);
  const volAfter = Number(adj.volatility_pct || b.volatility_pct || 15.0);
  const shieldIdx = bands && bands.shield_protection_index !== undefined ? bands.shield_protection_index : computeShieldProtectionIndex();
  const maxDdPct = imp.profile_used && imp.profile_used.max_drawdown_tolerance_pct ? Number(imp.profile_used.max_drawdown_tolerance_pct) : 15.0;

  // 1. Cono Monte Carlo 12M (P5-P95 y P15-P85)
  const coneSvg = document.getElementById("ptMonteCarloConeSvg");
  if (coneSvg) {
    const W = 430, H = 165, pL = 48, pR = 14, pT = 14, pB = 24;
    const steps = 12;
    const xOf = (i) => pL + (i / steps) * (W - pL - pR);
    const sdScale = (volAfter / 100.0) * (1.12 - 0.25 * shieldIdx);

    const p95 = [], p85 = [], p50 = [], p15 = [], p05 = [], basePts = [];
    for (let i = 0; i <= steps; i++) {
      const t = i / steps;
      const muA = nav * (1 + (retAfter / 100.0) * t);
      const muB = nav * (1 + (retBase / 100.0) * t);
      const sd = nav * sdScale * Math.sqrt(t);
      p95.push(muA + sd * 1.45);
      p85.push(muA + sd * 0.85);
      p50.push(muA);
      p15.push(Math.max(nav * 0.6, muA - sd * 0.85));
      p05.push(Math.max(nav * 0.55, muA - sd * 1.35));
      basePts.push(muB);
    }
    const ddFloor = nav * (1 - maxDdPct / 100.0);
    const minY = Math.min(...p05, ddFloor) * 0.97;
    const maxY = Math.max(...p95) * 1.02;
    const yOf = (v) => pT + ((maxY - v) / Math.max(1, maxY - minY)) * (H - pT - pB);

    const poly = (hi, lo) =>
      hi.map((v, i) => `${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`)
        .concat(lo.slice().reverse().map((v, ri) => `${xOf(lo.length - 1 - ri).toFixed(1)},${yOf(v).toFixed(1)}`))
        .join(" ");
    const path = (arr) => arr.map((v, i) => `${i ? "L" : "M"}${xOf(i).toFixed(1)},${yOf(v).toFixed(1)}`).join(" ");
    const fmtK = (v) => `$${(v / 1000).toFixed(0)}k`;

    let html = "";
    [minY + (maxY - minY) * 0.15, (minY + maxY) / 2, maxY - (maxY - minY) * 0.1].forEach((tv) => {
      const y = yOf(tv).toFixed(1);
      html += `<line x1="${pL}" y1="${y}" x2="${W - pR}" y2="${y}" stroke="#f1efe9" stroke-width="1"/>`;
      html += `<text x="${pL - 6}" y="${(+y + 3).toFixed(1)}" text-anchor="end" font-size="9" fill="#8b877d" font-family="JetBrains Mono,monospace">${fmtK(tv)}</text>`;
    });

    const ddY = yOf(ddFloor).toFixed(1);
    html += `<line x1="${pL}" y1="${ddY}" x2="${W - pR}" y2="${ddY}" stroke="#b91c1c" stroke-width="1" stroke-dasharray="3 3"/>`;
    html += `<text x="${W - pR}" y="${(+ddY - 4).toFixed(1)}" text-anchor="end" font-size="8.5" font-weight="600" fill="#b91c1c">Drawdown Floor (-${maxDdPct}%)</text>`;

    html += `<polygon points="${poly(p95, p05)}" fill="#111110" fill-opacity="0.06"/>`;
    html += `<polygon points="${poly(p85, p15)}" fill="#0f766e" fill-opacity="0.15"/>`;
    html += `<path d="${path(basePts)}" fill="none" stroke="#a8a29e" stroke-width="1.3" stroke-dasharray="4 3"/>`;
    html += `<path d="${path(p50)}" fill="none" stroke="#111110" stroke-width="2"/>`;
    html += `<circle cx="${xOf(steps).toFixed(1)}" cy="${yOf(p50[steps]).toFixed(1)}" r="3.5" fill="#0f766e" stroke="#ffffff" stroke-width="1.5"/>`;

    ["Today", "3M", "6M", "9M", "12M"].forEach((lbl, idx) => {
      html += `<text x="${xOf(idx * 3).toFixed(1)}" y="${H - 6}" text-anchor="middle" font-size="9" fill="#726f67">${lbl}</text>`;
    });
    coneSvg.innerHTML = html;

    const pill = document.getElementById("ptConePill");
    if (pill) pill.textContent = `P50 ${fmtK(p50[steps])} (+${retAfter.toFixed(1)}%)`;
  }

  // 2. Distribución de Cola CVaR 5% (Limit ciega vs ShieldOrder)
  const cvarSvg = document.getElementById("ptCvarDensitySvg");
  if (cvarSvg) {
    const W = 340, H = 165, pL = 18, pR = 14, pT = 16, pB = 24;
    const ptsBlind = [], ptsShield = [];
    const clipBoost = Math.max(0.15, Math.min(1.0, shieldIdx));
    for (let i = 0; i <= 40; i++) {
      const xVal = -38 + (i / 40) * 62;
      const x = pL + (i / 40) * (W - pL - pR);
      const bY = Math.exp(-Math.pow((xVal + 1.4) / 9.5, 2)) * 0.78 + Math.exp(-Math.pow((xVal + 21) / 6.2, 2)) * 0.31;
      const sY = Math.exp(-Math.pow((xVal - (1.8 + clipBoost * 0.8)) / 8.0, 2)) * 0.92 + Math.exp(-Math.pow((xVal + 14) / 4.8, 2)) * (0.22 - clipBoost * 0.14);
      ptsBlind.push([x, H - pB - bY * (H - pT - pB)]);
      ptsShield.push([x, H - pB - sY * (H - pT - pB)]);
    }
    const area = (pts) => `M${pts[0][0].toFixed(1)},${H - pB} ` + pts.map((p) => `L${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ") + ` L${pts[pts.length - 1][0].toFixed(1)},${H - pB} Z`;
    const stroke = (pts) => pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");

    const blindTail = -28.9;
    const shieldTail = Number((-28.9 + 7.4 * clipBoost).toFixed(1));
    const gainPp = Number((shieldTail - blindTail).toFixed(1));
    const cvarBlindX = pL + ((blindTail + 38) / 62) * (W - pL - pR);
    const cvarShieldX = pL + ((shieldTail + 38) / 62) * (W - pL - pR);

    let html = `<line x1="${pL}" y1="${H - pB}" x2="${W - pR}" y2="${H - pB}" stroke="#e7e4dc" stroke-width="1"/>`;
    html += `<path d="${area(ptsBlind)}" fill="#b91c1c" fill-opacity="0.10"/>`;
    html += `<path d="${stroke(ptsBlind)}" fill="none" stroke="#b91c1c" stroke-width="1.35" stroke-dasharray="3 3"/>`;
    html += `<path d="${area(ptsShield)}" fill="#0f766e" fill-opacity="0.18"/>`;
    html += `<path d="${stroke(ptsShield)}" fill="none" stroke="#0f766e" stroke-width="2"/>`;
    html += `<line x1="${cvarBlindX.toFixed(1)}" y1="${pT + 14}" x2="${cvarBlindX.toFixed(1)}" y2="${H - pB}" stroke="#b91c1c" stroke-width="1"/>`;
    html += `<line x1="${cvarShieldX.toFixed(1)}" y1="${pT + 6}" x2="${cvarShieldX.toFixed(1)}" y2="${H - pB}" stroke="#0f766e" stroke-width="1.3"/>`;
    html += `<text x="${(cvarBlindX - 4).toFixed(1)}" y="${pT + 22}" text-anchor="end" fill="#b91c1c" font-size="8.5" font-family="JetBrains Mono,monospace">${blindTail}%</text>`;
    html += `<text x="${(cvarShieldX + 5).toFixed(1)}" y="${pT + 11}" text-anchor="start" fill="#0f766e" font-size="8.5" font-weight="600" font-family="JetBrains Mono,monospace">${shieldTail}% Shield</text>`;
    [
      [-30, "-30%"],
      [-15, "-15%"],
      [0, "0%"],
      [15, "+15%"],
    ].forEach(([val, lbl]) => {
      const x = pL + ((val + 38) / 62) * (W - pL - pR);
      html += `<text x="${x.toFixed(1)}" y="${H - 7}" text-anchor="middle" font-size="8.5" fill="#726f67" font-family="JetBrains Mono,monospace">${lbl}</text>`;
    });
    cvarSvg.innerHTML = html;

    const cPill = document.getElementById("ptCvarPill");
    if (cPill) cPill.textContent = `+${gainPp.toFixed(1)} pp CVaR`;
  }
}

// ============================================================
// PORTFOLIO INTELLIGENCE OS (VELORA BENTO DASHBOARD)
// ============================================================
function renderHeroSparkline(svgId, values, color = "rgba(255,255,255,0.72)") {
  const svg = document.getElementById(svgId);
  if (!svg || !values.length) return;
  const W = 64, H = 22;
  const maxV = Math.max(...values, 1);
  const bw = 3.2, gap = (W - values.length * bw) / Math.max(1, values.length - 1);
  svg.innerHTML = values
    .map((v, i) => {
      const h = Math.max(3, (v / maxV) * (H - 2));
      const x = i * (bw + gap);
      const y = H - h;
      const op = (0.35 + (i / values.length) * 0.65).toFixed(2);
      return `<rect x="${x.toFixed(1)}" y="${y.toFixed(1)}" width="${bw}" height="${h.toFixed(1)}" rx="1.6" fill="${color}" fill-opacity="${op}"/>`;
    })
    .join("");
}

function renderVeloraPortfolioDashboard(imp) {
  if (!imp || !imp.before || !imp.after) return;
  const b = imp.before;
  const a = imp.after;
  const d = imp.deltas || {};
  const p = imp.profile_used || {};
  const adv = imp.order_advisor || {};

  const setTxt = (id, txt) => {
    const el = document.getElementById(id);
    if (el) el.textContent = txt;
  };

  // 1. HERO 4 GLASS KPIs + SPARKLINES
  setTxt("pfHeroNav", `$${Math.round(a.total_nav_usd).toLocaleString("en-US")}`);
  setTxt("pfHeroCashSub", `Cash ${a.cash_pct}%`);
  setTxt("pfHeroNavDelta", `${a.positions.length} assets`);
  renderHeroSparkline("pfSparkNav", [62, 65, 64, 70, 73, 76, 79, 82, 85, 88, 92, 96]);

  setTxt("pfHeroRet", `+${Number(a.expected_return_pct).toFixed(1)}%`);
  setTxt("pfHeroRetGoal", `Goal ${Number(p.target_annual_return_pct || 11).toFixed(1)}%`);
  const dRet = Number(d.expected_return_delta_pct || 0);
  const retBadge = document.getElementById("pfHeroRetDelta");
  if (retBadge) {
    retBadge.textContent = `${dRet >= 0 ? "+" : ""}${dRet.toFixed(2)}%`;
    retBadge.className = `pf-gk-badge ${dRet >= 0 ? "positive" : "warning"}`;
  }
  renderHeroSparkline("pfSparkRet", [48, 52, 55, 58, 63, 66, 70, 74, 78, 83, 89, 95], "#86efac");

  const maxVol = Number(p.max_portfolio_volatility_pct || 18.5);
  setTxt("pfHeroVol", `${Number(a.volatility_pct).toFixed(1)}%`);
  setTxt("pfHeroVolCap", `Cap ${maxVol.toFixed(1)}%`);
  const dVol = Number(d.volatility_delta_pct || 0);
  const volBadge = document.getElementById("pfHeroVolDelta");
  if (volBadge) {
    volBadge.textContent = `${dVol >= 0 ? "+" : ""}${dVol.toFixed(2)}%`;
    volBadge.className = `pf-gk-badge ${a.volatility_pct <= maxVol ? "positive" : "warning"}`;
  }
  renderHeroSparkline("pfSparkVol", [68, 72, 66, 63, 70, 74, 69, 65, 62, 67, 64, Math.min(98, a.volatility_pct * 4)], "#99f6e4");

  setTxt("pfHeroFit", `${imp.fit_score}/100`);
  setTxt("pfHeroBetaSub", `Beta ${Number(a.beta).toFixed(2)}`);
  const warnCount = (imp.warnings || []).length;
  const alBadge = document.getElementById("pfHeroAlertsBadge");
  if (alBadge) {
    alBadge.textContent = warnCount === 0 ? "No alerts" : `${warnCount} alert${warnCount > 1 ? "s" : ""}`;
    alBadge.className = `pf-gk-badge ${warnCount === 0 ? "positive" : "warning"}`;
  }
  renderHeroSparkline("pfSparkFit", [70, 74, 76, 80, 78, 84, 86, 88, 90, 91, 93, imp.fit_score], "#fde68a");

  // 2. BENTO CARD 1: LOLLIPOP PROJECTION CHART
  renderVeloraLollipopChart(imp, state.portfolioChartMonths || 12);

  // 3. BENTO CARD 2: SEGMENTED 28-TICK RADIAL RISK GAUGE
  renderVeloraRadialGauge(imp);

  // 4. BENTO CARD 3: DARK ATMOSPHERIC SHIELDORDER ADVISOR CARD
  const shieldIdx = computeShieldProtectionIndex();
  const shieldPct = Math.round(Math.max(15, Math.min(99, shieldIdx * 100)));
  setTxt("pfDarkOptQty", adv.recommended_qty !== undefined ? `${adv.recommended_qty} sh` : "--");
  setTxt("pfDarkMode", adv.recommended_mode_label ? adv.recommended_mode_label.split(" ")[0] + " " + (adv.recommended_mode_label.split(" ")[1] || "") : "Adaptive 3Z");
  setTxt("pfDarkShieldPct", `${shieldPct}%`);
  const sf = document.getElementById("pfDarkShieldFill");
  if (sf) sf.style.width = `${shieldPct}%`;
  setTxt("pfDarkSharpeVal", `${Number(a.sharpe_ratio).toFixed(2)} Sharpe`);
  const shf = document.getElementById("pfDarkSharpeFill");
  if (shf) shf.style.width = `${Math.min(100, Math.max(20, a.sharpe_ratio * 78))}%`;
  setTxt("pfDarkCalloutTitle", adv.archetype_title || imp.fit_label);
  setTxt("pfDarkCalloutSub", `${imp.symbol} · Suggested limit $${Number(adv.recommended_limit_price || imp.limit_price).toFixed(2)} · ${adv.recommended_tif || "GTC"}`);

  // 5. BENTO CARD 4: SEGMENTED COMPOSITION BAR & RISK PILLARS
  const investedUsd = Math.max(0, a.total_nav_usd - a.cash_usd);
  setTxt("pfCompEquityVal", `$${Math.round(investedUsd).toLocaleString("en-US")}`);
  const targetPos = a.positions.find((pos) => pos.symbol === imp.symbol);
  const targetW = targetPos ? targetPos.weight_pct : 0;
  const cashW = Math.max(0, Number(a.cash_pct || 0));
  const coreW = Math.max(0, Number((100 - targetW - cashW).toFixed(1)));

  const segBar = document.getElementById("pfSegmentedBar");
  if (segBar) {
    segBar.innerHTML = `
      <div class="pf-seg-chunk" style="width:${Math.max(4, coreW)}%;background:#0f766e;" title="Core Equity ${coreW}%"></div>
      <div class="pf-seg-chunk" style="width:${Math.max(4, targetW)}%;background:#8b7cf6;" title="${imp.symbol} ${targetW.toFixed(1)}%"></div>
      <div class="pf-seg-chunk" style="width:${Math.max(4, cashW)}%;background:#e59a3c;" title="Cash ${cashW.toFixed(1)}%"></div>`;
  }
  const compLeg = document.getElementById("pfCompLegendGrid");
  if (compLeg) {
    compLeg.innerHTML = `
      <div class="pf-cp-item"><span><i class="dot-teal"></i>Core Equity</span><strong>${coreW.toFixed(1)}%</strong></div>
      <div class="pf-cp-item"><span><i class="dot-violet"></i>${imp.symbol}</span><strong>${targetW.toFixed(1)}%</strong></div>
      <div class="pf-cp-item"><span><i class="dot-amber"></i>Cash</span><strong>${cashW.toFixed(1)}%</strong></div>`;
  }
  setTxt("pfMiniBeta", Number(a.beta).toFixed(2));
  setTxt("pfMiniVar", `-$${Math.round(a.var_95_monthly_usd).toLocaleString("en-US")}`);
  setTxt("pfMiniEffN", `${a.effective_n}`);

  // 6. BENTO CARD 5: TOP HOLDINGS SUMMARY
  setTxt("pfCountAssets", String(a.positions.length));
  setTxt("pfPctCash", `${Number(a.cash_pct).toFixed(1)}%`);
  setTxt("pfStress10", `${a.stress_mkt_minus10_pct}%`);
  const topList = document.getElementById("pfTopHoldingsList");
  if (topList) {
    topList.innerHTML = a.positions
      .slice(0, 4)
      .map((pos) => {
        const isT = pos.symbol === imp.symbol;
        const maxSingle = Number(p.max_single_position_pct || 15);
        const over = pos.weight_pct > maxSingle;
        return `
          <div class="pf-th-row">
            <div class="pf-th-left">
              <span class="pf-th-avatar ${isT ? "target" : ""}">${pos.symbol.slice(0, 4)}</span>
              <div>
                <strong>${pos.symbol} ${isT ? "· Order" : ""}</strong>
                <small>${pos.sector} · β ${Number(pos.beta).toFixed(2)}</small>
              </div>
            </div>
            <div class="pf-th-right">
              <span class="pill ${over ? "pill-red" : isT ? "pill-green" : "pill-slate"}">${pos.weight_pct.toFixed(1)}%</span>
            </div>
          </div>`;
      })
      .join("");
  }

  // 7. BENTO CARD 6: PAIRED ROUNDED PILL BAR SECTOR FLOW
  renderVeloraSectorPairedChart(imp);
}

function renderVeloraLollipopChart(imp, months = 12) {
  const svg = document.getElementById("pfLollipopSvg");
  if (!svg || !imp) return;
  const nav = Math.max(1000, Number(imp.after.total_nav_usd || 100000));
  const rAnn = Number(imp.after.expected_return_pct || 10) / 100.0;
  const rBase = Number(imp.before.expected_return_pct || 9.5) / 100.0;
  const nPts = 10;
  const pts = [];
  for (let i = 1; i <= nPts; i++) {
    const frac = (i / nPts) * (months / 12.0);
    const wave = Math.sin(i * 0.85) * 0.012;
    const val = nav * (1 + rAnn * frac + wave);
    const base = nav * (1 + rBase * frac);
    const tone = i >= 7 ? "#0f766e" : i >= 4 ? "#8b7cf6" : "#e59a3c";
    const mLbl = `M${Math.max(1, Math.round((i / nPts) * months))}`;
    pts.push({ label: mLbl, val, base, tone });
  }

  const endVal = pts[pts.length - 1].val;
  const pctGain = ((endVal / nav - 1) * 100).toFixed(1);
  const hl = document.getElementById("pfLollipopHeadline");
  if (hl) hl.textContent = `$${Math.round(endVal).toLocaleString("en-US")}`;
  const dp = document.getElementById("pfLollipopDeltaPill");
  if (dp) dp.textContent = `+${pctGain}% over ${months}M`;

  const W = 460, H = 175, pL = 42, pR = 16, pT = 32, pB = 24;
  const minV = Math.min(...pts.map((x) => x.val), nav) * 0.96;
  const maxV = Math.max(...pts.map((x) => x.val)) * 1.03;
  const xAt = (i) => pL + (i / (nPts - 1)) * (W - pL - pR);
  const yAt = (v) => pT + ((maxV - v) / Math.max(1, maxV - minV)) * (H - pT - pB);

  let peakIdx = 0;
  pts.forEach((p, idx) => { if (p.val > pts[peakIdx].val) peakIdx = idx; });

  let html = "";
  [minV + (maxV - minV) * 0.2, (minV + maxV) / 2, maxV - (maxV - minV) * 0.1].forEach((tv) => {
    const y = yAt(tv).toFixed(1);
    html += `<line x1="${pL}" y1="${y}" x2="${W - pR}" y2="${y}" stroke="#f1efe9" stroke-width="1"/>`;
    html += `<text x="${pL - 7}" y="${(+y + 3).toFixed(1)}" text-anchor="end" font-size="9" fill="#8b877d" font-family="JetBrains Mono,monospace">$${Math.round(tv / 1000)}k</text>`;
  });

  pts.forEach((p, i) => {
    const x = xAt(i), y = yAt(p.val);
    const isPeak = i === peakIdx;
    html += `<line x1="${x.toFixed(1)}" y1="${y.toFixed(1)}" x2="${x.toFixed(1)}" y2="${H - pB}" stroke="${p.tone}" stroke-width="${isPeak ? 2.8 : 2}" stroke-opacity="${isPeak ? 0.95 : 0.45}" stroke-linecap="round"/>`;
    html += `<circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="${isPeak ? 5.2 : 3.8}" fill="${p.tone}" stroke="#ffffff" stroke-width="1.8"><title>${p.label}: $${Math.round(p.val).toLocaleString("en-US")}</title></circle>`;
    html += `<text x="${x.toFixed(1)}" y="${H - 7}" text-anchor="middle" font-size="9" fill="${isPeak ? "#111110" : "#8b877d"}" font-weight="${isPeak ? "700" : "500"}">${p.label}</text>`;
  });

  const px = Math.min(W - 115, Math.max(pL + 50, xAt(peakIdx)));
  const py = Math.max(16, yAt(pts[peakIdx].val) - 18);
  html += `<rect x="${(px - 56).toFixed(1)}" y="${(py - 12).toFixed(1)}" width="112" height="20" rx="10" fill="#102329"/>`;
  html += `<text x="${px.toFixed(1)}" y="${(py + 1.5).toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#ffffff" font-family="JetBrains Mono,monospace">$${Math.round(pts[peakIdx].val).toLocaleString("en-US")} Peak</text>`;
  svg.innerHTML = html;
}

function renderVeloraRadialGauge(imp) {
  const svg = document.getElementById("pfRadialGaugeSvg");
  if (!svg || !imp) return;
  const maxVol = Number((imp.profile_used && imp.profile_used.max_portfolio_volatility_pct) || 18.5);
  const curVol = Number(imp.before.volatility_pct || 14.5);
  const afterVol = Number(imp.after.volatility_pct || 15.0);
  const ratio = Math.min(1.15, Math.max(0.05, afterVol / Math.max(1, maxVol)));
  const pct = Math.round(ratio * 100);
  const headroom = Number((maxVol - afterVol).toFixed(1));

  const ticks = 28;
  const cx = 130, cy = 128, rIn = 76, rOut = 96;
  const activeTicks = Math.min(ticks, Math.round(Math.min(1, ratio) * ticks));
  const activeCol = ratio > 1.0 ? "#b91c1c" : ratio > 0.85 ? "#d97706" : "#0f766e";

  let html = "";
  for (let i = 0; i < ticks; i++) {
    const a = Math.PI + (i / (ticks - 1)) * Math.PI;
    const x1 = cx + Math.cos(a) * rIn;
    const y1 = cy + Math.sin(a) * rIn;
    const x2 = cx + Math.cos(a) * rOut;
    const y2 = cy + Math.sin(a) * rOut;
    const isOn = i < activeTicks;
    html += `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${isOn ? activeCol : "#e7e4dc"}" stroke-width="5.2" stroke-linecap="round"/>`;
  }
  html += `<text x="${cx}" y="${cy - 22}" text-anchor="middle" font-size="30" font-weight="600" fill="#111110" font-family="JetBrains Mono,monospace">${pct}%</text>`;
  html += `<text x="${cx}" y="${cy - 4}" text-anchor="middle" font-size="11" fill="#726f67">of volatility cap</text>`;
  svg.innerHTML = html;

  const setTxt = (id, t) => { const el = document.getElementById(id); if (el) el.textContent = t; };
  setTxt("pfGaugeCur", `${curVol.toFixed(1)}%`);
  setTxt("pfGaugeAfter", `${afterVol.toFixed(1)}%`);
  setTxt("pfGaugeHeadroom", `${headroom >= 0 ? "+" : ""}${headroom.toFixed(1)}%`);
  setTxt("pfGaugeSubtitle", `Total volatility budget: ${maxVol.toFixed(1)}%`);
  const badge = document.getElementById("pfGaugeToneBadge");
  if (badge) {
    badge.textContent = ratio > 1 ? "Over Cap" : ratio > 0.85 ? "Near Limit" : "Controlled";
    badge.className = `pf-delta-pill ${ratio > 1 ? "danger" : ratio > 0.85 ? "amber" : "positive"}`;
  }
}

function renderVeloraSectorPairedChart(imp) {
  const svg = document.getElementById("pfSectorPairedSvg");
  if (!svg || !imp || !imp.sector_comparison) return;
  const items = imp.sector_comparison.slice(0, 5);
  if (!items.length) return;

  const W = 380, H = 185, pL = 32, pR = 14, pT = 32, pB = 26;
  const maxPct = Math.max(35, ...items.map((s) => Math.max(s.before_pct, s.after_pct))) * 1.12;
  const slotW = (W - pL - pR) / items.length;
  const yOf = (v) => pT + ((maxPct - v) / maxPct) * (H - pT - pB);

  let html = "";
  [0, Math.round(maxPct / 2), Math.round(maxPct * 0.9)].forEach((tv) => {
    const y = yOf(tv).toFixed(1);
    html += `<line x1="${pL}" y1="${y}" x2="${W - pR}" y2="${y}" stroke="#f1efe9" stroke-width="1"/>`;
    html += `<text x="${pL - 6}" y="${(+y + 3).toFixed(1)}" text-anchor="end" font-size="8.5" fill="#8b877d" font-family="JetBrains Mono,monospace">${tv}%</text>`;
  });

  items.forEach((s, i) => {
    const cx = pL + i * slotW + slotW / 2;
    const bw = 13;
    const hB = Math.max(4, H - pB - yOf(s.before_pct));
    const hA = Math.max(4, H - pB - yOf(s.after_pct));
    const colB = s.is_target_sector ? "#0f766e" : "#cfe4e1";
    const colA = s.is_target_sector ? "#8b7cf6" : "#e3dffb";

    html += `<rect x="${(cx - bw - 2).toFixed(1)}" y="${(H - pB - hB).toFixed(1)}" width="${bw}" height="${hB.toFixed(1)}" rx="6.5" fill="${colB}"><title>${s.sector} Current: ${s.before_pct}%</title></rect>`;
    html += `<rect x="${(cx + 2).toFixed(1)}" y="${(H - pB - hA).toFixed(1)}" width="${bw}" height="${hA.toFixed(1)}" rx="6.5" fill="${colA}"><title>${s.sector} Post-Order: ${s.after_pct}%</title></rect>`;

    const shortSec = s.sector.length > 9 ? s.sector.slice(0, 8) + "." : s.sector;
    html += `<text x="${cx.toFixed(1)}" y="${H - 8}" text-anchor="middle" font-size="9" fill="${s.is_target_sector ? "#111110" : "#8b877d"}" font-weight="${s.is_target_sector ? "700" : "500"}">${shortSec}</text>`;

    if (s.is_target_sector) {
      const topY = Math.max(16, Math.min(H - pB - hA, H - pB - hB) - 14);
      const pillX = Math.min(W - 44, Math.max(pL + 44, cx));
      html += `<rect x="${(pillX - 38).toFixed(1)}" y="${(topY - 11).toFixed(1)}" width="76" height="19" rx="9.5" fill="#102329"/>`;
      html += `<text x="${pillX.toFixed(1)}" y="${(topY + 1.5).toFixed(1)}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#ffffff" font-family="JetBrains Mono,monospace">${s.after_pct.toFixed(1)}%</text>`;
    }
  });
  svg.innerHTML = html;
}
