  // ---------- Base64 binary decoders & math helpers ----------
  function decodeBase64Bytes(b64) {
    if (!b64) return new Uint8Array(0);
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return bytes;
  }

  function decodeFloat32(b64) {
    const bytes = decodeBase64Bytes(b64);
    return new Float32Array(bytes.buffer, bytes.byteOffset, Math.floor(bytes.byteLength / 4));
  }

  function decodeUint32(b64) {
    const bytes = decodeBase64Bytes(b64);
    return new Uint32Array(bytes.buffer, bytes.byteOffset, Math.floor(bytes.byteLength / 4));
  }

  function clamp(v, lo, hi) { return v < lo ? lo : (v > hi ? hi : v); }
  function expDampFactor(rate, dtSec) { return 1.0 - Math.exp(-rate * clamp(dtSec, 0.001, 0.1)); }

  function normalizeWheelDelta(e) {
    const raw = e.deltaMode === 1 ? e.deltaY * 16 : (e.deltaMode === 2 ? e.deltaY * 400 : e.deltaY);
    return clamp(raw, -260, 260);
  }

  function prefersReducedMotion() {
    return typeof window !== "undefined"
      && typeof window.matchMedia === "function"
      && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  }

  function normalizeThemeValue(raw) {
    const s = String(raw || "").trim().toLowerCase().replace(/_/g, "-");
    return (s === "iso-white" || s === "print" || s === "white" || s === "light")
      ? "iso_white"
      : "dark_blueprint";
  }

  function themeToAttr(theme) { return theme === "iso_white" ? "iso-white" : "dark-blueprint"; }

  function hexToRgb01(hex) {
    const n = parseInt((hex || "#38BDF8").replace("#", "").slice(0, 6), 16);
    return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
  }

  function materialTintRgb(matName, partIdx) {
    const m = (matName || "").toUpperCase();
    if (m.includes("BRONZE") || m.includes("BRASS") || m.includes("C932") || m.includes("CU")) return [0.85, 0.68, 0.36];
    if (m.includes("COPPER")) return [0.86, 0.52, 0.38];
    if (m.includes("ALU") || m.includes("6061") || m.includes("7075")) return [0.78, 0.84, 0.90];
    if (m.includes("STAINLESS") || m.includes("SS ") || m.includes("A2") || m.includes("316") || m.includes("304")) return [0.84, 0.87, 0.91];
    if (m.includes("STEEL") || m.includes("4140") || m.includes("IRON")) return [0.64, 0.70, 0.77];
    if (m.includes("PLASTIC") || m.includes("NYLON") || m.includes("POM") || m.includes("ABS")) return [0.58, 0.67, 0.74];
    if (m.includes("RUBBER") || m.includes("VITON") || m.includes("NITRILE")) return [0.34, 0.38, 0.43];
    const palette = [
      [0.76, 0.83, 0.90],
      [0.84, 0.74, 0.56],
      [0.67, 0.75, 0.83],
      [0.72, 0.82, 0.78],
      [0.80, 0.76, 0.86],
    ];
    return palette[partIdx % palette.length];
  }

  // ---------- Minimal 3D linear algebra (column-major Float32Array) ----------
  const Vec3 = {
    sub(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; },
    add(a, b) { return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]; },
    scale(a, s) { return [a[0] * s, a[1] * s, a[2] * s]; },
    dot(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; },
    cross(a, b) {
      return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
      ];
    },
    len(a) { return Math.hypot(a[0], a[1], a[2]); },
    norm(a) {
      const l = Math.hypot(a[0], a[1], a[2]);
      return l > 1e-9 ? [a[0] / l, a[1] / l, a[2] / l] : [0, 0, 1];
    },
  };

  function mat4LookAt(eye, target, up) {
    const z = Vec3.norm(Vec3.sub(eye, target));
    let x = Vec3.cross(up, z);
    if (Vec3.len(x) < 1e-6) x = Vec3.cross([0, 1, 0], z);
    x = Vec3.norm(x);
    const y = Vec3.cross(z, x);
    return new Float32Array([
      x[0], y[0], z[0], 0,
      x[1], y[1], z[1], 0,
      x[2], y[2], z[2], 0,
      -Vec3.dot(x, eye), -Vec3.dot(y, eye), -Vec3.dot(z, eye), 1,
    ]);
  }

  function mat4Perspective(fovRad, aspect, near, far) {
    const f = 1.0 / Math.tan(fovRad * 0.5);
    const nf = 1.0 / (near - far);
    return new Float32Array([
      f / aspect, 0, 0, 0,
      0, f, 0, 0,
      0, 0, (far + near) * nf, -1,
      0, 0, 2 * far * near * nf, 0,
    ]);
  }

  function mat4Ortho(halfW, halfH, near, far) {
    const nf = 1.0 / (near - far);
    return new Float32Array([
      1.0 / halfW, 0, 0, 0,
      0, 1.0 / halfH, 0, 0,
      0, 0, 2.0 * nf, 0,
      0, 0, (far + near) * nf, 1,
    ]);
  }

  function mat4Multiply(a, b) {
    const out = new Float32Array(16);
    for (let c = 0; c < 4; c++) {
      for (let r = 0; r < 4; r++) {
        out[c * 4 + r] =
          a[0 * 4 + r] * b[c * 4 + 0] +
          a[1 * 4 + r] * b[c * 4 + 1] +
          a[2 * 4 + r] * b[c * 4 + 2] +
          a[3 * 4 + r] * b[c * 4 + 3];
      }
    }
    return out;
  }

  const CAM_FOV_RAD = (32.0 * Math.PI) / 180.0;
  const CAM_HALF_TAN = Math.tan(CAM_FOV_RAD * 0.5);
  const ISO_AZIMUTH = Math.atan2(1.8, 1.2);
  const ISO_ELEVATION = Math.atan2(1.2, Math.hypot(1.2, 1.8));

  function getCameraBasis(cam) {
    const ce = Math.cos(cam.elevation);
    const se = Math.sin(cam.elevation);
    const ca = Math.cos(cam.azimuth);
    const sa = Math.sin(cam.azimuth);
    const eye = [
      cam.target[0] + cam.distance * ce * ca,
      cam.target[1] + cam.distance * ce * sa,
      cam.target[2] + cam.distance * se,
    ];
    const up = Math.abs(se) > 0.995
      ? [-ca * Math.sign(se), -sa * Math.sign(se), 0]
      : [0, 0, 1];
    const fwd = Vec3.norm(Vec3.sub(cam.target, eye));
    let right = Vec3.cross(fwd, up);
    if (Vec3.len(right) < 1e-6) right = Vec3.cross(fwd, [0, 1, 0]);
    right = Vec3.norm(right);
    const camUp = Vec3.cross(right, fwd);
    return { eye, target: cam.target, up, fwd, right, camUp };
  }

  function computeCameraMatrices(cam, sceneRadius, projection, width, height) {
    const aspect = Math.max(width, 1) / Math.max(height, 1);
    const { eye, target, up } = getCameraBasis(cam);
    const view = mat4LookAt(eye, target, up);
    const near = Math.max(sceneRadius * 0.01, cam.distance * 0.01);
    const far = Math.max(sceneRadius * 40.0, cam.distance * 10.0);
    const proj = projection === "ortho"
      ? mat4Ortho(cam.distance * CAM_HALF_TAN * aspect, cam.distance * CAM_HALF_TAN, near, far)
      : mat4Perspective(CAM_FOV_RAD, aspect, near, far);
    return { proj, view, eye };
  }

  function decodeSceneParts(rawParts) {
    return (rawParts || []).map((p, idx) => ({
      id: p.id,
      name: p.name || ("Part " + (idx + 1)),
      bom_item_no: p.bom_item_no,
      part_no: p.part_no || "",
      material: p.material || "STANDARD",
      qty: p.qty || 1,
      bbox_min: p.bbox_min || [-1, -1, -1],
      bbox_max: p.bbox_max || [1, 1, 1],
      center: p.center || [0, 0, 0],
      explode_vector: p.explode_vector || [0, 0, 0],
      triangle_count: p.triangle_count || 0,
      edge_segment_count: p.edge_segment_count || 0,
      positions: decodeFloat32(p.positions_b64),
      normals: decodeFloat32(p.normals_b64),
      indices: decodeUint32(p.indices_b64),
      edges: decodeFloat32(p.edges_b64),
      tint: materialTintRgb(p.material, idx),
    }));
  }
