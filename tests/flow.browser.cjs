"use strict";
// No live requests. Run with Node 22+ and jsdom installed as a test-only dependency.
const { test } = require("node:test");
const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { join } = require("node:path");
const { JSDOM, VirtualConsole } = require("jsdom");
const read = path => readFileSync(join(__dirname, "../webapp/static", path), "utf8");
const pause = (ms=25) => new Promise(resolve => setTimeout(resolve, ms));
const listing = {
  nft_name: "Silver & Gold #123456789", nft_address: "address-1", collection_name: "Moon",
  min_days: 2, max_days: 9, price_per_day_uzs: 4500, available: true,
};
const bootstrap = { user:{user_id:77}, pricing:{ stars:{unit_uzs:100}, premium:[{months:3,price_uzs:125000}] } };
function fixture(t, respond=()=>null, view="rent", prepare=()=>{}) {
  const errors = [], requests = [], handlers = {};
  const vc = new VirtualConsole();
  vc.on("jsdomError", e => errors.push(String(e.cause?.stack || e.stack)));
  const dom = new JSDOM(read("index.html"), {
    url:"https://test.invalid/?view=" + view, runScripts:"outside-only",
    pretendToBeVisual:true, virtualConsole:vc,
  });
  t.after(() => { dom.window.close(); assert.deepEqual(errors, []); });
  const w = dom.window, d = w.document, $ = s => d.querySelector(s);
  w.innerWidth = 375;
  w.scrollTo = ({top}) => { w.scrollY = top; };
  w.matchMedia = () => ({matches:false, addEventListener() {}});
  w.HTMLElement.prototype.scrollIntoView = () => {};
  w.HTMLDialogElement.prototype.showModal = function() { this.open = true; };
  w.HTMLDialogElement.prototype.close = function() { this.open = false; this.dispatchEvent(new w.Event("close")); };
  w.Telegram = { WebApp: { initData:"fixture", ready(){}, expand(){}, colorScheme:"dark",
    safeAreaInset:{top:23,bottom:14}, contentSafeAreaInset:{top:40},
    onEvent:(event,fn)=>{handlers[event]=fn;} } };
  w.fetch = async (url, options) => {
    const u = new URL(url, w.location.href);
    const req = { path:u.pathname, query:u.searchParams, body:options.body && JSON.parse(options.body), headers:options.headers };
    requests.push(req);
    const defaults = {
      "/api/v2/bootstrap":bootstrap,
      "/api/v2/rent/collections":{result:{collections:[{name:"Moon",address:"m"}]}},
      "/api/v2/rent/gifts":{result:{items:[listing]}},
      "/api/v2/rent/quote":{result:{quote:{daily_uzs:4500,days:+req.query.get("days"),rent_uzs:4500*+req.query.get("days")}}},
      "/api/v2/rent/my":{result:{items:[]}}, "/api/v2/rent/tg/status":{result:{}},
      "/api/v2/balance":{result:{balance_uzs:50000}}, "/api/v2/orders":{orders:[],local_orders:[],rentals:[]},
    };
    const data = (await respond(req)) ?? defaults[req.path] ?? {ok:false, status:404};
    return { ok:data.ok !== false, status:data.status || 200, text:async()=>JSON.stringify({ok:true,...data}) };
  };
  prepare(w);
  w.eval(read("flow.js"));
  w.eval(read("liquid-glass.js"));
  w.eval(read("app.js"));
  return { w, $, d, requests, handlers, click:s=>{ assert.ok($(s),s); $(s).click(); } };
}

