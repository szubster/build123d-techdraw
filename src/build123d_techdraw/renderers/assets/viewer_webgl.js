  // ---------- GLSL 300 es Shaders & Per-Instance WebGL2 Renderer ----------
  const SOLID_VS = `#version 300 es
precision highp float;
layout(location = 0) in vec3 aPosition;
layout(location = 1) in vec3 aNormal;

uniform mat4 uProj;
uniform mat4 uView;
uniform vec3 uPartOffset;

out vec3 vWorldPos;
out vec3 vNormal;

void main() {
  vec3 worldPos = aPosition + uPartOffset;
  vWorldPos = worldPos;
  vNormal = aNormal;
  gl_Position = uProj * uView * vec4(worldPos, 1.0);
}
`;

  const SOLID_FS = `#version 300 es
precision highp float;

in vec3 vWorldPos;
in vec3 vNormal;

uniform int uShadingMode;
uniform int uTheme;
uniform int uPartId;
uniform vec3 uCameraPos;
uniform vec3 uBaseTint;
uniform vec3 uBgColor;
uniform vec3 uAccentColor;
uniform vec3 uSectionColor;
uniform vec3 uHatchColor;
uniform float uHighlight;
uniform float uDimmed;
uniform float uClipEnabled;
uniform vec3 uClipNormal;
uniform float uClipOffset;
uniform int uClipAxis;
uniform float uHatchPitch;

out vec4 fragColor;

void main() {
  float clipDist = dot(vWorldPos, uClipNormal) - uClipOffset;
  if (uClipEnabled > 0.5 && clipDist > 0.0) {
    discard;
  }

  // Interior section cut-cap back-face procedural 45-deg ISO hatching
  if (uClipEnabled > 0.5 && !gl_FrontFacing) {
    vec2 cutUv = (uClipAxis == 0) ? vWorldPos.yz : ((uClipAxis == 1) ? vWorldPos.xz : vWorldPos.xy);
    float hatchSign = (mod(float(uPartId), 2.0) < 0.5) ? 1.0 : -1.0;
    float pitch = max(uHatchPitch, 0.25);
    float coord = (cutUv.x + hatchSign * cutUv.y) / pitch;
    float fw = max(fwidth(coord), 0.03);
    float stripe = abs(fract(coord + 0.5) - 0.5);
    float lineMask = 1.0 - smoothstep(0.065, 0.065 + fw * 1.35, stripe);

    vec3 capBase = (uTheme == 0)
      ? mix(vec3(0.06, 0.14, 0.25), uBaseTint * 0.26, 0.35)
      : mix(vec3(0.89, 0.92, 0.96), uBaseTint * 0.92, 0.25);
    vec3 hatchInk = (uTheme == 0) ? mix(uHatchColor, uSectionColor, 0.35) : mix(uHatchColor, uSectionColor, 0.25);
    vec3 col = mix(capBase, hatchInk, lineMask * 0.85);
    float cutRim = 1.0 - smoothstep(0.0, pitch * 0.45, abs(clipDist));
    col = mix(col, uSectionColor, cutRim * 0.35);
    if (uHighlight > 0.1) {
      col = mix(col, uSectionColor, uHighlight * 0.42);
    }
    fragColor = vec4(col, 1.0);
    return;
  }

  // Wireframe / Hidden-Line mode depth-prepass fill
  if (uShadingMode == 3) {
    fragColor = vec4(uBgColor, 1.0);
    return;
  }

  vec3 N = normalize(gl_FrontFacing ? vNormal : -vNormal);
  vec3 V = normalize(uCameraPos - vWorldPos);
  vec3 L1 = normalize(vec3(0.55, 0.35, 0.76));
  vec3 L2 = normalize(vec3(-0.62, -0.48, 0.38));

  float ndotl1 = dot(N, L1);
  float ndotl2 = max(dot(N, L2), 0.0);
  float ndotv = max(abs(dot(N, V)), 0.0);
  float fresnel = pow(1.0 - ndotv, 2.4);

  vec3 H = normalize(L1 + V);
  float spec = pow(max(dot(N, H), 0.0), 36.0);

  vec3 col = vec3(0.5);
  float alpha = 1.0;

  if (uShadingMode == 0) {
    // Blueprint Technical: Gooch-inspired deep navy-to-cyan shading + rim silhouette
    float goochT = 0.5 + 0.5 * ndotl1;
    vec3 coolCol = mix(vec3(0.045, 0.115, 0.220), uBaseTint * 0.22, 0.25);
    vec3 warmCol = mix(vec3(0.145, 0.355, 0.560), uBaseTint * 0.58, 0.30);
    col = mix(coolCol, warmCol, goochT);
    col += vec3(0.04, 0.11, 0.19) * ndotl2;
    col += uAccentColor * (fresnel * 0.48 + spec * 0.28);
  } else if (uShadingMode == 1) {
    // ISO Shaded + Edges: Cool-warm technical illustration shading
    float goochT = 0.5 + 0.5 * ndotl1;
    vec3 coolCol = mix(vec3(0.52, 0.61, 0.72), uBaseTint * 0.66, 0.48);
    vec3 warmCol = mix(vec3(0.97, 0.98, 0.99), uBaseTint * 1.06, 0.36);
    col = mix(coolCol, warmCol, goochT);
    col += vec3(0.08, 0.10, 0.13) * ndotl2;
    col += vec3(0.95, 0.98, 1.0) * (spec * 0.24 + fresnel * 0.10);
  } else {
    // X-Ray / Phantom: Fresnel translucent CAD inspection
    vec3 baseX = (uTheme == 0) ? mix(uAccentColor, uBaseTint, 0.3) : mix(vec3(0.05, 0.38, 0.72), uBaseTint * 0.5, 0.25);
    col = baseX * (0.42 + 0.58 * fresnel) + vec3(0.45, 0.78, 1.0) * (spec * 0.35);
    alpha = clamp(0.10 + 0.62 * pow(1.0 - ndotv, 1.85), 0.10, 0.78);
  }

  if (uDimmed > 0.5) {
    float luma = dot(col, vec3(0.299, 0.587, 0.114));
    col = mix(col, mix(vec3(luma), uBgColor, 0.38), 0.55);
    alpha *= 0.65;
  }
  if (uHighlight > 0.05) {
    vec3 hiCol = (uHighlight > 0.75) ? uSectionColor : uAccentColor;
    col = mix(col, hiCol, uHighlight * 0.38) + hiCol * (fresnel * 0.45 * uHighlight);
    if (uShadingMode == 2) alpha = min(0.92, alpha + 0.24 * uHighlight);
  }

  fragColor = vec4(col, alpha);
}
`;

  const EDGE_VS = `#version 300 es
precision highp float;
layout(location = 0) in vec3 aPosition;

uniform mat4 uProj;
uniform mat4 uView;
uniform vec3 uPartOffset;
uniform float uDepthBias;

out vec3 vWorldPos;

void main() {
  vec3 worldPos = aPosition + uPartOffset;
  vWorldPos = worldPos;
  vec4 clip = uProj * uView * vec4(worldPos, 1.0);
  clip.z -= uDepthBias * clip.w;
  gl_Position = clip;
}
`;

  const EDGE_FS = `#version 300 es
precision highp float;

in vec3 vWorldPos;

uniform vec4 uColor;
uniform float uClipEnabled;
uniform vec3 uClipNormal;
uniform float uClipOffset;

out vec4 fragColor;

void main() {
  if (uClipEnabled > 0.5) {
    float clipDist = dot(vWorldPos, uClipNormal) - uClipOffset;
    if (clipDist > 0.0) discard;
  }
  fragColor = uColor;
}
`;

  const PICK_VS = `#version 300 es
precision highp float;
layout(location = 0) in vec3 aPosition;
uniform mat4 uProj;
uniform mat4 uView;
uniform vec3 uPartOffset;
out vec3 vWorldPos;
void main() {
  vec3 worldPos = aPosition + uPartOffset;
  vWorldPos = worldPos;
  gl_Position = uProj * uView * vec4(worldPos, 1.0);
}
`;

  const PICK_FS = `#version 300 es
precision highp float;
in vec3 vWorldPos;
uniform vec4 uPickColor;
uniform float uClipEnabled;
uniform vec3 uClipNormal;
uniform float uClipOffset;
out vec4 fragColor;
void main() {
  if (uClipEnabled > 0.5) {
    float clipDist = dot(vWorldPos, uClipNormal) - uClipOffset;
    if (clipDist > 0.0) discard;
  }
  fragColor = uPickColor;
}
`;

  function compileShader(glCtx, type, src) {
    const sh = glCtx.createShader(type);
    glCtx.shaderSource(sh, src);
    glCtx.compileShader(sh);
    if (!glCtx.getShaderParameter(sh, glCtx.COMPILE_STATUS)) {
      const log = glCtx.getShaderInfoLog(sh);
      glCtx.deleteShader(sh);
      throw new Error("GLSL compile error: " + log);
    }
    return sh;
  }

  function linkProgram(glCtx, vsSrc, fsSrc) {
    const vs = compileShader(glCtx, glCtx.VERTEX_SHADER, vsSrc);
    const fs = compileShader(glCtx, glCtx.FRAGMENT_SHADER, fsSrc);
    const prog = glCtx.createProgram();
    glCtx.attachShader(prog, vs);
    glCtx.attachShader(prog, fs);
    glCtx.linkProgram(prog);
    glCtx.deleteShader(vs);
    glCtx.deleteShader(fs);
    if (!glCtx.getProgramParameter(prog, glCtx.LINK_STATUS)) {
      const log = glCtx.getProgramInfoLog(prog);
      glCtx.deleteProgram(prog);
      throw new Error("GLSL link error: " + log);
    }
    return prog;
  }

  class TechDrawWebGLRenderer {
    #canvas;
    #triadCanvas;
    #fallbackCanvas;
    #gl = null;
    #solidProg = null;
    #edgeProg = null;
    #pickProg = null;
    #gridVao = null;
    #gridBuf = null;
    #gridCount = 0;
    #cutFrameVao = null;
    #cutFrameBuf = null;
    #pickFbo = null;
    #pickTex = null;
    #pickDepth = null;
    #pickW = 0;
    #pickH = 0;
    #partMeshes = [];

    constructor(canvas, triadCanvas, fallbackCanvas) {
      this.#canvas = canvas;
      this.#triadCanvas = triadCanvas;
      this.#fallbackCanvas = fallbackCanvas;
    }

    get hasWebGL2() {
      return this.#gl !== null;
    }

    init(parts, bounds) {
      this.dispose();
      if (!this.#canvas) return false;
      let gl = null;
      try {
        gl = this.#canvas.getContext("webgl2", {
          antialias: true,
          alpha: false,
          preserveDrawingBuffer: true,
          powerPreference: "high-performance",
        });
      } catch (_err) {
        gl = null;
      }
      if (!gl) return false;
      this.#gl = gl;

      try {
        this.#solidProg = linkProgram(gl, SOLID_VS, SOLID_FS);
        this.#edgeProg = linkProgram(gl, EDGE_VS, EDGE_FS);
        this.#pickProg = linkProgram(gl, PICK_VS, PICK_FS);
      } catch (err) {
        console.error(err);
        this.dispose();
        return false;
      }

      this.#cutFrameVao = gl.createVertexArray();
      gl.bindVertexArray(this.#cutFrameVao);
      this.#cutFrameBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.#cutFrameBuf);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(24), gl.DYNAMIC_DRAW);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
      gl.bindVertexArray(null);

      this.uploadScene(parts, bounds);
      return true;
    }

    #disposePartMeshes() {
      const gl = this.#gl;
      if (!gl) {
        this.#partMeshes = [];
        return;
      }
      for (const m of this.#partMeshes) {
        if (m.meshVao) gl.deleteVertexArray(m.meshVao);
        if (m.posBuf) gl.deleteBuffer(m.posBuf);
        if (m.normBuf) gl.deleteBuffer(m.normBuf);
        if (m.idxBuf) gl.deleteBuffer(m.idxBuf);
        if (m.edgeVao) gl.deleteVertexArray(m.edgeVao);
        if (m.edgeBuf) gl.deleteBuffer(m.edgeBuf);
      }
      this.#partMeshes = [];
      if (this.#gridVao) {
        gl.deleteVertexArray(this.#gridVao);
        this.#gridVao = null;
      }
      if (this.#gridBuf) {
        gl.deleteBuffer(this.#gridBuf);
        this.#gridBuf = null;
      }
      this.#gridCount = 0;
    }

    uploadScene(parts, bounds) {
      const gl = this.#gl;
      if (!gl) return;
      this.#disposePartMeshes();

      for (const p of parts) {
        const meshVao = gl.createVertexArray();
        gl.bindVertexArray(meshVao);

        const posBuf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, posBuf);
        gl.bufferData(gl.ARRAY_BUFFER, p.positions, gl.STATIC_DRAW);
        gl.enableVertexAttribArray(0);
        gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);

        const normBuf = gl.createBuffer();
        gl.bindBuffer(gl.ARRAY_BUFFER, normBuf);
        gl.bufferData(gl.ARRAY_BUFFER, p.normals, gl.STATIC_DRAW);
        gl.enableVertexAttribArray(1);
        gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 0, 0);

        const idxBuf = gl.createBuffer();
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, idxBuf);
        gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, p.indices, gl.STATIC_DRAW);
        gl.bindVertexArray(null);

        let edgeVao = null;
        let edgeBuf = null;
        let edgeVertCount = 0;
        if (p.edges.length >= 6) {
          edgeVao = gl.createVertexArray();
          gl.bindVertexArray(edgeVao);
          edgeBuf = gl.createBuffer();
          gl.bindBuffer(gl.ARRAY_BUFFER, edgeBuf);
          gl.bufferData(gl.ARRAY_BUFFER, p.edges, gl.STATIC_DRAW);
          gl.enableVertexAttribArray(0);
          gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
          gl.bindVertexArray(null);
          edgeVertCount = Math.floor(p.edges.length / 3);
        }

        this.#partMeshes.push({
          meshVao,
          posBuf,
          normBuf,
          idxBuf,
          indexCount: p.indices.length,
          edgeVao,
          edgeBuf,
          edgeVertCount,
        });
      }

      this.#buildReferenceGrid(bounds);
    }

    #buildReferenceGrid(bounds) {
      const gl = this.#gl;
      if (!gl) return;
      const extent = bounds.radius * 1.45;
      const rawStep = Math.max(extent / 5, 1);
      const pow10 = Math.pow(10, Math.floor(Math.log10(rawStep)));
      const norm = rawStep / pow10;
      const step = pow10 * (norm >= 5 ? 5 : (norm >= 2 ? 2 : 1));
      const halfN = Math.min(16, Math.max(4, Math.ceil(extent / step)));
      const zPlane = bounds.min[2] - Math.max(bounds.radius * 0.02, 0.25);
      const cx = Math.round(bounds.center[0] / step) * step;
      const cy = Math.round(bounds.center[1] / step) * step;
      const lim = halfN * step;
      const verts = [];
      for (let i = -halfN; i <= halfN; i++) {
        const offset = i * step;
        verts.push(cx - lim, cy + offset, zPlane, cx + lim, cy + offset, zPlane);
        verts.push(cx + offset, cy - lim, zPlane, cx + offset, cy + lim, zPlane);
      }
      const arr = new Float32Array(verts);
      this.#gridVao = gl.createVertexArray();
      gl.bindVertexArray(this.#gridVao);
      this.#gridBuf = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, this.#gridBuf);
      gl.bufferData(gl.ARRAY_BUFFER, arr, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0);
      gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
      gl.bindVertexArray(null);
      this.#gridCount = verts.length / 3;
    }

    #ensurePickFbo(w, h) {
      const gl = this.#gl;
      if (!gl || (this.#pickFbo && this.#pickW === w && this.#pickH === h)) return;
      if (this.#pickFbo) {
        gl.deleteFramebuffer(this.#pickFbo);
        gl.deleteTexture(this.#pickTex);
        gl.deleteRenderbuffer(this.#pickDepth);
      }
      this.#pickW = Math.max(1, w);
      this.#pickH = Math.max(1, h);
      this.#pickFbo = gl.createFramebuffer();
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.#pickFbo);
      this.#pickTex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, this.#pickTex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, this.#pickW, this.#pickH, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, this.#pickTex, 0);

      this.#pickDepth = gl.createRenderbuffer();
      gl.bindRenderbuffer(gl.RENDERBUFFER, this.#pickDepth);
      gl.renderbufferStorage(gl.RENDERBUFFER, gl.DEPTH_COMPONENT16, this.#pickW, this.#pickH);
      gl.framebufferRenderbuffer(gl.FRAMEBUFFER, gl.DEPTH_ATTACHMENT, gl.RENDERBUFFER, this.#pickDepth);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
    }

    resize(cssWidth, cssHeight, dpr) {
      const w = Math.max(1, Math.floor(cssWidth * dpr));
      const h = Math.max(1, Math.floor(cssHeight * dpr));
      let changed = false;
      if (this.#canvas && (this.#canvas.width !== w || this.#canvas.height !== h)) {
        this.#canvas.width = w;
        this.#canvas.height = h;
        changed = true;
      }
      if (this.#fallbackCanvas && (this.#fallbackCanvas.width !== w || this.#fallbackCanvas.height !== h)) {
        this.#fallbackCanvas.width = w;
        this.#fallbackCanvas.height = h;
        changed = true;
      }
      return changed;
    }

    pickPartAtClient(clientX, clientY, ctx) {
      const gl = this.#gl;
      const canvas = this.#canvas;
      const parts = ctx.parts;
      if (!gl || !this.#pickProg || !canvas || parts.length === 0) return -1;
      const rect = canvas.getBoundingClientRect();
      const px = Math.floor((clientX - rect.left) * (canvas.width / Math.max(rect.width, 1)));
      const py = Math.floor((rect.height - (clientY - rect.top)) * (canvas.height / Math.max(rect.height, 1)));
      if (px < 0 || py < 0 || px >= canvas.width || py >= canvas.height) return -1;

      this.#ensurePickFbo(canvas.width, canvas.height);
      gl.bindFramebuffer(gl.FRAMEBUFFER, this.#pickFbo);
      gl.viewport(0, 0, this.#pickW, this.#pickH);
      gl.enable(gl.SCISSOR_TEST);
      gl.scissor(px, py, 1, 1);
      gl.clearColor(0, 0, 0, 0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.DEPTH_TEST);
      gl.depthMask(true);
      gl.disable(gl.BLEND);
      gl.disable(gl.CULL_FACE);

      const { proj, view } = computeCameraMatrices(
        ctx.cam,
        ctx.bounds.radius,
        ctx.state.projection,
        this.#pickW,
        this.#pickH
      );
      const sp = ctx.section;

      gl.useProgram(this.#pickProg);
      gl.uniformMatrix4fv(gl.getUniformLocation(this.#pickProg, "uProj"), false, proj);
      gl.uniformMatrix4fv(gl.getUniformLocation(this.#pickProg, "uView"), false, view);
      gl.uniform1f(gl.getUniformLocation(this.#pickProg, "uClipEnabled"), sp.enabled);
      gl.uniform3fv(gl.getUniformLocation(this.#pickProg, "uClipNormal"), sp.normal);
      gl.uniform1f(gl.getUniformLocation(this.#pickProg, "uClipOffset"), sp.offset);

      const locOff = gl.getUniformLocation(this.#pickProg, "uPartOffset");
      const locCol = gl.getUniformLocation(this.#pickProg, "uPickColor");

      for (let i = 0; i < parts.length; i++) {
        const p = parts[i];
        const m = this.#partMeshes[i];
        if (!m || !ctx.partIsVisible(p)) continue;
        const code = i + 1;
        gl.uniform3f(
          locOff,
          p.explode_vector[0] * ctx.state.explode,
          p.explode_vector[1] * ctx.state.explode,
          p.explode_vector[2] * ctx.state.explode
        );
        gl.uniform4f(locCol, (code & 255) / 255, ((code >> 8) & 255) / 255, ((code >> 16) & 255) / 255, 1.0);
        gl.bindVertexArray(m.meshVao);
        gl.drawElements(gl.TRIANGLES, m.indexCount, gl.UNSIGNED_INT, 0);
      }

      const pixel = new Uint8Array(4);
      gl.readPixels(px, py, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
      gl.disable(gl.SCISSOR_TEST);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);

      const id = pixel[0] + (pixel[1] << 8) + (pixel[2] << 16);
      return id > 0 && id <= parts.length ? id - 1 : -1;
    }

    #updateCutFrameGeometry(sp, bounds) {
      const gl = this.#gl;
      if (!gl || !this.#cutFrameBuf || sp.enabled < 0.5) return;
      const pad = Math.max(bounds.radius * 0.14, 2.0);
      const x0 = bounds.min[0] - pad, x1 = bounds.max[0] + pad;
      const y0 = bounds.min[1] - pad, y1 = bounds.max[1] + pad;
      const z0 = bounds.min[2] - pad, z1 = bounds.max[2] + pad;
      const c = sp.coord;
      let pts;
      if (sp.axisIdx === 0) {
        pts = [
          c, y0, z0, c, y1, z0,
          c, y1, z0, c, y1, z1,
          c, y1, z1, c, y0, z1,
          c, y0, z1, c, y0, z0,
        ];
      } else if (sp.axisIdx === 1) {
        pts = [
          x0, c, z0, x1, c, z0,
          x1, c, z0, x1, c, z1,
          x1, c, z1, x0, c, z1,
          x0, c, z1, x0, c, z0,
        ];
      } else {
        pts = [
          x0, y0, c, x1, y0, c,
          x1, y0, c, x1, y1, c,
          x1, y1, c, x0, y1, c,
          x0, y1, c, x0, y0, c,
        ];
      }
      gl.bindBuffer(gl.ARRAY_BUFFER, this.#cutFrameBuf);
      gl.bufferSubData(gl.ARRAY_BUFFER, 0, new Float32Array(pts));
    }

    #renderTriad(viewMat) {
      if (!this.#triadCanvas) return;
      const ctx2d = this.#triadCanvas.getContext("2d");
      if (!ctx2d) return;
      const w = this.#triadCanvas.width;
      const h = this.#triadCanvas.height;
      ctx2d.clearRect(0, 0, w, h);
      const cx = w * 0.5;
      const cy = h * 0.5;
      const len = 24;
      const axes = [
        { label: "X", v: [1, 0, 0], col: "#F43F5E" },
        { label: "Y", v: [0, 1, 0], col: "#10B981" },
        { label: "Z", v: [0, 0, 1], col: "#38BDF8" },
      ];
      const projected = axes.map((a) => {
        const rx = viewMat[0] * a.v[0] + viewMat[4] * a.v[1] + viewMat[8] * a.v[2];
        const ry = viewMat[1] * a.v[0] + viewMat[5] * a.v[1] + viewMat[9] * a.v[2];
        const rz = viewMat[2] * a.v[0] + viewMat[6] * a.v[1] + viewMat[10] * a.v[2];
        return { label: a.label, col: a.col, x: rx, y: -ry, z: rz };
      }).sort((a, b) => a.z - b.z);

      ctx2d.lineWidth = 2;
      ctx2d.font = "bold 10px 'JetBrains Mono', ui-monospace, monospace";
      ctx2d.textAlign = "center";
      ctx2d.textBaseline = "middle";
      projected.forEach((a) => {
        const ex = cx + a.x * len;
        const ey = cy + a.y * len;
        ctx2d.strokeStyle = a.col;
        ctx2d.beginPath();
        ctx2d.moveTo(cx, cy);
        ctx2d.lineTo(ex, ey);
        ctx2d.stroke();
        ctx2d.fillStyle = a.col;
        ctx2d.fillText(a.label, cx + a.x * (len + 9), cy + a.y * (len + 9));
      });
    }

    render(ctx) {
      if (this.#gl) {
        this.#renderWebGL2(ctx);
      } else {
        this.#renderSoftwareFallback(ctx);
      }
    }

    #renderWebGL2(ctx) {
      const gl = this.#gl;
      const canvas = this.#canvas;
      if (!gl || !canvas) return;
      const w = canvas.width;
      const h = canvas.height;
      if (w < 2 || h < 2) return;

      const { state, cam, bounds, parts, themeTokens, section: sp } = ctx;
      const isWhite = state.theme === "iso_white";
      const bgRgb = hexToRgb01(themeTokens.bg || (isWhite ? "#FFFFFF" : "#0B192C"));
      const accentRgb = hexToRgb01(themeTokens.text_accent || (isWhite ? "#0284C7" : "#38BDF8"));
      const sectionRgb = hexToRgb01(themeTokens.line_section || (isWhite ? "#DC2626" : "#F43F5E"));
      const hatchRgb = hexToRgb01(themeTokens.hatch || (isWhite ? "#64748B" : "#0284C7"));
      const visEdgeRgb = hexToRgb01(themeTokens.line_visible || (isWhite ? "#0F172A" : "#FFFFFF"));
      const hidEdgeRgb = hexToRgb01(themeTokens.line_hidden || (isWhite ? "#94A3B8" : "#475569"));

      gl.viewport(0, 0, w, h);
      gl.clearColor(bgRgb[0], bgRgb[1], bgRgb[2], 1.0);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

      const { proj, view, eye } = computeCameraMatrices(cam, bounds.radius, state.projection, w, h);
      this.#renderTriad(view);

      // 1. Reference grid on ground plane
      if (this.#gridVao && this.#gridCount > 0) {
        gl.useProgram(this.#edgeProg);
        gl.enable(gl.DEPTH_TEST);
        gl.depthMask(false);
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
        gl.uniformMatrix4fv(gl.getUniformLocation(this.#edgeProg, "uProj"), false, proj);
        gl.uniformMatrix4fv(gl.getUniformLocation(this.#edgeProg, "uView"), false, view);
        gl.uniform3f(gl.getUniformLocation(this.#edgeProg, "uPartOffset"), 0, 0, 0);
        gl.uniform1f(gl.getUniformLocation(this.#edgeProg, "uDepthBias"), 0.0);
        gl.uniform1f(gl.getUniformLocation(this.#edgeProg, "uClipEnabled"), 0.0);
        gl.uniform3fv(gl.getUniformLocation(this.#edgeProg, "uClipNormal"), sp.normal);
        gl.uniform1f(gl.getUniformLocation(this.#edgeProg, "uClipOffset"), sp.offset);
        if (isWhite) {
          gl.uniform4f(gl.getUniformLocation(this.#edgeProg, "uColor"), 0.06, 0.09, 0.16, 0.09);
        } else {
          gl.uniform4f(gl.getUniformLocation(this.#edgeProg, "uColor"), accentRgb[0], accentRgb[1], accentRgb[2], 0.14);
        }
        gl.bindVertexArray(this.#gridVao);
        gl.drawArrays(gl.LINES, 0, this.#gridCount);
        gl.depthMask(true);
      }

      const modeMap = { blueprint: 0, iso: 1, xray: 2, wireframe: 3 };
      const modeIdx = modeMap[state.shadingMode] ?? 0;
      const anySelection = state.selectedPartId >= 0 || state.selectedBomItem !== null;
      const hatchPitch = Math.max(bounds.radius * 0.055, 1.8);

      // 2. Solid / X-Ray / Hidden-Line Depth Pass
      gl.useProgram(this.#solidProg);
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.enable(gl.POLYGON_OFFSET_FILL);
      gl.polygonOffset(1.4, 1.8);

      if (modeIdx === 2) {
        gl.enable(gl.BLEND);
        gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
        gl.depthMask(false);
        gl.disable(gl.CULL_FACE);
      } else {
        gl.disable(gl.BLEND);
        gl.depthMask(true);
        if (sp.enabled > 0.5) {
          gl.disable(gl.CULL_FACE);
        } else {
          gl.enable(gl.CULL_FACE);
          gl.cullFace(gl.BACK);
        }
      }

      gl.uniformMatrix4fv(gl.getUniformLocation(this.#solidProg, "uProj"), false, proj);
      gl.uniformMatrix4fv(gl.getUniformLocation(this.#solidProg, "uView"), false, view);
      gl.uniform1i(gl.getUniformLocation(this.#solidProg, "uShadingMode"), modeIdx);
      gl.uniform1i(gl.getUniformLocation(this.#solidProg, "uTheme"), isWhite ? 1 : 0);
      gl.uniform3fv(gl.getUniformLocation(this.#solidProg, "uCameraPos"), eye);
      gl.uniform3fv(gl.getUniformLocation(this.#solidProg, "uBgColor"), bgRgb);
      gl.uniform3fv(gl.getUniformLocation(this.#solidProg, "uAccentColor"), accentRgb);
      gl.uniform3fv(gl.getUniformLocation(this.#solidProg, "uSectionColor"), sectionRgb);
      gl.uniform3fv(gl.getUniformLocation(this.#solidProg, "uHatchColor"), hatchRgb);
      gl.uniform1f(gl.getUniformLocation(this.#solidProg, "uClipEnabled"), sp.enabled);
      gl.uniform3fv(gl.getUniformLocation(this.#solidProg, "uClipNormal"), sp.normal);
      gl.uniform1f(gl.getUniformLocation(this.#solidProg, "uClipOffset"), sp.offset);
      gl.uniform1i(gl.getUniformLocation(this.#solidProg, "uClipAxis"), sp.axisIdx);
      gl.uniform1f(gl.getUniformLocation(this.#solidProg, "uHatchPitch"), hatchPitch);

      const uPartOffS = gl.getUniformLocation(this.#solidProg, "uPartOffset");
      const uPartIdS = gl.getUniformLocation(this.#solidProg, "uPartId");
      const uTintS = gl.getUniformLocation(this.#solidProg, "uBaseTint");
      const uHiS = gl.getUniformLocation(this.#solidProg, "uHighlight");
      const uDimS = gl.getUniformLocation(this.#solidProg, "uDimmed");

      for (let i = 0; i < parts.length; i++) {
        const p = parts[i];
        const m = this.#partMeshes[i];
        if (!m || !ctx.partIsVisible(p)) continue;
        const isSel = ctx.partMatchesSelection(p);
        const isHov = ctx.partMatchesHover(p);
        const hi = isSel ? 1.0 : (isHov ? 0.55 : 0.0);
        const dim = anySelection && !isSel && !isHov && state.isolatedPartId < 0 ? 1.0 : 0.0;

        gl.uniform3f(
          uPartOffS,
          p.explode_vector[0] * state.explode,
          p.explode_vector[1] * state.explode,
          p.explode_vector[2] * state.explode
        );
        gl.uniform1i(uPartIdS, p.bom_item_no !== null ? p.bom_item_no : p.id);
        gl.uniform3fv(uTintS, p.tint);
        gl.uniform1f(uHiS, hi);
        gl.uniform1f(uDimS, dim);

        gl.bindVertexArray(m.meshVao);
        gl.drawElements(gl.TRIANGLES, m.indexCount, gl.UNSIGNED_INT, 0);
      }
      gl.disable(gl.POLYGON_OFFSET_FILL);
      gl.depthMask(true);

      // 3. Crisp Crease Edge Pass
      gl.useProgram(this.#edgeProg);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
      gl.uniformMatrix4fv(gl.getUniformLocation(this.#edgeProg, "uProj"), false, proj);
      gl.uniformMatrix4fv(gl.getUniformLocation(this.#edgeProg, "uView"), false, view);
      const uClipEnabledE = gl.getUniformLocation(this.#edgeProg, "uClipEnabled");
      gl.uniform1f(uClipEnabledE, sp.enabled);
      gl.uniform3fv(gl.getUniformLocation(this.#edgeProg, "uClipNormal"), sp.normal);
      gl.uniform1f(gl.getUniformLocation(this.#edgeProg, "uClipOffset"), sp.offset);

      const uPartOffE = gl.getUniformLocation(this.#edgeProg, "uPartOffset");
      const uColE = gl.getUniformLocation(this.#edgeProg, "uColor");
      const uBiasE = gl.getUniformLocation(this.#edgeProg, "uDepthBias");

      if (modeIdx === 3) {
        gl.depthFunc(gl.GREATER);
        gl.depthMask(false);
        gl.uniform1f(uBiasE, 0.0);
        for (let i = 0; i < parts.length; i++) {
          const p = parts[i];
          const m = this.#partMeshes[i];
          if (!m || !m.edgeVao || !ctx.partIsVisible(p)) continue;
          gl.uniform3f(
            uPartOffE,
            p.explode_vector[0] * state.explode,
            p.explode_vector[1] * state.explode,
            p.explode_vector[2] * state.explode
          );
          gl.uniform4f(uColE, hidEdgeRgb[0], hidEdgeRgb[1], hidEdgeRgb[2], isWhite ? 0.28 : 0.34);
          gl.bindVertexArray(m.edgeVao);
          gl.drawArrays(gl.LINES, 0, m.edgeVertCount);
        }
        gl.depthFunc(gl.LEQUAL);
        gl.depthMask(true);
      }

      gl.uniform1f(uBiasE, 0.00035);
      for (let i = 0; i < parts.length; i++) {
        const p = parts[i];
        const m = this.#partMeshes[i];
        if (!m || !m.edgeVao || !ctx.partIsVisible(p)) continue;
        const isSel = ctx.partMatchesSelection(p);
        const isHov = ctx.partMatchesHover(p);
        const dim = anySelection && !isSel && !isHov && state.isolatedPartId < 0 ? 1.0 : 0.0;

        gl.uniform3f(
          uPartOffE,
          p.explode_vector[0] * state.explode,
          p.explode_vector[1] * state.explode,
          p.explode_vector[2] * state.explode
        );

        let er, eg, eb, ea;
        if (isSel) {
          er = sectionRgb[0]; eg = sectionRgb[1]; eb = sectionRgb[2]; ea = 1.0;
        } else if (isHov) {
          er = accentRgb[0]; eg = accentRgb[1]; eb = accentRgb[2]; ea = 1.0;
        } else if (modeIdx === 0) {
          er = 0.78; eg = 0.94; eb = 1.0; ea = dim ? 0.30 : 0.92;
        } else if (modeIdx === 1) {
          er = 0.06; eg = 0.09; eb = 0.16; ea = dim ? 0.25 : 0.88;
        } else if (modeIdx === 2) {
          er = isWhite ? 0.04 : accentRgb[0];
          eg = isWhite ? 0.34 : accentRgb[1];
          eb = isWhite ? 0.68 : accentRgb[2];
          ea = dim ? 0.22 : 0.72;
        } else {
          er = visEdgeRgb[0]; eg = visEdgeRgb[1]; eb = visEdgeRgb[2]; ea = dim ? 0.28 : 0.96;
        }

        gl.uniform4f(uColE, er, eg, eb, ea);
        gl.bindVertexArray(m.edgeVao);
        gl.drawArrays(gl.LINES, 0, m.edgeVertCount);
      }

      // 4. Active Section Plane Indicator Frame
      if (sp.enabled > 0.5 && this.#cutFrameVao) {
        this.#updateCutFrameGeometry(sp, bounds);
        gl.uniform3f(uPartOffE, 0, 0, 0);
        gl.uniform1f(uClipEnabledE, 0.0);
        gl.uniform1f(uBiasE, 0.0);
        gl.uniform4f(uColE, sectionRgb[0], sectionRgb[1], sectionRgb[2], 0.82);
        gl.bindVertexArray(this.#cutFrameVao);
        gl.drawArrays(gl.LINES, 0, 8);
      }

      gl.bindVertexArray(null);
    }

    #renderSoftwareFallback(ctx) {
      const fb = this.#fallbackCanvas;
      if (!fb) return;
      const ctx2d = fb.getContext("2d");
      if (!ctx2d) return;
      const w = fb.width;
      const h = fb.height;
      const isWhite = ctx.state.theme === "iso_white";
      ctx2d.fillStyle = isWhite ? "#FFFFFF" : "#0B192C";
      ctx2d.fillRect(0, 0, w, h);

      const { proj, view } = computeCameraMatrices(
        ctx.cam,
        ctx.bounds.radius,
        ctx.state.projection,
        w,
        h
      );
      this.#renderTriad(view);
      const vp = mat4Multiply(proj, view);

      function projectPt(x, y, z) {
        const cx = vp[0] * x + vp[4] * y + vp[8] * z + vp[12];
        const cy = vp[1] * x + vp[5] * y + vp[9] * z + vp[13];
        const cw = vp[3] * x + vp[7] * y + vp[11] * z + vp[15];
        if (cw <= 1e-4) return null;
        return [(cx / cw * 0.5 + 0.5) * w, (0.5 - cy / cw * 0.5) * h];
      }

      ctx2d.lineWidth = 1.2;
      for (const p of ctx.parts) {
        if (!ctx.partIsVisible(p)) continue;
        const isSel = ctx.partMatchesSelection(p);
        ctx2d.strokeStyle = isSel ? "#F43F5E" : (isWhite ? "#0F172A" : "#38BDF8");
        ctx2d.beginPath();
        const ox = p.explode_vector[0] * ctx.state.explode;
        const oy = p.explode_vector[1] * ctx.state.explode;
        const oz = p.explode_vector[2] * ctx.state.explode;
        const e = p.edges;
        for (let i = 0; i + 5 < e.length; i += 6) {
          const a = projectPt(e[i] + ox, e[i + 1] + oy, e[i + 2] + oz);
          const b = projectPt(e[i + 3] + ox, e[i + 4] + oy, e[i + 5] + oz);
          if (a && b) {
            ctx2d.moveTo(a[0], a[1]);
            ctx2d.lineTo(b[0], b[1]);
          }
        }
        ctx2d.stroke();
      }
    }

    dispose() {
      const gl = this.#gl;
      if (!gl) return;
      this.#disposePartMeshes();
      if (this.#cutFrameVao) {
        gl.deleteVertexArray(this.#cutFrameVao);
        this.#cutFrameVao = null;
      }
      if (this.#cutFrameBuf) {
        gl.deleteBuffer(this.#cutFrameBuf);
        this.#cutFrameBuf = null;
      }
      if (this.#pickFbo) {
        gl.deleteFramebuffer(this.#pickFbo);
        this.#pickFbo = null;
      }
      if (this.#pickTex) {
        gl.deleteTexture(this.#pickTex);
        this.#pickTex = null;
      }
      if (this.#pickDepth) {
        gl.deleteRenderbuffer(this.#pickDepth);
        this.#pickDepth = null;
      }
      if (this.#solidProg) {
        gl.deleteProgram(this.#solidProg);
        this.#solidProg = null;
      }
      if (this.#edgeProg) {
        gl.deleteProgram(this.#edgeProg);
        this.#edgeProg = null;
      }
      if (this.#pickProg) {
        gl.deleteProgram(this.#pickProg);
        this.#pickProg = null;
      }
      this.#pickW = 0;
      this.#pickH = 0;
      this.#gl = null;
    }
  }
