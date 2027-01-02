"""Interactive self-contained HTML5 blueprint renderer with live WebGL2 3D CAD viewport.

Combines a full dual-theme 2D ``DrawingSheet`` SVG with an embedded, zero-CDN WebGL2 3D
CAD inspector synchronized to the sheet's theme, assembly BOM, and camera conventions.
"""

from __future__ import annotations

import base64
import functools
import html
import importlib.resources
import json
import math
import os
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
from build123d.topology import Shape
from numpy.typing import NDArray

from build123d_techdraw.core.mesh import (
    extract_leaf_shapes,
    extract_sharp_crease_edges,
    tessellate_shape,
)
from build123d_techdraw.core.part_info import get_part_info
from build123d_techdraw.core.view import ViewType
from build123d_techdraw.renderers.theme import THEME_COLORS, Theme, ThemeColors

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet

_XML_DECL_RE = re.compile(r"^\s*<\?xml[^?]*\?>\s*", re.IGNORECASE)
_ISO_VIEW_TYPES: frozenset[ViewType] = frozenset(
    {ViewType.ISOMETRIC, ViewType.ISOMETRIC_LEFT, ViewType.ISOMETRIC_REAR}
)
_DERIVED_VIEW_TYPES: frozenset[ViewType] = frozenset({ViewType.SECTION, ViewType.DETAIL})
_VIEWER_JS_ASSETS: tuple[str, ...] = (
    "viewer_math.js",
    "viewer_webgl.js",
    "viewer_panzoom.js",
    "viewer_component.js",
)


@dataclass(frozen=True)
class SerializedPartMesh:
    """Compact base64-encoded triangle + sharp crease-edge payload for one 3D component."""

    part_id: int
    name: str
    bom_item_no: int | None
    part_no: str
    material: str
    qty: int
    bbox_min: tuple[float, float, float]
    bbox_max: tuple[float, float, float]
    center: tuple[float, float, float]
    explode_vector: tuple[float, float, float]
    vertex_count: int
    triangle_count: int
    edge_segment_count: int
    positions_b64: str
    normals_b64: str
    indices_b64: str
    edges_b64: str

    def to_dict(self) -> dict[str, Any]:
        """Serialize part metadata and base64 mesh buffers into a JSON-ready dictionary."""
        return {
            "id": self.part_id,
            "name": self.name,
            "bom_item_no": self.bom_item_no,
            "part_no": self.part_no,
            "material": self.material,
            "qty": self.qty,
            "bbox_min": [round(v, 4) for v in self.bbox_min],
            "bbox_max": [round(v, 4) for v in self.bbox_max],
            "center": [round(v, 4) for v in self.center],
            "explode_vector": [round(v, 4) for v in self.explode_vector],
            "vertex_count": self.vertex_count,
            "triangle_count": self.triangle_count,
            "edge_segment_count": self.edge_segment_count,
            "positions_b64": self.positions_b64,
            "normals_b64": self.normals_b64,
            "indices_b64": self.indices_b64,
            "edges_b64": self.edges_b64,
        }


@functools.lru_cache(maxsize=8)
def _load_viewer_asset(filename: str) -> str:
    """Load a packaged interactive viewer static asset via ``importlib.resources``."""
    return (
        importlib.resources.files("build123d_techdraw.renderers")
        .joinpath("assets", filename)
        .read_text(encoding="utf-8")
    )


def _render_theme_token_css() -> str:
    """Emit CSS custom properties for both themes from the canonical ``THEME_COLORS`` palette."""
    c_dark = THEME_COLORS[Theme.DARK_BLUEPRINT]
    c_white = THEME_COLORS[Theme.ISO_WHITE]
    return (
        ":root, :host {\n"
        f"  --td-dark-bg: {c_dark.bg};\n"
        f"  --td-dark-border: {c_dark.border};\n"
        f"  --td-dark-border-sub: {c_dark.border_sub};\n"
        f"  --td-dark-text: {c_dark.text};\n"
        f"  --td-dark-muted: {c_dark.text_muted};\n"
        f"  --td-dark-accent: {c_dark.text_accent};\n"
        f"  --td-dark-section: {c_dark.line_section};\n"
        f"  --td-white-bg: {c_white.bg};\n"
        f"  --td-white-border: {c_white.border};\n"
        f"  --td-white-border-sub: {c_white.border_sub};\n"
        f"  --td-white-text: {c_white.text};\n"
        f"  --td-white-muted: {c_white.text_muted};\n"
        f"  --td-white-accent: {c_white.text_accent};\n"
        f"  --td-white-section: {c_white.line_section};\n"
        "}"
    )


