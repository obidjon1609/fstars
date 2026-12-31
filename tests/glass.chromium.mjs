// Run with playwright-core, pngjs and a local Chromium. No network or production credentials.
import { chromium } from "playwright-core";
import png from "pngjs";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
const read = path => readFileSync(fileURLToPath(new URL(path, import.meta.url)), "utf8");
const origin = "http://127.0.0.1:8799";
const files = new Map(["styles.css","flow.css","index.html","flow.js","app.js","liquid-glass.js"]
  .map(name=>["/static/"+name,read("../webapp/static/"+name)]));
files.set("/static/flow_layout.html",read("flow_layout.html"));
const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless:true });
async function pageFor(options={}) {
  const page = await browser.newPage({viewport:{width:390,height:844},deviceScaleFactor:1,...options});
  await page.route("**/*", route=>{
    const url = new URL(route.request().url());
    if (url.origin !== origin || !files.has(url.pathname)) return route.abort();
    const type=url.pathname.split(".").pop();
    return route.fulfill({body:files.get(url.pathname),contentType:({
      js:"text/javascript",css:"text/css",html:"text/html"
    })[type]+"; charset=utf-8"});
  });
  page.on("pageerror",error=>console.error(error.message));
  return page;
}
const errors=[];
function compare(on, off) {
  const a=png.PNG.sync.read(on), b=png.PNG.sync.read(off);
  assert.equal(a.width,b.width);
  assert.equal(a.height,b.height);
  let center=0, edges=0, peak=0;
  const columns=new Set();
  for(let y=0;y<a.height;y++) for(let x=0;x<a.width;x++) {
    const i=4*(y*a.width+x);
    const diff=Math.abs(a.data[i]-b.data[i])+Math.abs(a.data[i+1]-b.data[i+1])+Math.abs(a.data[i+2]-b.data[i+2]);
    if(diff<30) continue;
    if(Math.min(y,a.height-1-y)<10) edges++;
    if(x>34 && x<a.width-34 && y>20 && y<a.height-21) {
      center++;
      columns.add(x);
      peak=Math.max(peak,diff);
    }
  }
  console.log("Pixels differing by at least 30 RGB levels", {edges,center,peak,columns:columns.size});
  if (edges<=100 || center>=12) errors.push({edges,center,reason:"Expected displaced edges and a sharp core"});
}
try {
  // Use the real navigation markup over a high-contrast optical chart.
  // Only test code substitutes the background, never an API or user session.
  const markup = files.get("/static/index.html")
    .replace(/<link[^>]*https:[^>]*>/g,"")
    .replace(/<script src="(?!\/static\/liquid-glass\.js)[^>]+><\/script>/g,"");
  files.set("/static/optics.html",markup);
  for(const mode of ["refract","art"]) {
    const page=await pageFor(mode==="art"?{userAgent:"Mozilla/5.0 AppleWebKit/605.1.15 Safari/605.1.15"}:{});
    await page.goto(origin+"/static/optics.html");
    await page.addStyleTag({content:`
      * {animation:none!important;transition:none!important}
      #app-loader,main {display:none!important}
      .ambient-canvas {background:repeating-linear-gradient(128deg,#fff 0 4px,#151515 4px 9px)!important}
      .ambient-canvas>* {visibility:hidden}
      .lg-art>span:first-child {background:repeating-linear-gradient(128deg,#fff 0 4px,#151515 4px 9px)!important}
      .lg-art svg {visibility:hidden}
    `});
    await page.evaluate(()=>{
      document.body.classList.remove("is-loading");
      window.lens=window.FStarsGlass.mount();
      window.lens.configure("liquid",72);
    });
    await page.waitForSelector("#lg-filter-0 feImage",{state:"attached",timeout:4000});
    assert.equal(await page.locator("html").getAttribute("data-lg"),mode);
    const bars=[".top-bar",".mobile-dock"].map(selector=>page.locator(selector));
    const shots=[];
    for (const bar of bars) {
      assert.equal(await bar.evaluate(el=>getComputedStyle(el).boxShadow),"none");
      const shot=await bar.screenshot();
      shots.push(shot);
    }
    const disable=await page.addStyleTag({content:".liquid-glass-nav{backdrop-filter:none!important}.lg-art>span{filter:none!important}"});
    for(let i=0;i<bars.length;i++) {
      console.log(mode,i===0?"header":"navbar");
      compare(shots[i],await bars[i].screenshot());
    }
    await disable.evaluate(el=>el.remove());
    const changed=await page.evaluate(async()=>{
      const old=document.querySelector("#lg-filter-0 feImage");
      window.lens.configure("liquid",30);
      await new Promise(requestAnimationFrame);
      const same=old===document.querySelector("#lg-filter-0 feImage");
      const scale=+document.querySelector("#lg-filter-0 feDisplacementMap").getAttribute("scale");
      window.lens.configure("solid",30);
      return {same,scale,remaining:document.querySelectorAll("#liquid-glass-defs filter,.lg-art").length};
    });
    assert.deepEqual(changed,{same:true,scale:10.8,remaining:0});
    await page.close();
  }
  const app=await pageFor();
  await app.goto(origin+"/static/flow_layout.html");
  try {
    await app.waitForFunction(()=>document.querySelector("#status")?.textContent.includes("Completed"),null,{timeout:65000});
  } finally { console.log(await app.locator("#status").textContent()); }
  assert.equal(await app.title(),"FStars Flow 8/8");
  assert.deepEqual(errors,[]);
} finally {
  await browser.close();
}
