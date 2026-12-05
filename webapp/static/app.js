(() => {
  const tg = window.Telegram?.WebApp;
  if (tg) { tg.ready(); tg.expand(); }
  const hashParams = new URLSearchParams((window.location.hash || "").replace(/^#/, ""));
  const queryParams = new URLSearchParams(window.location.search || "");
  const initData = tg?.initData || hashParams.get("tgWebAppData") || "";
  const apiBase = (queryParams.get("api") || window.FSTARS_API_BASE || "").replace(/\/+$/, "");
  const state = { me: null, products: [], category: "all", fragCat: "all", fragCol: "all", fragItems: [], fragCols: [], fragCounts: {} };
  const $ = (id) => document.getElementById(id);
  const money = (value) => `${Number(value || 0).toLocaleString("uz-UZ")} so'm`;
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[ch]));
  const statusText = { pending: "Kutilmoqda", processing: "Jarayonda", completed: "Bajarildi", rejected: "Rad etildi", cancelled: "Bekor qilindi", review: "Tekshiruvda", partial: "Qisman bajarildi", api_failed: "Xatolik" };
  const api = async (path, options = {}) => {
    const response = await fetch(`${apiBase}${path}`, { ...options, headers: { "Content-Type": "application/json", "X-Telegram-Init-Data": initData, ...(options.headers || {}) } });
    const body = await response.json().catch(() => ({}));
    if (!response.ok || body.ok === false) {
      if (response.status === 404 && !apiBase) throw new Error("Backend API ulanmagan (404). WebApp’ni Python server URL orqali oching.");
      throw new Error(`${response.status}: ${body.error || "So'rov bajarilmadi"}`);
    }
    return body;
  };
  const toast = (message) => { $("toast").textContent = message; $("toast").classList.add("show"); setTimeout(() => $("toast").classList.remove("show"), 3000); };
  const iconFor = (category) => ({ gift: "🎁", premium: "💎", stars: "⭐" }[category] || "🛍️");

  function renderMe() {
    const user = state.me;
    if (!user) return;
    $("greeting").textContent = `Salom, ${(user.full_name || "do'st").split(" ")[0]}!`;
    $("balance").textContent = money(user.balance);
  }

  function renderCategories() {
    const categories = ["all", ...new Set(state.products.map((item) => item.category))];
    $("categoryTabs").innerHTML = categories.map((category) => `<button class="chip ${state.category === category ? "active" : ""}" data-category="${esc(category)}">${category === "all" ? "Barchasi" : esc(category)}</button>`).join("");
    $("categoryTabs").querySelectorAll("[data-category]").forEach((button) => button.onclick = () => { state.category = button.dataset.category; renderCategories(); renderCatalog(); });
  }

  function renderCatalog() {
    const products = state.category === "all" ? state.products : state.products.filter((item) => item.category === state.category);
    $("catalog").innerHTML = products.length ? products.map((product) => `<article class="product"><div><div class="product-icon">${iconFor(product.category)}</div><h3>${esc(product.title)}</h3><p class="price">${money(product.price_uzs)}</p></div><button data-product="${product.id}">Tanlash</button></article>`).join("") : `<div class="order"><p class="muted">Hozircha mahsulotlar yo'q.</p></div>`;
    $("catalog").querySelectorAll("[data-product]").forEach((button) => button.onclick = () => openCheckout(state.products.find((item) => item.id === Number(button.dataset.product))));
  }

  function renderOrders(orders, target = $("orders"), admin = false) {
    target.innerHTML = orders.length ? orders.map((order) => `<article class="order"><div class="order-head"><div><h3 class="order-title">${esc(order.order_uid)}</h3><p class="order-meta">${esc(order.order_type)} · ${esc(order.target)}${admin && order.full_name ? ` · ${esc(order.full_name)}` : ""}</p></div><strong class="order-amount">${money(order.amount_uzs)}</strong></div><span class="status ${esc(order.status)}">${statusText[order.status] || esc(order.status)}</span>${admin ? `<div class="admin-order-actions"><button data-status="processing" data-order="${esc(order.order_uid)}">Jarayonga</button><button data-status="completed" data-order="${esc(order.order_uid)}">Bajarildi</button><button class="reject" data-status="rejected" data-order="${esc(order.order_uid)}">Rad etish</button></div>` : order.status === "pending" ? `<div class="admin-order-actions"><button class="reject" data-cancel="${esc(order.order_uid)}">Bekor qilish</button></div>` : ""}</article>`).join("") : `<div class="order"><p class="muted">Buyurtmalar topilmadi.</p></div>`;
    target.querySelectorAll("[data-cancel]").forEach((button) => button.onclick = async () => { try { await api(`/api/orders/${encodeURIComponent(button.dataset.cancel)}/cancel`, { method: "POST" }); toast("Buyurtma bekor qilindi"); loadOrders(); } catch (error) { toast(error.message); } });
    target.querySelectorAll("[data-status]").forEach((button) => button.onclick = async () => { try { await api(`/api/admin/orders/${encodeURIComponent(button.dataset.order)}/status`, { method: "POST", body: JSON.stringify({ status: button.dataset.status }) }); toast("Status yangilandi"); loadAdmin(); } catch (error) { toast(error.message); } });
  }

  async function loadOrders() { try { renderOrders((await api("/api/orders")).orders); } catch (error) { toast(error.message); } }
  async function loadCatalog() { try { state.products = (await api("/api/catalog")).products; renderCategories(); renderCatalog(); } catch (error) { toast(error.message); } }
  function renderFragCategories() {
    const c = state.fragCounts || {};
    const cats = [
      ["all", `🌐 Barchasi (${c.all || 0})`],
      ["gifts", `🎁 Giftlar (${c.gifts || 0})`],
      ["usernames", `👤 Usernamelar (${c.usernames || 0})`],
      ["numbers", `📱 +888 (${c.numbers || 0})`],
      ["rent", `💠 Ijara (${c.rent || 0})`],
    ];
    $("fragCategories").innerHTML = cats.map(([k, lbl]) => `<button class="chip ${state.fragCat === k ? "active" : ""}" data-fcat="${k}">${lbl}</button>`).join("");
    $("fragCategories").querySelectorAll("[data-fcat]").forEach((b) => b.onclick = () => { state.fragCat = b.dataset.fcat; state.fragCol = "all"; renderFragCategories(); loadFragment(); });
  }
  function renderFragCollections() {
    const box = $("fragCollections");
    if (state.fragCat !== "gifts" || !state.fragCols.length) { box.classList.add("hidden"); return; }
    box.classList.remove("hidden");
    box.innerHTML = `<button class="chip ${state.fragCol === "all" ? "active" : ""}" data-fcol="all">Barcha kolleksiyalar</button>` +
      state.fragCols.slice(0, 40).map((col) => `<button class="chip ${state.fragCol === col.slug ? "active" : ""}" data-fcol="${esc(col.slug)}">${esc(col.name)}</button>`).join("");
    box.querySelectorAll("[data-fcol]").forEach((b) => b.onclick = () => { state.fragCol = b.dataset.fcol; loadFragment(); });
  }
  function renderFragment() {
    renderFragCategories();
    renderFragCollections();
    $("fragCatalog").innerHTML = state.fragItems.length ? state.fragItems.map((item) => `<article class="product"><div>${item.image_url ? `<img src="${esc(item.image_url)}" alt="${esc(item.title)}" style="width:100%;aspect-ratio:1/1;object-fit:cover;border-radius:10px;margin-bottom:8px"/>` : `<div class="product-icon">${item.category === "numbers" ? "📱" : item.category === "usernames" ? "👤" : "💠"}</div>`}<h3>${esc(item.title)}</h3><p class="muted" style="font-size:12px">${esc(item.subtitle)}</p><p class="price">${esc(item.price_label)}</p></div>${item.category === "rent" ? `<button data-rent="${esc(item.id)}">Ijaraga olish</button>` : `<a class="small-button" style="display:block;text-align:center;text-decoration:none;margin-top:8px" href="${esc(item.url)}" target="_blank" rel="noopener">Fragment’da ochish</a>`}</article>`).join("") : `<div class="order"><p class="muted">Fragment NFTlar topilmadi.</p></div>`;
    $("fragCatalog").querySelectorAll("[data-rent]").forEach((b) => b.onclick = () => { if (tg) tg.sendData(JSON.stringify({ action: "rent", id: b.dataset.rent })); });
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
    } catch (error) { toast(error.message); }
  }
  async function loadAdmin() { try { const [overview, orderData, productData, settingData] = await Promise.all([api("/api/admin/overview"), api(`/api/admin/orders?status=${encodeURIComponent($("statusFilter").value)}`), api("/api/admin/products"), api("/api/admin/settings")]); const s = overview.stats; $("adminStats").innerHTML = `<div class="stat"><span class="muted">Foydalanuvchilar</span><strong>${overview.users}</strong></div><div class="stat"><span class="muted">Bugungi buyurtma</span><strong>${s.today_orders}</strong></div><div class="stat"><span class="muted">Bugungi tushum</span><strong>${money(s.today_revenue)}</strong></div><div class="stat"><span class="muted">Jami tushum</span><strong>${money(s.total_revenue)}</strong></div>`; renderOrders(orderData.orders, $("adminOrders"), true); $("adminProducts").innerHTML = (productData.products || []).map(p => `<div class="admin-mini-row"><span>${esc(p.title)}<small>${esc(p.category)}</small></span><button data-toggle-product="${p.id}">Faol</button></div>`).join("") || `<span class="muted">Mahsulotlar yo'q</span>`; $("adminProducts").querySelectorAll("[data-toggle-product]").forEach(b => b.onclick = async () => { await api(`/api/admin/products/${b.dataset.toggleProduct}/toggle`, {method:"POST"}); toast("Katalog yangilandi"); loadAdmin(); loadCatalog(); }); const editable = ["card_number", "card_holder", "ton_wallet", "ton_uzs_rate", "stars_uzs_rate"]; $("adminSettings").innerHTML = editable.map(k => `<label class="setting-row"><span>${esc(k)}</span><input data-setting="${k}" value="${esc(settingData.settings?.[k] || "")}" /></label>`).join("") + `<button class="primary-button" id="saveSettings">Saqlash</button>`; $("saveSettings").onclick = async () => { for (const input of $("adminSettings").querySelectorAll("[data-setting]")) await api("/api/admin/settings", {method:"POST", body:JSON.stringify({key:input.dataset.setting, value:input.value})}); toast("Sozlamalar saqlandi"); }; } catch (error) { toast(error.message); } }

  function showView(view) { document.querySelectorAll(".view").forEach((item) => item.classList.add("hidden")); $(`${view}View`).classList.remove("hidden"); document.querySelectorAll(".tab").forEach((tab) => tab.classList.toggle("active", tab.dataset.view === view)); if (view === "fragment" && !state.fragItems.length) loadFragment(); if (view === "orders") loadOrders(); if (view === "admin") loadAdmin(); }
  function openCheckout(product) { if (!product) return; $("checkoutTitle").textContent = product.title; $("checkoutPrice").textContent = money(product.price_uzs); $("target").value = ""; $("checkoutForm").dataset.productId = product.id; $("checkoutDialog").showModal(); }

  $("paymentMethod").onchange = () => { const method = $("paymentMethod").value; $("paymentHint").textContent = method === "telegram_stars" ? "Telegram chatida Stars invoice ochiladi." : method === "ton" ? "TON wallet va memo buyurtma yaratilgach ko'rsatiladi." : "To'lovdan keyin chekni botga yuboring."; };
  $("checkoutForm").onsubmit = async (event) => { event.preventDefault(); const button = $("checkoutButton"); button.disabled = true; try { const result = await api("/api/orders", { method: "POST", body: JSON.stringify({ product_id: Number($("checkoutForm").dataset.productId), target: $("target").value, payment_method: $("paymentMethod").value }) }); $("checkoutDialog").close(); const payment = result.payment || {}; let message = payment.method === "telegram_stars" ? `Stars invoice yuborildi. Miqdor: ${payment.stars} ⭐` : payment.method === "ton" ? `TON to'lovi uchun:\nWallet: ${payment.wallet || "Admin walleti sozlanmagan"}\nMiqdor: ${payment.amount_ton} TON\nMemo: ${payment.memo}` : `Buyurtma yaratildi: ${result.order.order_uid}\nKarta: ${payment.card_number || "Admin bilan bog'laning"}\nTo'lovdan keyin chekni bot chatiga yuboring.`; if (payment.method === "ton") { const check = await api(`/api/orders/${encodeURIComponent(result.order.order_uid)}/ton-verify`, {method:"POST"}); message += check.status === "processing" ? "\n✅ TON topildi, buyurtma jarayonda." : "\n⏳ To'lov hali ko'rinmadi. Buyurtmalar bo'limidan qayta tekshiring."; } if (tg?.showPopup) tg.showPopup({ title: "To'lov tayyor", message, buttons: [{ type: "ok" }] }); else toast(message); showView("orders"); } catch (error) { toast(error.message); } finally { button.disabled = false; } };
  document.querySelectorAll("[data-view]").forEach((button) => button.onclick = () => showView(button.dataset.view));
  $("refreshCatalog").onclick = loadCatalog; $("refreshFragment").onclick = loadFragment; $("fragSort").onclick = null; $("fragSort").onchange = loadFragment; $("fragSearch").oninput = () => { clearTimeout(window._fragTimer); window._fragTimer = setTimeout(loadFragment, 250); }; $("refreshOrders").onclick = loadOrders; $("refreshAdmin").onclick = loadAdmin; $("loadAdminOrders").onclick = loadAdmin;
  $("loading").classList.remove("hidden");
  (async () => { try { state.me = (await api("/api/me")).user; renderMe(); if (state.me?.is_admin) { $("adminTab").classList.remove("hidden"); if (queryParams.get("view") === "admin") showView("admin"); } } catch (error) { toast(`Profil: ${error.message}`); } await loadCatalog(); $("loading").classList.add("hidden"); })();
})();