@functools.lru_cache(maxsize=1)
def _assemble_viewer_script() -> str:
    """Assemble the zero-dependency ``<techdraw-viewer>`` custom element IIFE bundle."""
    combined_css = f"{_render_theme_token_css()}\n{_load_viewer_asset('viewer.css')}"
    css_literal = json.dumps(combined_css, ensure_ascii=True).replace("</", "<\\/")
    js_sections = "\n\n".join(_load_viewer_asset(name) for name in _VIEWER_JS_ASSETS)
    return (
        "(function () {\n"
        '  "use strict";\n'
        f"  const TECHDRAW_VIEWER_CSS = {css_literal};\n\n"
        f"{js_sections}\n"
        "})();\n"
    )


def _find_sheet_shape_and_iso_bounds(
    sheet: DrawingSheet,
    override_shape: Shape[Any] | None = None,
) -> tuple[Shape[Any] | None, list[float] | None]:
    """Select the primary 3D shape from sheet views, preferring an isometric view."""
    iso_bounds: list[float] | None = None
    iso_shape: Shape[Any] | None = None
    primary_shape: Shape[Any] | None = None
    fallback_shape: Shape[Any] | None = None

    for view in sheet.views:
        if view.view_type in _ISO_VIEW_TYPES:
            if iso_bounds is None:
                iso_bounds = [
                    round(view.min_x, 2),
                    round(view.min_y, 2),
                    round(view.max_x, 2),
                    round(view.max_y, 2),
                ]
            if iso_shape is None and isinstance(view.shape, Shape):
                iso_shape = view.shape
        elif isinstance(view.shape, Shape):
            if view.view_type not in _DERIVED_VIEW_TYPES and primary_shape is None:
                primary_shape = view.shape
            if fallback_shape is None:
                fallback_shape = view.shape

    if override_shape is not None:
        return override_shape, iso_bounds
    return iso_shape or primary_shape or fallback_shape, iso_bounds


def _match_component_bom(
    component: Shape[Any],
    sheet: DrawingSheet,
    part_index: int,
    total_parts: int,
) -> tuple[int | None, str, str, str, int]:
    """Resolve (bom_item_no, part_no, name, material, qty) for a component."""
    label = component.label or ""
    info = get_part_info(component)
    comp_part_no = info.part_no if info is not None else ""
    if info is not None and info.material_spec:
        comp_material = info.material_spec
    elif component.material is not None:
        comp_material = component.material.name.replace("_", " ").upper()
    else:
        comp_material = "STANDARD"

    match_name = label or type(component).__name__

    if sheet.bom_items:
        if comp_part_no:
            for item in sheet.bom_items:
                if item.part_no == comp_part_no:
                    return (item.item_no, item.part_no, item.description, item.material, item.qty)
        for item in sheet.bom_items:
            if item.description == match_name:
                return (item.item_no, item.part_no, item.description, item.material, item.qty)
        match_lower = match_name.lower()
        for item in sheet.bom_items:
            if item.description.lower() == match_lower:
                return (item.item_no, item.part_no, item.description, item.material, item.qty)

    default_name = (
        label
        or (sheet.title_info.drawing_title if total_parts == 1 else f"Part {part_index + 1}")
        or f"Part {part_index + 1}"
    )
    return (
        None,
        comp_part_no or f"PART-{part_index + 1:03d}",
        default_name,
        comp_material,
        1,
    )


