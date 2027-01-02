// Use CHROME_BIN for local Chromium or pass --webkit for Playwright WebKit.
// All browser traffic is intercepted in memory, including the layout runner.
import { chromium, webkit } from "playwright-core";
import png from "pngjs";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
const read = path => readFileSync(fileURLToPath(new URL(path, import.meta.url)), "utf8");
const origin = "http://127.0.0.1:8799";
const files = new Map(["styles.css","flow.css","index.html","flow.js","app.js","liquid-glass.js"]
  .map(name=>["/static/"+name,read("../webapp/static/"+name)]));
files.set("/static/flow_layout.html",read("flow_layout.html"));
const useWebKit=process.argv.includes("--webkit");
const browser = useWebKit ? await webkit.launch() : await chromium.launch({executablePath:process.env.CHROME_BIN});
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
function compare(on, off, inner) {
  const a=png.PNG.sync.read(on), b=png.PNG.sync.read(off);
  assert.equal(a.width,b.width);
  assert.equal(a.height,b.height);
  let center=0, edges=0, peak=0;
  const columns=new Set();
  const rimPixels = inner.map(()=>0);
  for(let y=0;y<a.height;y++) for(let x=0;x<a.width;x++) {
    const i=4*(y*a.width+x);
    const diff=Math.abs(a.data[i]-b.data[i])+Math.abs(a.data[i+1]-b.data[i+1])+Math.abs(a.data[i+2]-b.data[i+2]);
    if(diff<30) continue;
    if(Math.min(y,a.height-1-y)<10) edges++;
    if(x>34 && x<a.width-34 && y>20 && y<a.height-21) {
      const edge=inner.findIndex(rect=>{
        const r=Math.min(rect.w,rect.h)/2;
        const dx=Math.max(0,Math.abs(x+.5-rect.x-rect.w/2)-rect.w/2+r);
        const dy=Math.max(0,Math.abs(y+.5-rect.y-rect.h/2)-rect.h/2+r);
        const inset=r-Math.hypot(dx,dy);
        return inset>=-1 && inset<=11;
      });
      if(edge>=0) rimPixels[edge]++;
      else {
        center++;
        columns.add(x);
        peak=Math.max(peak,diff);
      }
    }
  }
  console.log("Pixels differing by at least 30 RGB levels", {edges,center,peak,columns:columns.size});
  console.log("Inner lens pixels",JSON.stringify(rimPixels));
  if(!rimPixels.length || rimPixels.some(n=>n<8)) errors.push({rimPixels,reason:"Missing inner refraction"});
  if (edges<=100 || center>=12) errors.push({edges,center,reason:"Expected displaced edges and a sharp core"});
}
try {
  // Use the real navigation markup over a high-contrast optical chart.
  // Only test code substitutes the background, never an API or user session.
  const markup = files.get("/static/index.html")
    .replace(/<link[^>]*https:[^>]*>/g,"")
    .replace(/<script src="(?!\/static\/liquid-glass\.js)[^>]+><\/script>/g,"");
  files.set("/static/optics.html",markup);
  for(const mode of useWebKit ? ["art"] : ["refract","art"]) {
    const page=await pageFor(!useWebKit && mode==="art"?{userAgent:"Mozilla/5.0 AppleWebKit/605.1.15 Safari/605.1.15"}:{});
    await page.goto(origin+"/static/optics.html");
    await page.addStyleTag({content:`
      * {animation:none!important;transition:none!important}
      #app-loader,main {display:none!important}
      .ambient-canvas {background:repeating-linear-gradient(128deg,#fff 0 4px,#151515 4px 9px)!important}
      .ambient-canvas>* {visibility:hidden}
      .lg-art>span:first-child {background:repeating-linear-gradient(128deg,#fff 0 4px,#151515 4px 9px)!important}
      .lg-art svg {visibility:hidden}
    `});
    page.on("console",msg=>{ if (msg.type()==="warning") console.log(msg.text()); });
    const capabilities=await page.evaluate(async()=>{
      document.body.classList.remove("is-loading");
      window.lens=window.FStarsGlass.mount();
      window.lens.configure("liquid",84);
      await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
      return {
        renderer:document.documentElement.dataset.lg,
        maps:document.querySelectorAll(".lg-map").length,
        reduced:matchMedia("(prefers-reduced-transparency: reduce)").matches,
        svg:typeof SVGFEDisplacementMapElement, filter:CSS.supports("filter","url(#lg-probe)"),
      };
    });
    console.log("Renderer",JSON.stringify(capabilities));
    await page.waitForSelector("#lg-filter-0 .lg-map",{state:"attached",timeout:4000});
    assert.equal(await page.locator("html").getAttribute("data-lg"),mode);
    const bars=[".top-bar",".mobile-dock"].map(selector=>page.locator(selector));
    // A display:none sprite can leave the header with just the star's faint outline.
    const logo = png.PNG.sync.read(await page.locator(".brand-squircle svg").screenshot());
    let gold = 0;
    for (let i = 0; i < logo.data.length; i += 4) {
      const [r,g,b] = logo.data.subarray(i,i+3);
      if (r > 200 && g > 100 && g < 210 && b < 80) gold++;
    }
    console.log("Gold star pixels", gold);
    assert.ok(gold >= 140, "Missing filled FStars emblem");
    // Position the selection using the actual button geometry, without app startup.
    for(const index of [0,2,1]) {
      const position=await page.evaluate(async index=>{
        const pill=document.querySelector(".dock-glider");
        const btn=document.querySelectorAll(".dock-btn")[index];
        pill.style.transform="translate3d("+btn.offsetLeft+"px,0,0)";
        pill.style.width=btn.offsetWidth+"px";
        pill.classList.add("is-ready");
        window.lens.follow(pill);
        await new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)));
        const item=document.querySelector(".lg-selection");
        const box=pill.getBoundingClientRect(),host=pill.closest(".mobile-dock").getBoundingClientRect();
        return {position:box.left-host.left,lens:Number(item?.getAttribute("x")),count:document.querySelectorAll(".lg-selection").length};
      },index);
      assert.equal(position.count,1);
      assert.ok(Math.abs(position.position-position.lens)<.5);
    }
    const shots=[], controls=[];
    for (const bar of bars) {
      assert.equal(await bar.evaluate(el=>getComputedStyle(el).boxShadow),"none");
      controls.push(await bar.evaluate(el=>{
        const a=el.getBoundingClientRect();
        return Array.from(el.querySelectorAll(".top-utilities > button:not([hidden]), .dock-glider.is-ready")).map(btn=>{
          const b=btn.getBoundingClientRect();
          return {x:b.left-a.left,y:b.top-a.top,w:b.width,h:b.height};
        });
      }));
      const shot=await bar.screenshot();
      shots.push(shot);
    }
    const disable=await page.addStyleTag({content:".liquid-glass-nav{backdrop-filter:none!important}.lg-art>span{filter:none!important}"});
    for(let i=0;i<bars.length;i++) {
      console.log(mode,i===0?"header":"navbar");
      compare(shots[i],await bars[i].screenshot(),controls[i]);
    }
    await disable.evaluate(el=>el.remove());
    const changed=await page.evaluate(async()=>{
      const old=document.querySelector("#lg-filter-0 .lg-map");
      window.lens.configure("liquid",30);
      await new Promise(requestAnimationFrame);
      const same=old===document.querySelector("#lg-filter-0 .lg-map");
      const scale=+document.querySelector("#lg-filter-0 .lg-lens").getAttribute("scale");
      window.lens.configure("solid",30);
      return {same,scale,remaining:document.querySelectorAll("#liquid-glass-defs filter,.lg-art").length};
    });
    assert.deepEqual(changed,{same:true,scale:12.6,remaining:0});
    await page.close();
  }
  if(!useWebKit) {
    const app=await pageFor();
    await app.goto(origin+"/static/flow_layout.html");
    try {
      await app.waitForFunction(()=>document.querySelector("#status")?.textContent.includes("Completed"),null,{timeout:65000});
    } finally { console.log(await app.locator("#status").textContent()); }
    assert.equal(await app.title(),"FStars Flow 8/8");
    const frame=app.frames().find(f=>f.parentFrame());
    const summary=await frame.evaluate(async()=>{
      const $=s=>document.querySelector(s);
      const press=s=>$(s).click();
      const wait=()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(()=>resolve())));
      const bounds=s=>({width:$(s).offsetWidth,height:$(s).offsetHeight});
      const sizes=[".top-bar",".mobile-dock","#mobile-nft-switcher .segmented-control","#btn-back-top"]
        .map(s=>[Math.round(bounds(s).width),Math.round(bounds(s).height)]);
      press("#btn-quick-design");
      await wait();
      const slider=$("#studio-refraction");
      const initial=slider.value;
      slider.value="85";
      slider.dispatchEvent(new Event("input",{bubbles:true}));
      slider.dispatchEvent(new Event("change",{bubbles:true}));
      await wait();
      const scale=+$("#lg-filter-0 .lg-lens").getAttribute("scale");
      const saved=JSON.parse(localStorage.getItem("fstars_custom_v1"));
      press("#studio-glass-effect-tabs [data-glass-effect=solid]");
      await wait();
      const off=slider.disabled && !$("#liquid-glass-defs filter") && !$(".lg-art");
      press("#studio-glass-effect-tabs [data-glass-effect=liquid]");
      const modes=[];
      for (const key of ["full","icons","floating"]) {
        press("#studio-dock-tabs [data-dock-style="+key+"]");
        await new Promise(resolve=>setTimeout(resolve,350));
        await wait();
        const dock=$("#mobile-dock");
        const id=dock.style.getPropertyValue("--lg-filter").match(/lg-filter-\d+/)?.[0];
        const lens=id && document.getElementById(id);
        const selection=lens?.querySelector(".lg-selection");
        const pos=dock.querySelector(".dock-glider").getBoundingClientRect().left-dock.getBoundingClientRect().left;
        const valid=lens && +lens.getAttribute("width")===dock.offsetWidth && +lens.getAttribute("height")===dock.offsetHeight
          && selection && Math.abs(+selection.getAttribute("x")-pos)<=1;
        modes.push([key, !!valid, getComputedStyle(dock).borderBottomLeftRadius]);
      }
      return {sizes,initial,scale,saved:saved.refraction,off,modes,errs:window.testErrors};
    });
    console.log("Studio",JSON.stringify(summary));
    assert.equal(summary.initial,"84");
    assert.equal(summary.scale,35.7);
    assert.equal(summary.saved,85);
    assert.equal(summary.off,true);
    assert.equal(summary.modes.every(m=>m[1]),true);
    assert.equal(summary.modes[0][2],"0px");
    assert.deepEqual(summary.errs,[]);
    for (const [i,h] of [59,59,52,44].entries()) {
      assert.ok(Math.abs(summary.sizes[i][1]-h)<=1,"Control height "+i);
      if(i<3) assert.equal(summary.sizes[i][0],366);
    }
  }
  assert.deepEqual(errors,[]);
} finally {
  await browser.close();
}
