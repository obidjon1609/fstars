const tg = window.Telegram?.WebApp || null;

const STORAGE_KEYS = {
  seasonOverride: "fstars_season_override",
  schemeOverride: "fstars_scheme_override",
  fxEnabled: "fstars_fx_enabled",
};

const CAT_LABELS = {
  stars: "Hisobga Stars paketlari",
  premium: "Telegram Premium tariflari",
  smm: "SMM xizmatlar",
  gift: "Telegram Giftlar",
};

const EMOJI_MAP = {
  bear: "🧸",
  heart_gift: "💝",
  rose: "🌹",
  cake: "🎂",
  rocket: "🚀",
  trophy: "🏆",
  ring: "💍",
  diamond: "💎",
  stars: "🌟",
  star: "⭐",
  gift: "🎁",
  smm: "📈",
};

const state = {
  bootstrap: null,
  catalog: null,
  orders: [],
  rentals: [],
  leaderboard: [],
  activeView: "shop",
  activeCat: "stars",
  catalogSearch: "",
  orderFilter: "all",
  rentTab: "bot",
  fragment: {
    items: [],
    category: "all",
    search: "",
    sort: "default",
    offset: 0,
    total: 0,
    loaded: false,
    loading: false,
  },
  seasonOverride: localStorage.getItem(STORAGE_KEYS.seasonOverride) || "auto",
  schemeOverride: localStorage.getItem(STORAGE_KEYS.schemeOverride) || "auto",
  fxEnabled: localStorage.getItem(STORAGE_KEYS.fxEnabled) !== "0",
  clockTimer: null,
  fragTimer: null,
  fxController: null,
  checkoutDraft: null,
  admin: {
    tab: "overview",
    orderStatus: "",
    userQuery: "",
    overview: null,
    orders: [],
    users: [],
    products: [],
    rentals: [],
    nfts: [],
    settings: null,
  },
};

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function formatNum(value) {
  return Math.round(Number(value) || 0)
    .toString()
    .replace(/\B(?=(\d{3})+(?!\d))/g, " ");
}

function haptic(type = "light") {
  try {
    if (!tg?.HapticFeedback) return;
    if (type === "success" || type === "error" || type === "warning") {
      tg.HapticFeedback.notificationOccurred(type);
    } else {
      tg.HapticFeedback.impactOccurred(type);
    }
  } catch {
    // Ignore when outside Telegram
  }
}

function showToast(message, kind = "info") {
  const region = $("#toast-region");
  if (!region) return;
  const el = document.createElement("div");
  el.className = `toast-item ${kind === "error" ? "is-error" : kind === "success" ? "is-success" : ""}`;
  el.textContent = message;
  region.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 3400);
}

async function copyText(text, label = "Nusxalandi") {
  try {
    await navigator.clipboard.writeText(text);
    haptic("success");
    showToast(label, "success");
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    ta.remove();
    haptic("success");
    showToast(label, "success");
  }
}

/* ---------- Top-layer Dialog Helpers (Modern Web Guidance) ---------- */
let supportsDisplayTransition;
function canTransitionDisplay() {
  if (supportsDisplayTransition !== undefined) return supportsDisplayTransition;
  if (!window.CSS?.supports?.("transition-behavior", "allow-discrete") || !document.body) {
    return false;
  }
  const probe = document.createElement("div");
  probe.style.cssText = "transition: display 1s allow-discrete !important; display: block;";
  document.body.appendChild(probe);
  getComputedStyle(probe).display;
  probe.style.display = "none";
  supportsDisplayTransition = getComputedStyle(probe).display === "block";
  probe.remove();
  return supportsDisplayTransition;
}

function supportsTopLayerExit() {
  return Boolean(window.CSS?.supports?.("overlay", "auto") && canTransitionDisplay());
}

async function closeDialogAnimated(dialog) {
  if (!dialog || !dialog.open) return;
  if (!supportsTopLayerExit()) {
    dialog.setAttribute("data-closing", "");
    const animations = dialog.getAnimations({ subtree: true });
    if (animations.length > 0) {
      await Promise.race([
        Promise.allSettled(animations.map((a) => a.finished)),
        new Promise((resolve) => setTimeout(resolve, 400)),
      ]);
    }
    if (!dialog.hasAttribute("data-closing")) return;
    dialog.removeAttribute("data-closing");
  }
  dialog.close();
}

function setupDialogLightDismiss() {
  const dialogs = $$("dialog.modal-dialog");
  const hasClosedBy = "closedBy" in HTMLDialogElement.prototype;
  for (const dialog of dialogs) {
    dialog.addEventListener("cancel", (event) => {
      event.preventDefault();
      closeDialogAnimated(dialog);
    });
    if (!hasClosedBy) {
      let pressedOutside = false;
      const isOutside = (e) => {
        const r = dialog.getBoundingClientRect();
        return (
          e.clientX < r.left ||
          e.clientX > r.right ||
          e.clientY < r.top ||
          e.clientY > r.bottom
        );
      };
      dialog.addEventListener("pointerdown", (e) => {
        pressedOutside = isOutside(e);
      });
      dialog.addEventListener("pointerup", (e) => {
        if (pressedOutside && isOutside(e)) {
          closeDialogAnimated(dialog);
        }
      });
    }
  }
}

/* ---------- API Client ---------- */
function getInitData() {
  return tg?.initData || "";
}

async function apiFetch(path, options = {}) {
  const headers = new Headers(options.headers || {});
  const initData = getInitData();
  if (initData) {
    headers.set("X-Telegram-Init-Data", initData);
  }
  if (!(options.body instanceof FormData) && options.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const resp = await fetch(path, { ...options, headers });
  let data;
  try {
    data = await resp.json();
  } catch {
    throw new Error("Server javobini o‘qib bo‘lmadi.");
  }
  if (!resp.ok || data?.ok === false) {
    const errMsg = data?.error?.message || `So‘rov xatosi (${resp.status})`;
    const err = new Error(errMsg);
    err.code = data?.error?.code || "api_error";
    err.payload = data;
    throw err;
  }
  return data;
}

/* ---------- Timezone & Seasonal Theme Engine ---------- */
function getClientTimeZone() {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Tashkent";
  } catch {
    return "Asia/Tashkent";
  }
}

function resolveEffectiveScheme(themeMeta) {
  if (state.schemeOverride === "dark" || state.schemeOverride === "light") {
    return state.schemeOverride;
  }
  if (tg?.colorScheme === "dark" || tg?.colorScheme === "light") {
    return tg.colorScheme;
  }
  return themeMeta?.suggested_scheme || "dark";
}

function applyThemeAndClock() {
  const theme = state.bootstrap?.theme;
  const season =
    state.seasonOverride !== "auto"
      ? state.seasonOverride
      : theme?.season || "winter";
  const scheme = resolveEffectiveScheme(theme);
  const dayPhase = theme?.day_phase || "day";

  const root = document.documentElement;
  root.setAttribute("data-season", season);
  root.setAttribute("data-dayphase", dayPhase);
  root.setAttribute("data-scheme", scheme);

  const seasonInfoMap = {
    winter: { emoji: "❄️", label: "Qish", title: "Qishki Premium Do‘kon" },
    spring: { emoji: "🌸", label: "Bahor", title: "Bahoriy Premium Do‘kon" },
    summer: { emoji: "☀️", label: "Yoz", title: "Yozgi Premium Do‘kon" },
    autumn: { emoji: "🍂", label: "Kuz", title: "Oltin Kuz Do‘koni" },
  };
  const info = seasonInfoMap[season] || seasonInfoMap.winter;

  const pillEmoji = $("#season-pill-emoji");
  const pillLabel = $("#season-pill-label");
  const heroTitle = $("#shop-heading");
  if (pillEmoji) pillEmoji.textContent = info.emoji;
  if (pillLabel) {
    pillLabel.textContent = `${info.label} • ${theme?.day_phase_label || "Kunduz"}`;
  }
  if (heroTitle) heroTitle.textContent = info.title;

  updateUzbekistanClock(theme);
  syncThemeModalButtons();
  updateSeasonCanvasMode(season);
}

function updateUzbekistanClock(theme) {
  const tz = theme?.timezone || "Asia/Tashkent";
  let formattedTime = theme?.local_time || "--:--";
  try {
    formattedTime = new Intl.DateTimeFormat("uz-UZ", {
      timeZone: tz,
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(new Date());
  } catch {
    // fallback to server time
  }
  const clockEl = $("#hero-clock");
  if (clockEl) {
    clockEl.textContent = `${theme?.country || "O‘zbekiston"} • ${formattedTime}`;
  }
  const tzNameEl = $("#theme-tz-name");
  const localTimeEl = $("#theme-local-time");
  const dayPhaseEl = $("#theme-day-phase");
  if (tzNameEl) tzNameEl.textContent = `${tz} (${theme?.utc_offset || "UTC+05:00"})`;
  if (localTimeEl) localTimeEl.textContent = formattedTime;
  if (dayPhaseEl) dayPhaseEl.textContent = theme?.day_phase_label || "Kunduz";
}

function syncThemeModalButtons() {
  $$("[data-season-pick]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.seasonPick === state.seasonOverride);
  });
  $$("[data-scheme-pick]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.schemePick === state.schemeOverride);
  });
  const fxToggle = $("#toggle-fx");
  if (fxToggle) fxToggle.checked = state.fxEnabled;
}