def _compute_explode_vectors(
    bboxes: list[tuple[tuple[float, float, float], tuple[float, float, float]]],
    asm_min: tuple[float, float, float],
    asm_max: tuple[float, float, float],
) -> list[tuple[float, float, float]]:
    """Compute smooth radial/axial explosion offset vectors for multi-part assemblies."""
    n_parts = len(bboxes)
    if n_parts <= 1:
        return [(0.0, 0.0, 0.0)] * n_parts

    asm_cx = 0.5 * (asm_min[0] + asm_max[0])
    asm_cy = 0.5 * (asm_min[1] + asm_max[1])
    asm_cz = 0.5 * (asm_min[2] + asm_max[2])
    dx_a = asm_max[0] - asm_min[0]
    dy_a = asm_max[1] - asm_min[1]
    dz_a = asm_max[2] - asm_min[2]
    asm_radius = max(0.5 * math.sqrt(dx_a * dx_a + dy_a * dy_a + dz_a * dz_a), 1.0)

    centers: list[tuple[float, float, float]] = []
    volumes: list[float] = []
    extents: list[tuple[float, float, float]] = []
    for bmin, bmax in bboxes:
        cx = 0.5 * (bmin[0] + bmax[0])
        cy = 0.5 * (bmin[1] + bmax[1])
        cz = 0.5 * (bmin[2] + bmax[2])
        ex = max(bmax[0] - bmin[0], 1e-4)
        ey = max(bmax[1] - bmin[1], 1e-4)
        ez = max(bmax[2] - bmin[2], 1e-4)
        centers.append((cx, cy, cz))
        extents.append((ex, ey, ez))
        volumes.append(ex * ey * ez)

    # Keep the dominant central body (e.g., main housing/baseplate) anchored when clearly
    # larger than other components so fasteners, shafts, and bushings separate cleanly around it.
    ranked = sorted(range(n_parts), key=lambda i: volumes[i], reverse=True)
    anchor_idx: int | None = None
    top_idx = ranked[0]
    top_dist = math.dist(centers[top_idx], (asm_cx, asm_cy, asm_cz))
    if volumes[top_idx] > 1.35 * volumes[ranked[1]] and top_dist < 0.4 * asm_radius:
        anchor_idx = top_idx

    concentric_count = 0
    vectors: list[tuple[float, float, float]] = []
    for i in range(n_parts):
        if i == anchor_idx:
            vectors.append((0.0, 0.0, 0.0))
            continue

        cx, cy, cz = centers[i]
        vx, vy, vz = cx - asm_cx, cy - asm_cy, cz - asm_cz
        dist = math.sqrt(vx * vx + vy * vy + vz * vz)

        if dist > 0.06 * asm_radius:
            ux, uy, uz = vx / dist, vy / dist, vz / dist
            mag = 0.25 * asm_radius + 1.15 * dist
            vectors.append((ux * mag, uy * mag, uz * mag))
        else:
            # Concentric component (e.g. central drive shaft): explode cleanly along its major axis.
            ex, ey, ez = extents[i]
            sign = 1.0 if (concentric_count % 2 == 0) else -1.0
            concentric_count += 1
            mag = 0.85 * asm_radius
            if ex >= ey and ex >= ez:
                vectors.append((sign * mag, 0.0, 0.0))
            elif ey >= ex and ey >= ez:
                vectors.append((0.0, sign * mag, 0.0))
            else:
                vectors.append((0.0, 0.0, sign * mag))

    return vectors


def _theme_colors_dict(colors: ThemeColors) -> dict[str, str]:
    return {
        "bg": colors.bg,
        "border": colors.border,
        "border_sub": colors.border_sub,
        "title_bg": colors.title_bg,
        "text": colors.text,
        "text_muted": colors.text_muted,
        "text_accent": colors.text_accent,
        "line_visible": colors.line_visible,
        "line_hidden": colors.line_hidden,
        "line_center": colors.line_center,
        "line_section": colors.line_section,
        "hatch": colors.hatch,
        "dim_line": colors.dim_line,
        "balloon_border": colors.balloon_border,
        "table_header_bg": colors.table_header_bg,
    }


def _strip_xml_declaration(svg_str: str) -> str:
    return _XML_DECL_RE.sub("", svg_str, count=1).strip()


def _escape_json_for_html_script(payload: dict[str, Any]) -> str:
    """Serialize JSON safely for embedding inside a <script type="application/json"> tag."""
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True)
    return raw.replace("<", "\\u003c").replace(">", "\\u003e")