test("launch, Telegram insets, offline status, navigation and scroll restoration", async t=>{
  const {w,d,$,handlers,requests,click} = fixture(t);
  await pause(60);
  assert.equal($("#flow-bootstrap").hidden,true,$("#flow-bootstrap").textContent);
  assert.equal(d.querySelectorAll(".mobile-dock .dock-btn").length,4);
  assert.ok(requests.every(r=>r.headers["X-Telegram-Init-Data"]==="fixture"));
  assert.equal(d.documentElement.style.getPropertyValue("--flow-top"),"63px");
  w.Telegram.WebApp.safeAreaInset.bottom = 25;
  handlers.safeAreaChanged();
  $("#rent-search").focus();
  await pause(40);
  assert.ok(d.documentElement.hasAttribute("data-keyboard"));
  assert.equal(d.documentElement.style.getPropertyValue("--flow-bottom"),"25px");
  $("#rent-search").blur();
  Object.defineProperty(w.navigator,"onLine",{value:false});
  w.dispatchEvent(new w.Event("offline"));
  assert.equal($("#flow-network").hidden,false);
  w.scrollY = 285;
  click("#dock-stars-btn");
  click('#flow-stars-switch [data-nav="premium"]');
  assert.equal($("#view-premium").hidden,false);
  click("#dock-nft-btn");
  await pause(40);
  assert.equal(w.scrollY,285);
});

const seedSaved = w => w.localStorage.setItem("fstars.flow.v1:77:favorites", JSON.stringify([listing]));

test("previously saved NFTs remain accessible and removable without a like action", async t=>{
  const {w,$,click} = fixture(t, undefined, "rent", seedSaved);
  await pause(60);
  assert.equal($("#rent-favorites").hidden,false);
  click("#rent-favorites");
  click("[data-rental] .product-action-btn");
  assert.equal($(".flow-detail h3").textContent,listing.nft_name);
  assert.equal($(".flow-heart, [data-save]"),null);
  click("#remove-saved-listing");
  await pause(50);
  assert.equal($("#rent-favorites").hidden,true);
  assert.equal(w.localStorage.getItem("fstars.flow.v1:77:favorites"),"[]");
  assert.ok($("[data-rental]"));
});

test("no likes in cards or details, clear filters and query collection", async t=>{
  const {w,$,requests,click} = fixture(t);
  await pause(60);
  assert.equal($("#rent-favorites").hidden,true);
  assert.equal($("[data-save], .flow-heart"),null);
  click("[data-rental] .product-media");
  assert.equal($(".flow-detail h3").textContent,listing.nft_name);
  assert.equal($("#sheet-body [data-save], #remove-saved-listing"),null);
  $("#action-sheet").close();
  click("#rent-filter-open");
  const form = $("#rent-filters");
  form.elements.min.value="5000";
  form.elements.max.value="100";
  form.requestSubmit();
  assert.ok(form.querySelector(".flow-error").textContent);
  form.elements.max.value="6000";
  form.requestSubmit();
  await pause();
  assert.ok($("#rent-gifts-grid .flow-state"));
  click("#rent-reset");
  await pause();
  assert.ok($("[data-rental]"));
  $("#rent-search").value="Moon";
  $("#rent-search").dispatchEvent(new w.Event("input"));
  await pause(460);
  assert.equal(requests.filter(r=>r.path.endsWith("/gifts")).at(-1).query.get("collection_address"),"m");
  click("#rent-clear");
  await pause(60);
  assert.equal($("#rent-search").value,"");
});

test("ignore a late quote, show exact review and send one POST on double click", async t=>{
  let resolveOld;
  const {click,$,requests} = fixture(t,async req=>{
    if (req.path.endsWith("/quote") && req.query.get("days")==="2") return new Promise(resolve=>{resolveOld=resolve;});
    if (req.path.endsWith("/buy")) { await pause(40); return {result:{status:"pending"}}; }
  });
  await pause();
  click("[data-rental] .product-action-btn");
  await pause();
  click("#rent-days-plus");
  assert.ok($("#sheet-rent-buy").disabled);
  await pause(230);
  resolveOld({result:{quote:{days:2,rent_uzs:100}}});
  await pause();
  click("#sheet-rent-buy");
  assert.match($("#rent-review").textContent.replace(/\s/g,""),/13500/);
  assert.ok(!requests.some(r=>r.body));
  click("#sheet-rent-buy");
  click("#sheet-rent-buy");
  await pause(75);
  const posts = requests.filter(r=>r.body);
  assert.equal(posts.length,1);
  assert.equal(posts[0].body.expected_cost_uzs,13500);
  assert.equal(posts[0].body.days,3);
  assert.ok(posts[0].body.idempotency_key);
  assert.ok(!$("#action-sheet").open);
  assert.doesNotMatch($("#toast-stack").textContent,/ijaraga olindi/);
});

