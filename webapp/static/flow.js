/* Pure view logic, shared by the Mini App and the offline regression tests. */
(() => {
  "use strict";
  const norm = value => String(value ?? "").trim().normalize("NFKC")
    .toLowerCase().replace(/[’‘'\u0060#]/g, "").replace(/\s+/g, " ");
  function amount(value) {
    if (!["number", "string"].includes(typeof value)) return null;
    const n = Number(String(value).replace(/[\s,]/g, ""));
    return Number.isSafeInteger(n) && n > 0 ? n : null;
  }

  function availability(item) {
    const flag = item.available ?? item.is_available ?? item.for_rent;
    const status = norm(item.status);
    if (flag === false || item.is_rented === true || ["rented","unavailable","sold","inactive","expired","cancelled"].includes(status)) return "unavailable";
    if (flag === true || ["active","available","listed","for_rent"].includes(status)) return "available";
    return "unknown";
  }

  function includes(item, filters, term = "") {
    const price = amount(item.price_per_day_uzs);
    if (filters.min && (!price || price < filters.min)) return false;
    if (filters.max && (!price || price > filters.max)) return false;
    if (filters.days && !(filters.days >= amount(item.min_days) && amount(item.min_days)
        && filters.days <= amount(item.max_days))) return false;
    if (filters.status && filters.status !== availability(item)) return false;
    if (filters.collection && filters.collection !== item.collection_address) return false;
    if (filters.model && filters.model !== item.model) return false;
    if (filters.backdrop && filters.backdrop !== item.backdrop) return false;
    const haystack = norm([item.nft_name, item.collection_name, item.number, item.model].join(" "));
    return norm(term).split(" ").every(token => haystack.includes(token));
  }

  function query(text, collections, address) {
    const term = norm(text);
    const collection = term && collections.find(c => c.address && norm(c.name) === term);
    if (collection && (!address || address === collection.address)) return { address: collection.address, term: "" };
    return { address, term: String(text).trim().replace(/^#(?=\d+$)/, "") };
  }

  function quote(raw, days, address) {
    const total = amount(raw?.cost_uzs ?? raw?.rent_uzs);
    if (!total || (raw.days != null && Number(raw.days) !== days)
        || (raw.nft_address && raw.nft_address !== address)
        || (raw.rent_uzs != null && amount(raw.rent_uzs) !== total)) return null;
    return { total, days, daily: amount(raw.daily_uzs), address };
  }

  function purchaseState(result) {
    const states = [result?.status, result?.order?.status].filter(Boolean).map(norm);
    if (states.some(s => ["failed","rejected","error","cancelled","canceled","api_failed","refunded"].includes(s))) return "failed";
    const done = ["active","success","completed","done","delivered","rented","extended"];
    return states.length && states.every(s => done.includes(s)) ? "completed" : "pending";
  }

  function listingPage(oldItems, items) {
    const seen = new Set(oldItems.map(x => x.nft_address));
    return items.filter(x => {
      if (!x || typeof x.nft_address !== "string" || !x.nft_address.trim() || seen.has(x.nft_address)) return false;
      seen.add(x.nft_address);
      return true;
    });
  }

  function preference(userId, name, next) {
    const key = "fstars.flow.v1:" + userId + ":" + name;
    if (!userId) return null;
    try {
      if (next === undefined) return JSON.parse(localStorage.getItem(key));
      localStorage.setItem(key, JSON.stringify(next));
      return true;
    } catch { return null; }
  }
  function ended(item, now = Date.now()) {
    if (["expired","ended","returned","terminated","finished"].includes(norm(item.rental_status || item.status))) return true;
    const until = item.end_date || item.ends_at || item.expires_at;
    // Ignore ambiguous dates and local date strings. Payment success alone is not an expiry.
    if (typeof until === "number" && until > 0) return (until < 1e12 ? until * 1000 : until) <= now;
    return typeof until === "string" && /T.*(?:Z|[+-]\d\d:\d\d)$/i.test(until) && Date.parse(until) <= now;
  }

  function rentalState(item, now = Date.now()) {
    const status = norm(item.rental_status || item.status);
    if (["cancelled","canceled","refunded","failed","rejected","error","pending","queued","processing","review"].includes(status))
      return status === "canceled" ? "cancelled" : status;
    if (["expired","ended","returned","terminated","finished","completed"].includes(norm(item.rental_status))
        || ended(item, now)) return "ended";
    // /rent/my is the provider's active feed. A payment receipt alone never enters here.
    return "active";
  }

  function history(data, user, now = Date.now()) {
    const rows = {active:[], ended:[], orders:[]};
    if (!user?.user_id) return rows;
    const customer = "tg_" + user.user_id;
    const own = row => {
      const id = row.params?.customer_id || row.customer_id;
      return id ? id === customer : !user.is_admin;
    };
    const orders = (data.orders || []).filter(o => o && own(o) && ["nft_rent","apilarim_rent"].includes(o.type));
    const ids = new Set();
    const byId = new Map(orders.filter(o=>o.order_id).map(o=>[String(o.order_id), o]));
    for (const r of data.rentals || []) {
      if (!r || !own(r)) continue;
      const id = String(r.order_id || "");
      if (id && ids.has(id)) continue;
      if (id) ids.add(id);
      const order = byId.get(id);
      const status = rentalState(r, now);
      const group = status === "active" || status === "ended" ? status : "orders";
      rows[group].push({
        id, name: r.nft_name || order?.params?.nft_name || r.nft_address || id,
        days: amount(r.days || r.rent_days || order?.params?.days),
        cost: amount(order?.customer_sale_price_uzs || r.customer_sale_price_uzs || r.paid_uzs),
        date: r.end_date || r.ends_at || r.expires_at, status, rental: true,
      });
    }
    for (const o of [...orders, ...(data.local_orders || []).filter(o=>o && ["nft_rent","apilarim_rent","rent_extend"].includes(o.order_type))]) {
      const id = String(o.order_id || o.external_order_id || o.order_uid || "");
      if (id && ids.has(id)) continue;
      if (id) ids.add(id);
      const p = o.params || {};
      const past = ended({...o, ...p}, now);
      rows[past ? "ended" : "orders"].push({
        id, name: p.nft_name || o.item_title || p.nft_address || id,
        days: amount(p.days || o.days),
        cost: amount(o.customer_sale_price_uzs || o.amount_uzs || o.cost_uzs),
        date: p.end_date || o.end_date || o.created_at,
        status: past ? "ended" : norm(o.status), orderStatus: norm(o.status),
      });
    }
    return rows;
  }

  function changes(previous, current) {
    const old = new Map(previous || []);
    const changed = [];
    for (const [id, value] of current) {
      if (old.has(id) && old.get(id) !== value) changed.push([id, value]);
      old.delete(id);
      old.set(id, value);
    }
    return { changed, snapshot: Array.from(old).slice(-200) };
  }

  const lib = { amount, availability, includes, query, quote, purchaseState, listingPage, preference, ended, rentalState, history, changes };
  if (typeof module !== "undefined" && module.exports) module.exports = lib;
  else window.FStarsFlow = Object.freeze(lib);
})();
