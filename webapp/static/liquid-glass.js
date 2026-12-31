/* FStars Flow • Glass
 * The map is geometry only. Scroll, images and text remain live behind the
 * panel. Changes to optical strength only adjust the displacement scale.
 */
(() => {
  "use strict";

  const NS = "http://www.w3.org/2000/svg";
  const svg = (tag, attrs) => {
    const node = document.createElementNS(NS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
  };

  // Snell's law for rays through a rounded lip (air → glass, n=1.50).
  // Store the lateral travel for a unit thickness. The flat core has no slope.
  const profile = Float32Array.from({length: 257}, (_, i) => {
    const sine = (1 - i / 256) ** 1.5;
    const angle = Math.asin(sine);
    const travel = Math.tan(angle - Math.asin(sine / 1.5));
    return travel * (.6 + .4 * Math.cos(angle));
  });

  function fillMap(data, w, h, radii, depth) {
    const hw = w / 2, hh = h / 2;
    for (let y = 0, i = 0; y < h; y++) {
      const py = y + .5 - hh;
      for (let x = 0; x < w; x++, i += 4) {
        const px = x + .5 - hw;
        const r = radii[py < 0 ? (px < 0 ? 0 : 1) : (px < 0 ? 3 : 2)];
        const dx = Math.abs(px) - hw + r;
        const dy = Math.abs(py) - hh + r;
        let distance, nx = 0, ny = 0;
        if (dx > 0 && dy > 0) {
          const len = Math.hypot(dx, dy);
          distance = r - len;
          nx = Math.sign(px) * dx / len;
          ny = Math.sign(py) * dy / len;
        } else if (dx > dy) {
          distance = hw - Math.abs(px);
          nx = Math.sign(px);
        } else {
          distance = hh - Math.abs(py);
          ny = Math.sign(py);
        }
        const bend = distance >= 0 && distance < depth
          ? profile[Math.round(256 * distance / depth)] : 0;
        data[i] = Math.round(127.5 * (1 - nx * bend));
        data[i + 1] = Math.round(127.5 * (1 - ny * bend));
        // An 8-bit channel cannot encode exactly 0.5. Carry the rim mask in
        // blue so the core uses the original pixels even at maximum strength.
        data[i + 2] = Math.min(255, Math.round(bend * 4096));
        data[i + 3] = 255;
      }
    }
  }

  function geometry(panel) {
    const w = panel.offsetWidth, h = panel.offsetHeight;
    if (w < 8 || h < 8) return null;
    const css = getComputedStyle(panel);
    const limit = Math.min(w, h) / 2;
    const radii = ["TopLeft", "TopRight", "BottomRight", "BottomLeft"].map(corner => {
      const value = css["border" + corner + "Radius"];
      const n = parseFloat(value) || 0;
      return Math.min(limit, value.includes("%") ? n * limit / 50 : n);
    });
    const depth = Math.min(limit, parseFloat(css.getPropertyValue("--lens-depth")) || 18);
    return { w, h, radii, depth, key: [w, h, ...radii, depth].join("/") };
  }

  function createMap(shape) {
    const { w, h, radii, depth } = shape;
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("No canvas");
    const map = ctx.createImageData(w, h);
    fillMap(map.data, w, h, radii, depth);
    ctx.putImageData(map, 0, 0);
    return canvas.toDataURL("image/png");
  }

  // Only the live background vectors and already decoded product artwork are
  // sampled here. No cloned page, remote requests, or reads of canvas pixels.
  function artRenderer(render) {
    const art = Array.from(document.querySelectorAll(".ambient-canvas .figma-glass-obj"));
    const visible = new Set();
    const images = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (entry.isIntersecting) visible.add(entry.target);
        else visible.delete(entry.target);
      }
      render();
    });
    const track = img => {
      if (img.matches(".product-media img")) images.observe(img);
    };
    const loaded = e => { if (e.target instanceof HTMLImageElement) track(e.target); };
    Array.from(document.images).forEach(track);
    document.addEventListener("load", loaded, true);
    document.addEventListener("scroll", render, {capture: true, passive: true});
    function attach(panel) {
      const slot = document.createElement("span");
      slot.className = "lg-art";
      slot.setAttribute("aria-hidden", "true");
      const scene = document.createElement("span");
      const background = svg("svg", {width: "100%", height: "100%"});
      const refs = art.map((source, i) => {
        const use = svg("use", {href: "#lg-shape-" + i});
        background.append(use);
        return use;
      });
      const canvas = document.createElement("canvas");
      scene.append(background, canvas);
      slot.append(scene);
      panel.prepend(slot);
      return { slot, refs, canvas };
    }
    function snapshot() {
      const vectors = art.map(source => {
        const box = source.getBoundingClientRect();
        return {box, scale: box.width / source.viewBox.baseVal.width, opacity: getComputedStyle(source).opacity};
      });
      const pictures = [];
      for (const img of visible) {
        if (!img.isConnected) {
          visible.delete(img);
          images.unobserve(img);
        } else if (img.complete && img.naturalWidth) {
          pictures.push({img, box: img.getBoundingClientRect()});
        }
      }
      return (layer, rect) => {
        layer.refs.forEach((use, i) => {
          const {box, scale, opacity} = vectors[i];
          use.setAttribute("transform", "translate(" + (box.left - rect.left) + " " +
            (box.top - rect.top) + ") scale(" + scale + ")");
          use.setAttribute("opacity", opacity);
        });
        const canvas = layer.canvas;
        const w = Math.round(rect.width), h = Math.round(rect.height);
        if (canvas.width !== w || canvas.height !== h) {
          canvas.width = w;
          canvas.height = h;
        }
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        ctx.clearRect(0, 0, w, h);
        for (const {img, box} of pictures) {
          if (box.bottom <= rect.top || box.top >= rect.bottom || box.right <= rect.left || box.left >= rect.right) continue;
          const scale = Math.max(box.width / img.naturalWidth, box.height / img.naturalHeight);
          if (!scale) continue;
          const sw = box.width / scale, sh = box.height / scale;
          ctx.drawImage(img, (img.naturalWidth - sw) / 2, (img.naturalHeight - sh) / 2,
            sw, sh, box.left - rect.left, box.top - rect.top, box.width, box.height);
        }
      };
    }
    function stop() {
      images.disconnect();
      document.removeEventListener("load", loaded, true);
      document.removeEventListener("scroll", render, true);
    }
    return { attach, snapshot, stop };
  }

  function mount(onModeChange) {
    const root = document.documentElement;
    const defs = document.getElementById("liquid-glass-defs");
    const reduced = window.matchMedia?.("(prefers-reduced-transparency: reduce)");
    const panels = Array.from(document.querySelectorAll(".liquid-glass-nav"));
    const active = new Map();
    const supports = prop => window.CSS?.supports?.(prop, "url(#lg-probe)");
    // Some engines parse a URL backdrop filter but never composite it.
    const native = /Chrome\/|Chromium\//.test(navigator.userAgent) && supports("backdrop-filter");
    const art = (supports("filter") || supports("-webkit-filter")) && window.IntersectionObserver;
    let capable = defs && window.ResizeObserver && "scale" in svg("feDisplacementMap", {});
    let mode, preference, strength, frame, renderer;
    const schedule = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    const observer = capable ? new ResizeObserver(schedule) : null;

    function drop(panel) {
      const old = active.get(panel);
      if (!old) return;
      old.filter.remove();
      old.layer?.slot.remove();
      panel.style.removeProperty("--lg-filter");
      active.delete(panel);
    }

    function refresh(panel, shape, index) {
      if (!shape) return drop(panel);
      const {w, h, key, depth} = shape;
      let item = active.get(panel);
      if (item?.key !== key) {
        const url = createMap(shape);
        if (!url.startsWith("data:image/png")) throw new Error("Map unavailable");
        const id = "lg-filter-" + index;
        // Chromium resolves percentage feImage sizes against the zero-size
        // defs viewport in backdrop filters. Use the measured CSS pixels.
        const filter = svg("filter", {
          id, x: 0, y: 0, width: w, height: h, filterUnits: "userSpaceOnUse",
          primitiveUnits: "userSpaceOnUse", "color-interpolation-filters": "sRGB"
        });
        const map = svg("feImage", {class: "lg-map", href: url, x: 0, y: 0, width: w, height: h,
          preserveAspectRatio: "none", result: "map"});
        const lens = svg("feDisplacementMap", {class: "lg-lens", in: "SourceGraphic", in2: "map",
          xChannelSelector: "R", yChannelSelector: "G", result: "bent"});
        const mask = svg("feColorMatrix", {in: "map", type: "matrix", result: "rim",
          values: "0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 1 0 0"});
        const rim = svg("feComposite", {in: "bent", in2: "rim", operator: "in", result: "edge"});
        const composite = svg("feComposite", {in: "edge", in2: "SourceGraphic", operator: "over"});
        filter.append(map, lens, mask, rim, composite);
        const layer = item?.layer || renderer?.attach(panel);
        item?.filter.remove();
        defs.append(filter);
        item = { filter, lens, layer, key };
        active.set(panel, item);
        panel.style.setProperty("--lg-filter", "url(#" + id + ")");
      }
      const scale = String(2 * depth * strength / 100);
      if (item.lens.getAttribute("scale") !== scale) item.lens.setAttribute("scale", scale);
    }

    function update() {
      frame = 0;
      if (mode !== "refract" && mode !== "art") return;
      try {
        const shapes = panels.map(geometry);
        const paint = renderer?.snapshot();
        const rects = paint && panels.map(panel => panel.getBoundingClientRect());
        panels.forEach((panel, index) => {
          refresh(panel, shapes[index], index);
          const layer = active.get(panel)?.layer;
          if (layer && rects[index].bottom > 0 && rects[index].top < innerHeight) paint(layer, rects[index]);
        });
      } catch (error) {
        console.warn("Glass renderer disabled:", error.name);
        capable = false;
        configure(preference, strength);
      }
    }

    function configure(effect, value) {
      preference = effect;
      strength = value;
      const next = effect === "solid" || reduced?.matches ? "solid"
        : !capable ? "clear" : native ? "refract" : art ? "art" : "clear";
      if (next !== mode) {
        mode = next;
        observer?.disconnect();
        renderer?.stop();
        panels.forEach(drop);
        renderer = mode === "art" ? artRenderer(schedule) : null;
        root.dataset.lg = mode;
        onModeChange?.();
        if (mode === "refract" || mode === "art") panels.forEach(panel => observer.observe(panel));
      }
      if (mode === "refract" || mode === "art") schedule();
    }
    const changed = () => configure(preference, strength);
    reduced?.addEventListener?.("change", changed);
    window.addEventListener("resize", schedule, {passive: true});
    return {configure};
  }

  if (typeof module !== "undefined" && module.exports) module.exports = {fillMap, geometry, profile};
  else window.FStarsGlass = Object.freeze({mount});
})();
