(() => {
  const tg = window.Telegram?.WebApp;
  if (tg) { tg.ready(); tg.expand(); }
  const hashParams = new URLSearchParams((window.location.hash || "").replace(/^#/, ""));
  const queryParams = new URLSearchParams(window.location.search || "");
  const initData = tg?.initData || hashParams.get("tgWebAppData") || "";
  const apiBase = (queryParams.get("api") || window.FSTARS_API_BASE || "").replace(/\/+$/, "");

  const state = {
    me: null,
    products: [],
    settings: { post_star_price_uzs: 250, min_post_stars: 1 },
    category: "all",
    checkoutPm: "balance",
    topupPm: "stars",
    fragCat: "all",
    fragCol: "all",
    fragItems: [],
    fragCols: [],
    fragCounts: {},
    activeTonUid: null,
    activeRentId: null,
    activeRentNftId: null,
  };

  const $ = (id) => document.getElementById(id);
  const money = (v) => `${Number(v || 0).toLocaleString("uz-UZ")} so'm`;
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const statusText = { pending: "Kutilmoqda", processing: "Jarayonda", completed: "Bajarildi", rejected: "Rad etildi", cancelled: "Bekor qilindi", review: "Tekshiruvda", partial: "Qisman bajarildi", api_failed: "Xatolik" };
  const iconFor = (c) => ({ gift: "🎁", premium: "💎", stars: "⭐", smm: "📈" }[c] || "🛍️");

  const api = async (path, options = {}) => {
    const res = await fetch(`${apiBase}${path}`, {
      ...options,
      headers: { "Content-Type": "application/json", "X-Telegram-Init-Data": initData, ...(options.headers || {}) },
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok || body.ok === false) {
      if (res.status === 404 && !apiBase) throw new Error("Backend API ulanmagan (404). WebApp’ni Python server URL orqali oching.");
      throw new Error(`${res.status}: ${body.error || "So'rov bajarilmadi"}`);
    }
    return body;
  };

  const toast = (msg) => {
    $("toast").textContent = msg;
    $("toast").classList.add("show");
    setTimeout(() => $("toast").classList.remove("show"), 3200);
  };

  function renderMe() {
    const u = state.me;
    if (!u) return;
    $("greeting").textContent = `Salom, ${(u.full_name || "do'st").split(" ")[0]}!`;
    $("balance").textContent = money(u.balance);
  }

  function updatePostStarsPreview() {
    const rate = Number(state.settings.post_star_price_uzs || 250);
    const qty = Math.max(1, Number($("psQty").value || 0));
    $("postStarRate").textContent = `${rate.toLocaleString("uz-UZ")} so'm / ⭐`;
    $("psTotal").textContent = money(qty * rate);
  }

  function renderCategories() {
    const cats = ["all", ...new Set(state.products.map((i) => i.category))];
    const names = { all: "Barchasi", gift: "🎁 Giftlar", premium: "💎 Premium", stars: "🌟 Stars", smm: "📈 SMM" };
    $("categoryTabs").innerHTML = cats.map((c) => `<button class="chip ${state.category === c ? "active" : ""}" data-category="${esc(c)}">${names[c] || esc(c)}</button>`).join("");
    $("categoryTabs").querySelectorAll("[data-category]").forEach((b) => (b.onclick = () => { state.category = b.dataset.category; renderCategories(); renderCatalog(); }));
  }

  function renderCatalog() {
    const list = state.category === "all" ? state.products : state.products.filter((i) => i.category === state.category);
    $("catalog").innerHTML = list.length
      ? list.map((p) => `<article class="product"><div><div class="product-icon">${iconFor(p.category)}</div><h3>${esc(p.title)}</h3><p class="price">${money(p.price_uzs)}</p></div><button data-product="${p.id}">Tanlash</button></article>`).join("")
      : `<div class="order"><p class="muted">Hozircha mahsulotlar yo'q.</p></div>`;
    $("catalog").querySelectorAll("[data-product]").forEach((b) => (b.onclick = () => openCheckout(state.products.find((i) => i.id === Number(b.dataset.product)))));
  }

  function renderOrders(orders, target = $("orders"), admin = false) {
    target.innerHTML = orders.length
      ? orders.map((o) => `
        <article class="order">
          <div class="order-head">
            <div><h3 class="order-title">${esc(o.order_uid)}</h3><p class="order-meta">${esc(o.order_type)} · ${esc(o.target)}${admin && o.full_name ? ` · ${esc(o.full_name)}` : ""}</p></div>
            <strong class="order-amount">${money(o.amount_uzs)}</strong>
          </div>
          <span class="status ${esc(o.status)}">${statusText[o.status] || esc(o.status)}</span>
          ${admin ? `<div class="admin-order-actions"><button data-status="processing" data-order="${esc(o.order_uid)}">Jarayonga</button><button data-status="completed" data-order="${esc(o.order_uid)}">Bajarildi</button><button class="reject" data-status="rejected" data-order="${esc(o.order_uid)}">Rad etish</button></div>`
            : o.status === "pending" ? `<div class="admin-order-actions">${o.payment_method === "ton" ? `<button data-vton="${esc(o.order_uid)}">🔄 TON tekshirish</button>` : ""}<button class="reject" data-cancel="${esc(o.order_uid)}">Bekor qilish</button></div>` : ""}
        </article>`).join("")
      : `<div class="order"><p class="muted">Buyurtmalar topilmadi.</p></div>`;

    target.querySelectorAll("[data-cancel]").forEach((b) => (b.onclick = async () => { try { await api(`/api/orders/${encodeURIComponent(b.dataset.cancel)}/cancel`, { method: "POST" }); toast("Buyurtma bekor qilindi"); loadOrders(); } catch (e) { toast(e.message); } }));
    target.querySelectorAll("[data-vton]").forEach((b) => (b.onclick = async () => { try { await api(`/api/orders/${encodeURIComponent(b.dataset.vton)}/verify-ton`, { method: "POST" }); toast("✅ TON to‘lov tasdiqlandi!"); refreshProfile(); loadOrders(); } catch (e) { toast(e.message); } }));
    target.querySelectorAll("[data-status]").forEach((b) => (b.onclick = async () => { try { await api(`/api/admin/orders/${encodeURIComponent(b.dataset.order)}/status`, { method: "POST", body: JSON.stringify({ status: b.dataset.status }) }); toast("Status yangilandi"); loadAdmin(); } catch (e) { toast(e.message); } }));
  }

  function handleOrderResponse(res) {
    if (res.paid) {
      toast("✅ To‘lov muvaffaqiyatli bajarildi!");
      refreshProfile();
      showView("orders");
      return;
    }
    if (res.invoice_link && tg?.openInvoice) {
      tg.openInvoice(res.invoice_link, (status) => {
        if (status === "paid") {
          toast("✅ Telegram Stars to‘lovi muvaffaqiyatli!");
          refreshProfile();
          showView("orders");
        } else {
          toast(`To‘lov holati: ${status}`);
        }
      });
      return;
    }
    if (res.ton) {
      state.activeTonUid = res.order.order_uid;
      $("tonOrderUid").textContent = res.order.order_uid;
      $("tonAmount").textContent = `${res.ton.amount_ton} TON`;
      $("tonComment").textContent = res.ton.comment;
      $("tonWallet").textContent = res.ton.wallet;
      $("tonPayLink").href = res.ton.url;
      $("tonDialog").showModal();
      return;
    }
    const p = res.payment || {};
    const msg = `Buyurtma: ${res.order.order_uid}\nKarta: ${p.card_number || "Admin"}\nChekni bot chatiga yuboring.`;
    if (tg?.showPopup) tg.showPopup({ title: "Buyurtma tayyor", message: msg, buttons: [{ type: "ok" }] });
    else toast(msg);
    showView("orders");
  }

  async function refreshProfile() {
    try {
      state.me = (await api("/api/me")).user;
      renderMe();
    } catch (e) { toast(`Profil: ${e.message}`); }
  }

  async function loadOrders() { try { renderOrders((await api("/api/orders")).orders); } catch (e) { toast(e.message); } }
  async function loadCatalog() {
    try {
      const data = await api("/api/catalog");
      state.products = data.products || [];
      if (data.settings) state.settings = data.settings;
      updatePostStarsPreview();
      renderCategories();
      renderCatalog();
    } catch (e) { toast(e.message); }
  }

  function renderFragCategories() {
    const c = state.fragCounts || {};
    const cats = [["all", `🌐 Barchasi (${c.all || 0})`], ["gifts", `🎁 Giftlar (${c.gifts || 0})`], ["usernames", `👤 Usernamelar (${c.usernames || 0})`], ["numbers", `📱 +888 (${c.numbers || 0})`], ["rent", `💠 Ijara (${c.rent || 0})`]];
    $("fragCategories").innerHTML = cats.map(([k, lbl]) => `<button class="chip ${state.fragCat === k ? "active" : ""}" data-fcat="${k}">${lbl}</button>`).join("");
    $("fragCategories").querySelectorAll("[data-fcat]").forEach((b) => (b.onclick = () => { state.fragCat = b.dataset.fcat; state.fragCol = "all"; loadFragment(); }));
  }

  function renderFragCollections() {
    const box = $("fragCollections");
    if (state.fragCat !== "gifts" || !state.fragCols.length) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    box.innerHTML = `<button class="chip ${state.fragCol === "all" ? "active" : ""}" data-fcol="all">Barcha kolleksiyalar</button>` +
      state.fragCols.slice(0, 40).map((col) => `<button class="chip ${state.fragCol === col.slug ? "active" : ""}" data-fcol="${esc(col.slug)}">${esc(col.name)}</button>`).join("");
    box.querySelectorAll("[data-fcol]").forEach((b) => (b.onclick = () => { state.fragCol = b.dataset.fcol; loadFragment(); }));
  }

  function renderFragment() {
    renderFragCategories();
    renderFragCollections();
    $("fragCatalog").innerHTML = state.fragItems.length
      ? state.fragItems.map((item) => `<article class="product"><div>${item.image_url ? `<img src="${esc(item.image_url)}" alt="${esc(item.title)}" style="width:100%;aspect-ratio:1/1;object-fit:cover;border-radius:10px;margin-bottom:8px"/>` : `<div class="product-icon">${item.category === "numbers" ? "📱" : item.category === "usernames" ? "👤" : "💠"}</div>`}<h3>${esc(item.title)}</h3><p class="muted">${esc(item.subtitle)}</p><p class="price">${esc(item.price_label)}</p></div>${item.category === "rent" ? `<button data-rent="${esc(item.id)}">Ijaraga olish</button>` : `<a class="small-button" style="display:block;text-align:center;text-decoration:none" href="${esc(item.url)}" target="_blank" rel="noopener">Fragment’da ochish</a>`}</article>`).join("")
      : `<div class="order"><p class="muted">Fragment NFTlar topilmadi.</p></div>`;
    $("fragCatalog").querySelectorAll("[data-rent]").forEach((b) => (b.onclick = () => { if (tg) tg.sendData(JSON.stringify({ action: "rent", id: b.dataset.rent })); }));
  }

  function openRentDialog(item) {
    if (!item || !item.id.startsWith("rent:")) return;
    state.activeRentNftId = Number(item.id.split(":")[1]);
    state.activeRentId = null;
    $("rentTitle").textContent = item.title;
    $("rentPaymentBox").classList.add("hidden");
    $("rentTx").value = "";
    $("rentDialog").showModal();
  }

  async function createRental() {
    try {
      const data = await api("/api/rentals", { method: "POST", body: JSON.stringify({ nft_id: state.activeRentNftId, days: Number($("rentDays").value || 1) }) });
      state.activeRentId = data.rental.id;
      $("rentPaymentText").textContent = `${data.payment.amount_ton} TON — comment: ${data.payment.comment}`;
      $("rentPayLink").href = data.payment.url;
      $("rentPaymentBox").classList.remove("hidden");
      toast("Ijara buyurtmasi yaratildi. To‘lovni amalga oshiring.");
    } catch (e) { toast(e.message); }
  }

  async function submitRentalPayment() {
    if (!state.activeRentId) return toast("Avval ijara buyurtmasini yarating");
    try {
      await api(`/api/rentals/${state.activeRentId}/payment`, { method: "POST", body: JSON.stringify({ tx: $("rentTx").value.trim() }) });
      $("rentDialog").close();
      toast("To‘lov admin tekshiruviga yuborildi");
    } catch (e) { toast(e.message); }
  }

  async function loadFragment() {
    try {
      const q = encodeURIComponent($("fragSearch").value || "");
      const sort = encodeURIComponent($("fragSort").value || "default");
      const data = await api(`/api/fragment/nfts?category=${encodeURIComponent(state.fragCat)}&collection=${encodeURIComponent(state.fragCol)}&q=${q}&sort=${sort}&limit=40`);
      state.fragItems = data.items || [];
      state.fragCols = data.collections || [];
      state.fragCounts = data.counts || {};
      renderFragment();
    } catch (e) { toast(e.message); }
  }

  async function loadAdmin() {
    try {
      const [ov, ord] = await Promise.all([api("/api/admin/overview"), api(`/api/admin/orders?status=${encodeURIComponent($("statusFilter").value)}`)]);
      const s = ov.stats;
      $("adminStats").innerHTML = `<div class="stat"><span class="muted">Foydalanuvchilar</span><strong>${ov.users}</strong></div><div class="stat"><span class="muted">Bugungi buyurtma</span><strong>${s.today_orders}</strong></div><div class="stat"><span class="muted">Bugungi tushum</span><strong>${money(s.today_revenue)}</strong></div><div class="stat"><span class="muted">Jami tushum</span><strong>${money(s.total_revenue)}</strong></div>`;
      renderOrders(ord.orders, $("adminOrders"), true);
    } catch (e) { toast(e.message); }
  }

  function showView(view) {
    document.querySelectorAll(".view").forEach((i) => i.classList.add("hidden"));
    $(`${view}View`).classList.remove("hidden");
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.view === view));
    if (view === "fragment" && !state.fragItems.length) loadFragment();
    if (view === "orders") loadOrders();
    if (view === "admin") loadAdmin();
  }

  function openCheckout(p) {
    if (!p) return;
    $("checkoutTitle").textContent = p.title;
    $("checkoutPrice").textContent = money(p.price_uzs);
    $("targetLabel").textContent = p.category === "smm" ? "Kanal / Post havolasi (@kanal yoki https://t.me/...)" : "Qabul qiluvchi (@username yoki ID)";
    $("target").value = "";
    $("checkoutForm").dataset.mode = "product";
    $("checkoutForm").dataset.productId = p.id;
    $("checkoutDialog").showModal();
  }

  $("psPresets").querySelectorAll("[data-ps]").forEach((b) => (b.onclick = () => {
    $("psPresets").querySelectorAll("[data-ps]").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    $("psQty").value = b.dataset.ps;
    updatePostStarsPreview();
  }));
  $("psQty").oninput = updatePostStarsPreview;
  $("psSubmitBtn").onclick = async () => {
    const link = $("psLink").value.trim();
    const qty = Number($("psQty").value || 0);
    if (!link.startsWith("http")) return toast("Post havolasini kiriting (https://t.me/...)");
    try {
      const res = await api("/api/orders", { method: "POST", body: JSON.stringify({ order_type: "post_stars", target: link, quantity: qty, payment_method: "balance" }) });
      handleOrderResponse(res);
    } catch (e) { toast(e.message); }
  };

  document.querySelectorAll("[data-topup]").forEach((b) => (b.onclick = () => {
    document.querySelectorAll("[data-topup]").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    $("topupAmount").value = b.dataset.topup;
  }));
  $("topupMethods").querySelectorAll("[data-pm]").forEach((b) => (b.onclick = () => {
    $("topupMethods").querySelectorAll("[data-pm]").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    state.topupPm = b.dataset.pm;
  }));
  $("topupSubmitBtn").onclick = async () => {
    try {
      const res = await api("/api/orders", { method: "POST", body: JSON.stringify({ order_type: "topup", amount_uzs: Number($("topupAmount").value || 0), payment_method: state.topupPm }) });
      handleOrderResponse(res);
    } catch (e) { toast(e.message); }
  };

  $("checkoutMethods").querySelectorAll("[data-pm]").forEach((b) => (b.onclick = () => {
    $("checkoutMethods").querySelectorAll("[data-pm]").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    state.checkoutPm = b.dataset.pm;
  }));
  $("checkoutForm").onsubmit = async (e) => {
    e.preventDefault();
    const btn = $("checkoutButton");
    btn.disabled = true;
    try {
      const res = await api("/api/orders", { method: "POST", body: JSON.stringify({ product_id: Number($("checkoutForm").dataset.productId), target: $("target").value, payment_method: state.checkoutPm }) });
      $("checkoutDialog").close();
      handleOrderResponse(res);
    } catch (err) { toast(err.message); } finally { btn.disabled = false; }
  };

  $("closeTonDialog").onclick = () => $("tonDialog").close();
  $("closeRentDialog").onclick = () => $("rentDialog").close();
  $("rentCreateBtn").onclick = createRental;
  $("rentSubmitTxBtn").onclick = submitRentalPayment;
  document.addEventListener("click", (event) => {
    const button = event.target.closest?.("[data-rent]");
    if (!button) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    openRentDialog(state.fragItems.find((item) => item.id === button.dataset.rent));
  }, true);
  $("tonVerifyBtn").onclick = async () => {
    if (!state.activeTonUid) return;
    try {
      await api(`/api/orders/${encodeURIComponent(state.activeTonUid)}/verify-ton`, { method: "POST" });
      $("tonDialog").close();
      toast("✅ TON to‘lov tasdiqlandi!");
      refreshProfile();
      showView("orders");
    } catch (e) { toast(e.message); }
  };

  document.querySelectorAll("[data-view]").forEach((b) => (b.onclick = () => showView(b.dataset.view)));
  $("refreshCatalog").onclick = loadCatalog;
  $("refreshFragment").onclick = loadFragment;
  $("fragSort").onchange = loadFragment;
  $("fragSearch").oninput = () => { clearTimeout(window._fragT); window._fragT = setTimeout(loadFragment, 250); };
  $("refreshOrders").onclick = loadOrders;
  $("refreshAdmin").onclick = loadAdmin;
  $("loadAdminOrders").onclick = loadAdmin;

  (async () => {
    await refreshProfile();
    await loadCatalog();
    $("loading").classList.add("hidden");
  })();
})();
