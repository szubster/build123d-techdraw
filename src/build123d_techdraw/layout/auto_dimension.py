"""Smart collision-avoiding auto-dimension materialization and SDF placement.

Pure feature-to-view planning lives in ``layout.dim_planner`` (`plan_dimensions`,
`DimensionPlan`). This module materializes a `DimensionPlan` onto a live
`DrawingSheet` using ISO 129-1 / ASME Y14.5 stacking (`layout.dim_stacking`),
2D occupancy (`layout.occupancy`), and optional GPU/CPU Jump-Flooding SDF
clearance (`gpu.sdf`), and exposes standalone SDF balloon/leader placers.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Literal

import build123d as bd

from build123d_techdraw.annotations.base import Annotation, BBox2D
from build123d_techdraw.annotations.callouts import (
    BOMBalloon,
    HoleCallout,
    LeaderNote,
)
from build123d_techdraw.annotations.centerlines import Centerline
from build123d_techdraw.annotations.dimensions import format_dimension_value
from build123d_techdraw.core.view import ViewType
from build123d_techdraw.gpu.sdf import (
    SheetDistanceField,
    compute_sheet_sdf,
)
from build123d_techdraw.layout.dim_planner import (
    DimensionPlan,
    PlannedBoltCircleSpec,
    PlannedCenterlineSpec,
    PlannedHoleCalloutSpec,
    PlannedHoleCandidate,
    PlannedLeaderSpec,
    PlannedLinearSpec,
    plan_dimensions,
)
from build123d_techdraw.layout.dim_stacking import PlannedLinearDim, place_stacked_linear_dims
from build123d_techdraw.layout.occupancy import (
    SheetOccupancy,
    bbox_is_linter_clean,
    find_collision_free_leader_offset,
    is_linter_clean_leader,
    leader_shelf_bbox,
    peer_target_boxes,
)

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet
    from build123d_techdraw.core.view import SheetView

__all__ = [
    "apply_dimension_plan",
    "auto_dimension_sheet",
    "auto_dimension_view",
    "auto_dimension_views",
    "place_balloons_sdf",
    "place_leaders_sdf",
]


def _estimate_hole_callout_shelf(callout_kwargs: Mapping[str, Any]) -> float:
    """Estimate horizontal shelf length (mm) for a ``HoleCallout`` without side effects."""
    qty = callout_kwargs.get("quantity")
    qty_prefix = f"{qty}x " if (isinstance(qty, int) and qty > 1) else ""
    dia = callout_kwargs.get("diameter")
    dia_str = f"⌀{format_dimension_value(float(dia))}" if dia is not None else "⌀"
    tol = callout_kwargs.get("tolerance")
    tol_str = f" {tol}" if tol is not None else ""
    depth = callout_kwargs.get("depth")
    if depth is None or (isinstance(depth, str) and depth.upper() == "THRU"):
        depth_str = " THRU"
    elif isinstance(depth, (int, float)):
        depth_str = f" ↧{format_dimension_value(float(depth))}"
    elif isinstance(depth, str) and depth.strip():
        depth_str = f" {depth.strip()}"
    else:
        depth_str = ""
    csink_dia = callout_kwargs.get("countersink_dia")
    csink_ang = callout_kwargs.get("countersink_angle", 90.0)
    csink_str = (
        f" ⌵ ⌀{format_dimension_value(float(csink_dia))} × {format_dimension_value(float(csink_ang))}°"
        if csink_dia is not None
        else ""
    )
    cbore_dia = callout_kwargs.get("counterbore_dia")
    cbore_depth = callout_kwargs.get("counterbore_depth")
    cbore_str = ""
    if cbore_dia is not None:
        cbore_str = f" ⌴ ⌀{format_dimension_value(float(cbore_dia))}"
        if cbore_depth is not None:
            cbore_str += f" ↧{format_dimension_value(float(cbore_depth))}"

    formatted = f"{qty_prefix}{dia_str}{tol_str}{depth_str}{csink_str}{cbore_str}"
    return max(18.0, len(formatted) * 1.48 + 3.0)


def _estimate_leader_box_size(
    lines: Sequence[str],
    font_size: float,
    shelf_length: float | None = None,
) -> tuple[float, float]:
    """Return ``(eff_shelf_mm, text_height_mm)`` for a multi-line ``LeaderNote``."""
    max_chars = max((len(line) for line in lines), default=6)
    eff_shelf = (
        float(shelf_length)
        if shelf_length is not None
        else max(18.0, max_chars * (font_size * 0.62) + 4.5)
    )
    text_h = max(8.0, 3.4 * len(lines) + 3.0)
    return eff_shelf, text_h


def _find_sdf_leader_elbow(
    target_sheet: tuple[float, float],
    shelf_length: float,
    text_height: float,
    occupancy: SheetOccupancy,
    sdf: SheetDistanceField,
    reserved_target_boxes: Sequence[BBox2D] = (),
) -> tuple[float, float]:
    """Search the 2D SDF for a linter-clean leader elbow, relaxing peer boxes on retry."""
    elbow_offset = sdf.find_best_leader_elbow(
        target_sheet,
        shelf_length_mm=shelf_length,
        text_height_mm=text_height,
        min_dist_mm=12.0,
        max_dist_mm=65.0,
        avoid_leader_crossings=True,
        validator=lambda off: is_linter_clean_leader(
            target_sheet, off, shelf_length, occupancy, reserved_target_boxes
        ),
    )
    if reserved_target_boxes and not is_linter_clean_leader(
        target_sheet, elbow_offset, shelf_length, occupancy
    ):
        elbow_offset = sdf.find_best_leader_elbow(
            target_sheet,
            shelf_length_mm=shelf_length,
            text_height_mm=text_height,
            min_dist_mm=12.0,
            max_dist_mm=65.0,
            avoid_leader_crossings=True,
            validator=lambda off: is_linter_clean_leader(
                target_sheet, off, shelf_length, occupancy
            ),
        )
    return elbow_offset


def _register_sdf_leader(
    sdf: SheetDistanceField,
    target_sheet: tuple[float, float],
    elbow_offset: tuple[float, float],
    shelf_length: float,
    text_height: float,
) -> None:
    """Mark a placed leader shelf and diagonal leader segment in ``sdf``."""
    shelf_box = leader_shelf_bbox(
        target_sheet, elbow_offset, shelf_length, text_height_mm=text_height
    )
    sdf.mark_occupied_box(shelf_box, pad_mm=1.5)
    sdf.register_leader_segment(
        target_sheet,
        (target_sheet[0] + elbow_offset[0], target_sheet[1] + elbow_offset[1]),
    )


def _place_sdf_callout(
    view: SheetView,
    target_sheet: tuple[float, float],
    occupancy: SheetOccupancy,
    sdf: SheetDistanceField,
    shelf_length: float | None = None,
    reserved_target_boxes: Sequence[BBox2D] = (),
    **callout_kwargs: Any,
) -> HoleCallout:
    """Place a ``HoleCallout`` using the 2D SDF into a clear sheet or concave pocket."""
    est_shelf = (
        float(shelf_length)
        if shelf_length is not None
        else _estimate_hole_callout_shelf(callout_kwargs)
    )
    elbow_offset = _find_sdf_leader_elbow(
        target_sheet, est_shelf, 8.0, occupancy, sdf, reserved_target_boxes
    )
    hc = HoleCallout(
        center=target_sheet,
        elbow_offset=elbow_offset,
        shelf_length=est_shelf,
        view=view,
        **callout_kwargs,
    )
    occupancy.register(hc)
    _register_sdf_leader(sdf, target_sheet, elbow_offset, est_shelf, 8.0)
    return hc


def _place_collision_free_callout(
    view: SheetView,
    target_sheet: tuple[float, float],
    occupancy: SheetOccupancy,
    shelf_length: float = 20.0,
    **callout_kwargs: Any,
) -> HoleCallout:
    """Place a ``HoleCallout`` at the first collision-free outward leader position."""
    eff_shelf = max(float(shelf_length), _estimate_hole_callout_shelf(callout_kwargs))
    best_offset = find_collision_free_leader_offset(
        view,
        target_sheet,
        occupancy,
        eff_shelf,
        strict_distances=(18.0, 26.0, 34.0),
        relaxed_distances=(18.0, 26.0),
        require_linter_clean=False,
    )
    hc = HoleCallout(
        center=target_sheet,
        elbow_offset=best_offset,
        shelf_length=eff_shelf,
        view=view,
        **callout_kwargs,
    )
    occupancy.register(hc)
    return hc


def _place_feature_callout(
    view: SheetView,
    target_sheet: tuple[float, float],
    lines: Sequence[str],
    occupancy: SheetOccupancy,
    active_sdf: SheetDistanceField | None,
    *,
    reserved_target_boxes: Sequence[BBox2D] = (),
    font_size: float = 2.8,
) -> LeaderNote:
    """Place a ``LeaderNote`` for a non-cylindrical feature with SDF or occupancy avoidance."""
    eff_shelf, text_h = _estimate_leader_box_size(lines, font_size)

    if active_sdf is not None:
        elbow_offset = _find_sdf_leader_elbow(
            target_sheet, eff_shelf, text_h, occupancy, active_sdf, reserved_target_boxes
        )
    else:
        elbow_offset = find_collision_free_leader_offset(
            view,
            target_sheet,
            occupancy,
            eff_shelf,
            strict_distances=(18.0, 26.0, 34.0),
            relaxed_distances=(18.0, 26.0, 34.0),
            require_linter_clean=True,
            reserved_target_boxes=reserved_target_boxes,
        )

    note = LeaderNote(
        target=target_sheet,
        lines=list(lines),
        elbow_offset=elbow_offset,
        shelf_length=eff_shelf,
        terminator="arrow",
        font_size=font_size,
        view=view,
    )
    occupancy.register(note)
    if active_sdf is not None:
        _register_sdf_leader(active_sdf, target_sheet, note.elbow_offset, eff_shelf, text_h)
    return note


def _hole_instance_score(
    target_sheet: tuple[float, float],
    occupancy: SheetOccupancy,
    sdf: SheetDistanceField,
) -> float:
    """Score a candidate hole instance by distance from stacked dims + local SDF ring clearance."""
    tx, ty = target_sheet
    dim_dist = min(
        (
            math.hypot(
                max(bb[0] - tx, 0.0, tx - bb[2]),
                max(bb[1] - ty, 0.0, ty - bb[3]),
            )
            for bb in occupancy.ann_bboxes
        ),
        default=40.0,
    )
    return min(dim_dist, 30.0) + _local_ring_clearance(sdf, target_sheet)


def _materialize_slot_centerlines(
    specs: Sequence[PlannedCenterlineSpec],
    views_map: Mapping[ViewType, SheetView],
) -> list[Annotation]:
    """Instantiate planned slot centerlines onto their target ``SheetView``s."""
    created: list[Annotation] = []
    for spec in specs:
        view = views_map.get(spec.view_type)
        if view is None:
            continue
        created.append(
            Centerline(
                start=spec.start_sheet,
                end=spec.end_sheet,
                overhang=spec.overhang,
                view=view,
            )
        )
    return created


def _materialize_linear_dims(
    specs: Sequence[PlannedLinearSpec],
    views_map: Mapping[ViewType, SheetView],
    occupancy: SheetOccupancy,
    all_views: Sequence[SheetView],
    active_sdf: SheetDistanceField | None,
) -> list[Annotation]:
    """Convert pure linear specs to ``PlannedLinearDim`` and stack them via ``dim_stacking``."""
    planned_linear: list[PlannedLinearDim] = []
    for spec in specs:
        view = views_map.get(spec.view_type)
        if view is None:
            continue
        planned_linear.append(
            PlannedLinearDim(
                view=view,
                orientation=spec.orientation,
                p1_sheet=spec.p1_sheet,
                p2_sheet=spec.p2_sheet,
                span_mm=spec.span_mm,
                prefix=spec.prefix,
                tolerance=spec.tolerance,
                preferred_side=spec.preferred_side,
            )
        )
    return list(place_stacked_linear_dims(planned_linear, occupancy, all_views, sdf=active_sdf))


def _materialize_bolt_circles(
    specs: Sequence[PlannedBoltCircleSpec],
    views_map: Mapping[ViewType, SheetView],
    occupancy: SheetOccupancy,
    active_sdf: SheetDistanceField | None,
) -> list[Annotation]:
    """Instantiate planned bolt circles and their associated hole callouts."""
    created: list[Annotation] = []
    for spec in specs:
        target_view = views_map.get(spec.view_type)
        if target_view is None:
            continue
        bc_ann = target_view.bolt_circle(
            center_model=spec.center_model,
            diameter_model=spec.diameter_model,
            num_holes=spec.num_holes,
        )
        created.append(bc_ann)
        bc_kwargs = spec.to_callout_kwargs()
        if active_sdf is not None:
            hc = _place_sdf_callout(
                target_view, spec.callout_target_sheet, occupancy, active_sdf, **bc_kwargs
            )
        else:
            hc = _place_collision_free_callout(
                target_view, spec.callout_target_sheet, occupancy, **bc_kwargs
            )
        created.append(hc)
    return created


def _materialize_hole_callouts(
    specs: Sequence[PlannedHoleCalloutSpec],
    pending_leaders: Sequence[PlannedLeaderSpec],
    views_map: Mapping[ViewType, SheetView],
    occupancy: SheetOccupancy,
    active_sdf: SheetDistanceField | None,
) -> list[Annotation]:
    """Place grouped hole callouts, choosing the clearest repeated instance under SDF."""
    if not specs:
        return []

    pending_holes: list[tuple[SheetView, PlannedHoleCandidate]] = []
    for spec in specs:
        valid_cands = [c for c in spec.candidates if c.view_type in views_map]
        if not valid_cands:
            continue
        if active_sdf is not None and len(valid_cands) > 1:
            chosen = max(
                valid_cands,
                key=lambda c: _hole_instance_score(c.target_sheet, occupancy, active_sdf),
            )
        else:
            chosen = valid_cands[0]
        pending_holes.append((views_map[chosen.view_type], chosen))

    if active_sdf is None:
        return [
            _place_collision_free_callout(
                view, cand.target_sheet, occupancy, **cand.to_callout_kwargs()
            )
            for view, cand in pending_holes
        ]

    # Place widest / tightest hole callouts first while protecting peer targets
    # from being swallowed inside another callout's leader_bbox_2d.
    hole_order = sorted(
        range(len(pending_holes)),
        key=lambda idx: (
            -_estimate_hole_callout_shelf(pending_holes[idx][1].to_callout_kwargs()),
            _local_ring_clearance(active_sdf, pending_holes[idx][1].target_sheet),
            idx,
        ),
    )
    leader_points = [ldr.target_sheet for ldr in pending_leaders if ldr.view_type in views_map]
    placed_holes: dict[int, HoleCallout] = {}
    remaining_indices = set(hole_order)
    for idx in hole_order:
        remaining_indices.discard(idx)
        view, cand = pending_holes[idx]
        peer_boxes = peer_target_boxes(
            cand.target_sheet,
            [pending_holes[j][1].target_sheet for j in remaining_indices] + leader_points,
        )
        placed_holes[idx] = _place_sdf_callout(
            view,
            cand.target_sheet,
            occupancy,
            active_sdf,
            reserved_target_boxes=peer_boxes,
            **cand.to_callout_kwargs(),
        )
    return [placed_holes[idx] for idx in range(len(pending_holes))]


def _materialize_feature_callouts(
    specs: Sequence[PlannedLeaderSpec],
    views_map: Mapping[ViewType, SheetView],
    occupancy: SheetOccupancy,
    active_sdf: SheetDistanceField | None,
) -> list[Annotation]:
    """Place planned non-cylindrical feature ``LeaderNote`` annotations."""
    resolved = [(views_map[spec.view_type], spec) for spec in specs if spec.view_type in views_map]
    if not resolved:
        return []

    if active_sdf is None:
        return [
            _place_feature_callout(
                view,
                spec.target_sheet,
                spec.lines,
                occupancy,
                None,
                font_size=spec.font_size,
            )
            for view, spec in resolved
        ]

    callout_order = sorted(
        range(len(resolved)),
        key=lambda idx: (_local_ring_clearance(active_sdf, resolved[idx][1].target_sheet), idx),
    )
    placed_notes: dict[int, LeaderNote] = {}
    remaining_notes = set(callout_order)
    for idx in callout_order:
        remaining_notes.discard(idx)
        view, spec = resolved[idx]
        peer_boxes = peer_target_boxes(
            spec.target_sheet, [resolved[j][1].target_sheet for j in remaining_notes]
        )
        placed_notes[idx] = _place_feature_callout(
            view,
            spec.target_sheet,
            spec.lines,
            occupancy,
            active_sdf,
            reserved_target_boxes=peer_boxes,
            font_size=spec.font_size,
        )
    return [placed_notes[idx] for idx in range(len(resolved))]


def apply_dimension_plan(
    sheet: DrawingSheet,
    plan: DimensionPlan,
    views_map: Mapping[ViewType, SheetView],
    *,
    use_sdf: bool = False,
    gpu: bool | None = None,
    sdf: SheetDistanceField | None = None,
) -> list[Annotation]:
    """Materialize a pure ``DimensionPlan`` onto ``sheet`` with collision-avoiding placement."""
    if not views_map:
        return []

    occupancy = SheetOccupancy(sheet)
    active_sdf: SheetDistanceField | None = (
        sdf if sdf is not None else (compute_sheet_sdf(sheet, gpu=gpu) if use_sdf else None)
    )
    all_views = list(sheet.views)

    created: list[Annotation] = []
    # Materialize slot centerlines first, then stack linear dimensions so callouts route around them.
    created.extend(_materialize_slot_centerlines(plan.centerlines, views_map))
    created.extend(
        _materialize_linear_dims(plan.linear_dims, views_map, occupancy, all_views, active_sdf)
    )
    created.extend(_materialize_bolt_circles(plan.bolt_circles, views_map, occupancy, active_sdf))
    created.extend(
        _materialize_hole_callouts(
            plan.hole_callouts, plan.leaders, views_map, occupancy, active_sdf
        )
    )
    created.extend(_materialize_feature_callouts(plan.leaders, views_map, occupancy, active_sdf))
    return created


def auto_dimension_views(
    sheet: DrawingSheet,
    shape: bd.Solid | bd.Compound | Any,
    views_map: dict[ViewType, SheetView],
    tolerance: str | None = None,
    infer_threads: bool = False,
    *,
    use_sdf: bool = False,
    gpu: bool | None = None,
    sdf: SheetDistanceField | None = None,
) -> list[Annotation]:
    """Automatically dimension a set of orthographic views with canonical view de-duplication
    and ISO 129-1 / ASME Y14.5 collision-avoiding stacking.

    When `use_sdf=True` (opt-in), builds a 2D Euclidean `SheetDistanceField`
    (on WebGPU via JFA+1 when available, or exact CPU SciPy EDT fallback) and uses it to
    place stacked dimensions and hole callouts into truly clear concave/sheet pockets
    while avoiding contour and leader crossings.
    """
    if not views_map:
        return []

    plan = plan_dimensions(
        shape,
        views_map,
        tolerance=tolerance,
        infer_threads=infer_threads,
    )
    return apply_dimension_plan(
        sheet,
        plan,
        views_map,
        use_sdf=use_sdf,
        gpu=gpu,
        sdf=sdf,
    )


def auto_dimension_view(
    view: SheetView,
    shape: bd.Solid | bd.Compound | Any | None = None,
    tolerance: str | None = None,
    infer_threads: bool = False,
    *,
    use_sdf: bool = False,
    gpu: bool | None = None,
    sdf: SheetDistanceField | None = None,
) -> list[Annotation]:
    """Automatically dimension a single SheetView with collision-avoiding stacking."""
    target_shape = shape if shape is not None else view.shape
    if target_shape is None or view.sheet is None:
        return []
    return auto_dimension_views(
        sheet=view.sheet,
        shape=target_shape,
        views_map={view.view_type: view},
        tolerance=tolerance,
        infer_threads=infer_threads,
        use_sdf=use_sdf,
        gpu=gpu,
        sdf=sdf,
    )


def auto_dimension_sheet(
    sheet: DrawingSheet,
    shape: bd.Solid | bd.Compound | Any | None = None,
    *,
    tolerance: str | None = None,
    infer_threads: bool = False,
    use_sdf: bool = False,
    gpu: bool | None = None,
    sdf: SheetDistanceField | None = None,
) -> list[Annotation]:
    """Automatically dimension all orthographic views currently placed on ``sheet``.

    Resolves ``shape`` from the first view with an attached 3D model when omitted.
    Set ``use_sdf=True`` to enable GPU/CPU Jump-Flooding SDF smart placement.
    """
    views_map: dict[ViewType, SheetView] = {}
    resolved_shape = shape
    for view in sheet.views:
        if view.view_type not in views_map:
            views_map[view.view_type] = view
        if resolved_shape is None and view.shape is not None:
            resolved_shape = view.shape
    if resolved_shape is None or not views_map:
        return []
    return auto_dimension_views(
        sheet=sheet,
        shape=resolved_shape,
        views_map=views_map,
        tolerance=tolerance,
        infer_threads=infer_threads,
        use_sdf=use_sdf,
        gpu=gpu,
        sdf=sdf,
    )


def _resolve_target_xy(
    raw_xy: tuple[float, float],
    view: SheetView | None,
    coord_space: Literal["sheet", "model"],
) -> tuple[float, float]:
    """Convert a 2D target point to sheet paper millimetres."""
    if coord_space == "model" and view is not None:
        return view.to_sheet_coords(float(raw_xy[0]), float(raw_xy[1]))
    return (float(raw_xy[0]), float(raw_xy[1]))


def _local_ring_clearance(
    sdf: SheetDistanceField, xy: tuple[float, float], radius_mm: float = 14.0
) -> float:
    """Mean SDF clearance on a small ring around ``xy`` (used to prioritize tight targets)."""
    tx, ty = xy
    total = 0.0
    n_samples = 12
    for i in range(n_samples):
        ang = (2.0 * math.pi * i) / n_samples
        total += sdf.query_clearance(tx + radius_mm * math.cos(ang), ty + radius_mm * math.sin(ang))
    return total / n_samples


def place_balloons_sdf(
    sheet: DrawingSheet,
    view: SheetView | None,
    targets: Sequence[tuple[int, tuple[float, float]]],
    *,
    gpu: bool | None = None,
    radius_mm: float = 4.0,
    terminator: str = "dot",
    min_dist_mm: float = 10.0,
    max_dist_mm: float = 55.0,
    coord_space: Literal["sheet", "model"] = "sheet",
    sdf: SheetDistanceField | None = None,
) -> list[BOMBalloon]:
    """Place dense BOM balloons around complex or concave parts using a 2D SDF.

    Args:
        sheet: Target `DrawingSheet`.
        view: Optional `SheetView` owning the targets (balloons are attached to it).
        targets: Sequence of `(item_no, (x, y))` pairs in sheet mm (or model 2D mm when
            `coord_space="model"`).
        gpu: Optional GPU override (`True` / `False` / `None` auto).
        radius_mm: Balloon circle radius in paper millimetres (default `4.0`).
        terminator: Leader terminator style (`"dot"` or `"arrow"`).
        min_dist_mm: Minimum leader reach from target to balloon center (mm).
        max_dist_mm: Maximum initial search reach from target to balloon center (mm).
        coord_space: Coordinate system of target coordinates (`"sheet"` or `"model"`).
        sdf: Optional precomputed `SheetDistanceField` updated in place.

    Returns:
        List of placed `BOMBalloon` annotations in the same order as `targets`.
    """
    if not targets:
        return []

    active_sdf = sdf if sdf is not None else compute_sheet_sdf(sheet, gpu=gpu)
    occupancy = SheetOccupancy(sheet)
    resolved: list[tuple[int, tuple[float, float]]] = [
        (int(item_no), _resolve_target_xy(xy, view, coord_space)) for item_no, xy in targets
    ]

    # Place tightest / most interior targets first so outer balloons don't steal their pockets.
    order = sorted(
        range(len(resolved)),
        key=lambda idx: (_local_ring_clearance(active_sdf, resolved[idx][1]), idx),
    )

    placed_by_idx: dict[int, BOMBalloon] = {}
    box_size = (2.0 * radius_mm, 2.0 * radius_mm)

    def _is_linter_clean_balloon(center_xy: tuple[float, float]) -> bool:
        bx, by = center_xy
        return bbox_is_linter_clean(
            (bx - radius_mm, by - radius_mm, bx + radius_mm, by + radius_mm), occupancy
        )

    for idx in order:
        item_no, target_sheet = resolved[idx]
        center_xy = active_sdf.find_best_callout_position(
            target_sheet,
            box_size,
            min_dist_mm=min_dist_mm,
            max_dist_mm=max_dist_mm,
            avoid_leader_crossings=True,
            validator=_is_linter_clean_balloon,
        )
        balloon = sheet.add_balloon(
            item_no=item_no,
            target=target_sheet,
            balloon_center=center_xy,
            radius=radius_mm,
            terminator=terminator,
        )
        if view is not None:
            balloon.view = view
            if balloon not in view.annotations:
                view.annotations.append(balloon)

        occupancy.register(balloon)
        active_sdf.mark_occupied_box(balloon.bounding_box_2d(), pad_mm=1.5)
        active_sdf.register_leader_segment(target_sheet, center_xy)
        placed_by_idx[idx] = balloon

    return [placed_by_idx[i] for i in range(len(resolved))]


def place_leaders_sdf(
    sheet: DrawingSheet,
    view: SheetView | None,
    targets: Sequence[tuple[tuple[float, float], str | Sequence[str]]],
    *,
    gpu: bool | None = None,
    shelf_length: float | None = None,
    terminator: str = "arrow",
    font_size: float = 2.8,
    min_dist_mm: float = 12.0,
    max_dist_mm: float = 65.0,
    coord_space: Literal["sheet", "model"] = "sheet",
    sdf: SheetDistanceField | None = None,
) -> list[LeaderNote]:
    """Place multiple `LeaderNote` callouts cleanly using a 2D SDF with zero lint warnings.

    Args:
        sheet: Target `DrawingSheet`.
        view: Optional `SheetView` owning the targets.
        targets: Sequence of `((x, y), text_or_lines)` pairs in sheet mm (or model 2D mm
            when `coord_space="model"`).
        gpu: Optional GPU override (`True` / `False` / `None` auto).
        shelf_length: Fixed horizontal shelf length (mm), or `None` to auto-size from text.
        terminator: Leader terminator style (`"arrow"` or `"dot"`).
        font_size: Leader text height in paper mm (default `2.8`).
        min_dist_mm: Minimum leader reach from target to elbow (mm).
        max_dist_mm: Maximum initial search reach from target to elbow (mm).
        coord_space: Coordinate system of target coordinates (`"sheet"` or `"model"`).
        sdf: Optional precomputed `SheetDistanceField` updated in place.

    Returns:
        List of placed `LeaderNote` annotations in the same order as `targets`.
    """
    if not targets:
        return []

    active_sdf = sdf if sdf is not None else compute_sheet_sdf(sheet, gpu=gpu)
    occupancy = SheetOccupancy(sheet)

    resolved: list[tuple[tuple[float, float], list[str]]] = []
    for raw_xy, raw_text in targets:
        lines = [raw_text] if isinstance(raw_text, str) else [str(s) for s in raw_text]
        resolved.append((_resolve_target_xy(raw_xy, view, coord_space), lines))

    order = sorted(
        range(len(resolved)),
        key=lambda idx: (_local_ring_clearance(active_sdf, resolved[idx][0]), idx),
    )

    placed_by_idx: dict[int, LeaderNote] = {}
    remaining = set(order)

    for idx in order:
        remaining.discard(idx)
        target_sheet, lines = resolved[idx]
        eff_shelf, text_h = _estimate_leader_box_size(lines, font_size, shelf_length=shelf_length)
        peer_boxes = peer_target_boxes(target_sheet, [resolved[j][0] for j in remaining])

        def _validate_leader(
            off: tuple[float, float],
            *,
            ts: tuple[float, float] = target_sheet,
            sl: float = eff_shelf,
            pb: list[BBox2D] = peer_boxes,
        ) -> bool:
            return is_linter_clean_leader(ts, off, sl, occupancy, pb)

        elbow_offset = active_sdf.find_best_leader_elbow(
            target_sheet,
            shelf_length_mm=eff_shelf,
            text_height_mm=text_h,
            min_dist_mm=min_dist_mm,
            max_dist_mm=max_dist_mm,
            avoid_leader_crossings=True,
            validator=_validate_leader,
        )

        note = sheet.add_leader_note(
            target=target_sheet,
            lines=lines,
            elbow_offset=elbow_offset,
            shelf_length=eff_shelf,
            terminator=terminator,
        )
        note.font_size = font_size
        if view is not None:
            note.view = view
            if note not in view.annotations:
                view.annotations.append(note)

        occupancy.register(note)
        _register_sdf_leader(active_sdf, target_sheet, elbow_offset, eff_shelf, text_h)
        placed_by_idx[idx] = note

    return [placed_by_idx[i] for i in range(len(resolved))]
