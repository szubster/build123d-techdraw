"""High-level declarative multiview layout helpers and automated assembly BOM tools."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import build123d as bd
import numpy as np
from build123d.exporters import Drawing
from build123d.topology import Shape
from numpy.typing import NDArray
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_REVERSED
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS_Face
from scipy.ndimage import distance_transform_edt  # type: ignore[import-untyped]  # scipy ships no type stubs in env

from build123d_techdraw.annotations.callouts import BOMBalloon
from build123d_techdraw.core.chrome import bom_table_bbox, title_block_bbox
from build123d_techdraw.core.directive import SheetDirective
from build123d_techdraw.core.part_info import get_part_info
from build123d_techdraw.core.projection_pool import ProjectionOptions, project_views_payloads
from build123d_techdraw.core.scale import (
    find_closest_iso_scale,
    format_iso_ratio,
    format_iso_scale,
)
from build123d_techdraw.core.title_block import BOMItem
from build123d_techdraw.core.view import (
    VIEW_VECTORS,
    SheetView,
    ViewType,
    _build_sheet_view_from_payload,
)
from build123d_techdraw.gpu.shading import PartColors, ViewStyle

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet
    from build123d_techdraw.gpu.sdf import SheetDistanceField

__all__ = [
    "DEFAULT_MULTIVIEW_VIEWS",
    "FIRST_ANGLE",
    "THIRD_ANGLE",
    "MultiviewLayout",
    "MultiviewOptions",
    "ShadingOptions",
    "add_assembly_bom_and_balloons",
    "add_standard_multiview",
    "extract_assembly_components",
    "generate_assembly_bom",
    "projected_view_extent",
]

FIRST_ANGLE = "first_angle"
"""ISO 128-3 / ISO 5456-2 default projection method (ISO "method E")."""
THIRD_ANGLE = "third_angle"
"""ASME Y14.3 / US default projection method (ISO "method A")."""

DEFAULT_MULTIVIEW_VIEWS: tuple[ViewType, ...] = (
    ViewType.FRONT,
    ViewType.TOP,
    ViewType.RIGHT,
    ViewType.ISOMETRIC,
)

# Standard arrangement grid (ISO 5456-2 / ASME Y14.3).
# Columns (width = widest projected view in the column):
#   "main": Front / Top / Bottom / Rear
#   "side": Right view + Isometric
#   "far":  Left view, on the opposite side of the main column
# Rows (height = tallest projected view in the row):
#   "elev": Front / Right / Left / Rear elevations
#   "plan": Top view + Isometric
_COL_MEMBERS: dict[str, tuple[ViewType, ...]] = {
    "main": (ViewType.FRONT, ViewType.TOP, ViewType.BOTTOM, ViewType.REAR),
    "side": (ViewType.RIGHT, ViewType.ISOMETRIC),
    "far": (ViewType.LEFT,),
}
_ROW_MEMBERS: dict[str, tuple[ViewType, ...]] = {
    "elev": (ViewType.FRONT, ViewType.RIGHT, ViewType.LEFT, ViewType.REAR),
    "plan": (ViewType.TOP, ViewType.ISOMETRIC),
}
_GRID_CELLS: dict[ViewType, tuple[str, str]] = {
    ViewType.FRONT: ("main", "elev"),
    ViewType.TOP: ("main", "plan"),
    ViewType.RIGHT: ("side", "elev"),
    ViewType.LEFT: ("far", "elev"),
    ViewType.ISOMETRIC: ("side", "plan"),
}


@dataclass(frozen=True)
class ShadingOptions:
    """GPU technical-illustration shading options applied to the isometric view.

    Attributes:
        style: Rendering style (``ViewStyle``) for the isometric view.
        shading_dpi: Offscreen raster resolution (paper DPI) for shaded views.
        color_by_part: Assign distinct engineering BOM colors per solid when shading.
        part_colors: Optional explicit color sequence or label-to-color mapping.
        ssao: Enable screen-space ambient occlusion for shaded views.
    """

    style: ViewStyle | str = ViewStyle.WIREFRAME
    shading_dpi: int = 300
    color_by_part: bool = False
    part_colors: PartColors | None = None
    ssao: bool = True


@dataclass(frozen=True)
class MultiviewOptions:
    """Configuration options for ``add_standard_multiview`` and ``StandardMultiview``.

    Attributes:
        views: Sequence of ``ViewType`` values to generate. Defaults to Front, Top,
            Right, and Isometric.
        layout: Projection method (ISO 5456-2): ``'first_angle'`` (default, ISO 128-3
            "method E": Top below Front, Right left of Front, Left right of Front) or
            ``'third_angle'`` (ASME Y14.3 "method A": Top above Front, Right right of
            Front, Left left of Front).
        scale: Explicit float scale (e.g. ``0.5`` for 1:2) or ``'auto'`` to fit the
            available sheet area.
        spacing: Spacing between views in paper millimetres.
        center: Center of the multiview group in sheet coordinates, or ``None`` for
            automatic centering within the drawable sheet area.
        show_hidden: Whether hidden lines are enabled for orthographic views.
        show_labels: Whether view title labels are displayed.
        show_scale_label: Whether view title labels display individual scale.
        auto_dimensions: Whether to add feature-aware dimensions automatically.
        auto_centerlines: Whether to add automatic centermarks and cylinder centerlines.
        enforce_iso_scale: Snap ``'auto'`` scale to the nearest standard ISO 5455 ratio.
        infer_threads: Infer standard metric/unified threads during auto-dimensioning.
        gpu: Optional GPU override (``True``, ``False``, or ``None`` for auto-detection).
        iso_shading: GPU technical-illustration shading options for the isometric view.
        projection: Parallel multi-view HLR execution options.
    """

    views: Sequence[ViewType] | None = None
    layout: str = FIRST_ANGLE
    scale: float | str = "auto"
    spacing: float = 25.0
    center: tuple[float, float] | None = None
    show_hidden: bool = False
    show_labels: bool = True
    show_scale_label: bool = False
    auto_dimensions: bool | str = False
    auto_centerlines: bool = False
    enforce_iso_scale: bool = True
    infer_threads: bool = False
    gpu: bool | None = None
    iso_shading: ShadingOptions = field(default_factory=ShadingOptions)
    projection: ProjectionOptions = field(default_factory=ProjectionOptions)

    def __post_init__(self) -> None:
        if self.layout.lower() not in (FIRST_ANGLE, THIRD_ANGLE):
            raise ValueError(
                f"Unknown projection layout {self.layout!r}; "
                f"use {FIRST_ANGLE!r} or {THIRD_ANGLE!r}."
            )


@dataclass
class MultiviewLayout(SheetDirective):
    """Container holding views created by add_standard_multiview."""

    scale: float
    scale_str: str
    sheet: DrawingSheet
    front: SheetView | None = None
    top: SheetView | None = None
    right: SheetView | None = None
    bottom: SheetView | None = None
    left: SheetView | None = None
    rear: SheetView | None = None
    isometric: SheetView | None = None
    views: dict[ViewType, SheetView] = field(default_factory=dict)

    def _apply_to_sheet(self, sheet: DrawingSheet) -> None:
        for v in self.views.values():
            sheet.add_view(v)

    def add_overall_dimensions(
        self,
        offset: float = 12.0,
        tolerance: str | None = None,
    ) -> list[Any]:
        """Automatically add overall envelope dimensions (Length, Height, Depth) to the views."""
        dims: list[Any] = []
        if self.front is not None:
            # Length (horizontal) and Height (vertical) on Front view
            dim_w = self.front.add_overall_horizontal(offset_y=offset, tolerance=tolerance)
            dim_h = self.front.add_overall_vertical(offset_x=-offset, tolerance=tolerance)
            dims.extend([dim_w, dim_h])

        if self.top is not None:
            # Depth on Top view (vertical axis in Top view)
            dim_d = self.top.add_overall_vertical(offset_x=offset, tolerance=tolerance)
            dims.append(dim_d)
        elif self.right is not None:
            # Depth on Right view (horizontal axis in Right view)
            dim_d = self.right.add_overall_horizontal(offset_y=offset, tolerance=tolerance)
            dims.append(dim_d)

        return dims

    def auto_dimension(
        self,
        shape: Any | None = None,
        tolerance: str | None = None,
        infer_threads: bool = False,
        *,
        use_sdf: bool = False,
        gpu: bool | None = None,
        sdf: SheetDistanceField | None = None,
    ) -> list[Any]:
        """Run smart collision-avoiding auto-dimensioning across all views in this layout."""
        from build123d_techdraw.layout.auto_dimension import auto_dimension_views

        target_shape = shape
        if target_shape is None:
            for v in self.views.values():
                target_shape = v.shape
                if target_shape is not None:
                    break
        if target_shape is None:
            return []
        return auto_dimension_views(
            sheet=self.sheet,
            shape=target_shape,
            views_map=self.views,
            tolerance=tolerance,
            infer_threads=infer_threads,
            use_sdf=use_sdf,
            gpu=gpu,
            sdf=sdf,
        )


def projected_view_extent(shape: Any, view_type: ViewType) -> tuple[float, float]:
    """Return the exact unscaled 2D (width, height) of ``shape`` as drawn in ``view_type``.

    The shape is expressed in the view's projection frame (the same ``look_from`` /
    ``look_up`` pair from ``VIEW_VECTORS`` that ``SheetView`` uses), so the X/Y
    extent of its bounding box equals the extent of the projected drawing.
    """
    look_from, look_up = VIEW_VECTORS.get(view_type, ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)))
    view_dir = bd.Vector(look_from).normalized()
    x_dir = bd.Vector(look_up).cross(view_dir).normalized()
    frame = bd.Plane(origin=(0.0, 0.0, 0.0), x_dir=x_dir, z_dir=view_dir)
    try:
        local_shape = frame.to_local_coords(shape)
        if not isinstance(local_shape, Shape):
            raise TypeError(f"Unexpected to_local_coords result {type(local_shape).__name__}")
        local_bb = local_shape.bounding_box()
        return (float(local_bb.size.X), float(local_bb.size.Y))
    except Exception:
        # Conservative fallback: project the corners of the axis-aligned bounding box
        bb = shape.bounding_box()
        y_dir = view_dir.cross(x_dir)
        us: list[float] = []
        vs: list[float] = []
        for cx in (bb.min.X, bb.max.X):
            for cy in (bb.min.Y, bb.max.Y):
                for cz in (bb.min.Z, bb.max.Z):
                    p = bd.Vector(cx, cy, cz)
                    us.append(p.dot(x_dir))
                    vs.append(p.dot(y_dir))
        return (max(us) - min(us), max(vs) - min(vs))


@dataclass(frozen=True)
class _MultiviewGridPlan:
    """Pure geometry placement plan computed prior to HLR projection."""

    views: tuple[ViewType, ...]
    is_third_angle: bool
    scale: float
    scale_str: str
    default_center: tuple[float, float]
    pos_map: dict[ViewType, tuple[float, float]]


def _compute_grid_axes(
    views: Sequence[ViewType],
    extents: dict[ViewType, tuple[float, float]],
    is_third_angle: bool,
) -> tuple[list[str], list[str], dict[str, float], dict[str, float]]:
    """Compute active column/row keys and their unscaled extents for a view set."""
    col_widths: dict[str, float] = {
        col: max(extents[v][0] for v in views if v in members)
        for col, members in _COL_MEMBERS.items()
        if any(v in members for v in views)
    }
    row_heights: dict[str, float] = {
        row: max(extents[v][1] for v in views if v in members)
        for row, members in _ROW_MEMBERS.items()
        if any(v in members for v in views)
    }
    col_order = ("far", "main", "side") if is_third_angle else ("side", "main", "far")
    row_order = ("plan", "elev") if is_third_angle else ("elev", "plan")
    cols = [c for c in col_order if c in col_widths]
    rows = [r for r in row_order if r in row_heights]
    return cols, rows, col_widths, row_heights


def _compute_sheet_drawable_envelope(
    sheet: DrawingSheet,
    shape: Any,
) -> tuple[float, float, float, float]:
    """Return ``(avail_w, avail_h, top_excl, bottom_excl)`` clearing chrome and BOM tables."""
    has_bom = bool(sheet.bom_items) or any(c.label for c in extract_assembly_components(shape))
    bom_bb = bom_table_bbox(sheet)
    bom_h = (bom_bb[3] - bom_bb[1]) if bom_bb is not None else 20.0
    tb_bb = title_block_bbox(sheet)
    tb_h_excl = (
        max(0.0, sheet.height_mm - sheet.bottom_margin - tb_bb[1]) if tb_bb is not None else 0.0
    )
    bottom_excl = (
        sheet.bottom_margin
        + tb_h_excl
        + (bom_h + 2.0 if has_bom and sheet.bom_position == "above_title_block" else 0.0)
        + 16.0  # clearance for dimension lines and view labels
    )
    top_excl = sheet.top_margin + 14.0
    avail_w = sheet.width_mm - sheet.left_margin - sheet.right_margin
    avail_h = sheet.height_mm - bottom_excl - top_excl
    return avail_w, avail_h, top_excl, bottom_excl


def _layout_grid_positions(
    views: Sequence[ViewType],
    cols: list[str],
    rows: list[str],
    col_widths: dict[str, float],
    row_heights: dict[str, float],
    scale: float,
    spacing: float,
    center: tuple[float, float],
    max_allowed_bottom: float,
) -> dict[ViewType, tuple[float, float]]:
    """Compute paper-space ``(center_x, center_y)`` for each grid view."""
    total_group_w = scale * sum(col_widths.values()) + spacing * max(len(cols) - 1, 0)
    total_group_h = scale * sum(row_heights.values()) + spacing * max(len(rows) - 1, 0)

    col_cx: dict[str, float] = {}
    cursor = center[0] - total_group_w / 2.0
    for col in cols:
        w = col_widths[col] * scale
        col_cx[col] = cursor + w / 2.0
        cursor += w + spacing

    row_cy: dict[str, float] = {}
    cursor = center[1] - total_group_h / 2.0
    for row in rows:
        h = row_heights[row] * scale
        row_cy[row] = cursor + h / 2.0
        cursor += h + spacing

    # Ensure bottom-row labels and dimensions do not encroach on bottom-right exclusion zone
    if rows:
        bottom_row = rows[-1]
        bottom_edge = row_cy[bottom_row] + row_heights[bottom_row] * scale / 2.0 + 16.0
        if bottom_edge > max_allowed_bottom:
            dy_shift = bottom_edge - max_allowed_bottom
            for row in rows:
                row_cy[row] -= dy_shift

    return {v: (col_cx[col], row_cy[row]) for v, (col, row) in _GRID_CELLS.items() if v in views}


def _plan_multiview_grid(
    sheet: DrawingSheet,
    shape: Any,
    opts: MultiviewOptions,
) -> _MultiviewGridPlan:
    """Compute unmutated multiview scale and paper-space cell centers for ``opts``."""
    is_third_angle = opts.layout.lower() == THIRD_ANGLE
    views = tuple(opts.views) if opts.views is not None else DEFAULT_MULTIVIEW_VIEWS
    extents = {v: projected_view_extent(shape, v) for v in views}
    cols, rows, col_widths, row_heights = _compute_grid_axes(views, extents, is_third_angle)

    avail_w, avail_h, top_excl, bottom_excl = _compute_sheet_drawable_envelope(sheet, shape)
    default_center = (
        opts.center
        if opts.center is not None
        else (sheet.left_margin + avail_w * 0.44, top_excl + avail_h / 2.0)
    )

    if isinstance(opts.scale, str) and opts.scale.lower() == "auto":
        total_w, total_h = sum(col_widths.values()), sum(row_heights.values())
        net_w = avail_w * 0.85 - (len(cols) - 1) * opts.spacing
        net_h = avail_h - (len(rows) - 1) * opts.spacing
        raw_scale = min(
            net_w / total_w if total_w > 0 else 1.0,
            net_h / total_h if total_h > 0 else 1.0,
        )
        calculated_scale = (
            find_closest_iso_scale(raw_scale) if opts.enforce_iso_scale else raw_scale
        )
    else:
        calculated_scale = float(opts.scale)

    pos_map = _layout_grid_positions(
        views,
        cols,
        rows,
        col_widths,
        row_heights,
        calculated_scale,
        opts.spacing,
        default_center,
        sheet.height_mm - bottom_excl + 10.0,
    )
    return _MultiviewGridPlan(
        views=views,
        is_third_angle=is_third_angle,
        scale=calculated_scale,
        scale_str=format_iso_scale(calculated_scale),
        default_center=default_center,
        pos_map=pos_map,
    )


def _assign_layout_slot(layout_obj: MultiviewLayout, v_type: ViewType, view: SheetView) -> None:
    """Populate the named convenience attribute on ``layout_obj`` for ``v_type``."""
    match v_type:
        case ViewType.FRONT:
            layout_obj.front = view
        case ViewType.TOP:
            layout_obj.top = view
        case ViewType.RIGHT:
            layout_obj.right = view
        case ViewType.LEFT:
            layout_obj.left = view
        case ViewType.BOTTOM:
            layout_obj.bottom = view
        case ViewType.REAR:
            layout_obj.rear = view
        case ViewType.ISOMETRIC:
            layout_obj.isometric = view
        case _:
            pass


def _build_and_register_views(
    sheet: DrawingSheet,
    shape: Any,
    plan: _MultiviewGridPlan,
    opts: MultiviewOptions,
) -> MultiviewLayout:
    """Project all planned views, build ``SheetView`` objects, and register them on ``sheet``."""
    layout_obj = MultiviewLayout(
        scale=plan.scale,
        scale_str=plan.scale_str,
        sheet=sheet,
    )
    view_specs: list[tuple[ViewType, bool]] = [
        (v_type, opts.show_hidden if v_type != ViewType.ISOMETRIC else False)
        for v_type in plan.views
    ]
    payloads = project_views_payloads(shape, view_specs, options=opts.projection)
    shading = opts.iso_shading

    for (v_type, v_hidden), payload in zip(view_specs, payloads, strict=True):
        v_center = plan.pos_map.get(v_type, plan.default_center)
        v_label = v_type.value.upper() if opts.show_labels else None
        built_view = _build_sheet_view_from_payload(
            shape=shape,
            view_type=v_type,
            payload=payload,
            center_x=v_center[0],
            center_y=v_center[1],
            scale=plan.scale,
            show_hidden=v_hidden,
            view_label=v_label,
            style=shading.style if v_type == ViewType.ISOMETRIC else ViewStyle.WIREFRAME,
            shading_dpi=shading.shading_dpi,
            color_by_part=shading.color_by_part,
            part_colors=shading.part_colors,
            ssao=shading.ssao,
            gpu=opts.gpu,
        )
        v_obj = sheet.add_view(built_view)
        if opts.show_scale_label:
            v_obj.scale_label = plan.scale_str
        layout_obj.views[v_type] = v_obj
        _assign_layout_slot(layout_obj, v_type, v_obj)

    return layout_obj


def _extract_projected_circles_fallback(
    shape: Any,
    v_type: ViewType,
) -> list[tuple[float, float, float]]:
    """Fallback projection pass to extract visible circles when not cached on a view."""
    look_from, look_up = VIEW_VECTORS.get(v_type, ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)))
    circles: list[tuple[float, float, float]] = []
    min_arc_rad = math.radians(175.0)
    try:
        dwg_v = Drawing(shape, look_from=look_from, look_up=look_up)
        for edge in dwg_v.visible_lines.edges():
            if edge.geom_type == bd.GeomType.CIRCLE:
                r = float(edge.radius)
                if r > 1e-4 and float(edge.length) / r >= min_arc_rad:
                    c = edge.arc_center
                    circles.append((float(c.X), float(c.Y), r))
    except Exception:
        return []
    return circles


def _add_view_centermarks(shape: Any, layout_obj: MultiviewLayout) -> None:
    """Add ISO 128 centermarks to projected circular holes/bosses on orthographic views."""
    for v_type, v_obj in layout_obj.views.items():
        if v_type == ViewType.ISOMETRIC:
            continue
        circles = (
            v_obj._visible_circles
            if v_obj._visible_circles is not None
            else _extract_projected_circles_fallback(shape, v_type)
        )
        for cx, cy, radius in circles:
            paper_r = radius * v_obj.scale
            # Centermark arms extend 2.0 mm beyond circle perimeter per ISO 128 / ASME Y14.2
            cm_size = (paper_r + 2.0) * 2.0
            v_obj.centermark(cx, cy, size=cm_size)


def _add_vertical_cylinder_centerlines(shape: Any, layout_obj: MultiviewLayout) -> None:
    """Add merged vertical centerlines on Front/Right views for Z-axis cylindrical features."""
    try:
        from build123d_techdraw.recognizers.features import _uv_sweep_deg

        z_spans: dict[tuple[float, float], list[float]] = {}
        cyl_faces = [f for f in shape.faces() if f.geom_type == bd.GeomType.CYLINDER]
        for f in cyl_faces:
            if _uv_sweep_deg(f) < 200.0:
                continue
            axis = f.axis_of_rotation
            if axis is None or abs(axis.direction.Z) <= 0.8:
                continue
            f_bb = f.bounding_box()
            key = (round(float(axis.position.X), 2), round(float(axis.position.Y), 2))
            z0, z1 = float(f_bb.min.Z), float(f_bb.max.Z)
            if key in z_spans:
                z_spans[key][0] = min(z_spans[key][0], z0)
                z_spans[key][1] = max(z_spans[key][1], z1)
            else:
                z_spans[key] = [z0, z1]

        for (ax_x, ax_y), (z_lo, z_hi) in z_spans.items():
            if layout_obj.front is not None:
                layout_obj.front.centerline_vertical(
                    model_x=ax_x,
                    model_y1=z_lo,
                    model_y2=z_hi,
                    overhang=4.0,
                )
            if layout_obj.right is not None:
                layout_obj.right.centerline_vertical(
                    model_x=ax_y,
                    model_y1=z_lo,
                    model_y2=z_hi,
                    overhang=4.0,
                )
    except Exception:
        pass


def add_standard_multiview(
    sheet: DrawingSheet,
    shape: bd.Solid | bd.Compound | Any,
    options: MultiviewOptions | None = None,
) -> MultiviewLayout:
    """Generate a standard orthographic multi-view layout on a drawing sheet.

    Args:
        sheet: Target ``DrawingSheet``.
        shape: 3D build123d part or assembly.
        options: Optional ``MultiviewOptions`` configuring views, projection method,
            scale, labels, auto-dimensioning, isometric shading, and parallel pool
            execution. Defaults to ``MultiviewOptions()`` (ISO first-angle, auto scale).

    Returns:
        ``MultiviewLayout`` containing the created views and resolved scale metadata.
    """
    opts = options if options is not None else MultiviewOptions()
    plan = _plan_multiview_grid(sheet, shape, opts)

    sheet.title_info.third_angle = plan.is_third_angle
    sheet.title_info.scale = format_iso_ratio(plan.scale)

    layout_obj = _build_and_register_views(sheet, shape, plan, opts)

    if opts.auto_dimensions:
        from build123d_techdraw.layout.auto_dimension import auto_dimension_views

        auto_dimension_views(
            sheet=sheet,
            shape=shape,
            views_map=layout_obj.views,
            infer_threads=opts.infer_threads,
        )

    if opts.auto_centerlines:
        _add_view_centermarks(shape, layout_obj)
        _add_vertical_cylinder_centerlines(shape, layout_obj)

    return layout_obj


def extract_assembly_components(shape: Shape[Any]) -> list[Shape[Any]]:
    """Recursively extract leaf child parts of an assembly, or the solids of a plain shape."""
    if shape.children:
        parts: list[Shape[Any]] = []
        for child in shape.children:
            if child.children:
                parts.extend(extract_assembly_components(child))
            else:
                parts.append(child)
        return parts
    solids = shape.solids()
    return list(solids) if solids else [shape]


def _group_components_by_label(
    components: list[Shape[Any]],
) -> dict[str, list[Shape[Any]]]:
    """Group components by ``label`` (class name if unlabeled), preserving first-seen order."""
    grouped: dict[str, list[Shape[Any]]] = {}
    for comp in components:
        grouped.setdefault(comp.label or type(comp).__name__, []).append(comp)
    return grouped


def _bom_material(component: Shape[Any]) -> str:
    """BOM material text: PartInfo.material_spec, else the build123d material name."""
    info = get_part_info(component)
    if info is not None and info.material_spec:
        return info.material_spec
    material = component.material
    if material is not None:
        return material.name.replace("_", " ").upper()
    return "STANDARD"


def generate_assembly_bom(assembly: Shape[Any] | list[Shape[Any]]) -> list[BOMItem]:
    """Generate structured BOM table entries by grouping and counting assembly components.

    Parts are grouped by their `label` (or shape class name if unlabeled). Part number
    and material text come from `PartInfo` (see `set_part_info`); material falls back to
    the shape's build123d `material`.
    """
    components = assembly if isinstance(assembly, list) else extract_assembly_components(assembly)

    bom_items: list[BOMItem] = []
    for item_idx, (name, items) in enumerate(
        _group_components_by_label(components).items(), start=1
    ):
        first = items[0]
        info = get_part_info(first)
        bom_items.append(
            BOMItem(
                item_no=item_idx,
                qty=len(items),
                part_no=(info.part_no if info is not None else "") or f"PART-{item_idx:03d}",
                description=name,
                material=_bom_material(first),
            )
        )
    return bom_items


def _fallback_component_target(rep_part: Shape[Any], target_view: SheetView) -> tuple[float, float]:
    """Project a single representative component's center of mass / bounding box center."""
    if isinstance(rep_part, (bd.Solid, bd.Compound)):
        pt = rep_part.center()
    else:
        pt = rep_part.bounding_box().center()
    return target_view.to_sheet_3d(float(pt.X), float(pt.Y), float(pt.Z))