class HTMLRenderer:
    """Renders DrawingSheet instances to self-contained interactive 3D-in-2D HTML5 blueprints."""

    @classmethod
    def serialize_sheet_scene(
        cls,
        sheet: DrawingSheet,
        theme: Theme | str = Theme.DARK_BLUEPRINT,
        *,
        shape: Shape[Any] | None = None,
        linear_deflection: float = 0.08,
        angular_deflection: float = 0.25,
        crease_angle_deg: float = 20.0,
    ) -> dict[str, Any]:
        """Tessellate and serialize the sheet's 3D model, parts, BOM, and theme metadata."""
        resolved_theme = Theme.coerce(theme)
        target_shape, iso_bounds = _find_sheet_shape_and_iso_bounds(sheet, override_shape=shape)

        raw_parts: list[
            tuple[
                Shape[Any],
                NDArray[np.float32],
                NDArray[np.float32],
                NDArray[np.uint32],
                NDArray[np.float32],
                tuple[float, float, float],
                tuple[float, float, float],
            ]
        ] = []

        if target_shape is not None:
            components = extract_leaf_shapes(target_shape)
            for comp in components:
                mesh = tessellate_shape(
                    comp,
                    linear_deflection=linear_deflection,
                    angular_deflection=angular_deflection,
                    split_sharp_edges_deg=crease_angle_deg,
                )
                if mesh.num_vertices == 0 or mesh.num_triangles == 0:
                    continue
                edges = extract_sharp_crease_edges(
                    comp,
                    linear_deflection=linear_deflection,
                    angular_deflection=angular_deflection,
                    crease_angle_deg=crease_angle_deg,
                    ensure_meshed=False,
                )
                positions = np.ascontiguousarray(mesh.positions, dtype="<f4")
                normals = np.ascontiguousarray(mesh.normals, dtype="<f4")
                indices = np.ascontiguousarray(mesh.indices.reshape(-1), dtype="<u4")
                raw_parts.append(
                    (comp, positions, normals, indices, edges, mesh.bbox_min, mesh.bbox_max)
                )

        if raw_parts:
            asm_min = (
                min(p[5][0] for p in raw_parts),
                min(p[5][1] for p in raw_parts),
                min(p[5][2] for p in raw_parts),
            )
            asm_max = (
                max(p[6][0] for p in raw_parts),
                max(p[6][1] for p in raw_parts),
                max(p[6][2] for p in raw_parts),
            )
            asm_center = (
                0.5 * (asm_min[0] + asm_max[0]),
                0.5 * (asm_min[1] + asm_max[1]),
                0.5 * (asm_min[2] + asm_max[2]),
            )
            asm_radius = max(
                0.5 * math.dist(asm_min, asm_max),
                1.0,
            )
        else:
            asm_min = (-10.0, -10.0, -10.0)
            asm_max = (10.0, 10.0, 10.0)
            asm_center = (0.0, 0.0, 0.0)
            asm_radius = 15.0

        bboxes = [(p[5], p[6]) for p in raw_parts]
        explode_vectors = _compute_explode_vectors(bboxes, asm_min, asm_max)

        serialized_parts: list[SerializedPartMesh] = []
        total_parts = len(raw_parts)
        for idx, (comp, positions, normals, indices, edges, bmin, bmax) in enumerate(raw_parts):
            bom_item_no, part_no, name, material, qty = _match_component_bom(
                comp, sheet, idx, total_parts
            )
            center = (
                0.5 * (bmin[0] + bmax[0]),
                0.5 * (bmin[1] + bmax[1]),
                0.5 * (bmin[2] + bmax[2]),
            )
            serialized_parts.append(
                SerializedPartMesh(
                    part_id=idx,
                    name=name,
                    bom_item_no=bom_item_no,
                    part_no=part_no,
                    material=material,
                    qty=qty,
                    bbox_min=bmin,
                    bbox_max=bmax,
                    center=center,
                    explode_vector=explode_vectors[idx],
                    vertex_count=int(positions.shape[0]),
                    triangle_count=int(indices.size // 3),
                    edge_segment_count=int(edges.shape[0]),
                    positions_b64=base64.b64encode(positions.tobytes()).decode("ascii"),
                    normals_b64=base64.b64encode(normals.tobytes()).decode("ascii"),
                    indices_b64=base64.b64encode(indices.tobytes()).decode("ascii"),
                    edges_b64=base64.b64encode(edges.tobytes()).decode("ascii"),
                )
            )

        bom_list = [
            {
                "item_no": item.item_no,
                "qty": item.qty,
                "part_no": item.part_no,
                "description": item.description,
                "material": item.material,
            }
            for item in sheet.bom_items
        ]

        return {
            "version": "1.0",
            "title": sheet.title_info.drawing_title,
            "drawing_no": sheet.title_info.drawing_no,
            "rev": sheet.title_info.rev,
            "scale": sheet.title_info.scale,
            "initial_theme": resolved_theme.value,
            "sheet_width_mm": round(sheet.width_mm, 2),
            "sheet_height_mm": round(sheet.height_mm, 2),
            "iso_view_bounds": iso_bounds,
            "bbox_min": [round(v, 4) for v in asm_min],
            "bbox_max": [round(v, 4) for v in asm_max],
            "center": [round(v, 4) for v in asm_center],
            "radius": round(asm_radius, 4),
            "bom_items": bom_list,
            "parts": [p.to_dict() for p in serialized_parts],
            "themes": {
                Theme.DARK_BLUEPRINT.value: _theme_colors_dict(THEME_COLORS[Theme.DARK_BLUEPRINT]),
                Theme.ISO_WHITE.value: _theme_colors_dict(THEME_COLORS[Theme.ISO_WHITE]),
            },
        }

    @classmethod
    def render_viewer_script(cls) -> str:
        """Return the zero-dependency ``<techdraw-viewer>`` custom element JS bundle.

        Host pages embedding multiple ``<techdraw-viewer>`` elements can include this
        script once (inline or as a static ``.js`` asset) and call
        :meth:`render_component` with ``include_script=False`` for each drawing.
        """
        return _assemble_viewer_script()

    @classmethod
    def render_component(
        cls,
        sheet: DrawingSheet,
        theme: Theme | str = Theme.DARK_BLUEPRINT,
        *,
        shape: Shape[Any] | None = None,
        linear_deflection: float = 0.08,
        angular_deflection: float = 0.25,
        crease_angle_deg: float = 20.0,
        initial_layout: str = "split",
        include_script: bool = True,
        hash_state: bool = False,
    ) -> str:
        """Render an embeddable ``<techdraw-viewer>`` custom element fragment.

        The returned markup is self-contained, Shadow DOM-encapsulated, and safe to
        embed multiple times on a single page without DOM ID collisions. Pass
        ``include_script=False`` when the page already loads :meth:`render_viewer_script`.
        """
        resolved_theme = Theme.coerce(theme)
        layout_mode = "inspector" if initial_layout == "inspector" else "split"
        svg_inline = _strip_xml_declaration(sheet.to_svg(theme=resolved_theme))
        scene_data = cls.serialize_sheet_scene(
            sheet,
            theme=resolved_theme,
            shape=shape,
            linear_deflection=linear_deflection,
            angular_deflection=angular_deflection,
            crease_angle_deg=crease_angle_deg,
        )
        scene_data["initial_layout"] = layout_mode

        drawing_title_esc = html.escape(sheet.title_info.drawing_title, quote=True)
        drawing_no_esc = html.escape(sheet.title_info.drawing_no, quote=True)
        sheet_dim_badge = f"{sheet.width_mm:.0f} × {sheet.height_mm:.0f} mm"
        scene_json = _escape_json_for_html_script(scene_data)

        theme_attr = "iso-white" if resolved_theme == Theme.ISO_WHITE else "dark-blueprint"
        default_shading = "iso" if resolved_theme == Theme.ISO_WHITE else "blueprint"
        hash_attr = " hash-state" if hash_state else ""

        component_html = (
            f'<techdraw-viewer theme="{theme_attr}" layout="{layout_mode}" '
            f'shading="{default_shading}" drawing-title="{drawing_title_esc}" '
            f'drawing-no="{drawing_no_esc}" sheet-size="{sheet_dim_badge}"{hash_attr}>\n'
            f'  <script type="application/json" slot="scene">{scene_json}</script>\n'
            f'  <template slot="sheet">{svg_inline}</template>\n'
            "</techdraw-viewer>"
        )
        if not include_script:
            return component_html
        return f"{component_html}\n<script>\n{_assemble_viewer_script()}</script>"

    @classmethod
    def render_sheet(
        cls,
        sheet: DrawingSheet,
        theme: Theme | str = Theme.DARK_BLUEPRINT,
        *,
        shape: Shape[Any] | None = None,
        linear_deflection: float = 0.08,
        angular_deflection: float = 0.25,
        crease_angle_deg: float = 20.0,
        title: str | None = None,
        initial_layout: str = "split",
    ) -> str:
        """Render a complete, self-contained HTML5 document wrapping ``<techdraw-viewer>``."""
        resolved_theme = Theme.coerce(theme)
        theme_attr = "iso-white" if resolved_theme == Theme.ISO_WHITE else "dark-blueprint"
        page_title = title or f"{sheet.title_info.drawing_no} — {sheet.title_info.drawing_title}"
        component_markup = cls.render_component(
            sheet,
            theme=resolved_theme,
            shape=shape,
            linear_deflection=linear_deflection,
            angular_deflection=angular_deflection,
            crease_angle_deg=crease_angle_deg,
            initial_layout=initial_layout,
            include_script=True,
            hash_state=True,
        )
        return _build_html_document(
            doc_title=html.escape(page_title),
            theme_attr=theme_attr,
            page_bg=THEME_COLORS[resolved_theme].bg,
            component_markup=component_markup,
        )

    @classmethod
    def save(
        cls,
        sheet: DrawingSheet,
        output_path: str | os.PathLike[str],
        theme: Theme | str = Theme.DARK_BLUEPRINT,
        *,
        shape: Shape[Any] | None = None,
        linear_deflection: float = 0.08,
        angular_deflection: float = 0.25,
        crease_angle_deg: float = 20.0,
        title: str | None = None,
        initial_layout: str = "split",
    ) -> None:
        """Render and write a self-contained interactive 3D-in-2D HTML blueprint file."""
        abs_path = os.path.abspath(os.fspath(output_path))
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        html_doc = cls.render_sheet(
            sheet,
            theme=theme,
            shape=shape,
            linear_deflection=linear_deflection,
            angular_deflection=angular_deflection,
            crease_angle_deg=crease_angle_deg,
            title=title,
            initial_layout=initial_layout,
        )
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(html_doc)


def render_viewer_component(
    sheet: DrawingSheet,
    theme: Theme | str = Theme.DARK_BLUEPRINT,
    *,
    shape: Shape[Any] | None = None,
    linear_deflection: float = 0.08,
    angular_deflection: float = 0.25,
    crease_angle_deg: float = 20.0,
    initial_layout: str = "split",
    include_script: bool = True,
) -> str:
    """Render a DrawingSheet to an embeddable ``<techdraw-viewer>`` web component fragment."""
    return HTMLRenderer.render_component(
        sheet,
        theme=theme,
        shape=shape,
        linear_deflection=linear_deflection,
        angular_deflection=angular_deflection,
        crease_angle_deg=crease_angle_deg,
        initial_layout=initial_layout,
        include_script=include_script,
    )


def render_interactive_html(
    sheet: DrawingSheet,
    theme: Theme | str = Theme.DARK_BLUEPRINT,
    *,
    shape: Shape[Any] | None = None,
    linear_deflection: float = 0.08,
    angular_deflection: float = 0.25,
    crease_angle_deg: float = 20.0,
    title: str | None = None,
    initial_layout: str = "split",
) -> str:
    """Render a DrawingSheet to a self-contained interactive HTML5 document string."""
    return HTMLRenderer.render_sheet(
        sheet,
        theme=theme,
        shape=shape,
        linear_deflection=linear_deflection,
        angular_deflection=angular_deflection,
        crease_angle_deg=crease_angle_deg,
        title=title,
        initial_layout=initial_layout,
    )


def export_interactive_html(
    sheet: DrawingSheet,
    output_path: str | os.PathLike[str],
    theme: Theme | str = Theme.DARK_BLUEPRINT,
    *,
    shape: Shape[Any] | None = None,
    linear_deflection: float = 0.08,
    angular_deflection: float = 0.25,
    crease_angle_deg: float = 20.0,
    title: str | None = None,
    initial_layout: str = "split",
) -> None:
    """Export a DrawingSheet to a self-contained interactive HTML5 blueprint file."""
    HTMLRenderer.save(
        sheet,
        output_path,
        theme=theme,
        shape=shape,
        linear_deflection=linear_deflection,
        angular_deflection=angular_deflection,
        crease_angle_deg=crease_angle_deg,
        title=title,
        initial_layout=initial_layout,
    )


def _build_html_document(
    *,
    doc_title: str,
    theme_attr: str,
    page_bg: str,
    component_markup: str,
) -> str:
    """Assemble the standalone HTML5 document wrapping ``<techdraw-viewer>`` (zero external CDN)."""
    return f"""<!DOCTYPE html>
<html lang="en" data-theme="{theme_attr}">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{doc_title}</title>
  <style>
    html, body {{
      margin: 0;
      padding: 0;
      width: 100%;
      height: 100%;
      overflow: hidden;
      background: {page_bg};
    }}
    techdraw-viewer {{
      width: 100%;
      height: 100%;
    }}
    techdraw-viewer:not(:defined) {{
      visibility: hidden;
      opacity: 0;
      animation: td-defined-fallback 0.2s 2s forwards;
    }}
    @keyframes td-defined-fallback {{
      to {{ visibility: visible; opacity: 1; }}
    }}
  </style>
</head>
<body>
{component_markup}
</body>
</html>
"""
