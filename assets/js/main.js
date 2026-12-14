/* ARStereo project page interactions. No build step, no dependencies. */
(function () {
  "use strict";
  const $ = (sel, root = document) => root.querySelector(sel);
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* Browsers never retry a failed image, so one dropped request would leave it
   * broken. Try again up to 4 times, waiting a little longer each time. */
  document.addEventListener("error", (e) => {
    const img = e.target;
    if (img.tagName !== "IMG") return;
    const failed = img.src;
    const url = new URL(failed);
    const tries = Number(url.searchParams.get("retry")) + 1;
    if (tries > 4) return;
    url.searchParams.set("retry", tries);
    setTimeout(() => { if (img.src === failed) img.src = url.href; }, 1000 * tries);
  }, true);

  /* ------------------------------------------------------------------
   * 1. Showcase videos (hero). Apple Vision Pro captures, zero-shot.
   * ------------------------------------------------------------------ */
  const SHOWCASE = [
    { id: "0147", label: "Mirror", caption: "ARStereo recovers the geometry of the mirror itself rather than the reflected scene." },
    { id: "0146", label: "Mirror, moving", caption: "Depth on the mirror surface stays stable as the viewpoint moves." },
    { id: "0145", label: "Glass", caption: "ARStereo estimates the glass surface itself, not the structure visible through it." },
    { id: "0082", label: "Glass door", caption: "Walking through a glass door, the prediction stays on the glass instead of the background." },
    { id: "0144", label: "Glass + mesh", caption: "The front face of the glass is recovered, not the wire mesh behind it." },
    { id: "0039", label: "Close range", caption: "Even at close range, the glass front surface remains clean." },
    { id: "0091", label: "Window", caption: "ARStereo keeps the window pane behind the bottles closed in most frames; WAFT-Stereo, PromptStereo and FoundationStereo see through it almost throughout." },
  ].map((c) => ({ ...c, src: `assets/dynamic/${c.id}.mp4`, thumb: `assets/dynamic/thumbs/${c.id}.jpg` }));

  function thumbButton(item, onClick) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "thumb";
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", "false");
    b.innerHTML = `<img src="${item.thumb}" alt="" loading="lazy"><span>${item.label}</span>`;
    b.title = item.label;
    b.addEventListener("click", onClick);
    return b;
  }

  function setActive(container, index) {
    [...container.children].forEach((el, k) => {
      el.classList.toggle("active", k === index);
      el.setAttribute("aria-selected", String(k === index));
    });
  }

  (function initShowcase() {
    const video = $("#showcase-video");
    const caption = $("#showcase-caption");
    const thumbs = $("#showcase-thumbs");
    if (!video || !thumbs) return;
    function show(i) {
      const c = SHOWCASE[i];
      video.src = c.src;
      if (reduceMotion) { video.removeAttribute("autoplay"); video.controls = true; }
      else video.play().catch(() => {});
      caption.textContent = c.caption;
      setActive(thumbs, i);
    }
    SHOWCASE.forEach((c, i) => thumbs.appendChild(thumbButton(c, () => show(i))));
    show(0);
  })();

  /* ------------------------------------------------------------------
   * 2. Result tables, rendered from tables.js (parsed from the paper).
   * ------------------------------------------------------------------ */
  const T = window.ARSTEREO_TABLES || {};
  const AN = ["All", "Noc"];
  const TABLES = [
    {
      key: "booster", label: "Booster (Q)",
      groups: ["RMSE", "EPE", "BP-3", "BP-4", "RICE"],
      note: "Booster at quarter resolution: indoor scenes rich in specular and transparent surfaces. RICE measures how much the prediction changes with illumination alone.",
    },
    {
      key: "kittiRefl", label: "KITTI 2012 · reflective",
      groups: ["RMSE", "EPE", "BP-3"],
      note: "Reflective regions of KITTI 2012 (car bodies, windows).",
    },
    {
      key: "standard", label: "KITTI & Middlebury",
      groups: ["KITTI 12", "KITTI 15", "Midd. 2021", "Midd. v3 (Q)"],
      note: "RMSE on conventional benchmarks. ARStereo ranks first on KITTI 2015 and Middlebury 2021, ties PromptStereo on KITTI 2012, and stays competitive on Middlebury v3, where S2M2 is best.",
    },
  ];

  function renderTable(def) {
    const rows = T[def.key] || [];
    const table = $("#result-table");
    let html = "<thead><tr><th rowspan=\"2\">Method</th>";
    def.groups.forEach((g) => { html += `<th class="grp" colspan="2">${g}</th>`; });
    html += "</tr><tr>";
    def.groups.forEach(() => { AN.forEach((a) => { html += `<th>${a}</th>`; }); });
    html += "</tr></thead><tbody>";
    rows.forEach((r) => {
      html += `<tr${r.ours ? " class=\"ours\"" : ""}><td>${r.ours ? "ARStereo (Ours)" : r.name}</td>`;
      r.vals.forEach(([v, rank], k) => {
        const cls = [rank ? `r${rank}` : "", k % 2 === 0 ? "split" : ""].filter(Boolean).join(" ");
        html += `<td${cls ? ` class="${cls}"` : ""}>${v}</td>`;
      });
      html += "</tr>";
    });
    html += "</tbody>";
    table.innerHTML = html;
    $("#table-note").textContent = def.note;
  }

  (function initTables() {
    const tabs = $("#table-tabs");
    if (!tabs || !T.booster) return;
    TABLES.forEach((def, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "tab";
      b.setAttribute("role", "tab");
      b.textContent = def.label;
      b.addEventListener("click", () => {
        [...tabs.children].forEach((t, k) => t.setAttribute("aria-selected", String(k === i)));
        renderTable(def);
      });
      tabs.appendChild(b);
    });
    tabs.firstElementChild.click();
  })();

  /* ------------------------------------------------------------------
   * 3. Headline numbers, computed from the same table data.
   * ------------------------------------------------------------------ */
  function compare(key, col) {
    const rows = T[key];
    const ours = rows.find((r) => r.ours);
    let best = null;
    rows.forEach((r) => {
      if (r.ours) return;
      const v = parseFloat(r.vals[col][0]);
      if (!best || v < best.v) best = { v, name: r.name };
    });
    const o = parseFloat(ours.vals[col][0]);
    return { o: ours.vals[col][0], best, pct: Math.round((1 - o / best.v) * 100), rank: ours.vals[col][1] };
  }

  (function initStats() {
    const box = $("#stat-tiles");
    if (!box || !T.booster) return;
    const rmse = compare("booster", 0);
    const rice = compare("booster", 8);
    const epe = compare("booster", 2);
    const k15 = compare("standard", 2);
    const m21 = compare("standard", 4);
    const tiles = [
      { num: rmse.o, unit: "px", what: "RMSE on Booster (All)", delta: `${rmse.pct}% lower than ${rmse.best.name} (${rmse.best.v.toFixed(2)})` },
      { num: rice.o, unit: "", what: "RICE on Booster: most consistent under changing light", delta: `${rice.pct}% lower than ${rice.best.name} (${rice.best.v.toFixed(2)})` },
      { num: epe.o, unit: "px", what: "EPE on Booster (All)", delta: `${epe.pct}% lower than ${epe.best.name} (${epe.best.v.toFixed(2)})` },
      { num: "1st", unit: "", what: "zero-shot RMSE on KITTI 2015 and Middlebury 2021", delta: `${k15.o} / ${m21.o} px (All)` },
    ];
    // Guard: the "1st" tile must stay true if the data changes.
    if (k15.rank !== 1 || m21.rank !== 1) tiles.pop();
    box.innerHTML = tiles.map((t) =>
      `<div class="stat"><div class="num">${t.num}${t.unit ? `<small>${t.unit}</small>` : ""}</div>` +
      `<div class="what">${t.what}</div><div class="delta">${t.delta}</div></div>`).join("");
  })();

  /* ------------------------------------------------------------------
   * 4. Booster scene tabs.
   * ------------------------------------------------------------------ */
  (function initBoosterTabs() {
    const tabs = $("#booster-tabs");
    const panels = document.querySelectorAll("#booster-panels .switch-panel");
    if (!tabs) return;
    tabs.querySelectorAll(".tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        tabs.querySelectorAll(".tab").forEach((b) => b.setAttribute("aria-selected", String(b === btn)));
        panels.forEach((p) => { p.hidden = p.dataset.key !== btn.dataset.target; });
      });
    });
  })();

  /* ------------------------------------------------------------------
   * 5. Interactive point clouds (viser playback), loaded on approach.
   *    Scenes: tools/viser_to_web.py -> assets/pointcloud/scenes/, rebuilt
   *    into .viser recordings by pointcloud.js.
   * ------------------------------------------------------------------ */
  const VISER_CLIENT = "viser-client/";
  const CAMERA = { position: "0,0,-5", lookAt: "0,0,0", up: "0,-1,0" };
  const SCENES = [
    { id: "0147", label: "Mirror" },
    { id: "0083", label: "Sofa" },
    { id: "0035", label: "Glass facade" },
    { id: "0146", label: "Mirror, moving" },
    { id: "0040", label: "Backlit glass" },
    { id: "0044", label: "Glass railing" },
    { id: "0082", label: "Glass door" },
    { id: "0088", label: "Bookshelves" },
    { id: "0089", label: "Display case" },
  ].map((s) => ({
    ...s,
    data: `assets/pointcloud/scenes/${s.id}`,
    thumb: `assets/pointcloud/thumbs/${s.id}.webp`,
    overlay: `assets/pointcloud/overlays/${s.id}.mp4`,
  }));

  (function initViewer() {
    const viewer = $("#viewer");
    const thumbs = $("#viewer-thumbs");
    const poster = $("#viewer-poster");
    const posterImg = $("#viewer-poster-img");
    const status = $("#viewer-status");
    const retry = $("#viewer-retry");
    const overlay = $("#viewer-overlay");
    if (!viewer || !SCENES.length) return;

    let current = 0;
    let started = false;
    let engaged = false; // the visitor has clicked into the viewer
    let job = null;
    let recording = null;

    function src() {
      const q = new URLSearchParams({
        playbackPath: recording,
        initialCameraPosition: CAMERA.position,
        initialCameraLookAt: CAMERA.lookAt,
        initialCameraUp: CAMERA.up,
        darkMode: "",
      });
      return `${VISER_CLIENT}#${q}`;
    }

    /* The viewer loads by itself, so it must not swallow the wheel while the
     * visitor is only scrolling past: zoom starts after a click inside. */
    function guardWheel(win) {
      win.addEventListener("pointerdown", () => { engaged = true; }, true);
      win.addEventListener("wheel", (e) => {
        if (!engaged && !e.ctrlKey) e.stopImmediatePropagation();
      }, { capture: true, passive: true });
    }
    viewer.addEventListener("pointerleave", () => { engaged = false; });

    async function load() {
      const s = SCENES[current];
      if (job) job.abort();
      job = new AbortController();
      const { signal } = job;

      viewer.querySelectorAll("iframe").forEach((f) => f.remove());
      if (recording) URL.revokeObjectURL(recording);
      recording = null;
      engaged = false;
      overlay.pause();
      overlay.hidden = true;
      poster.hidden = false;
      retry.hidden = true;
      status.textContent = "Loading 3D point clouds…";

      try {
        const blob = await PointCloud.load(s.data, signal);
        if (signal.aborted) return;
        recording = URL.createObjectURL(blob);
      } catch (e) {
        if (signal.aborted) return;
        console.error(e);
        status.textContent = "The 3D scene could not be loaded.";
        retry.hidden = false;
        return;
      }

      const iframe = document.createElement("iframe");
      iframe.title = `3D point cloud: ${s.label}`;
      iframe.allow = "fullscreen; xr-spatial-tracking";
      iframe.addEventListener("load", () => {
        guardWheel(iframe.contentWindow);
        poster.hidden = true;
        overlay.hidden = false;
        overlay.src = s.overlay;
        overlay.play().catch(() => {});
      });
      iframe.src = src();
      viewer.appendChild(iframe);
    }

    function select(i) {
      current = i;
      setActive(thumbs, i);
      posterImg.src = SCENES[i].thumb;
      if (started) load();
    }

    SCENES.forEach((s, i) => thumbs.appendChild(thumbButton(s, () => select(i))));
    retry.addEventListener("click", load);
    select(0);

    new IntersectionObserver((entries, io) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      io.disconnect();
      started = true;
      load();
    }, { rootMargin: "600px 0px" }).observe(viewer);
  })();

  /* ------------------------------------------------------------------
   * 6. Copy BibTeX.
   * ------------------------------------------------------------------ */
  (function initCopy() {
    const btn = $("#copy-bib");
    if (!btn) return;
    btn.addEventListener("click", async () => {
      const text = $("#bib-text").textContent;
      try {
        if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(text);
        else {
          const ta = document.createElement("textarea");
          ta.value = text; document.body.appendChild(ta); ta.select();
          document.execCommand("copy"); ta.remove();
        }
        btn.textContent = "Copied";
      } catch (e) {
        btn.textContent = "Copy failed";
      }
      setTimeout(() => { btn.textContent = "Copy"; }, 1400);
    });
  })();

  /* ------------------------------------------------------------------
   * 7. Scroll-spy for the nav.
   * ------------------------------------------------------------------ */
  (function initSpy() {
    const links = [...document.querySelectorAll(".nav-links a")];
    const map = new Map(links.map((a) => [a.getAttribute("href").slice(1), a]));
    const sections = [...map.keys()].map((id) => document.getElementById(id)).filter(Boolean);
    if (!("IntersectionObserver" in window)) return;
    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (!e.isIntersecting) return;
        links.forEach((a) => a.classList.toggle("active", a === map.get(e.target.id)));
      });
    }, { rootMargin: "-45% 0px -50% 0px" });
    sections.forEach((s) => io.observe(s));
  })();
})();