@dataclass
class _ZBufferGrid:
    """Orthographic software Z/ID raster buffer for BOM component visibility queries."""

    view: SheetView
    px: NDArray[np.float64]
    py: NDArray[np.float64]
    pz: NDArray[np.float64]
    po: NDArray[np.float64]
    x0: float
    y0: float
    scale_px: float
    width_px: int
    height_px: int
    zbuf: NDArray[np.float64]
    idbuf: NDArray[np.int32]

    @classmethod
    def from_view(cls, target_view: SheetView) -> _ZBufferGrid | None:
        """Initialize orthographic projection basis and Z/ID buffers, or ``None`` if unsupported."""
        if (
            target_view.projection_origin is None
            or target_view.proj_x is None
            or target_view.proj_y is None
            or target_view.breaks
            or abs(target_view.rotation_angle_deg) > 1e-6
        ):
            return None

        px = np.array(
            [target_view.proj_x.X, target_view.proj_x.Y, target_view.proj_x.Z], dtype=np.float64
        )
        py = np.array(
            [target_view.proj_y.X, target_view.proj_y.Y, target_view.proj_y.Z], dtype=np.float64
        )
        po = np.array(
            [
                target_view.projection_origin.X,
                target_view.projection_origin.Y,
                target_view.projection_origin.Z,
            ],
            dtype=np.float64,
        )
        x0, y0 = target_view.min_x - 1.5, target_view.min_y - 1.5
        x1, y1 = target_view.max_x + 1.5, target_view.max_y + 1.5
        scale_px = 180.0 / max(x1 - x0, y1 - y0, 1e-6)
        width_px = max(32, int(math.ceil((x1 - x0) * scale_px)) + 1)
        height_px = max(32, int(math.ceil((y1 - y0) * scale_px)) + 1)
        return cls(
            view=target_view,
            px=px,
            py=py,
            pz=np.cross(px, py),
            po=po,
            x0=x0,
            y0=y0,
            scale_px=scale_px,
            width_px=width_px,
            height_px=height_px,
            zbuf=np.full((height_px, width_px), -1e30, dtype=np.float64),
            idbuf=np.zeros((height_px, width_px), dtype=np.int32),
        )

    def rasterize_triangle(
        self,
        v0: tuple[float, float, float],
        v1: tuple[float, float, float],
        v2: tuple[float, float, float],
        item_no: int,
        is_solid: bool,
    ) -> None:
        """Rasterize one projected triangle with barycentric depth testing."""
        x_0, y_0, z_0 = v0
        x_1, y_1, z_1 = v1
        x_2, y_2, z_2 = v2
        area = (x_1 - x_0) * (y_2 - y_0) - (x_2 - x_0) * (y_1 - y_0)
        # Screen Y points down so outward CCW 3D solids have negative 2D signed area.
        if (is_solid and area >= -1e-5) or (not is_solid and abs(area) < 1e-5):
            return

        bx0 = max(0, int(math.floor(min(x_0, x_1, x_2))))
        bx1 = min(self.width_px - 1, int(math.ceil(max(x_0, x_1, x_2))))
        by0 = max(0, int(math.floor(min(y_0, y_1, y_2))))
        by1 = min(self.height_px - 1, int(math.ceil(max(y_0, y_1, y_2))))
        if bx1 < bx0 or by1 < by0:
            return

        xs = np.arange(bx0, bx1 + 1, dtype=np.float64)[None, :]
        ys = np.arange(by0, by1 + 1, dtype=np.float64)[:, None]
        w0 = ((x_1 - xs) * (y_2 - ys) - (x_2 - xs) * (y_1 - ys)) / area
        w1 = ((x_2 - xs) * (y_0 - ys) - (x_0 - xs) * (y_2 - ys)) / area
        w2 = 1.0 - w0 - w1
        mask_tri = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if not np.any(mask_tri):
            return

        zt = w0 * z_0 + w1 * z_1 + w2 * z_2
        sub_z = self.zbuf[by0 : by1 + 1, bx0 : bx1 + 1]
        sub_id = self.idbuf[by0 : by1 + 1, bx0 : bx1 + 1]
        upd = mask_tri & (zt > sub_z)
        sub_z[upd] = zt[upd]
        sub_id[upd] = item_no

    def rasterize_face(self, face: TopoDS_Face, item_no: int, is_solid: bool) -> None:
        """Project a triangulated OCCT face and rasterize its triangles."""
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None or tri.NbNodes() == 0 or tri.NbTriangles() == 0:
            return

        trsf = loc.Transformation()
        flip = (face.Orientation() == TopAbs_REVERSED) ^ trsf.IsNegative()
        nb_n = tri.NbNodes()
        pts = np.empty((nb_n, 3), dtype=np.float64)
        for i in range(1, nb_n + 1):
            p = tri.Node(i).Transformed(trsf)
            pts[i - 1] = (p.X(), p.Y(), p.Z())

        rel = pts - self.po[None, :]
        u, v, z = rel @ self.px, rel @ self.py, rel @ self.pz
        gx = (
            self.view.center_x + (u - self.view.orig_cx) * self.view.scale - self.x0
        ) * self.scale_px
        gy = (
            self.view.center_y + (-v - self.view.orig_cy) * self.view.scale - self.y0
        ) * self.scale_px

        for ti in range(1, tri.NbTriangles() + 1):
            i1, i2, i3 = tri.Triangle(ti).Get()
            if flip:
                i2, i3 = i3, i2
            i1, i2, i3 = i1 - 1, i2 - 1, i3 - 1
            self.rasterize_triangle(
                (float(gx[i1]), float(gy[i1]), float(z[i1])),
                (float(gx[i2]), float(gy[i2]), float(z[i2])),
                (float(gx[i3]), float(gy[i3]), float(z[i3])),
                item_no,
                is_solid,
            )

    def rasterize_bom_items(
        self,
        bom_items: list[BOMItem],
        grouped: dict[str, list[Shape[Any]]],
    ) -> None:
        """Tessellate and rasterize all grouped BOM component shapes into the Z-buffer."""
        for item in bom_items:
            for shape in grouped.get(item.description, []):
                if shape.wrapped is None:
                    continue
                lin_defl = max(0.35, float(shape.bounding_box().diagonal) / 220.0)
                BRepMesh_IncrementalMesh(shape.wrapped, lin_defl, False, 0.5, True)
                is_solid = isinstance(shape, (bd.Solid, bd.Compound)) and bool(shape.solids())
                for bface in shape.faces():
                    if bface.wrapped is not None:
                        self.rasterize_face(bface.wrapped, item.item_no, is_solid)

    def pick_pole_target(
        self,
        item_no: int,
        prev_pts: list[tuple[float, float]],
        xx_mm: NDArray[np.float64],
        yy_mm: NDArray[np.float64],
    ) -> tuple[float, float]:
        """Select the deepest well-separated visible sheet point for ``item_no`` via EDT."""
        mask = self.idbuf == item_no
        edt_mm = np.asarray(distance_transform_edt(mask), dtype=np.float64) / self.scale_px
        max_e = float(np.max(edt_mm))
        cand = mask & (edt_mm >= max(0.55 * max_e, min(max_e, 1.8)))
        if not np.any(cand):
            cand = mask
        score = np.where(cand, edt_mm, -1e9)
        if prev_pts:
            dmin = np.full((self.height_px, self.width_px), 1e9, dtype=np.float64)
            for px0, py0 in prev_pts:
                dmin = np.minimum(dmin, np.hypot(xx_mm - px0, yy_mm - py0))
            score = np.where(cand, edt_mm + 0.65 * np.minimum(dmin, 14.0), -1e9)
        iy, ix = np.unravel_index(int(np.argmax(score)), score.shape)
        return (float(self.x0 + int(ix) / self.scale_px), float(self.y0 + int(iy) / self.scale_px))