/* ---------- Lightweight GPU-Friendly Seasonal Canvas ---------- */
function createSeasonCanvasEngine() {
  const canvas = $("#season-canvas");
  if (!canvas) return { setMode: () => {} };
  const ctx = canvas.getContext("2d", { alpha: true });
  if (!ctx) return { setMode: () => {} };

  const reducedMotionQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
  let rafId = 0;
  let running = false;
  let season = "winter";
  let particles = [];
  let width = 0;
  let height = 0;

  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    width = window.innerWidth;
    height = window.innerHeight;
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  function makeParticle(randomY = false) {
    return {
      x: Math.random() * (width || 400),
      y: randomY ? Math.random() * (height || 700) : -12,
      r: 1.4 + Math.random() * 2.8,
      vy: 0.4 + Math.random() * 0.9,
      vx: (Math.random() - 0.5) * 0.45,
      alpha: 0.25 + Math.random() * 0.5,
      phase: Math.random() * Math.PI * 2,
    };
  }

  function initParticles() {
    const count = width < 640 ? 24 : 38;
    particles = Array.from({ length: count }, () => makeParticle(true));
  }

  function getParticleColor() {
    const isLight = document.documentElement.getAttribute("data-scheme") === "light";
    if (season === "spring") return isLight ? "219, 39, 119" : "249, 168, 212";
    if (season === "summer") return isLight ? "217, 119, 6" : "253, 224, 71";
    if (season === "autumn") return isLight ? "194, 65, 12" : "251, 146, 60";
    return isLight ? "14, 116, 144" : "224, 242, 254";
  }

  function tick() {
    if (!running) return;
    ctx.clearRect(0, 0, width, height);
    const rgb = getParticleColor();

    for (const p of particles) {
      p.phase += 0.015;
      p.x += p.vx + Math.sin(p.phase) * 0.22;
      p.y += season === "summer" ? -p.vy * 0.45 : p.vy;

      if (p.y > height + 16) {
        p.y = -12;
        p.x = Math.random() * width;
      } else if (p.y < -16) {
        p.y = height + 12;
        p.x = Math.random() * width;
      }
      if (p.x > width + 16) p.x = -12;
      if (p.x < -16) p.x = width + 12;

      ctx.fillStyle = `rgba(${rgb}, ${p.alpha.toFixed(2)})`;
      ctx.beginPath();
      if (season === "spring" || season === "autumn") {
        ctx.ellipse(p.x, p.y, p.r * 1.4, p.r * 0.75, p.phase, 0, Math.PI * 2);
      } else {
        ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
      }
      ctx.fill();
    }
    rafId = requestAnimationFrame(tick);
  }

  function evaluateRunState() {
    const shouldRun =
      state.fxEnabled &&
      !reducedMotionQuery.matches &&
      document.visibilityState === "visible";

    if (shouldRun && !running) {
      running = true;
      resize();
      if (particles.length === 0) initParticles();
      rafId = requestAnimationFrame(tick);
    } else if (!shouldRun && running) {
      running = false;
      cancelAnimationFrame(rafId);
      ctx.clearRect(0, 0, width, height);
    } else if (!shouldRun) {
      ctx.clearRect(0, 0, width, height);
    }
  }

  window.addEventListener("resize", () => {
    if (running) resize();
  });
  document.addEventListener("visibilitychange", evaluateRunState);
  reducedMotionQuery.addEventListener("change", evaluateRunState);

  return {
    setMode(nextSeason) {
      season = nextSeason || "winter";
      evaluateRunState();
    },
  };
}

function updateSeasonCanvasMode(season) {
  if (!state.fxController) {
    state.fxController = createSeasonCanvasEngine();
  }
  state.fxController.setMode(season);
}

/* ---------- Navigation & Views ---------- */
function switchView(viewName) {
  state.activeView = viewName;
  $$(".view-panel").forEach((panel) => {
    const active = panel.id === `view-${viewName}`;
    panel.hidden = !active;
    panel.classList.toggle("is-active", active);
  });
  $$(".nav-tab").forEach((tab) => {
    tab.classList.toggle("is-active", tab.dataset.view === viewName);
  });

  if (tg?.BackButton) {
    if (viewName !== "shop") tg.BackButton.show();
    else tg.BackButton.hide();
  }

  if (viewName === "orders") {
    loadOrders();
  } else if (viewName === "cabinet") {
    loadLeaderboard();
  } else if (viewName === "admin") {
    loadAdminTab();
  } else if (viewName === "rent" && state.rentTab === "fragment" && !state.fragment.loaded) {
    loadFragmentCatalog(true);
  }
}

/* ---------- Render Functions ---------- */
function renderBootstrap() {
  const b = state.bootstrap;
  if (!b) return;
  const { user, rates, referral } = b;

  $("#header-balance").textContent = `${formatNum(user.balance)} so‘m`;
  $("#hero-balance").textContent = `${formatNum(user.balance)} so‘m`;
  $("#hero-greeting").textContent = `Assalomu alaykum, ${user.full_name}!`;
  $("#hero-star-rate").textContent = `${formatNum(rates.post_star_price_uzs)} so‘m`;
  $("#hero-ton-rate").textContent = `${formatNum(rates.ton_uzs_rate)} so‘m`;
  $("#hero-tagline").textContent =
    b.theme?.season_tagline || "Stars, Premium, SMM va NFT ijarasi bitta tezkor ilovada.";

  const badge = $("#nav-orders-badge");
  if (user.pending_orders > 0) {
    badge.hidden = false;
    badge.textContent = String(user.pending_orders);
  } else {
    badge.hidden = true;
  }

  // Post Stars calculator defaults
  $("#calc-unit-badge").textContent = `${formatNum(rates.post_star_price_uzs)} so‘m / ⭐`;
  $("#calc-min-hint").textContent = `Min: ${formatNum(rates.min_post_stars)} ⭐`;
  const qtyInput = $("#post-qty-input");
  qtyInput.min = String(rates.min_post_stars);
  if (Number(qtyInput.value) < rates.min_post_stars) {
    qtyInput.value = String(rates.min_post_stars);
  }
  updatePostStarsCalculation();

  // Cabinet
  const avatar = $("#profile-avatar");
  if (user.photo_url) {
    avatar.innerHTML = `<img src="${escapeHtml(user.photo_url)}" alt="">`;
  } else {
    const initials = (user.full_name || "FS")
      .split(/\s+/)
      .slice(0, 2)
      .map((s) => s[0] || "")
      .join("")
      .toUpperCase();
    avatar.textContent = initials || "FS";
  }
  $("#cabinet-heading").textContent = user.full_name;
  $("#profile-handle").textContent = `${user.username ? "@" + user.username : "Username yo‘q"} • ID: ${user.user_id}`;
  $("#profile-role-badge").hidden = !user.is_admin;
  const adminTab = $("#nav-admin-tab");
  if (adminTab) adminTab.hidden = !user.is_admin;
  $("#cab-balance").textContent = `${formatNum(user.balance)} so‘m`;
  $("#cab-spent").textContent = `${formatNum(user.total_spent)} so‘m`;
  $("#cab-refs").textContent = `${user.referrals_count} ta`;
  $("#cab-rentals").textContent = `${user.active_rentals} ta`;

  // Referral
  const refCard = $("#referral-card");
  if (referral.enabled) {
    refCard.hidden = false;
    $("#ref-bonus-desc").textContent =
      referral.bonus_type === "purchase"
        ? `Har bir do‘stingiz xarididan ${referral.bonus_amount}% bonus olasiz!`
        : `Har bir taklif uchun ${formatNum(referral.bonus_amount)} so‘m bonus!`;
    $("#ref-link-text").textContent = referral.link || "Bot username aniqlanmadi";
  } else {
    refCard.hidden = true;
  }

  const supportHandle = (b.support_username || "@admin").replace(/^@/, "");
  const supportLink = $("#btn-support-link");
  supportLink.href = `https://t.me/${encodeURIComponent(supportHandle)}`;
  supportLink.textContent = `Yordam (${b.support_username || "@admin"})`;

  renderActiveRentalBanner(b.pending_rental);
}

function updatePostStarsCalculation() {
  const rates = state.bootstrap?.rates || {
    post_star_price_uzs: 250,
    min_post_stars: 1,
    stars_uzs_rate: 250,
    ton_uzs_rate: 35000,
  };
  const raw = Number($("#post-qty-input")?.value || 0);
  const qty = Number.isFinite(raw) && raw > 0 ? Math.floor(raw) : 0;
  const totalUzs = qty * Number(rates.post_star_price_uzs || 250);
  const eqStars = Math.max(1, Math.ceil(totalUzs / Math.max(1, Number(rates.stars_uzs_rate || 250))));
  const eqTon = (totalUzs / Math.max(1, Number(rates.ton_uzs_rate || 35000))).toFixed(3);

  $("#calc-total-uzs").textContent = `${formatNum(totalUzs)} so‘m`;
  $("#calc-total-alt").textContent = `≈ ${formatNum(eqStars)} Telegram ⭐ • ≈ ${eqTon} TON`;

  $$("#post-presets .preset-chip").forEach((chip) => {
    chip.classList.toggle("is-selected", Number(chip.dataset.qty) === qty);
  });
}

function renderCatalog() {
  const cat = state.catalog;
  if (!cat) return;

  for (const key of ["stars", "premium", "smm", "gift"]) {
    const el = $(`#count-${key}`);
    if (el) el.textContent = String(cat.counts?.[key] ?? 0);
  }

  const postPanel = $("#post-stars-panel");
  if (postPanel) postPanel.hidden = state.activeCat !== "stars";

  $("#catalog-section-title").textContent = CAT_LABELS[state.activeCat] || "Xizmatlar";

  const query = state.catalogSearch.trim().toLowerCase();
  const filtered = (cat.products || []).filter((p) => {
    if (p.category !== state.activeCat) return false;
    if (!query) return true;
    return p.title.toLowerCase().includes(query);
  });

  const grid = $("#products-grid");
  if (filtered.length === 0) {
    grid.innerHTML = `<div class="empty-state">Ushbu bo‘limda mos xizmat topilmadi.</div>`;
  } else {
    grid.innerHTML = filtered
      .map((item) => {
        const icon = EMOJI_MAP[item.emoji_key] || "✨";
        return `
          <article class="product-card">
            <div class="product-top">
              <div class="product-icon-badge" aria-hidden="true">${icon}</div>
              <span class="product-cat-tag">${escapeHtml(item.category)}</span>
            </div>
            <div>
              <h3 class="product-title">${escapeHtml(item.title)}</h3>
            </div>
            <div class="product-foot">
              <div>
                <strong class="product-price">${formatNum(item.price_uzs)} so‘m</strong>
                <span class="product-alt">${formatNum(item.stars_price)} ⭐ • ${escapeHtml(item.ton_price)} TON</span>
              </div>
              <button type="button" class="btn btn-primary btn-sm" data-buy-product="${item.id}">Tanlash</button>
            </div>
          </article>
        `;
      })
      .join("");
  }

  renderRentNfts();
}

function renderRentNfts() {
  const nfts = state.catalog?.rent_nfts || [];
  const grid = $("#rent-nfts-grid");
  if (!grid) return;
  if (nfts.length === 0) {
    grid.innerHTML = `
      <div class="empty-state">
        Hozircha bot inventarida bo‘sh NFT yo‘q. Yuqoridagi <strong>Fragment Jonli</strong> bo‘limini ko‘rishingiz mumkin.
      </div>
    `;
    return;
  }
  grid.innerHTML = nfts
    .map(
      (nft) => `
      <article class="product-card">
        <div class="product-top">
          <div class="product-icon-badge" aria-hidden="true">💠</div>
          <span class="product-cat-tag">Bo‘sh</span>
        </div>
        <div>
          <h3 class="product-title">${escapeHtml(nft.title)}</h3>
          <p class="product-sub">${escapeHtml(nft.nft_address.slice(0, 12))}...${escapeHtml(nft.nft_address.slice(-6))}</p>
        </div>
        <div class="product-foot">
          <div>
            <strong class="product-price">${escapeHtml(nft.daily_price_ton)} TON / kun</strong>
            <span class="product-alt">≈ ${formatNum(nft.daily_price_uzs)} so‘m / kun</span>
          </div>
          <button type="button" class="btn btn-primary btn-sm" data-rent-nft="${nft.id}">Ijaraga olish</button>
        </div>
      </article>
    `
    )
    .join("");
}

