"""Unit tests for the interactive 3D-in-2D HTML5 WebGL2 blueprint renderer."""

from __future__ import annotations

import ast
import base64
import importlib.resources
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import build123d as bd
import numpy as np
import pytest

from build123d_techdraw import (
    DrawingSheet,
    HTMLRenderer,
    MultiviewOptions,
    PartInfo,
    SheetSize,
    Theme,
    ViewType,
    add_assembly_bom_and_balloons,
    add_standard_multiview,
    export_interactive_html,
    render_interactive_html,
    render_viewer_component,
    set_part_info,
)


def _extract_scene_json(html_doc: str) -> dict[str, Any]:
    match = re.search(
        r'<script type="application/json" slot="scene">(.*?)</script>',
        html_doc,
        re.DOTALL,
    )
    assert match is not None, "Missing embedded scene JSON script slot"
    payload = json.loads(match.group(1).replace("<\\/", "</"))
    assert isinstance(payload, dict)
    return payload


def _extract_viewer_js(html_doc: str) -> str:
    scripts = re.findall(r"<script>(.*?)</script>", html_doc, re.DOTALL)
    assert len(scripts) == 1, f"Expected 1 inline viewer <script>, found {len(scripts)}"
    return scripts[0]


def _decode_f32(b64: str) -> np.ndarray[Any, np.dtype[np.float32]]:
    raw = base64.b64decode(b64)
    return np.frombuffer(raw, dtype="<f4")


def _decode_u32(b64: str) -> np.ndarray[Any, np.dtype[np.uint32]]:
    raw = base64.b64decode(b64)
    return np.frombuffer(raw, dtype="<u4")


def _make_multi_part_assembly() -> bd.Compound:
    housing = bd.Box(80.0, 50.0, 24.0) - bd.Cylinder(radius=10.0, height=40.0)
    housing.label = "Main Housing"
    housing.material = "alu_g6061_t6"
    set_part_info(housing, PartInfo(part_no="HSG-001", material_spec="AL 6061-T6"))

    bushing = bd.Pos(0.0, 0.0, 14.0) * (
        bd.Cylinder(radius=9.8, height=16.0) - bd.Cylinder(radius=6.0, height=20.0)
    )
    bushing.label = "Bronze Bushing"
    bushing.material = "brass"
    set_part_info(bushing, PartInfo(part_no="BSH-002", material_spec="C93200 BRONZE"))

    pin_a = bd.Pos(26.0, 14.0, 16.0) * bd.Cylinder(radius=4.0, height=20.0)
    pin_a.label = "Dowel Pin"
    pin_a.material = "alloy_steel"
    set_part_info(pin_a, PartInfo(part_no="PIN-003", material_spec="4140 STEEL"))

    pin_b = bd.Pos(-26.0, -14.0, 16.0) * bd.Cylinder(radius=4.0, height=20.0)
    pin_b.label = "Dowel Pin"
    pin_b.material = "alloy_steel"
    set_part_info(pin_b, PartInfo(part_no="PIN-003", material_spec="4140 STEEL"))

    return bd.Compound(children=[housing, bushing, pin_a, pin_b])


