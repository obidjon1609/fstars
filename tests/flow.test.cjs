"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const flow = require("../webapp/static/flow.js");
const item = {
  nft_address: "a", nft_name: "Silver #12", collection_name: "Moon’s",
  collection_address: "m", price_per_day_uzs: 10000, min_days: 2, max_days: 8,
  model: "Gold", backdrop: "Blue", available: true,
};

test("money is a positive safe integer, missing values stay missing", () => {
  assert.equal(flow.amount("1 250 000"), 1250000);
  for (const value of [0, true, "", null, -1, NaN, 0.5, "free", 1e19]) assert.equal(flow.amount(value), null);
});
test("normalized search preserves provider terms and addresses", () => {
  const collections = [{address:"m", name:"Moon’s"}];
  assert.deepEqual(flow.query(" MOON'S ", collections, ""), {address:"m",term:""});
  assert.deepEqual(flow.query("#12", collections, "x"), {address:"x",term:"12"});
  assert.deepEqual(flow.query("Moon’s", collections, "x"), {address:"x", term:"Moon’s"});
  assert.ok(flow.includes(item, {}, "moon's #12 gold"));
  assert.ok(!flow.includes(item, {}, "silver #19"));
});
test("inclusive prices and days, availability and attributes", () => {
  for (const days of [2, 8]) assert.ok(flow.includes(item, {min:10000, max:10000, days, status:"available", model:"Gold", backdrop:"Blue"}));
  for (const filter of [{days:1},{days:9},{min:10001},{max:9999},{collection:"b"},{status:"unavailable"},{model:"black"}]) {
    assert.ok(!flow.includes(item, filter));
  }
  assert.ok(!flow.includes({}, {days:3}));
  assert.ok(!flow.includes({}, {max:100}));
  assert.equal(flow.availability({}), "unknown");
  assert.equal(flow.availability({...item, status:"rented"}), "unavailable");
});
test("no estimates or mismatched totals, duration or address can authorize rent", () => {
  const q = {cost_uzs:500, rent_uzs:500, daily_uzs:200, days:3, nft_address:"a"};
  assert.deepEqual(flow.quote(q,3,"a"), {total:500, daily:200, days:3, address:"a"});
  for (const data of [null,{}, {daily_uzs:150}, {...q,days:4}, {...q,rent_uzs:499}, {...q,cost_uzs:0}, {...q,nft_address:"b"}]) {
    assert.equal(flow.quote(data,3,"a"),null);
  }
});
test("pagination drops duplicates and missing IDs without altering previous pages", () => {
  const before = [item], other = {nft_address:"b"};
  assert.deepEqual(flow.listingPage(before,[null, {}, item, other, other]), [other]);
  assert.deepEqual(before,[item]);
});
test("preferences are isolated by verified user and tolerate denied storage", () => {
  const storage = new Map();
  global.localStorage = { getItem:k=>storage.get(k) ?? null, setItem:(k,v)=>storage.set(k,v) };
  assert.equal(flow.preference(1,"favorites",[item]),true);
  assert.deepEqual(flow.preference(1,"favorites"),[item]);
  assert.equal(flow.preference(2,"favorites"),null);
  assert.equal(flow.preference(null,"favorites",[item]),null);
  delete global.localStorage;
  assert.equal(flow.preference(1,"favorites"),null);
});

test("expiry requires an explicit rental status or a reliable timestamp", () => {
  const now = Date.parse("2026-11-01T10:00:00Z");
  assert.ok(flow.ended({status:"expired"},now));
  assert.ok(flow.ended({end_date:"2026-11-01T08:00:00Z"},now));
  assert.ok(flow.ended({ends_at:now / 1000},now));
  for (const rec of [{status:"completed"},{end_date:"2026-11-01"},{expires_at:now+1},{remaining_hours:0}]) assert.ok(!flow.ended(rec,now));
});

test("rental history isolates customers, merges order IDs, keeps order and rental states separate", () => {
  const order = {type:"nft_rent",order_id:"x",status:"completed",params:{days:4,customer_id:"tg_2"},customer_sale_price_uzs:2300};
  const data = {
    orders:[order,{...order,order_id:"y"},{...order,order_id:"z",params:{customer_id:"tg_1"}}],
    rentals:[{order_id:"x",customer_id:"tg_2",nft_name:"Silver"},{order_id:"u"}, {order_id:"end",status:"expired",customer_id:"tg_2"}],
  };
  const r = flow.history(data,{user_id:2,is_admin:true});
  assert.deepEqual(r.active.map(row=>[row.id,row.cost,row.days]),[["x",2300,4]]);
  assert.deepEqual(r.ended.map(row=>row.id),["end"]);
  assert.deepEqual(r.orders.map(row=>row.id),["y"]);
  assert.deepEqual(flow.history(data,null),{active:[],ended:[],orders:[]});
});
test("inbox detects changes once and never infers completion from a missing row", ()=>{
  const first = flow.changes([], [["a","pending"],["b","active"]]);
  assert.deepEqual(first.changed,[]);
  const second = flow.changes(first.snapshot,[["a","paid"]]);
  assert.deepEqual(second.changed,[["a","paid"]]);
  assert.deepEqual(flow.changes(second.snapshot,[["a","paid"],["b","active"]]).changed,[]);
  assert.equal(flow.changes(null,Array.from({length:260},(_,i)=>[i,"done"])).snapshot.length,200);
});

test("delivery is distinct from payment, failure overrides an envelope status", () => {
  for (const result of [null, {}, {status:"paid"}, {order_id:"r"}, {order:{status:"queued"}}])
    assert.equal(flow.purchaseState(result), "pending");
  assert.equal(flow.purchaseState({status:"success",order:{status:"failed"}}), "failed");
  assert.equal(flow.purchaseState({status:"success",order:{status:"processing"}}), "pending");
  assert.equal(flow.purchaseState({order:{status:"delivered"}}), "completed");
});

test("pending, refunded and cancelled rentals stay out of active actions", ()=>{
  const rentals = ["pending","canceled","refunded","active","expired"].map((status,i)=>({status,order_id:String(i)}));
  const result = flow.history({rentals}, {user_id:42});
  assert.deepEqual(result.active.map(x=>x.id), ["3"]);
  assert.deepEqual(result.ended.map(x=>x.id), ["4"]);
  assert.deepEqual(result.orders.map(x=>x.status), ["pending","cancelled","refunded"]);
  assert.equal(flow.rentalState({rental_status:"completed"}), "ended");
  assert.equal(flow.ended({status:"completed"}),false);
});
