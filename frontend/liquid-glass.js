/**
 * Meridian · Apple Liquid Glass Interactive Layer (v8.0)
 * Inspired by liquidglass.onemorethink.dev — zero-dependency, 0% idle CPU.
 *
 * Provides:
 *  1. Dual-theme switcher (light | dark) with radial Liquid Sweep transition
 *  2. GlassLens spring-animated sliding indicator for all segmented controls
 *  3. Range slider active-track fill sync (including dynamically rendered sliders)
 *  4. Search clear droplet (emerges when text is present, melts back when empty)
 *  5. Render-on-demand cursor-tracking specular sheen on desktop fine pointers
 *  6. Gentle scroll parallax on ambient refraction orbs (honors reduced motion)
 */

(function () {
  "use strict";

  const THEME_KEY = "meridian_theme";
  const prefersReducedMotion = () =>
    window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const hasFinePointer = () =>
    window.matchMedia && window.matchMedia("(pointer: fine)").matches;

  // ==========================================================================
  // 1. THEME CONTROLLER + RADIAL SWEEP WAVE
  // ==========================================================================
  function getCurrentTheme() {
    return document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function applyTheme(theme, persist = true) {
    const next = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", next);
    if (persist) {
      try {
        localStorage.setItem(THEME_KEY, next);
      } catch (e) {}
    }
    const btn = document.getElementById("btnToggleTheme");
    if (btn) {
      const label = next === "dark" ? "Switch to Light Liquid Glass" : "Switch to Dark Liquid Glass";
      btn.setAttribute("aria-label", label);
      btn.setAttribute("title", label);
      btn.setAttribute("aria-pressed", String(next === "dark"));
    }
    window.dispatchEvent(new CustomEvent("meridian-theme-change", { detail: { theme: next } }));
  }

  function triggerSweepAndToggle(triggerEl) {
    const next = getCurrentTheme() === "dark" ? "light" : "dark";
    const sweep = document.getElementById("lgThemeSweep");
    if (!sweep || prefersReducedMotion()) {
      applyTheme(next, true);
      return;
    }

    if (triggerEl) {
      const r = triggerEl.getBoundingClientRect();
      sweep.style.setProperty("--sweep-x", `${Math.round(r.left + r.width / 2)}px`);
      sweep.style.setProperty("--sweep-y", `${Math.round(r.top + r.height / 2)}px`);
    } else {
      sweep.style.setProperty("--sweep-x", "92%");
      sweep.style.setProperty("--sweep-y", "28px");
    }

    sweep.classList.remove("active");
    void sweep.offsetWidth;
    sweep.classList.add("active");

    window.setTimeout(() => applyTheme(next, true), 95);
    window.setTimeout(() => sweep.classList.remove("active"), 660);
  }

  function initTheme() {
    let saved = "light";
    try {
      saved = localStorage.getItem(THEME_KEY) || "light";
    } catch (e) {}
    applyTheme(saved, false);

    const btn = document.getElementById("btnToggleTheme");
    if (btn) {
      btn.addEventListener("click", () => triggerSweepAndToggle(btn));
    }
  }

  // ==========================================================================
  // 2. GLASSLENS SLIDING INDICATOR FOR SEGMENTED CONTROLS & NAV
  // ==========================================================================
  const LENS_TARGETS = [
    { selector: ".ib-nav", itemSelector: ".ib-nav-item" },
    { selector: ".mode-switch-wrap", itemSelector: ".mode-sw-btn" },
    { selector: ".ticket-side-tabs", itemSelector: ".side-tab", sideTint: true },
    { selector: ".quote-subtabs", itemSelector: ".subtab-btn" },
    { selector: "#tfGroup", itemSelector: ".tf-btn" },
    { selector: "#presetSeg", itemSelector: ".pseg-btn" },
    { selector: "#pfHorizonToggle", itemSelector: ".pf-seg-btn" },
    { selector: "#advisorProfileSeg", itemSelector: ".adv-prof-btn" },
  ];

  const lensControllers = [];

  function attachGlassLens(container, opts) {
    if (!container || container.__lgLensAttached) return null;
    container.__lgLensAttached = true;

    const lens = document.createElement("span");
    lens.className = "lg-sliding-lens";
    lens.setAttribute("aria-hidden", "true");
    lens.style.opacity = "0";
    container.insertBefore(lens, container.firstChild);

    let initialized = false;
    let moveTimer = null;
    let rafPending = null;
    let pendingInstant = false;
    let lastKey = "";

    function scheduleSync(instant = false) {
      if (instant) pendingInstant = true;
      if (rafPending) return;
      rafPending = requestAnimationFrame(() => {
        const useInstant = pendingInstant;
        rafPending = null;
        pendingInstant = false;
        sync(useInstant);
      });
    }

    function sync(instant = false) {
      const active = container.querySelector(`${opts.itemSelector}.active`);
      if (!active || container.offsetWidth === 0 || active.offsetWidth === 0) {
        if (lastKey !== "hidden") {
          lens.style.opacity = "0";
          lastKey = "hidden";
        }
        return;
      }

      const x = active.offsetLeft;
      const y = active.offsetTop;
      const w = active.offsetWidth;
      const h = active.offsetHeight;
      const isSell = Boolean(opts.sideTint && active.id === "tabSell");
      const key = `${x}|${y}|${w}|${h}|${isSell ? 1 : 0}`;
      if (key === lastKey) return;
      lastKey = key;

      if (opts.sideTint) {
        lens.classList.toggle("lens-sell", isSell);
        lens.classList.toggle("lens-buy", !isSell);
      }

      if (instant || !initialized || prefersReducedMotion()) {
        const prevTrans = lens.style.transition;
        lens.style.transition = "none";
        lens.style.width = `${w}px`;
        lens.style.height = `${h}px`;
        lens.style.transform = `translate3d(${x}px, ${y}px, 0)`;
        lens.style.opacity = "1";
        void lens.offsetWidth;
        lens.style.transition = prevTrans;
        initialized = true;
      } else {
        lens.classList.add("is-moving");
        lens.style.width = `${w}px`;
        lens.style.height = `${h}px`;
        lens.style.transform = `translate3d(${x}px, ${y}px, 0)`;
        lens.style.opacity = "1";
        clearTimeout(moveTimer);
        moveTimer = setTimeout(() => lens.classList.remove("is-moving"), 360);
      }

      if (!container.hasAttribute("data-lg-lens-ready")) {
        container.setAttribute("data-lg-lens-ready", "true");
      }
    }

    const mo = new MutationObserver((records) => {
      for (let i = 0; i < records.length; i++) {
        const t = records[i].target;
        if (t !== lens && !lens.contains(t)) {
          scheduleSync(false);
          return;
        }
      }
    });
    mo.observe(container, {
      subtree: true,
      attributes: true,
      attributeFilter: ["class"],
      childList: true,
    });

    if (typeof ResizeObserver !== "undefined") {
      const ro = new ResizeObserver((entries) => {
        for (let i = 0; i < entries.length; i++) {
          if (entries[i].target !== lens) {
            scheduleSync(true);
            return;
          }
        }
      });
      ro.observe(container);
      container.querySelectorAll(opts.itemSelector).forEach((el) => ro.observe(el));
    }

    scheduleSync(true);
    const ctrl = { sync: scheduleSync };
    lensControllers.push(ctrl);
    return ctrl;
  }

  function initAllGlassLenses() {
    LENS_TARGETS.forEach((cfg) => {
      document.querySelectorAll(cfg.selector).forEach((el) => attachGlassLens(el, cfg));
    });

    // Re-sync after web fonts settle so pill widths match exact glyph widths
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(() => {
        lensControllers.forEach((c) => c.sync(true));
      });
    }
    window.addEventListener("load", () => {
      lensControllers.forEach((c) => c.sync(true));
    });
  }

  // ==========================================================================
  // 3. RANGE SLIDER ACTIVE-TRACK PROGRESS (--range-pct)
  // ==========================================================================
  function updateRangePct(input) {
    if (!input || input.type !== "range") return;
    const min = parseFloat(input.min === "" ? "0" : input.min);
    const max = parseFloat(input.max === "" ? "100" : input.max);
    const val = parseFloat(input.value === "" ? String(min) : input.value);
    const pct = max > min ? ((val - min) / (max - min)) * 100 : 0;
    input.style.setProperty("--range-pct", `${Math.max(0, Math.min(100, pct)).toFixed(2)}%`);
  }

  function initRangeProgress() {
    document.querySelectorAll('input[type="range"].atelier-range').forEach(updateRangePct);

    document.addEventListener("input", (e) => {
      if (e.target && e.target.matches && e.target.matches('input[type="range"].atelier-range')) {
        updateRangePct(e.target);
      }
    });
    document.addEventListener("change", (e) => {
      if (e.target && e.target.matches && e.target.matches('input[type="range"].atelier-range')) {
        updateRangePct(e.target);
      }
    });

    // Catch dynamically injected order-specific sliders (#orderSpecificSliders)
    const osWrap = document.getElementById("orderSpecificSliders");
    if (osWrap) {
      const mo = new MutationObserver(() => {
        osWrap.querySelectorAll('input[type="range"].atelier-range').forEach(updateRangePct);
      });
      mo.observe(osWrap, { childList: true, subtree: true });
    }
  }

  // ==========================================================================
  // 4. SEARCH CLEAR DROPLET (emerge when non-empty, melt back when empty)
  // ==========================================================================
  function initSearchClearDroplet() {
    const input = document.getElementById("searchInput");
    const btn = document.getElementById("btnClearSearch");
    const dropdown = document.getElementById("searchDropdown");
    if (!input || !btn) return;

    const refresh = () => {
      btn.classList.toggle("visible", input.value.length > 0);
    };

    input.addEventListener("input", refresh);
    input.addEventListener("focus", refresh);
    input.addEventListener("change", refresh);

    btn.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      input.value = "";
      refresh();
      if (dropdown) dropdown.classList.add("hidden");
      input.focus();
    });
    refresh();
  }

  // ==========================================================================
  // 5. RENDER-ON-DEMAND CURSOR SPECULAR SHEEN
  // ==========================================================================
  function initCursorSheen() {
    if (!hasFinePointer() || prefersReducedMotion()) return;
    const targets = document.querySelectorAll("[data-lg-sheen]");
    targets.forEach((el) => {
      let rafId = null;
      el.addEventListener(
        "pointermove",
        (ev) => {
          if (rafId) return;
          rafId = requestAnimationFrame(() => {
            rafId = null;
            const rect = el.getBoundingClientRect();
            const x = ev.clientX - rect.left;
            const y = ev.clientY - rect.top;
            el.style.setProperty("--lg-mx", `${x.toFixed(1)}px`);
            el.style.setProperty("--lg-my", `${y.toFixed(1)}px`);
            el.style.setProperty("--lg-sheen-op", "1");
          });
        },
        { passive: true }
      );
      el.addEventListener(
        "pointerleave",
        () => {
          el.style.setProperty("--lg-sheen-op", "0");
        },
        { passive: true }
      );
    });
  }

  // ==========================================================================
  // 6. SUBTLE SCROLL PARALLAX FOR AMBIENT REFRACTION ORBS
  // ==========================================================================
  function initAmbientParallax() {
    if (prefersReducedMotion()) return;
    const orbA = document.querySelector(".lg-orb.orb-a");
    const orbB = document.querySelector(".lg-orb.orb-b");
    const orbC = document.querySelector(".lg-orb.orb-c");
    if (!orbA || !orbB || !orbC) return;

    let ticking = false;
    window.addEventListener(
      "scroll",
      () => {
        if (ticking) return;
        ticking = true;
        requestAnimationFrame(() => {
          ticking = false;
          const y = window.scrollY || 0;
          orbA.style.transform = `translate3d(0, ${(y * -0.06).toFixed(1)}px, 0)`;
          orbB.style.transform = `translate3d(${(y * -0.025).toFixed(1)}px, ${(y * 0.05).toFixed(1)}px, 0)`;
          orbC.style.transform = `translate3d(${(y * 0.03).toFixed(1)}px, ${(y * -0.04).toFixed(1)}px, 0)`;
        });
      },
      { passive: true }
    );
  }

  // ==========================================================================
  // 7. KEEP CALIBRATION POPOVER CLAMPED INSIDE DESKTOP VIEWPORT
  // ==========================================================================
  function initPopoverViewportClamp() {
    const pop = document.getElementById("shieldPopoverPanel");
    const anchor = document.getElementById("shieldPluginBox");
    if (!pop || !anchor) return;

    function clamp() {
      if (pop.classList.contains("hidden") || window.innerWidth <= 1120) return;
      const box = anchor.getBoundingClientRect();
      const vh = window.innerHeight;
      const popH = Math.min(pop.scrollHeight + 4, vh - 108);
      const desiredViewportTop = Math.max(82, Math.min(vh - popH - 18, box.top - popH * 0.45));
      pop.style.top = `${Math.round(desiredViewportTop - box.top)}px`;
    }

    const mo = new MutationObserver(() => {
      if (!pop.classList.contains("hidden")) {
        requestAnimationFrame(clamp);
      }
    });
    mo.observe(pop, { attributes: true, attributeFilter: ["class"] });
    window.addEventListener("resize", clamp, { passive: true });
  }

  // Expose tiny helper for app.js
  window.MeridianGlass = {
    getTheme: getCurrentTheme,
    setTheme: (t) => applyTheme(t, true),
    toggleTheme: triggerSweepAndToggle,
    syncLenses: (instant = false) => lensControllers.forEach((c) => c.sync(instant)),
    syncRanges: () => document.querySelectorAll('input[type="range"].atelier-range').forEach(updateRangePct),
  };

  document.addEventListener("DOMContentLoaded", () => {
    initTheme();
    initAllGlassLenses();
    initRangeProgress();
    initSearchClearDroplet();
    initCursorSheen();
    initAmbientParallax();
    initPopoverViewportClamp();
  });
})();