def test_html_self_contained_single_part_and_buffers(tmp_path: Path) -> None:
    part = bd.Box(40.0, 30.0, 16.0) - bd.Cylinder(radius=6.0, height=30.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet.set_title_block(title="BEARING BLOCK", drawing_number="BLK-100")
    sheet.add_view(part, view_type=ViewType.FRONT, center=(100.0, 100.0))
    sheet.add_view(part, view_type=ViewType.ISOMETRIC, center=(210.0, 100.0))

    html_doc = HTMLRenderer.render_sheet(sheet, theme=Theme.DARK_BLUEPRINT)
    assert html_doc.lstrip().startswith("<!DOCTYPE html>")
    assert "</html>" in html_doc
    assert 'data-theme="dark-blueprint"' in html_doc
    assert 'class="theme-dark-blueprint"' in html_doc
    assert "BEARING BLOCK" in html_doc
    assert "BLK-100" in html_doc

    # Strictly zero external script/CSS/CDN dependencies
    assert re.search(r"<script[^>]+src=", html_doc, re.IGNORECASE) is None
    assert re.search(r"<link[^>]+href=", html_doc, re.IGNORECASE) is None
    assert "@import" not in html_doc
    # No http:// or https:// URLs anywhere outside XML namespace declarations
    stripped_xmlns = re.sub(r'xmlns(?::\w+)?="http://www\.w3\.org/[^"]+"', "", html_doc)
    assert "http://" not in stripped_xmlns
    assert "https://" not in stripped_xmlns

    # Decode base64 binary mesh buffers and validate geometry invariants
    scene = _extract_scene_json(html_doc)
    assert scene["initial_theme"] == "dark_blueprint"
    assert scene["iso_view_bounds"] is not None
    assert len(scene["parts"]) == 1

    p0 = scene["parts"][0]
    assert p0["bom_item_no"] is None
    assert p0["explode_vector"] == [0.0, 0.0, 0.0]
    assert p0["triangle_count"] > 0
    assert p0["edge_segment_count"] > 0

    positions = _decode_f32(p0["positions_b64"])
    normals = _decode_f32(p0["normals_b64"])
    indices = _decode_u32(p0["indices_b64"])
    edges = _decode_f32(p0["edges_b64"])

    assert positions.size == p0["vertex_count"] * 3
    assert normals.size == p0["vertex_count"] * 3
    assert indices.size == p0["triangle_count"] * 3
    assert edges.size == p0["edge_segment_count"] * 6
    assert np.all(np.isfinite(positions))
    assert np.all(np.isfinite(normals))
    assert np.all(np.isfinite(edges))
    assert int(indices.max()) < p0["vertex_count"]

    norm_lengths = np.linalg.norm(normals.reshape(-1, 3), axis=1)
    assert np.allclose(norm_lengths, 1.0, atol=1e-3)

    # Verify export_html and export_interactive_html write valid files
    out_sheet = tmp_path / "via_sheet.html"
    sheet.export_html(str(out_sheet), theme=Theme.DARK_BLUEPRINT)
    assert out_sheet.exists()
    assert out_sheet.read_text(encoding="utf-8") == html_doc

    out_fn = tmp_path / "via_fn.html"
    export_interactive_html(sheet, out_fn, theme=Theme.DARK_BLUEPRINT)
    assert out_fn.read_text(encoding="utf-8") == html_doc


def test_html_assembly_bom_metadata_and_explode_vectors() -> None:
    assembly = _make_multi_part_assembly()
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    sheet.set_title_block(title="HOUSING ASSEMBLY", drawing_number="ASM-200")
    layout = add_standard_multiview(sheet, assembly, MultiviewOptions(scale="auto"))
    assert layout.isometric is not None
    add_assembly_bom_and_balloons(sheet, assembly, target_view=layout.isometric)

    html_doc = render_interactive_html(sheet, theme=Theme.DARK_BLUEPRINT)
    scene = _extract_scene_json(html_doc)

    assert len(scene["bom_items"]) == 3
    assert len(scene["parts"]) == 4

    by_name: dict[str, list[dict[str, Any]]] = {}
    for part in scene["parts"]:
        by_name.setdefault(part["name"], []).append(part)
        assert part["bom_item_no"] is not None
        assert part["triangle_count"] > 0
        assert part["edge_segment_count"] > 0

    assert set(by_name.keys()) == {"Main Housing", "Bronze Bushing", "Dowel Pin"}
    assert len(by_name["Dowel Pin"]) == 2
    assert all(p["part_no"] == "PIN-003" for p in by_name["Dowel Pin"])
    assert all(p["qty"] == 2 for p in by_name["Dowel Pin"])

    # Anchor housing stays centered; pins & bushing get non-zero explode vectors
    housing_part = by_name["Main Housing"][0]
    assert housing_part["explode_vector"] == [0.0, 0.0, 0.0]

    non_zero_explode = [
        p for p in scene["parts"] if float(np.linalg.norm(p["explode_vector"])) > 1.0
    ]
    assert len(non_zero_explode) == 3

    # Opposite pins explode in opposite directions along X/Y
    v_a = np.asarray(by_name["Dowel Pin"][0]["explode_vector"], dtype=float)
    v_b = np.asarray(by_name["Dowel Pin"][1]["explode_vector"], dtype=float)
    assert float(v_a[0] * v_b[0]) < 0.0


def test_html_themes_layout_modes_and_empty_sheet() -> None:
    box = bd.Box(25.0, 20.0, 12.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet.add_view(box, view_type=ViewType.FRONT, center=(120.0, 100.0))

    html_white = HTMLRenderer.render_sheet(sheet, theme=Theme.ISO_WHITE, initial_layout="inspector")
    assert 'data-theme="iso-white"' in html_white
    assert 'theme="iso-white"' in html_white
    assert 'layout="inspector"' in html_white
    assert 'class="theme-iso-white"' in html_white
    scene_white = _extract_scene_json(html_white)
    assert scene_white["initial_theme"] == "iso_white"
    assert scene_white["initial_layout"] == "inspector"

    # String alias "print" resolves to ISO_WHITE
    html_print = render_interactive_html(sheet, theme="print")
    assert 'data-theme="iso-white"' in html_print
    assert 'theme="iso-white"' in html_print

    # Sheet without any 3D views degrades cleanly
    empty_sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    html_empty = render_interactive_html(empty_sheet)
    scene_empty = _extract_scene_json(html_empty)
    assert scene_empty["parts"] == []
    assert "<svg" in html_empty


def test_sharp_crease_edges_exclude_cylinder_seam() -> None:
    """Plain cylinder should emit circular rim edges only, excluding its vertical seam edge."""
    cyl = bd.Cylinder(radius=10.0, height=30.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet.add_view(cyl, view_type=ViewType.ISOMETRIC, center=(120.0, 100.0))

    scene = HTMLRenderer.serialize_sheet_scene(sheet)
    edges = _decode_f32(scene["parts"][0]["edges_b64"]).reshape(-1, 2, 3)
    assert edges.shape[0] > 8
    # Every segment must lie on either the top (z=+15) or bottom (z=-15) rim, never spanning Z
    dz = np.abs(edges[:, 1, 2] - edges[:, 0, 2])
    assert float(dz.max()) < 1e-3


def test_html_shaders_ui_controls_and_js_syntax(tmp_path: Path) -> None:
    box = bd.Box(30.0, 20.0, 10.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet.add_view(box, view_type=ViewType.ISOMETRIC, center=(120.0, 100.0))
    html_doc = HTMLRenderer.render_sheet(sheet)
    js_code = _extract_viewer_js(html_doc)

    # Shaders, uniforms, shading modes, camera presets, and theme sync present
    for token in (
        "#version 300 es",
        "uShadingMode",
        "uClipEnabled",
        "uClipNormal",
        "uClipOffset",
        "uPartOffset",
        "uHatchPitch",
        "!gl_FrontFacing",
        "fwidth(",
        "discard;",
        "setTheme",
        "theme-iso-white",
        "theme-dark-blueprint",
        'data-shading="blueprint"',
        'data-shading="iso"',
        'data-shading="xray"',
        'data-shading="wireframe"',
        'data-cam="iso"',
        'data-cam="front"',
        'data-cam="top"',
        'data-cam="right"',
        'data-cam="reset"',
        "slider-section",
        "slider-explode",
        "webgl-fallback",
        "techdraw-viewer",
        'attachShadow({ mode: "open" })',
        "adoptedStyleSheets",
        "disconnectedCallback",
        "connectedMoveCallback",
    ):
        assert token in html_doc, f"Expected token missing from HTML output: {token}"

    node_bin = shutil.which("node")
    if node_bin is not None:
        js_file = tmp_path / "viewer.js"
        js_file.write_text(js_code, encoding="utf-8")
        proc = subprocess.run(
            [node_bin, "--check", str(js_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"JS syntax check failed:\n{proc.stderr}"


@pytest.mark.parametrize("theme", [Theme.DARK_BLUEPRINT, Theme.ISO_WHITE])
def test_interactive_3d_blueprint_example_module(theme: Theme) -> None:
    import importlib.util

    example_path = (
        Path(__file__).resolve().parent.parent / "examples" / "interactive_3d_blueprint.py"
    )
    spec = importlib.util.spec_from_file_location("interactive_3d_blueprint", example_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    sheet = mod.build_interactive_3d_blueprint_sheet()
    assert isinstance(sheet, DrawingSheet)
    errors = [i for i in sheet.lint() if i.severity == "ERROR"]
    assert not errors, f"Lint errors in example sheet: {errors}"

    html_doc = render_interactive_html(sheet, theme=theme)
    scene = _extract_scene_json(html_doc)
    assert len(scene["bom_items"]) == 5
    assert len(scene["parts"]) == 9


def test_viewer_assets_loaded_via_importlib_resources(tmp_path: Path) -> None:
    assets = importlib.resources.files("build123d_techdraw.renderers").joinpath("assets")
    css_text = assets.joinpath("viewer.css").read_text(encoding="utf-8")
    math_js = assets.joinpath("viewer_math.js").read_text(encoding="utf-8")
    webgl_js = assets.joinpath("viewer_webgl.js").read_text(encoding="utf-8")
    panzoom_js = assets.joinpath("viewer_panzoom.js").read_text(encoding="utf-8")
    comp_js = assets.joinpath("viewer_component.js").read_text(encoding="utf-8")

    # Extracted CSS must be valid Shadow DOM CSS without Python .format() doubled braces
    # and without Chromium-only :host-context().
    assert "{{" not in css_text
    assert "}}" not in css_text
    assert ":host-context" not in css_text
    assert ":host([hidden])" in css_text
    assert "container-type: inline-size;" in css_text
    assert "@container (max-width: 900px)" in css_text
    assert "touch-action: none;" in css_text
    assert "var(--td-dark-bg)" in css_text
    assert "var(--td-white-bg)" in css_text
    assert "#version 300 es" in webgl_js
    assert "class SvgPanZoomController" in panzoom_js
    assert "class OrbitCameraController" in panzoom_js
    assert 'customElements.define("techdraw-viewer"' in comp_js
    assert "window.__TECHDRAW_VIEWER__" not in comp_js

    # Assembled viewer script injects :root, :host theme tokens and all modular JS sections.
    script_bundle = HTMLRenderer.render_viewer_script()
    assert ":root, :host {" in script_bundle
    assert "--td-dark-bg:" in script_bundle
    assert "--td-white-bg:" in script_bundle
    assert math_js in script_bundle
    assert webgl_js in script_bundle
    assert panzoom_js in script_bundle
    assert comp_js in script_bundle

    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    html_doc = render_interactive_html(sheet, theme=Theme.DARK_BLUEPRINT)
    assert "techdraw-viewer:not(:defined)" in html_doc
    assert script_bundle in html_doc

    node_bin = shutil.which("node")
    if node_bin is not None:
        js_copy = tmp_path / "techdraw-viewer.js"
        js_copy.write_text(script_bundle, encoding="utf-8")
        proc = subprocess.run(
            [node_bin, "--check", str(js_copy)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Assembled viewer script syntax check failed:\n{proc.stderr}"


def test_render_viewer_component_embeddable_and_multi_instance(tmp_path: Path) -> None:
    box = bd.Box(30.0, 20.0, 10.0)
    sheet_a = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet_a.set_title_block(title="PART ALPHA", drawing_number="ALP-001")
    sheet_a.add_view(box, view_type=ViewType.ISOMETRIC, center=(120.0, 100.0))

    sheet_b = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet_b.set_title_block(title="PART BETA", drawing_number="BET-002")
    sheet_b.add_view(box, view_type=ViewType.ISOMETRIC, center=(120.0, 100.0))

    frag_with_script = render_viewer_component(sheet_a, theme=Theme.DARK_BLUEPRINT)
    assert not frag_with_script.lstrip().startswith("<!DOCTYPE html>")
    assert frag_with_script.lstrip().startswith("<techdraw-viewer ")
    opening_tag = frag_with_script.split(">", 1)[0]
    assert "hash-state" not in opening_tag
    assert len(re.findall(r"<script>(.*?)</script>", frag_with_script, re.DOTALL)) == 1
    assert '<template slot="sheet">' in frag_with_script

    frag_no_script = render_viewer_component(
        sheet_b,
        theme=Theme.ISO_WHITE,
        initial_layout="inspector",
        include_script=False,
    )
    assert frag_no_script.lstrip().startswith("<techdraw-viewer ")
    assert 'theme="iso-white"' in frag_no_script
    assert 'layout="inspector"' in frag_no_script
    assert "<script>" not in frag_no_script

    # Multi-instance embedding: no Light DOM id collisions outside inert <template> slots.
    combined = f"{frag_with_script}\n{frag_no_script}"
    outside_templates = re.sub(r"<template\b[^>]*>.*?</template>", "", combined, flags=re.DOTALL)
    outside_scripts = re.sub(r"<script\b[^>]*>.*?</script>", "", outside_templates, flags=re.DOTALL)
    assert 'id="' not in outside_scripts

    # Verify viewer_math.js pure functions execute cleanly in Node if available.
    node_bin = shutil.which("node")
    if node_bin is not None:
        assets = importlib.resources.files("build123d_techdraw.renderers").joinpath("assets")
        math_src = assets.joinpath("viewer_math.js").read_text(encoding="utf-8")
        harness = tmp_path / "test_math.js"
        harness.write_text(
            math_src
            + "\n"
            + """
const assert = require("node:assert/strict");
assert.equal(normalizeThemeValue("iso_white"), "iso_white");
assert.equal(normalizeThemeValue("print"), "iso_white");
assert.equal(normalizeThemeValue("dark-blueprint"), "dark_blueprint");
assert.equal(themeToAttr("iso_white"), "iso-white");
assert.equal(clamp(15, 0, 10), 10);
assert.ok(expDampFactor(18, 0.016) > 0.2 && expDampFactor(18, 0.016) < 0.35);
const cam = { azimuth: ISO_AZIMUTH, elevation: ISO_ELEVATION, distance: 100, target: [0, 0, 0] };
const basis = getCameraBasis(cam);
assert.ok(Math.abs(Vec3.dot(basis.right, basis.fwd)) < 1e-5);
assert.ok(Math.abs(Vec3.dot(basis.camUp, basis.fwd)) < 1e-5);
const persp = computeCameraMatrices(cam, 25, "persp", 800, 600);
const ortho = computeCameraMatrices(cam, 25, "ortho", 800, 600);
assert.equal(persp.proj.length, 16);
assert.equal(ortho.proj.length, 16);
assert.ok(Number.isFinite(persp.proj[0]) && Number.isFinite(ortho.proj[0]));
""",
            encoding="utf-8",
        )
        proc = subprocess.run([node_bin, str(harness)], capture_output=True, text=True, check=False)
        assert proc.returncode == 0, f"viewer_math.js unit assertions failed:\n{proc.stderr}"


def test_html_renderer_mirrored_shape_winding_and_normals() -> None:
    """Negative-determinant TopLoc_Location reflections must emit outward winding and normals."""
    from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS

    base = (bd.Pos(10.0, 5.0, 3.0) * (bd.Box(20.0, 12.0, 8.0) - bd.Cylinder(3.5, 12.0))).solid()
    assert base is not None and base.wrapped is not None
    trsf = gp_Trsf()
    trsf.SetMirror(gp_Ax2(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(1.0, 0.0, 0.0)))
    assert trsf.IsNegative()

    mirrored = bd.Solid(TopoDS.Solid(base.wrapped.Moved(TopLoc_Location(trsf))))
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet.add_view(mirrored, view_type=ViewType.ISOMETRIC, center=(120.0, 100.0))

    scene = HTMLRenderer.serialize_sheet_scene(sheet, shape=mirrored, linear_deflection=0.05)
    assert len(scene["parts"]) == 1
    part = scene["parts"][0]

    positions = _decode_f32(part["positions_b64"]).reshape(-1, 3).astype(np.float64)
    normals = _decode_f32(part["normals_b64"]).reshape(-1, 3).astype(np.float64)
    indices = _decode_u32(part["indices_b64"]).reshape(-1, 3)
    edges = _decode_f32(part["edges_b64"]).reshape(-1, 6)

    p0 = positions[indices[:, 0]]
    p1 = positions[indices[:, 1]]
    p2 = positions[indices[:, 2]]

    # Positive signed volume proves outward CCW winding despite trsf.IsNegative().
    signed_volume = float(np.sum(np.einsum("ij,ij->i", p0, np.cross(p1, p2))) / 6.0)
    assert signed_volume > 1500.0

    # Vertex normals must agree with outward triangle geometric normals.
    tri_n = np.cross(p1 - p0, p2 - p0)
    tri_len = np.linalg.norm(tri_n, axis=1, keepdims=True)
    valid = tri_len[:, 0] > 1e-8
    tri_unit = tri_n[valid] / tri_len[valid]
    avg_vnorm = normals[indices[valid, 0]] + normals[indices[valid, 1]] + normals[indices[valid, 2]]
    avg_vnorm /= np.linalg.norm(avg_vnorm, axis=1, keepdims=True)
    dots = np.sum(tri_unit * avg_vnorm, axis=1)
    assert float(np.min(dots)) > 0.95

    assert edges.shape[0] > 12
    assert np.all(np.isfinite(edges))


def test_html_single_labeled_part_preserves_metadata() -> None:
    part = bd.Box(30.0, 20.0, 10.0) - bd.Cylinder(radius=4.0, height=20.0)
    part.label = "Custom Bracket"
    part.material = "alu_g6061_t6"
    set_part_info(part, PartInfo(part_no="BRK-042", material_spec="AL 6061-T6"))

    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet.add_view(part, view_type=ViewType.ISOMETRIC, center=(120.0, 100.0))

    scene = HTMLRenderer.serialize_sheet_scene(sheet, shape=part)
    assert len(scene["parts"]) == 1
    p0 = scene["parts"][0]
    assert p0["name"] == "Custom Bracket"
    assert p0["part_no"] == "BRK-042"
    assert p0["material"] == "AL 6061-T6"


def test_renderers_html_has_no_gpu_or_ocp_dependency() -> None:
    html_src = (
        Path(__file__).resolve().parent.parent
        / "src"
        / "build123d_techdraw"
        / "renderers"
        / "html.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(html_src)
    imported_modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_modules.append(node.module)

    assert not any(
        mod == "build123d_techdraw.gpu" or mod.startswith("build123d_techdraw.gpu.")
        for mod in imported_modules
    )
    assert not any(mod == "OCP" or mod.startswith("OCP.") for mod in imported_modules)
