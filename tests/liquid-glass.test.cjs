"use strict";

const {test} = require("node:test");
const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {profile, fillMap} = require("../webapp/static/liquid-glass.js");
const read = file => readFileSync(join(__dirname, "../webapp/static", file), "utf8");

function map(w, h, radii, depth) {
  const data = new Uint8ClampedArray(w * h * 4);
  fillMap(data, w, h, radii, depth);
  return (x, y) => Array.from(data.slice(4 * (y * w + x), 4 * (y * w + x + 1)));
}

test("lens has an inward falloff with a flat transparent core", () => {
  assert.equal(profile.at(-1), 0);
  assert.ok(profile[0] > .6);
  assert.ok(profile.every((v, i) => Number.isFinite(v) && v >= 0 && v <= 1 && (!i || profile[i-1] >= v)));
  const sample = map(366, 56, [28,28,28,28], 18);
  for (let y = 18; y < 38; y++) {
    for (let x = 28; x < 338; x++) assert.deepEqual(sample(x,y), [128,128,0,255]);
  }
  assert.ok(sample(183,0)[1] > sample(183,7)[1]);
  assert.equal(sample(183,0)[0], 128);
  assert.equal(sample(183,0)[2], 255);
});

test("dock, segment and round button bend symmetrically without colour fringes", () => {
  for (const [w,h,d] of [[366,58,18],[366,52,14],[44,44,12],[1337,65,18]]) {
    const sample = map(w, h, Array(4).fill(h/2), d);
    const mid = Math.floor(w/2);
    assert.equal(sample(mid,0)[1] + sample(mid,h-1)[1],255);
    const left = sample(2,Math.floor(h/2)), right = sample(w-3,Math.floor(h/2));
    assert.ok(left[0] > 128 && right[0] < 128);
    assert.equal(left[0]+right[0],255);
    assert.deepEqual(sample(0,0),[128,128,0,255]);
    const inset = Math.ceil(h*.15);
    const corner = sample(inset,inset);
    assert.ok(corner[0] > 128 && corner[1] > 128);
  }
});

test("full dock has square bottom corners and rounded top corners", () => {
  const sample = map(390,86,[18,18,0,0],18);
  assert.deepEqual(sample(0,0), [128,128,0,255]);
  assert.ok(sample(1,85)[1] < 128);
  assert.ok(sample(389,81)[0] < 128);
});

test("every optical surface uses the same sharp, displacement map", () => {
  const html = read("index.html");
  assert.equal((html.match(/\bliquid-glass-nav\b/g)||[]).length,8);
  assert.doesNotMatch(html, /glass-specular|studio-blur|data-glass-effect="blur"/);
  assert.doesNotMatch(read("styles.css")+read("flow.css"),/\bblur\s*\(|glass-specular/i);
  const source = read("liquid-glass.js");
  assert.doesNotMatch(source, /feGaussianBlur|feSpecularLighting|feBlend|\.getImageData\(|innerHTML/);
  assert.ok(html.indexOf('src="/static/liquid-glass.js') < html.indexOf('src="/static/app.js'));
  for (const id of ["lg-shape-0","lg-shape-1","lg-shape-2"]) assert.equal(html.split('id="'+id+'"').length,2);
});

test("a nested control bends only its lip, preserving the panel and text core", () => {
  const w=366, h=56, x=169, y=6;
  const data=new Uint8ClampedArray(w*h*4);
  fillMap(data,w,h,[28,28,28,28],18);
  const before=data.slice();
  fillMap(data,44,44,[22,22,22,22],10,{stride:w,offset:y*w+x,parentDepth:18});
  const pixel=(col,row)=>(row*w+col)*4;
  assert.equal(data[pixel(x,y+22)+2],255);
  assert.ok(data[pixel(x,y+22)]>128);
  assert.ok(data[pixel(x+43,y+22)]<128);
  for(const [col,row] of [[x,y],[x-1,y+22],[x+44,y+22],[x+22,y+22],[x,1],[x+10,h-1]]) {
    const i=pixel(col,row);
    assert.deepEqual(data.slice(i,i+4),before.slice(i,i+4));
  }
  const overlay=new Uint8ClampedArray(88*48*4);
  fillMap(overlay,88,48,[24,24,24,24],10,{parentDepth:18});
  assert.equal(overlay[3],0);
  assert.equal(overlay[(24*88+44)*4+3],0);
  assert.equal(overlay[24*88*4+3],255);
});