test("retry requires a quote and new review after a changed price", async t=>{
  let quotes = 0;
  const {click,$,requests} = fixture(t,req=>{
    if (req.path.endsWith("/quote") && ++quotes===1) return {ok:false,status:502};
    if (req.path.endsWith("/buy")) return {ok:false,status:409,code:"PRICE_CHANGED",message:"Narx o‘zgardi"};
  });
  await pause();
  click(".flow-rent-card .product-action-btn");
  await pause();
  assert.match($("#sheet-rent-buy").textContent,/qayta/);
  click("#sheet-rent-buy");
  await pause();
  assert.ok(!requests.some(r=>r.body));
  click("#sheet-rent-buy");
  click("#sheet-rent-buy");
  await pause(60);
  assert.equal(quotes,3);
  assert.ok($("#rent-review").hidden);
  assert.equal($("#sheet-body .flow-error").textContent,"Narx o‘zgardi");
  click("#sheet-rent-buy");
  assert.equal(requests.filter(r=>r.body).length,1);
});

test("account history, refresh, notification opt-in, baseline, dedup and clear", async t=>{
  let status = "pending", catalog = 0;
  const {click, $, requests} = fixture(t,r=>{
    if (r.path.endsWith("/orders")) return {
      orders:[{type:"nft_rent",order_id:"r-001",status,params:{nft_name:"Rental",days:3,customer_id:"tg_77"}}],
      rentals:[{order_id:"r-02",nft_name:"Silver",status:"expired"}], local_orders:[],
    };
    if (r.path.endsWith("/gifts")) return {result:{items:[{...listing,nft_address:"a" + (++catalog)}]}};
  },"orders");
  await pause(70);
  click('[data-history="ended"]');
  assert.match($("#flow-history").textContent,/Silver/);
  click('[data-history="orders"]');
  assert.match($("#flow-history").textContent,/Rental/);
  status="paid";
  click("#btn-refresh-orders");
  await pause(60);
  assert.equal(catalog,0);
  click("#flow-inbox");
  assert.match($("#sheet-body").textContent,/To‘langan/);
  assert.equal($("#flow-watch").checked,false);
  click("#flow-watch");
  await pause();
  $("#action-sheet").close();
  click("#btn-refresh-orders");
  await pause(60);
  assert.equal(catalog,2);
  click("#flow-inbox");
  assert.equal($("#sheet-body").querySelectorAll("article").length,2);
  click("#flow-clear-inbox");
  assert.equal($("#sheet-body").querySelectorAll("article").length,0);
  assert.ok(!requests.some(r=>r.body));
});

test("Stars and Premium always show a review, respect provider status and retain payloads", async t=>{
  const {click,$,requests} = fixture(t,r=>r.body ? {result:{status:"processing"}} : null,"stars");
  await pause();
  $("#stars-username").value="test_user";
  click("#btn-buy-stars");
  assert.ok(!requests.some(r=>r.body));
  assert.match($("#sheet-body").textContent,/@test_user/);
  click("#confirm-purchase");
  click("#confirm-purchase");
  await pause();
  const stars = requests.filter(r=>r.body);
  assert.equal(stars.length,1);
  assert.equal(stars[0].body.expected_cost_uzs,stars[0].body.amount*100);
  assert.doesNotMatch($("#toast-stack").textContent,/yuborildi/);
  click('#flow-stars-switch [data-nav="premium"]');
  $("#premium-username").value="test_user";
  click("#btn-buy-premium");
  click("#confirm-purchase");
  await pause();
  assert.equal(requests.filter(r=>r.body).length,2);
  assert.equal(requests.filter(r=>r.body).at(-1).body.duration,3);
  assert.equal(requests.filter(r=>r.body).at(-1).body.expected_cost_uzs,125000);
});

