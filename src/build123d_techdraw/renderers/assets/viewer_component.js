  // ---------- <techdraw-viewer> Custom Element ----------
  const TEMPLATE = document.createElement("template");
  TEMPLATE.innerHTML = `
    <div class="slot-sink" hidden aria-hidden="true">
      <slot name="scene"></slot>
      <slot name="sheet"></slot>
    </div>
    <div class="app-shell" part="shell">
      <header class="topbar" part="toolbar">
        <div class="brand-group">
          <span class="brand-mark" aria-hidden="true">
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8">
              <polygon points="12,2 21,7 21,17 12,22 3,17 3,7"/>
              <polyline points="3,7 12,12 21,7"/>
              <line x1="12" y1="12" x2="12" y2="22"/>
            </svg>
          </span>
          <div class="title-stack">
            <span class="doc-title" id="doc-title"></span>
            <span class="doc-meta">
              <span class="meta-pill" id="doc-no"></span>
              <span class="meta-sep">&middot;</span>
              <span id="sheet-dim-badge"></span>
            </span>
          </div>
        </div>
        <div class="toolbar-center">
          <div class="seg-group" role="group" aria-label="Workspace Layout">
            <button type="button" id="btn-layout-split" class="seg-btn active" data-layout="split">Sheet + 3D Dock</button>
            <button type="button" id="btn-layout-inspector" class="seg-btn" data-layout="inspector">Expanded 3D Inspector</button>
          </div>
          <div class="seg-group" role="group" aria-label="3D Shading Mode">
            <button type="button" class="seg-btn active" data-shading="blueprint" title="Gooch Blueprint Shading + Glowing Crease Edges">Blueprint</button>
            <button type="button" class="seg-btn" data-shading="iso" title="Clean Technical Illustration Shading + Ink Edges">ISO Shaded</button>
            <button type="button" class="seg-btn" data-shading="xray" title="Fresnel Translucent CAD X-Ray Inspection">X-Ray</button>
            <button type="button" class="seg-btn" data-shading="wireframe" title="3D Hidden-Line Technical Wireframe">Wireframe</button>
          </div>
        </div>
        <div class="toolbar-right">
          <button type="button" id="btn-theme-toggle" class="action-btn theme-btn" title="Switch synchronized 2D + 3D blueprint theme">
            <span class="theme-dot" aria-hidden="true"></span>
            <span id="theme-toggle-label">Dark Blueprint</span>
          </button>
        </div>
      </header>
      <div id="workspace" class="workspace layout-split" part="workspace">
        <section class="pane pane-2d" id="pane-2d" part="pane-2d" aria-label="2D Technical Blueprint Sheet">
          <div class="pane-hud hud-top-left">
            <span class="hud-badge">2D SHEET</span>
            <div class="mini-btn-group">
              <button type="button" id="btn-svg-zoom-in" class="mini-btn" title="Zoom in 2D sheet">+</button>
              <button type="button" id="btn-svg-zoom-out" class="mini-btn" title="Zoom out 2D sheet">&minus;</button>
              <button type="button" id="btn-svg-fit" class="mini-btn" title="Fit sheet to viewport">Fit</button>
            </div>
            <span id="svg-zoom-readout" class="hud-mono">100%</span>
          </div>
          <div class="svg-viewport" id="svg-viewport" tabindex="0" aria-label="2D drawing pan and zoom canvas">
            <div class="svg-stage" id="svg-stage"></div>
          </div>
        </section>
        <div class="split-divider" id="split-divider" role="separator" aria-orientation="vertical" aria-label="Resize panes"></div>
        <section class="pane pane-3d" id="pane-3d" part="pane-3d" aria-label="Interactive 3D CAD Viewport">
          <div class="viewport-3d-wrap" id="viewport-3d-wrap">
            <canvas id="cad-canvas" tabindex="0" aria-label="Interactive 3D CAD model canvas"></canvas>
            <div class="pane-hud hud-top-left">
              <span class="hud-badge hud-badge-accent">3D CAD</span>
              <div class="mini-btn-group" role="group" aria-label="Camera Presets">
                <button type="button" class="mini-btn" data-cam="iso">ISO</button>
                <button type="button" class="mini-btn" data-cam="front">FRONT</button>
                <button type="button" class="mini-btn" data-cam="top">TOP</button>
                <button type="button" class="mini-btn" data-cam="right">RIGHT</button>
                <button type="button" class="mini-btn" data-cam="reset">RESET</button>
              </div>
              <button type="button" id="btn-proj-toggle" class="mini-btn" title="Toggle Perspective / Orthographic projection">PERSP</button>
            </div>
            <div class="triad-box" aria-hidden="true">
              <canvas id="triad-canvas" width="72" height="72"></canvas>
            </div>
            <div class="pane-hud hud-bottom-left" id="hud-3d-status">
              <span id="hud-part-readout" class="hud-mono">Orbit: drag &middot; Pan: shift+drag &middot; Zoom: scroll</span>
            </div>
            <div class="webgl-fallback" id="webgl-fallback" hidden>
              <canvas id="fallback-2d-canvas"></canvas>
              <div class="fallback-banner" id="fallback-banner">
                <strong>WebGL2 Unavailable</strong> &mdash; Showing software 2D wireframe fallback. Open in a WebGL2-enabled browser for full shaded shaders &amp; live section cuts.
              </div>
            </div>
          </div>
          <aside class="inspector-panel" id="inspector-panel" part="inspector" aria-label="3D Inspector Controls">
            <div class="control-block">
              <div class="control-head">
                <span class="control-title">SECTION PLANE</span>
                <span id="section-readout" class="hud-mono">OFF</span>
              </div>
              <div class="section-row">
                <div class="mini-btn-group" role="group" aria-label="Section Plane Axis">
                  <button type="button" class="mini-btn active" data-sec-axis="off">OFF</button>
                  <button type="button" class="mini-btn" data-sec-axis="x">X</button>
                  <button type="button" class="mini-btn" data-sec-axis="y">Y</button>
                  <button type="button" class="mini-btn" data-sec-axis="z">Z</button>
                </div>
                <button type="button" id="btn-sec-flip" class="mini-btn" title="Flip section cut side" disabled>&plusmn; Flip</button>
              </div>
              <input type="range" id="slider-section" class="cad-slider" min="0" max="100" step="0.5" value="50" disabled aria-label="Section Plane Position">
            </div>
            <div class="control-block" id="explode-block">
              <div class="control-head">
                <span class="control-title">ASSEMBLY EXPLODE</span>
                <span id="explode-readout" class="hud-mono">0%</span>
              </div>
              <input type="range" id="slider-explode" class="cad-slider" min="0" max="100" step="1" value="0" aria-label="Assembly Explode Factor">
            </div>
            <div class="control-block parts-block">
              <div class="control-head">
                <span class="control-title">PARTS &amp; BOM <span id="parts-count-badge" class="count-badge">0</span></span>
                <div class="mini-btn-group">
                  <button type="button" id="btn-isolate-part" class="mini-btn" disabled title="Isolate selected part">Isolate</button>
                  <button type="button" id="btn-show-all" class="mini-btn" title="Show all parts and clear selection">All</button>
                </div>
              </div>
              <div class="parts-list" id="parts-list" role="listbox" aria-label="Assembly Parts List"></div>
            </div>
          </aside>
        </section>
      </div>
    </div>
  `;

  let sharedStyleSheet = null;
  function attachComponentStyles(shadowRoot) {
    if ("adoptedStyleSheets" in shadowRoot && typeof CSSStyleSheet === "function") {
      if (!sharedStyleSheet) {
        try {
          const sheet = new CSSStyleSheet();
          sheet.replaceSync(TECHDRAW_VIEWER_CSS);
          sharedStyleSheet = sheet;
        } catch (_err) { sharedStyleSheet = null; }
      }
      if (sharedStyleSheet) { shadowRoot.adoptedStyleSheets = [sharedStyleSheet]; return; }
    }
    const styleEl = document.createElement("style");
    styleEl.textContent = TECHDRAW_VIEWER_CSS;
    shadowRoot.prepend(styleEl);
  }

  class TechDrawViewerElement extends HTMLElement {
    static observedAttributes = ["theme", "layout", "shading", "drawing-title", "drawing-no", "sheet-size"];

    #internals = null;
    #els = {};
    #scene = {};
    #parts = [];
    #bounds = { min: [-10, -10, -10], max: [10, 10, 10], center: [0, 0, 0], radius: 25 };
    #state = {
      theme: "dark_blueprint",
      layout: "split",
      shadingMode: "blueprint",
      shadingManuallyLocked: false,
      projection: "persp",
      sectionAxis: "off",
      sectionNorm: 0.5,
      sectionFlip: false,
      explode: 0.0,
      hoveredPartId: -1,
      selectedPartId: -1,
      isolatedPartId: -1,
      hoveredBomItem: null,
      selectedBomItem: null,
      dirty: true,
    };
    #svgEl = null;
    #svgBalloonMap = new Map();
    #svgBomRowMap = new Map();
    #partRowEls = new Map();
    #renderer;
    #svgCtrl;
    #camCtrl;
    #rendererReady = false;
    #hydratedSceneNode = null;
    #hydratedSheetNode = null;
    #hashApplied = false;
    #rafId = 0;
    #lastFrameTime = 0;
    #resizeObserver = null;
    #onWindowResize = null;
    #reflecting = false;

    constructor() {
      super();
      if (typeof this.attachInternals === "function") {
        this.#internals = this.attachInternals();
        try {
          this.#internals.role = "region";
          this.#internals.ariaLabel = "Interactive technical drawing viewer";
        } catch (_err) { /* ARIA reflection unavailable */ }
      }
      const shadow = this.attachShadow({ mode: "open" });
      attachComponentStyles(shadow);
      shadow.append(TEMPLATE.content.cloneNode(true));
      this.#cacheElements(shadow);
      this.#renderer = new TechDrawWebGLRenderer(
        this.#els.canvas,
        this.#els.triadCanvas,
        this.#els.fallbackCanvas
      );
      this.#svgCtrl = new SvgPanZoomController(this.#els.svgViewport, this.#els.svgZoomReadout, {
        onSchedule: () => this.#scheduleFrame(),
        onPanningChange: (on) => this.#setCustomState("panning", on),
      });
      this.#camCtrl = new OrbitCameraController({
        onDirty: () => this.#markDirty(),
        onClickPick: (x, y) => {
          if (this.#renderer.hasWebGL2) {
            this.#toggleSelectByPart(this.#renderer.pickPartAtClient(x, y, this.#buildRenderContext()));
          }
        },
      });
      this.#camCtrl.bindElement(this.#els.canvas);
      this.#camCtrl.bindElement(this.#els.fallbackCanvas);
      this.#bindControls();
    }

    get theme() { return themeToAttr(this.#state.theme); }
    set theme(v) { this.setTheme(v); }
    get layout() { return this.#state.layout; }
    set layout(v) { this.setLayout(v); }
    get shading() { return this.#state.shadingMode; }
    set shading(v) { this.setShadingMode(v); }
    get drawingTitle() { return this.getAttribute("drawing-title") ?? ""; }
    set drawingTitle(v) { v ? this.setAttribute("drawing-title", String(v)) : this.removeAttribute("drawing-title"); }
    get drawingNo() { return this.getAttribute("drawing-no") ?? ""; }
    set drawingNo(v) { v ? this.setAttribute("drawing-no", String(v)) : this.removeAttribute("drawing-no"); }
    get sheetSize() { return this.getAttribute("sheet-size") ?? ""; }
    set sheetSize(v) { v ? this.setAttribute("sheet-size", String(v)) : this.removeAttribute("sheet-size"); }
    get scene() { return this.#scene; }
    get state() { return this.#state; }
    get hasWebGL2() { return this.#renderer.hasWebGL2; }

    #setCustomState(name, on) {
      const states = this.#internals && this.#internals.states;
      if (!states) return;
      try { on ? states.add(name) : states.delete(name); } catch (_err) { /* ignore */ }
    }

    #reflectAttr(name, value) {
      if (this.getAttribute(name) === value) return;
      this.#reflecting = true;
      try { this.setAttribute(name, value); } finally { this.#reflecting = false; }
    }

    #cacheElements(shadow) {
      const ids = {
        docTitle: "doc-title", docNo: "doc-no", sheetDimBadge: "sheet-dim-badge",
        workspace: "workspace", svgViewport: "svg-viewport", svgStage: "svg-stage",
        svgZoomReadout: "svg-zoom-readout", btnSvgIn: "btn-svg-zoom-in",
        btnSvgOut: "btn-svg-zoom-out", btnSvgFit: "btn-svg-fit", splitDivider: "split-divider",
        viewport3dWrap: "viewport-3d-wrap", canvas: "cad-canvas", triadCanvas: "triad-canvas",
        fallbackWrap: "webgl-fallback", fallbackCanvas: "fallback-2d-canvas",
        hudPartReadout: "hud-part-readout", partsList: "parts-list",
        partsCountBadge: "parts-count-badge", explodeSlider: "slider-explode",
        explodeReadout: "explode-readout", btnIsolate: "btn-isolate-part",
        btnShowAll: "btn-show-all", themeBtn: "btn-theme-toggle", themeLabel: "theme-toggle-label",
        projBtn: "btn-proj-toggle", secFlipBtn: "btn-sec-flip", secSlider: "slider-section",
        secReadout: "section-readout",
      };
      for (const [k, id] of Object.entries(ids)) this.#els[k] = shadow.getElementById(id);
      this.#els.shadingButtons = Array.from(shadow.querySelectorAll("[data-shading]"));
      this.#els.layoutButtons = Array.from(shadow.querySelectorAll("[data-layout]"));
      this.#els.secAxisButtons = Array.from(shadow.querySelectorAll("[data-sec-axis]"));
      this.#els.camButtons = Array.from(shadow.querySelectorAll("[data-cam]"));
      this.#els.sceneSlot = shadow.querySelector('slot[name="scene"]');
      this.#els.sheetSlot = shadow.querySelector('slot[name="sheet"]');
    }

    attributeChangedCallback(name, oldVal, newVal) {
      if (this.#reflecting || oldVal === newVal) return;
      if (name === "theme" && newVal !== null) this.setTheme(newVal, { emit: false });
      else if (name === "layout" && newVal !== null) this.setLayout(newVal, { emit: false });
      else if (name === "shading" && newVal !== null) {
        this.setShadingMode(newVal, { lock: newVal === "xray" || newVal === "wireframe" });
      }
      else if (name === "drawing-title" || name === "drawing-no" || name === "sheet-size") this.#syncHeaderMetadata();
    }

    connectedCallback() {
      if (!this.hasAttribute("role") && !(this.#internals && this.#internals.role)) {
        this.setAttribute("role", "region");
      }
      const initialLayout = this.getAttribute("layout");
      if (initialLayout) this.setLayout(initialLayout, { emit: false });
      this.#hydrateFromLightDom();
      this.#syncAttributesOnConnect();
      this.#ensureRenderer();
      if (!this.#hashApplied && this.hasAttribute("hash-state")) {
        this.#hashApplied = true;
        this.#applyInitialHash();
      }
      this.#attachResizeObserver();
      this.#resizeCanvases();
      if (this.#state.layout === "split" && !this.#svgCtrl.fitted) this.#svgCtrl.fit(true);
      else this.#svgCtrl.applyViewBox();
      this.#markDirty();
    }

    connectedMoveCallback() {
      this.#resizeCanvases();
      this.#svgCtrl.applyViewBox();
      this.#markDirty();
    }

    disconnectedCallback() {
      if (this.#rafId) { cancelAnimationFrame(this.#rafId); this.#rafId = 0; }
      if (this.#resizeObserver) { this.#resizeObserver.disconnect(); this.#resizeObserver = null; }
      if (this.#onWindowResize) { window.removeEventListener("resize", this.#onWindowResize); this.#onWindowResize = null; }
      this.#svgCtrl.clearPointers();
      this.#camCtrl.clearPointers();
      this.#renderer.dispose();
      this.#rendererReady = false;
      this.#setCustomState("webgl2", false);
      this.#setCustomState("fallback", false);
    }

    #syncAttributesOnConnect() {
      this.setTheme(this.getAttribute("theme") || this.#scene.initial_theme || "dark_blueprint", { emit: false });
      const layoutAttr = this.getAttribute("layout") || this.#scene.initial_layout;
      if (layoutAttr) this.setLayout(layoutAttr, { emit: false });
      const shadingAttr = this.getAttribute("shading");
      if (shadingAttr) {
        this.setShadingMode(shadingAttr, { lock: shadingAttr === "xray" || shadingAttr === "wireframe" });
      }
      this.#syncHeaderMetadata();
    }

    #syncHeaderMetadata() {
      const title = this.getAttribute("drawing-title") || this.#scene.title || "Interactive Blueprint";
      const drawingNo = this.getAttribute("drawing-no") || this.#scene.drawing_no || "DWG";
      const sheetW = Math.round(this.#scene.sheet_width_mm || this.#svgCtrl.baseW);
      const sheetH = Math.round(this.#scene.sheet_height_mm || this.#svgCtrl.baseH);
      this.#els.docTitle.textContent = title;
      this.#els.docNo.textContent = drawingNo;
      this.#els.sheetDimBadge.textContent = this.getAttribute("sheet-size") || (sheetW + " \u00d7 " + sheetH + " mm");
      if (this.#internals) {
        try { this.#internals.ariaLabel = title + " (" + drawingNo + ")"; } catch (_err) { /* ignore */ }
      }
    }

    #hydrateFromLightDom() {
      const scriptEl = this.querySelector('script[type="application/json"][slot="scene"]')
        || this.querySelector('script[type="application/json"]');
      if (scriptEl && scriptEl !== this.#hydratedSceneNode && scriptEl.textContent) {
        try {
          this.#loadSceneData(JSON.parse(scriptEl.textContent));
          this.#hydratedSceneNode = scriptEl;
        } catch (err) {
          console.error("Invalid <techdraw-viewer> scene JSON:", err);
        }
      }
      const tpl = this.querySelector('template[slot="sheet"]');
      const rawSvg = this.querySelector('svg[slot="sheet"]');
      const sheetNode = tpl || rawSvg;
      if (sheetNode && sheetNode !== this.#hydratedSheetNode) {
        const svg = tpl && tpl.content ? tpl.content.cloneNode(true).querySelector("svg") : (rawSvg ? rawSvg.cloneNode(true) : null);
        if (svg) {
          this.#mountSvgElement(svg);
          this.#hydratedSheetNode = sheetNode;
        }
      }
    }

    #loadSceneData(sceneData) {
      this.#scene = sceneData && typeof sceneData === "object" ? sceneData : {};
      this.#parts = decodeSceneParts(this.#scene.parts);
      this.#bounds = {
        min: this.#scene.bbox_min || [-10, -10, -10],
        max: this.#scene.bbox_max || [10, 10, 10],
        center: this.#scene.center || [0, 0, 0],
        radius: Math.max(this.#scene.radius || 25, 1.0),
      };
      this.#svgCtrl.baseW = this.#scene.sheet_width_mm || this.#svgCtrl.baseW;
      this.#svgCtrl.baseH = this.#scene.sheet_height_mm || this.#svgCtrl.baseH;
      this.#camCtrl.setBounds(this.#bounds);
      this.#state.selectedPartId = this.#state.hoveredPartId = this.#state.isolatedPartId = -1;
      this.#state.selectedBomItem = this.#state.hoveredBomItem = null;
      this.#populatePartsList();
      this.#updateSectionUI();
      this.#syncSelectionUI(false);
      this.#syncHeaderMetadata();
      if (this.#rendererReady) this.#renderer.uploadScene(this.#parts, this.#bounds);
      this.#markDirty();
    }

    #mountSvgElement(svgNode) {
      this.#els.svgStage.innerHTML = "";
      this.#svgBalloonMap.clear();
      this.#svgBomRowMap.clear();
      this.#svgEl = svgNode;
      let baseW = this.#svgCtrl.baseW;
      let baseH = this.#svgCtrl.baseH;
      const vb = svgNode.getAttribute("viewBox");
      if (vb) {
        const nums = vb.trim().split(/[\s,]+/).map(Number);
        if (nums.length === 4 && nums[2] > 0 && nums[3] > 0) { baseW = nums[2]; baseH = nums[3]; }
      }
      svgNode.removeAttribute("width");
      svgNode.removeAttribute("height");
      svgNode.setAttribute("preserveAspectRatio", "xMinYMin meet");
      this.#els.svgStage.appendChild(svgNode);
      this.#syncSvgThemeClass();
      this.#instrumentSvgBomElements();
      this.#svgCtrl.setSvg(svgNode, baseW, baseH);
      this.#updateSvgHighlights();
    }

    setScene(sceneData, svgMarkupOrElement) {
      this.#loadSceneData(sceneData);
      this.#hydratedSceneNode = Symbol("imperative");
      if (typeof svgMarkupOrElement === "string") {
        const tmp = document.createElement("template");
        tmp.innerHTML = svgMarkupOrElement.trim();
        const svg = tmp.content.querySelector("svg");
        if (svg) { this.#mountSvgElement(svg); this.#hydratedSheetNode = Symbol("imperative"); }
      } else if (svgMarkupOrElement instanceof SVGSVGElement) {
        this.#mountSvgElement(svgMarkupOrElement.cloneNode(true));
        this.#hydratedSheetNode = Symbol("imperative");
      }
      if (this.isConnected) {
        this.#ensureRenderer();
        this.#resizeCanvases();
        this.#markDirty();
      }
    }

    #ensureRenderer() {
      if (this.#rendererReady) return;
      const ok = this.#renderer.init(this.#parts, this.#bounds);
      this.#rendererReady = true;
      this.#els.fallbackWrap.hidden = ok;
      this.#setCustomState("webgl2", ok);
      this.#setCustomState("fallback", !ok);
    }

    #attachResizeObserver() {
      if (this.#resizeObserver) this.#resizeObserver.disconnect();
      const onResize = () => {
        this.#resizeCanvases();
        if (this.#state.layout === "split") this.#svgCtrl.handleResize();
      };
      if (typeof ResizeObserver !== "undefined") {
        this.#resizeObserver = new ResizeObserver(onResize);
        this.#resizeObserver.observe(this.#els.viewport3dWrap);
        this.#resizeObserver.observe(this.#els.svgViewport);
      } else {
        this.#onWindowResize = onResize;
        window.addEventListener("resize", onResize);
      }
    }

    // ---------- Public imperative API ----------
    setTheme(nextTheme, opts) {
      const normalized = normalizeThemeValue(nextTheme);
      const changed = this.#state.theme !== normalized;
      this.#state.theme = normalized;
      const isWhite = normalized === "iso_white";
      const attrVal = themeToAttr(normalized);
      this.#reflectAttr("theme", attrVal);
      if (this.hasAttribute("hash-state")) document.documentElement.setAttribute("data-theme", attrVal);
      this.#syncSvgThemeClass();
      this.#els.themeLabel.textContent = isWhite ? "ISO White" : "Dark Blueprint";
      if (!this.#state.shadingManuallyLocked) {
        this.#state.shadingMode = isWhite ? "iso" : "blueprint";
        this.#reflectAttr("shading", this.#state.shadingMode);
        this.#updateShadingButtons();
      }
      this.#markDirty();
      if (changed && (!opts || opts.emit !== false)) {
        this.dispatchEvent(new CustomEvent("td-theme-change", {
          bubbles: true, composed: true, detail: { theme: normalized, themeAttr: attrVal },
        }));
      }
    }

    setLayout(nextLayout, opts) {
      const normalized = nextLayout === "inspector" ? "inspector" : "split";
      const changed = this.#state.layout !== normalized;
      this.#state.layout = normalized;
      this.#reflectAttr("layout", normalized);
      this.#els.workspace.classList.toggle("layout-split", normalized === "split");
      this.#els.workspace.classList.toggle("layout-inspector", normalized === "inspector");
      this.#els.layoutButtons.forEach((b) => b.classList.toggle("active", b.getAttribute("data-layout") === normalized));
      if (this.isConnected) {
        requestAnimationFrame(() => {
          if (normalized === "split") this.#svgCtrl.handleResize();
          this.#resizeCanvases();
          this.#markDirty();
        });
      }
      if (changed && (!opts || opts.emit !== false)) {
        this.dispatchEvent(new CustomEvent("td-layout-change", {
          bubbles: true, composed: true, detail: { layout: normalized },
        }));
      }
    }

    setShadingMode(mode, opts) {
      if (mode !== "blueprint" && mode !== "iso" && mode !== "xray" && mode !== "wireframe") return;
      this.#state.shadingMode = mode;
      if (!opts || opts.lock !== false) this.#state.shadingManuallyLocked = true;
      this.#reflectAttr("shading", mode);
      this.#updateShadingButtons();
      this.#markDirty();
    }

    setSection(axis, norm, flip) {
      if (axis === "off" || axis === "x" || axis === "y" || axis === "z") this.#state.sectionAxis = axis;
      if (typeof norm === "number" && Number.isFinite(norm)) {
        this.#state.sectionNorm = clamp(norm, 0, 1);
        this.#els.secSlider.value = String(Math.round(this.#state.sectionNorm * 100));
      }
      if (typeof flip === "boolean") this.#state.sectionFlip = flip;
      this.#updateSectionUI();
    }

    setExplode(factor) {
      if (typeof factor !== "number" || !Number.isFinite(factor)) return;
      this.#state.explode = clamp(factor, 0, 1);
      const pct = Math.round(this.#state.explode * 100);
      this.#els.explodeSlider.value = String(pct);
      this.#els.explodeReadout.textContent = pct + "%";
      this.#markDirty();
    }

    fitSheet(immediate) { this.#svgCtrl.fit(Boolean(immediate)); }
    resetCamera() { this.#camCtrl.setPreset("reset", false); }
    setCameraPreset(preset, immediate) { this.#camCtrl.setPreset(preset, Boolean(immediate)); }
    screenToSheet(clientX, clientY) { return this.#svgCtrl.screenToSheet(clientX, clientY); }
    selectPart(partId) { this.#toggleSelectByPart(typeof partId === "number" ? partId : -1); }
    selectBomItem(itemNo) { Number.isFinite(itemNo) ? this.#toggleSelectByBom(itemNo) : this.clearSelection(); }

    clearSelection() {
      this.#state.selectedPartId = -1;
      this.#state.selectedBomItem = null;
      this.#state.isolatedPartId = -1;
      this.#syncSelectionUI(true);
    }

    #bindControls() {
      this.#els.sceneSlot.addEventListener("slotchange", () => this.#hydrateFromLightDom());
      this.#els.sheetSlot.addEventListener("slotchange", () => this.#hydrateFromLightDom());
      this.#els.btnSvgIn.addEventListener("click", () => this.#svgCtrl.zoomCentered(1.28));
      this.#els.btnSvgOut.addEventListener("click", () => this.#svgCtrl.zoomCentered(1 / 1.28));
      this.#els.btnSvgFit.addEventListener("click", () => this.fitSheet(false));
      this.#els.themeBtn.addEventListener("click", () => {
        this.setTheme(this.#state.theme === "dark_blueprint" ? "iso_white" : "dark_blueprint");
      });
      this.#els.shadingButtons.forEach((btn) => btn.addEventListener("click", () => {
        const mode = btn.getAttribute("data-shading");
        if (mode) this.setShadingMode(mode, { lock: mode === "xray" || mode === "wireframe" });
      }));
      this.#els.layoutButtons.forEach((btn) => btn.addEventListener("click", () => {
        const next = btn.getAttribute("data-layout");
        if (next) this.setLayout(next);
      }));
      this.#els.camButtons.forEach((btn) => btn.addEventListener("click", () => {
        this.setCameraPreset(btn.getAttribute("data-cam") || "iso");
      }));
      this.#els.projBtn.addEventListener("click", () => {
        this.#state.projection = this.#state.projection === "persp" ? "ortho" : "persp";
        this.#els.projBtn.textContent = this.#state.projection === "persp" ? "PERSP" : "ORTHO";
        this.#els.projBtn.classList.toggle("active", this.#state.projection === "ortho");
        this.#markDirty();
      });
      this.#els.secAxisButtons.forEach((btn) => btn.addEventListener("click", () => {
        this.#state.sectionAxis = btn.getAttribute("data-sec-axis") || "off";
        this.#updateSectionUI();
      }));
      this.#els.secFlipBtn.addEventListener("click", () => { this.#state.sectionFlip = !this.#state.sectionFlip; this.#updateSectionUI(); });
      this.#els.secSlider.addEventListener("input", () => { this.#state.sectionNorm = parseFloat(this.#els.secSlider.value) / 100.0; this.#updateSectionUI(); });
      this.#els.explodeSlider.addEventListener("input", () => this.setExplode(parseFloat(this.#els.explodeSlider.value) / 100.0));
      this.#els.btnIsolate.addEventListener("click", () => {
        if (this.#state.isolatedPartId >= 0) this.#state.isolatedPartId = -1;
        else if (this.#state.selectedPartId >= 0) this.#state.isolatedPartId = this.#state.selectedPartId;
        else if (this.#state.selectedBomItem !== null) {
          const first = this.#parts.find((p) => p.bom_item_no === this.#state.selectedBomItem);
          if (first) this.#state.isolatedPartId = first.id;
        }
        this.#syncSelectionUI(false);
      });
      this.#els.btnShowAll.addEventListener("click", () => this.clearSelection());

      const divider = this.#els.splitDivider;
      const ws = this.#els.workspace;
      let dragging = false;
      divider.addEventListener("pointerdown", (e) => {
        dragging = true;
        divider.classList.add("dragging");
        safeCapture(divider, e.pointerId);
      });
      divider.addEventListener("pointermove", (e) => {
        if (!dragging) return;
        const rect = ws.getBoundingClientRect();
        const pct = rect.width <= 900
          ? clamp(((e.clientY - rect.top) / Math.max(rect.height, 1)) * 100, 22, 78)
          : clamp(((e.clientX - rect.left) / Math.max(rect.width, 1)) * 100, 25, 78);
        ws.style.setProperty("--split-left", pct.toFixed(1) + "%");
        this.#resizeCanvases();
        this.#svgCtrl.handleResize();
        this.#markDirty();
      });
      const stopDrag = () => {
        if (!dragging) return;
        dragging = false;
        divider.classList.remove("dragging");
        this.#svgCtrl.handleResize();
      };
      divider.addEventListener("pointerup", stopDrag);
      divider.addEventListener("pointercancel", stopDrag);
    }

    // ---------- BOM & Selection Sync ----------
    #syncSvgThemeClass() {
      if (!this.#svgEl) return;
      const isWhite = this.#state.theme === "iso_white";
      this.#svgEl.classList.toggle("theme-iso-white", isWhite);
      this.#svgEl.classList.toggle("theme-dark-blueprint", !isWhite);
    }

    #updateShadingButtons() {
      this.#els.shadingButtons.forEach((b) => b.classList.toggle("active", b.getAttribute("data-shading") === this.#state.shadingMode));
    }

    #instrumentSvgBomElements() {
      const svgEl = this.#svgEl;
      if (!svgEl) return;
      svgEl.querySelectorAll("g.bom-balloon").forEach((g) => {
        const txt = g.querySelector("text.balloon-text");
        const itemNo = txt ? parseInt((txt.textContent || "").trim(), 10) : NaN;
        if (!Number.isFinite(itemNo)) return;
        g.setAttribute("data-bom-item", String(itemNo));
        if (!this.#svgBalloonMap.has(itemNo)) this.#svgBalloonMap.set(itemNo, []);
        this.#svgBalloonMap.get(itemNo).push(g);
        g.addEventListener("mouseenter", () => this.#setHoverByBom(itemNo));
        g.addEventListener("mouseleave", () => this.#setHoverByBom(null));
        g.addEventListener("click", (e) => { e.stopPropagation(); this.#toggleSelectByBom(itemNo); });
      });

      const bomTable = svgEl.querySelector("g.bom-table");
      if (!bomTable) return;
      const headerBg = bomTable.querySelector("rect.table-header-bg");
      const tableRect = bomTable.querySelector("rect.title-bg");
      const headerH = headerBg ? parseFloat(headerBg.getAttribute("height") || "5.5") : 5.5;
      const tableW = tableRect ? parseFloat(tableRect.getAttribute("width") || "175") : 175;
      const itemTexts = Array.from(bomTable.querySelectorAll('text[x="5"].tb-field-val-sm'));
      const rowH = itemTexts.length >= 2
        ? Math.abs(parseFloat(itemTexts[1].getAttribute("y") || "0") - parseFloat(itemTexts[0].getAttribute("y") || "0"))
        : 5.2;

      itemTexts.forEach((t, idx) => {
        const itemNo = parseInt((t.textContent || "").trim(), 10);
        if (!Number.isFinite(itemNo)) return;
        const rect = document.createElementNS(svgEl.namespaceURI, "rect");
        rect.setAttribute("x", "0");
        rect.setAttribute("y", (headerH + idx * rowH).toFixed(2));
        rect.setAttribute("width", tableW.toFixed(2));
        rect.setAttribute("height", rowH.toFixed(2));
        rect.setAttribute("class", "bom-row-hit");
        rect.setAttribute("data-bom-item", String(itemNo));
        bomTable.appendChild(rect);
        this.#svgBomRowMap.set(itemNo, rect);
        rect.addEventListener("mouseenter", () => this.#setHoverByBom(itemNo));
        rect.addEventListener("mouseleave", () => this.#setHoverByBom(null));
        rect.addEventListener("click", (e) => { e.stopPropagation(); this.#toggleSelectByBom(itemNo); });
      });
    }

    #updateSvgHighlights() {
      const activeBom = this.#state.hoveredBomItem !== null ? this.#state.hoveredBomItem : this.#state.selectedBomItem;
      this.#svgBalloonMap.forEach((els, itemNo) => {
        els.forEach((el) => {
          el.classList.toggle("is-highlighted", activeBom !== null && itemNo === activeBom);
          el.classList.toggle("is-dimmed", activeBom !== null && itemNo !== activeBom);
        });
      });
      this.#svgBomRowMap.forEach((rect, itemNo) => {
        rect.classList.toggle("is-highlighted", activeBom !== null && itemNo === activeBom);
      });
    }

    #partMatchesSelection = (p) =>
      (this.#state.selectedPartId >= 0 && p.id === this.#state.selectedPartId)
      || (this.#state.selectedBomItem !== null && p.bom_item_no === this.#state.selectedBomItem);

    #partMatchesHover = (p) =>
      (this.#state.hoveredPartId >= 0 && p.id === this.#state.hoveredPartId)
      || (this.#state.hoveredBomItem !== null && p.bom_item_no === this.#state.hoveredBomItem);

    #partIsVisible = (p) => {
      if (this.#state.isolatedPartId < 0) return true;
      const isoPart = this.#parts[this.#state.isolatedPartId];
      if (!isoPart) return true;
      return (isoPart.bom_item_no !== null && p.bom_item_no === isoPart.bom_item_no)
        || p.id === this.#state.isolatedPartId;
    };

    #syncSelectionUI(emitSelect) {
      this.#updateSvgHighlights();
      this.#setCustomState("isolated", this.#state.isolatedPartId >= 0);
      this.#partRowEls.forEach((rowEl, key) => {
        const sel = (key.type === "bom" && this.#state.selectedBomItem === key.val)
          || (key.type === "part" && this.#state.selectedPartId === key.val);
        rowEl.classList.toggle("is-selected", sel);
        rowEl.setAttribute("aria-selected", String(sel));
      });
      const hasSel = this.#state.selectedPartId >= 0 || this.#state.selectedBomItem !== null;
      this.#els.btnIsolate.disabled = !hasSel;
      this.#els.btnIsolate.classList.toggle("active", this.#state.isolatedPartId >= 0);
      this.#els.btnIsolate.textContent = this.#state.isolatedPartId >= 0 ? "Un-isolate" : "Isolate";

      const targetPart =
        (this.#state.hoveredPartId >= 0 && this.#parts[this.#state.hoveredPartId])
        || (this.#state.hoveredBomItem !== null && this.#parts.find((p) => p.bom_item_no === this.#state.hoveredBomItem))
        || (this.#state.selectedPartId >= 0 && this.#parts[this.#state.selectedPartId])
        || (this.#state.selectedBomItem !== null && this.#parts.find((p) => p.bom_item_no === this.#state.selectedBomItem))
        || null;
      if (targetPart) {
        const prefix = targetPart.bom_item_no !== null ? ("ITEM #" + targetPart.bom_item_no + " \u00b7 ") : "";
        this.#els.hudPartReadout.textContent = prefix + targetPart.name + " [" + targetPart.part_no + " \u00b7 " + targetPart.material + "]";
      } else {
        const totalTris = this.#parts.reduce((acc, p) => acc + p.triangle_count, 0);
        this.#els.hudPartReadout.textContent =
          this.#parts.length + (this.#parts.length === 1 ? " part" : " parts") +
          " \u00b7 " + totalTris.toLocaleString() + " tris \u00b7 Click part to highlight";
      }
      if (emitSelect) {
        const selPart = this.#state.selectedPartId >= 0 ? this.#parts[this.#state.selectedPartId] : null;
        this.dispatchEvent(new CustomEvent("td-select", {
          bubbles: true,
          composed: true,
          detail: {
            partId: this.#state.selectedPartId,
            bomItemNo: this.#state.selectedBomItem,
            part: selPart ? { id: selPart.id, name: selPart.name, part_no: selPart.part_no } : null,
          },
        }));
      }
      this.#markDirty();
    }

    #emitHoverEvent() {
      const p = this.#state.hoveredPartId >= 0
        ? this.#parts[this.#state.hoveredPartId]
        : (this.#state.hoveredBomItem !== null ? this.#parts.find((x) => x.bom_item_no === this.#state.hoveredBomItem) || null : null);
      this.dispatchEvent(new CustomEvent("td-hover", {
        bubbles: true,
        composed: true,
        detail: {
          partId: this.#state.hoveredPartId,
          bomItemNo: this.#state.hoveredBomItem,
          part: p ? { id: p.id, name: p.name, part_no: p.part_no } : null,
        },
      }));
    }

    #setHoverByPart(partId) {
      this.#state.hoveredPartId = partId;
      const p = partId >= 0 ? this.#parts[partId] : null;
      this.#state.hoveredBomItem = p && p.bom_item_no !== null ? p.bom_item_no : null;
      this.#syncSelectionUI(false);
      this.#emitHoverEvent();
    }

    #setHoverByBom(itemNo) {
      this.#state.hoveredBomItem = itemNo;
      this.#state.hoveredPartId = -1;
      this.#syncSelectionUI(false);
      this.#emitHoverEvent();
    }

    #toggleSelectByPart(partId) {
      if (partId < 0) { this.clearSelection(); return; }
      const p = this.#parts[partId];
      if (p && p.bom_item_no !== null) { this.#toggleSelectByBom(p.bom_item_no); return; }
      if (this.#state.selectedPartId === partId) {
        this.#state.selectedPartId = this.#state.isolatedPartId = -1;
      } else {
        this.#state.selectedPartId = partId;
        this.#state.selectedBomItem = null;
        if (this.#state.isolatedPartId >= 0) this.#state.isolatedPartId = partId;
      }
      this.#syncSelectionUI(true);
    }

    #toggleSelectByBom(itemNo) {
      if (this.#state.selectedBomItem === itemNo) {
        this.#state.selectedBomItem = null;
        this.#state.selectedPartId = this.#state.isolatedPartId = -1;
      } else {
        this.#state.selectedBomItem = itemNo;
        const first = this.#parts.find((p) => p.bom_item_no === itemNo);
        this.#state.selectedPartId = first ? first.id : -1;
        if (this.#state.isolatedPartId >= 0 && first) this.#state.isolatedPartId = first.id;
      }
      this.#syncSelectionUI(true);
    }

    #createPartRow(badge, name, sub, qty, onEnter, onLeave, onClick, bomItem) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "part-item";
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", "false");
      if (bomItem !== null) row.setAttribute("data-bom-item", String(bomItem));
      row.innerHTML =
        '<span class="part-badge"></span>' +
        '<span class="part-info"><span class="part-name"></span><span class="part-sub"></span></span>' +
        '<span class="part-qty"></span>';
      row.querySelector(".part-badge").textContent = String(badge);
      row.querySelector(".part-name").textContent = name;
      row.querySelector(".part-sub").textContent = sub;
      row.querySelector(".part-qty").textContent = "\u00d7" + qty;
      row.addEventListener("mouseenter", onEnter);
      row.addEventListener("mouseleave", onLeave);
      row.addEventListener("click", onClick);
      return row;
    }

    #populatePartsList() {
      const listEl = this.#els.partsList;
      listEl.innerHTML = "";
      this.#partRowEls.clear();
      const bomItems = this.#scene.bom_items || [];
      if (bomItems.length > 0) {
        this.#els.partsCountBadge.textContent = String(bomItems.length);
        bomItems.forEach((item) => {
          const row = this.#createPartRow(
            item.item_no, item.description, item.part_no + " \u00b7 " + item.material, item.qty,
            () => this.#setHoverByBom(item.item_no), () => this.#setHoverByBom(null),
            () => this.#toggleSelectByBom(item.item_no), item.item_no
          );
          listEl.appendChild(row);
          this.#partRowEls.set({ type: "bom", val: item.item_no }, row);
        });
      } else {
        this.#els.partsCountBadge.textContent = String(this.#parts.length);
        this.#parts.forEach((p, idx) => {
          const row = this.#createPartRow(
            idx + 1, p.name, p.part_no + " \u00b7 " + p.material, 1,
            () => this.#setHoverByPart(p.id), () => this.#setHoverByPart(-1),
            () => this.#toggleSelectByPart(p.id), null
          );
          listEl.appendChild(row);
          this.#partRowEls.set({ type: "part", val: p.id }, row);
        });
      }
      const singlePart = this.#parts.length <= 1;
      this.#els.explodeSlider.disabled = singlePart;
      this.#els.explodeReadout.textContent = singlePart ? "Single part" : (Math.round(this.#state.explode * 100) + "%");
    }

    #getSectionParams() {
      if (this.#state.sectionAxis === "off") return { enabled: 0, axisIdx: 2, normal: [0, 0, 1], offset: 0, coord: 0 };
      const axisIdx = this.#state.sectionAxis === "x" ? 0 : (this.#state.sectionAxis === "y" ? 1 : 2);
      const pad = Math.max((this.#bounds.max[axisIdx] - this.#bounds.min[axisIdx]) * 0.06, 0.5);
      const coord = (this.#bounds.min[axisIdx] - pad) + (this.#bounds.max[axisIdx] - this.#bounds.min[axisIdx] + 2 * pad) * this.#state.sectionNorm;
      const sign = this.#state.sectionFlip ? -1.0 : 1.0;
      const normal = [axisIdx === 0 ? sign : 0, axisIdx === 1 ? sign : 0, axisIdx === 2 ? sign : 0];
      return { enabled: 1, axisIdx, normal, offset: sign * coord, coord };
    }

    #updateSectionUI() {
      const isOff = this.#state.sectionAxis === "off";
      this.#els.secAxisButtons.forEach((b) => b.classList.toggle("active", b.getAttribute("data-sec-axis") === this.#state.sectionAxis));
      this.#els.secSlider.disabled = isOff;
      this.#els.secFlipBtn.disabled = isOff;
      this.#els.secFlipBtn.classList.toggle("active", !isOff && this.#state.sectionFlip);
      if (isOff) {
        this.#els.secReadout.textContent = "OFF";
      } else {
        const sp = this.#getSectionParams();
        this.#els.secReadout.textContent =
          this.#state.sectionAxis.toUpperCase() + " = " + (sp.coord >= 0 ? "+" : "") + sp.coord.toFixed(1) + " mm";
      }
      this.#markDirty();
    }

    #resizeCanvases() {
      const rect = this.#els.viewport3dWrap.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      if (this.#renderer.resize(rect.width, rect.height, dpr)) this.#markDirty();
    }

    #buildRenderContext() {
      return {
        state: this.#state,
        cam: this.#camCtrl.cam,
        bounds: this.#bounds,
        parts: this.#parts,
        themeTokens: (this.#scene.themes && this.#scene.themes[this.#state.theme]) || {},
        section: this.#getSectionParams(),
        partIsVisible: this.#partIsVisible,
        partMatchesSelection: this.#partMatchesSelection,
        partMatchesHover: this.#partMatchesHover,
      };
    }

    #markDirty() { this.#state.dirty = true; this.#scheduleFrame(); }

    #scheduleFrame() {
      if (this.#rafId || !this.isConnected) return;
      this.#lastFrameTime = performance.now();
      this.#rafId = requestAnimationFrame(this.#onFrame);
    }

    #onFrame = (now) => {
      this.#rafId = 0;
      const dt = Math.max((now - this.#lastFrameTime) * 0.001, 0.001);
      this.#lastFrameTime = now;
      const svgRunning = this.#svgCtrl.step(dt);
      const camRes = this.#camCtrl.step(now, dt);
      if (camRes.dirty) this.#state.dirty = true;
      if (this.#state.dirty) {
        this.#state.dirty = false;
        this.#renderer.render(this.#buildRenderContext());
      }
      if ((svgRunning || camRes.keepRunning) && this.isConnected) {
        this.#rafId = requestAnimationFrame(this.#onFrame);
      }
    };

    #applyInitialHash() {
      const raw = (window.location.hash || "").replace(/^#/, "");
      if (!raw) return;
      const params = new URLSearchParams(raw);
      const t = params.get("theme");
      if (t === "iso_white" || t === "dark_blueprint" || t === "iso-white" || t === "dark-blueprint") this.setTheme(t, { emit: false });
      const l = params.get("layout");
      if (l === "split" || l === "inspector") this.setLayout(l, { emit: false });
      const m = params.get("mode");
      if (m === "blueprint" || m === "iso" || m === "xray" || m === "wireframe") this.setShadingMode(m);
      const c = params.get("cam");
      if (c === "iso" || c === "front" || c === "top" || c === "right") this.setCameraPreset(c, true);
      const sec = params.get("section");
      if (sec) {
        const [ax, pctStr, flipStr] = sec.split(":");
        if (ax === "x" || ax === "y" || ax === "z") {
          const pct = parseFloat(pctStr);
          this.setSection(ax, Number.isFinite(pct) ? clamp(pct / 100, 0, 1) : this.#state.sectionNorm, flipStr === "flip");
        }
      }
      const ex = params.get("explode");
      if (ex !== null) {
        const pct = parseFloat(ex);
        if (Number.isFinite(pct)) this.setExplode(clamp(pct / 100, 0, 1));
      }
      const sel = params.get("select");
      if (sel !== null) {
        const itemNo = parseInt(sel, 10);
        if (Number.isFinite(itemNo)) this.#toggleSelectByBom(itemNo);
      }
    }
  }

  if (typeof customElements !== "undefined" && !customElements.get("techdraw-viewer")) {
    customElements.define("techdraw-viewer", TechDrawViewerElement);
  }