def _pick_visible_component_targets(
    assembly: bd.Compound,
    target_view: SheetView,
    bom_items: list[BOMItem],
) -> list[tuple[int, tuple[float, float]]]:
    """Select well-separated visible surface anchor points in ``target_view`` for each BOM item.

    Rasterizes each grouped component into a lightweight orthographic per-pixel Z-buffer and
    computes the pole of inaccessibility (exact Euclidean distance transform) of each item's
    unoccluded projected mask so leaders land solidly inside visible material instead of hollow
    bores or occluded internal centroids.
    """
    grouped = _group_components_by_label(extract_assembly_components(assembly))
    grid = _ZBufferGrid.from_view(target_view)
    if grid is None:
        return [
            (item.item_no, _fallback_component_target(part_list[0], target_view))
            for item in bom_items
            if (part_list := grouped.get(item.description, []))
        ]

    grid.rasterize_bom_items(bom_items, grouped)

    counts = {item.item_no: int((grid.idbuf == item.item_no).sum()) for item in bom_items}
    order = sorted(bom_items, key=lambda it: (counts[it.item_no], it.item_no))
    yy_mm = grid.y0 + np.arange(grid.height_px, dtype=np.float64)[:, None] / grid.scale_px
    xx_mm = grid.x0 + np.arange(grid.width_px, dtype=np.float64)[None, :] / grid.scale_px

    chosen: dict[int, tuple[float, float]] = {}
    prev_pts: list[tuple[float, float]] = []
    for item in order:
        part_list = grouped.get(item.description, [])
        if not part_list:
            continue
        pt = (
            _fallback_component_target(part_list[0], target_view)
            if counts[item.item_no] == 0
            else grid.pick_pole_target(item.item_no, prev_pts, xx_mm, yy_mm)
        )
        chosen[item.item_no] = pt
        prev_pts.append(pt)

    return [(item.item_no, chosen[item.item_no]) for item in bom_items if item.item_no in chosen]