test("gift API nested catalog uses provider price and does not submit via Enter", async t=>{
  const {w,$,requests,click}=fixture(t,r=>{
    if (r.path==="/api/v2/gifts") return {result:{gifts:[{gift_id:"g",title:"Rose",stars:25,price_uzs:2500,purchasable:true}]}};
    if (r.body) return {result:{status:"success"}};
  },"gifts");
  await pause();
  click('[data-gift-id="g"]');
  const input = $("#sheet-gift-username");
  input.value="test_user";
  input.dispatchEvent(new w.KeyboardEvent("keydown",{key:"Enter"}));
  assert.ok(!requests.some(r=>r.body));
  click("#sheet-gift-submit");
  await pause();
  assert.equal(requests.find(r=>r.body).body.expected_cost_uzs,2500);
});

test("extending the correct active rental uses a fresh quote and original order ID", async t=>{
  const {click,$,requests}=fixture(t,r=>{
    if (r.path.endsWith("/rent/my")) return {result:{items:[{...listing,order_id:"r-04",extend_max_days:7}]}};
    if (r.body) return {result:{status:"success"}};
  });
  await pause();
  click('[data-rent-tab="my"]');
  await pause();
  click("[data-extend-nft]");
  await pause();
  click("#sheet-rent-buy");
  assert.match($("#rent-review").textContent,/qo‘shimcha/);
  click("#sheet-rent-buy");
  await pause();
  const post=requests.find(r=>r.body);
  assert.equal(post.path,"/api/v2/rent/extend");
  assert.equal(post.body.order_id,"r-04");
  assert.equal(post.body.expected_cost_uzs,13500);
});

test("NFT direct buy invalidates quote after editing the address", async t=>{
  const {click,w,$,requests}=fixture(t,r=>{
    if (r.path.endsWith("/nft/quote")) return {result:{quote:{cost_uzs:8000}}};
    if (r.body) return {result:{status:"pending"}};
  });
  await pause();
  click("#btn-nft-direct-buy");
  const address=$("#sheet-nft-addr");
  const input=()=>address.dispatchEvent(new w.Event("input"));
  address.value="a".repeat(48); input();
  await pause(420);
  assert.equal($("#sheet-nft-submit").disabled,false);
  address.value="b".repeat(48); input();
  assert.equal($("#sheet-nft-submit").disabled,true);
  await pause(410);
  $("#sheet-nft-username").value="test_user";
  click("#sheet-nft-submit");
  await pause();
  const post=requests.find(r=>r.body);
  assert.equal(post.body.nft_address,address.value);
  assert.equal(post.body.expected_cost_uzs,8000);
});

test("repeat pre-fills current Stars checkout without making a purchase", async t => {
  const {click, $, requests} = fixture(t, r => r.path === "/api/v2/orders" ? {
    orders: [{type:"stars", order_id:"s-001", status:"completed", params:{amount:75, username:"test_user", customer_id:"tg_77"}}],
    rentals:[], local_orders:[]
  } : null, "orders");
  await pause(60);
  click("[data-repeat-index]");
  await pause(50);
  assert.equal($("#stars-username").value, "test_user");
  assert.equal($("#stars-amount-input").value, "75");
  assert.ok(!requests.some(r => r.body));
});

test("pagination preserves existing nodes and stops at a repeated cursor", async t => {
  const {click, $, d, requests} = fixture(t, r => {
    if (r.path === "/api/v2/rent/gifts") return {result:{items:r.query.has("cursor")
      ? [listing, {...listing, nft_address:"address-2"}] : [listing], cursor:"same"}};
  });
  await pause(110);
  const first = $("[data-rental]");
  if (!$("#btn-rent-load-more").hidden) click("#btn-rent-load-more");
  await pause(100);
  assert.equal(requests.filter(r => r.path === "/api/v2/rent/gifts").length, 2);
  assert.equal($("[data-rental]"), first);
  assert.equal(d.querySelectorAll("[data-rental]").length, 2);
  assert.ok($("#btn-rent-load-more").hidden);
});

test("unavailable prices disable checkout, a clean retry restores it", async t => {
  let attempts = 0;
  const {click, $} = fixture(t, r => {
    if (r.path === "/api/v2/bootstrap" && ++attempts === 1) return {ok:false, status:503, message:"Traceback <html>"};
  }, "stars");
  await pause(55);
  assert.ok($("#btn-buy-stars").disabled);
  assert.ok($("#btn-buy-premium").disabled);
  assert.doesNotMatch($("#flow-bootstrap").textContent, /Traceback|html/);
  click("#flow-bootstrap button");
  await pause(60);
  assert.equal($("#btn-buy-stars").disabled, false);
  assert.equal($("#btn-buy-premium").disabled, false);
  assert.equal($("#flow-bootstrap").hidden, true);
});