function renderActiveRentalBanner(rental) {
  const banner = $("#active-rental-banner");
  if (!banner) return;
  if (!rental) {
    banner.hidden = true;
    banner.innerHTML = "";
    return;
  }
  banner.hidden = false;
  let actionHtml = "";
  if (rental.status === "awaiting_payment") {
    actionHtml = `<button type="button" class="btn btn-primary btn-sm" data-open-rental-flow="${rental.id}">TON To‘lovini davom ettirish</button>`;
  } else if (rental.status === "awaiting_account_link") {
    actionHtml = `<button type="button" class="btn btn-primary btn-sm" data-open-rental-flow="${rental.id}">tc:// havolasini yuborish</button>`;
  }

  banner.innerHTML = `
    <div class="panel-header">
      <div>
        <span class="eyebrow">Joriy faol jarayon</span>
        <h2 class="panel-title">${escapeHtml(rental.nft_title)} (${rental.duration_days} kun)</h2>
      </div>
      <span class="status-badge is-warn">${escapeHtml(rental.status_label)}</span>
    </div>
    <p class="panel-sub">Buyurtma: <code>${escapeHtml(rental.rental_uid)}</code> • To‘lov: <strong>${escapeHtml(rental.amount_ton)} TON</strong></p>
    ${actionHtml ? `<div class="order-actions">${actionHtml}</div>` : ""}
  `;
}

function renderFragmentCatalog() {
  const frag = state.fragment;
  const grid = $("#fragment-grid");
  const loadWrap = $("#frag-load-more-wrap");
  if (!grid) return;

  if (frag.loading && frag.items.length === 0) {
    grid.innerHTML = `<div class="skeleton-card"></div><div class="skeleton-card"></div><div class="skeleton-card"></div>`;
    loadWrap.hidden = true;
    return;
  }

  if (frag.items.length === 0) {
    grid.innerHTML = `<div class="empty-state">Fragment’da mos NFTlar topilmadi.</div>`;
    loadWrap.hidden = true;
    return;
  }

  grid.innerHTML = frag.items
    .map(
      (item) => `
      <article class="product-card">
        <div class="product-top">
          ${
            item.image_url
              ? `<img class="frag-thumb" src="${escapeHtml(item.image_url)}" alt="${escapeHtml(item.title)}" loading="lazy" decoding="async" width="48" height="48">`
              : `<div class="product-icon-badge" aria-hidden="true">💎</div>`
          }
          <span class="product-cat-tag">${escapeHtml(item.category)}</span>
        </div>
        <div>
          <h3 class="product-title">${escapeHtml(item.title)}</h3>
          <p class="product-sub">${escapeHtml(item.subtitle)}</p>
        </div>
        <div class="product-foot">
          <div>
            <strong class="product-price">${escapeHtml(item.price_label)}</strong>
          </div>
          <a class="btn btn-glass btn-sm" href="${escapeHtml(item.url)}" target="_blank" rel="noopener">Fragment</a>
        </div>
      </article>
    `
    )
    .join("");

  loadWrap.hidden = frag.items.length >= frag.total;
}

function statusBadgeClass(status) {
  if (["completed", "active"].includes(status)) return "is-ok";
  if (["rejected", "api_failed", "cancelled"].includes(status)) return "is-bad";
  return "is-warn";
}

const RENTAL_FILTER_MAP = {
  awaiting_payment: "pending",
  awaiting_account_link: "pending",
  awaiting_review: "processing",
  install_pending: "processing",
  active: "processing",
  removal_pending: "processing",
  completed: "completed",
};

function rentalMatchesFilter(rental) {
  if (state.orderFilter === "all") return true;
  return RENTAL_FILTER_MAP[rental.status] === state.orderFilter;
}

function renderOrders() {
  const list = $("#orders-list");
  if (!list) return;

  const filtered = state.orders.filter((o) => {
    if (state.orderFilter === "all") return true;
    return o.status === state.orderFilter;
  });

  const filteredRentals = state.rentals.filter(rentalMatchesFilter);

  if (filtered.length === 0 && filteredRentals.length === 0) {
    list.innerHTML = `<div class="empty-state">Hozircha buyurtmalar mavjud emas.</div>`;
    return;
  }

  const orderHtml = filtered
    .map((o) => {
      const actions = [];
      if (o.status === "pending") {
        actions.push(
          `<button type="button" class="btn btn-primary btn-sm" data-resume-order="${escapeHtml(o.order_uid)}">${o.has_receipt ? "Holatni ko‘rish" : "To‘lash / Chek"}</button>`
        );
        if (!o.has_receipt) {
          actions.push(
            `<button type="button" class="btn btn-danger btn-sm" data-cancel-order="${escapeHtml(o.order_uid)}">Bekor qilish</button>`
          );
        }
      }
      return `
        <article class="order-card">
          <div class="order-head">
            <span class="order-uid">${escapeHtml(o.order_uid)}</span>
            <span class="status-badge ${statusBadgeClass(o.status)}">${escapeHtml(o.status_label)}</span>
          </div>
          <div>
            <h2 class="product-title">${escapeHtml(o.item_title)}</h2>
            <div class="order-meta">
              <span>Manzil: <strong>${escapeHtml(o.target)}</strong></span>
              <span>Summa: <strong>${formatNum(o.amount_uzs)} so‘m</strong></span>
              <span>Usul: ${escapeHtml(o.payment_method)}</span>
            </div>
          </div>
          ${actions.length ? `<div class="order-actions">${actions.join("")}</div>` : ""}
        </article>
      `;
    })
    .join("");

  const rentalHtml =
    filteredRentals.length > 0
      ? `<h2 class="section-heading">NFT Ijaralarim</h2>` +
        filteredRentals
          .map(
            (r) => `
          <article class="order-card">
            <div class="order-head">
              <span class="order-uid">${escapeHtml(r.rental_uid)}</span>
              <span class="status-badge ${statusBadgeClass(r.status)}">${escapeHtml(r.status_label)}</span>
            </div>
            <div>
              <h3 class="product-title">💠 ${escapeHtml(r.nft_title)} (${r.duration_days} kun)</h3>
              <div class="order-meta">
                <span>To‘lov: <strong>${escapeHtml(r.amount_ton)} TON</strong></span>
                ${r.expires_at ? `<span>Tugash (UTC): ${escapeHtml(r.expires_at)}</span>` : ""}
              </div>
            </div>
            ${
              ["awaiting_payment", "awaiting_account_link"].includes(r.status)
                ? `<div class="order-actions"><button type="button" class="btn btn-primary btn-sm" data-open-rental-flow="${r.id}">Davom ettirish</button></div>`
                : ""
            }
          </article>
        `
          )
          .join("")
      : "";

  const ordersSection =
    orderHtml ||
    (filteredRentals.length
      ? ""
      : `<div class="empty-state">Tanlangan filtr bo‘yicha buyurtmalar yo‘q.</div>`);
  list.innerHTML = ordersSection + rentalHtml;
}

function renderLeaderboard() {
  const list = $("#leaderboard-list");
  if (!list) return;
  if (state.leaderboard.length === 0) {
    list.innerHTML = `<li class="empty-state">Reyting hali bo‘sh.</li>`;
    return;
  }
  const medals = { 1: "🥇", 2: "🥈", 3: "🥉" };
  list.innerHTML = state.leaderboard
    .map(
      (item) => `
      <li class="lb-item ${item.is_me ? "is-me" : ""}">
        <span class="lb-left">
          <span>${medals[item.rank] || `${item.rank}.`}</span>
          <span class="lb-name">${escapeHtml(item.full_name)} ${item.is_me ? "(Siz)" : ""}</span>
        </span>
        <strong>${formatNum(item.total_spent)} so‘m</strong>
      </li>
    `
    )
    .join("");
}

/* ---------- Data Loaders ---------- */
async function refreshBootstrap() {
  const tz = encodeURIComponent(getClientTimeZone());
  state.bootstrap = await apiFetch(`/api/bootstrap?tz=${tz}`);
  renderBootstrap();
  applyThemeAndClock();
}

async function loadCatalog() {
  state.catalog = await apiFetch("/api/catalog");
  renderCatalog();
}