def add_assembly_bom_and_balloons(
    sheet: DrawingSheet,
    assembly: bd.Compound,
    target_view: SheetView,
    balloon_distance: float = 30.0,
    balloon_radius: float = 4.5,
    balloon_terminator: str = "dot",
    *,
    gpu: bool = False,
) -> tuple[list[BOMItem], list[BOMBalloon]]:
    """Populate sheet BOM items and place non-overlapping balloon callouts on ``target_view``.

    Uses per-pixel Z-buffer visibility + Euclidean distance transform (pole of inaccessibility)
    so each balloon leader lands on visible solid material of its component, and places the
    balloons via ``place_balloons_sdf`` strictly outside the view silhouette without crossing
    leaders or overlapping view labels, tables, or other annotations (ISO 6433).

    Args:
        sheet: Target `DrawingSheet`.
        assembly: `Compound` assembly containing child components.
        target_view: `SheetView` (typically Isometric or Front) to place balloon callouts on.
        balloon_distance: Radial search envelope hint in paper mm from each visible target
            to its balloon circle.
        balloon_radius: Radius of the balloon circle in paper mm.
        balloon_terminator: Terminator type at target: `'dot'` (inside body) or
            `'arrow'` (on edge).
        gpu: Whether SDF computation may use WebGPU JFA+1 instead of CPU SciPy EDT.

    Returns:
        Tuple of `(bom_items, balloons)` placed on the sheet.
    """
    from build123d_techdraw.layout.auto_dimension import place_balloons_sdf

    bom_items = generate_assembly_bom(assembly)
    sheet.bom_items = bom_items

    targets = _pick_visible_component_targets(assembly, target_view, bom_items)
    if not targets:
        return bom_items, []

    min_dist_mm = max(10.0, float(balloon_radius) * 2.2)
    max_dist_mm = max(
        float(balloon_distance) * 1.5,
        0.5 * math.hypot(target_view.width, target_view.height) + 25.0,
        55.0,
    )
    balloons = place_balloons_sdf(
        sheet,
        target_view,
        targets,
        gpu=gpu,
        radius_mm=balloon_radius,
        terminator=balloon_terminator,
        min_dist_mm=min_dist_mm,
        max_dist_mm=max_dist_mm,
    )

    return bom_items, balloons