test("a failed price refresh clears the old amount and keeps both checkouts locked", async t => {
  let calls = 0;
  const {click,$} = fixture(t, req => {
    if (req.path === "/api/v2/bootstrap" && ++calls > 1) return { ok:false, status:503 };
    if (req.body) return {ok:false,status:409,error:{code:"PRICE_CHANGED",message:"Narx o‘zgardi"}};
  }, "stars");
  await pause(60);
  $("#stars-username").value = "test_user";
  click("#btn-buy-stars");
  click("#confirm-purchase");
  await pause(65);
  assert.equal(calls,2);
  assert.ok($("#btn-buy-stars").disabled && $("#btn-buy-premium").disabled);
  assert.equal($("#stars-summary-total").textContent, "—");
  assert.equal($("#premium-selected-price").textContent, "—");
});

test("a missing payment amount is distinct from a genuine zero balance", async t => {
  const { $ } = fixture(t, r => {
    if (r.path.endsWith("/balance")) return {result:{balance_uzs:0}};
    if (r.path.endsWith("/orders")) return {orders:[{order_id:"order-4",type:"stars",status:"pending"}],rentals:[]};
  }, "orders");
  await pause(80);
  assert.doesNotMatch($("#orders-list").textContent,/0 so‘m/);
  assert.match($("#cabinet-api-balance").textContent,/0 so‘m/);
});

test("invalid rental responses and partial order sources offer recovery", async t=>{
  const {click,$} = fixture(t, r=>{
    if (r.path.endsWith("/rent/my")) return {result:{}};
    if (r.path.endsWith("/orders")) return {orders:[],rentals:[],source_status:{orders:false,rentals:false}};
  });
  await pause(60);
  assert.ok($("#rent-my-list .is-error button"));
  click('.mobile-dock [data-nav="orders"]');
  await pause(60);
  assert.ok($("#flow-history .is-error button"));
  assert.equal($("#orders-total-count").textContent,"—");
  assert.doesNotMatch($("#orders-list").textContent,/mavjud emas/);
});

test("an unverified fallback tier never enables Premium", async t=>{
  const {$} = fixture(t, r=>r.path.endsWith("/bootstrap") ? {...bootstrap,premium_price_verified:false} : null,"premium");
  await pause(60);
  assert.ok($("#btn-buy-premium").disabled);
  assert.ok(!$("#premium-tiers-grid [data-months]"));
  assert.ok($("#premium-tiers-grid button"));
  assert.equal($("#btn-buy-stars").disabled, false);
});

test("a double-click cannot skip review and an order ID alone cannot confirm delivery", async t=>{
  const {w,$,click,requests}=fixture(t,r=>r.body ? {result:{order_id:"r-new"}} : null);
  await pause(50);
  click("[data-rental] .product-action-btn");
  await pause(50);
  const btn=$("#sheet-rent-buy");
  btn.dispatchEvent(new w.MouseEvent("click",{detail:1}));
  btn.dispatchEvent(new w.MouseEvent("click",{detail:2}));
  assert.equal(requests.filter(r=>r.body).length,0);
  click("#sheet-rent-buy");
  await pause(80);
  assert.equal(requests.filter(r=>r.body).length,1);
  assert.ok(!$("#action-sheet").open);
  assert.doesNotMatch($("#toast-stack").textContent,/ijaraga olindi/);
});

test("an acknowledged rental refreshes the active list without collecting a Fragment link", async t=>{
  let posted=false;
  const {$,click}=fixture(t,r=>{
    if (r.body) { posted=true;return {result:{order_id:"r-new"}}; }
    if (posted && r.path.endsWith("/rent/my")) return {result:{items:[{...listing,order_id:"r-new",status:"active"}]}};
  });
  await pause(55);
  click("[data-rental] .product-action-btn");
  await pause(55);
  click("#sheet-rent-buy");
  click("#sheet-rent-buy");
  await pause(80);
  assert.equal($("#action-sheet").open,false);
  assert.equal($("#sheet-tc-link"),null);
  assert.equal($("#rent-my-count").textContent,"1");
});

