(() => {
  "use strict";

  const flow = window.FStarsFlow;
  const tg = window.Telegram?.WebApp || null;
  if (tg) {
    try {
      tg.ready();
      tg.expand();
    } catch {
      // ignore outside Telegram WebView
    }
  }

  const CUSTOM_STORAGE_KEY = "fstars_custom_v1";
  const THEME_LABELS = {
    creamy: "Qaymoq Stone",
    ios_frost: "Nordic Slate",
    emerald_jade: "Zumrad Mint",
    ocean_cobalt: "Okean Ko‘k",
    rose_velvet: "Marjon Silk",
    monochrome: "Minimal Ink",
  };
  const GLASS_LABELS = {
    solid: "Tactile Card",
    matte: "Frost Card",
    liquid: "Translucent Glass",
  };
  const GLASS_EFFECT_LABELS = {
    liquid: "Liquid Glass",
    blur: "Klassik blur",
  };
  const DOCK_LABELS = {
    floating: "Suzuvchi navbar",
    full: "To‘liq navbar",
    icons: "Ikonkali dock",
  };
  const THEME_BG_MAP = {
    light: {
      creamy: "#F5F4F0",
      ios_frost: "#F3F5F9",
      emerald_jade: "#F1F6F3",
      ocean_cobalt: "#F0F5FA",
      rose_velvet: "#FAF3F5",
      monochrome: "#F6F6F7",
    },
    dark: {
      creamy: "#101010",
      ios_frost: "#090D16",
      emerald_jade: "#07100D",
      ocean_cobalt: "#060D17",
      rose_velvet: "#140A0E",
      monochrome: "#070709",
    },
  };

  function createDefaultCustom() {
    return {
      configVersion: 4,
      schemeMode: "dark",
      theme: "creamy",
      accent: "auto",
      glassStyle: "liquid",
      glassEffect: "liquid",
      blurPx: 24,
      radius: "standard",
      font: "onest",
      density: "comfortable",
      showGlassObjects: true,
      reducedMotion: false,
      dockStyle: "floating",
      gridMode: "triple",
      startView: "stars",
      modules: {
        stars: true,
        premium: true,
        gifts: true,
        rent: true,
        nft: true,
      },
      showBalance: true,
      showStarsPresets: true,
      autoFillSelf: false,
      haptics: true,
    };
  }

  function loadCustomConfig() {
    const def = createDefaultCustom();
    try {
      const raw = localStorage.getItem(CUSTOM_STORAGE_KEY);
      if (!raw) return def;
      const parsed = JSON.parse(raw);
      const merged = {
        ...def,
        ...parsed,
        modules: { ...def.modules, ...(parsed.modules || {}) },
      };
      if (!parsed.configVersion || Number(parsed.configVersion) < 4) {
        merged.gridMode = "triple";
        if (merged.font === "jakarta" || !merged.font) merged.font = "onest";
        merged.configVersion = 4;
      }
      return merged;
    } catch {
      return def;
    }
  }

  const state = {
    view: "stars",
    user: null,
    apiBalance: null,
    pricing: { stars: null, premium: [], nft_rent: null, nft_buy: null },
    scrollPositions: new Map(),
    bootstrapLoading: false,
    giftsLoading: false,
    rentalsSeq: 0,
    services: {},
    starsAmount: 100,
    premiumMonths: 3,

    gifts: [],
    giftsLoaded: false,
    giftFilter: "all",
    giftSearch: "",

    rentSubtab: "market",
    rentFilters: {},
    favorites: new Map(),
    savedOnly: false,
    rentSeenCursors: new Set(),
    rentAttrSeq: 0,
    rentCollections: [],
    rentCollectionAddress: "",
    rentModel: "",
    rentBackdrop: "",
    rentSort: "price_per_day",
    rentSearch: "",
    rentGifts: [],
    rentCursor: "",
    rentTotal: 0,
    rentLoadingMore: false,
    rentLoaded: false,
    rentReqSeq: 0,
    myRentals: [],
    rentalsError: "",
    tgStatus: { account_link_set: false, account_link: "" },

    nftSubtab: "market",
    nftCollections: [],
    nftCollectionAddress: "",
    nftCollectionSlug: "",
    nftSort: "min_bid_asc",
    nftSearch: "",
    nftGifts: [],
    nftViewerItem: null,
    nftCursor: "",
    nftSeenCursors: new Set(),
    nftSeenAddresses: new Set(),
    nftTotal: 0,
    nftLoadingMore: false,
    nftSource: "",
    nftPaidPlanRequired: false,
    nftNotice: "",
    nftLoaded: false,
    nftReqSeq: 0,
    nftMyItems: [],
    nftColSearch: "",
    nftColSort: "on_sale",

    orders: [],
    ordersReqSeq: 0,
    bot: null,
    custom: loadCustomConfig(),
  };

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  /*
   * Liquid Glass (real refraction).
   * Every .liquid-glass-nav gets its OWN SVG filter + displacement map, generated at the
   * element's exact pixel size (and per-corner radii) so the rim refracts correctly on
   * both the wide top bar and the narrow dock. The map follows a convex-squircle bezel
   * profile and Snell's law (n = 1.5), which is what makes the edge look like thick glass.
   * SVG filters inside backdrop-filter only work in Chromium; everywhere else
   * (iOS/macOS Safari, Firefox) CSS falls back to blur + saturation + rim light.
   */
  class LiquidGlassNav {
    constructor() {
      this.defs = $("#liquid-glass-defs");
      this.surfaces = $$(".liquid-glass-nav");
      const lite = (navigator.deviceMemory && navigator.deviceMemory <= 4)
        || (navigator.hardwareConcurrency && navigator.hardwareConcurrency <= 4)
        || navigator.connection?.saveData;
      document.documentElement.toggleAttribute("data-lite", Boolean(lite));
      this.refract = !lite && !window.matchMedia("(prefers-reduced-motion: reduce)").matches && this.supportsRefraction();
      document.documentElement.setAttribute("data-lg", this.refract ? "refract" : "blur");
      this.bindInteractionState();
      if (!this.refract || !this.defs || typeof ResizeObserver === "undefined") return;

      this.profile = this.buildProfile();
      this.pending = new Set();
      this.raf = 0;
      this.observer = new ResizeObserver((entries) => {
        entries.forEach((entry) => this.pending.add(entry.target));
        if (!this.raf) {
          this.raf = requestAnimationFrame(() => {
            this.raf = 0;
            this.pending.forEach((layer) => this.build(layer));
            this.pending.clear();
          });
        }
      });
      this.surfaces.forEach((surface, i) => {
        const layer = surface.querySelector(".glass-distortion");
        if (!layer) return;
        surface.dataset.lgId = `lg-filter-${i}`;
        this.observer.observe(layer);
      });
    }

    supportsRefraction() {
      const ua = navigator.userAgent || "";
      const chromium = /Chrome\/|Chromium\//.test(ua) && !/CriOS|FxiOS|EdgiOS|OPiOS/.test(ua);
      return chromium && Boolean(window.CSS?.supports?.("backdrop-filter", 'url("#x")'));
    }

    // Lateral ray displacement across the bezel, normalised to 0..1 (index 0 = outer edge).
    buildProfile() {
      const steps = 128;
      const n = 1.5;
      const slopeGain = 1.1;
      const raw = new Float32Array(steps);
      let max = 0;
      for (let i = 0; i < steps; i += 1) {
        const x = Math.min(1, Math.max(0.002, i / (steps - 1)));
        const slope = Math.pow(1 - x, 3) * Math.pow(1 - Math.pow(1 - x, 4), -0.75);
        const theta = Math.atan(slope * slopeGain);
        const refracted = Math.asin(Math.sin(theta) / n);
        raw[i] = Math.tan(theta - refracted);
        max = Math.max(max, raw[i]);
      }
      return raw.map((v) => v / max);
    }

    readRadii(layer, w, h) {
      const cs = getComputedStyle(layer);
      const limit = Math.min(w, h) / 2;
      const px = (value) => {
        const num = Number.parseFloat(value) || 0;
        return Math.min(limit, value.includes("%") ? (num / 100) * Math.min(w, h) : num);
      };
      return {
        tl: px(cs.borderTopLeftRadius),
        tr: px(cs.borderTopRightRadius),
        br: px(cs.borderBottomRightRadius),
        bl: px(cs.borderBottomLeftRadius),
      };
    }

    build(layer) {
      const surface = layer.parentElement;
      const id = surface?.dataset.lgId;
      const w = layer.offsetWidth;
      const h = layer.offsetHeight;
      if (!id || w < 8 || h < 8) return;
      const key = `${w}x${h}`;
      if (surface.dataset.lgKey === key) return;
      surface.dataset.lgKey = key;

      const radii = this.readRadii(layer, w, h);
      const rootStyle = getComputedStyle(document.documentElement);
      // --glass-distortion (default 56) scales how hard the rim bends the backdrop.
      const strength = Math.min(1.6, Math.max(0.5, (parseFloat(rootStyle.getPropertyValue("--glass-distortion")) || 56) / 56));
      // The whole pill height is lens bezel, so the content bends across the full rim.
      const bezel = Math.min(h * 0.5, 36);
      // Never sample further than the element is tall (stays inside the backdrop image).
      const shift = Math.min(h * 0.5, bezel * 1.05 * strength) * 2;
      const mapUrl = this.renderMap(w, h, radii, bezel);
      if (!mapUrl) return;

      const NS = "http://www.w3.org/2000/svg";
      let filter = this.defs.querySelector(`#${id}`);
      if (!filter) {
        filter = document.createElementNS(NS, "filter");
        filter.setAttribute("id", id);
        filter.setAttribute("color-interpolation-filters", "sRGB");
        filter.setAttribute("filterUnits", "userSpaceOnUse");
        filter.setAttribute("primitiveUnits", "userSpaceOnUse");
        // Chromatic aberration: R, G and B are refracted with slightly different strength,
        // isolated per channel, then screen-blended back together (colour fringes on the rim).
        filter.innerHTML = `
          <feImage class="lg-map" result="map" preserveAspectRatio="none"/>
          <feDisplacementMap class="lg-r" in="SourceGraphic" in2="map" xChannelSelector="R" yChannelSelector="G" result="dr"/>
          <feColorMatrix in="dr" type="matrix" values="1 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 1 0" result="r"/>
          <feDisplacementMap class="lg-g" in="SourceGraphic" in2="map" xChannelSelector="R" yChannelSelector="G" result="dg"/>
          <feColorMatrix in="dg" type="matrix" values="0 0 0 0 0  0 1 0 0 0  0 0 0 0 0  0 0 0 1 0" result="g"/>
          <feDisplacementMap class="lg-b" in="SourceGraphic" in2="map" xChannelSelector="R" yChannelSelector="G" result="db"/>
          <feColorMatrix in="db" type="matrix" values="0 0 0 0 0  0 0 0 0 0  0 0 1 0 0  0 0 0 1 0" result="b"/>
          <feBlend in="r" in2="g" mode="screen" result="rg"/>
          <feBlend in="rg" in2="b" mode="screen"/>`;
        this.defs.appendChild(filter);
      }
      filter.setAttribute("x", "0");
      filter.setAttribute("y", "0");
      filter.setAttribute("width", String(w));
      filter.setAttribute("height", String(h));
      const image = filter.querySelector(".lg-map");
      image.setAttribute("x", "0");
      image.setAttribute("y", "0");
      image.setAttribute("width", String(w));
      image.setAttribute("height", String(h));
      image.setAttribute("href", mapUrl);
      filter.querySelector(".lg-r").setAttribute("scale", String(shift));
      filter.querySelector(".lg-g").setAttribute("scale", String(shift * 0.95));
      filter.querySelector(".lg-b").setAttribute("scale", String(shift * 0.9));
      surface.style.setProperty("--lg-filter", `url(#${id})`);
    }

    renderMap(w, h, radii, bezel) {
      const canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      const ctx = canvas.getContext("2d");
      if (!ctx) return "";
      const img = ctx.createImageData(w, h);
      const data = img.data;
      const hw = w / 2;
      const hh = h / 2;
      const last = this.profile.length - 1;

      for (let y = 0; y < h; y += 1) {
        const py = y + 0.5 - hh;
        for (let x = 0; x < w; x += 1) {
          const px = x + 0.5 - hw;
          const r = px < 0 ? (py < 0 ? radii.tl : radii.bl) : (py < 0 ? radii.tr : radii.br);
          const qx = Math.abs(px) - (hw - r);
          const qy = Math.abs(py) - (hh - r);
          let depth;
          let nx = 0;
          let ny = 0;
          if (qx > 0 && qy > 0) {
            const len = Math.hypot(qx, qy) || 1;
            depth = r - len;
            nx = (Math.sign(px) * qx) / len;
            ny = (Math.sign(py) * qy) / len;
          } else if (qx > qy) {
            depth = hw - Math.abs(px);
            nx = Math.sign(px);
          } else {
            depth = hh - Math.abs(py);
            ny = Math.sign(py);
          }
          let vx = 0;
          let vy = 0;
          if (depth >= 0 && depth < bezel) {
            const mag = this.profile[Math.min(last, Math.round((depth / bezel) * last))];
            vx = -nx * mag;   // sample from further inside: rim magnifies/bends content inward
            vy = -ny * mag;
          }
          const i = (y * w + x) * 4;
          data[i] = Math.round(127.5 + 127.5 * vx);
          data[i + 1] = Math.round(127.5 + 127.5 * vy);
          data[i + 2] = 128;
          data[i + 3] = 255;
        }
      }
      ctx.putImageData(img, 0, 0);
      return canvas.toDataURL("image/png");
    }

    bindInteractionState() {
      this.surfaces.forEach((surface) => {
        const release = () => surface.classList.remove("is-pressed");
        let frame = 0;
        surface.addEventListener("pointerdown", () => surface.classList.add("is-pressed"), { passive: true });
        surface.addEventListener("pointermove", (event) => {
          if (event.pointerType === "touch" || frame || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
          frame = requestAnimationFrame(() => {
            frame = 0;
            const box = surface.getBoundingClientRect();
            surface.style.setProperty("--mx", `${event.clientX - box.left}px`);
            surface.style.setProperty("--my", `${event.clientY - box.top}px`);
          });
        }, { passive: true });
        window.addEventListener("pointerup", release, { passive: true });
        window.addEventListener("pointercancel", release, { passive: true });
        surface.addEventListener("pointerleave", () => {
          release();
          surface.style.removeProperty("--mx");
          surface.style.removeProperty("--my");
        }, { passive: true });
      });
    }
  }

  function esc(val) {
    return String(val ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function formatUzs(num) {
    if (num == null || typeof num === "boolean" || !String(num).trim() || !Number.isFinite(Number(num))) return "—";
    const n = Math.round(Number(num));
    return `${n.toLocaleString("fr-FR")} so‘m`;
  }

  function formatNum(num) {
    if (num == null || !String(num).trim() || !Number.isFinite(Number(num))) return "—";
    return Math.round(Number(num)).toLocaleString("fr-FR");
  }

  function ico(name, size = 15, cls = "") {
    return `<svg class="svg-ico ${cls}" width="${size}" height="${size}" aria-hidden="true"><use href="#${name}"/></svg>`;
  }

  // ----- Built-in AOS (Animate On Scroll) Engine -----
  let aosObserver = null;

  function revealAosElement(el) {
    if (!el || el.classList.contains("aos-animate")) return;
    const delay = Number(el.dataset.aosDelay || 0);
    if (delay > 0 && !state.custom?.reducedMotion) {
      el.style.transitionDelay = `${delay}ms`;
    } else {
      el.style.transitionDelay = "0ms";
    }
    el.classList.add("aos-animate");
  }

  function refreshAOS(scope = document, onlyNew = false) {
    const nodes = Array.from(scope.querySelectorAll(onlyNew ? "[data-aos]:not(.aos-init)" : "[data-aos]"));
    if (!nodes.length) return;
    const noMotion =
      state.custom?.reducedMotion ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    if (noMotion || typeof IntersectionObserver === "undefined") {
      nodes.forEach((el) => {
        el.classList.add("aos-init", "aos-animate");
      });
      return;
    }

    if (!aosObserver) {
      aosObserver = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            if (entry.isIntersecting) {
              revealAosElement(entry.target);
              aosObserver.unobserve(entry.target);
            }
          });
        },
        { root: null, rootMargin: "0px 0px -20px 0px", threshold: 0.02 }
      );
    }

    const vh = window.innerHeight || 800;
    nodes.forEach((el) => {
      if (el.closest("[hidden]")) return;
      el.classList.add("aos-init");
      if (el.classList.contains("aos-animate")) return;
      const rect = el.getBoundingClientRect();
      if (rect.top < vh + 40 && rect.bottom > -20) {
        requestAnimationFrame(() => revealAosElement(el));
      } else {
        aosObserver.observe(el);
      }
    });
  }

  function pulseEl(el) {
    if (!el || state.custom?.reducedMotion) return;
    el.classList.remove("is-pulsing");
    void el.offsetWidth;
    el.classList.add("is-pulsing");
  }

  function setBtnLoading(btn, isLoading, loadingText = "Yuklanmoqda...") {
    if (!btn) return;
    if (isLoading) {
      if (!btn.dataset.prevHtml) {
        btn.dataset.prevHtml = btn.innerHTML;
      }
      btn.disabled = true;
      btn.innerHTML = `<span class="btn-spinner" aria-hidden="true"></span><span>${esc(loadingText)}</span>`;
    } else {
      btn.disabled = false;
      if (btn.dataset.prevHtml) {
        btn.innerHTML = btn.dataset.prevHtml;
        delete btn.dataset.prevHtml;
      }
    }
  }

  function makeIdempotencyKey(prefix) {
    const rand = Math.random().toString(16).slice(2, 10);
    return `${prefix}-${Date.now()}-${rand}`;
  }

  function showToast(message, isError = false) {
    const stack = $("#toast-stack");
    if (!stack) return;
    const item = document.createElement("div");
    item.className = `toast-item${isError ? " is-error" : ""}`;
    item.innerHTML = ico(isError ? "ico-alert" : "ico-check-circle", 16);
    const span = document.createElement("span");
    span.textContent = message;
    item.appendChild(span);
    stack.appendChild(item);
    setTimeout(() => {
      item.remove();
    }, 3600);
  }

  function notice(el, message, retry, label = "Qayta urinish", error = true) {
    if (!el) return;
    el.hidden = false;
    el.innerHTML = `<div class="flow-state${error ? " is-error" : ""}" role="status">
      ${ico(error ? "ico-alert" : "ico-inbox", 20)}
      <span>${esc(message)}</span>
      ${retry ? `<button type="button" class="btn-glass">${esc(label)}</button>` : ""}
    </div>`;
    if (retry) el.querySelector("button").onclick = () => retry();
  }

  function syncViewport() {
    const root = document.documentElement;
    const inset = (s) => (tg?.safeAreaInset?.[s] || 0) + (tg?.contentSafeAreaInset?.[s] || 0);
    root.style.setProperty("--flow-top", inset("top") + "px");
    root.style.setProperty("--flow-bottom", inset("bottom") + "px");
    root.style.setProperty("--flow-x", Math.max(inset("left"), inset("right")) + "px");
    const vv = window.visualViewport;
    const focused = document.activeElement?.matches("textarea,input:not([type=range]),select");
    const gap = vv && focused ? Math.max(0, innerHeight - vv.height - vv.offsetTop) : 0;
    root.toggleAttribute("data-keyboard", Boolean(focused && (gap > 80 || innerWidth < 700)));
    root.style.setProperty("--flow-keyboard", gap + "px");
    const height = Math.min(tg?.viewportStableHeight || innerHeight, vv?.height || innerHeight);
    root.style.setProperty("--flow-height", Math.round(height) + "px");
  }

  function setupViewport() {
    let frame;
    const update = () => {
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(syncViewport);
    };
    ["viewportChanged", "safeAreaChanged", "contentSafeAreaChanged"].forEach((event) => {
      try { tg?.onEvent?.(event, update); } catch { /* Older Telegram clients */ }
    });
    window.visualViewport?.addEventListener("resize", update);
    window.addEventListener("resize", update);
    document.addEventListener("focusin", update);
    document.addEventListener("focusout", update);
    const connection = () => {
      const banner = $("#flow-network");
      banner.hidden = navigator.onLine;
      banner.textContent = navigator.onLine ? "" : "Internet bilan aloqa uzildi. Ulanishni tekshiring.";
    };
    window.addEventListener("offline", connection);
    window.addEventListener("online", () => {
      connection();
      showToast("Internetga qayta ulandingiz.");
      if (!state.user) loadBootstrap();
    });
    connection();
    syncViewport();
  }

  async function apiFetch(url, options = {}) {
    const headers = { ...(options.headers || {}) };
    if (tg?.initData) {
      headers["X-Telegram-Init-Data"] = tg.initData;
    }
    if (options.body && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    const controller = new AbortController();
    const write = options.method === "POST";
    const timer = setTimeout(() => controller.abort(), write ? 45000 : 20000);
    let resp, rawBody;
    try {
      resp = await fetch(url, { ...options, headers, signal: controller.signal });
      rawBody = await resp.text();
    } catch {
      const error = new Error(write
        ? "Javob olinmadi. Takrorlashdan oldin Kabinetdagi holatni tekshiring."
        : navigator.onLine ? "Serverdan javob olinmadi. Qayta urinib ko‘ring." : "Internetga ulanishni tekshiring.");
      error.code = "NETWORK";
      throw error;
    } finally {
      clearTimeout(timer);
    }
    let data = null;
    try {
      data = rawBody ? JSON.parse(rawBody) : {};
    } catch {
      data = {
        ok: false,
        code: "INVALID_RESPONSE",
        message: `Server javobini o‘qib bo‘lmadi (HTTP ${resp.status}).`,
      };
    }
    if (!resp.ok || !data?.ok) {
      const msg =
        data?.message ||
        data?.error?.message ||
        `So‘rov xatosi (${resp.status})`;
      const safe = resp.status === 401
        ? "Sessiya tasdiqlanmadi. Ilovani Telegram botdan qayta oching."
        : resp.status >= 500 || typeof msg !== "string" || /traceback|exception|stack trace|https?:\/\/|<html/i.test(msg)
          ? "Xizmat vaqtincha javob bermayapti. Birozdan so‘ng urinib ko‘ring."
          : msg.slice(0, 220);
      const err = new Error(safe);
      err.code = data?.code || data?.error?.code || "API_ERROR";
      err.status = resp.status;
      err.data = data;
      throw err;
    }
    if (write && /\/(buy|extend)$/.test(url)) {
      if (flow.purchaseState(data.result) === "failed") {
        throw new Error("Buyurtma bajarilmadi. Kabinetdagi holatni tekshiring.");
      }
    }
    return data;
  }

  function paymentMessage(resp, success) {
    const complete = flow.purchaseState(resp.result) === "completed";
    showToast(complete ? success : "So‘rov qabul qilindi. Holatni Kabinetdan tekshiring.");
    triggerHaptic("medium");
  }

  // ----- Sliding Liquid Glass Glider -----
  const gliderTimers = new WeakMap();

  function moveGlider(container, targetBtn, withStretch = true) {
    if (!container || !targetBtn) return;
    const glider = container.querySelector(".nav-glider, .seg-glider, .dock-glider");
    if (!glider) return;
    const width = targetBtn.offsetWidth;
    const left = targetBtn.offsetLeft;
    if (width <= 0) return;

    const prevLeft = Number(glider.dataset.x || left);
    const moved = Math.abs(prevLeft - left) > 4;
    glider.dataset.x = String(left);

    glider.style.width = `${width}px`;
    glider.style.transform = `translate3d(${left}px, 0, 0)`;
    glider.classList.add("is-ready");

    const noMotion =
      state.custom?.reducedMotion ||
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (withStretch && moved && !noMotion) {
      clearTimeout(gliderTimers.get(glider));
      glider.style.scale = "1.12 0.92";
      gliderTimers.set(
        glider,
        setTimeout(() => {
          glider.style.scale = "1 1";
        }, 145)
      );
    }
  }

  function syncTrackGlider(container, withStretch = true) {
    if (!container) return;
    const active = container.querySelector(".is-active");
    if (active) moveGlider(container, active, withStretch);
  }

  function syncAllGliders(withStretch = false) {
    requestAnimationFrame(() => {
      syncTrackGlider($("#desktop-nav"), withStretch);
      syncTrackGlider($("#mobile-dock"), withStretch);
      $$(".segmented-control").forEach((ctrl) => syncTrackGlider(ctrl, withStretch));
    });
  }

  function attachTrackGliderEvents(container, btnSelector) {
    if (!container) return;
    container.addEventListener("focusin", (e) => {
      const btn = e.target.closest(btnSelector);
      if (btn && container.contains(btn)) {
        moveGlider(container, btn, true);
      }
    });
    container.addEventListener("focusout", (e) => {
      const next = e.relatedTarget;
      if (!next || !container.contains(next)) {
        syncTrackGlider(container, true);
      }
    });
  }

  function triggerHaptic(style = "light") {
    if (!state.custom?.haptics || state.custom?.reducedMotion || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    try {
      tg?.HapticFeedback?.impactOccurred?.(style);
    } catch {
      // ignore outside Telegram
    }
  }

  function resolveScheme(schemeMode) {
    if (schemeMode === "dark") return "dark";
    if (schemeMode === "light") return "light";
    const h = new Date().getHours();
    const tgDark = tg?.colorScheme === "dark";
    return tgDark || h >= 19 || h < 6 ? "dark" : "light";
  }

  function isViewEnabled(viewName) {
    if (viewName === "orders" || viewName === "design") return true;
    return Boolean(state.custom?.modules?.[viewName] !== false);
  }

  function getFirstEnabledView() {
    const order = ["stars", "premium", "gifts", "rent", "nft", "orders", "design"];
    return order.find((v) => isViewEnabled(v)) || "orders";
  }

  function applyCustomization(save = true) {
    const cfg = state.custom;
    const root = document.documentElement;
    const resolvedScheme = resolveScheme(cfg.schemeMode);

    root.setAttribute("data-scheme", resolvedScheme);
    root.setAttribute("data-theme", cfg.theme || "creamy");
    if (cfg.accent && cfg.accent !== "auto") {
      root.setAttribute("data-accent", cfg.accent);
    } else {
      root.removeAttribute("data-accent");
    }
    root.setAttribute("data-glass", cfg.glassStyle || "solid");
    root.setAttribute("data-glass-effect", cfg.glassEffect || "liquid");
    root.setAttribute("data-radius", cfg.radius || "standard");
    root.setAttribute("data-density", cfg.density || "comfortable");
    root.setAttribute("data-font", cfg.font === "jakarta" || !cfg.font ? "onest" : cfg.font);
    root.setAttribute("data-dock", cfg.dockStyle || "floating");
    root.setAttribute("data-grid", cfg.gridMode || "triple");
    if (cfg.showGlassObjects) {
      root.removeAttribute("data-objects");
    } else {
      root.setAttribute("data-objects", "off");
    }
    if (cfg.reducedMotion) {
      root.setAttribute("data-motion", "reduced");
    } else {
      root.removeAttribute("data-motion");
    }
    const blurPx = Number(cfg.blurPx ?? 18);
    const navBlurPx = Math.min(24, Math.max(8, blurPx * (2 / 3)));
    root.style.setProperty("--glass-card-blur", `${blurPx}px`);
    root.style.setProperty("--glass-blur", `${navBlurPx}px`);

    const bgHex = THEME_BG_MAP[resolvedScheme]?.[cfg.theme] || (resolvedScheme === "dark" ? "#0B0D13" : "#FAF6F0");
    $("#meta-theme-color")?.setAttribute("content", bgHex);
    try {
      tg?.setHeaderColor?.(bgHex);
      tg?.setBackgroundColor?.(bgHex);
    } catch {
      // ignore outside Telegram
    }

    // Top bar icons & balance visibility
    const schemeBtn = $("#btn-quick-scheme");
    if (schemeBtn) {
      const sun = schemeBtn.querySelector(".icon-sun");
      const moon = schemeBtn.querySelector(".icon-moon");
      if (sun) sun.hidden = resolvedScheme === "light";
      if (moon) moon.hidden = resolvedScheme === "dark";
    }
    const balBtn = $("#btn-top-balance");
    if (balBtn) balBtn.hidden = !cfg.showBalance;

    const presetsBlock = $("#stars-presets-block");
    if (presetsBlock) presetsBlock.hidden = !cfg.showStarsPresets;

    // Module visibility across desktop nav & mobile dock
    const mods = cfg.modules || {};
    ["stars", "premium", "gifts", "rent", "nft"].forEach((key) => {
      const enabled = mods[key] !== false;
      $$(`.desktop-nav .nav-segment[data-nav="${key}"]`).forEach((b) => {
        b.hidden = !enabled;
      });
    });

    ["stars", "premium", "gifts"].forEach((key) => {
      const enabled = mods[key] !== false;
      $$(`.mobile-dock .dock-btn[data-nav="${key}"]`).forEach((b) => {
        b.hidden = !enabled;
      });
    });

    const starsDock = $("#dock-stars-btn");
    starsDock.hidden = mods.stars === false && mods.premium === false;
    starsDock.dataset.nav = mods.stars === false ? "premium" : "stars";
    starsDock.querySelector("span").textContent = mods.stars === false ? "Premium" : "Stars";
    const dockNftBtn = $("#dock-nft-btn");
    if (dockNftBtn) {
      const anyNft = mods.rent !== false || mods.nft !== false;
      dockNftBtn.hidden = !anyNft;
      dockNftBtn.dataset.nav = mods.rent !== false ? "rent" : "nft";
    }
    $$("[data-promo-module]").forEach((card) => {
      card.hidden = mods[card.dataset.promoModule] === false;
    });
    const promoRail = $("#home-promo-rail");
    const primaryPromos = $$("#home-promo-primary [data-promo-module]");
    if (promoRail) {
      promoRail.hidden = !primaryPromos.some((card) => !card.hidden);
    }
    $("#mob-switch-rent")?.toggleAttribute("hidden", mods.rent === false);
    $("#mob-switch-nft")?.toggleAttribute("hidden", mods.nft === false);

    // Sync Studio UI active states
    $$("#studio-scheme-tabs [data-scheme-mode]").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.schemeMode === cfg.schemeMode)
    );
    $$("#studio-theme-grid [data-theme-id]").forEach((b) =>
      b.classList.toggle("is-selected", b.dataset.themeId === cfg.theme)
    );
    $$("#studio-accent-row [data-accent-id]").forEach((b) =>
      b.classList.toggle("is-selected", b.dataset.accentId === cfg.accent)
    );
    $$("#studio-glass-tabs [data-glass-style]").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.glassStyle === cfg.glassStyle)
    );
    $$("#studio-glass-effect-tabs [data-glass-effect]").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.glassEffect === (cfg.glassEffect || "liquid"))
    );
    const blurSlider = $("#studio-blur-slider");
    if (blurSlider) blurSlider.value = String(cfg.blurPx ?? 18);
    const blurVal = $("#studio-blur-val");
    if (blurVal) blurVal.textContent = `${cfg.blurPx ?? 18} px`;

    $$("#studio-radius-tabs [data-radius-style]").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.radiusStyle === cfg.radius)
    );
    const activeFont = cfg.font === "jakarta" || !cfg.font ? "onest" : cfg.font;
    $$("#studio-font-tabs [data-font-style]").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.fontStyle === activeFont)
    );
    $$("#studio-density-tabs [data-density-style]").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.densityStyle === cfg.density)
    );
    $$("#studio-dock-tabs [data-dock-style]").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.dockStyle === cfg.dockStyle)
    );
    $$("#studio-grid-tabs [data-grid-style]").forEach((b) =>
      b.classList.toggle("is-active", b.dataset.gridStyle === cfg.gridMode)
    );

    const startSel = $("#studio-start-view");
    if (startSel) startSel.value = cfg.startView || "stars";

    const setCheck = (id, val) => {
      const el = $(id);
      if (el) el.checked = Boolean(val);
    };
    setCheck("#tog-glass-objects", cfg.showGlassObjects);
    setCheck("#tog-reduced-motion", cfg.reducedMotion);
    setCheck("#tog-mod-stars", mods.stars !== false);
    setCheck("#tog-mod-premium", mods.premium !== false);
    setCheck("#tog-mod-gifts", mods.gifts !== false);
    setCheck("#tog-mod-rent", mods.rent !== false);
    setCheck("#tog-mod-nft", mods.nft !== false);
    setCheck("#tog-show-balance", cfg.showBalance);
    setCheck("#tog-stars-presets", cfg.showStarsPresets);
    setCheck("#tog-auto-self", cfg.autoFillSelf);
    setCheck("#tog-haptics", cfg.haptics);

    // Live summary labels
    const themeLabel = THEME_LABELS[cfg.theme] || "Qaymoq Stone";
    const schemeLabel =
      cfg.schemeMode === "auto"
        ? `Avto (${resolvedScheme === "dark" ? "Tungi" : "Kungi"})`
        : resolvedScheme === "dark"
          ? "Tungi rejim"
          : "Kungi rejim";
    const activeCount = ["stars", "premium", "gifts", "rent", "nft"].filter((k) => mods[k] !== false).length;
    const summaryText = `${themeLabel} · ${schemeLabel}`;
    const glassEffectLabel = GLASS_EFFECT_LABELS[cfg.glassEffect] || GLASS_EFFECT_LABELS.liquid;
    const subText = `${GLASS_LABELS[cfg.glassStyle] || "Tactile Card"} · ${glassEffectLabel} · ${DOCK_LABELS[cfg.dockStyle] || "Suzuvchi navbar"} · ${activeCount}/5 bo‘lim faol`;

    if ($("#design-live-summary")) $("#design-live-summary").textContent = summaryText;
    if ($("#design-live-sub")) $("#design-live-sub").textContent = subText;
    if ($("#cabinet-design-summary")) $("#cabinet-design-summary").textContent = summaryText;
    if ($("#btn-studio-scheme-label")) {
      $("#btn-studio-scheme-label").textContent =
        resolvedScheme === "dark" ? "Kungi rejimga o‘tish" : "Tungi rejimga o‘tish";
    }

    if (save) {
      try {
        localStorage.setItem(CUSTOM_STORAGE_KEY, JSON.stringify(cfg));
      } catch {
        // ignore storage quota
      }
    }

    if (!isViewEnabled(state.view)) {
      switchView(getFirstEnabledView());
    } else {
      syncAllGliders(false);
    }
  }

  // ----- Navigation -----
  function switchView(nextView) {
    const valid = ["stars", "premium", "gifts", "rent", "nft", "orders", "design"];
    let target = valid.includes(nextView) ? nextView : "stars";
    if (!isViewEnabled(target)) {
      target = getFirstEnabledView();
    }
    if (state.view !== target) {
      state.scrollPositions.set(state.view, window.scrollY);
      triggerHaptic("light");
    }
    state.view = target;
    $("#flow-stars-switch").hidden = !["stars", "premium"].includes(target) ||
      !isViewEnabled("stars") || !isViewEnabled("premium");
    $$("#flow-stars-switch [data-nav], #mobile-nft-switcher [data-nav]").forEach((button) => {
      button.classList.toggle("is-active", button.dataset.nav === target);
      button.setAttribute("aria-selected", String(button.dataset.nav === target));
    });

    $$(".view-section").forEach((sec) => {
      const active = sec.id === `view-${target}`;
      sec.hidden = !active;
      sec.classList.toggle("is-active", active);
    });

    $$(".desktop-nav .nav-segment").forEach((btn) => {
      const isCurrent = btn.dataset.nav === target;
      btn.classList.toggle("is-active", isCurrent);
      if (isCurrent) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });

    $("#btn-quick-design")?.classList.toggle("is-active", target === "design");

    $$(".mobile-dock .dock-btn").forEach((btn) => {
      const nav = btn.dataset.nav;
      const isNftDock = btn.id === "dock-nft-btn" && (target === "rent" || target === "nft");
      const isKabinetDock = nav === "orders" && (target === "orders" || target === "design");
      const isStarsDock = btn.id === "dock-stars-btn" && ["stars", "premium"].includes(target);
      const isCurrent = nav === target || isNftDock || isKabinetDock || isStarsDock;
      btn.classList.toggle("is-active", isCurrent);
      if (isCurrent) btn.setAttribute("aria-current", "page");
      else btn.removeAttribute("aria-current");
    });

    const nftSwitcher = $("#mobile-nft-switcher");
    if (nftSwitcher) {
      const bothNft = isViewEnabled("rent") && isViewEnabled("nft");
      const showSwitcher = bothNft && (target === "rent" || target === "nft");
      nftSwitcher.hidden = !showSwitcher;
      $("#mob-switch-rent")?.classList.toggle("is-active", target === "rent");
      $("#mob-switch-nft")?.classList.toggle("is-active", target === "nft");
    }

    syncAllGliders(true);
    const activeSec = $(`#view-${target}`);
    if (activeSec) {
      activeSec.querySelectorAll("[data-aos]").forEach((el) => {
        el.classList.remove("aos-animate");
      });
      refreshAOS(activeSec);
    }

    if (target === "gifts" && !state.giftsLoaded) {
      loadGifts();
    } else if (target === "rent") {
      if (!state.rentLoaded) loadRentMarketplace();
      loadMyRentals();
    } else if (target === "nft" && !state.nftLoaded) {
      loadNftMarketplace();
    } else if (target === "orders") {
      loadOrdersAndCabinet();
    }

    try {
      const homeView = isViewEnabled(state.custom.startView || "stars")
        ? state.custom.startView || "stars"
        : getFirstEnabledView();
      if (tg?.BackButton) {
        if (target !== homeView) tg.BackButton.show();
        else tg.BackButton.hide();
      }
    } catch {
      // ignore outside Telegram
    }

    requestAnimationFrame(() => {
      if (state.view === target) window.scrollTo({ top: state.scrollPositions.get(target) || 0, behavior: "instant" });
    });
  }

  function resolveInitialView() {
    const valid = ["stars", "premium", "gifts", "rent", "nft", "orders", "design"];
    const qView = new URLSearchParams(window.location.search).get("view") || "";
    const startParam = String(tg?.initDataUnsafe?.start_param || "").trim().toLowerCase();
    const candidate = [qView.trim().toLowerCase(), startParam].find((v) =>
      valid.includes(v)
    );
    if (candidate && isViewEnabled(candidate)) {
      return candidate;
    }
    return state.custom.startView || "stars";
  }

  // ----- Bootstrap & Balance -----
  async function loadBootstrap() {
    if (state.bootstrapLoading) return;
    state.bootstrapLoading = true;
    $("#btn-buy-stars").disabled = $("#btn-buy-premium").disabled = true;
    const status = $("#flow-bootstrap");
    status.hidden = false;
    status.innerHTML = '<div class="flow-state"><span class="infinite-spinner"></span>Hisob va narxlar yuklanmoqda…</div>';
    try {
      const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "";
      const data = await apiFetch(`/api/v2/bootstrap?tz=${encodeURIComponent(tz)}`);
      state.user = data.user || null;
      initFavorites();
      initInbox();
      state.apiBalance = data.api_balance || null;
      const prices = data.pricing || {};
      state.pricing = {
        stars: flow.amount(prices.stars?.unit_uzs) ? prices.stars : null,
        premium: data.premium_price_verified !== false && Array.isArray(prices.premium) ? prices.premium.filter(t =>
          [3, 6, 12].includes(Number(t?.months)) && flow.amount(t.price_uzs)) : [],
        nft_rent: prices.nft_rent || null,
        nft_buy: prices.nft_buy || null,
      };
      state.services = data.services || {};
      state.bot = data.bot || null;
      if (state.custom.autoFillSelf && state.user?.username) {
        if ($("#stars-username") && !$("#stars-username").value) {
          $("#stars-username").value = state.user.username;
        }
        if ($("#premium-username") && !$("#premium-username").value) {
          $("#premium-username").value = state.user.username;
        }
      }
      renderTopBalance();
      renderStarsSection();
      renderPremiumSection();
      renderCabinetProfile();
      renderBotStatusCard();
      const starsReady = Number(state.pricing.stars?.unit_uzs) > 0;
      const premiumReady = state.pricing.premium.some(t => Number(t.price_uzs) > 0);
      $("#btn-buy-stars").disabled = !starsReady;
      $("#btn-buy-premium").disabled = !premiumReady;
      status.hidden = true;
      if (!starsReady || !premiumReady) {
        const unavailable = [!starsReady && "Stars", !premiumReady && "Premium"].filter(Boolean).join(", ");
        notice(status, unavailable + " narxi hozircha mavjud emas.", loadBootstrap);
      }
    } catch (err) {
      state.pricing.stars = null;
      state.pricing.premium = [];
      renderStarsSection();
      renderPremiumSection();
      notice(status, err.message, loadBootstrap);
    } finally {
      state.bootstrapLoading = false;
    }
  }

  async function refreshBalance() {
    try {
      const data = await apiFetch("/api/v2/balance");
      state.apiBalance = data.result || null;
      renderTopBalance();
      renderCabinetProfile();
    } catch {
      // silent
    }
  }

  function renderTopBalance() {
    const el = $("#top-balance-value");
    if (!el) return;
    if (state.apiBalance && typeof state.apiBalance.balance_uzs !== "undefined") {
      el.textContent = formatUzs(state.apiBalance.balance_uzs);
    } else {
      el.textContent = "— so‘m";
    }
  }

  // ----- Recipient Lookup Helper -----
  async function lookupUsername(usernameRaw, previewEl) {
    const clean = String(usernameRaw || "").trim().replace(/^@+/, "");
    if (!/^[A-Za-z0-9_]{4,32}$/.test(clean)) {
      previewEl.hidden = false;
      previewEl.className = "recipient-preview is-error";
      previewEl.textContent = "To‘g‘ri Telegram @username kiriting (4–32 belgi).";
      return null;
    }

    previewEl.hidden = false;
    previewEl.className = "recipient-preview";
    previewEl.innerHTML = `<span class="field-meta">Tekshirilmoqda...</span>`;

    try {
      const resp = await apiFetch("/api/v2/getInfo", {
        method: "POST",
        body: JSON.stringify({ username: clean }),
      });
      const info = resp.result || {};
      const imgHtml = info.photo
        ? `<img class="recipient-avatar" src="${esc(info.photo)}" alt="" onerror="this.style.display='none'">`
        : `<div class="recipient-avatar" style="display:grid;place-items:center;font-weight:700;">${esc(clean[0].toUpperCase())}</div>`;
      previewEl.innerHTML = `
        ${imgHtml}
        <div class="recipient-info">
          <strong>${esc(info.name || `@${clean}`)}${info.is_premium ? ` ${ico("ico-premium", 14)}` : ""}</strong>
          <span class="mono">@${esc(clean)}${info.is_premium ? " · Telegram Premium" : ""}</span>
        </div>
      `;
      return info;
    } catch (err) {
      previewEl.className = "recipient-preview is-error";
      previewEl.textContent = err.message;
      return null;
    }
  }

  // ----- SECTION 1: STARS -----
  function renderStarsSection({ syncInput = true } = {}) {
    const starsCfg = state.pricing.stars || { unit_uzs: 0, min_amount: 50, max_amount: 1_000_000 };
    const unit = Number(starsCfg.unit_uzs || 0);
    if (!(unit > 0)) {
      for (const label of document.querySelectorAll("#stars-unit-rate,#stars-summary-unit,#stars-summary-total,#stars-limits-hint,[data-preset-price]")) {
        label.textContent = "—";
      }
      return;
    }
    const min = Number(starsCfg.min_amount || 50);
    const max = Number(starsCfg.max_amount || 1_000_000);

    if (syncInput) {
      if (state.starsAmount < min) state.starsAmount = min;
      if (state.starsAmount > max) state.starsAmount = max;
    }

    $("#stars-unit-rate").textContent = formatUzs(unit);
    $("#stars-limits-hint").textContent = `Min: ${formatNum(min)} · Max: ${formatNum(max)} Stars`;

    const amtInput = $("#stars-amount-input");
    amtInput.min = String(min);
    amtInput.max = String(max);
    if (syncInput && document.activeElement !== amtInput) {
      amtInput.value = String(state.starsAmount);
    }

    const slider = $("#stars-slider");
    slider.min = String(min);
    slider.value = String(Math.min(10000, state.starsAmount));

    $$("#stars-presets .preset-tile").forEach((btn) => {
      const val = Number(btn.dataset.stars);
      btn.classList.toggle("is-selected", val === state.starsAmount);
      const priceEl = btn.querySelector("[data-preset-price]");
      if (priceEl) {
        priceEl.textContent = formatUzs(val * unit);
      }
    });

    const rawUser = String($("#stars-username")?.value || "").trim().replace(/^@+/, "");
    $("#stars-summary-user").textContent = rawUser ? `@${rawUser}` : "@—";
    $("#stars-summary-qty").textContent = formatNum(state.starsAmount);
    $("#stars-summary-unit").textContent = formatUzs(unit);
    const totalEl = $("#stars-summary-total");
    const nextTotal = formatUzs(state.starsAmount * unit);
    if (totalEl.textContent !== nextTotal) {
      totalEl.textContent = nextTotal;
      pulseEl(totalEl);
    }
  }

  async function submitStarsOrder() {
    const btn = $("#btn-buy-stars");
    if (btn.disabled || !state.pricing.stars?.unit_uzs) return;
    const username = String($("#stars-username").value || "").trim().replace(/^@+/, "");
    const min = Number(state.pricing.stars?.min_amount || 50);
    const max = Number(state.pricing.stars?.max_amount || 1_000_000);
    const amount = Number(state.starsAmount);
    if (!/^[A-Za-z0-9_]{4,32}$/.test(username)) {
      showToast("Iltimos, to‘g‘ri @username kiriting.", true);
      $("#stars-username").focus();
      return;
    }
    if (!Number.isInteger(amount) || amount < min) {
      showToast(`Minimal miqdor ${min} Stars.`, true);
      return;
    }
    if (amount > max) {
      showToast(`Maksimal miqdor ${formatNum(max)} Stars.`, true);
      return;
    }

    const totalUzs = amount * Number(state.pricing.stars?.unit_uzs || 0);
    confirmPurchase("stars", { username, amount, sale_price_uzs: totalUzs, expected_cost_uzs: totalUzs },
      formatNum(amount) + " Stars", btn);
  }

  function confirmPurchase(kind, payload, product, source) {
    const total = flow.amount(payload.sale_price_uzs);
    if (!total) return showToast("Narx mavjud emas. Tarifni yangilang.", true);
    openSheet("Buyurtmani tasdiqlash", `
      <div class="flow-terms"><strong>${esc(product)}</strong> · @${esc(payload.username)}<br>
        Tasdiqlasangiz, balansdan ${formatUzs(total)} yechiladi.</div>
      <button type="button" class="btn-obsidian btn-full" id="confirm-purchase">Tasdiqlash · ${formatUzs(total)}</button>`);
    const button = $("#confirm-purchase");
    const key = makeIdempotencyKey(kind);
    button.onclick = async () => {
      if (button.disabled || source.disabled) return;
      setBtnLoading(button, true);
      source.disabled = true;
      try {
        const resp = await apiFetch("/api/v2/" + kind + "/buy", {
          method: "POST", body: JSON.stringify({ ...payload, idempotency_key: key }),
        });
        if (button.isConnected) closeSheet();
        paymentMessage(resp, product + " @" + payload.username + " ga yuborildi.");
        if (typeof resp.result?.balance_uzs !== "undefined") {
          state.apiBalance = { ...(state.apiBalance || {}), balance_uzs: resp.result.balance_uzs };
          renderTopBalance();
        } else refreshBalance();
      } catch (err) {
        if (button.isConnected) closeSheet();
        showToast(err.message, true);
        if (["PRICE_CHANGED", "PRICE_UNAVAILABLE"].includes(err.code)) loadBootstrap();
      } finally {
        source.disabled = state.bootstrapLoading || (kind === "stars"
          ? !state.pricing.stars?.unit_uzs : !state.pricing.premium.length);
      }
    };
  }

  // ----- SECTION 2: PREMIUM -----
  function renderPremiumSection() {
    const grid = $("#premium-tiers-grid");
    if (!grid) return;
    const tiers = state.pricing.premium.filter(t => Number(t.price_uzs) > 0 && Number(t.months) > 0);
    if (!tiers.length) {
      $("#premium-selected-label").textContent = "Tarif tanlanmagan";
      $("#premium-selected-price").textContent = "—";
      notice(grid, "Premium tariflari mavjud emas.", loadBootstrap);
      return;
    }
    if (!tiers.some(t => Number(t.months) === state.premiumMonths)) state.premiumMonths = Number(tiers[0].months);
    const baseMonthly = Number(tiers[0].price_uzs) / Number(tiers[0].months);

    grid.innerHTML = tiers
      .map((tier, idx) => {
        const months = Number(tier.months);
        const price = Number(tier.price_uzs);
        const monthly = Math.round(price / months);
        const savePct = baseMonthly > 0 ? Math.max(0, Math.round((1 - monthly / baseMonthly) * 100)) : 0;
        const selected = state.premiumMonths === months;
        return `
          <button type="button" class="premium-tier-card${selected ? " is-selected" : ""}" data-months="${months}" data-aos="fade-up" data-aos-delay="${idx * 55}" style="--i:${idx}">
            <div class="tier-header">
              <div class="tier-title-wrap">
                <span class="tier-badge-ico">${ico("ico-premium", 16)}</span>
                <strong class="tier-duration">${months} oylik Premium</strong>
              </div>
              ${savePct > 0 ? `<span class="tier-save-pill tabular">−${savePct}% tejam</span>` : ""}
            </div>
            <ul class="tier-perks">
              <li>${ico("ico-check", 14)}<span>Tezkor yuklash va 4 GB fayllar</span></li>
              <li>${ico("ico-check", 14)}<span>Ovozli xabarlarni matnga o‘girish</span></li>
              <li>${ico("ico-check", 14)}<span>Reklamasiz va profil nishoni</span></li>
            </ul>
            <div class="tier-price-block">
              <strong class="tier-price tabular">${formatUzs(price)}</strong>
              <span class="tier-monthly tabular">${formatUzs(monthly)} / oy</span>
            </div>
          </button>
        `;
      })
      .join("");

    const activeTier = tiers.find((t) => Number(t.months) === state.premiumMonths) || tiers[0];
    if (activeTier) {
      $("#premium-selected-label").textContent = `Tanlangan tarif: ${activeTier.months} oylik Premium`;
      $("#premium-selected-price").textContent = formatUzs(activeTier.price_uzs);
    }

    grid.querySelectorAll(".premium-tier-card").forEach((card) => {
      card.addEventListener("click", () => {
        state.premiumMonths = Number(card.dataset.months);
        renderPremiumSection();
      });
    });
    refreshAOS(grid);
  }

  async function submitPremiumOrder() {
    const btn = $("#btn-buy-premium");
    if (btn.disabled) return;
    const username = String($("#premium-username").value || "").trim().replace(/^@+/, "");
    if (!/^[A-Za-z0-9_]{4,32}$/.test(username)) {
      showToast("Iltimos, to‘g‘ri @username kiriting.", true);
      $("#premium-username").focus();
      return;
    }
    const activeTier = (state.pricing.premium || []).find((t) => Number(t.months) === state.premiumMonths);
    if (!(Number(activeTier?.price_uzs) > 0)) return;
    confirmPurchase("premium", {
      username, duration: state.premiumMonths, sale_price_uzs: activeTier.price_uzs,
      expected_cost_uzs: flow.amount(activeTier.price_uzs),
    }, state.premiumMonths + " oylik Premium", btn);
  }

  // ----- SECTION 3: ODDIY GIFTLAR -----
  async function loadGifts() {
    const grid = $("#gifts-grid");
    if (!grid || state.giftsLoading) return;
    state.giftsLoading = true;
    grid.innerHTML = Array.from({ length: 8 }, () => `<div class="skeleton-card"></div>`).join("");
    try {
      const data = await apiFetch("/api/v2/gifts");
      const result = data.result;
      const items = [result, result?.gifts, result?.items, result?.list].find(Array.isArray);
      if (!items) throw new Error("Gift katalogi yuklanmadi.");
      state.gifts = items;
      state.giftsLoaded = true;
      renderGiftsGrid();
    } catch (err) {
      state.gifts = [];
      state.giftsLoaded = false;
      notice(grid, err.message, loadGifts);
    } finally {
      state.giftsLoading = false;
    }
  }

  function renderGiftsGrid() {
    const grid = $("#gifts-grid");
    if (!grid) return;
    const query = String(state.giftSearch || "").trim().toLowerCase();
    const list = state.gifts.filter((g) => {
      if (state.giftFilter === "available" && !g.purchasable) return false;
      if (!query) return true;
      return String(g.title || "").toLowerCase().includes(query);
    });

    if (list.length === 0) {
      const emptyText = query
        ? `“${esc(state.giftSearch.trim())}” bo‘yicha gift topilmadi.`
        : "Hozircha bu filtrda giftlar topilmadi.";
      grid.innerHTML = `<div class="glass-card empty-state">${ico("ico-inbox", 28)}<span>${emptyText}</span></div>`;
      return;
    }

    grid.innerHTML = list
      .map((gift, idx) => {
        const available = Boolean(gift.purchasable && flow.amount(gift.price_uzs));
        const mediaHtml = gift.emoji
          ? `<div class="gift-emoji-stage" aria-hidden="true">${esc(gift.emoji)}</div>`
          : `<div class="gift-emoji-stage" aria-hidden="true">${ico("ico-gift", 34)}</div>`;
        return `
          <article class="product-card" data-aos="fade-up" data-aos-delay="${Math.min(idx, 9) * 30}" style="--i:${idx}">
            <div class="product-media">
              ${mediaHtml}
            </div>
            <div class="product-body">
              <span class="product-meta-line tabular">${ico("ico-star-fill", 11)}<span>${formatNum(gift.stars)}${gift.require_premium ? " · Premium" : ""}</span></span>
              <h3 class="product-title">${esc(gift.title || "Telegram Gift")}</h3>
              <div class="product-price-row">
                <strong class="product-price tabular">${formatUzs(gift.price_uzs)}</strong>
                ${!available ? `<span class="product-subprice">Mavjud emas</span>` : ""}
              </div>
              <button
                type="button"
                class="product-action-btn"
                data-gift-id="${esc(gift.gift_id)}"
                ${!available ? "disabled" : ""}
              >
                ${available ? "Sovg‘a qilish" : "Cheklangan"}
              </button>
            </div>
          </article>
        `;
      })
      .join("");

    grid.querySelectorAll("[data-gift-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const g = state.gifts.find((x) => String(x.gift_id) === String(btn.dataset.giftId));
        if (g) openGiftSheet(g);
      });
    });
    refreshAOS(grid);
  }

  function openGiftSheet(gift) {
    triggerHaptic("light");
    const defaultUsername = state.user?.username || "";
    openSheet(`Gift yuborish`, `
      <div class="sheet-hero-preview">
        <div class="sheet-emoji-box">${gift.emoji ? esc(gift.emoji) : ico("ico-gift", 28)}</div>
        <div class="recipient-info">
          <strong>${esc(gift.title)}</strong>
          <span class="tabular">${ico("ico-star-fill", 12)} ${formatNum(gift.stars)} · ${formatUzs(gift.price_uzs)}</span>
        </div>
      </div>

      <div class="field-block">
        <div class="field-top">
          <label for="sheet-gift-username" class="field-label">Qabul qiluvchi (@username)</label>
          ${defaultUsername ? `<button type="button" class="text-action-btn" id="sheet-gift-self">${ico("ico-user", 13)}<span>O‘zimga</span></button>` : ""}
        </div>
        <div class="glass-input-wrap">
          <span class="input-prefix">@</span>
          <input id="sheet-gift-username" class="glass-input" type="text" value="${esc(defaultUsername)}" placeholder="username" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" enterkeyhint="go">
        </div>
      </div>

      <div class="field-block">
        <div class="field-top">
          <label for="sheet-gift-comment" class="field-label">Tabrik izohi (ixtiyoriy)</label>
          <span class="field-meta">Max 128 belgi</span>
        </div>
        <div class="glass-input-wrap">
          <input id="sheet-gift-comment" class="glass-input" type="text" maxlength="128" placeholder="Tabriklayman!" enterkeyhint="send">
        </div>
      </div>

      <label class="switch-row">
        <div class="switch-row-copy">
          <strong>Anonim yuborish</strong>
          <span>Yuboruvchi ismi qabul qiluvchiga ko‘rinmaydi</span>
        </div>
        <input id="sheet-gift-anon" class="ios-switch" type="checkbox">
      </label>

      <button type="button" class="btn-obsidian btn-full" id="sheet-gift-submit">
        <span>Yuborish · ${formatUzs(gift.price_uzs)}</span>
        ${ico("ico-arrow-right", 17, "svg-ico-arrow")}
      </button>
    `);

    $("#sheet-gift-self")?.addEventListener("click", () => {
      $("#sheet-gift-username").value = defaultUsername;
    });

    $("#sheet-gift-submit")?.addEventListener("click", async () => {
      const btn = $("#sheet-gift-submit");
      if (btn.disabled || !flow.amount(gift.price_uzs)) return;
      const username = String($("#sheet-gift-username").value || "").trim().replace(/^@+/, "");
      const comment = String($("#sheet-gift-comment").value || "").trim();
      const anonymous = Boolean($("#sheet-gift-anon").checked);
      if (!/^[A-Za-z0-9_]{4,32}$/.test(username)) {
        showToast("To‘g‘ri @username kiriting.", true);
        return;
      }
      setBtnLoading(btn, true, "Yuborilmoqda...");
      try {
        const resp = await apiFetch("/api/v2/gift/buy", {
          method: "POST",
          body: JSON.stringify({
            username,
            gift_id: gift.gift_id,
            comment,
            anonymous,
            sale_price_uzs: gift.price_uzs,
            expected_cost_uzs: flow.amount(gift.price_uzs),
            idempotency_key: makeIdempotencyKey("gift"),
          }),
        });
        if (btn.isConnected) closeSheet();
        paymentMessage(resp, `"${gift.title}" @${username} ga yuborildi!`);
        if (typeof resp.result?.balance_uzs !== "undefined") {
          state.apiBalance = { ...(state.apiBalance || {}), balance_uzs: resp.result.balance_uzs };
          renderTopBalance();
        } else {
          refreshBalance();
        }
      } catch (err) {
        showToast(err.message, true);
        setBtnLoading(btn, false);
      }
    });
  }

  // ----- SECTION 4: NFT GIFT IJARA -----
  function initFavorites() {
    const user = state.user?.user_id;
    $("#rent-favorites").hidden = !user;
    if (state.favoritesUser === user) return;
    state.favoritesUser = user;
    const stored = flow.preference(user, "favorites");
    state.favorites = new Map(flow.listingPage([], Array.isArray(stored) ? stored : []).map(x => [x.nft_address, x]));
    state.savedOnly = false;
    if (state.rentLoaded) renderRentGiftsGrid();
    updateFavoriteUI();
  }

  function favoriteButton(item) {
    const saved = state.favorites.has(item.nft_address);
    return `<button type="button" class="flow-icon flow-heart" data-save="${esc(item.nft_address)}"
      aria-pressed="${saved}" aria-label="${saved ? "Saqlanganlardan olib tashlash" : "Saqlash"}: ${esc(item.nft_name)}"
      ${state.user?.user_id ? "" : "hidden"}>${ico("ico-heart", 21)}</button>`;
  }

  function updateFavoriteUI() {
    const button = $("#rent-favorites");
    button.setAttribute("aria-pressed", String(state.savedOnly));
    button.innerHTML = ico("ico-heart", 17) + `<span>Saqlanganlar · ${state.favorites.size}</span>`;
    for (const heart of $$("[data-save]")) {
      const saved = state.favorites.has(heart.dataset.save);
      heart.hidden = !state.user?.user_id;
      heart.setAttribute("aria-pressed", String(saved));
      const name = heart.getAttribute("aria-label").split(": ").slice(1).join(": ");
      heart.setAttribute("aria-label", (saved ? "Saqlanganlardan olib tashlash: " : "Saqlash: ") + name);
    }
  }

  function toggleFavorite(item) {
    if (!state.user?.user_id) return;
    const key = item.nft_address;
    if (state.favorites.has(key)) state.favorites.delete(key);
    else {
      // Store only public listing data. Always obtain a new server quote before payment.
      const allowed = ["nft_name","nft_address","number","collection_name","collection_address","model",
        "backdrop","symbol","preview_url","min_days","max_days","price_per_day_uzs","min_price_uzs"];
      const saved = Object.fromEntries(allowed.filter(k => item[k] != null).map(k => [k, item[k]]));
      state.favorites.set(key, saved);
    }
    const persisted = flow.preference(state.user.user_id, "favorites", Array.from(state.favorites.values()));
    const label = state.favorites.has(key) ? "NFT saqlandi" : "Saqlanganlardan olib tashlandi";
    showToast(persisted ? label : label + " · Faqat shu seansda");
    triggerHaptic("light");
    updateFavoriteUI();
    if (state.savedOnly) renderRentGiftsGrid();
  }

  function resetRent() {
    state.rentFilters = {};
    state.rentCollectionAddress = state.rentModel = state.rentBackdrop = state.rentSearch = "";
    state.rentSort = "price_per_day";
    $("#rent-search").value = "";
    $("#rent-sort").value = state.rentSort;
    loadRentAttributes("");
    renderRentCollectionsStrip();
    loadRentGifts(true);
  }

  function openFilters() {
    const f = state.rentFilters;
    const collections = new Map(state.rentCollections.map(c => [c.address, c.name]));
    for (const item of [...state.favorites.values(), ...state.rentGifts]) {
      if (item.collection_address && item.collection_name) collections.set(item.collection_address, item.collection_name);
    }
    const options = [...collections].filter(([id, name]) => id && name)
      .sort((a,b) => String(a[1]).localeCompare(String(b[1])))
      .map(([id, name]) => `<option value="${esc(id)}">${esc(name)}</option>`).join("");
    openSheet("Ijara filtrlari", `
      <form id="rent-filters" class="flow-form">
        <label>Kolleksiya<select class="glass-select" name="collection"><option value="">Barchasi</option>${options}</select></label>
        <fieldset><legend>Kunlik narx, so‘m</legend>
          <label>Eng kam<input name="min" type="number" min="0" step="1" inputmode="numeric" value="${f.min || ""}"></label>
          <label>Eng ko‘p<input name="max" type="number" min="1" step="1" inputmode="numeric" value="${f.max || ""}"></label>
        </fieldset>
        <label>Ijara muddati, kun<input name="days" type="number" min="1" max="365" step="1" inputmode="numeric" value="${f.days || ""}"></label>
        <label>Mavjudlik<select name="status" class="glass-select">
          <option value="">Barchasi</option><option value="available">Mavjud</option>
          <option value="unavailable">Band yoki yopiq</option><option value="unknown">Tasdiqlanmagan</option>
        </select></label>
        <span class="field-meta">Narx, muddat va holat har bir yuklangan sahifaga qo‘llanadi.</span>
        <span class="flow-error" role="alert"></span>
        <div class="flow-row"><button type="button" id="filters-clear" class="btn-glass">Tozalash</button>
        <button type="submit" class="btn-obsidian">Qo‘llash</button></div>
      </form>`);
    const form = $("#rent-filters");
    form.elements.collection.value = state.rentCollectionAddress;
    form.elements.status.value = f.status || "";
    $("#filters-clear").onclick = () => { closeSheet(); resetRent(); };
    form.onsubmit = (event) => {
      event.preventDefault();
      const { min, max, days, status, collection } = form.elements;
      if (max.value && Number(min.value) > Number(max.value)) {
        form.querySelector(".flow-error").textContent = "Eng kam narx eng yuqori narxdan oshmasligi kerak.";
        min.focus();
        return;
      }
      state.rentFilters = { min: +min.value, max: +max.value, days: +days.value, status: status.value };
      if (collection.value !== state.rentCollectionAddress) {
        state.rentCollectionAddress = collection.value;
        state.rentModel = state.rentBackdrop = "";
        loadRentAttributes(collection.value);
        renderRentCollectionsStrip();
      }
      closeSheet();
      loadRentGifts(true);
    };
  }

  async function loadRentMarketplace() {
    if (!state.rentLoadingMore) await Promise.all([loadRentCollections(), loadRentGifts(true)]);
  }

  async function loadRentCollections() {
    try {
      const data = await apiFetch("/api/v2/rent/collections");
      state.rentCollections = Array.isArray(data.result?.collections) ? data.result.collections : [];
      renderRentCollectionsStrip();
      if (state.rentSearch && !state.savedOnly &&
          flow.query(state.rentSearch, state.rentCollections, state.rentCollectionAddress).address !== state.rentCollectionAddress) loadRentGifts(true);
    } catch {
      notice($("#rent-collections-strip"), "Kolleksiyalar yuklanmadi.", loadRentCollections);
    }
  }

  function renderRentCollectionsStrip() {
    const strip = $("#rent-collections-strip");
    if (!strip) return;
    const allChip = `
      <button type="button" class="collection-chip${state.rentCollectionAddress === "" ? " is-active" : ""}" data-rent-col="">
        <div class="collection-chip-copy">
          <strong>Barcha kolleksiyalar</strong>
          <span>${formatNum(state.rentCollections.length)} ta</span>
        </div>
      </button>
    `;
    const chips = state.rentCollections.slice(0, 40).map((c) => {
      const active = state.rentCollectionAddress === c.address;
      return `
        <button type="button" class="collection-chip${active ? " is-active" : ""}" data-rent-col="${esc(c.address)}">
          ${c.preview_url ? `<img src="${esc(c.preview_url)}" alt="" loading="lazy" decoding="async">` : ""}
          <div class="collection-chip-copy">
            <strong>${esc(c.name)}</strong>
            <span class="tabular">${formatUzs(c.rent_floor_uzs)}/kun · ${formatNum(c.for_rent)} ta</span>
          </div>
        </button>
      `;
    });
    strip.innerHTML = allChip + chips.join("");

    strip.querySelectorAll("[data-rent-col]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.rentCollectionAddress = btn.dataset.rentCol || "";
        state.rentModel = "";
        state.rentBackdrop = "";
        renderRentCollectionsStrip();
        loadRentAttributes(state.rentCollectionAddress);
        loadRentGifts(true);
      });
    });
  }

  async function loadRentAttributes(collectionAddress) {
    const seq = ++state.rentAttrSeq;
    const modelSel = $("#rent-model-filter");
    const backdropSel = $("#rent-backdrop-filter");
    modelSel.hidden = backdropSel.hidden = true;
    if (!collectionAddress) {
      modelSel.hidden = true;
      backdropSel.hidden = true;
      modelSel.innerHTML = `<option value="">Barcha modellar</option>`;
      backdropSel.innerHTML = `<option value="">Barcha fonlar</option>`;
      modelSel.value = "";
      backdropSel.value = "";
      return;
    }
    try {
      const data = await apiFetch(
        `/api/v2/rent/attributes?collection_address=${encodeURIComponent(collectionAddress)}`
      );
      if (seq !== state.rentAttrSeq) return;
      const res = data.result || {};
      const attrGroups = Array.isArray(res.attributes?.attributes)
        ? res.attributes.attributes
        : Array.isArray(res.attributes)
          ? res.attributes
          : [];
      const findGroup = (trait) => {
        const hit = attrGroups.find(
          (g) => String(g?.trait_type || "").trim().toLowerCase() === trait
        );
        return Array.isArray(hit?.values) ? hit.values : [];
      };
      const models = res.models || res.Model || findGroup("model");
      const backdrops = res.backdrops || res.Backdrop || findGroup("backdrop");

      if (models.length) {
        modelSel.hidden = false;
        modelSel.innerHTML =
          `<option value="">Barcha modellar</option>` +
          models.map((m) => `<option value="${esc(m.value || m)}">${esc(m.value || m)}</option>`).join("");
        modelSel.value = "";
      } else {
        modelSel.hidden = true;
        modelSel.value = "";
      }

      if (backdrops.length) {
        backdropSel.hidden = false;
        backdropSel.innerHTML =
          `<option value="">Barcha fonlar</option>` +
          backdrops.map((b) => `<option value="${esc(b.value || b)}">${esc(b.value || b)}</option>`).join("");
        backdropSel.value = "";
      } else {
        backdropSel.hidden = true;
        backdropSel.value = "";
      }
    } catch {
      if (seq !== state.rentAttrSeq) return;
      modelSel.hidden = true;
      backdropSel.hidden = true;
      modelSel.value = "";
      backdropSel.value = "";
    }
  }

  function updateScrollSentinel(prefix, { loading = false, hasMore = false, count = 0, total = 0 } = {}) {
    const sentinel = $(`#${prefix}-scroll-sentinel`);
    const spinner = $(`#${prefix}-scroll-spinner`);
    const statusEl = $(`#${prefix}-scroll-status`);
    const moreBtn = $(`#btn-${prefix}-load-more`);
    if (!sentinel) return;

    if (count === 0 && !loading && !hasMore) {
      sentinel.hidden = true;
      return;
    }
    sentinel.hidden = false;
    if (loading) {
      if (spinner) spinner.hidden = false;
      if (statusEl) statusEl.textContent = "Yuklanmoqda...";
      if (moreBtn) moreBtn.hidden = true;
    } else if (hasMore) {
      if (spinner) spinner.hidden = true;
      if (statusEl) {
        statusEl.textContent = total > 0
          ? `${formatNum(count)} / ${formatNum(total)} ta yuklandi`
          : `${formatNum(count)} ta yuklandi`;
      }
      if (moreBtn) moreBtn.hidden = false;
    } else {
      if (spinner) spinner.hidden = true;
      if (statusEl) {
        statusEl.textContent = `Ro‘yxat oxiri · ${formatNum(count)} ta yuklandi`;
      }
      if (moreBtn) moreBtn.hidden = true;
    }
  }

  let infiniteObserver = null;

  function maybeAutoFetchVisibleSentinel(sentinelEl) {
    if (!sentinelEl || sentinelEl.hidden || sentinelEl.dataset.manual) return;
    const rect = sentinelEl.getBoundingClientRect();
    if (rect.top <= window.innerHeight + 420 && rect.bottom >= -100) {
      if (
        sentinelEl.id === "rent-scroll-sentinel" &&
        state.view === "rent" &&
        state.rentSubtab === "market" &&
        state.rentCursor &&
        !state.rentLoadingMore
      ) {
        loadRentGifts(false);
      } else if (
        sentinelEl.id === "nft-scroll-sentinel" &&
        state.view === "nft" &&
        state.nftSubtab === "market" &&
        state.nftCursor &&
        !state.nftLoadingMore
      ) {
        loadNftMarketplace(false);
      }
    }
  }

  function setupInfiniteScroll() {
    if (typeof IntersectionObserver === "undefined") return;
    if (infiniteObserver) infiniteObserver.disconnect();
    infiniteObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (!entry.isIntersecting || entry.target.dataset.manual) return;
          if (
            entry.target.id === "rent-scroll-sentinel" &&
            state.view === "rent" &&
            state.rentSubtab === "market" &&
            state.rentCursor &&
            !state.rentLoadingMore
          ) {
            loadRentGifts(false);
          } else if (
            entry.target.id === "nft-scroll-sentinel" &&
            state.view === "nft" &&
            state.nftSubtab === "market" &&
            state.nftCursor &&
            !state.nftLoadingMore
          ) {
            loadNftMarketplace(false);
          }
        });
      },
      { root: null, rootMargin: "420px 0px", threshold: 0.01 }
    );
    const rentSentinel = $("#rent-scroll-sentinel");
    const nftSentinel = $("#nft-scroll-sentinel");
    if (rentSentinel) infiniteObserver.observe(rentSentinel);
    if (nftSentinel) infiniteObserver.observe(nftSentinel);
  }

  async function loadRentGifts(reset = true) {
    const grid = $("#rent-gifts-grid");
    if (!grid) return;
    if (!reset && (state.rentLoadingMore || !state.rentCursor || state.savedOnly)) return;
    clearTimeout(state.rentSearchTimer);
    const sentinel = $("#rent-scroll-sentinel");
    delete sentinel.dataset.manual;
    updateRentTools();
    if (state.savedOnly) {
      state.rentReqSeq++;
      state.rentLoadingMore = false;
      sentinel.hidden = true;
      renderRentGiftsGrid();
      return;
    }

    if (reset) {
      state.rentCursor = "";
      state.rentTotal = 0;
      state.rentSeenCursors.clear();
      state.rentGifts = [];
      $("#rent-result").textContent = "E’lonlar yuklanmoqda…";
      grid.innerHTML = Array.from({ length: 9 }, () => `<div class="skeleton-card"></div>`).join("");
      updateScrollSentinel("rent", { loading: false, hasMore: false, count: 0 });
    } else {
      updateScrollSentinel("rent", {
        loading: true,
        hasMore: true,
        count: state.rentGifts.length,
        total: state.rentTotal,
      });
    }

    const params = new URLSearchParams({
      sort_by: state.rentSort,
      limit: "24",
    });
    const query = flow.query(state.rentSearch, state.rentCollections, state.rentCollectionAddress);
    if (query.address) params.set("collection_address", query.address);
    if (state.rentModel) params.set("model", state.rentModel);
    if (state.rentBackdrop) params.set("backdrop", state.rentBackdrop);
    if (query.term) params.set("search", query.term);
    if (!reset && state.rentCursor) params.set("cursor", state.rentCursor);

    state.rentLoadingMore = true;
    const reqSeq = ++state.rentReqSeq;
    try {
      const data = await apiFetch(`/api/v2/rent/gifts?${params.toString()}`);
      if (reqSeq !== state.rentReqSeq) return;
      if (!Array.isArray(data.result?.items)) throw new Error("E’lonlar ro‘yxatini olib bo‘lmadi.");
      const items = flow.listingPage(state.rentGifts, data.result.items);
      const cursor = data.result.cursor || "";
      state.rentCursor = state.rentSeenCursors.has(cursor) ? "" : cursor;
      if (cursor) state.rentSeenCursors.add(cursor);
      if (typeof data.result?.total_for_rent === "number") {
        state.rentTotal = data.result.total_for_rent;
      } else if (typeof data.result?.total === "number") {
        state.rentTotal = data.result.total;
      }
      state.rentLoaded = true;
      state.rentGifts.push(...items);
      const shown = renderRentGiftsGrid(reset ? null : items);
      if (!shown || !items.length) sentinel.dataset.manual = "true";
      updateScrollSentinel("rent", {
        loading: false,
        hasMore: Boolean(state.rentCursor),
        count: state.rentGifts.length,
        total: state.rentTotal,
      });
      requestAnimationFrame(() => maybeAutoFetchVisibleSentinel($("#rent-scroll-sentinel")));
    } catch (err) {
      if (reqSeq !== state.rentReqSeq) return;
      if (reset) {
        state.rentLoaded = false;
        $("#rent-result").textContent = "";
        notice(grid, err.message, () => loadRentGifts(true));
        updateScrollSentinel("rent", { loading: false, hasMore: false, count: 0 });
      } else {
        sentinel.dataset.manual = "true";
        $("#rent-result").textContent = "Keyingi sahifa yuklanmadi. Yana yuklash tugmasini bosing.";
        showToast(err.message, true);
        updateScrollSentinel("rent", {
          loading: false,
          hasMore: Boolean(state.rentCursor),
          count: state.rentGifts.length,
          total: state.rentTotal,
        });
      }
    } finally {
      if (reqSeq === state.rentReqSeq) {
        state.rentLoadingMore = false;
      }
    }
  }

  function updateRentTools() {
    const count = Object.values(state.rentFilters).filter(Boolean).length +
      [state.rentModel, state.rentBackdrop, state.rentCollectionAddress].filter(Boolean).length;
    $("#rent-filter-open span").textContent = count ? `Filtrlar · ${count}` : "Filtrlar";
    $("#rent-clear").hidden = !$("#rent-search").value;
    $("#rent-reset").hidden = !count && !state.rentSearch && state.rentSort === "price_per_day";
    $("#rent-sort").hidden = state.savedOnly;
  }

  function rentName(item) {
    const name = item.nft_name || item.collection_name || item.nft_address;
    return item.number && !name.includes("#") ? name + " #" + item.number : name;
  }

  function rentStatus(item) {
    const value = flow.availability(item);
    if (value === "available") return "Mavjud";
    if (value === "unavailable") return "Band yoki yopiq";
    return state.savedOnly ? "Qayta tekshiriladi" : "Ijara e’loni";
  }

  function rentCard(item) {
    const name = rentName(item);
    const model = [item.collection_name, item.model || item.backdrop].filter(Boolean).join(" · ");
    const price = flow.amount(item.price_per_day_uzs);
    const minimum = flow.amount(item.min_price_uzs);
    const min = flow.amount(item.min_days), max = flow.amount(item.max_days);
    const period = min && max && min <= max ? `${min}–${max} kun` : "";
    return `<article class="product-card flow-rent-card" data-rental="${esc(item.nft_address)}">
      <div class="product-media">
        ${item.preview_url ? `<img src="${esc(item.preview_url)}" alt="" loading="lazy" decoding="async">` : `<div class="gift-emoji-stage">${ico("ico-nft", 34)}</div>`}
        ${favoriteButton(item)}
      </div>
      <div class="product-body">
        <span class="flow-availability" data-state="${flow.availability(item)}">${rentStatus(item)}</span>
        <h3 class="product-title">${esc(name)}</h3>
        ${model ? `<span class="product-meta-line">${esc(model)}</span>` : ""}
        <div class="product-price-row">
          <strong class="product-price tabular">${price ? formatUzs(price) + " / kun" : "Narx tekshiriladi"}</strong>
          ${period ? `<span class="product-subprice tabular">${period}</span>` : ""}
        </div>
        ${minimum ? `<span class="field-meta tabular">Eng kam jami · ${formatUzs(minimum)}</span>` : ""}
        <button type="button" class="product-action-btn" aria-haspopup="dialog" aria-label="${esc(name)} · Batafsil">
        ${flow.availability(item) === "unavailable" || !period ? "Batafsil" : "Ijaraga olish"}</button>
      </div>
    </article>`;
  }

  function rentMatches(item) {
    const saved = state.savedOnly;
    const filters = saved ? { ...state.rentFilters, collection: state.rentCollectionAddress,
      model: state.rentModel, backdrop: state.rentBackdrop } : state.rentFilters;
    return flow.includes(item, filters, saved ? state.rentSearch : "");
  }

  function renderRentGiftsGrid(appendItems = null) {
    const grid = $("#rent-gifts-grid");
    const saved = state.savedOnly;
    const live = saved ? new Map(state.rentGifts.map(item => [item.nft_address, item])) : null;
    const source = saved ? Array.from(state.favorites.values()).reverse()
      .map(savedItem => live.get(savedItem.nft_address) || savedItem) : state.rentGifts;
    const filtered = (appendItems || source).filter(rentMatches);
    if (!appendItems || !grid.querySelector("[data-rental]")) grid.replaceChildren();
    grid.insertAdjacentHTML("beforeend", filtered.map(rentCard).join(""));
    const count = grid.childElementCount;
    $("#rent-result").textContent = saved
      ? `Saqlanganlar · ${count}. Narx tafsilotlarda qayta tekshiriladi.`
      : `${count} ta mos e’lon · ${source.length} ta yuklandi`;
    if (!count) {
      if (saved && !state.favorites.size) {
        notice(grid, "NFT kartasidagi yurakni bosing. Saqlanganlar shu yerda ko‘rinadi.",
          () => $("#rent-favorites").click(), "Katalog", false);
      } else {
        const more = !saved && state.rentCursor;
        notice(grid, more ? "Bu sahifada mos e’lon topilmadi. Keyingi sahifani tekshiring." :
          "Mos NFT topilmadi. Qidiruv yoki filtrlarni o‘zgartiring.", resetRent, "Tozalash", false);
      }
    }
    return filtered.length;
  }

  // Retain a key on an ambiguous response, including after the dialog reopens.
  const rentAttempts = new Map();
  const pendingRentals = new Set();

  function openRentSheet(item, extend = false) {
    triggerHaptic("light");
    const address = item.nft_address;
    const name = rentName(item);
    const min = extend ? 1 : flow.amount(item.min_days);
    const max = Math.min(365, flow.amount(extend ? item.extend_max_days : item.max_days) || (extend ? 30 : 0));
    const canQuote = Boolean(address && min && min <= max && (extend || flow.availability(item) !== "unavailable"));
    const preferred = extend ? 3 : state.rentFilters.days;
    let days = preferred >= min && preferred <= max ? preferred : min;
    const extra = [item.model, item.backdrop, item.symbol].filter(Boolean).join(" · ");
    const title = extend ? "Ijarani uzaytirish" : "NFT ijarasi";
    openSheet(title, `
      <div class="flow-detail">
        <div class="flow-art">
          ${item.preview_url ? `<img src="${esc(item.preview_url)}" decoding="async" alt="${esc(name)}">` : ico("ico-nft", 60)}
          ${extend ? "" : favoriteButton(item)}
        </div>
        <div class="flow-caption">
          ${item.collection_name ? `<span>${esc(item.collection_name)}</span>` : ""}
          <h3>${esc(name)}</h3>
          ${extra ? `<span>${esc(extra)}</span>` : ""}
          ${item.owner_verified === true && item.owner_name ? `<span>Egasi · ${esc(item.owner_name)}</span>` : ""}
          ${address ? `<details><summary>NFT manzili</summary><code>${esc(address)}</code></details>` : ""}
          ${extend ? "" : `<span class="flow-availability">${rentStatus(item)}</span>`}
        </div>
      </div>
      ${canQuote ? `
        <div class="field-block" id="rent-editor">
          <div class="field-top">
            <label for="rent-days-slider" class="field-label">${extend ? "Qo‘shimcha muddat" : "Ijara muddati"}</label>
            <span class="field-meta tabular">${min}–${max} kun</span>
          </div>
          <div class="amount-stepper-row">
            <button type="button" class="stepper-circle" id="rent-days-minus" aria-label="Bir kun kamaytirish">${ico("ico-minus", 17)}</button>
            <div class="amount-display-wrap"><strong class="amount-hero-input tabular" id="rent-days-val">${days}</strong> kun</div>
            <button type="button" class="stepper-circle" id="rent-days-plus" aria-label="Bir kun qo‘shish">${ico("ico-plus", 17)}</button>
          </div>
          <input id="rent-days-slider" class="ios-slider" type="range" min="${min}" max="${max}" value="${days}" ${min === max ? "disabled" : ""}>
        </div>
        <div id="rent-quote-breakdown" aria-live="polite"></div>
        <div class="flow-terms" id="rent-review" hidden></div>
        <div class="flow-row">
          <button class="btn-glass" type="button" id="rent-edit" hidden>O‘zgartirish</button>
          <button type="button" class="btn-obsidian btn-full" id="sheet-rent-buy" disabled>Hisoblanmoqda…</button>
        </div>` : `<p class="flow-state">Bu NFT uchun ijara shartlari hozir mavjud emas. Katalogni yangilang.</p>`}`);
    const heart = $("#sheet-body [data-save]");
    if (heart) heart.onclick = () => toggleFavorite(item);
    if (!canQuote) return;

    const editor = $("#rent-editor"), breakdown = $("#rent-quote-breakdown");
    const next = $("#sheet-rent-buy"), edit = $("#rent-edit"), review = $("#rent-review");
    const slider = $("#rent-days-slider"), plus = $("#rent-days-plus"), minus = $("#rent-days-minus");
    const current = () => next.isConnected && $("#action-sheet").open;
    let serial = 0, timer, quote = null, busy = false;

    function reviewMode(on) {
      editor.hidden = on;
      review.hidden = edit.hidden = !on;
      $("#sheet-title").textContent = on ? "Buyurtmani tasdiqlash" : title;
      if (!quote) return;
      review.textContent = `${name} · ${extend ? "ijaraga qo‘shimcha" : "ijara"} ${quote.days} kun. Tasdiqlasangiz, balansdan ${formatUzs(quote.total)} yechiladi. Muddat tugaganda NFTdan foydalanish huquqi tugaydi.`;
      next.textContent = on ? `Tasdiqlash · ${formatUzs(quote.total)}` :
        (extend ? "Ijarani uzaytirish" : "Ijaraga olish") + " · " + formatUzs(quote.total);
      if (on) edit.focus({ preventScroll: true });
    }

    function updateDays(value, delay = 170) {
      if (busy) return;
      days = Math.min(max, Math.max(min, Math.trunc(value)));
      const version = ++serial;
      clearTimeout(timer);
      quote = null;
      reviewMode(false);
      $("#rent-days-val").textContent = String(days);
      slider.value = String(days);
      minus.disabled = days === min;
      plus.disabled = days === max;
      next.disabled = true;
      next.textContent = "Hisoblanmoqda…";
      breakdown.textContent = "Serverdan narx olinmoqda…";
      timer = setTimeout(async () => {
        if (!current()) return;
        try {
          const resp = await apiFetch(`/api/v2/rent/quote?nft_address=${encodeURIComponent(address)}&days=${days}`);
          if (!current() || version !== serial) return;
          quote = flow.quote(resp.result?.quote, days, address);
          if (!quote) throw new Error("Ijara summasi tasdiqlanmadi.");
          breakdown.innerHTML = `<dl class="summary-list">
            ${quote.daily ? `<div class="summary-row"><dt>Bir kunlik narx</dt><dd class="tabular">${formatUzs(quote.daily)}</dd></div>` : ""}
            <div class="summary-row"><dt>${extend ? "Qo‘shimcha muddat" : "Ijara muddati"}</dt><dd>${days} kun</dd></div>
            <div class="summary-row"><dt>Jami to‘lov</dt><dd class="tabular"><strong>${formatUzs(quote.total)}</strong></dd></div>
          </dl>`;
          reviewMode(false);
          next.disabled = false;
        } catch (err) {
          if (!current() || version !== serial) return;
          breakdown.textContent = err.message;
          next.disabled = false;
          next.textContent = "Narxni qayta tekshirish";
        }
      }, delay);
    }

    minus.onclick = () => updateDays(days - 1);
    plus.onclick = () => updateDays(days + 1);
    slider.oninput = () => updateDays(Number(slider.value));
    edit.onclick = () => { if (!busy) reviewMode(false); };
    updateDays(days, 0);
    next.onclick = async event => {
      if (busy || next.disabled || !current() || event.detail > 1) return;
      if (!quote) return updateDays(days, 0);
      if (review.hidden) return reviewMode(true);
      const target = state.user?.user_id + "/" + address;
      if (pendingRentals.has(target)) return showToast("Bu NFT bo‘yicha so‘rov yuborilgan.", true);
      const action = extend ? "extend" : "buy";
      const attempt = [target, action, item.order_id, days, quote.total].join("/");
      const key = rentAttempts.get(attempt) || makeIdempotencyKey(extend ? "rext" : "rent");
      rentAttempts.set(attempt, key);
      pendingRentals.add(target);
      busy = edit.disabled = next.disabled = true;
      next.textContent = "Yuborilmoqda…";
      try {
        const resp = await apiFetch("/api/v2/rent/" + action, {
          method: "POST",
          body: JSON.stringify({ nft_address: address, days, expected_cost_uzs: quote.total,
            ...(extend ? { order_id: item.order_id || "" } : {}), idempotency_key: key }),
        });
        const pending = flow.purchaseState(resp.result) !== "completed";
        if (!pending) rentAttempts.delete(attempt);
        const present = current();
        if (present) closeSheet();
        showToast(pending ? "Buyurtma qabul qilindi. Holatini Kabinetda tekshiring."
          : extend ? `${name} ijarasi ${days} kunga uzaytirildi.` : `${name} ${days} kunga ijaraga olindi.`);
        triggerHaptic("medium");
        if (typeof resp.result?.balance_uzs !== "undefined") {
          state.apiBalance = { ...(state.apiBalance || {}), balance_uzs: resp.result.balance_uzs };
          renderTopBalance();
        } else refreshBalance();
        const refreshed = loadMyRentals();
        const orderId = resp.result?.order_id || resp.result?.order?.order_id;
        if (pending && !extend && orderId) {
          // Some providers acknowledge only an order ID. Require an actual active rental.
          const rentals = await refreshed;
          const matched = rentals?.some(r => r.nft_address === address && String(r.order_id) === String(orderId));
          if (matched) {
            rentAttempts.delete(attempt);
            if (present && next.isConnected && !$("#action-sheet").open && state.view === "rent")
              openFragmentLinkSheet({nft_address:address, nft_name:name, preview_url:item.preview_url}, true);
          }
        }
        if (present && !extend && !pending) openFragmentLinkSheet({
          nft_address: address, nft_name: name, preview_url: item.preview_url,
        }, true);
      } catch (err) {
        if (err.status >= 400 && err.status < 500) rentAttempts.delete(attempt);
        showToast(err.message, true);
        if (current()) {
          busy = edit.disabled = false;
          updateDays(days, 0);
          $("#sheet-body .flow-error")?.remove();
          const alert = document.createElement("p");
          alert.setAttribute("role", "alert");
          alert.className = "flow-error";
          alert.textContent = err.message;
          editor.before(alert);
        }
      } finally {
        pendingRentals.delete(target);
      }
    };
  }

  const FRAGMENT_GIFTS_URL = "https://fragment.com/my/gifts";

  function openExternalUrl(url) {
    const target = String(url || "").trim();
    if (!target) return;
    if (/^tc:\/\//i.test(target)) {
      window.location.href = target;
      return;
    }
    if (/^https:\/\/t\.me\//i.test(target) && tg?.openTelegramLink) {
      tg.openTelegramLink(target);
      return;
    }
    if (/^https?:\/\//i.test(target) && tg?.openLink) {
      tg.openLink(target);
      return;
    }
    window.open(target, "_blank", "noopener,noreferrer");
  }

  async function copyText(text, successMsg = "Nusxalandi") {
    const val = String(text || "").trim();
    if (!val) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(val);
      } else {
        const ta = document.createElement("textarea");
        ta.value = val;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      showToast(successMsg);
      triggerHaptic("light");
    } catch {
      showToast("Nusxalab bo‘lmadi, qo‘lda belgilab ko‘chiring.", true);
    }
  }

  function formatShortAddr(addr) {
    const s = String(addr || "").trim();
    if (s.length <= 16) return s;
    return `${s.slice(0, 8)}...${s.slice(-6)}`;
  }

  function openFragmentLinkSheet(rental = null, justRented = false, afterSave = null) {
    const current = String(state.tgStatus?.account_link || "");
    const title = justRented
      ? "Ijara faol · Fragment’ga ulash"
      : rental
        ? "NFT’ni Fragment orqali ulash"
        : "tc:// havolani sozlash";

    const rentalHeaderHtml = rental
      ? `
        <div class="sheet-hero-preview">
          <div class="sheet-emoji-box">${rental.preview_url ? `<img src="${esc(rental.preview_url)}" alt="" style="width:100%;height:100%;object-fit:cover;border-radius:12px;">` : ico("ico-nft", 26)}</div>
          <div class="recipient-info">
            <strong>${esc(rental.nft_name || "NFT Gift")}</strong>
            <span>${justRented ? "Endi uni Fragment orqali Telegram profilingizga ulang" : "Fragment profilingizga biriktirish"}</span>
          </div>
        </div>
        ${rental.nft_address ? `
          <div class="sheet-addr-row">
            <code>${esc(rental.nft_address)}</code>
            <button type="button" class="btn-glass btn-sm" id="sheet-copy-nft-addr">
              ${ico("ico-copy", 13)}
              <span>Nusxa</span>
            </button>
          </div>
        ` : ""}
      `
      : "";

    openSheet(title, `
      ${rentalHeaderHtml}
      <div class="sheet-fragment-box">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
          <strong style="font-size:13px;">Fragment orqali qanday ulanadi?</strong>
          <button type="button" class="btn-glass btn-sm" id="sheet-open-fragment">
            ${ico("ico-external", 13)}
            <span>Fragment.com/my/gifts</span>
          </button>
        </div>
        <ol>
          <li><strong>Fragment’ni oching:</strong> Yuqoridagi tugma orqali <code>fragment.com/my/gifts</code> sahifasiga kiring va Telegram akkauntingizni ulang.</li>
          <li><strong><code>tc://</code> havolani oling:</strong> Ulash (TonConnect) oynasidan shaxsiy <code>tc://account?id=...</code> havolasini nusxalang.</li>
          <li><strong>Profilga ulang:</strong> Havolani pastga joylashtiring va <strong>${rental ? "tc:// orqali ulash" : "Saqlash"}</strong> tugmasini bosing.</li>
        </ol>
      </div>

      <div class="field-block">
        <div class="field-top">
          <label for="sheet-tc-link" class="field-label">Fragment / TonConnect havolasi</label>
          <span class="field-meta mono">tc://...</span>
        </div>
        <input id="sheet-tc-link" class="glass-input mono" type="text" value="${esc(current)}" placeholder="tc://account?id=..." autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" enterkeyhint="done">
      </div>

      <div class="sheet-btn-row">
        <button type="button" class="btn-glass btn-sm" id="sheet-launch-tc">
          ${ico("ico-external", 14)}
          <span>tc:// ni ochish</span>
        </button>
        <button type="button" class="btn-obsidian btn-sm" id="sheet-tc-submit">
          ${ico("ico-link", 14)}
          <span>${rental ? "tc:// orqali ulash" : "Havolani saqlash"}</span>
        </button>
      </div>
    `);

    $("#sheet-copy-nft-addr")?.addEventListener("click", () => {
      if (rental?.nft_address) {
        copyText(rental.nft_address, "NFT manzili nusxalandi.");
      }
    });

    $("#sheet-open-fragment")?.addEventListener("click", () => {
      openExternalUrl(FRAGMENT_GIFTS_URL);
    });

    $("#sheet-launch-tc")?.addEventListener("click", () => {
      const link = String($("#sheet-tc-link")?.value || "").trim();
      if (!link.startsWith("tc://")) {
        showToast("Avval tc:// bilan boshlanuvchi havolani kiriting.", true);
        return;
      }
      openExternalUrl(link);
    });

    $("#sheet-tc-submit")?.addEventListener("click", async () => {
      const btn = $("#sheet-tc-submit");
      const link = String($("#sheet-tc-link").value || "").trim();
      if (!link.startsWith("tc://")) {
        showToast("Havola tc:// bilan boshlanishi kerak.", true);
        return;
      }
      setBtnLoading(btn, true, rental ? "Fragment’ga ulanmoqda..." : "Saqlanmoqda...");
      try {
        if (rental?.nft_address) {
          const resp = await apiFetch("/api/v2/rent/tg/display", {
            method: "POST",
            body: JSON.stringify({
              nft_address: rental.nft_address,
              account_link: link,
            }),
          });
          state.tgStatus = {
            ...(state.tgStatus || {}),
            account_link_set: true,
            account_link: link,
          };
          closeSheet();
          showToast(
            resp.result?.notice || "NFT Fragment orqali profilingizga ulash uchun yuborildi!"
          );
          triggerHaptic("medium");
          await loadMyRentals();
        } else {
          const resp = await apiFetch("/api/v2/rent/tg/account-link", {
            method: "POST",
            body: JSON.stringify({ account_link: link }),
          });
          state.tgStatus = { ...(state.tgStatus || {}), ...(resp.result || {}) };
          closeSheet();
          renderMyRentals();
          showToast("tc:// havola saqlandi.");
          if (typeof afterSave === "function") afterSave();
        }
      } catch (err) {
        showToast(err.message, true);
        setBtnLoading(btn, false);
      }
    });
  }

  async function loadMyRentals() {
    const sequence = ++state.rentalsSeq;
    if (!state.myRentals.length) $("#rent-my-list").innerHTML = '<div class="flow-state" role="status">Ijaralar yuklanmoqda…</div>';
    const [rentResult, tgRes] = await Promise.all([
      apiFetch("/api/v2/rent/my").then((value) => ({ value })).catch((error) => ({ error })),
      apiFetch("/api/v2/rent/tg/status").catch(() => ({ ok: false })),
    ]);
    if (sequence !== state.rentalsSeq) return;
    state.tgStatus = tgRes.ok && tgRes.result ? tgRes.result : { account_link_set: false, account_link: "" };
    if ("error" in rentResult) {
      state.myRentals = [];
      state.rentalsError = rentResult.error.message;
      $("#rent-my-count").textContent = "—";
      $("#cabinet-active-rentals").textContent = "—";
      renderMyRentals();
      return;
    }

    const rentals = rentResult.value.result?.items;
    if (!Array.isArray(rentals)) {
      state.myRentals = [];
      state.rentalsError = "Ijara ma’lumotlarini olib bo‘lmadi.";
      $("#rent-my-count").textContent = $("#cabinet-active-rentals").textContent = "—";
      renderMyRentals();
      return;
    }
    state.myRentals = rentals.filter(item => item && flow.rentalState(item) === "active");
    state.rentalsError = "";
    $("#rent-my-count").textContent = String(state.myRentals.length);
    $("#cabinet-active-rentals").textContent = String(state.myRentals.length);
    renderMyRentals();
    return state.myRentals;
  }

  function renderMyRentals() {
    const listEl = $("#rent-my-list");
    const linkEl = $("#tg-account-link");
    const editTopBtn = $("#btn-fragment-tc-edit");
    const st = state.tgStatus || {};
    const savedLink = String(st.account_link || "").trim();
    const hasLink = Boolean(st.account_link_set || savedLink);

    if (editTopBtn) {
      editTopBtn.innerHTML = `${ico("ico-link", 14)}<span>${hasLink ? "tc:// yangilash" : "tc:// havola ulash"}</span>`;
    }

    if (linkEl) {
      linkEl.innerHTML = `
        <div class="tc-link-cluster">
          <span class="status-pill ${hasLink ? "is-online" : ""}">
            ${ico(hasLink ? "ico-check-circle" : "ico-link", 13)}
            <span>${hasLink ? `tc:// ulangan · ${esc(formatShortAddr(savedLink))}` : "tc:// havola kiritilmagan"}</span>
          </span>
        </div>
        <div class="tc-action-group">
          ${hasLink ? `
            <button type="button" class="btn-glass btn-sm" id="btn-tc-copy">${ico("ico-copy", 13)}<span>Nusxa</span></button>
            <button type="button" class="btn-glass btn-sm" id="btn-tc-launch">${ico("ico-external", 13)}<span>tc:// ochish</span></button>
          ` : ""}
          <button type="button" class="btn-glass btn-sm" id="btn-tg-account-link">
            ${hasLink ? "O‘zgartirish" : "tc:// kiritish"}
          </button>
        </div>
      `;
      $("#btn-tc-copy")?.addEventListener("click", () => copyText(savedLink, "tc:// havolasi nusxalandi."));
      $("#btn-tc-launch")?.addEventListener("click", () => openExternalUrl(savedLink));
      $("#btn-tg-account-link")?.addEventListener("click", () => openFragmentLinkSheet(null, false));
    }

    if (!listEl) return;
    if (state.rentalsError) return notice(listEl, state.rentalsError, loadMyRentals);
    if (!state.myRentals.length) {
      const emptyMessage = state.rentalsError
        ? esc(state.rentalsError)
        : "Hozircha faol NFT Gift ijaralaringiz yo‘q.";
      listEl.innerHTML = `<div class="glass-card empty-state">${ico("ico-clock", 28)}<span>${emptyMessage}</span></div>`;
      return;
    }

    listEl.innerHTML = state.myRentals
      .map((r, idx) => {
        const remHours = Math.max(0, Math.round(Number(r.remaining_hours || 0)));
        const remDays = Math.floor(remHours / 24);
        const remRestHours = remHours % 24;
        const displayedCount = Number(r.displayed_count || 0);
        const displayBadge = displayedCount > 0
          ? `<span class="status-pill is-online">${ico("ico-check-circle", 12)} Fragment profilda (${displayedCount}x)</span>`
          : "";
        return `
          <div class="glass-card rental-row-card" style="--i:${idx}">
            <div class="rental-row-main">
              ${r.preview_url ? `<img class="rental-thumb" loading="lazy" decoding="async" src="${esc(r.preview_url)}" alt="">` : ""}
              <div class="rental-meta">
                <strong>${esc(r.nft_name)} ${displayBadge}</strong>
                <span class="tabular">${[r.remaining_hours != null && `Qolgan vaqt · ${remDays} kun ${remRestHours} soat`,
                  r.end_date && "Tugashi · " + esc(r.end_date)].filter(Boolean).join(" · ")}</span>
                <span class="field-meta tabular">${[flow.amount(r.cost_uzs) && "Xarajat · " + formatUzs(r.cost_uzs),
                  flow.amount(r.extend_daily_uzs) && "+1 kun · " + formatUzs(r.extend_daily_uzs)].filter(Boolean).join(" · ")}</span>
              </div>
            </div>
            <div class="rental-row-actions">
              <button type="button" class="btn-glass btn-sm" data-guide-nft="${esc(r.nft_address)}">
                ${ico("ico-shield", 14)}
                <span>Yo‘riqnoma</span>
              </button>
              <button type="button" class="btn-glass btn-sm" data-display-nft="${esc(r.nft_address)}">
                ${ico("ico-link", 14)}
                <span>Fragment orqali ulash</span>
              </button>
              <button type="button" class="btn-obsidian btn-sm" data-extend-nft="${esc(r.nft_address)}" data-extend-max="${Number(r.extend_max_days || 30)}">${ico("ico-plus", 14)}<span>Uzaytirish</span></button>
            </div>
          </div>
        `;
      })
      .join("");

    listEl.querySelectorAll("[data-guide-nft]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = state.myRentals.find((x) => x.nft_address === btn.dataset.guideNft);
        if (item) openFragmentLinkSheet(item, false);
      });
    });

    listEl.querySelectorAll("[data-display-nft]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const item = state.myRentals.find((x) => x.nft_address === btn.dataset.displayNft);
        const tcLink = String(state.tgStatus?.account_link || "").trim();
        if (!tcLink) {
          showToast("Avval Fragment’dan olingan tc:// havolasini kiriting.");
          openFragmentLinkSheet(item || { nft_address: btn.dataset.displayNft }, false);
          return;
        }
        setBtnLoading(btn, true, "Ulanmoqda...");
        try {
          const resp = await apiFetch("/api/v2/rent/tg/display", {
            method: "POST",
            body: JSON.stringify({
              nft_address: btn.dataset.displayNft,
              account_link: tcLink,
            }),
          });
          showToast(
            resp.result?.notice || "NFT Fragment orqali profilingizga ulash uchun yuborildi!"
          );
          triggerHaptic("medium");
          loadMyRentals();
        } catch (err) {
          showToast(err.message, true);
        } finally {
          setBtnLoading(btn, false);
        }
      });
    });

    listEl.querySelectorAll("[data-extend-nft]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const item = state.myRentals.find((x) => x.nft_address === btn.dataset.extendNft);
        if (item) openExtendSheet(item);
      });
    });
  }

  function openExtendSheet(rental) {
    openRentSheet(rental, true);
  }

  // ----- SECTION 5: NFT GIFT SOTUV -----
  async function loadNftMarketplace(reset = true) {
    const grid = $("#nft-gifts-grid");
    if (!reset && (state.nftLoadingMore || !state.nftCursor)) return;
    const sentinel = $("#nft-scroll-sentinel");
    delete sentinel.dataset.manual;

    if (reset) {
      state.nftCursor = "";
      state.nftTotal = 0;
      state.nftSeenCursors.clear();
      state.nftSeenAddresses.clear();
      state.nftGifts = [];
      const featured = $("#nft-featured");
      if (featured) {
        featured.hidden = true;
        featured.innerHTML = "";
      }
      if (grid) {
        grid.innerHTML = Array.from({ length: 9 }, () => `<div class="skeleton-card"></div>`).join("");
      }
      updateScrollSentinel("nft", { loading: false, hasMore: false, count: 0 });
    } else {
      updateScrollSentinel("nft", {
        loading: true,
        hasMore: true,
        count: state.nftGifts.length,
        total: state.nftTotal,
      });
    }

    const params = new URLSearchParams({
      sort_by: state.nftSort,
      limit: "24",
    });
    if (state.nftCollectionAddress) params.set("collection_address", state.nftCollectionAddress);
    if (state.nftCollectionSlug) params.set("collection_slug", state.nftCollectionSlug);
    if (state.nftSearch) params.set("search", state.nftSearch.replace(/^#(?=\d+$)/, ""));
    if (!reset && state.nftCursor) params.set("cursor", state.nftCursor);

    state.nftLoadingMore = true;
    const reqSeq = ++state.nftReqSeq;
    try {
      const data = await apiFetch(`/api/v2/nft/gifts?${params.toString()}`);
      if (reqSeq !== state.nftReqSeq) return;
      if (!Array.isArray(data.result?.items)) throw new Error("NFT e’lonlarini olib bo‘lmadi.");
      const cursor = data.result.cursor || "";
      state.nftCursor = state.nftSeenCursors.has(cursor) ? "" : cursor;
      if (cursor) state.nftSeenCursors.add(cursor);
      const offset = state.nftGifts.length;
      const items = data.result.items.filter(item => {
        if (!item || typeof item !== "object") return false;
        if (!item.nft_address) return true;
        if (state.nftSeenAddresses.has(item.nft_address)) return false;
        state.nftSeenAddresses.add(item.nft_address);
        return true;
      });
      if (!items.length) sentinel.dataset.manual = "true";
      if (typeof data.result?.total === "number") {
        state.nftTotal = data.result.total;
      }
      state.nftGifts.push(...items);
      state.nftSource = data.source || state.nftSource;
      state.nftPaidPlanRequired = Boolean(data.paid_plan_required);
      state.nftNotice = data.notice || "";
      recordSystemNotice(data.notice);
      state.nftLoaded = true;

      if (reset) {
        if (Array.isArray(data.collections) && data.collections.length) {
          state.nftCollections = data.collections;
        }
        renderNftNotice();
        renderNftCollectionsStrip();
        renderNftAllCollections();
      }
      renderNftGiftsGrid(offset);
      updateScrollSentinel("nft", {
        loading: false,
        hasMore: Boolean(state.nftCursor),
        count: state.nftGifts.length,
        total: state.nftTotal,
      });
      requestAnimationFrame(() => maybeAutoFetchVisibleSentinel($("#nft-scroll-sentinel")));
    } catch (err) {
      if (reqSeq !== state.nftReqSeq) return;
      if (reset) {
        if (grid) {
          state.nftLoaded = false;
          notice(grid, err.message, () => loadNftMarketplace(true));
        }
        updateScrollSentinel("nft", { loading: false, hasMore: false, count: 0 });
      } else {
        sentinel.dataset.manual = "true";
        showToast(err.message, true);
        updateScrollSentinel("nft", {
          loading: false,
          hasMore: Boolean(state.nftCursor),
          count: state.nftGifts.length,
          total: state.nftTotal,
        });
      }
    } finally {
      if (reqSeq === state.nftReqSeq) {
        state.nftLoadingMore = false;
      }
    }
  }

  function renderNftNotice() {
    const banner = $("#nft-provider-notice");
    if (!banner) return;
    if (state.nftPaidPlanRequired) {
      banner.hidden = false;
      $("#nft-notice-title").textContent = "Marketapp Paid API tarifi kutilmoqda";
      $("#nft-notice-desc").textContent =
        state.nftNotice ||
        "Provayder hozir individual e’lonlarni qaytarmayapti.";
    } else {
      banner.hidden = true;
    }
  }

  function renderNftCollectionsStrip() {
    const strip = $("#nft-collections-strip");
    if (!strip) return;
    const allBtn = `
      <button type="button" class="collection-chip${state.nftCollectionAddress === "" ? " is-active" : ""}" data-nft-col="" data-nft-slug="">
        <div class="collection-chip-copy">
          <strong>Barcha kolleksiyalar</strong>
          <span>${formatNum(state.nftCollections.length)} ta</span>
        </div>
      </button>
    `;
    const chips = state.nftCollections.slice(0, 40).map((c) => {
      const slug = String(c.name || "").toLowerCase().replace(/[^a-z0-9]/g, "").replace(/s$/, "");
      const active = state.nftCollectionAddress === c.address;
      return `
        <button type="button" class="collection-chip${active ? " is-active" : ""}" data-nft-col="${esc(c.address)}" data-nft-slug="${esc(slug)}">
          ${c.preview_url ? `<img src="${esc(c.preview_url)}" alt="" loading="lazy" decoding="async">` : ""}
          <div class="collection-chip-copy">
            <strong>${esc(c.name)}</strong>
            <span class="tabular">Floor: ${formatUzs(c.floor_uzs)} · ${formatNum(c.on_sale_onchain)} ta</span>
          </div>
        </button>
      `;
    });
    strip.innerHTML = allBtn + chips.join("");

    strip.querySelectorAll("[data-nft-col]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.nftCollectionAddress = btn.dataset.nftCol || "";
        state.nftCollectionSlug = btn.dataset.nftSlug || "";
        renderNftCollectionsStrip();
        loadNftMarketplace();
      });
    });
  }

  function openNftArtworkViewer(item) {
    const viewer = $("#nft-artwork-viewer");
    if (!viewer || !item.preview_url) return;

    state.nftViewerItem = item;
    const title = item.nft_name || item.title || "NFT Gift";
    $("#nft-viewer-image").src = item.preview_url;
    $("#nft-viewer-image").alt = title;
    $("#nft-viewer-title").textContent = title;
    $("#nft-viewer-collection").textContent = item.collection || item.model || "NFT Gift";
    $("#nft-viewer-price").textContent = formatUzs(item.price_uzs ?? item.cost_uzs);
    if (!viewer.open) viewer.showModal();
  }

  function renderNftFeatured(item, idx) {
    const feature = $("#nft-featured");
    if (!feature) return;
    if (!item) {
      feature.hidden = true;
      feature.innerHTML = "";
      return;
    }

    const title = item.nft_name || item.title || "NFT Gift";
    const collection = item.collection || item.model || "Collectible NFT";
    const priceUzs = item.price_uzs ?? item.cost_uzs;
    const priceTon = item.price_ton || 0;
    feature.innerHTML = `
      <article class="nft-featured-card">
        <div class="nft-featured-art">
          ${
            item.preview_url
              ? `<button type="button" class="nft-artwork-trigger" data-nft-view-index="${idx}" aria-label="NFT tasvirini kattalashtirish: ${esc(title)}">
                   <img src="${esc(item.preview_url)}" alt="${esc(title)}" loading="eager">
                   <span class="nft-featured-zoom">${ico("ico-search", 18)} Kattalashtirish</span>
                 </button>`
              : `<div class="nft-featured-placeholder">${ico("ico-nft", 84)}</div>`
          }
        </div>
        <div class="nft-featured-copy">
          <span class="nft-featured-kicker">${ico("ico-nft", 15)} Bozorda tanlangan NFT</span>
          <span class="nft-featured-collection">${esc(collection)}</span>
          <h2>${esc(title)}</h2>
          <div class="nft-featured-price">
            <strong class="tabular">${formatUzs(priceUzs)}</strong>
            ${priceTon ? `<span class="tabular">${ico("ico-ton", 13)} ${esc(priceTon)} TON</span>` : ""}
          </div>
          <div class="nft-featured-actions">
            <button type="button" class="btn-obsidian" data-nft-buy-index="${idx}">Sotib olish</button>
            ${item.preview_url ? `<button type="button" class="btn-glass" data-nft-view-index="${idx}">To‘liq ko‘rish</button>` : ""}
          </div>
        </div>
      </article>
    `;
    feature.hidden = false;
    feature.querySelectorAll("[data-nft-view-index]").forEach((button) => {
      button.addEventListener("click", () => openNftArtworkViewer(item));
    });
    feature.querySelector("[data-nft-buy-index]")?.addEventListener("click", () => openNftBuySheet(item));
    refreshAOS(feature);
  }

  function renderNftGiftsGrid(offset = 0) {
    const grid = $("#nft-gifts-grid");
    if (!grid) return;
    if (!state.nftGifts.length) {
      renderNftFeatured(null, -1);
      if (state.nftPaidPlanRequired && state.nftCollections.length) {
        const q = state.nftSearch.toLowerCase().trim();
        let cols = state.nftCollections.filter((c) => {
          if (state.nftCollectionAddress && c.address !== state.nftCollectionAddress) {
            return false;
          }
          return !q || String(c.name || "").toLowerCase().includes(q);
        });
        if (state.nftSort === "min_bid_asc") {
          cols = [...cols].sort((a, b) => Number(a.floor_uzs || 0) - Number(b.floor_uzs || 0));
        } else if (state.nftSort === "min_bid_desc") {
          cols = [...cols].sort((a, b) => Number(b.floor_uzs || 0) - Number(a.floor_uzs || 0));
        }
        if (cols.length) {
          grid.innerHTML = cols
            .slice(0, 36)
            .map((c, idx) => `
              <article class="product-card" data-aos="fade-up" data-aos-delay="${Math.min(idx, 9) * 24}" style="--i:${idx}">
                <div class="product-media">
                  ${c.preview_url ? `<img src="${esc(c.preview_url)}" alt="${esc(c.name)}" loading="lazy" decoding="async">` : `<div class="gift-emoji-stage">${ico("ico-nft", 34)}</div>`}
                </div>
                <div class="product-body">
                  <span class="product-meta-line tabular">${formatNum(c.on_sale_onchain)} sotuvda · ${formatNum(c.for_rent)} ijara</span>
                  <h3 class="product-title">${esc(c.name)}</h3>
                  <div class="product-price-row">
                    <strong class="product-price tabular">${formatUzs(c.floor_uzs)}</strong>
                    <span class="product-subprice tabular">${ico("ico-ton", 10)} ${c.floor_ton} TON</span>
                  </div>
                  <button type="button" class="product-action-btn" data-col-jump-rent="${esc(c.address)}">
                    Ijarada ko‘rish
                  </button>
                </div>
              </article>
            `)
            .join("");
          grid.querySelectorAll("[data-col-jump-rent]").forEach((btn) => {
            btn.addEventListener("click", async () => {
              state.rentCollectionAddress = btn.dataset.colJumpRent || "";
              state.rentLoaded = true;
              switchView("rent");
              if (!state.rentCollections.length) {
                loadRentCollections();
              } else {
                renderRentCollectionsStrip();
              }
              await loadRentAttributes(state.rentCollectionAddress);
              loadRentGifts(true);
            });
          });
          refreshAOS(grid);
          return;
        }
      }
      grid.innerHTML = `<div class="glass-card empty-state">${ico("ico-inbox", 28)}<span>Bu filtr bo‘yicha sotuvdagi NFT giftlar topilmadi.</span></div>`;
      return;
    }

    let featuredIndex = -1;
    if (!offset) {
      grid.replaceChildren();
      featuredIndex = Math.max(0, state.nftGifts.findIndex(item => item.preview_url));
      renderNftFeatured(state.nftGifts[featuredIndex], featuredIndex);
    }
    const markup = state.nftGifts.slice(offset)
      .map((item, position) => ({item, idx:offset + position}))
      .filter(({idx}) => idx !== featuredIndex)
      .map(({ item, idx }) => {
        const title = item.nft_name || item.title || "NFT Gift";
        const priceUzs = item.price_uzs ?? item.cost_uzs;
        const priceTon = item.price_ton || 0;
        const meta = item.collection || item.model || "Collectible NFT";
        return `
          <article class="product-card" data-aos="fade-up" data-aos-delay="${Math.min(idx, 9) * 30}" style="--i:${idx}">
            <div class="product-media">
              ${
                item.preview_url
                  ? `<button type="button" class="nft-artwork-trigger" data-nft-view-index="${idx}" aria-label="NFT tasvirini kattalashtirish: ${esc(title)}"><img src="${esc(item.preview_url)}" alt="${esc(title)}" loading="lazy" decoding="async"></button>`
                  : `<div class="gift-emoji-stage">${ico("ico-nft", 34)}</div>`
              }
            </div>
            <div class="product-body">
              <span class="product-meta-line">${esc(meta)}</span>
              <h3 class="product-title">${esc(title)}</h3>
              <div class="product-price-row">
                <strong class="product-price tabular">${formatUzs(priceUzs)}</strong>
                ${priceTon ? `<span class="product-subprice tabular">${ico("ico-ton", 10)} ${esc(priceTon)} TON</span>` : ""}
              </div>
              <button type="button" class="product-action-btn" data-nft-idx="${idx}">
                Sotib olish
              </button>
            </div>
          </article>
        `;
      })
      .join("");

    grid.insertAdjacentHTML("beforeend", markup);
    refreshAOS(grid, true);
  }

  function renderNftAllCollections() {
    const grid = $("#nft-collections-all-grid");
    if (!grid) return;
    const q = state.nftColSearch.toLowerCase().trim();
    let list = state.nftCollections.filter((c) => !q || String(c.name || "").toLowerCase().includes(q));
    if (state.nftColSort === "floor_asc") {
      list.sort((a, b) => Number(a.floor_uzs || 0) - Number(b.floor_uzs || 0));
    } else if (state.nftColSort === "floor_desc") {
      list.sort((a, b) => Number(b.floor_uzs || 0) - Number(a.floor_uzs || 0));
    } else {
      list.sort((a, b) => Number(b.on_sale_onchain || 0) - Number(a.on_sale_onchain || 0));
    }

    if (!list.length) {
      grid.innerHTML = `<div class="glass-card empty-state">${ico("ico-inbox", 28)}<span>Kolleksiya topilmadi.</span></div>`;
      return;
    }

    grid.innerHTML = list
      .map((c, idx) => `
        <article class="product-card" style="--i:${idx}">
          <div class="product-media">
            ${c.preview_url ? `<img src="${esc(c.preview_url)}" alt="${esc(c.name)}" loading="lazy" decoding="async">` : `<div class="gift-emoji-stage">${ico("ico-nft", 34)}</div>`}
          </div>
          <div class="product-body">
            <span class="product-meta-line tabular">${formatNum(c.on_sale_onchain)} sotuvda · ${formatNum(c.for_rent)} ijara</span>
            <h3 class="product-title">${esc(c.name)}</h3>
            <div class="product-price-row">
              <strong class="product-price tabular">${formatUzs(c.floor_uzs)}</strong>
              <span class="product-subprice tabular">${ico("ico-ton", 10)} ${c.floor_ton} TON</span>
            </div>
            <button type="button" class="product-action-btn" data-jump-rent="${esc(c.address)}">
              Ijara katalogida ko‘rish
            </button>
          </div>
        </article>
      `)
      .join("");

    grid.querySelectorAll("[data-jump-rent]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.rentCollectionAddress = btn.dataset.jumpRent;
        state.rentLoaded = true;
        switchView("rent");
        if (!state.rentCollections.length) {
          loadRentCollections();
        } else {
          renderRentCollectionsStrip();
        }
        await loadRentAttributes(state.rentCollectionAddress);
        loadRentGifts(true);
      });
    });
    refreshAOS(grid);
  }

  function openNftBuySheet(item = null) {
    triggerHaptic("light");
    const title = item?.nft_name || "NFT Gift sotib olish";
    const presetAddr = item?.nft_address || "";
    const priceLabel = item?.price_uzs ? formatUzs(item.price_uzs) : "Jonli API narxi";
    const defaultUsername = state.user?.username || "";

    openSheet(title, `
      ${
        item
          ? `<div class="sheet-hero-preview sheet-nft-focus">
               ${item.preview_url ? `<img src="${esc(item.preview_url)}" alt="${esc(title)}">` : `<div class="sheet-emoji-box">${ico("ico-nft", 56)}</div>`}
               <div class="recipient-info">
                 <strong>${esc(title)}</strong>
                 <span class="tabular">${esc(priceLabel)}${item.price_ton ? ` · ${esc(item.price_ton)} TON` : ""}</span>
               </div>
             </div>`
          : ""
      }

      <div class="field-block">
        <label for="sheet-nft-addr" class="field-label">NFT TON manzili (nft_address)</label>
        <div class="glass-input-wrap">
          <input id="sheet-nft-addr" class="glass-input mono" type="text" value="${esc(presetAddr)}" placeholder="EQ..." autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" enterkeyhint="go">
        </div>
        ${item?.fragment_url ? `<a href="${esc(item.fragment_url)}" target="_blank" rel="noopener noreferrer" class="text-action-btn" style="padding-left:0;"><span>Fragment sahifasida ko‘rish</span>${ico("ico-external", 14)}</a>` : ""}
      </div>

      <div class="field-meta" role="status" id="sheet-nft-quote-box"></div>

      <div class="field-block">
        <label for="sheet-nft-wallet" class="field-label">Qabul qiluvchi TON hamyoni (UQ... / EQ...)</label>
        <div class="glass-input-wrap">
          <input id="sheet-nft-wallet" class="glass-input mono" type="text" placeholder="UQ... (yoki pastda @username kiriting)" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" enterkeyhint="go">
        </div>
      </div>

      <div class="field-block">
        <div class="field-top">
          <label for="sheet-nft-username" class="field-label">Yoki Telegram @username (ixtiyoriy)</label>
          ${defaultUsername ? `<button type="button" class="text-action-btn" id="sheet-nft-self">${ico("ico-user", 13)}<span>O‘zimga</span></button>` : ""}
        </div>
        <div class="glass-input-wrap">
          <span class="input-prefix">@</span>
          <input id="sheet-nft-username" class="glass-input" type="text" value="${esc(defaultUsername)}" placeholder="username" autocomplete="off" autocapitalize="none" autocorrect="off" spellcheck="false" enterkeyhint="go">
        </div>
      </div>

      <button type="button" class="btn-obsidian btn-full" id="sheet-nft-submit" disabled>
        <span>Xaridni amalga oshirish</span>
        ${ico("ico-arrow-right", 17, "svg-ico-arrow")}
      </button>
    `);

    $("#sheet-nft-self")?.addEventListener("click", () => {
      $("#sheet-nft-username").value = defaultUsername;
      $("#sheet-nft-wallet").value = "";
    });

    $("#sheet-nft-wallet")?.addEventListener("input", () => {
      if ($("#sheet-nft-wallet").value.trim()) {
        $("#sheet-nft-username").value = "";
      }
    });

    $("#sheet-nft-username")?.addEventListener("input", () => {
      if ($("#sheet-nft-username").value.trim()) {
        $("#sheet-nft-wallet").value = "";
      }
    });

    const submit = $("#sheet-nft-submit");
    const addrInput = $("#sheet-nft-addr");
    const quoteBox = $("#sheet-nft-quote-box");
    let nftQuoteTimer, serial = 0, quoted = null, posting = false;
    function requestPrice() {
      if (posting) return;
      const addr = addrInput.value.trim();
      const version = ++serial;
      quoted = null;
      clearTimeout(nftQuoteTimer);
      submit.disabled = true;
      submit.textContent = "Narxni tekshirish";
      quoteBox.textContent = "";
      if (!addr) return;
      quoteBox.textContent = "Narx tekshirilmoqda…";
      nftQuoteTimer = setTimeout(async () => {
        if (!submit.isConnected || !$("#action-sheet").open) return;
        try {
          const response = await apiFetch(`/api/v2/nft/quote?nft_address=${encodeURIComponent(addr)}`);
          if (serial !== version || !submit.isConnected) return;
          const q = response.result?.quote || response.result || {};
          const price = flow.amount(q.cost_uzs ?? q.total_uzs ?? q.price_uzs);
          if (!price || (q.nft_address && q.nft_address !== addr)) throw new Error("Narx tasdiqlanmadi.");
          quoted = { addr, price };
          quoteBox.textContent = "Jami to‘lov · " + formatUzs(price);
          submit.textContent = "Xaridni tasdiqlash · " + formatUzs(price);
          submit.disabled = false;
        } catch (err) {
          if (serial !== version || !submit.isConnected) return;
          notice(quoteBox, err.message, requestPrice);
        }
      }, 350);
    }
    addrInput.addEventListener("input", requestPrice);
    requestPrice();

    $("#sheet-nft-submit").addEventListener("click", async () => {
      const btn = $("#sheet-nft-submit");
      const nftAddress = addrInput.value.trim();
      if (posting || !quoted || quoted.addr !== nftAddress) return requestPrice();
      const walletAddress = String($("#sheet-nft-wallet").value || "").trim();
      const username = String($("#sheet-nft-username").value || "").trim().replace(/^@+/, "");

      if (!nftAddress) {
        showToast("NFT manzilini (EQ...) kiriting.", true);
        return;
      }
      if (!walletAddress && !username) {
        showToast("TON hamyon manzili yoki @username kiriting.", true);
        return;
      }
      if (username && !/^[A-Za-z0-9_]{4,32}$/.test(username)) {
        showToast("To‘g‘ri Telegram @username kiriting (4–32 belgi).", true);
        return;
      }
      posting = true;
      addrInput.readOnly = true;
      setBtnLoading(btn, true, "Xarid bajarilmoqda...");
      try {
        const resp = await apiFetch("/api/v2/nft/buy", {
          method: "POST",
          body: JSON.stringify({
            nft_address: nftAddress,
            wallet_address: walletAddress,
            username: walletAddress ? "" : username,
            expected_cost_uzs: quoted.price,
            idempotency_key: makeIdempotencyKey("nftbuy"),
          }),
        });
        if (btn.isConnected) closeSheet();
        paymentMessage(resp, "NFT Gift xaridi muvaffaqiyatli amalga oshirildi!");
        refreshBalance();
        if (state.nftSubtab === "my") loadMyNfts();
      } catch (err) {
        showToast(err.message, true);
        posting = false;
        addrInput.readOnly = false;
        setBtnLoading(btn, false);
        requestPrice();
      }
    });
  }

  async function loadMyNfts() {
    const grid = $("#nft-my-grid");
    if (!grid) return;
    grid.innerHTML = Array.from({ length: 4 }, () => `<div class="skeleton-card"></div>`).join("");
    try {
      const data = await apiFetch("/api/v2/nft/my");
      state.nftMyItems = data.result?.items || [];
      if (!state.nftMyItems.length) {
        grid.innerHTML = `<div class="glass-card empty-state">${ico("ico-inbox", 28)}<span>Hozircha sotib olingan NFT giftlaringiz yo‘q.</span></div>`;
        return;
      }
      grid.innerHTML = state.nftMyItems
        .map((n, idx) => `
          <article class="product-card" style="--i:${idx}">
            <div class="product-media">
              ${n.preview_url ? `<img src="${esc(n.preview_url)}" alt="">` : `<div class="gift-emoji-stage">${ico("ico-nft", 34)}</div>`}
            </div>
            <div class="product-body">
              <span class="product-meta-line">${esc(n.status || "Muvaffaqiyatli")}</span>
              <h3 class="product-title">${esc(n.nft_name || n.nft_address)}</h3>
              <div class="product-price-row">
                <strong class="product-price tabular">${formatUzs(n.cost_uzs)}</strong>
              </div>
            </div>
          </article>
        `)
        .join("");
      refreshAOS(grid);
    } catch (err) {
      notice(grid, err.message, loadMyNfts);
    }
  }

  // ----- SECTION 6: KABINET & BUYURTMALAR -----
  function renderCabinetProfile() {
    const u = state.user || {};
    const name = u.full_name || "Foydalanuvchi";
    const uname = u.username ? `@${u.username}` : `ID ${u.user_id || "—"}`;
    $("#profile-fullname").textContent = name;
    $("#profile-username").textContent = uname;

    const av = $("#profile-avatar");
    if (av) {
      if (u.photo_url) {
        av.innerHTML = `<img src="${esc(u.photo_url)}" alt="">`;
      } else {
        av.textContent = name[0]?.toUpperCase() || "F";
      }
    }

    const bal = state.apiBalance;
    $("#cabinet-api-balance").textContent = bal ? formatUzs(bal.balance_uzs) : "— so‘m";
    $("#cabinet-stars-afford").textContent = bal ? formatNum(bal.stars_afforded) : "—";
  }

  function renderBotStatusCard() {
    const titleEl = $("#bot-card-title");
    const subEl = $("#bot-card-subtitle");
    const badgeEl = $("#bot-card-badge");
    const actionsEl = $("#bot-card-actions");
    if (!titleEl || !subEl || !badgeEl || !actionsEl) return;

    const bot = state.bot;
    const inTelegram = Boolean(tg?.initData);
    actionsEl.innerHTML = "";
    actionsEl.hidden = true;
    badgeEl.classList.remove("is-online");

    if (bot?.connected && bot.bot_username) {
      titleEl.textContent = "Telegram Bot ulangan";
      subEl.textContent = `@${bot.bot_username}${bot.menu_synced ? " · Menyu tugmasi faol" : ""}`;
      badgeEl.textContent = "Faol";
      badgeEl.classList.add("is-online");
      if (bot.deep_link && /^https:\/\/t\.me\/[A-Za-z0-9_]+$/i.test(bot.deep_link)) {
        const link = document.createElement("a");
        link.href = bot.deep_link;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.className = "btn-glass btn-sm";
        link.style.textDecoration = "none";
        link.innerHTML = `<span>Botni ochish</span>${ico("ico-external", 13)}`;
        link.addEventListener("click", (e) => {
          if (tg?.openTelegramLink) {
            e.preventDefault();
            tg.openTelegramLink(bot.deep_link);
          }
        });
        actionsEl.appendChild(link);
        actionsEl.hidden = false;
      }
    } else if (inTelegram) {
      titleEl.textContent = "Telegram Mini App faol";
      subEl.textContent = "Ilova to‘g‘ridan-to‘g‘ri Telegram ichida ishlamoqda.";
      badgeEl.textContent = "Mini App";
      badgeEl.classList.add("is-online");
    } else {
      titleEl.textContent = "Telegram Bot ulanishi";
      subEl.textContent = "Serverda BOT_TOKEN sozlangach /start, menyu tugmasi va xabarnomalar avtomatik faollashadi.";
      badgeEl.textContent = "Tayyor";
    }
  }

  async function repeatCompletedOrder(order, button) {
    if (!order || button.disabled) return;
    const username = String(order.target || "").replace(/^@+/, "");
    if (!username) return showToast("Avvalgi buyurtmada qabul qiluvchi topilmadi.", true);
    if (order.kind === "stars" && isViewEnabled("stars")) {
      state.starsAmount = order.quantity;
      $("#stars-username").value = username;
      renderStarsSection();
      switchView("stars");
    } else if (order.kind === "premium" && isViewEnabled("premium")) {
      if (!state.pricing.premium.some(t => Number(t.months) === order.duration))
        return showToast("Bu tarif hozir mavjud emas.", true);
      state.premiumMonths = order.duration;
      $("#premium-username").value = username;
      renderPremiumSection();
      switchView("premium");
    } else if (order.kind === "gift" && order.giftId && isViewEnabled("gifts")) {
      setBtnLoading(button, true);
      try {
        await loadGifts();
        const gift = state.gifts.find(g => String(g.gift_id) === String(order.giftId));
        if (!gift?.purchasable || !flow.amount(gift.price_uzs)) return showToast("Bu gift hozir mavjud emas.", true);
        if (state.view !== "orders") return;
        openGiftSheet(gift);
        $("#sheet-gift-username").value = username;
      } finally { setBtnLoading(button, false); }
    } else return showToast("Bu xizmat hozir faol emas.", true);
    showToast("Qabul qiluvchi va joriy narxni tekshiring.");
  }

  const statusLabels = {
    completed: "Bajarildi",
    success: "Bajarildi",
    done: "Bajarildi",
    active: "Faol",
    ended: "Yakunlangan",
    paid: "To‘langan",
    queued: "Navbatda",
    delivered: "Yetkazildi",
    canceled: "Bekor qilindi",
    pending: "Kutilmoqda",
    processing: "Jarayonda",
    review: "Tekshiruvda",
    partial: "Qisman bajarildi",
    rejected: "Rad etildi",
    failed: "Xatolik",
    error: "Xatolik",
    api_failed: "Xatolik (qaytarildi)",
    cancelled: "Bekor qilindi",
    refunded: "Qaytarildi",
  };

  let accountData = null;
  let historyGroup = "active";
  let inbox = null;

  function updateInbox() {
    const count = inbox.messages.filter(m => !m.read).length;
    $("#flow-inbox").textContent = count ? "Xabarlar · " + count : "Xabarlar";
    return flow.preference(inbox.user, "inbox", inbox);
  }

  function recordMessage(text) {
    if (!inbox || !text) return;
    const last = inbox.messages[0];
    if (last?.text === text && Date.now() - last.when < 60000) return;
    inbox.messages.unshift({text, when: Date.now(), read: false});
    inbox.messages.length = Math.min(inbox.messages.length, 30);
    updateInbox();
  }

  function initInbox() {
    const user = state.user?.user_id;
    if (!user || inbox?.user === user) return;
    const saved = flow.preference(user, "inbox");
    inbox = {user, watch: saved?.watch === true,
      messages: Array.isArray(saved?.messages) ? saved.messages.filter(m => typeof m?.text === "string").slice(0,30) : [],
      entries: Array.isArray(saved?.entries) ? saved.entries.filter(Array.isArray) : [],
      listings: Array.isArray(saved?.listings) ? saved.listings : null,
      system: saved?.system || "" };
    updateInbox();
    if (accountData) updateHistory();
    if (state.nftNotice) recordSystemNotice(state.nftNotice);
  }

  function recordSystemNotice(message) {
    if (!inbox || !message || inbox.system === message || typeof message !== "string") return;
    inbox.system = message.slice(0, 200);
    recordMessage("Tizim · " + inbox.system);
  }

  function openInbox() {
    if (!inbox) return;
    inbox.messages.forEach(m => { m.read = true; });
    const stored = updateInbox();
    openSheet("Xabarlar", `
      <label class="flow-check"><input id="flow-watch" type="checkbox" ${inbox.watch ? "checked" : ""}>Yangi ijara e’lonlari</label>
      <p class="field-meta">Kabinet yangilanganda holatlar tekshiriladi. Xabarlar faqat shu qurilmada ko‘rinadi.${stored ? "" : " Xotira yopiq, faqat shu seansda saqlanadi."}</p>
      <div class="flow-timeline">${inbox.messages.map(m => `
        <article><strong>${esc(m.text)}</strong><time>${esc(new Date(m.when).toLocaleString("uz-UZ"))}</time></article>`).join("") ||
        '<p class="flow-state">Yangi xabar yo‘q.</p>'}</div>
      ${inbox.messages.length ? '<button type="button" id="flow-clear-inbox" class="btn-glass">Xabarlarni tozalash</button>' : ""}`);
    $("#flow-watch").onchange = e => {
      inbox.watch = e.target.checked;
      inbox.listings = null;
      if (!updateInbox()) showToast("Sozlama faqat shu seansda saqlanadi.");
      if (inbox.watch) checkListings();
    };
    const clear = $("#flow-clear-inbox");
    if (clear) clear.onclick = () => { inbox.messages = []; openInbox(); };
  }

  let listingRequest = 0;
  async function checkListings() {
    if (!inbox?.watch || !isViewEnabled("rent")) return;
    const current = inbox, seq = ++listingRequest;
    try {
      const resp = await apiFetch("/api/v2/rent/gifts?sort_by=recently_touch&limit=24");
      if (current !== inbox || !current.watch || seq !== listingRequest || !Array.isArray(resp.result?.items)) return;
      const page = flow.listingPage([], resp.result.items).map(item => item.nft_address);
      const known = new Set(inbox.listings || []);
      if (inbox.listings && page.some(address => !known.has(address))) {
        recordMessage("Ijara · So‘nggi e’lonlar orasida yangi NFT bor.");
      }
      inbox.listings = [...new Set([...page, ...known])].slice(0, 200);
      updateInbox();
    } catch { /* A failed refresh never creates a listing or changes the last successful snapshot. */ }
  }

  function updateHistory() {
    if (!inbox || !accountData) return;
    const rows = flow.history(accountData, state.user);
    $("#flow-account").hidden = false;
    const events = [];
    for (const o of accountData.orders || []) {
      if (o.order_id && o.status && o.params?.customer_id === "tg_" + inbox.user)
        events.push(["api:" + o.order_id, String(o.status).toLowerCase()]);
    }
    for (const o of accountData.local_orders || []) {
      if (o.order_uid && o.status) events.push(["local:" + o.order_uid, String(o.status).toLowerCase()]);
    }
    for (const row of [...rows.active, ...rows.ended, ...rows.orders.filter(r => r.rental)]) {
      if (row.id) events.push(["rent:" + row.id, row.status]);
    }
    const {changed, snapshot} = flow.changes(inbox.entries, events);
    inbox.entries = snapshot;
    for (const [key, status] of changed.slice(0, 5)) {
      const kind = key.startsWith("rent:") ? "Ijara" : "Buyurtma";
      recordMessage(`${kind} · ${key.slice(key.indexOf(":") + 1).slice(-12)} · ${statusLabels[status] || status}`);
    }
    if (changed.length > 5) recordMessage(`Yana ${changed.length - 5} ta o‘zgarish. Kabinetni tekshiring.`);
    const unavailable = Object.values(accountData.source_status || {}).some(v => !v);
    $("#orders-warning").hidden = !unavailable;
    if (unavailable) {
      notice($("#orders-warning"), "Tarix to‘liq yuklanmadi. Mavjud ma’lumotlar ko‘rsatilmoqda.", loadOrdersAndCabinet);
      recordSystemNotice("Buyurtma yoki ijara tarixi to‘liq yuklanmadi.");
    }
    updateInbox();
    renderHistory(rows);
    checkListings();
  }

  function renderHistory(rows) {
    const list = $("#flow-history");
    const entries = rows[historyGroup];
    for (const b of document.querySelectorAll("[data-history]")) {
      b.setAttribute("aria-pressed", String(b.dataset.history === historyGroup));
    }
    if (!entries.length) {
      const sources = accountData?.source_status;
      if (sources?.rentals === false || (historyGroup !== "active" && sources?.orders === false)) {
        notice(list, "Ijara tarixini to‘liq olib bo‘lmadi.", loadOrdersAndCabinet);
        return;
      }
      const message = historyGroup === "active" ? "Shaxsiy faol ijara topilmadi." :
        historyGroup === "ended" ? "Tugagani tasdiqlangan ijara yo‘q." : "Boshqa ijara buyurtmalari topilmadi.";
      notice(list, message, isViewEnabled("rent") ? () => switchView("rent") : null, "Ijara katalogi", false);
      return;
    }
    list.innerHTML = `<div class="flow-timeline">${entries.map(r => {
      const status = statusLabels[r.status] || r.status || "Holat ko‘rsatilmagan";
      const date = typeof r.date === "number" ? new Date(r.date < 1e12 ? r.date * 1000 : r.date).toLocaleDateString("uz-UZ") : r.date;
      const detail = [r.days && r.days + " kun", r.cost && formatUzs(r.cost), date].filter(Boolean);
      return `<article><strong>${esc(r.name || "NFT")}</strong>
        <span>${esc(status)}${r.id ? " · " + esc(r.id) : ""}</span>
        ${detail.length ? `<span class="tabular">${esc(detail.join(" · "))}</span>` : ""}
      </article>`;
    }).join("")}</div>`;
  }

  async function loadOrdersAndCabinet() {
    renderCabinetProfile();
    renderBotStatusCard();
    const listEl = $("#orders-list");
    if (!listEl) return;
    listEl.innerHTML = `<div class="empty-state"><span class="infinite-spinner" aria-hidden="true"></span><span>Yuklanmoqda...</span></div>`;
    const reqSeq = ++state.ordersReqSeq;
    try {
      const [ordersData, balData] = await Promise.all([
        apiFetch("/api/v2/orders"),
        apiFetch("/api/v2/balance").catch(() => ({ ok: false })),
      ]);
      if (reqSeq !== state.ordersReqSeq) return;
      if (balData.ok && balData.result) {
        state.apiBalance = balData.result;
        renderTopBalance();
        renderCabinetProfile();
      }
      const apiOrders = Array.isArray(ordersData.orders) ? ordersData.orders : [];
      const localOrders = Array.isArray(ordersData.local_orders) ? ordersData.local_orders : [];

      const normalizedApi = apiOrders.map((o) => ({
        kind: o.type || "order",
        title: o.params?.nft_name || (o.params?.username ? `@${o.params.username}` : o.order_id),
        extra:
          o.type === "stars" && o.params?.amount
            ? `${formatNum(o.params.amount)} Stars`
            : o.type === "premium" && o.params?.duration
              ? `${o.params.duration} oy`
              : o.type === "nft_rent" && o.params?.days
                ? `${o.params.days} kun`
                : "",
        id: String(o.order_id || ""),
        amount: o.customer_sale_price_uzs ?? o.cost_uzs,
        status: String(o.status || ""),
        createdAt: o.created_at || "",
        target: o.params?.username ? `@${o.params.username}` : "",
        quantity: o.params?.amount ? Number(o.params.amount) : 0,
        duration: o.params?.duration ? Number(o.params.duration) : 0,
        giftId: o.params?.gift_id || "",
      }));

      const normalizedLocal = localOrders.map((o) => ({
        kind: o.order_type || "order",
        title: o.item_title || o.target || o.order_uid,
        extra: o.target && o.target !== o.item_title ? String(o.target) : "",
        id: String(o.order_uid || ""),
        amount: o.amount_uzs,
        status: String(o.status || ""),
        createdAt: o.created_at || "",
        target: o.target || "",
        quantity: Number(o.quantity || 0),
        duration: o.order_type === "premium" ? Number(o.quantity || 0) : 0,
        giftId: "",
      }));

      const orders = [...normalizedApi, ...normalizedLocal];
      state.orders = orders;
      accountData = ordersData;
      updateHistory();
      $("#orders-total-count").textContent = `${orders.length} ta`;
      $("#cabinet-active-rentals").textContent = ordersData.source_status?.rentals === false
        ? "—" : String((ordersData.rentals || []).filter(r => r && flow.rentalState(r) === "active").length);

      if (!orders.length && ordersData.source_status?.orders === false) {
        $("#orders-total-count").textContent = "—";
        listEl.replaceChildren();
        return;
      }
      if (!orders.length) {
        listEl.innerHTML = `<div class="empty-state">${ico("ico-inbox", 28)}<span>Hali buyurtmalar mavjud emas.</span></div>`;
        return;
      }

      const typeNames = {
        stars: "Telegram Stars",
        post_stars: "Post Stars",
        premium: "Telegram Premium",
        gift: "Oddiy Gift",
        smm: "SMM xizmati",
        topup: "Hisob to‘ldirish",
        nft_rent: "NFT Gift Ijara",
        apilarim_rent: "NFT Gift Ijara",
        nft_buy: "NFT Gift Sotuv",
        nft: "NFT Gift Sotuv",
        apilarim_nft: "NFT Gift Sotuv",
        apilarim_gift: "Oddiy Gift",
      };
      const typeIcons = {
        stars: "ico-star-fill",
        post_stars: "ico-star-fill",
        premium: "ico-premium",
        gift: "ico-gift",
        smm: "ico-bolt",
        topup: "ico-wallet",
        nft_rent: "ico-clock",
        apilarim_rent: "ico-clock",
        nft_buy: "ico-nft",
        nft: "ico-nft",
        apilarim_nft: "ico-nft",
        apilarim_gift: "ico-gift",
      };
      listEl.innerHTML = orders
        .map((o, idx) => {
          const title = typeNames[o.kind] || o.kind || "Buyurtma";
          const iconName = typeIcons[o.kind] || "ico-wallet";
          const stLower = o.status.toLowerCase();
          const isOk = ["success", "done", "completed", "active", "delivered"].includes(stLower);
          const isPend = !isOk && flow.purchaseState({status:stLower}) !== "failed";
          const statusCls = isOk ? "" : isPend ? " is-pending" : " is-failed";
          const statusText = statusLabels[stLower] || o.status || "—";
          const metaParts = [o.createdAt, o.id ? `#${o.id.slice(-8)}` : ""].filter(Boolean).join(" · ");
          const canRepeat = isOk && (
            (o.kind === "stars" && o.quantity > 0 && o.target) ||
            (o.kind === "premium" && o.duration > 0 && o.target) ||
            (o.kind === "gift" && o.giftId && o.target)
          );
          return `
            <div class="order-row" data-aos="fade-up" data-aos-delay="${Math.min(idx, 10) * 24}" style="--i:${idx}">
              <div class="order-row-main">
                <span class="order-type-ico">${ico(iconName, 16)}</span>
                <div class="order-row-left">
                  <strong>${esc(title)} — ${esc(o.title)}${o.extra ? ` · ${esc(o.extra)}` : ""}</strong>
                  <span class="mono">${esc(metaParts)}</span>
                </div>
              </div>
              <div class="order-row-right">
                <strong class="tabular">${formatUzs(o.amount)}</strong>
                <span class="order-status-text${statusCls}">${esc(statusText)}</span>
                ${canRepeat ? `<button type="button" class="order-repeat-btn" data-repeat-index="${idx}">${ico("ico-refresh", 13)}<span>Yana</span></button>` : ""}
              </div>
            </div>
          `;
        })
        .join("");
      listEl.querySelectorAll("[data-repeat-index]").forEach((button) => {
        button.addEventListener("click", () => repeatCompletedOrder(orders[Number(button.dataset.repeatIndex)], button));
      });
      refreshAOS(listEl);
    } catch (err) {
      if (reqSeq !== state.ordersReqSeq) return;
      notice(listEl, err.message, loadOrdersAndCabinet);
    }
  }

  // ----- Sheet Dialog Helpers -----
  function openSheet(title, htmlContent) {
    const dlg = $("#action-sheet");
    $("#sheet-title").textContent = title;
    const body = $("#sheet-body");
    body.innerHTML = htmlContent;
    body.scrollTop = 0;
    // Enter tugmasi — forma submit tugmasini bosadi
    body.querySelectorAll(".glass-input").forEach((input) => {
      input.addEventListener("keydown", (e) => {
        if (e.key !== "Enter") return;
        e.preventDefault();
        const submitBtn = body.querySelector(".btn-obsidian");
        if (submitBtn?.matches("#sheet-gift-submit,#sheet-nft-submit")) submitBtn.focus();
        else if (submitBtn && !submitBtn.disabled) submitBtn.click();
      });
    });
    if (!dlg.open) {
      dlg.showModal();
    }
  }

  function closeSheet() {
    const dlg = $("#action-sheet");
    if (dlg.open) dlg.close();
  }

  function bindHomePromoDrag() {
    const rail = $("#home-promo-rail");
    const track = rail?.querySelector(".home-promo-track");
    const primaryGroup = $("#home-promo-primary");
    if (!rail || !track || !primaryGroup) return;

    let activePointerId = null;
    let activeAnimation = null;
    let startX = 0;
    let startTime = 0;
    let groupWidth = 0;
    let duration = 0;
    let dragged = false;
    let suppressClick = false;
    let suppressClickTimer = 0;

    rail.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || !event.isPrimary || activePointerId !== null) return;

      const animation = track.getAnimations().find((item) => item.animationName === "homePromoMarquee");
      const width = primaryGroup.getBoundingClientRect().width;
      const animationDuration = animation?.effect?.getComputedTiming().duration;
      if (
        !animation ||
        !width ||
        typeof animationDuration !== "number" ||
        !Number.isFinite(animationDuration) ||
        animationDuration <= 0
      ) {
        return;
      }

      window.clearTimeout(suppressClickTimer);
      suppressClick = false;
      activePointerId = event.pointerId;
      activeAnimation = animation;
      startX = event.clientX;
      startTime = Number(animation.currentTime) || 0;
      groupWidth = width;
      duration = animationDuration;
      dragged = false;
      rail.classList.add("is-pressing");
    });

    window.addEventListener("pointermove", (event) => {
      if (event.pointerId !== activePointerId || !activeAnimation) return;
      const deltaX = event.clientX - startX;
      if (!dragged && Math.abs(deltaX) < 6) return;

      dragged = true;
      rail.classList.add("is-dragging");
      if (event.cancelable) event.preventDefault();
      const nextTime = startTime - (deltaX / groupWidth) * duration;
      activeAnimation.currentTime = ((nextTime % duration) + duration) % duration;
    });

    const finishDrag = (event) => {
      if (event.pointerId !== activePointerId) return;
      activePointerId = null;
      activeAnimation = null;
      rail.classList.remove("is-dragging");
      rail.classList.remove("is-pressing");

      if (dragged) {
        suppressClick = true;
        suppressClickTimer = window.setTimeout(() => {
          suppressClick = false;
        }, 400);
      }
      dragged = false;
    };

    window.addEventListener("pointerup", finishDrag);
    window.addEventListener("pointercancel", finishDrag);
    rail.addEventListener(
      "click",
      (event) => {
        if (!suppressClick) return;
        event.preventDefault();
        event.stopPropagation();
        suppressClick = false;
        window.clearTimeout(suppressClickTimer);
      },
      true
    );
  }

  // ----- Event Listeners -----
  function bindEvents() {
    bindHomePromoDrag();
    $("#btn-fragment-tc-edit")?.addEventListener("click", () =>
      openFragmentLinkSheet(null, false)
    );

    $$("[data-nav]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.preventDefault();
        switchView(el.dataset.nav);
      });
    });

    $("#btn-top-balance")?.addEventListener("click", () => switchView("orders"));
    $("#btn-sheet-close")?.addEventListener("click", closeSheet);
    $("#action-sheet")?.addEventListener("click", (e) => {
      if (e.target === $("#action-sheet")) closeSheet();
    });
    $("#btn-nft-viewer-close")?.addEventListener("click", () => {
      $("#nft-artwork-viewer")?.close();
    });
    $("#nft-artwork-viewer")?.addEventListener("click", (e) => {
      if (e.target === $("#nft-artwork-viewer")) $("#nft-artwork-viewer").close();
    });
    $("#nft-artwork-viewer")?.addEventListener("close", () => {
      state.nftViewerItem = null;
    });
    $("#btn-nft-viewer-buy")?.addEventListener("click", () => {
      const item = state.nftViewerItem;
      if (!item) return;
      $("#nft-artwork-viewer")?.close();
      openNftBuySheet(item);
    });

    // Stars controls
    $("#btn-stars-self")?.addEventListener("click", () => {
      if (state.user?.username) {
        $("#stars-username").value = state.user.username;
        renderStarsSection();
        lookupUsername(state.user.username, $("#stars-recipient-preview"));
      } else {
        showToast("Sizda Telegram @username o‘rnatilmagan.", true);
      }
    });
    $("#btn-stars-lookup")?.addEventListener("click", () => {
      lookupUsername($("#stars-username").value, $("#stars-recipient-preview"));
    });
    let starsLookupTimer = null;
    $("#stars-username")?.addEventListener("input", (e) => {
      renderStarsSection();
      clearTimeout(starsLookupTimer);
      starsLookupTimer = setTimeout(() => {
        const v = e.target.value.trim();
        const preview = $("#stars-recipient-preview");
        if (v) lookupUsername(v, preview);
        else if (preview) preview.hidden = true;
      }, 600);
    });

    $("#stars-amount-input")?.addEventListener("input", (e) => {
      const raw = String(e.target.value || "").trim();
      if (!raw) return;
      const val = Number(raw);
      if (Number.isFinite(val) && val > 0) {
        const max = Number(state.pricing.stars?.max_amount || 1_000_000);
        state.starsAmount = Math.min(max, Math.trunc(val));
        renderStarsSection({ syncInput: false });
      }
    });
    $("#stars-amount-input")?.addEventListener("blur", () => {
      const min = Number(state.pricing.stars?.min_amount || 50);
      const max = Number(state.pricing.stars?.max_amount || 1_000_000);
      const raw = Number($("#stars-amount-input").value);
      state.starsAmount = Number.isFinite(raw)
        ? Math.min(max, Math.max(min, Math.trunc(raw)))
        : min;
      renderStarsSection({ syncInput: true });
    });
    $("#stars-slider")?.addEventListener("input", (e) => {
      state.starsAmount = Number(e.target.value);
      renderStarsSection();
    });
    $("#btn-stars-minus")?.addEventListener("click", () => {
      const min = Number(state.pricing.stars?.min_amount || 50);
      state.starsAmount = Math.max(min, state.starsAmount - 50);
      renderStarsSection();
    });
    $("#btn-stars-plus")?.addEventListener("click", () => {
      const max = Number(state.pricing.stars?.max_amount || 1_000_000);
      state.starsAmount = Math.min(max, state.starsAmount + 50);
      renderStarsSection();
    });
    $$("#stars-presets .preset-tile").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.starsAmount = Number(btn.dataset.stars);
        renderStarsSection();
      });
    });
    $("#btn-buy-stars")?.addEventListener("click", submitStarsOrder);

    // Premium controls
    $("#btn-premium-self")?.addEventListener("click", () => {
      if (state.user?.username) {
        $("#premium-username").value = state.user.username;
        lookupUsername(state.user.username, $("#premium-recipient-preview"));
      } else {
        showToast("Sizda Telegram @username o‘rnatilmagan.", true);
      }
    });
    $("#btn-premium-lookup")?.addEventListener("click", () => {
      lookupUsername($("#premium-username").value, $("#premium-recipient-preview"));
    });
    let premiumLookupTimer = null;
    $("#premium-username")?.addEventListener("input", (e) => {
      clearTimeout(premiumLookupTimer);
      premiumLookupTimer = setTimeout(() => {
        const v = e.target.value.trim();
        const preview = $("#premium-recipient-preview");
        if (v) lookupUsername(v, preview);
        else if (preview) preview.hidden = true;
      }, 600);
    });
    $("#btn-buy-premium")?.addEventListener("click", submitPremiumOrder);

    // Gifts controls
    let giftSearchTimer = null;
    $("#gift-search")?.addEventListener("input", (e) => {
      state.giftSearch = e.target.value;
      clearTimeout(giftSearchTimer);
      giftSearchTimer = setTimeout(renderGiftsGrid, 160);
    });
    $$("#gifts-filter-tabs [data-gift-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.giftFilter = btn.dataset.giftFilter;
        $$("#gifts-filter-tabs [data-gift-filter]").forEach((b) =>
          b.classList.toggle("is-active", b === btn)
        );
        syncTrackGlider($("#gifts-filter-tabs"), true);
        renderGiftsGrid();
      });
    });

    // Rent controls
    $$("#rent-subview-tabs [data-rent-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.rentSubtab = btn.dataset.rentTab;
        $$("#rent-subview-tabs [data-rent-tab]").forEach((b) =>
          b.classList.toggle("is-active", b === btn)
        );
        syncTrackGlider($("#rent-subview-tabs"), true);
        $("#rent-market-pane").hidden = state.rentSubtab !== "market";
        $("#rent-my-pane").hidden = state.rentSubtab !== "my";
        if (state.rentSubtab === "my") loadMyRentals();
      });
    });

    $("#rent-search").addEventListener("input", (e) => {
      state.rentSearch = e.target.value.trim();
      state.rentReqSeq++;
      state.rentLoadingMore = true;
      clearTimeout(state.rentSearchTimer);
      updateRentTools();
      $("#rent-result").textContent = "Qidirilmoqda…";
      state.rentSearchTimer = setTimeout(() => loadRentGifts(true), 260);
    });
    $("#rent-reset").onclick = resetRent;
    $("#rent-clear").onclick = () => {
      $("#rent-search").value = state.rentSearch = "";
      loadRentGifts(true);
      $("#rent-search").focus();
    };
    $("#rent-filter-open").onclick = openFilters;
    $("#rent-favorites").onclick = () => {
      state.savedOnly = !state.savedOnly;
      updateFavoriteUI();
      loadRentGifts(true);
    };
    $("#rent-gifts-grid").addEventListener("click", e => {
      const card = e.target.closest("[data-rental]");
      if (!card) return;
      const key = card.dataset.rental;
      const item = state.rentGifts.find(x => x.nft_address === key) || (state.savedOnly && state.favorites.get(key));
      if (!item) return;
      if (e.target.closest("[data-save]")) toggleFavorite(item);
      else openRentSheet(item);
    });
    $("#rent-sort")?.addEventListener("change", (e) => {
      state.rentSort = e.target.value;
      loadRentGifts(true);
    });
    $("#rent-model-filter")?.addEventListener("change", (e) => {
      state.rentModel = e.target.value;
      loadRentGifts(true);
    });
    $("#rent-backdrop-filter")?.addEventListener("change", (e) => {
      state.rentBackdrop = e.target.value;
      loadRentGifts(true);
    });
    $("#btn-rent-load-more")?.addEventListener("click", () => loadRentGifts(false));

    // NFT Buy controls
    $$("#nft-subview-tabs [data-nft-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.nftSubtab = btn.dataset.nftTab;
        $$("#nft-subview-tabs [data-nft-tab]").forEach((b) =>
          b.classList.toggle("is-active", b === btn)
        );
        syncTrackGlider($("#nft-subview-tabs"), true);
        $("#nft-market-pane").hidden = state.nftSubtab !== "market";
        $("#nft-collections-pane").hidden = state.nftSubtab !== "collections";
        $("#nft-my-pane").hidden = state.nftSubtab !== "my";
        if (state.nftSubtab === "my") loadMyNfts();
      });
    });

    let nftSearchTimer = null;
    $("#nft-search")?.addEventListener("input", (e) => {
      state.nftSearch = e.target.value.trim();
      clearTimeout(nftSearchTimer);
      nftSearchTimer = setTimeout(() => loadNftMarketplace(true), 320);
    });
    $("#nft-sort")?.addEventListener("change", (e) => {
      state.nftSort = e.target.value;
      loadNftMarketplace(true);
    });
    $("#nft-gifts-grid").addEventListener("click", e => {
      const button = e.target.closest("[data-nft-view-index],[data-nft-idx]");
      if (!button) return;
      const preview = button.dataset.nftViewIndex;
      const item = state.nftGifts[Number(preview ?? button.dataset.nftIdx)];
      if (!item) return;
      if (preview !== undefined) openNftArtworkViewer(item);
      else openNftBuySheet(item);
    });
    $("#btn-nft-load-more")?.addEventListener("click", () => loadNftMarketplace(false));
    $("#nft-col-search")?.addEventListener("input", (e) => {
      state.nftColSearch = e.target.value;
      renderNftAllCollections();
    });
    $("#nft-col-sort")?.addEventListener("change", (e) => {
      state.nftColSort = e.target.value;
      renderNftAllCollections();
    });
    $("#btn-nft-direct-buy")?.addEventListener("click", () => openNftBuySheet(null));

    // Cabinet refresh
    $("#flow-inbox").onclick = openInbox;
    for (const button of document.querySelectorAll("[data-history]")) {
      button.onclick = () => {
        historyGroup = button.dataset.history;
        renderHistory(flow.history(accountData || {}, state.user));
      };
    }
    $("#btn-refresh-orders")?.addEventListener("click", loadOrdersAndCabinet);

    // Back-to-top
    const backTopBtn = $("#btn-back-top");
    const updateBackTop = () => {
      backTopBtn?.classList.toggle("is-visible", window.scrollY > 560);
    };
    window.addEventListener("scroll", updateBackTop, { passive: true });
    updateBackTop();
    backTopBtn?.addEventListener("click", () => {
      triggerHaptic("light");
      window.scrollTo({ top: 0, behavior: "smooth" });
    });

    // Fetch each catalog only when the corresponding tab is first opened.

    // ----- Design & Customization Studio Bindings -----
    function toggleQuickScheme() {
      const curr = resolveScheme(state.custom.schemeMode);
      state.custom.schemeMode = curr === "dark" ? "light" : "dark";
      triggerHaptic("medium");
      applyCustomization(true);
    }

    $("#btn-quick-scheme")?.addEventListener("click", toggleQuickScheme);
    $("#btn-studio-toggle-scheme")?.addEventListener("click", toggleQuickScheme);

    $$("#studio-scheme-tabs [data-scheme-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.custom.schemeMode = btn.dataset.schemeMode;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $$("#studio-theme-grid [data-theme-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.custom.theme = btn.dataset.themeId;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $$("#studio-accent-row [data-accent-id]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.custom.accent = btn.dataset.accentId;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $$("#studio-glass-tabs [data-glass-style]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.custom.glassStyle = btn.dataset.glassStyle;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $$("#studio-glass-effect-tabs [data-glass-effect]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.custom.glassEffect = btn.dataset.glassEffect;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $("#studio-blur-slider")?.addEventListener("input", (e) => {
      state.custom.blurPx = Number(e.target.value);
      applyCustomization(true);
    });

    $$("#studio-radius-tabs [data-radius-style]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.custom.radius = btn.dataset.radiusStyle;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $$("#studio-font-tabs [data-font-style]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.custom.font = btn.dataset.fontStyle;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $$("#studio-density-tabs [data-density-style]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.custom.density = btn.dataset.densityStyle;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $$("#studio-dock-tabs [data-dock-style]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.custom.dockStyle = btn.dataset.dockStyle;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $$("#studio-grid-tabs [data-grid-style]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.custom.gridMode = btn.dataset.gridStyle;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $("#studio-start-view")?.addEventListener("change", (e) => {
      state.custom.startView = e.target.value;
      triggerHaptic("light");
      applyCustomization(true);
    });

    $("#tog-glass-objects")?.addEventListener("change", (e) => {
      state.custom.showGlassObjects = Boolean(e.target.checked);
      applyCustomization(true);
    });
    $("#tog-reduced-motion")?.addEventListener("change", (e) => {
      state.custom.reducedMotion = Boolean(e.target.checked);
      applyCustomization(true);
    });
    $("#tog-show-balance")?.addEventListener("change", (e) => {
      state.custom.showBalance = Boolean(e.target.checked);
      applyCustomization(true);
    });
    $("#tog-stars-presets")?.addEventListener("change", (e) => {
      state.custom.showStarsPresets = Boolean(e.target.checked);
      applyCustomization(true);
    });
    $("#tog-auto-self")?.addEventListener("change", (e) => {
      state.custom.autoFillSelf = Boolean(e.target.checked);
      if (state.custom.autoFillSelf && state.user?.username) {
        if ($("#stars-username") && !$("#stars-username").value) {
          $("#stars-username").value = state.user.username;
        }
        if ($("#premium-username") && !$("#premium-username").value) {
          $("#premium-username").value = state.user.username;
        }
        renderStarsSection();
      }
      applyCustomization(true);
    });
    $("#tog-haptics")?.addEventListener("change", (e) => {
      state.custom.haptics = Boolean(e.target.checked);
      applyCustomization(true);
      if (state.custom.haptics) triggerHaptic("medium");
    });

    [
      ["#tog-mod-stars", "stars"],
      ["#tog-mod-premium", "premium"],
      ["#tog-mod-gifts", "gifts"],
      ["#tog-mod-rent", "rent"],
      ["#tog-mod-nft", "nft"],
    ].forEach(([sel, modKey]) => {
      $(sel)?.addEventListener("change", (e) => {
        const nextVal = Boolean(e.target.checked);
        const mods = { ...state.custom.modules, [modKey]: nextVal };
        const activeCount = ["stars", "premium", "gifts", "rent", "nft"].filter((k) => mods[k] !== false).length;
        if (activeCount === 0) {
          e.target.checked = true;
          showToast("Kamida bitta xizmat bo‘limi faol bo‘lishi kerak.", true);
          return;
        }
        state.custom.modules[modKey] = nextVal;
        triggerHaptic("light");
        applyCustomization(true);
      });
    });

    $("#btn-reset-design")?.addEventListener("click", () => {
      state.custom = createDefaultCustom();
      triggerHaptic("medium");
      applyCustomization(true);
      showToast("Barcha dizayn va funksiya sozlamalari standartga qaytarildi.");
    });

    attachTrackGliderEvents($("#desktop-nav"), ".nav-segment");
    attachTrackGliderEvents($("#mobile-dock"), ".dock-btn");
    $$(".segmented-control").forEach((ctrl) => attachTrackGliderEvents(ctrl, ".seg-btn"));
    window.addEventListener("resize", () => syncAllGliders(false));
    document.fonts?.ready?.then(() => syncAllGliders(false));

    try {
      tg?.BackButton?.onClick?.(() => {
        const dlg = $("#action-sheet");
        if (dlg?.open) {
          closeSheet();
          return;
        }
        const homeView = isViewEnabled(state.custom.startView || "stars")
          ? state.custom.startView || "stars"
          : getFirstEnabledView();
        switchView(homeView);
      });
    } catch {
      // ignore outside Telegram
    }
  }

  let loaderHidden = false;
  function hideAppLoader() {
    if (loaderHidden) return;
    loaderHidden = true;
    document.body.classList.remove("is-loading");
    const loader = $("#app-loader");
    if (loader) {
      loader.classList.add("is-leaving");
      setTimeout(() => loader.remove(), 460);
    }
    syncAllGliders(false);
    refreshAOS();
  }

  document.body.classList.add("is-loading");
  setupViewport();
  new LiquidGlassNav();
  bindEvents();
  setupInfiniteScroll();
  applyCustomization(false);
  renderBotStatusCard();
  switchView(resolveInitialView());

  const minSplashMs = state.custom?.reducedMotion ? 80 : 520;
  const minDelay = new Promise((r) => setTimeout(r, minSplashMs));
  const maxTimeout = new Promise((r) => setTimeout(r, 2200));
  Promise.race([
    Promise.all([loadBootstrap(), minDelay]),
    maxTimeout,
  ]).finally(hideAppLoader);
})();
