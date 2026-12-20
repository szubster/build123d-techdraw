  // ---------- Shared 2D SVG viewBox & 3D Orbit Pan/Zoom Controllers ----------
  function pinchMetrics(pointerMap) {
    const pts = Array.from(pointerMap.values());
    const dx = pts[1].x - pts[0].x;
    const dy = pts[1].y - pts[0].y;
    return {
      midX: (pts[0].x + pts[1].x) * 0.5,
      midY: (pts[0].y + pts[1].y) * 0.5,
      dist: Math.hypot(dx, dy),
    };
  }

  function safeCapture(el, pointerId) {
    try { el.setPointerCapture(pointerId); } catch (_err) { /* synthetic pointer */ }
  }

  class SvgPanZoomController {
    #viewport;
    #readout;
    #onSchedule;
    #onPanningChange;
    #svgEl = null;
    #pointers = new Map();
    #pinch = null;
    #lastMoveTime = 0;
    baseW = 420;
    baseH = 297;
    vx = 0;
    vy = 0;
    scale = 1;
    targetVx = 0;
    targetVy = 0;
    targetScale = 1;
    velX = 0;
    velY = 0;
    vpW = 0;
    vpH = 0;
    fitted = false;
    animating = false;

    constructor(viewport, readout, { onSchedule, onPanningChange }) {
      this.#viewport = viewport;
      this.#readout = readout;
      this.#onSchedule = onSchedule;
      this.#onPanningChange = onPanningChange;
      this.#bind();
    }

    setSvg(svgEl, baseW, baseH) {
      this.#svgEl = svgEl;
      if (baseW > 0 && baseH > 0) {
        this.baseW = baseW;
        this.baseH = baseH;
      }
      this.fitted = false;
      this.fit(true);
    }

    clearPointers() {
      this.#pointers.clear();
      this.#pinch = null;
      this.#viewport.classList.remove("panning");
      this.#onPanningChange(false);
    }

    #fitParams(vpW, vpH) {
      const pad = 20;
      const scale = Math.max(0.15, Math.min((vpW - pad * 2) / this.baseW, (vpH - pad * 2) / this.baseH));
      return {
        scale,
        vx: (this.baseW - vpW / scale) * 0.5,
        vy: (this.baseH - vpH / scale) * 0.5,
      };
    }

    applyViewBox() {
      if (!this.#svgEl) return;
      const rect = this.#viewport.getBoundingClientRect();
      if (rect.width < 10 || rect.height < 10) return;
      this.vpW = rect.width;
      this.vpH = rect.height;
      const vw = rect.width / this.scale;
      const vh = rect.height / this.scale;
      this.#svgEl.setAttribute(
        "viewBox",
        `${this.vx.toFixed(4)} ${this.vy.toFixed(4)} ${vw.toFixed(4)} ${vh.toFixed(4)}`
      );
      this.#readout.textContent = Math.round(this.scale * 100) + "%";
    }

    handleResize() {
      if (!this.#svgEl) return;
      const rect = this.#viewport.getBoundingClientRect();
      if (rect.width < 10 || rect.height < 10) return;
      if (!this.fitted) { this.fit(true); return; }
      const prevW = this.vpW || rect.width;
      const prevH = this.vpH || rect.height;
      const cx = this.vx + (prevW / this.scale) * 0.5;
      const cy = this.vy + (prevH / this.scale) * 0.5;
      this.vx = cx - (rect.width / this.scale) * 0.5;
      this.vy = cy - (rect.height / this.scale) * 0.5;
      const tCx = this.targetVx + (prevW / this.targetScale) * 0.5;
      const tCy = this.targetVy + (prevH / this.targetScale) * 0.5;
      this.targetVx = tCx - (rect.width / this.targetScale) * 0.5;
      this.targetVy = tCy - (rect.height / this.targetScale) * 0.5;
      this.applyViewBox();
    }

    fit(immediate) {
      if (!this.#svgEl) return;
      const rect = this.#viewport.getBoundingClientRect();
      if (rect.width < 10 || rect.height < 10) return;
      const f = this.#fitParams(rect.width, rect.height);
      this.velX = this.velY = 0;
      this.fitted = true;
      this.targetVx = f.vx;
      this.targetVy = f.vy;
      this.targetScale = f.scale;
      if (immediate || prefersReducedMotion()) {
        this.vx = f.vx; this.vy = f.vy; this.scale = f.scale;
        this.animating = false;
        this.applyViewBox();
      } else {
        this.animating = true;
        this.#onSchedule();
      }
    }

    zoomAt(factor, clientX, clientY, immediate) {
      if (!this.#svgEl) return;
      if (!this.fitted) this.fit(true);
      const rect = this.#viewport.getBoundingClientRect();
      if (rect.width < 10 || rect.height < 10) return;
      const px = clientX - rect.left;
      const py = clientY - rect.top;
      const minScale = Math.max(0.12, this.#fitParams(Math.max(rect.width, 100), Math.max(rect.height, 100)).scale * 0.45);
      const baseScale = immediate ? this.scale : this.targetScale;
      const baseVx = immediate ? this.vx : this.targetVx;
      const baseVy = immediate ? this.vy : this.targetVy;
      const nextScale = clamp(baseScale * factor, minScale, 24.0);
      const nextVx = baseVx + px / baseScale - px / nextScale;
      const nextVy = baseVy + py / baseScale - py / nextScale;
      this.velX = this.velY = 0;
      this.targetScale = nextScale;
      this.targetVx = nextVx;
      this.targetVy = nextVy;
      if (immediate || prefersReducedMotion()) {
        this.scale = nextScale; this.vx = nextVx; this.vy = nextVy;
        this.animating = false;
        this.applyViewBox();
      } else {
        this.animating = true;
        this.#onSchedule();
      }
    }

    zoomCentered(factor) {
      const r = this.#viewport.getBoundingClientRect();
      this.zoomAt(factor, r.left + r.width * 0.5, r.top + r.height * 0.5, false);
    }

    screenToSheet(clientX, clientY) {
      const r = this.#viewport.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) return null;
      return { x: this.vx + (clientX - r.left) / this.scale, y: this.vy + (clientY - r.top) / this.scale };
    }

    step(dt) {
      if (this.animating) {
        const a = expDampFactor(18, dt);
        this.scale += (this.targetScale - this.scale) * a;
        this.vx += (this.targetVx - this.vx) * a;
        this.vy += (this.targetVy - this.vy) * a;
        const settled =
          Math.abs(this.targetScale - this.scale) < 1e-4 &&
          Math.abs(this.targetVx - this.vx) * this.scale < 0.2 &&
          Math.abs(this.targetVy - this.vy) * this.scale < 0.2;
        if (settled) {
          this.scale = this.targetScale; this.vx = this.targetVx; this.vy = this.targetVy;
          this.animating = false;
        }
        this.applyViewBox();
        return !settled;
      }
      if (Math.abs(this.velX) > 1e-3 || Math.abs(this.velY) > 1e-3) {
        this.vx += this.velX * dt;
        this.vy += this.velY * dt;
        this.targetVx = this.vx;
        this.targetVy = this.vy;
        const decay = Math.exp(-10 * clamp(dt, 0.001, 0.1));
        this.velX *= decay;
        this.velY *= decay;
        const active = Math.hypot(this.velX, this.velY) * this.scale >= 4.0;
        if (!active) { this.velX = this.velY = 0; }
        this.applyViewBox();
        return active;
      }
      return false;
    }

    #bind() {
      const vp = this.#viewport;
      vp.addEventListener("pointerdown", (e) => {
        if (e.pointerType === "mouse" && e.button !== 0) return;
        if (e.target && typeof e.target.closest === "function" && e.target.closest(".bom-balloon, .bom-row-hit")) return;
        this.velX = this.velY = 0;
        this.animating = false;
        this.targetVx = this.vx; this.targetVy = this.vy; this.targetScale = this.scale;
        this.#pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        this.#lastMoveTime = performance.now();
        this.#pinch = this.#pointers.size === 2 ? pinchMetrics(this.#pointers) : null;
        vp.classList.add("panning");
        this.#onPanningChange(true);
        safeCapture(vp, e.pointerId);
      });
      vp.addEventListener("pointermove", (e) => {
        const prev = this.#pointers.get(e.pointerId);
        if (!prev) return;
        const dx = e.clientX - prev.x;
        const dy = e.clientY - prev.y;
        prev.x = e.clientX; prev.y = e.clientY;
        const now = performance.now();
        if (this.#pointers.size === 1) {
          const dVx = -dx / this.scale;
          const dVy = -dy / this.scale;
          this.vx += dVx; this.vy += dVy;
          this.targetVx = this.vx; this.targetVy = this.vy;
          const dt = Math.max((now - this.#lastMoveTime) * 0.001, 0.004);
          if (dt < 0.12) {
            this.velX = this.velX * 0.45 + (dVx / dt) * 0.55;
            this.velY = this.velY * 0.45 + (dVy / dt) * 0.55;
          }
          this.#lastMoveTime = now;
          this.applyViewBox();
        } else if (this.#pointers.size === 2) {
          const next = pinchMetrics(this.#pointers);
          if (this.#pinch) {
            this.vx -= (next.midX - this.#pinch.midX) / this.scale;
            this.vy -= (next.midY - this.#pinch.midY) / this.scale;
            this.targetVx = this.vx; this.targetVy = this.vy;
            if (this.#pinch.dist > 8 && next.dist > 8) {
              this.zoomAt(next.dist / this.#pinch.dist, next.midX, next.midY, true);
            } else {
              this.applyViewBox();
            }
          }
          this.#pinch = next;
          this.velX = this.velY = 0;
        }
      });
      const endPointer = (e) => {
        if (!this.#pointers.has(e.pointerId)) return;
        const wasSingle = this.#pointers.size === 1;
        this.#pointers.delete(e.pointerId);
        this.#pinch = this.#pointers.size === 2 ? pinchMetrics(this.#pointers) : null;
        if (this.#pointers.size === 0) {
          vp.classList.remove("panning");
          this.#onPanningChange(false);
          const speedPx = Math.hypot(this.velX, this.velY) * this.scale;
          if (!wasSingle || (performance.now() - this.#lastMoveTime) > 80 || speedPx < 45 || prefersReducedMotion()) {
            this.velX = this.velY = 0;
          } else {
            this.#onSchedule();
          }
        }
      };
      vp.addEventListener("pointerup", endPointer);
      vp.addEventListener("pointercancel", endPointer);
      vp.addEventListener("lostpointercapture", endPointer);
      vp.addEventListener("wheel", (e) => {
        e.preventDefault();
        this.zoomAt(Math.exp(-normalizeWheelDelta(e) * 0.0022), e.clientX, e.clientY, false);
      }, { passive: false });
      vp.addEventListener("dblclick", () => this.fit(false));
      vp.addEventListener("keydown", (e) => {
        const stepMm = 48 / this.scale;
        if (e.key === "+" || e.key === "=") { e.preventDefault(); this.zoomCentered(1.25); }
        else if (e.key === "-") { e.preventDefault(); this.zoomCentered(0.8); }
        else if (e.key === "0") { e.preventDefault(); this.fit(false); }
        else if (e.key.startsWith("Arrow")) {
          e.preventDefault();
          this.targetVx += e.key === "ArrowLeft" ? -stepMm : (e.key === "ArrowRight" ? stepMm : 0);
          this.targetVy += e.key === "ArrowUp" ? -stepMm : (e.key === "ArrowDown" ? stepMm : 0);
          this.animating = true;
          this.#onSchedule();
        }
      });
    }
  }

  class OrbitCameraController {
    #onDirty;
    #onClickPick;
    #pointers = new Map();
    #pinch = null;
    #bounds = { center: [0, 0, 0], radius: 25 };
    cam = { azimuth: ISO_AZIMUTH, elevation: ISO_ELEVATION, distance: 88.75, target: [0, 0, 0], anim: null };
    target = { azimuth: ISO_AZIMUTH, elevation: ISO_ELEVATION, distance: 88.75, target: [0, 0, 0] };
    vel = { az: 0, el: 0 };

    constructor({ onDirty, onClickPick }) {
      this.#onDirty = onDirty;
      this.#onClickPick = onClickPick;
    }

    setBounds(bounds) {
      this.#bounds = bounds;
      const d = bounds.radius * 3.55;
      const c = bounds.center;
      this.cam.azimuth = this.target.azimuth = ISO_AZIMUTH;
      this.cam.elevation = this.target.elevation = ISO_ELEVATION;
      this.cam.distance = this.target.distance = d;
      this.cam.target = c.slice();
      this.target.target = c.slice();
      this.cam.anim = null;
      this.vel.az = this.vel.el = 0;
    }

    clearPointers() { this.#pointers.clear(); this.#pinch = null; }

    setPreset(preset, immediate) {
      const baseT = this.#bounds.center.slice();
      const d = this.#bounds.radius * 3.55;
      let az = ISO_AZIMUTH;
      let el = ISO_ELEVATION;
      if (preset === "front") { az = -Math.PI * 0.5; el = 0.0; }
      else if (preset === "right") { az = 0.0; el = 0.0; }
      else if (preset === "top") { az = -Math.PI * 0.5; el = Math.PI * 0.498; }
      this.vel.az = this.vel.el = 0;
      if (immediate || prefersReducedMotion()) {
        this.cam.anim = null;
        this.cam.azimuth = this.target.azimuth = az;
        this.cam.elevation = this.target.elevation = el;
        this.cam.distance = this.target.distance = d;
        this.cam.target = baseT.slice();
        this.target.target = baseT.slice();
        this.#onDirty();
        return;
      }
      const dAz = ((az - this.cam.azimuth + Math.PI) % (2 * Math.PI) + 2 * Math.PI) % (2 * Math.PI) - Math.PI;
      const finalAz = this.cam.azimuth + dAz;
      this.cam.anim = {
        startTime: performance.now(),
        duration: 320,
        from: { azimuth: this.cam.azimuth, elevation: this.cam.elevation, distance: this.cam.distance, target: this.cam.target.slice() },
        to: { azimuth: finalAz, elevation: el, distance: d, target: baseT.slice() },
      };
      this.target.azimuth = finalAz;
      this.target.elevation = el;
      this.target.distance = d;
      this.target.target = baseT.slice();
      this.#onDirty();
    }

    zoomAt(factor, clientX, clientY, targetEl) {
      this.cam.anim = null;
      this.vel.az = this.vel.el = 0;
      const prevDist = this.target.distance;
      const nextDist = clamp(prevDist * factor, this.#bounds.radius * 0.55, this.#bounds.radius * 18.0);
      const deltaD = prevDist - nextDist;
      if (targetEl && Math.abs(deltaD) > 1e-6) {
        const rect = targetEl.getBoundingClientRect();
        if (rect.width > 10 && rect.height > 10) {
          const nx = ((clientX - rect.left) / rect.width) * 2 - 1;
          const ny = 1 - ((clientY - rect.top) / rect.height) * 2;
          const aspect = rect.width / rect.height;
          const { right, camUp } = getCameraBasis(this.target);
          const deltaHalfH = deltaD * CAM_HALF_TAN;
          this.target.target = Vec3.add(
            this.target.target,
            Vec3.add(Vec3.scale(right, nx * deltaHalfH * aspect), Vec3.scale(camUp, ny * deltaHalfH))
          );
        }
      }
      this.target.distance = nextDist;
      if (prefersReducedMotion()) {
        this.cam.distance = nextDist;
        this.cam.target = this.target.target.slice();
      }
      this.#onDirty();
    }

    panPixels(dx, dy) {
      const { right, camUp } = getCameraBasis(this.target);
      const s = this.target.distance * 0.0014;
      this.target.target = Vec3.add(
        this.target.target,
        Vec3.add(Vec3.scale(right, -dx * s), Vec3.scale(camUp, dy * s))
      );
      if (prefersReducedMotion()) this.cam.target = this.target.target.slice();
      this.#onDirty();
    }

    bindElement(targetEl) {
      let mode = "none";
      let startX = 0;
      let startY = 0;
      let moved = false;
      let lastMoveTime = 0;

      targetEl.addEventListener("contextmenu", (e) => e.preventDefault());
      targetEl.addEventListener("pointerdown", (e) => {
        this.cam.anim = null;
        this.vel.az = this.vel.el = 0;
        this.#pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        lastMoveTime = performance.now();
        if (this.#pointers.size === 1) {
          startX = e.clientX; startY = e.clientY; moved = false;
          mode = (e.button === 2 || e.button === 1 || e.shiftKey) ? "pan" : "orbit";
        } else {
          mode = "pinch"; moved = true;
          this.#pinch = this.#pointers.size === 2 ? pinchMetrics(this.#pointers) : null;
        }
        safeCapture(targetEl, e.pointerId);
      });
      targetEl.addEventListener("pointermove", (e) => {
        const prev = this.#pointers.get(e.pointerId);
        if (!prev || mode === "none") return;
        const dx = e.clientX - prev.x;
        const dy = e.clientY - prev.y;
        prev.x = e.clientX; prev.y = e.clientY;
        const now = performance.now();
        if (this.#pointers.size === 2) {
          const next = pinchMetrics(this.#pointers);
          if (this.#pinch) {
            this.panPixels(next.midX - this.#pinch.midX, next.midY - this.#pinch.midY);
            if (this.#pinch.dist > 8 && next.dist > 8) {
              this.zoomAt(this.#pinch.dist / next.dist, next.midX, next.midY, targetEl);
            }
          }
          this.#pinch = next;
          return;
        }
        if (Math.hypot(e.clientX - startX, e.clientY - startY) > 4) moved = true;
        if (mode === "orbit") {
          const dAz = -dx * 0.008;
          const nextEl = clamp(this.target.elevation + dy * 0.008, -Math.PI * 0.495, Math.PI * 0.495);
          const dEl = nextEl - this.target.elevation;
          this.target.azimuth += dAz;
          this.target.elevation = nextEl;
          if (prefersReducedMotion()) {
            this.cam.azimuth = this.target.azimuth;
            this.cam.elevation = this.target.elevation;
          }
          const dt = Math.max((now - lastMoveTime) * 0.001, 0.004);
          if (dt < 0.12) {
            this.vel.az = this.vel.az * 0.45 + (dAz / dt) * 0.55;
            this.vel.el = this.vel.el * 0.45 + (dEl / dt) * 0.55;
          }
          lastMoveTime = now;
          this.#onDirty();
        } else if (mode === "pan") {
          this.panPixels(dx, dy);
        }
      });
      const endPointer = (e) => {
        if (!this.#pointers.has(e.pointerId)) return;
        const wasSingle = this.#pointers.size === 1;
        const wasClick = !moved && mode === "orbit" && wasSingle;
        const wasOrbit = mode === "orbit" && wasSingle;
        this.#pointers.delete(e.pointerId);
        this.#pinch = this.#pointers.size === 2 ? pinchMetrics(this.#pointers) : null;
        if (this.#pointers.size === 0) {
          mode = "none";
          const speed = Math.hypot(this.vel.az, this.vel.el);
          if (!wasOrbit || (performance.now() - lastMoveTime) > 80 || speed < 0.35 || prefersReducedMotion()) {
            this.vel.az = this.vel.el = 0;
          } else {
            this.#onDirty();
          }
          if (wasClick) this.#onClickPick(e.clientX, e.clientY);
        } else if (this.#pointers.size === 1) {
          mode = "orbit"; moved = true; this.vel.az = this.vel.el = 0;
        }
      };
      targetEl.addEventListener("pointerup", endPointer);
      targetEl.addEventListener("pointercancel", endPointer);
      targetEl.addEventListener("lostpointercapture", endPointer);
      targetEl.addEventListener("wheel", (e) => {
        e.preventDefault();
        this.zoomAt(Math.exp(normalizeWheelDelta(e) * 0.0018), e.clientX, e.clientY, targetEl);
      }, { passive: false });
      targetEl.addEventListener("dblclick", () => this.setPreset("reset", false));
    }

    step(now, dt) {
      let dirty = false;
      let keepRunning = false;
      if (this.cam.anim) {
        const t = Math.min(1.0, (now - this.cam.anim.startTime) / this.cam.anim.duration);
        const ease = 1.0 - Math.pow(1.0 - t, 3);
        const { from, to } = this.cam.anim;
        this.cam.azimuth = from.azimuth + (to.azimuth - from.azimuth) * ease;
        this.cam.elevation = from.elevation + (to.elevation - from.elevation) * ease;
        this.cam.distance = from.distance + (to.distance - from.distance) * ease;
        for (let i = 0; i < 3; i++) this.cam.target[i] = from.target[i] + (to.target[i] - from.target[i]) * ease;
        dirty = true;
        if (t >= 1.0) this.cam.anim = null;
        else keepRunning = true;
        return { dirty, keepRunning };
      }

      if (this.#pointers.size === 0 && (Math.abs(this.vel.az) > 1e-4 || Math.abs(this.vel.el) > 1e-4)) {
        this.target.azimuth += this.vel.az * dt;
        this.target.elevation = clamp(this.target.elevation + this.vel.el * dt, -Math.PI * 0.495, Math.PI * 0.495);
        const decay = Math.exp(-9 * clamp(dt, 0.001, 0.1));
        this.vel.az *= decay;
        this.vel.el *= decay;
        if (Math.hypot(this.vel.az, this.vel.el) < 0.02) this.vel.az = this.vel.el = 0;
        else keepRunning = true;
        dirty = true;
      }

      const ca = expDampFactor(20, dt);
      const dAz = this.target.azimuth - this.cam.azimuth;
      const dEl = this.target.elevation - this.cam.elevation;
      const dDist = this.target.distance - this.cam.distance;
      const dT = Vec3.sub(this.target.target, this.cam.target);
      const eps = this.#bounds.radius * 1e-4;
      const settled = Math.abs(dAz) < 1e-4 && Math.abs(dEl) < 1e-4 && Math.abs(dDist) < eps && Vec3.len(dT) < eps;
      if (!settled) {
        this.cam.azimuth += dAz * ca;
        this.cam.elevation += dEl * ca;
        this.cam.distance += dDist * ca;
        for (let i = 0; i < 3; i++) this.cam.target[i] += dT[i] * ca;
        dirty = true;
        keepRunning = true;
      } else if (dAz !== 0 || dEl !== 0 || dDist !== 0 || dT[0] !== 0 || dT[1] !== 0 || dT[2] !== 0) {
        this.cam.azimuth = this.target.azimuth;
        this.cam.elevation = this.target.elevation;
        this.cam.distance = this.target.distance;
        this.cam.target = this.target.target.slice();
        dirty = true;
      }
      return { dirty, keepRunning };
    }
  }