async function loadOrders() {
  try {
    const data = await apiFetch("/api/orders");
    state.orders = data.orders || [];
    state.rentals = data.rentals || [];
    renderOrders();
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function loadLeaderboard() {
  try {
    const data = await apiFetch("/api/leaderboard");
    state.leaderboard = data.items || [];
    renderLeaderboard();
  } catch (err) {
    console.warn("Leaderboard load failed:", err);
  }
}

/* ---------- Admin Panel ---------- */
const ADMIN_ORDER_ACTIONS = {
  pending: [
    ["approve", "Tasdiqlash", "btn-primary"],
    ["reject", "Rad etish", "btn-danger"],
  ],
  processing: [
    ["complete", "Bajarildi", "btn-primary"],
    ["reject", "Rad etish", "btn-danger"],
  ],
  review: [["reject", "Rad etish", "btn-danger"]],
};

function switchAdminTab(tab) {
  state.admin.tab = tab;
  $$("[data-admin-tab]").forEach((b) => b.classList.toggle("is-active", b.dataset.adminTab === tab));
  $$(".admin-pane").forEach((pane) => {
    pane.hidden = pane.id !== `admin-pane-${tab}`;
  });
  loadAdminTab();
}

async function loadAdminTab() {
  const tab = state.admin.tab;
  if (tab === "overview") return loadAdminOverview();
  if (tab === "orders") return loadAdminOrders();
  if (tab === "users") return loadAdminUsers();
  if (tab === "products") return loadAdminProducts();
  if (tab === "rentals") return loadAdminRentals();
  if (tab === "nfts") return loadAdminNfts();
  if (tab === "settings") return loadAdminSettings();
}

async function loadAdminOverview() {
  try {
    const data = await apiFetch("/api/admin/overview");
    state.admin.overview = data.overview;
    renderAdminOverview();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function renderAdminOverview() {
  const o = state.admin.overview;
  const grid = $("#admin-kpi-grid");
  const statusGrid = $("#admin-status-grid");
  if (!o || !grid || !statusGrid) return;

  const kpis = [
    ["Jami buyurtmalar", formatNum(o.total_orders)],
    ["Bugungi buyurtmalar", formatNum(o.today_orders)],
    ["Jami daromad", `${formatNum(o.total_revenue)} so‘m`],
    ["Bugungi daromad", `${formatNum(o.today_revenue)} so‘m`],
    ["Foydalanuvchilar", formatNum(o.users_count)],
    ["Mahsulotlar", `${o.products_active}/${o.products_total} faol`],
    ["Kutilayotgan ijara", formatNum(o.pending_rentals)],
    ["NFT katalog", formatNum(o.nfts_total)],
  ];
  grid.innerHTML = kpis
    .map(([label, value]) => `<div class="kpi-box"><span class="kpi-label">${label}</span><strong class="kpi-value">${value}</strong></div>`)
    .join("");

  const counts = o.status_counts || {};
  statusGrid.innerHTML = Object.keys(ORDER_STATUS_LABELS_USER)
    .map((s) => {
      const label = ORDER_STATUS_LABELS_USER[s];
      const n = counts[s] || 0;
      return `<div class="admin-status-chip ${n ? "has-count" : ""}"><span>${label}</span><strong>${n}</strong></div>`;
    })
    .join("");
}

const ORDER_STATUS_LABELS_USER = {
  pending: "Kutilmoqda",
  processing: "Jarayonda",
  review: "Tekshiruvda",
  completed: "Bajarildi",
  partial: "Qisman",
  rejected: "Rad etildi",
  api_failed: "Xato",
  cancelled: "Bekor",
};

async function loadAdminOrders() {
  const list = $("#admin-orders-list");
  if (!list) return;
  list.innerHTML = `<div class="empty-state">Yuklanmoqda...</div>`;
  try {
    const params = new URLSearchParams({ limit: "60" });
    if (state.admin.orderStatus) params.set("status", state.admin.orderStatus);
    const data = await apiFetch(`/api/admin/orders?${params.toString()}`);
    state.admin.orders = data.orders || [];
    renderAdminOrders();
  } catch (err) {
    showToast(err.message, "error");
    list.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
  }
}

function renderAdminOrders() {
  const list = $("#admin-orders-list");
  if (!list) return;
  if (state.admin.orders.length === 0) {
    list.innerHTML = `<div class="empty-state">Buyurtmalar topilmadi.</div>`;
    return;
  }
  list.innerHTML = state.admin.orders
    .map((o) => {
      const userLabel = o.username ? `@${escapeHtml(o.username)}` : `ID: ${o.user_id}`;
      const actions = (ADMIN_ORDER_ACTIONS[o.status] || [])
        .map(
          ([act, label, cls]) =>
            `<button type="button" class="btn ${cls} btn-sm" data-admin-order-action="${escapeHtml(o.order_uid)}:${act}">${label}</button>`
        )
        .join("");
      return `
        <article class="order-card">
          <div class="order-head">
            <span class="order-uid">${escapeHtml(o.order_uid)}</span>
            <span class="status-badge ${statusBadgeClass(o.status)}">${escapeHtml(o.status_label)}</span>
          </div>
          <div>
            <h3 class="product-title">${escapeHtml(o.item_title)}</h3>
            <div class="order-meta">
              <span>Foydalanuvchi: <strong>${userLabel}</strong></span>
              <span>Manzil: <strong>${escapeHtml(o.target)}</strong></span>
              <span>Summa: <strong>${formatNum(o.amount_uzs)} so‘m</strong></span>
              <span>Usul: ${escapeHtml(o.payment_method)}${o.has_receipt ? " + chek" : ""}</span>
              ${o.payment_tx ? `<span>TX: <code>${escapeHtml(String(o.payment_tx).slice(0, 16))}…</code></span>` : ""}
            </div>
          </div>
          ${actions ? `<div class="order-actions">${actions}</div>` : ""}
        </article>
      `;
    })
    .join("");
}

async function adminOrderAction(orderUid, action) {
  const labels = { approve: "tasdiqlash", reject: "rad etish", complete: "bajarilgan deb belgilash" };
  if (!window.confirm(`Buyurtmani ${labels[action] || action}ni tasdiqlaysizmi?`)) return;
  try {
    await apiFetch(`/api/admin/orders/${encodeURIComponent(orderUid)}/${action}`, { method: "POST" });
    haptic("success");
    showToast("Amal bajarildi.", "success");
    await Promise.all([loadAdminOrders(), loadAdminOverview()]);
  } catch (err) {
    haptic("error");
    showToast(err.message, "error");
  }
}

async function loadAdminUsers() {
  const list = $("#admin-users-list");
  if (!list) return;
  list.innerHTML = `<div class="empty-state">Yuklanmoqda...</div>`;
  try {
    const q = encodeURIComponent(state.admin.userQuery || "");
    const data = await apiFetch(`/api/admin/users?q=${q}`);
    state.admin.users = data.users || [];
    renderAdminUsers();
  } catch (err) {
    showToast(err.message, "error");
    list.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
  }
}

function renderAdminUsers() {
  const list = $("#admin-users-list");
  if (!list) return;
  if (state.admin.users.length === 0) {
    list.innerHTML = `<div class="empty-state">Foydalanuvchilar topilmadi.</div>`;
    return;
  }
  list.innerHTML = state.admin.users
    .map(
      (u) => `
      <article class="order-card">
        <div class="order-head">
          <span class="order-uid">ID: ${u.user_id}</span>
          <span class="status-badge is-ok">${formatNum(u.total_spent)} so‘m xarajat</span>
        </div>
        <div>
          <h3 class="product-title">${escapeHtml(u.full_name || "Foydalanuvchi")}</h3>
          <div class="order-meta">
            <span>${u.username ? "@" + escapeHtml(u.username) : "username yo‘q"}</span>
            <span>Balans: <strong>${formatNum(u.balance)} so‘m</strong></span>
            <span>Takliflar: <strong>${u.referrals_count}</strong></span>
          </div>
        </div>
      </article>
    `
    )
    .join("");
}

async function loadAdminProducts() {
  const list = $("#admin-products-list");
  if (!list) return;
  list.innerHTML = `<div class="empty-state">Yuklanmoqda...</div>`;
  try {
    const data = await apiFetch("/api/admin/products");
    state.admin.products = data.products || [];
    renderAdminProducts();
  } catch (err) {
    showToast(err.message, "error");
    list.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
  }
}

function renderAdminProducts() {
  const list = $("#admin-products-list");
  if (!list) return;
  if (state.admin.products.length === 0) {
    list.innerHTML = `<div class="empty-state">Mahsulotlar topilmadi.</div>`;
    return;
  }
  list.innerHTML = state.admin.products
    .map((p) => {
      const actions = [
        `<button type="button" class="btn btn-glass btn-sm" data-admin-price="${p.id}">Narx</button>`,
        `<button type="button" class="btn ${p.is_active ? "btn-danger" : "btn-primary"} btn-sm" data-admin-toggle="${p.id}">${p.is_active ? "O‘chirish" : "Yoqish"}</button>`,
      ].join("");
      return `
        <article class="order-card">
          <div class="order-head">
            <span class="order-uid">#${p.id} • ${escapeHtml(p.category)}</span>
            <span class="status-badge ${p.is_active ? "is-ok" : "is-bad"}">${p.is_active ? "Faol" : "O‘chirilgan"}</span>
          </div>
          <div>
            <h3 class="product-title">${escapeHtml(p.title)}</h3>
            <div class="order-meta">
              <span>Narx: <strong>${formatNum(p.price_uzs)} so‘m</strong></span>
              ${p.api_code ? `<span>API: <code>${escapeHtml(p.api_code)}</code></span>` : ""}
            </div>
          </div>
          <div class="order-actions">${actions}</div>
        </article>
      `;
    })
    .join("");
}

async function adminProductToggle(productId) {
  try {
    await apiFetch(`/api/admin/products/${productId}/toggle`, { method: "POST" });
    haptic("light");
    showToast("Mahsulot holati o‘zgartirildi.", "success");
    await Promise.all([loadAdminProducts(), loadCatalog()]);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function adminProductPrice(productId) {
  const raw = window.prompt("Yangi narx (so‘m):");
  if (raw === null) return;
  const price = Math.floor(Number(raw));
  if (!Number.isFinite(price) || price < 100) {
    showToast("Narx 100 so‘mdan kam bo‘lmasligi kerak.", "error");
    return;
  }
  try {
    await apiFetch(`/api/admin/products/${productId}/price`, {
      method: "POST",
      body: JSON.stringify({ price_uzs: price }),
    });
    haptic("success");
    showToast("Narx yangilandi.", "success");
    await Promise.all([loadAdminProducts(), loadCatalog()]);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function adminProductCreate() {
  const category = $("#admin-prod-cat")?.value;
  const title = $("#admin-prod-title")?.value.trim();
  const price = Math.floor(Number($("#admin-prod-price")?.value || 0));
  const apiCode = $("#admin-prod-apicode")?.value.trim() || null;
  if (!title || title.length < 3) {
    showToast("Mahsulot nomini kiriting (3+ belgi).", "error");
    return;
  }
  if (!Number.isFinite(price) || price < 100) {
    showToast("To‘g‘ri narx kiriting.", "error");
    return;
  }
  try {
    await apiFetch("/api/admin/products", {
      method: "POST",
      body: JSON.stringify({ category, title, price_uzs: price, api_code: apiCode }),
    });
    haptic("success");
    showToast("Mahsulot qo‘shildi.", "success");
    $("#admin-prod-title").value = "";
    $("#admin-prod-price").value = "";
    $("#admin-prod-apicode").value = "";
    await Promise.all([loadAdminProducts(), loadCatalog()]);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function loadAdminRentals() {
  const list = $("#admin-rentals-list");
  if (!list) return;
  list.innerHTML = `<div class="empty-state">Yuklanmoqda...</div>`;
  try {
    const data = await apiFetch("/api/admin/rentals");
    state.admin.rentals = data.rentals || [];
    renderAdminRentals();
  } catch (err) {
    showToast(err.message, "error");
    list.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
  }
}

const ADMIN_RENTAL_ACTIONS = {
  awaiting_review: [["approve", "To‘lovni tasdiqlash", "btn-primary"]],
  install_pending: [["activate", "Faollashtirish", "btn-primary"]],
  removal_pending: [["remove_done", "Olib tashlandi", "btn-primary"]],
};

function renderAdminRentals() {
  const list = $("#admin-rentals-list");
  if (!list) return;
  if (state.admin.rentals.length === 0) {
    list.innerHTML = `<div class="empty-state">Kutilayotgan ijara buyurtmalari yo‘q.</div>`;
    return;
  }
  list.innerHTML = state.admin.rentals
    .map((r) => {
      const actions = (ADMIN_RENTAL_ACTIONS[r.status] || [])
        .map(
          ([act, label, cls]) =>
            `<button type="button" class="btn ${cls} btn-sm" data-admin-rental-action="${r.id}:${act}">${label}</button>`
        )
        .join("");
      return `
      <article class="order-card">
        <div class="order-head">
          <span class="order-uid">${escapeHtml(r.rental_uid)}</span>
          <span class="status-badge ${statusBadgeClass(r.status)}">${escapeHtml(r.status_label)}</span>
        </div>
        <div>
          <h3 class="product-title">💠 ${escapeHtml(r.nft_title)} (${r.duration_days} kun)</h3>
          <div class="order-meta">
            <span>User ID: <strong>${r.user_id}</strong></span>
            <span>Summa: <strong>${escapeHtml(r.amount_ton)} TON</strong></span>
            ${r.has_tx ? "<span>TX yuborilgan</span>" : ""}
            ${r.has_account_link ? "<span>tc:// yuborilgan</span>" : ""}
          </div>
        </div>
        ${actions ? `<div class="order-actions">${actions}</div>` : ""}
      </article>
    `;
    })
    .join("");
}

async function adminRentalAction(rentalId, action) {
  const labels = {
    approve: "to‘lovni tasdiqlash",
    activate: "ijarani faollashtirish",
    remove_done: "NFT olib tashlandi",
  };
  if (!window.confirm(`Ijara uchun «${labels[action] || action}» amalini tasdiqlaysizmi?`)) return;
  try {
    await apiFetch(`/api/admin/rentals/${rentalId}/${action}`, { method: "POST" });
    haptic("success");
    showToast("Amal bajarildi.", "success");
    await Promise.all([loadAdminRentals(), loadAdminOverview()]);
  } catch (err) {
    haptic("error");
    showToast(err.message, "error");
  }
}

async function loadAdminNfts() {
  const list = $("#admin-nfts-list");
  if (!list) return;
  list.innerHTML = `<div class="empty-state">Yuklanmoqda...</div>`;
  try {
    const data = await apiFetch("/api/admin/nfts");
    state.admin.nfts = data.nfts || [];
    renderAdminNfts();
  } catch (err) {
    showToast(err.message, "error");
    list.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
  }
}

function renderAdminNfts() {
  const list = $("#admin-nfts-list");
  if (!list) return;
  if (state.admin.nfts.length === 0) {
    list.innerHTML = `<div class="empty-state">NFT inventar bo‘sh. Yuqoridagi forma orqali qo‘shing.</div>`;
    return;
  }
  list.innerHTML = state.admin.nfts
    .map((n) => {
      const badges = [
        n.is_active ? '<span class="status-badge is-ok">Faol</span>' : '<span class="status-badge is-bad">O‘chirilgan</span>',
        n.busy ? '<span class="status-badge is-warn">Band</span>' : "",
      ].join(" ");
      return `
        <article class="order-card">
          <div class="order-head">
            <span class="order-uid">#${n.id}</span>
            <span>${badges}</span>
          </div>
          <div>
            <h3 class="product-title">💠 ${escapeHtml(n.title)}</h3>
            <div class="order-meta">
              <span>Kunlik: <strong>${escapeHtml(n.daily_price_ton)} TON</strong> (≈ ${formatNum(n.daily_price_uzs)} so‘m)</span>
              <span>Manzil: <code>${escapeHtml(String(n.nft_address).slice(0, 14))}…</code></span>
            </div>
          </div>
          <div class="order-actions">
            <button type="button" class="btn btn-glass btn-sm" data-admin-nft-price="${n.id}">Narx</button>
            <button type="button" class="btn ${n.is_active ? "btn-danger" : "btn-primary"} btn-sm" data-admin-nft-toggle="${n.id}">${n.is_active ? "O‘chirish" : "Yoqish"}</button>
          </div>
        </article>
      `;
    })
    .join("");
}

async function adminNftCreate() {
  const title = $("#admin-nft-title")?.value.trim();
  const address = $("#admin-nft-address")?.value.trim();
  const price = $("#admin-nft-price")?.value.trim();
  if (!title || !address || !price) {
    showToast("Barcha maydonlarni to‘ldiring.", "error");
    return;
  }
  try {
    await apiFetch("/api/admin/nfts", {
      method: "POST",
      body: JSON.stringify({ title, nft_address: address, daily_price_ton: price }),
    });
    haptic("success");
    showToast("NFT inventarga qo‘shildi.", "success");
    $("#admin-nft-title").value = "";
    $("#admin-nft-address").value = "";
    $("#admin-nft-price").value = "";
    await Promise.all([loadAdminNfts(), loadCatalog()]);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function adminNftToggle(nftId) {
  try {
    await apiFetch(`/api/admin/nfts/${nftId}/toggle`, { method: "POST" });
    haptic("light");
    showToast("NFT holati o‘zgartirildi.", "success");
    await Promise.all([loadAdminNfts(), loadCatalog()]);
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function adminNftPrice(nftId) {
  const raw = window.prompt("Yangi kunlik ijara narxi (TON):");
  if (raw === null) return;
  if (!raw.trim()) return;
  try {
    await apiFetch(`/api/admin/nfts/${nftId}/price`, {
      method: "POST",
      body: JSON.stringify({ daily_price_ton: raw.trim() }),
    });
    haptic("success");
    showToast("Narx yangilandi.", "success");
    await Promise.all([loadAdminNfts(), loadCatalog()]);
  } catch (err) {
    showToast(err.message, "error");
  }
}

const ADMIN_SETTING_FIELDS = [
  "post_star_price_uzs", "min_post_stars", "stars_uzs_rate", "ton_uzs_rate",
  "price_markup_percent", "card_number", "card_holder", "ton_wallet",
  "rent_ton_wallet", "support_username", "ref_bonus_type", "ref_bonus_amount",
  "ref_enabled", "auto_price_enabled", "ton_auto_verify",
];

async function loadAdminSettings() {
  try {
    const data = await apiFetch("/api/admin/settings");
    state.admin.settings = data.settings || {};
    renderAdminSettings();
  } catch (err) {
    showToast(err.message, "error");
  }
}

function renderAdminSettings() {
  const s = state.admin.settings || {};
  ADMIN_SETTING_FIELDS.forEach((key) => {
    const el = document.getElementById(`set-${key}`);
    if (el) el.value = s[key] ?? "";
  });
}

async function adminSettingsSave() {
  const values = {};
  ADMIN_SETTING_FIELDS.forEach((key) => {
    const el = document.getElementById(`set-${key}`);
    if (el) values[key] = el.value;
  });
  try {
    await apiFetch("/api/admin/settings", {
      method: "POST",
      body: JSON.stringify({ values }),
    });
    haptic("success");
    showToast("Sozlamalar saqlandi.", "success");
    await refreshBootstrap();
  } catch (err) {
    haptic("error");
    showToast(err.message, "error");
  }
}

async function loadFragmentCatalog(reset = false) {
  const frag = state.fragment;
  if (frag.loading) return;
  frag.loading = true;
  if (reset) {
    frag.offset = 0;
    frag.items = [];
  }
  renderFragmentCatalog();

  try {
    const params = new URLSearchParams({
      category: frag.category,
      search: frag.search,
      sort: frag.sort,
      limit: "24",
      offset: String(frag.offset),
    });
    const data = await apiFetch(`/api/fragment?${params.toString()}`);
    frag.total = Number(data.total || 0);
    frag.items = reset ? data.items || [] : [...frag.items, ...(data.items || [])];
    frag.offset = frag.items.length;
    frag.loaded = true;
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    frag.loading = false;
    renderFragmentCatalog();
  }
}

/* ---------- Checkout Flow (<dialog>) ---------- */
function openCheckoutModal(draft) {
  state.checkoutDraft = draft;
  const dialog = $("#checkout-dialog");
  const body = $("#checkout-body");
  const payments = state.bootstrap?.payments || {};
  const user = state.bootstrap?.user || { balance: 0 };
  const rates = state.bootstrap?.rates || { stars_uzs_rate: 250, ton_uzs_rate: 35000 };

  const amountUzs = Number(draft.amount_uzs || 0);
  const canBalance = draft.order_type !== "topup" && Number(user.balance) >= amountUzs;
  const starsNeed = Math.max(1, Math.ceil(amountUzs / Math.max(1, Number(rates.stars_uzs_rate || 250))));
  const tonNeed = (amountUzs / Math.max(1, Number(rates.ton_uzs_rate || 35000))).toFixed(4);

  let selectedMethod = canBalance
    ? "balance"
    : payments.card_enabled
    ? "p2p_card"
    : payments.ton_enabled
    ? "ton"
    : "telegram_stars";

  const needsTarget = ["stars", "premium", "smm", "gift"].includes(draft.order_type);
  const targetPlaceholder =
    draft.order_type === "smm" ? "@kanal yoki https://t.me/..." : "@username";

  $("#checkout-title").textContent = draft.title || "Buyurtmani rasmiylashtirish";

  body.innerHTML = `
    <div class="invoice-box">
      <div class="order-head">
        <span>Xizmat:</span>
        <strong>${escapeHtml(draft.title)}</strong>
      </div>
      <div class="order-head">
        <span>To‘lov summasi:</span>
        <strong>${formatNum(amountUzs)} so‘m</strong>
      </div>
      ${draft.quantity && draft.quantity > 1 ? `<div class="order-head"><span>Miqdor:</span><strong>${formatNum(draft.quantity)} ta</strong></div>` : ""}
      ${draft.target ? `<div class="order-head"><span>Manzil:</span><strong>${escapeHtml(draft.target)}</strong></div>` : ""}
    </div>

    ${
      needsTarget
        ? `
      <div class="field-group">
        <div class="field-label-row">
          <label for="checkout-target" class="field-label">Qabul qiluvchi manzil</label>
          ${
            draft.order_type !== "smm"
              ? `<button type="button" class="filter-chip" id="btn-fill-self">👤 O‘zimga olish</button>`
              : ""
          }
        </div>
        <input id="checkout-target" class="text-input" type="text" placeholder="${targetPlaceholder}" value="${escapeHtml(draft.target || "")}" autofocus>
      </div>
    `
        : ""
    }

    <div class="field-group">
      <span class="field-label">To‘lov usulini tanlang</span>
      <div class="pay-method-grid" id="checkout-methods">
        ${
          draft.order_type !== "topup"
            ? `<button type="button" class="pay-method-card ${selectedMethod === "balance" ? "is-selected" : ""}" data-pay="balance" ${canBalance ? "" : "disabled"}>
                <strong>💰 Balans</strong>
                <span class="field-hint">${formatNum(user.balance)} so‘m ${canBalance ? "(Yetarli)" : "(Yetarli emas)"}</span>
              </button>`
            : ""
        }
        <button type="button" class="pay-method-card ${selectedMethod === "p2p_card" ? "is-selected" : ""}" data-pay="p2p_card">
          <strong>💳 Karta (P2P)</strong>
          <span class="field-hint">Chek yuklash orqali</span>
        </button>
        <button type="button" class="pay-method-card ${selectedMethod === "telegram_stars" ? "is-selected" : ""}" data-pay="telegram_stars">
          <strong>⭐ Telegram Stars</strong>
          <span class="field-hint">≈ ${formatNum(starsNeed)} Stars</span>
        </button>
        <button type="button" class="pay-method-card ${selectedMethod === "ton" ? "is-selected" : ""}" data-pay="ton" ${payments.ton_enabled ? "" : "disabled"}>
          <strong>💎 TON (Gram)</strong>
          <span class="field-hint">${payments.ton_enabled ? `≈ ${tonNeed} TON` : "Sozlanmagan"}</span>
        </button>
      </div>
      ${
        draft.order_type !== "topup" && !canBalance
          ? `<button type="button" class="btn btn-glass btn-sm" id="btn-checkout-topup">Hisob yetarli emas — ${formatNum(Math.max(1000, amountUzs - Number(user.balance)))} so‘m to‘ldirish</button>`
          : ""
      }
    </div>

    <button type="button" class="btn btn-primary btn-lg" id="btn-confirm-checkout">
      Davom etish
    </button>
  `;

  body.querySelector("#btn-fill-self")?.addEventListener("click", () => {
    const inp = body.querySelector("#checkout-target");
    if (inp) {
      inp.value = user.username ? `@${user.username}` : "self";
    }
    haptic("light");
  });

  body.querySelector("#btn-checkout-topup")?.addEventListener("click", () => {
    const deficit = Math.max(1000, amountUzs - Number(user.balance));
    openCheckoutModal({ order_type: "topup", title: "Hisobni to‘ldirish", amount_uzs: deficit });
  });

  body.querySelectorAll("[data-pay]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.disabled) return;
      selectedMethod = btn.dataset.pay;
      body.querySelectorAll("[data-pay]").forEach((b) => {
        b.classList.toggle("is-selected", b.dataset.pay === selectedMethod);
      });
      haptic("light");
    });
  });

  body.querySelector("#btn-confirm-checkout").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    const targetInput = body.querySelector("#checkout-target");
    if (needsTarget && !targetInput?.value.trim()) {
      showToast("Qabul qiluvchi manzilni kiriting.", "error");
      targetInput?.focus();
      return;
    }

    btn.disabled = true;
    btn.textContent = "Yaratilmoqda...";
    try {
      const payload = {
        order_type: draft.order_type,
        payment_method: selectedMethod,
        product_id: draft.product_id,
        target: targetInput ? targetInput.value.trim() : draft.target,
        link: draft.link,
        quantity: draft.quantity,
        amount_uzs: draft.amount_uzs,
      };
      const res = await apiFetch("/api/orders", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      await refreshBootstrap();

      if (selectedMethod === "balance") {
        haptic("success");
        showToast("To‘lov balansdan muvaffaqiyatli amalga oshirildi!", "success");
        await closeDialogAnimated(dialog);
        switchView("orders");
        return;
      }

      renderOrderPaymentStage(res.order, res.payment);
    } catch (err) {
      haptic("error");
      showToast(err.message, "error");
      btn.disabled = false;
      btn.textContent = "Davom etish";
    }
  });

  dialog.showModal();
}

function bindPaymentBack(body) {
  const btn = body.querySelector("#btn-payment-back");
  if (btn && state.checkoutDraft) {
    btn.addEventListener("click", () => {
      haptic("light");
      openCheckoutModal(state.checkoutDraft);
    });
  }
}

function renderOrderPaymentStage(order, payment) {
  const dialog = $("#checkout-dialog");
  const body = $("#checkout-body");
  const payments = state.bootstrap?.payments || {};
  const backHtml = state.checkoutDraft
    ? `<button type="button" class="btn btn-glass btn-sm" id="btn-payment-back">← To‘lov usulini o‘zgartirish</button>`
    : "";
  $("#checkout-title").textContent = `To‘lov • ${order.order_uid}`;

  if (payment.method === "telegram_stars") {
    body.innerHTML = `
      ${backHtml}
      <div class="invoice-box">
        <p>Buyurtma: <code>${escapeHtml(order.order_uid)}</code></p>
        <p>Stars miqdori: <strong>${formatNum(payment.stars_amount)} ⭐</strong></p>
      </div>
      <button type="button" class="btn btn-primary btn-lg" id="btn-open-stars-invoice">
        Telegram Stars bilan to‘lash
      </button>
    `;
    body.querySelector("#btn-open-stars-invoice").addEventListener("click", () => {
      if (tg?.openInvoice) {
        tg.openInvoice(payment.invoice_link, async (status) => {
          if (status === "paid") {
            haptic("success");
            showToast("Stars to‘lovi qabul qilindi!", "success");
            await closeDialogAnimated(dialog);
            await refreshBootstrap();
            switchView("orders");
          } else if (status === "failed") {
            showToast("To‘lov amalga oshmadi.", "error");
          }
        });
      } else {
        window.open(payment.invoice_link, "_blank", "noopener");
      }
    });
    bindPaymentBack(body);
    return;
  }

  if (payment.method === "ton") {
    body.innerHTML = `
      ${backHtml}
      <div class="invoice-box">
        <p>Buyurtma: <code>${escapeHtml(order.order_uid)}</code></p>
        <p>Summa: <strong>${escapeHtml(payment.amount_ton)} TON</strong> (${formatNum(order.amount_uzs)} so‘m)</p>
        <div class="copy-row">
          <code>${escapeHtml(payment.wallet)}</code>
          <button type="button" class="btn btn-glass btn-sm" id="btn-copy-wallet">Nusxalash</button>
        </div>
        <div class="copy-row">
          <code>Izoh: ${escapeHtml(payment.comment)}</code>
          <button type="button" class="btn btn-glass btn-sm" id="btn-copy-comment">Nusxalash</button>
        </div>
      </div>
      <button type="button" class="btn btn-primary btn-lg" id="btn-open-ton-wallet">TON Hamyonda to‘lash</button>
      <button type="button" class="btn btn-glass" id="btn-verify-order-ton">To‘lovni avto-tekshirish</button>
    `;
    body.querySelector("#btn-copy-wallet").addEventListener("click", () => copyText(payment.wallet, "TON hamyon nusxalandi"));
    body.querySelector("#btn-copy-comment").addEventListener("click", () => copyText(payment.comment, "Izoh kodi nusxalandi"));
    body.querySelector("#btn-open-ton-wallet").addEventListener("click", () => {
      if (tg?.openLink) tg.openLink(payment.ton_url);
      else window.open(payment.ton_url, "_blank", "noopener");
    });
    body.querySelector("#btn-verify-order-ton").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "Tekshirilmoqda...";
      try {
        const res = await apiFetch(`/api/orders/${encodeURIComponent(order.order_uid)}/verify-ton`, { method: "POST" });
        if (res.verified) {
          haptic("success");
          showToast("TON to‘lovi tasdiqlandi!", "success");
          await closeDialogAnimated(dialog);
          await refreshBootstrap();
          switchView("orders");
          return;
        }
      } catch (err) {
        showToast(err.message, "error");
      }
      btn.disabled = false;
      btn.textContent = "To‘lovni avto-tekshirish";
    });
    bindPaymentBack(body);
    return;
  }

  // Default P2P Card + Receipt upload
  const cardNum = payment.card_number || payments.card_number || "8600 0000 0000 0000";
  const cardHolder = payment.card_holder || payments.card_holder || "Admin";
  body.innerHTML = `
    ${backHtml}
    <div class="invoice-box">
      <p>Buyurtma: <code>${escapeHtml(order.order_uid)}</code></p>
      <p>Summa: <strong>${formatNum(order.amount_uzs)} so‘m</strong></p>
      <p>Karta egasi: <strong>${escapeHtml(cardHolder)}</strong></p>
      <div class="copy-row">
        <code>${escapeHtml(cardNum)}</code>
        <button type="button" class="btn btn-glass btn-sm" id="btn-copy-card">Nusxalash</button>
      </div>
    </div>

    ${
      order.has_receipt
        ? `<div class="invoice-box"><p>✅ Chek yuborilgan. Moderator tasdiqlashini kuting.</p></div>`
        : `
      <div class="upload-dropzone">
        <label for="receipt-file-input" class="field-label">To‘lov chekini yuklang (Rasm yoki PDF)</label>
        <input id="receipt-file-input" type="file" accept="image/jpeg,image/png,image/webp,application/pdf">
        <span class="field-hint" id="receipt-file-name"></span>
        <button type="button" class="btn btn-primary" id="btn-upload-receipt">Chekni yuborish</button>
      </div>
    `
    }
  `;

  body.querySelector("#receipt-file-input")?.addEventListener("change", (e) => {
    const file = e.target.files?.[0];
    const nameEl = body.querySelector("#receipt-file-name");
    if (nameEl) {
      nameEl.textContent = file
        ? `${file.name} • ${(file.size / 1024).toFixed(0)} KB`
        : "";
    }
  });
  bindPaymentBack(body);

  body.querySelector("#btn-copy-card")?.addEventListener("click", () => {
    copyText(cardNum.replace(/\s+/g, ""), "Karta raqami nusxalandi");
  });

  body.querySelector("#btn-upload-receipt")?.addEventListener("click", async (e) => {
    const fileInput = body.querySelector("#receipt-file-input");
    const file = fileInput?.files?.[0];
    if (!file) {
      showToast("Avval chek faylini tanlang.", "error");
      return;
    }
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Yuklanmoqda...";
    try {
      const form = new FormData();
      form.append("receipt", file);
      await apiFetch(`/api/orders/${encodeURIComponent(order.order_uid)}/receipt`, {
        method: "POST",
        body: form,
      });
      haptic("success");
      showToast("Chek qabul qilindi va moderatorlarga yuborildi!", "success");
      await closeDialogAnimated(dialog);
      await refreshBootstrap();
      switchView("orders");
    } catch (err) {
      haptic("error");
      showToast(err.message, "error");
      btn.disabled = false;
      btn.textContent = "Chekni yuborish";
    }
  });
}

/* ---------- NFT Rent Modal Flow ---------- */
function openRentCreateModal(nft) {
  const dialog = $("#rent-dialog");
  const body = $("#rent-dialog-body");
  $("#rent-dialog-title").textContent = `Ijara • ${nft.title}`;

  let days = 7;
  const renderStep = () => {
    const totalTon = ((Number(nft.daily_price_nano) * days) / 1e9).toFixed(4).replace(/\.?0+$/, "");
    const totalUzs = formatNum(Number(nft.daily_price_uzs) * days);
    const totalEl = body.querySelector("#rent-total-label");
    if (totalEl) totalEl.textContent = `${totalTon} TON (≈ ${totalUzs} so‘m)`;
  };

  body.innerHTML = `
    <div class="invoice-box">
      <p>NFT: <strong>${escapeHtml(nft.title)}</strong></p>
      <p>Kunlik narx: <strong>${escapeHtml(nft.daily_price_ton)} TON</strong></p>
    </div>
    <div class="field-group">
      <label for="rent-days-input" class="field-label">Ijara muddati (1–365 kun)</label>
      <div class="qty-stepper">
        <button type="button" class="stepper-btn" id="rent-days-minus">−</button>
        <input id="rent-days-input" class="qty-input" type="number" min="1" max="365" value="7">
        <button type="button" class="stepper-btn" id="rent-days-plus">+</button>
      </div>
      <div class="preset-chips">
        <button type="button" class="preset-chip" data-rdays="1">1 kun</button>
        <button type="button" class="preset-chip is-selected" data-rdays="7">7 kun</button>
        <button type="button" class="preset-chip" data-rdays="30">30 kun</button>
      </div>
    </div>
    <div class="invoice-box">
      <span>Jami to‘lov:</span>
      <strong id="rent-total-label"></strong>
    </div>
    <button type="button" class="btn btn-primary btn-lg" id="btn-create-rental">Buyurtma yaratish</button>
  `;
  renderStep();

  const daysInput = body.querySelector("#rent-days-input");
  const setDays = (val) => {
    days = Math.min(365, Math.max(1, Number(val) || 1));
    daysInput.value = String(days);
    body.querySelectorAll("[data-rdays]").forEach((b) => {
      b.classList.toggle("is-selected", Number(b.dataset.rdays) === days);
    });
    renderStep();
  };

  body.querySelector("#rent-days-minus").addEventListener("click", () => setDays(days - 1));
  body.querySelector("#rent-days-plus").addEventListener("click", () => setDays(days + 1));
  daysInput.addEventListener("input", () => setDays(daysInput.value));
  body.querySelectorAll("[data-rdays]").forEach((b) => {
    b.addEventListener("click", () => setDays(b.dataset.rdays));
  });

  body.querySelector("#btn-create-rental").addEventListener("click", async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true;
    btn.textContent = "Yaratilmoqda...";
    try {
      const res = await apiFetch("/api/rentals", {
        method: "POST",
        body: JSON.stringify({ nft_id: nft.id, duration_days: days }),
      });
      await refreshBootstrap();
      await loadCatalog();
      openRentManageModal(res.rental);
    } catch (err) {
      showToast(err.message, "error");
      btn.disabled = false;
      btn.textContent = "Buyurtma yaratish";
    }
  });

  dialog.showModal();
}

function openRentManageModal(rental) {
  const dialog = $("#rent-dialog");
  const body = $("#rent-dialog-body");
  $("#rent-dialog-title").textContent = `Ijara • ${rental.rental_uid}`;

  if (rental.status === "awaiting_payment") {
    body.innerHTML = `
      <div class="invoice-box">
        <p>NFT: <strong>${escapeHtml(rental.nft_title)}</strong> (${rental.duration_days} kun)</p>
        <p>Summa: <strong>${escapeHtml(rental.amount_ton)} TON</strong></p>
        <div class="copy-row">
          <code>${escapeHtml(rental.wallet_address)}</code>
          <button type="button" class="btn btn-glass btn-sm" id="btn-rent-copy-wallet">Nusxalash</button>
        </div>
        <div class="copy-row">
          <code>Izoh: ${escapeHtml(rental.rental_uid)}</code>
          <button type="button" class="btn btn-glass btn-sm" id="btn-rent-copy-uid">Nusxalash</button>
        </div>
      </div>
      <button type="button" class="btn btn-primary" id="btn-rent-ton-pay">TON Hamyonda to‘lash</button>
      <button type="button" class="btn btn-glass" id="btn-rent-ton-verify">TON tarmog‘ida avto-tekshirish</button>
      <div class="field-group">
        <label for="rent-tx-input" class="field-label">Yoki TX hash / tonviewer havolasi</label>
        <input id="rent-tx-input" class="text-input" type="text" placeholder="Hash yoki https://tonviewer.com/transaction/...">
        <button type="button" class="btn btn-glass" id="btn-rent-submit-tx">TX yuborish</button>
      </div>
      <button type="button" class="btn btn-danger btn-sm" id="btn-rent-cancel">Ijarani bekor qilish</button>
    `;

    body.querySelector("#btn-rent-copy-wallet").addEventListener("click", () => copyText(rental.wallet_address, "Hamyon nusxalandi"));
    body.querySelector("#btn-rent-copy-uid").addEventListener("click", () => copyText(rental.rental_uid, "Kod nusxalandi"));
    body.querySelector("#btn-rent-ton-pay").addEventListener("click", () => {
      if (tg?.openLink) tg.openLink(rental.ton_url);
      else window.open(rental.ton_url, "_blank", "noopener");
    });
    body.querySelector("#btn-rent-ton-verify").addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        const res = await apiFetch(`/api/rentals/${rental.id}/verify-ton`, { method: "POST" });
        if (res.verified) {
          haptic("success");
          showToast("TON to‘lovi topildi! Admin tekshiruviga yuborildi.", "success");
          await refreshBootstrap();
          await closeDialogAnimated(dialog);
          return;
        }
      } catch (err) {
        showToast(err.message, "error");
      }
      btn.disabled = false;
    });
    body.querySelector("#btn-rent-submit-tx").addEventListener("click", async () => {
      const tx = body.querySelector("#rent-tx-input").value.trim();
      if (!tx) return showToast("TX hashini kiriting.", "error");
      try {
        await apiFetch(`/api/rentals/${rental.id}/submit-tx`, {
          method: "POST",
          body: JSON.stringify({ payment_tx: tx }),
        });
        haptic("success");
        showToast("Tranzaksiya admin tekshiruviga yuborildi!", "success");
        await refreshBootstrap();
        await closeDialogAnimated(dialog);
      } catch (err) {
        showToast(err.message, "error");
      }
    });
    body.querySelector("#btn-rent-cancel").addEventListener("click", async () => {
      try {
        await apiFetch(`/api/rentals/${rental.id}/cancel`, { method: "POST" });
        showToast("Ijara bekor qilindi.", "success");
        await refreshBootstrap();
        await loadCatalog();
        await closeDialogAnimated(dialog);
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  } else if (rental.status === "awaiting_account_link") {
    body.innerHTML = `
      <div class="invoice-box">
        <p>To‘lov tasdiqlandi! Endi Fragment uchun <code>tc://</code> bilan boshlanadigan account havolangizni yuboring.</p>
        <p class="field-hint">Hech qachon parol, SMS-kod yoki seed phrase yubormang.</p>
      </div>
      <div class="field-group">
        <label for="rent-tc-input" class="field-label">tc:// havola</label>
        <input id="rent-tc-input" class="text-input" type="text" placeholder="tc://...">
      </div>
      <button type="button" class="btn btn-primary btn-lg" id="btn-rent-submit-tc">Havolani yuborish</button>
    `;
    body.querySelector("#btn-rent-submit-tc").addEventListener("click", async () => {
      const link = body.querySelector("#rent-tc-input").value.trim();
      try {
        await apiFetch(`/api/rentals/${rental.id}/account-link`, {
          method: "POST",
          body: JSON.stringify({ account_link: link }),
        });
        haptic("success");
        showToast("Havola adminlarga yuborildi!", "success");
        await refreshBootstrap();
        await closeDialogAnimated(dialog);
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  } else {
    body.innerHTML = `
      <div class="invoice-box">
        <p>Holat: <strong>${escapeHtml(rental.status_label)}</strong></p>
        <p>NFT: <strong>${escapeHtml(rental.nft_title)}</strong></p>
      </div>
    `;
  }

  if (!dialog.open) dialog.showModal();
}

/* ---------- Event Listeners & Initialization ---------- */
function bindEvents() {
  // Bottom Nav
  $$(".nav-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      haptic("light");
      switchView(tab.dataset.view);
    });
  });

  // Category Pills
  $$(".cat-pill").forEach((pill) => {
    pill.addEventListener("click", () => {
      haptic("light");
      state.activeCat = pill.dataset.cat;
      $$(".cat-pill").forEach((p) => p.classList.toggle("is-active", p === pill));
      renderCatalog();
    });
  });

  // Hero CTAs
  $("#btn-quick-topup").addEventListener("click", () => {
    haptic("light");
    const amount = Number($("#topup-amount-input")?.value || 25000);
    openCheckoutModal({ order_type: "topup", title: "Hisobni to‘ldirish", amount_uzs: amount });
  });
  $("#btn-hero-topup").addEventListener("click", () => $("#btn-quick-topup").click());
  $("#btn-hero-post-stars").addEventListener("click", () => {
    state.activeCat = "stars";
    $$(".cat-pill").forEach((p) => p.classList.toggle("is-active", p.dataset.cat === "stars"));
    renderCatalog();
    $("#post-link-input")?.focus();
  });

  // Post Stars Calculator
  const postLink = $("#post-link-input");
  const clearPostBtn = $("#btn-clear-post-link");
  postLink.addEventListener("input", () => {
    clearPostBtn.hidden = !postLink.value;
  });
  clearPostBtn.addEventListener("click", () => {
    postLink.value = "";
    clearPostBtn.hidden = true;
    postLink.focus();
  });

  const qtyInput = $("#post-qty-input");
  const setPostQty = (val) => {
    const min = Number(state.bootstrap?.rates?.min_post_stars || 1);
    const next = Math.min(1_000_000, Math.max(min, Math.floor(Number(val) || min)));
    qtyInput.value = String(next);
    updatePostStarsCalculation();
  };
  $("#btn-qty-minus").addEventListener("click", () => setPostQty(Number(qtyInput.value) - 10));
  $("#btn-qty-plus").addEventListener("click", () => setPostQty(Number(qtyInput.value) + 10));
  qtyInput.addEventListener("input", updatePostStarsCalculation);
  $$("#post-presets .preset-chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      haptic("light");
      setPostQty(chip.dataset.qty);
    });
  });

  $("#btn-order-post-stars").addEventListener("click", () => {
    const link = postLink.value.trim();
    const qty = Math.floor(Number(qtyInput.value) || 0);
    const unitPrice = Number(state.bootstrap?.rates?.post_star_price_uzs || 250);
    const minStars = Number(state.bootstrap?.rates?.min_post_stars || 1);
    if (!/^https?:\/\/(?:t\.me|telegram\.me)\/[A-Za-z0-9_]{4,}\/\d+(?:\?.*)?$/.test(link)) {
      showToast("To‘g‘ri Telegram post havolasini kiriting (https://t.me/kanal/123).", "error");
      postLink.focus();
      return;
    }
    if (qty < minStars || qty > 1_000_000) {
      showToast(`Miqdor ${minStars} dan 1 000 000 gacha bo‘lsin.`, "error");
      return;
    }
    openCheckoutModal({
      order_type: "post_stars",
      title: `${formatNum(qty)} ta Post Stars`,
      link,
      target: link,
      quantity: qty,
      amount_uzs: qty * unitPrice,
    });
  });

  // Search catalog
  $("#catalog-search").addEventListener("input", (e) => {
    state.catalogSearch = e.target.value;
    renderCatalog();
  });

  // Product Grid click delegation
  $("#products-grid").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-buy-product]");
    if (!btn) return;
    const pid = Number(btn.dataset.buyProduct);
    const product = (state.catalog?.products || []).find((p) => p.id === pid);
    if (!product) return;
    haptic("light");
    openCheckoutModal({
      order_type: product.category,
      product_id: product.id,
      title: product.title,
      amount_uzs: product.price_uzs,
    });
  });

  // Rent sub-tabs & actions
  $$("[data-rent-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.rentTab = btn.dataset.rentTab;
      $$("[data-rent-tab]").forEach((b) => {
        const active = b === btn;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-selected", String(active));
      });
      $("#rent-bot-pane").hidden = state.rentTab !== "bot";
      $("#rent-fragment-pane").hidden = state.rentTab !== "fragment";
      if (state.rentTab === "fragment" && !state.fragment.loaded) {
        loadFragmentCatalog(true);
      }
    });
  });

  $("#rent-nfts-grid").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-rent-nft]");
    if (!btn) return;
    const nid = Number(btn.dataset.rentNft);
    const nft = (state.catalog?.rent_nfts || []).find((n) => n.id === nid);
    if (!nft) return;
    haptic("light");
    openRentCreateModal(nft);
  });

  document.addEventListener("click", (e) => {
    const rentFlowBtn = e.target.closest("[data-open-rental-flow]");
    if (rentFlowBtn) {
      const rid = Number(rentFlowBtn.dataset.openRentalFlow);
      const rental =
        state.bootstrap?.pending_rental?.id === rid
          ? state.bootstrap.pending_rental
          : state.rentals.find((r) => r.id === rid);
      if (rental) openRentManageModal(rental);
      return;
    }

    const closeTarget = e.target.closest("[data-close-dialog]");
    if (closeTarget) {
      closeDialogAnimated(document.getElementById(closeTarget.dataset.closeDialog));
    }
  });

  // Fragment filters
  $$("[data-frag-cat]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.fragment.category = btn.dataset.fragCat;
      $$("[data-frag-cat]").forEach((b) => b.classList.toggle("is-active", b === btn));
      loadFragmentCatalog(true);
    });
  });
  $("#frag-search").addEventListener("input", (e) => {
    clearTimeout(state.fragTimer);
    state.fragTimer = setTimeout(() => {
      state.fragment.search = e.target.value;
      loadFragmentCatalog(true);
    }, 320);
  });
  $("#frag-sort").addEventListener("change", (e) => {
    state.fragment.sort = e.target.value;
    loadFragmentCatalog(true);
  });
  $("#btn-frag-more").addEventListener("click", () => loadFragmentCatalog(false));

  // Orders filter & actions
  $$("[data-order-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.orderFilter = btn.dataset.orderFilter;
      $$("[data-order-filter]").forEach((b) => b.classList.toggle("is-active", b === btn));
      renderOrders();
    });
  });
  $("#btn-refresh-orders").addEventListener("click", () => {
    haptic("light");
    loadOrders();
  });
  $("#orders-list").addEventListener("click", async (e) => {
    const resumeBtn = e.target.closest("[data-resume-order]");
    if (resumeBtn) {
      const uid = resumeBtn.dataset.resumeOrder;
      const order = state.orders.find((o) => o.order_uid === uid);
      if (!order) return;
      state.checkoutDraft = null;
      const payments = state.bootstrap?.payments || {};
      if (order.payment_method === "telegram_stars") {
        try {
          const inv = await apiFetch(`/api/orders/${encodeURIComponent(uid)}/stars-invoice`, { method: "POST" });
          $("#checkout-dialog").showModal();
          renderOrderPaymentStage(order, inv.payment);
          return;
        } catch (err) {
          showToast(err.message, "error");
        }
      }
      $("#checkout-dialog").showModal();
      renderOrderPaymentStage(order, {
        method: order.payment_method === "ton" ? "ton" : "p2p_card",
        wallet: order.ton_wallet,
        amount_ton: order.ton_amount,
        comment: order.order_uid,
        ton_url: order.ton_url,
        card_number: payments.card_number,
        card_holder: payments.card_holder,
      });
      return;
    }

    const cancelBtn = e.target.closest("[data-cancel-order]");
    if (cancelBtn) {
      const uid = cancelBtn.dataset.cancelOrder;
      try {
        await apiFetch(`/api/orders/${encodeURIComponent(uid)}/cancel`, { method: "POST" });
        haptic("success");
        showToast("Buyurtma bekor qilindi.", "success");
        await refreshBootstrap();
        await loadOrders();
      } catch (err) {
        showToast(err.message, "error");
      }
    }
  });

  // Cabinet Topup & Referral
  $$("[data-topup]").forEach((chip) => {
    chip.addEventListener("click", () => {
      $("#topup-amount-input").value = chip.dataset.topup;
      $$("[data-topup]").forEach((c) => c.classList.toggle("is-selected", c === chip));
    });
  });
  $("#btn-submit-topup").addEventListener("click", () => {
    const amount = Math.floor(Number($("#topup-amount-input").value) || 0);
    if (amount < 1000 || amount > 1_000_000_000) {
      showToast("Summa 1 000 dan 1 000 000 000 so‘mgacha bo‘lsin.", "error");
      return;
    }
    openCheckoutModal({
      order_type: "topup",
      title: "Hisobni to‘ldirish",
      amount_uzs: amount,
    });
  });
  $("#btn-copy-ref").addEventListener("click", () => {
    const link = state.bootstrap?.referral?.link;
    if (link) copyText(link, "Referal havola nusxalandi");
  });
  $("#btn-share-ref").addEventListener("click", () => {
    const link = state.bootstrap?.referral?.link;
    if (!link) return;
    const text = encodeURIComponent("Telegram Stars, Gift va Premium xizmatlarini arzon narxda oling!");
    const shareUrl = `https://t.me/share/url?url=${encodeURIComponent(link)}&text=${text}`;
    if (tg?.openTelegramLink) tg.openTelegramLink(shareUrl);
    else window.open(shareUrl, "_blank", "noopener");
  });

  // Admin panel
  $$("[data-admin-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      haptic("light");
      switchAdminTab(btn.dataset.adminTab);
    });
  });
  $("#btn-refresh-admin")?.addEventListener("click", () => {
    haptic("light");
    loadAdminTab();
  });
  $$("[data-admin-status]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.admin.orderStatus = btn.dataset.adminStatus;
      $$("[data-admin-status]").forEach((b) => b.classList.toggle("is-active", b === btn));
      loadAdminOrders();
    });
  });
  let adminUserTimer;
  $("#admin-user-search")?.addEventListener("input", (e) => {
    clearTimeout(adminUserTimer);
    adminUserTimer = setTimeout(() => {
      state.admin.userQuery = e.target.value.trim();
      loadAdminUsers();
    }, 320);
  });
  $("#btn-admin-add-product")?.addEventListener("click", adminProductCreate);
  $("#btn-admin-add-nft")?.addEventListener("click", adminNftCreate);
  $("#btn-admin-save-settings")?.addEventListener("click", adminSettingsSave);

  document.addEventListener("click", async (e) => {
    const actionBtn = e.target.closest("[data-admin-order-action]");
    if (actionBtn) {
      const [uid, action] = actionBtn.dataset.adminOrderAction.split(":");
      adminOrderAction(uid, action);
      return;
    }
    const rentalBtn = e.target.closest("[data-admin-rental-action]");
    if (rentalBtn) {
      const [rid, action] = rentalBtn.dataset.adminRentalAction.split(":");
      adminRentalAction(Number(rid), action);
      return;
    }
    const toggleBtn = e.target.closest("[data-admin-toggle]");
    if (toggleBtn) {
      adminProductToggle(Number(toggleBtn.dataset.adminToggle));
      return;
    }
    const priceBtn = e.target.closest("[data-admin-price]");
    if (priceBtn) {
      adminProductPrice(Number(priceBtn.dataset.adminPrice));
      return;
    }
    const nftToggleBtn = e.target.closest("[data-admin-nft-toggle]");
    if (nftToggleBtn) {
      adminNftToggle(Number(nftToggleBtn.dataset.adminNftToggle));
      return;
    }
    const nftPriceBtn = e.target.closest("[data-admin-nft-price]");
    if (nftPriceBtn) {
      adminNftPrice(Number(nftPriceBtn.dataset.adminNftPrice));
    }
  });

  // Theme Studio Modal
  $("#btn-open-theme").addEventListener("click", () => {
    haptic("light");
    syncThemeModalButtons();
    $("#theme-dialog").showModal();
  });
  $$("[data-season-pick]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.seasonOverride = btn.dataset.seasonPick;
      localStorage.setItem(STORAGE_KEYS.seasonOverride, state.seasonOverride);
      haptic("light");
      applyThemeAndClock();
    });
  });
  $$("[data-scheme-pick]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.schemeOverride = btn.dataset.schemePick;
      localStorage.setItem(STORAGE_KEYS.schemeOverride, state.schemeOverride);
      haptic("light");
      applyThemeAndClock();
    });
  });
  $("#toggle-fx").addEventListener("change", (e) => {
    state.fxEnabled = e.target.checked;
    localStorage.setItem(STORAGE_KEYS.fxEnabled, state.fxEnabled ? "1" : "0");
    applyThemeAndClock();
  });
}

async function init() {
  if (tg) {
    try {
      tg.ready();
      tg.expand();
      tg.onEvent?.("themeChanged", applyThemeAndClock);
      tg.BackButton?.onClick(() => {
        const openDialog = $("dialog[open]");
        if (openDialog) {
          closeDialogAnimated(openDialog);
        } else {
          switchView("shop");
        }
      });
    } catch {
      // Ignore outside Telegram
    }
  }

  setupDialogLightDismiss();
  bindEvents();
  applyThemeAndClock();

  try {
    await Promise.all([refreshBootstrap(), loadCatalog()]);
  } catch (err) {
    showToast(err.message || "Ma’lumotlarni yuklashda xatolik", "error");
    const grid = $("#products-grid");
    if (grid) {
      grid.innerHTML = `<div class="empty-state">${escapeHtml(err.message || "Telegram Mini App orqali oching.")}</div>`;
    }
  }

  if (state.clockTimer) clearInterval(state.clockTimer);
  state.clockTimer = setInterval(() => {
    updateUzbekistanClock(state.bootstrap?.theme);
  }, 30_000);
}

init();