test("only actual active rentals offer display and extension", async t=>{
  const {$, d}=fixture(t,r=>r.path.endsWith("/rent/my") ? {result:{items:[
    {...listing,status:"pending"}, {...listing,status:"refunded"}, {...listing,status:"active",nft_address:"real-active"}
  ]}} : null);
  await pause(75);
  assert.equal($("#rent-my-count").textContent,"1");
  assert.equal(d.querySelectorAll("[data-extend-nft]").length,1);
  assert.equal($("[data-extend-nft]").dataset.extendNft,"real-active");
});

test("sale pages append once per address, stop repeated cursors and keep actions working", async t=>{
  const a={nft_name:"One",nft_address:"one"}, b={nft_name:"Two",nft_address:"two"};
  const c={nft_name:"Three",nft_address:"three"};
  const {d, $, requests, click}=fixture(t,r=>{
    if (r.path==="/api/v2/nft/gifts") return {result:{items:r.query.has("cursor")?[b,c]:[a,b],cursor:"again"}};
    if (r.path==="/api/v2/nft/quote") return {result:{quote:{cost_uzs:4000}}};
  },"nft");
  await pause(90);
  const first = $("[data-nft-idx]");
  if (!$("#btn-nft-load-more").hidden) click("#btn-nft-load-more");
  await pause(80);
  assert.equal(requests.filter(r=>r.path==="/api/v2/nft/gifts").length,2);
  assert.equal(d.querySelectorAll("[data-nft-idx]").length,2);
  assert.equal(first,$("[data-nft-idx]"));
  assert.ok($("#btn-nft-load-more").hidden);
  assert.doesNotMatch($("#nft-gifts-grid").textContent,/0 so‘m/);
  click('[data-nft-idx="2"]');
  assert.equal($("#sheet-nft-addr").value,"three");
  await pause(425);
  assert.ok(!$("#sheet-nft-submit").disabled);
});

test("saved cards reflect a newer unavailability from the provider", async t=>{
  let count=0;
  const {w,$,click,requests}=fixture(t,r=>{
    if (r.path.endsWith("/rent/gifts")) return {result:{items:[{...listing,available:++count===1}]}};
  }, "rent", seedSaved);
  await pause(70);
  $("#rent-sort").dispatchEvent(new w.Event("change"));
  await pause(65);
  click("#rent-favorites");
  assert.equal($(".flow-availability").dataset.state,"unavailable");
  click(".flow-rent-card .product-action-btn");
  await pause(50);
  assert.ok(!$("#sheet-rent-buy"));
  assert.ok(!requests.some(r=>r.path.endsWith("/rent/quote")));
});

test("old frost settings retire without losing theme, dock, modules or user preferences", async t => {
  const {w, $, d, click} = fixture(t, undefined, "design", w => {
    w.localStorage.setItem("fstars_custom_v1", JSON.stringify({
      configVersion:4, glassEffect:"blur", blurPx:39, theme:"emerald_jade",
      showBalance:false, dockStyle:"icons", modules:{premium:false}, refraction:500,
    }));
  });
  await pause();
  assert.equal(d.documentElement.dataset.glassEffect,"liquid");
  assert.equal(d.documentElement.dataset.lg,"clear"); // no SVG filter implementation in JSDOM
  assert.equal($("#studio-refraction").value,"100");
  assert.equal($("#studio-refraction").disabled,true);
  assert.equal($("#btn-top-balance").hidden,true);
  click("#btn-quick-scheme");
  assert.equal($(".icon-sun").hasAttribute("hidden"),true);
  assert.equal($(".icon-moon").hasAttribute("hidden"),false);
  assert.equal($("#studio-glass-effect-tabs [data-glass-effect=liquid]").getAttribute("aria-pressed"),"true");
  click("#studio-glass-effect-tabs [data-glass-effect=solid]");
  assert.equal(d.documentElement.dataset.lg,"solid");
  const saved = JSON.parse(w.localStorage.getItem("fstars_custom_v1"));
  assert.equal(saved.glassEffect,"solid");
  assert.equal(saved.theme,"emerald_jade");
  assert.equal(saved.modules.premium,false);
  assert.equal(saved.showBalance,false);
  assert.equal(saved.dockStyle,"icons");
  assert.equal("blurPx" in saved,false);
  click("#studio-glass-effect-tabs [data-glass-effect=liquid]");
  assert.equal(d.documentElement.dataset.lg,"clear");
  assert.equal(d.querySelectorAll(".lg-art").length,0);
});

