"""Smart collision-avoiding auto-dimension placement and canonical view de-duplication.

Implements ISO 129-1 / ASME Y14.5 dimension stacking (10 mm first offset from
geometry contour, 7 mm step between parallel dimension lines) and assigns each
recognized 3D feature to a single canonical orthographic view to prevent
duplicate dimensions across views.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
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
from build123d_techdraw.core.view import VIEW_VECTORS, ViewType
from build123d_techdraw.gpu.sdf import (
    SheetDistanceField,
    compute_sheet_sdf,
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
from build123d_techdraw.recognizers.features import (
    RecognizedFeatures,
    recognize_features,
)

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet
    from build123d_techdraw.core.view import SheetView


def _pick_view(
    views_map: dict[ViewType, SheetView],
    candidates: list[ViewType],
) -> SheetView | None:
    """Return the first available SheetView matching candidate ViewTypes."""
    for vt in candidates:
        if vt in views_map:
            return views_map[vt]
    return None


def _estimate_hole_callout_shelf(callout_kwargs: dict[str, Any]) -> float:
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

    elbow_offset = sdf.find_best_leader_elbow(
        target_sheet,
        shelf_length_mm=est_shelf,
        text_height_mm=8.0,
        min_dist_mm=12.0,
        max_dist_mm=65.0,
        avoid_leader_crossings=True,
        validator=lambda off: is_linter_clean_leader(
            target_sheet, off, est_shelf, occupancy, reserved_target_boxes
        ),
    )
    if reserved_target_boxes and not is_linter_clean_leader(
        target_sheet, elbow_offset, est_shelf, occupancy
    ):
        elbow_offset = sdf.find_best_leader_elbow(
            target_sheet,
            shelf_length_mm=est_shelf,
            text_height_mm=8.0,
            min_dist_mm=12.0,
            max_dist_mm=65.0,
            avoid_leader_crossings=True,
            validator=lambda off: is_linter_clean_leader(target_sheet, off, est_shelf, occupancy),
        )

    hc = HoleCallout(
        center=target_sheet,
        elbow_offset=elbow_offset,
        shelf_length=est_shelf,
        view=view,
        **callout_kwargs,
    )
    occupancy.register(hc)
    shelf_box = leader_shelf_bbox(target_sheet, elbow_offset, est_shelf, text_height_mm=8.0)
    sdf.mark_occupied_box(shelf_box, pad_mm=1.5)
    sdf.register_leader_segment(
        target_sheet,
        (target_sheet[0] + elbow_offset[0], target_sheet[1] + elbow_offset[1]),
    )
    return hc


def _place_collision_free_callout(
    view: SheetView,
    target_sheet: tuple[float, float],
    occupancy: SheetOccupancy,
    shelf_length: float = 20.0,
    **callout_kwargs: Any,
) -> HoleCallout:
    """Place a HoleCallout at the first collision-free outward leader position."""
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


def _pick_feature_views(
    views_map: dict[ViewType, SheetView],
    axis_dir: tuple[float, float, float],
) -> tuple[SheetView | None, SheetView | None]:
    """Return ``(plan_view, elev_view)`` for a feature oriented along ``axis_dir``."""
    ax, ay, az = axis_dir
    if abs(az) > 0.8:
        plan_v = _pick_view(views_map, [ViewType.TOP, ViewType.BOTTOM])
        elev_v = _pick_view(
            views_map, [ViewType.FRONT, ViewType.RIGHT, ViewType.LEFT, ViewType.REAR]
        )
        return plan_v, elev_v
    if abs(ay) > 0.8:
        plan_v = _pick_view(views_map, [ViewType.FRONT, ViewType.REAR])
        elev_v = _pick_view(
            views_map, [ViewType.RIGHT, ViewType.LEFT, ViewType.TOP, ViewType.BOTTOM]
        )
        return plan_v, elev_v
    if abs(ax) > 0.8:
        plan_v = _pick_view(views_map, [ViewType.RIGHT, ViewType.LEFT])
        elev_v = _pick_view(
            views_map, [ViewType.FRONT, ViewType.TOP, ViewType.REAR, ViewType.BOTTOM]
        )
        return plan_v, elev_v

    best_plan: SheetView | None = None
    best_plan_dot = -1.0
    best_elev: SheetView | None = None
    best_elev_dot = 2.0
    for vt, view in views_map.items():
        if vt not in VIEW_VECTORS:
            continue
        lx, ly, lz = VIEW_VECTORS[vt][0]
        l_norm = math.sqrt(lx * lx + ly * ly + lz * lz) or 1.0
        dot = abs((ax * lx + ay * ly + az * lz) / l_norm)
        if dot > best_plan_dot:
            best_plan_dot = dot
            best_plan = view
        if dot < best_elev_dot:
            best_elev_dot = dot
            best_elev = view
    return best_plan, best_elev


def _plan_span_on_view(
    view: SheetView,
    center_3d: tuple[float, float, float],
    dir_3d: tuple[float, float, float],
    span_model: float,
) -> tuple[str, float, float] | None:
    """Project a centered 3D span onto ``view``; return ``(orientation, p1, p2)`` if axis-aligned."""
    if span_model <= 1e-3:
        return None
    half = 0.5 * span_model
    cx, cy, cz = center_3d
    dx, dy, dz = dir_3d
    x1, y1 = view.to_sheet_3d(cx - half * dx, cy - half * dy, cz - half * dz)
    x2, y2 = view.to_sheet_3d(cx + half * dx, cy + half * dy, cz + half * dz)
    adx = abs(x2 - x1)
    ady = abs(y2 - y1)
    if ady < 0.05 and adx > 1e-3:
        return ("horizontal", x1, x2)
    if adx < 0.05 and ady > 1e-3:
        return ("vertical", y1, y2)
    return None


def _place_feature_callout(
    view: SheetView,
    target_sheet: tuple[float, float],
    lines: list[str],
    occupancy: SheetOccupancy,
    active_sdf: SheetDistanceField | None,
    *,
    reserved_target_boxes: Sequence[BBox2D] = (),
    font_size: float = 2.8,
) -> LeaderNote:
    """Place a ``LeaderNote`` for a non-cylindrical feature with SDF or occupancy avoidance."""
    max_chars = max((len(line) for line in lines), default=6)
    eff_shelf = max(18.0, max_chars * (font_size * 0.62) + 4.5)
    text_h = max(8.0, 3.4 * len(lines) + 3.0)

    if active_sdf is not None:
        elbow_offset = active_sdf.find_best_leader_elbow(
            target_sheet,
            shelf_length_mm=eff_shelf,
            text_height_mm=text_h,
            min_dist_mm=12.0,
            max_dist_mm=65.0,
            avoid_leader_crossings=True,
            validator=lambda off: is_linter_clean_leader(
                target_sheet, off, eff_shelf, occupancy, reserved_target_boxes
            ),
        )
        if reserved_target_boxes and not is_linter_clean_leader(
            target_sheet, elbow_offset, eff_shelf, occupancy
        ):
            elbow_offset = active_sdf.find_best_leader_elbow(
                target_sheet,
                shelf_length_mm=eff_shelf,
                text_height_mm=text_h,
                min_dist_mm=12.0,
                max_dist_mm=65.0,
                avoid_leader_crossings=True,
                validator=lambda off: is_linter_clean_leader(
                    target_sheet, off, eff_shelf, occupancy
                ),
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
        lines=lines,
        elbow_offset=elbow_offset,
        shelf_length=eff_shelf,
        terminator="arrow",
        font_size=font_size,
        view=view,
    )
    occupancy.register(note)
    if active_sdf is not None:
        shelf_box = leader_shelf_bbox(
            target_sheet, note.elbow_offset, eff_shelf, text_height_mm=text_h
        )
        active_sdf.mark_occupied_box(shelf_box, pad_mm=1.5)
        active_sdf.register_leader_segment(
            target_sheet,
            (target_sheet[0] + note.elbow_offset[0], target_sheet[1] + note.elbow_offset[1]),
        )
    return note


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

    occupancy = SheetOccupancy(sheet)
    active_sdf: SheetDistanceField | None = (
        sdf if sdf is not None else (compute_sheet_sdf(sheet, gpu=gpu) if use_sdf else None)
    )
    all_views = list(sheet.views)
    seen_features: set[tuple[Any, ...]] = set()
    planned_linear: list[PlannedLinearDim] = []
    created_annotations: list[Annotation] = []

    bbox = shape.bounding_box()
    min_x3, min_y3, min_z3 = float(bbox.min.X), float(bbox.min.Y), float(bbox.min.Z)
    max_x3, max_y3, max_z3 = float(bbox.max.X), float(bbox.max.Y), float(bbox.max.Z)
    env_x = max_x3 - min_x3
    env_y = max_y3 - min_y3
    env_z = max_z3 - min_z3

    front_v = _pick_view(views_map, [ViewType.FRONT, ViewType.REAR])
    top_v = _pick_view(views_map, [ViewType.TOP, ViewType.BOTTOM])

    env_cx = 0.5 * (min_x3 + max_x3)
    env_cy = 0.5 * (min_y3 + max_y3)
    env_cz = 0.5 * (min_z3 + max_z3)

    def _outer_corner_point(
        center_3d: tuple[float, float, float],
        l_dir: tuple[float, float, float],
        w_dir: tuple[float, float, float],
        off_l: float,
        off_w: float,
    ) -> tuple[float, float, float]:
        rel = (center_3d[0] - env_cx, center_3d[1] - env_cy, center_3d[2] - env_cz)
        s_l = -1.0 if (rel[0] * l_dir[0] + rel[1] * l_dir[1] + rel[2] * l_dir[2]) < 0.0 else 1.0
        s_w = -1.0 if (rel[0] * w_dir[0] + rel[1] * w_dir[1] + rel[2] * w_dir[2]) < 0.0 else 1.0
        return (
            center_3d[0] + s_l * off_l * l_dir[0] + s_w * off_w * w_dir[0],
            center_3d[1] + s_l * off_l * l_dir[1] + s_w * off_w * w_dir[1],
            center_3d[2] + s_l * off_l * l_dir[2] + s_w * off_w * w_dir[2],
        )

    feats: RecognizedFeatures = recognize_features(shape, infer_threads=infer_threads)
    pending_callouts: list[tuple[SheetView, tuple[float, float], list[str]]] = []

    known_axis_coords: dict[str, list[float]] = {
        "X": [min_x3, max_x3] + [s.step_coord for s in feats.steps if s.axis == "X"],
        "Y": [min_y3, max_y3] + [s.step_coord for s in feats.steps if s.axis == "Y"],
        "Z": [min_z3, max_z3] + [s.step_coord for s in feats.steps if s.axis == "Z"],
    }

    def _boss_height_covered_by_steps(
        center_3d: tuple[float, float, float],
        axis_dir: tuple[float, float, float],
        height: float,
    ) -> bool:
        ax, ay, az = axis_dir
        axis_idx: tuple[str, int] | None = (
            ("Z", 2)
            if abs(az) > 0.9
            else (("Y", 1) if abs(ay) > 0.9 else (("X", 0) if abs(ax) > 0.9 else None))
        )
        if axis_idx is None:
            return False
        ax_name, idx = axis_idx
        coords = known_axis_coords[ax_name]
        b_lo = center_3d[idx] - 0.5 * height
        b_hi = center_3d[idx] + 0.5 * height
        return any(abs(b_lo - c) < 0.25 for c in coords) and any(
            abs(b_hi - c) < 0.25 for c in coords
        )

    def _span_matches_envelope(span_model: float, dir_3d: tuple[float, float, float]) -> bool:
        ax, ay, az = (abs(c) for c in dir_3d)
        if ax > 0.9:
            return span_model >= env_x - 0.2
        if ay > 0.9:
            return span_model >= env_y - 0.2
        if az > 0.9:
            return span_model >= env_z - 0.2
        return False

    # ------------------------------------------------------------------
    # 1. Overall Envelope Dimensions (X, Y, Z) - each assigned once
    # ------------------------------------------------------------------
    v_x = _pick_view(views_map, [ViewType.FRONT, ViewType.TOP, ViewType.BOTTOM, ViewType.REAR])
    if v_x is not None and ("overall", "X") not in seen_features:
        seen_features.add(("overall", "X"))
        planned_linear.append(
            PlannedLinearDim(
                view=v_x,
                orientation="horizontal",
                p1_sheet=v_x.min_x,
                p2_sheet=v_x.max_x,
                span_mm=abs(v_x.max_x - v_x.min_x),
                tolerance=tolerance,
            )
        )

    v_z = _pick_view(views_map, [ViewType.FRONT, ViewType.RIGHT, ViewType.LEFT, ViewType.REAR])
    if v_z is not None and ("overall", "Z") not in seen_features:
        seen_features.add(("overall", "Z"))
        planned_linear.append(
            PlannedLinearDim(
                view=v_z,
                orientation="vertical",
                p1_sheet=v_z.min_y,
                p2_sheet=v_z.max_y,
                span_mm=abs(v_z.max_y - v_z.min_y),
                tolerance=tolerance,
            )
        )

    v_y = _pick_view(views_map, [ViewType.TOP, ViewType.RIGHT, ViewType.LEFT, ViewType.BOTTOM])
    if v_y is not None and ("overall", "Y") not in seen_features:
        seen_features.add(("overall", "Y"))
        if v_y.view_type in (ViewType.TOP, ViewType.BOTTOM):
            planned_linear.append(
                PlannedLinearDim(
                    view=v_y,
                    orientation="vertical",
                    p1_sheet=v_y.min_y,
                    p2_sheet=v_y.max_y,
                    span_mm=abs(v_y.max_y - v_y.min_y),
                    tolerance=tolerance,
                )
            )
        else:
            planned_linear.append(
                PlannedLinearDim(
                    view=v_y,
                    orientation="horizontal",
                    p1_sheet=v_y.min_x,
                    p2_sheet=v_y.max_x,
                    span_mm=abs(v_y.max_x - v_y.min_x),
                    tolerance=tolerance,
                )
            )

    # ------------------------------------------------------------------
    # 2. Planar Steps / Shoulders - canonical view per step axis
    # ------------------------------------------------------------------
    for step in feats.steps:
        feat_key = ("step", step.axis, round(step.step_coord, 2))
        if feat_key in seen_features:
            continue

        if step.axis == "X":
            target_v = _pick_view(
                views_map, [ViewType.FRONT, ViewType.TOP, ViewType.BOTTOM, ViewType.REAR]
            )
            if target_v is not None:
                seen_features.add(feat_key)
                p1 = target_v.to_sheet_3d(min_x3, min_y3, min_z3)[0]
                p2 = target_v.to_sheet_3d(step.step_coord, min_y3, min_z3)[0]
                planned_linear.append(
                    PlannedLinearDim(
                        view=target_v,
                        orientation="horizontal",
                        p1_sheet=p1,
                        p2_sheet=p2,
                        span_mm=abs(p2 - p1),
                    )
                )
        elif step.axis == "Z":
            target_v = _pick_view(
                views_map, [ViewType.FRONT, ViewType.RIGHT, ViewType.LEFT, ViewType.REAR]
            )
            if target_v is not None:
                seen_features.add(feat_key)
                p1 = target_v.to_sheet_3d(min_x3, min_y3, min_z3)[1]
                p2 = target_v.to_sheet_3d(min_x3, min_y3, step.step_coord)[1]
                planned_linear.append(
                    PlannedLinearDim(
                        view=target_v,
                        orientation="vertical",
                        p1_sheet=p1,
                        p2_sheet=p2,
                        span_mm=abs(p2 - p1),
                    )
                )
        elif step.axis == "Y":
            target_v = _pick_view(
                views_map, [ViewType.TOP, ViewType.RIGHT, ViewType.LEFT, ViewType.BOTTOM]
            )
            if target_v is not None:
                seen_features.add(feat_key)
                if target_v.view_type in (ViewType.TOP, ViewType.BOTTOM):
                    p1 = target_v.to_sheet_3d(min_x3, min_y3, min_z3)[1]
                    p2 = target_v.to_sheet_3d(min_x3, step.step_coord, min_z3)[1]
                    planned_linear.append(
                        PlannedLinearDim(
                            view=target_v,
                            orientation="vertical",
                            p1_sheet=p1,
                            p2_sheet=p2,
                            span_mm=abs(p2 - p1),
                        )
                    )
                else:
                    p1 = target_v.to_sheet_3d(min_x3, min_y3, min_z3)[0]
                    p2 = target_v.to_sheet_3d(min_x3, step.step_coord, min_z3)[0]
                    planned_linear.append(
                        PlannedLinearDim(
                            view=target_v,
                            orientation="horizontal",
                            p1_sheet=p1,
                            p2_sheet=p2,
                            span_mm=abs(p2 - p1),
                        )
                    )

    # ------------------------------------------------------------------
    # 3. External Bosses / Shafts (cylindrical + prismatic)
    # ------------------------------------------------------------------
    for boss in feats.bosses:
        plan_v, elev_v = _pick_feature_views(views_map, boss.axis_dir)
        qty_prefix = f"{boss.quantity}x " if boss.quantity > 1 else ""
        if boss.shape_kind == "cylindrical" and boss.diameter is not None:
            boss_key = (
                "boss",
                "cylindrical",
                tuple(round(abs(c), 2) for c in boss.axis_dir),
                round(boss.diameter, 2),
                round(boss.height, 2),
            )
            if boss_key in seen_features:
                continue
            if elev_v is not None:
                for cand_dir in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
                    dot = (
                        cand_dir[0] * boss.axis_dir[0]
                        + cand_dir[1] * boss.axis_dir[1]
                        + cand_dir[2] * boss.axis_dir[2]
                    )
                    if abs(dot) > 0.2:
                        continue
                    dia_proj = _plan_span_on_view(elev_v, boss.center_3d, cand_dir, boss.diameter)
                    if dia_proj is not None:
                        seen_features.add(boss_key)
                        orient, p1, p2 = dia_proj
                        planned_linear.append(
                            PlannedLinearDim(
                                view=elev_v,
                                orientation=orient,
                                p1_sheet=p1,
                                p2_sheet=p2,
                                span_mm=abs(p2 - p1),
                                prefix=f"{qty_prefix}Ø",
                            )
                        )
                        h_proj = _plan_span_on_view(
                            elev_v, boss.center_3d, boss.axis_dir, boss.height
                        )
                        if (
                            h_proj is not None
                            and not _span_matches_envelope(boss.height, boss.axis_dir)
                            and not _boss_height_covered_by_steps(
                                boss.center_3d, boss.axis_dir, boss.height
                            )
                        ):
                            planned_linear.append(
                                PlannedLinearDim(
                                    view=elev_v,
                                    orientation=h_proj[0],
                                    p1_sheet=h_proj[1],
                                    p2_sheet=h_proj[2],
                                    span_mm=abs(h_proj[2] - h_proj[1]),
                                )
                            )
                        break
        else:
            boss_cr = float(boss.corner_radius) if boss.corner_radius is not None else 0.0
            poly_boss_key: tuple[Any, ...] = (
                "boss",
                boss.shape_kind,
                round(boss.width or 0.0, 2),
                round(boss.length or 0.0, 2),
                round(boss.height, 2),
                round(boss_cr, 2),
            )
            if poly_boss_key in seen_features:
                continue
            seen_features.add(poly_boss_key)
            if (
                plan_v is not None
                and boss.shape_kind in ("rectangular", "obround")
                and boss.width is not None
                and boss.length is not None
                and boss.length_dir is not None
                and boss.width_dir is not None
            ):
                boss_w = float(boss.width)
                boss_l = float(boss.length)
                l_proj = _plan_span_on_view(plan_v, boss.center_3d, boss.length_dir, boss_l)
                w_proj = _plan_span_on_view(plan_v, boss.center_3d, boss.width_dir, boss_w)
                if l_proj is not None and w_proj is not None:
                    if not _span_matches_envelope(boss_l, boss.length_dir):
                        planned_linear.append(
                            PlannedLinearDim(
                                view=plan_v,
                                orientation=l_proj[0],
                                p1_sheet=l_proj[1],
                                p2_sheet=l_proj[2],
                                span_mm=abs(l_proj[2] - l_proj[1]),
                            )
                        )
                    if not _span_matches_envelope(boss_w, boss.width_dir):
                        planned_linear.append(
                            PlannedLinearDim(
                                view=plan_v,
                                orientation=w_proj[0],
                                p1_sheet=w_proj[1],
                                p2_sheet=w_proj[2],
                                span_mm=abs(w_proj[2] - w_proj[1]),
                            )
                        )
                    if (
                        elev_v is not None
                        and not _span_matches_envelope(boss.height, boss.axis_dir)
                        and not _boss_height_covered_by_steps(
                            boss.center_3d, boss.axis_dir, boss.height
                        )
                    ):
                        h_proj = _plan_span_on_view(
                            elev_v, boss.center_3d, boss.axis_dir, boss.height
                        )
                        if h_proj is not None:
                            planned_linear.append(
                                PlannedLinearDim(
                                    view=elev_v,
                                    orientation=h_proj[0],
                                    p1_sheet=h_proj[1],
                                    p2_sheet=h_proj[2],
                                    span_mm=abs(h_proj[2] - h_proj[1]),
                                )
                            )
                    if boss_cr > 0.05 and boss.shape_kind == "rectangular":
                        off_l = 0.5 * boss_l - 0.293 * boss_cr
                        off_w = 0.5 * boss_w - 0.293 * boss_cr
                        pt3 = _outer_corner_point(
                            boss.center_3d, boss.length_dir, boss.width_dir, off_l, off_w
                        )
                        pending_callouts.append(
                            (
                                plan_v,
                                plan_v.to_sheet_3d(*pt3),
                                [f"{qty_prefix}BOSS R{format_dimension_value(boss_cr)}"],
                            )
                        )
                else:
                    pending_callouts.append(
                        (
                            plan_v,
                            plan_v.to_sheet_3d(*boss.center_3d),
                            [
                                f"{qty_prefix}{boss.shape_kind.upper()} BOSS",
                                (
                                    f"{format_dimension_value(boss_w)} × "
                                    f"{format_dimension_value(boss_l)} × "
                                    f"H{format_dimension_value(boss.height)}"
                                ),
                            ],
                        )
                    )
            else:
                target_v = plan_v or elev_v
                if target_v is not None:
                    pending_callouts.append(
                        (
                            target_v,
                            target_v.to_sheet_3d(*boss.center_3d),
                            [
                                f"{qty_prefix}{boss.shape_kind.upper()} BOSS",
                                f"H {format_dimension_value(boss.height)}",
                            ],
                        )
                    )

    # ------------------------------------------------------------------
    # 3b. Blind & Polygonal Pockets
    # ------------------------------------------------------------------
    for p in feats.pockets:
        p_depth = float(p.depth) if isinstance(p.depth, (int, float)) and not p.is_through else None
        p_cr = float(p.corner_radius) if p.corner_radius is not None else 0.0
        p_key = (
            "pocket",
            p.shape_kind,
            round(p.width, 2),
            round(p.length, 2),
            None if p_depth is None else round(p_depth, 2),
            round(p_cr, 2),
            p.is_through,
            tuple(round(abs(c), 2) for c in p.axis_dir),
        )
        if p_key in seen_features:
            continue
        seen_features.add(p_key)

        plan_v, elev_v = _pick_feature_views(views_map, p.axis_dir)
        qty_prefix = f"{p.quantity}x " if p.quantity > 1 else ""
        depth_str = "THRU" if p_depth is None else f"↧{format_dimension_value(p_depth)}"
        r_suffix = f"  R{format_dimension_value(p_cr)}" if p_cr > 0.05 else ""

        if plan_v is not None and p.shape_kind == "rectangular":
            l_proj = _plan_span_on_view(plan_v, p.center_3d, p.length_dir, p.length)
            w_proj = _plan_span_on_view(plan_v, p.center_3d, p.width_dir, p.width)
            if l_proj is not None and w_proj is not None:
                if not _span_matches_envelope(p.length, p.length_dir):
                    planned_linear.append(
                        PlannedLinearDim(
                            view=plan_v,
                            orientation=l_proj[0],
                            p1_sheet=l_proj[1],
                            p2_sheet=l_proj[2],
                            span_mm=abs(l_proj[2] - l_proj[1]),
                        )
                    )
                if not _span_matches_envelope(p.width, p.width_dir):
                    planned_linear.append(
                        PlannedLinearDim(
                            view=plan_v,
                            orientation=w_proj[0],
                            p1_sheet=w_proj[1],
                            p2_sheet=w_proj[2],
                            span_mm=abs(w_proj[2] - w_proj[1]),
                        )
                    )
                depth_exposed = False
                if elev_v is not None and elev_v.show_hidden and p_depth is not None:
                    d_proj = _plan_span_on_view(elev_v, p.center_3d, p.axis_dir, p_depth)
                    if d_proj is not None:
                        planned_linear.append(
                            PlannedLinearDim(
                                view=elev_v,
                                orientation=d_proj[0],
                                p1_sheet=d_proj[1],
                                p2_sheet=d_proj[2],
                                span_mm=abs(d_proj[2] - d_proj[1]),
                            )
                        )
                        depth_exposed = True
                if not depth_exposed or p_cr > 0.05 or p.quantity > 1:
                    if p_cr > 0.05:
                        off_l = 0.5 * p.length - 0.293 * p_cr
                        off_w = 0.5 * p.width - 0.293 * p_cr
                        pt3 = _outer_corner_point(
                            p.center_3d, p.length_dir, p.width_dir, off_l, off_w
                        )
                    else:
                        pt3 = (
                            p.center_3d[0] + 0.5 * p.width * p.width_dir[0],
                            p.center_3d[1] + 0.5 * p.width * p.width_dir[1],
                            p.center_3d[2] + 0.5 * p.width * p.width_dir[2],
                        )
                    if depth_exposed and p_cr > 0.05:
                        note_line = f"{qty_prefix}4x R{format_dimension_value(p_cr)}"
                    else:
                        note_line = f"{qty_prefix}POCKET {depth_str}{r_suffix}"
                    pending_callouts.append((plan_v, plan_v.to_sheet_3d(*pt3), [note_line]))
            else:
                pt3 = (
                    p.center_3d[0] + 0.5 * p.width * p.width_dir[0],
                    p.center_3d[1] + 0.5 * p.width * p.width_dir[1],
                    p.center_3d[2] + 0.5 * p.width * p.width_dir[2],
                )
                pending_callouts.append(
                    (
                        plan_v,
                        plan_v.to_sheet_3d(*pt3),
                        [
                            (
                                f"{qty_prefix}POCKET {format_dimension_value(p.width)} × "
                                f"{format_dimension_value(p.length)}"
                            ),
                            f"{depth_str}{r_suffix}",
                        ],
                    )
                )
        else:
            target_v = plan_v or elev_v
            if target_v is not None:
                pending_callouts.append(
                    (
                        target_v,
                        target_v.to_sheet_3d(*p.center_3d),
                        [
                            (
                                f"{qty_prefix}{p.shape_kind.upper()} POCKET "
                                f"{format_dimension_value(p.width)} × "
                                f"{format_dimension_value(p.length)}"
                            ),
                            f"{depth_str}{r_suffix}",
                        ],
                    )
                )

    # ------------------------------------------------------------------
    # 3c. Slots (Obround, Channel, Half-Open, Through Rectangular)
    # ------------------------------------------------------------------
    for s in feats.slots:
        s_depth = float(s.depth) if isinstance(s.depth, (int, float)) and not s.is_through else None
        s_key = (
            "slot",
            s.slot_kind,
            round(s.width, 2),
            round(s.length, 2),
            None if s_depth is None else round(s_depth, 2),
            s.is_through,
        )
        if s_key in seen_features:
            continue
        seen_features.add(s_key)

        plan_v, elev_v = _pick_feature_views(views_map, s.axis_dir)
        qty_prefix = f"{s.quantity}x " if s.quantity > 1 else ""
        depth_str = "THRU" if s_depth is None else f"↧{format_dimension_value(s_depth)}"

        if plan_v is not None:
            half_l = 0.5 * s.length
            p1_3 = (
                s.center_3d[0] - half_l * s.length_dir[0],
                s.center_3d[1] - half_l * s.length_dir[1],
                s.center_3d[2] - half_l * s.length_dir[2],
            )
            p2_3 = (
                s.center_3d[0] + half_l * s.length_dir[0],
                s.center_3d[1] + half_l * s.length_dir[1],
                s.center_3d[2] + half_l * s.length_dir[2],
            )
            sp1 = plan_v.to_sheet_3d(*p1_3)
            sp2 = plan_v.to_sheet_3d(*p2_3)
            cdx = sp2[0] - sp1[0]
            cdy = sp2[1] - sp1[1]
            cd_len = math.hypot(cdx, cdy)
            if cd_len > 2.0:
                ux, uy = cdx / cd_len, cdy / cd_len
                cl = Centerline(
                    start=(sp1[0] - 3.0 * ux, sp1[1] - 3.0 * uy),
                    end=(sp2[0] + 3.0 * ux, sp2[1] + 3.0 * uy),
                    overhang=3.0,
                    view=plan_v,
                )
                created_annotations.append(cl)

            wall_pt3 = (
                s.center_3d[0] + 0.5 * s.width * s.width_dir[0],
                s.center_3d[1] + 0.5 * s.width * s.width_dir[1],
                s.center_3d[2] + 0.5 * s.width * s.width_dir[2],
            )
            if s.slot_kind == "obround":
                pending_callouts.append(
                    (
                        plan_v,
                        plan_v.to_sheet_3d(*wall_pt3),
                        [
                            (
                                f"{qty_prefix}SLOT {format_dimension_value(s.width)} × "
                                f"{format_dimension_value(s.length)}"
                            ),
                            depth_str,
                        ],
                    )
                )
            else:
                w_proj = _plan_span_on_view(plan_v, s.center_3d, s.width_dir, s.width)
                l_proj = _plan_span_on_view(plan_v, s.center_3d, s.length_dir, s.length)
                if w_proj is not None:
                    if not _span_matches_envelope(s.width, s.width_dir):
                        planned_linear.append(
                            PlannedLinearDim(
                                view=plan_v,
                                orientation=w_proj[0],
                                p1_sheet=w_proj[1],
                                p2_sheet=w_proj[2],
                                span_mm=abs(w_proj[2] - w_proj[1]),
                            )
                        )
                    if l_proj is not None and not _span_matches_envelope(s.length, s.length_dir):
                        planned_linear.append(
                            PlannedLinearDim(
                                view=plan_v,
                                orientation=l_proj[0],
                                p1_sheet=l_proj[1],
                                p2_sheet=l_proj[2],
                                span_mm=abs(l_proj[2] - l_proj[1]),
                            )
                        )
                    depth_exposed = False
                    if (
                        s_depth is not None
                        and elev_v is not None
                        and (elev_v.show_hidden or s.slot_kind in ("channel", "half_open"))
                    ):
                        d_proj = _plan_span_on_view(elev_v, s.center_3d, s.axis_dir, s_depth)
                        if d_proj is not None:
                            planned_linear.append(
                                PlannedLinearDim(
                                    view=elev_v,
                                    orientation=d_proj[0],
                                    p1_sheet=d_proj[1],
                                    p2_sheet=d_proj[2],
                                    span_mm=abs(d_proj[2] - d_proj[1]),
                                )
                            )
                            depth_exposed = True
                    if s_depth is not None and not depth_exposed:
                        pending_callouts.append(
                            (
                                plan_v,
                                plan_v.to_sheet_3d(*wall_pt3),
                                [f"{qty_prefix}SLOT {depth_str}"],
                            )
                        )
                else:
                    pending_callouts.append(
                        (
                            plan_v,
                            plan_v.to_sheet_3d(*wall_pt3),
                            [
                                (
                                    f"{qty_prefix}SLOT {format_dimension_value(s.width)} × "
                                    f"{format_dimension_value(s.length)}"
                                ),
                                depth_str,
                            ],
                        )
                    )
        elif elev_v is not None:
            pending_callouts.append(
                (
                    elev_v,
                    elev_v.to_sheet_3d(*s.center_3d),
                    [
                        (
                            f"{qty_prefix}SLOT {format_dimension_value(s.width)} × "
                            f"{format_dimension_value(s.length)}"
                        ),
                        depth_str,
                    ],
                )
            )

    # ------------------------------------------------------------------
    # 3d. Keyways (Shaft, Hub/Bore, Woodruff)
    # ------------------------------------------------------------------
    for kw in feats.keyways:
        kw_key = (
            "keyway",
            kw.keyway_kind,
            round(kw.width, 2),
            round(kw.length, 2),
            round(kw.depth, 2),
            kw.end_type,
        )
        if kw_key in seen_features:
            continue
        seen_features.add(kw_key)

        qty_prefix = f"{kw.quantity}x " if kw.quantity > 1 else ""
        if kw.keyway_kind == "hub":
            axis_plan, axis_elev = _pick_feature_views(views_map, kw.axis_dir)
            target_v = axis_plan or axis_elev
            if target_v is not None:
                pending_callouts.append(
                    (
                        target_v,
                        target_v.to_sheet_3d(*kw.center_3d),
                        [
                            (
                                f"{qty_prefix}KEYWAY {format_dimension_value(kw.width)} × "
                                f"{format_dimension_value(kw.depth)}"
                            ),
                            f"L {format_dimension_value(kw.length)}",
                        ],
                    )
                )
        else:
            rad_plan, _ = _pick_feature_views(views_map, kw.radial_dir)
            _, axis_elev = _pick_feature_views(views_map, kw.axis_dir)
            target_v = rad_plan or axis_elev
            if target_v is not None:
                kw_label = "WOODRUFF" if kw.keyway_kind == "woodruff" else "KEYWAY"
                pending_callouts.append(
                    (
                        target_v,
                        target_v.to_sheet_3d(*kw.center_3d),
                        [
                            (
                                f"{qty_prefix}{kw_label} {format_dimension_value(kw.width)} × "
                                f"{format_dimension_value(kw.length)}"
                            ),
                            f"DEPTH {format_dimension_value(kw.depth)}",
                        ],
                    )
                )

    # ------------------------------------------------------------------
    # 3e. Ribs / Gussets / Webs
    # ------------------------------------------------------------------
    for rib in feats.ribs:
        rib_key = (
            "rib",
            rib.rib_kind,
            round(rib.thickness, 2),
            round(rib.length, 2),
            round(rib.height, 2),
        )
        if rib_key in seen_features:
            continue
        seen_features.add(rib_key)

        qty_prefix = f"{rib.quantity}x " if rib.quantity > 1 else ""
        tx, ty, tz = rib.thickness_dir
        if abs(ty) > 0.9:
            near_y = rib.center_3d[1] - 0.5 * rib.thickness
            edge_v = _pick_view(
                views_map, [ViewType.TOP, ViewType.RIGHT, ViewType.LEFT, ViewType.BOTTOM]
            )
            if edge_v is not None and near_y - min_y3 > 1.0:
                if edge_v.view_type in (ViewType.TOP, ViewType.BOTTOM):
                    p1 = edge_v.to_sheet_3d(min_x3, min_y3, min_z3)[1]
                    p2 = edge_v.to_sheet_3d(min_x3, near_y, min_z3)[1]
                    planned_linear.append(
                        PlannedLinearDim(
                            view=edge_v,
                            orientation="vertical",
                            p1_sheet=p1,
                            p2_sheet=p2,
                            span_mm=abs(p2 - p1),
                        )
                    )
                else:
                    p1 = edge_v.to_sheet_3d(min_x3, min_y3, min_z3)[0]
                    p2 = edge_v.to_sheet_3d(min_x3, near_y, min_z3)[0]
                    planned_linear.append(
                        PlannedLinearDim(
                            view=edge_v,
                            orientation="horizontal",
                            p1_sheet=p1,
                            p2_sheet=p2,
                            span_mm=abs(p2 - p1),
                        )
                    )
        elif abs(tx) > 0.9:
            near_x = rib.center_3d[0] - 0.5 * rib.thickness
            edge_v = _pick_view(
                views_map, [ViewType.FRONT, ViewType.TOP, ViewType.BOTTOM, ViewType.REAR]
            )
            if edge_v is not None and near_x - min_x3 > 1.0:
                p1 = edge_v.to_sheet_3d(min_x3, min_y3, min_z3)[0]
                p2 = edge_v.to_sheet_3d(near_x, min_y3, min_z3)[0]
                planned_linear.append(
                    PlannedLinearDim(
                        view=edge_v,
                        orientation="horizontal",
                        p1_sheet=p1,
                        p2_sheet=p2,
                        span_mm=abs(p2 - p1),
                    )
                )
        elif abs(tz) > 0.9:
            near_z = rib.center_3d[2] - 0.5 * rib.thickness
            edge_v = _pick_view(
                views_map, [ViewType.FRONT, ViewType.RIGHT, ViewType.LEFT, ViewType.REAR]
            )
            if edge_v is not None and near_z - min_z3 > 1.0:
                p1 = edge_v.to_sheet_3d(min_x3, min_y3, min_z3)[1]
                p2 = edge_v.to_sheet_3d(min_x3, min_y3, near_z)[1]
                planned_linear.append(
                    PlannedLinearDim(
                        view=edge_v,
                        orientation="vertical",
                        p1_sheet=p1,
                        p2_sheet=p2,
                        span_mm=abs(p2 - p1),
                    )
                )

        face_v = (
            _pick_feature_views(views_map, rib.thickness_dir)[0]
            or _pick_feature_views(views_map, rib.height_dir)[0]
        )
        if face_v is not None:
            pending_callouts.append(
                (
                    face_v,
                    face_v.to_sheet_3d(*rib.center_3d),
                    [f"{qty_prefix}RIB {format_dimension_value(rib.thickness)} THK"],
                )
            )

    # ------------------------------------------------------------------
    # 4. Holes & Bolt Circles - canonical circular view + datum locations
    # ------------------------------------------------------------------
    bcs = feats.bolt_circles
    holes = feats.holes

    # Track hole datum coordinates on canonical views (excluding bolt-circle holes)
    if not bcs:
        for h in holes:
            dx, dy, dz = h.axis_dir
            if abs(dz) > 0.8:
                v_choice = top_v or front_v
                if v_choice is not None and v_choice.view_type in (ViewType.TOP, ViewType.BOTTOM):
                    hx_key = ("hole_pos_x", round(h.center_3d[0], 2))
                    if hx_key not in seen_features and abs(h.center_3d[0] - min_x3) > 1.0:
                        seen_features.add(hx_key)
                        p1 = v_choice.to_sheet_3d(min_x3, min_y3, min_z3)[0]
                        p2 = v_choice.to_sheet_3d(*h.center_3d)[0]
                        planned_linear.append(
                            PlannedLinearDim(
                                view=v_choice,
                                orientation="horizontal",
                                p1_sheet=p1,
                                p2_sheet=p2,
                                span_mm=abs(p2 - p1),
                            )
                        )
                    hy_key = ("hole_pos_y", round(h.center_3d[1], 2))
                    if hy_key not in seen_features and abs(h.center_3d[1] - min_y3) > 1.0:
                        seen_features.add(hy_key)
                        p1 = v_choice.to_sheet_3d(min_x3, min_y3, min_z3)[1]
                        p2 = v_choice.to_sheet_3d(*h.center_3d)[1]
                        planned_linear.append(
                            PlannedLinearDim(
                                view=v_choice,
                                orientation="vertical",
                                p1_sheet=p1,
                                p2_sheet=p2,
                                span_mm=abs(p2 - p1),
                            )
                        )

    # Stack and place all linear dimensions FIRST so callouts can route around them!
    created_annotations.extend(
        place_stacked_linear_dims(planned_linear, occupancy, all_views, sdf=active_sdf)
    )

    # Now place Bolt Circles & Hole Callouts avoiding all views + stacked dimensions
    for bc in bcs:
        bc_key = (
            "bolt_circle",
            round(bc.diameter, 2),
            bc.num_holes,
            round(bc.hole_feature.diameter, 2),
        )
        if bc_key in seen_features:
            continue
        seen_features.add(bc_key)
        target_view = top_v or front_v
        if target_view is not None:
            bc_ann = target_view.bolt_circle(
                center_model=(bc.center_3d[0], bc.center_3d[1]),
                diameter_model=bc.diameter,
                num_holes=bc.num_holes,
            )
            created_annotations.append(bc_ann)
            t_sheet = target_view.to_sheet_3d(
                bc.center_3d[0] + bc.diameter / 2.0,
                bc.center_3d[1],
                bc.center_3d[2],
            )
            bc_kwargs: dict[str, Any] = {
                "diameter": bc.hole_feature.diameter,
                "depth": bc.hole_feature.depth,
                "counterbore_dia": bc.hole_feature.counterbore_dia,
                "counterbore_depth": bc.hole_feature.counterbore_depth,
                "countersink_dia": bc.hole_feature.countersink_dia,
                "countersink_angle": bc.hole_feature.countersink_angle,
                "quantity": bc.num_holes,
            }
            if active_sdf is not None:
                hc = _place_sdf_callout(target_view, t_sheet, occupancy, active_sdf, **bc_kwargs)
            else:
                hc = _place_collision_free_callout(target_view, t_sheet, occupancy, **bc_kwargs)
            created_annotations.append(hc)

    if not bcs:
        hole_groups: dict[
            tuple[Any, ...], list[tuple[SheetView, tuple[float, float], dict[str, Any]]]
        ] = {}
        hole_sig_order: list[tuple[Any, ...]] = []
        for h in holes:
            sig = ("hole_callout", h.diameter, str(h.depth), h.counterbore_dia, h.countersink_dia)
            dx, dy, dz = h.axis_dir
            if abs(dz) > 0.8:
                v_choice = _pick_view(
                    views_map, [ViewType.TOP, ViewType.BOTTOM, ViewType.FRONT, ViewType.RIGHT]
                )
            elif abs(dy) > 0.8:
                v_choice = _pick_view(
                    views_map, [ViewType.FRONT, ViewType.REAR, ViewType.TOP, ViewType.RIGHT]
                )
            else:
                v_choice = _pick_view(
                    views_map, [ViewType.RIGHT, ViewType.LEFT, ViewType.FRONT, ViewType.TOP]
                )

            if v_choice is not None:
                t_sheet = v_choice.to_sheet_3d(*h.center_3d)
                entry = (
                    v_choice,
                    t_sheet,
                    {
                        "diameter": h.diameter,
                        "depth": h.depth,
                        "counterbore_dia": h.counterbore_dia,
                        "counterbore_depth": h.counterbore_depth,
                        "countersink_dia": h.countersink_dia,
                        "countersink_angle": h.countersink_angle,
                        "quantity": h.quantity,
                    },
                )
                if sig not in seen_features:
                    seen_features.add(sig)
                    hole_sig_order.append(sig)
                hole_groups.setdefault(sig, []).append(entry)

        pending_holes: list[tuple[SheetView, tuple[float, float], dict[str, Any]]] = []
        for sig in hole_sig_order:
            cands = hole_groups[sig]
            if active_sdf is not None and len(cands) > 1:

                def _instance_score(
                    cand: tuple[SheetView, tuple[float, float], dict[str, Any]],
                ) -> float:
                    pt = cand[1]
                    dim_dist = min(
                        (
                            math.hypot(
                                max(bb[0] - pt[0], 0.0, pt[0] - bb[2]),
                                max(bb[1] - pt[1], 0.0, pt[1] - bb[3]),
                            )
                            for bb in occupancy.ann_bboxes
                        ),
                        default=40.0,
                    )
                    return min(dim_dist, 30.0) + _local_ring_clearance(active_sdf, pt)

                best_cand = max(cands, key=_instance_score)
                pending_holes.append(best_cand)
            else:
                pending_holes.append(cands[0])

        if active_sdf is not None:
            # Place widest / tightest hole callouts first while protecting peer targets
            # from being swallowed inside another callout's leader_bbox_2d.
            hole_order = sorted(
                range(len(pending_holes)),
                key=lambda idx: (
                    -_estimate_hole_callout_shelf(pending_holes[idx][2]),
                    _local_ring_clearance(active_sdf, pending_holes[idx][1]),
                    idx,
                ),
            )
            placed_holes: dict[int, HoleCallout] = {}
            remaining_indices = set(hole_order)
            for idx in hole_order:
                remaining_indices.discard(idx)
                v_choice, t_sheet, h_kwargs = pending_holes[idx]
                peer_boxes = peer_target_boxes(
                    t_sheet,
                    [pending_holes[j][1] for j in remaining_indices]
                    + [pt for _, pt, _ in pending_callouts],
                )
                placed_holes[idx] = _place_sdf_callout(
                    v_choice,
                    t_sheet,
                    occupancy,
                    active_sdf,
                    reserved_target_boxes=peer_boxes,
                    **h_kwargs,
                )
            for idx in range(len(pending_holes)):
                created_annotations.append(placed_holes[idx])
        else:
            for v_choice, t_sheet, h_kwargs in pending_holes:
                hc = _place_collision_free_callout(
                    v_choice,
                    t_sheet,
                    occupancy,
                    **h_kwargs,
                )
                created_annotations.append(hc)

    # Now place non-cylindrical feature callouts (pockets, slots, keyways, ribs)
    if pending_callouts:
        if active_sdf is not None:
            callout_order = sorted(
                range(len(pending_callouts)),
                key=lambda idx: (_local_ring_clearance(active_sdf, pending_callouts[idx][1]), idx),
            )
            placed_notes: dict[int, LeaderNote] = {}
            remaining_notes = set(callout_order)
            for idx in callout_order:
                remaining_notes.discard(idx)
                v_choice, t_sheet, note_lines = pending_callouts[idx]
                peer_boxes = peer_target_boxes(
                    t_sheet, [pending_callouts[j][1] for j in remaining_notes]
                )
                placed_notes[idx] = _place_feature_callout(
                    v_choice,
                    t_sheet,
                    note_lines,
                    occupancy,
                    active_sdf,
                    reserved_target_boxes=peer_boxes,
                )
            for idx in range(len(pending_callouts)):
                created_annotations.append(placed_notes[idx])
        else:
            for v_choice, t_sheet, note_lines in pending_callouts:
                note = _place_feature_callout(
                    v_choice,
                    t_sheet,
                    note_lines,
                    occupancy,
                    None,
                )
                created_annotations.append(note)

    return created_annotations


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
        max_chars = max((len(line) for line in lines), default=6)
        eff_shelf = (
            float(shelf_length)
            if shelf_length is not None
            else max(18.0, max_chars * (font_size * 0.62) + 4.5)
        )
        text_h = max(8.0, 3.4 * len(lines) + 3.0)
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
        shelf_box = leader_shelf_bbox(target_sheet, elbow_offset, eff_shelf, text_height_mm=text_h)
        active_sdf.mark_occupied_box(shelf_box, pad_mm=1.5)
        active_sdf.register_leader_segment(
            target_sheet,
            (target_sheet[0] + elbow_offset[0], target_sheet[1] + elbow_offset[1]),
        )
        placed_by_idx[idx] = note

    return [placed_by_idx[i] for i in range(len(resolved))]