test("reduced transparency can switch live without overriding a solid choice", async t => {
  const pref = {matches:true};
  let changed;
  const {d,click} = fixture(t,undefined,"design", w=>{
    const original=w.matchMedia;
    pref.addEventListener=(_,cb)=>{changed=cb;};
    w.matchMedia=query=>query.includes("reduced-transparency") ? pref : original(query);
  });
  await pause();
  assert.equal(d.documentElement.dataset.lg,"solid");
  pref.matches=false;
  changed();
  assert.equal(d.documentElement.dataset.lg,"clear");
  click("#studio-glass-effect-tabs [data-glass-effect=solid]");
  pref.matches=true;
  changed();
  pref.matches=false;
  changed();
  assert.equal(d.documentElement.dataset.lg,"solid");
  assert.equal(d.querySelectorAll("#liquid-glass-defs filter").length,0);
});

test("header displays personal funds, not the upstream project wallet", async t=>{
  const {$}=fixture(t,r=>r.path.endsWith("/bootstrap") ? {...bootstrap,
    user:{...bootstrap.user,local_balance:21000},api_balance:{balance_uzs:888888}}:null,"stars");
  await pause(85);
  assert.equal($("#top-balance-value").textContent.replace(/\D/g,""),"21000");
});

test("Telegram display uses only the active NFT address and no TC link",async t=>{
  const {click,requests,$}=fixture(t,r=>{
    if(r.path.endsWith("/tg/status"))return {result:{connected:true}};
    if(r.path.endsWith("/rent/my"))return {result:{items:[{...listing,status:"active",order_id:"mine"}]}};
    if(r.path.endsWith("/tg/display"))return {result:{displayed:true}};
  });
  await pause(90);
  assert.equal($("#sheet-tc-link"),null);
  click("[data-display-nft]");
  await pause(50);
  assert.deepEqual(requests.find(r=>r.path.endsWith("/tg/display")).body,{nft_address:listing.nft_address});
});

test("Telegram consent accepts only Telegram links and rechecks the account", async t=>{
  let link="https://t.me.example.org/start", connected=false;
  const opened=[];
  const {w,$,click}=fixture(t,r=>{
    if (r.path.endsWith("/tg/status")) return {result:{connected}};
    if (r.path.endsWith("/tg/connect")) return {result:{link}};
  });
  w.Telegram.WebApp.openTelegramLink=url=>opened.push(url);
  await pause(90);
  click("#btn-tg-connect");
  click("#tg-start");
  await pause();
  assert.equal(opened.length,0);
  link="https://t.me/confirmation_bot?start=consent";
  click("#tg-start");
  await pause();
  assert.deepEqual(opened,[link]);
  click("#tg-check");
  await pause();
  assert.equal($("#action-sheet").open,true);
  connected=true;
  click("#tg-check");
  await pause();
  assert.equal($("#action-sheet").open,false);
  assert.match($("#tg-account-link").textContent,/hisobi ulangan/);
});

test("Stars retries after a lost response reuse the payment reference", async t=>{
  let submissions=0;
  const {click,$,requests}=fixture(t,r=>{
    if(r.path.endsWith("/stars/buy")) {
      if (++submissions===1) throw Error("lost response");
      return {result:{status:"completed"}};
    }
  },"stars");
  await pause(90);
  $("#stars-username").value="test_user";
  for(let i=0;i<3;i++) {
    click("#btn-buy-stars");
    click("#confirm-purchase");
    await pause(90);
  }
  const keys=requests.filter(r=>r.body).map(r=>r.body.idempotency_key);
  assert.ok(keys[0]);
  assert.equal(keys[0],keys[1]);
  assert.notEqual(keys[1],keys[2]);
});
