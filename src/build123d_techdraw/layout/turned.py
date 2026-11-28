"""Turned & cylindrical shaft component drafting mode (ISO 128-3 / ISO 129-1 / DIN 509).

Provides turnkey horizontal lathe-axis layout (half-section, full longitudinal section,
or external elevation + optional end view) and smart collision-free auto-dimensioning
with diametral centerline half-dimensions, axial shoulder chains, chamfer callouts, and
DIN 509 relief undercut callouts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import build123d as bd

from build123d_techdraw.annotations.base import Annotation
from build123d_techdraw.annotations.callouts import ChamferCallout, UndercutCallout
from build123d_techdraw.annotations.centerlines import Centerline
from build123d_techdraw.annotations.dimensions import (
    HalfDiameterDimension,
    LinearDimension,
    format_dimension_value,
)
from build123d_techdraw.core.directive import SheetDirective
from build123d_techdraw.core.scale import (
    calculate_auto_scale,
    find_closest_iso_scale,
    format_iso_ratio,
    format_iso_scale,
)
from build123d_techdraw.core.view import (
    SheetView,
    ViewType,
    project_half_section_to_view,
    project_plane_to_view,
    project_section_to_view,
)
from build123d_techdraw.layout.auto_dimension import (
    PlannedLinearDim,
    SheetOccupancy,
    _place_stacked_linear_dims,
)
from build123d_techdraw.layout.linter import get_title_block_bbox
from build123d_techdraw.recognizers.turned import (
    RecognizedShaftSegment,
    RecognizedTurnedPart,
    recognize_turned_part,
)

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet

HALF_DIM_FIRST_OFFSET_MM = 11.0
HALF_DIM_STEP_MM = 8.5


@dataclass
class TurnedLayout(SheetDirective):
    """Container holding views and recognized geometry produced by ``add_turned_part_views``."""

    scale: float
    scale_str: str
    sheet: DrawingSheet
    main_view: SheetView
    end_view: SheetView | None = None
    recognized: RecognizedTurnedPart | None = None
    views: dict[str, SheetView] = field(default_factory=dict)

    def _apply_to_sheet(self, sheet: DrawingSheet) -> None:
        for v in self.views.values():
            sheet.add_view(v)

    def auto_dimension(
        self,
        *,
        half_diameters: bool = True,
        include_centerline: bool = True,
        include_diameters: bool = True,
        include_lengths: bool = True,
        include_chamfers: bool = True,
        include_undercuts: bool = True,
        tolerance: str | None = None,
    ) -> list[Annotation]:
        """Auto-dimension the main longitudinal view using ISO turned-part conventions."""
        return auto_dimension_turned_view(
            self.main_view,
            shape=self.main_view.shape,
            recognized=self.recognized,
            half_diameters=half_diameters,
            include_centerline=include_centerline,
            include_diameters=include_diameters,
            include_lengths=include_lengths,
            include_chamfers=include_chamfers,
            include_undercuts=include_undercuts,
            tolerance=tolerance,
        )


def _build_turned_planes(recognized: RecognizedTurnedPart) -> tuple[bd.Plane, bd.Plane]:
    """Build longitudinal (horizontal spindle axis) and end-view projection planes."""
    origin = bd.Vector(*recognized.axis_origin)
    x_dir = bd.Vector(*recognized.axis_direction).normalized()
    # Choose radial up vector aligned with world +Z unless shaft axis is itself vertical (Z)
    ref_up = bd.Vector(0.0, 0.0, 1.0) if abs(x_dir.Z) < 0.9 else bd.Vector(0.0, 1.0, 0.0)
    z_dir = x_dir.cross(ref_up).normalized()
    long_plane = bd.Plane(origin=origin, x_dir=x_dir, z_dir=z_dir)
    # End view looking along the revolution axis, sharing vertical radial axis (long_plane.y_dir)
    end_plane = bd.Plane(origin=origin, x_dir=z_dir * -1.0, z_dir=x_dir)
    return long_plane, end_plane


def _place_collision_free_leader(
    view: SheetView,
    target_sheet: tuple[float, float],
    occupancy: SheetOccupancy,
    shelf_length: float,
    preferred_dirs: list[tuple[float, float]],
) -> tuple[float, float]:
    """Find the first collision-free leader elbow offset whose shelf clears the view & annotations."""
    tx, ty = target_sheet
    for dist in (22.0, 30.0, 38.0, 46.0):
        for dx_u, dy_u in preferred_dirs:
            dx = dx_u * dist
            dy = dy_u * dist
            ex = tx + dx
            ey = ty + dy
            sx = ex + (shelf_length if dx >= 0 else -shelf_length)
            # Check the shelf + text box strictly against all views (including own view)
            shelf_bbox = (
                min(ex, sx),
                ey - 5.0,
                max(ex, sx),
                ey + 2.0,
            )
            full_bbox = (
                min(tx, ex, sx),
                min(ty, ey) - 4.0,
                max(tx, ex, sx),
                max(ty, ey) + 4.0,
            )
            if not occupancy.collides(
                shelf_bbox, ignore_view=None, check_own_view_geom=True
            ) and not occupancy.collides(full_bbox, ignore_view=view, check_own_view_geom=False):
                return (dx, dy)
    for dist in (24.0, 34.0):
        for dx_u, dy_u in preferred_dirs:
            dx = dx_u * dist
            dy = dy_u * dist
            ex = tx + dx
            ey = ty + dy
            sx = ex + (shelf_length if dx >= 0 else -shelf_length)
            full_bbox = (
                min(tx, ex, sx),
                min(ty, ey) - 4.0,
                max(tx, ex, sx),
                max(ty, ey) + 4.0,
            )
            if not occupancy.collides(full_bbox, ignore_view=view, check_own_view_geom=False):
                return (dx, dy)
    dx_u, dy_u = preferred_dirs[0]
    return (dx_u * 26.0, dy_u * 26.0)


def auto_dimension_turned_view(
    view: SheetView,
    shape: Any | None = None,
    *,
    recognized: RecognizedTurnedPart | None = None,
    half_diameters: bool = True,
    include_centerline: bool = True,
    include_diameters: bool = True,
    include_lengths: bool = True,
    include_chamfers: bool = True,
    include_undercuts: bool = True,
    tolerance: str | None = None,
) -> list[Annotation]:
    """Auto-dimension a longitudinal turned-part view using ISO 129-1 & DIN 509 conventions.

    Places:
      1. Axis-of-symmetry long-dash-dot ``Centerline``.
      2. Stacked ``HalfDiameterDimension``s crossing the axis of symmetry (external steps
         on the external half, internal bores on the sectioned half when half-sectioned).
      3. Stacked axial shoulder & overall length ``LinearDimension``s (10 mm + 7 mm tiers).
      4. Automated ``ChamferCallout``s (deduplicated with ``Nx`` quantities).
      5. Automated DIN 509 ``UndercutCallout``s for recognized relief grooves.
    """
    target_shape = shape if shape is not None else view.shape
    if target_shape is None or view.sheet is None:
        return []

    info = recognized if recognized is not None else recognize_turned_part(target_shape)
    if info is None:
        return []

    sheet = view.sheet
    occupancy = SheetOccupancy(sheet)
    # The view's own label will be re-seated below any bottom annotations at the end,
    # so exclude its tentative pre-dimension bbox from blocking bottom callouts.
    if view.view_label:
        own_lbl = (view.center_x - 20.0, view.max_y + 1.5, view.center_x + 20.0, view.max_y + 8.5)
        occupancy.label_bboxes = [b for b in occupancy.label_bboxes if b != own_lbl]
    all_views = list(sheet.views)
    created: list[Annotation] = []

    ax_orig = bd.Vector(*info.axis_origin)
    ax_dir = bd.Vector(*info.axis_direction).normalized()
    mid_t = 0.5 * (info.axial_min + info.axial_max)
    p_start_3d = ax_orig + ax_dir * (info.axial_min - mid_t)
    p_end_3d = ax_orig + ax_dir * (info.axial_max - mid_t)
    s_start = view.to_sheet_3d(float(p_start_3d.X), float(p_start_3d.Y), float(p_start_3d.Z))
    s_end = view.to_sheet_3d(float(p_end_3d.X), float(p_end_3d.Y), float(p_end_3d.Z))

    horizontal_axis = abs(s_end[0] - s_start[0]) >= abs(s_end[1] - s_start[1])
    axis_coord = 0.5 * (s_start[1] + s_end[1]) if horizontal_axis else 0.5 * (s_start[0] + s_end[0])

    # 1. Axis-of-symmetry Centerline
    if include_centerline:
        overhang = 4.0
        if horizontal_axis:
            cl = Centerline(
                start=(view.min_x - overhang, axis_coord),
                end=(view.max_x + overhang, axis_coord),
                view=view,
            )
        else:
            cl = Centerline(
                start=(axis_coord, view.min_y - overhang),
                end=(axis_coord, view.max_y + overhang),
                view=view,
            )
        created.append(cl)

    # 2. Diametral Half-Dimensions (or full Ø linear dims when half_diameters=False)
    if include_diameters and horizontal_axis:
        sec_half = view.section_half

        def _dedupe_segments(segs: list[RecognizedShaftSegment]) -> list[RecognizedShaftSegment]:
            by_dia: dict[float, RecognizedShaftSegment] = {}
            for seg in segs:
                key = round(seg.diameter, 2)
                if key not in by_dia:
                    by_dia[key] = seg
                else:
                    # Prefer segment closer to either shaft end for shorter witness lines
                    cur = by_dia[key]
                    cur_dist = min(
                        abs(cur.axial_start - info.axial_min),
                        abs(info.axial_max - cur.axial_end),
                    )
                    new_dist = min(
                        abs(seg.axial_start - info.axial_min),
                        abs(info.axial_max - seg.axial_end),
                    )
                    if new_dist < cur_dist:
                        by_dia[key] = seg
            return list(by_dia.values())

        ext_unique = _dedupe_segments(info.external_steps)
        int_unique = _dedupe_segments(info.internal_bores)

        left_items: list[tuple[RecognizedShaftSegment, float, float, str]] = []
        right_items: list[tuple[RecognizedShaftSegment, float, float, str]] = []

        for seg in ext_unique + int_unique:
            p0 = ax_orig + ax_dir * (seg.axial_start - mid_t)
            p1 = ax_orig + ax_dir * (seg.axial_end - mid_t)
            x0 = view.to_sheet_3d(float(p0.X), float(p0.Y), float(p0.Z))[0]
            x1 = view.to_sheet_3d(float(p1.X), float(p1.Y), float(p1.Z))[0]
            x_lo, x_hi = min(x0, x1), max(x0, x1)
            seg_mid_x = 0.5 * (x_lo + x_hi)

            if sec_half == "top":
                side = "top" if seg.is_internal else "bottom"
            elif sec_half == "bottom":
                side = "bottom" if seg.is_internal else "top"
            else:
                side = "top" if seg.is_internal else "bottom"

            if seg_mid_x <= view.center_x:
                left_items.append((seg, x_lo, x_hi, side))
            else:
                right_items.append((seg, x_lo, x_hi, side))

        # Sort each end side from smallest diameter (innermost) to largest (outermost)
        # so witness lines never cross dimension lines.
        left_items.sort(key=lambda item: (item[0].diameter, item[0].is_internal))
        right_items.sort(key=lambda item: (item[0].diameter, item[0].is_internal))

        for end_side, group in (("left", left_items), ("right", right_items)):
            for tier_idx, (seg, x_lo, x_hi, half_side) in enumerate(group):
                paper_r = seg.radius * view.scale
                edge_y = axis_coord - paper_r if half_side == "top" else axis_coord + paper_r
                edge_x = x_lo if end_side == "left" else x_hi

                chosen_dim_x: float | None = None
                for k in range(tier_idx, tier_idx + 8):
                    dist = HALF_DIM_FIRST_OFFSET_MM + k * HALF_DIM_STEP_MM
                    cand_x = (view.min_x - dist) if end_side == "left" else (view.max_x + dist)
                    cand_dim = HalfDiameterDimension(
                        feature_point=(edge_x, edge_y),
                        centerline_coord=axis_coord,
                        diameter=seg.diameter,
                        orientation="vertical",
                        dim_pos=cand_x,
                        past_centerline=5.0,
                        tolerance=tolerance,
                    )
                    if not occupancy.collides(cand_dim.bounding_box_2d(), ignore_view=view):
                        chosen_dim_x = cand_x
                        break

                if chosen_dim_x is None:
                    dist = HALF_DIM_FIRST_OFFSET_MM + tier_idx * HALF_DIM_STEP_MM
                    chosen_dim_x = (
                        (view.min_x - dist) if end_side == "left" else (view.max_x + dist)
                    )

                if half_diameters:
                    dim: Annotation = HalfDiameterDimension(
                        feature_point=(edge_x, edge_y),
                        centerline_coord=axis_coord,
                        diameter=seg.diameter,
                        orientation="vertical",
                        dim_pos=chosen_dim_x,
                        past_centerline=5.0,
                        tolerance=tolerance,
                        view=view,
                    )
                else:
                    y_top = axis_coord - paper_r
                    y_bot = axis_coord + paper_r
                    dim = LinearDimension(
                        start=(edge_x, y_top),
                        end=(edge_x, y_bot),
                        offset=chosen_dim_x - edge_x,
                        dim_type="vertical",
                        nominal=seg.diameter,
                        prefix="⌀",
                        tolerance=tolerance,
                        view=view,
                    )
                occupancy.register(dim)
                created.append(dim)

    # 3. Axial Shoulder & Overall Length Dimensions
    if include_lengths and horizontal_axis:
        planned_lengths: list[PlannedLinearDim] = []
        x_datum = min(s_start[0], s_end[0])
        x_far = max(s_start[0], s_end[0])

        # Overall length
        planned_lengths.append(
            PlannedLinearDim(
                view=view,
                orientation="horizontal",
                p1_sheet=x_datum,
                p2_sheet=x_far,
                span_mm=abs(x_far - x_datum),
                tolerance=tolerance,
                preferred_side="top" if view.view_label else "bottom",
            )
        )

        # Interior axial shoulders measured from left datum face
        for sh_t in info.shoulders:
            p_sh = ax_orig + ax_dir * (sh_t - mid_t)
            x_sh = view.to_sheet_3d(float(p_sh.X), float(p_sh.Y), float(p_sh.Z))[0]
            span = abs(x_sh - x_datum)
            if span >= 3.0 and abs(x_far - x_sh) >= 3.0:
                planned_lengths.append(
                    PlannedLinearDim(
                        view=view,
                        orientation="horizontal",
                        p1_sheet=x_datum,
                        p2_sheet=x_sh,
                        span_mm=span,
                        preferred_side="top" if view.view_label else "bottom",
                    )
                )

        # Place stacked lengths using exact model lengths so values stay true at any scale
        placed_lengths = _place_stacked_linear_dims(planned_lengths, occupancy, all_views)
        for ld in placed_lengths:
            paper_span = abs(ld.end[0] - ld.start[0])
            model_span = paper_span / view.scale if view.scale else paper_span
            ld.text = format_dimension_value(model_span)
        created.extend(placed_lengths)

    # 4. Automated Chamfer Callouts (deduplicated per unique chamfer spec)
    if include_chamfers and info.chamfers and horizontal_axis:
        seen_chamfers: set[tuple[float, float, bool]] = set()
        for ch in info.chamfers:
            ch_key = (round(ch.width, 2), round(ch.angle_deg, 1), ch.is_internal)
            if ch_key in seen_chamfers:
                continue
            seen_chamfers.add(ch_key)

            p_ax = ax_orig + ax_dir * (ch.axial_pos - mid_t)
            sx = view.to_sheet_3d(float(p_ax.X), float(p_ax.Y), float(p_ax.Z))[0]
            r_mid = 0.25 * (ch.outer_diameter + ch.inner_diameter) * view.scale
            if view.section_half == "top":
                on_top = ch.is_internal
            elif view.section_half == "bottom":
                on_top = not ch.is_internal
            else:
                on_top = True
            sy = axis_coord - r_mid if on_top else axis_coord + r_mid

            go_left = sx < view.center_x
            pref_dirs = (
                [(-0.55, -0.84), (0.55, -0.84), (-0.75, -0.65), (0.75, -0.65)]
                if on_top and go_left
                else (
                    [(0.55, -0.84), (-0.55, -0.84), (0.75, -0.65), (-0.75, -0.65)]
                    if on_top
                    else (
                        [(-0.55, 0.84), (0.55, 0.84), (-0.75, 0.65), (0.75, 0.65)]
                        if go_left
                        else [(0.55, 0.84), (-0.55, 0.84), (0.75, 0.65), (-0.75, 0.65)]
                    )
                )
            )
            elbow = _place_collision_free_leader(
                view, (sx, sy), occupancy, shelf_length=18.0, preferred_dirs=pref_dirs
            )
            cc = ChamferCallout(
                target_or_edge=(sx, sy),
                width=ch.width,
                angle_deg=ch.angle_deg,
                quantity=ch.quantity if ch.quantity > 1 else None,
                elbow_offset=elbow,
                view=view,
            )
            occupancy.register(cc)
            created.append(cc)

    # 5. Automated DIN 509 Relief Undercut Callouts
    if include_undercuts and info.undercuts and horizontal_axis:
        seen_ucs: set[tuple[Any, ...]] = set()
        for uc in info.undercuts:
            uc_key = (
                uc.din509_spec.short_code if uc.din509_spec else None,
                round(uc.depth, 2),
                round(uc.width, 2),
                uc.is_internal,
            )
            if uc_key in seen_ucs:
                continue
            seen_ucs.add(uc_key)

            p_ax = ax_orig + ax_dir * (uc.axial_pos - mid_t)
            sx = view.to_sheet_3d(float(p_ax.X), float(p_ax.Y), float(p_ax.Z))[0]
            r_paper = (uc.diameter / 2.0) * view.scale
            if view.section_half == "top":
                on_top = uc.is_internal
            elif view.section_half == "bottom":
                on_top = not uc.is_internal
            else:
                on_top = False
            sy = axis_coord - r_paper if on_top else axis_coord + r_paper

            spec_val: Any = (
                uc.din509_spec
                if uc.din509_spec is not None
                else f"UNDERCUT {format_dimension_value(uc.width)} × {format_dimension_value(uc.depth)}"
            )
            pref_dirs = (
                [(0.55, -0.84), (-0.55, -0.84), (0.75, -0.65), (-0.75, -0.65)]
                if on_top
                else [(0.55, 0.84), (-0.55, 0.84), (0.75, 0.65), (-0.75, 0.65)]
            )
            elbow = _place_collision_free_leader(
                view, (sx, sy), occupancy, shelf_length=38.0, preferred_dirs=pref_dirs
            )
            uc_ann = UndercutCallout(
                target=(sx, sy),
                spec=spec_val,
                quantity=uc.quantity if uc.quantity > 1 else None,
                elbow_offset=elbow,
                view=view,
            )
            occupancy.register(uc_ann)
            created.append(uc_ann)

    # Re-seat the view label cleanly below any annotations that extend below the view contour
    bottom_y = view.max_y
    for ann in created:
        if isinstance(ann, (ChamferCallout, UndercutCallout, LinearDimension)):
            bb = ann.bounding_box_2d()
            if bb is not None and bb[3] > bottom_y:
                bottom_y = bb[3]
    if bottom_y > view.max_y + 0.5:
        view.bottom_annotation_y = max(view.bottom_annotation_y, bottom_y)
        if view.view_label_pos is not None:
            view.view_label_pos = (view.view_label_pos[0], view.bottom_annotation_y + 7.0)

    return created


def add_turned_part_views(
    sheet: DrawingSheet,
    shape: bd.Solid | bd.Compound | Any,
    *,
    section_mode: str = "auto",
    section_half: str = "top",
    include_end_view: bool | str = "auto",
    scale: float | str = "auto",
    spacing: float = 42.0,
    center: tuple[float, float] | None = None,
    show_labels: bool = True,
    show_hidden: bool = False,
    auto_dimensions: bool = True,
    half_diameters: bool = True,
    tolerance: str | None = None,
    hatch: str = "steel",
    hatch_pitch: float = 4.0,
    hatch_angle: float = 45.0,
    enforce_iso_scale: bool = True,
) -> TurnedLayout:
    """Create an ISO turned/cylindrical shaft drawing layout on ``sheet``.

    Automatically detects the 3D revolution axis, orients the shaft horizontally along
    the lathe spindle axis, selects an optimal ISO 5455 scale, creates a half-section,
    full section, or external view (plus optional end view), and optionally runs
    ``auto_dimension_turned_view``.

    Args:
        sheet: Target ``DrawingSheet``.
        shape: 3D build123d turned part (oriented along X, Y, Z, or arbitrary axis).
        section_mode: ``"auto"`` (half-section if internal bores exist, else external),
            ``"half_section"``, ``"full_section"``, or ``"external"``.
        section_half: Half to section when ``section_mode="half_section"`` (default ``"top"``).
        include_end_view: ``"auto"`` (adds end view only when non-axisymmetric features exist),
            ``True`` (always add end view), or ``False`` (single longitudinal view).
        scale: Explicit float scale or ``"auto"`` to solve optimal ISO 5455 scale.
        spacing: Gap in paper mm between longitudinal view and end view.
        center: Optional override for the layout group center in paper mm.
        auto_dimensions: Whether to automatically place centerline, half-diameters,
            axial lengths, chamfer callouts, and DIN 509 undercut callouts.
    """
    recognized = recognize_turned_part(shape)
    if recognized is None:
        raise ValueError(
            "Could not recognize a turned/cylindrical shaft body in shape. "
            "Ensure the part contains coaxial external cylindrical surfaces."
        )

    mode_key = section_mode.strip().lower()
    if mode_key == "auto":
        mode_key = "half_section" if recognized.has_internal_features else "external"
    if mode_key not in ("half_section", "full_section", "external"):
        raise ValueError(
            f"section_mode must be 'auto', 'half_section', 'full_section', or 'external', "
            f"got {section_mode!r}."
        )

    want_end_view = (
        (not recognized.is_axisymmetric)
        if isinstance(include_end_view, str) and include_end_view.lower() == "auto"
        else bool(include_end_view)
    )

    long_plane, end_plane = _build_turned_planes(recognized)

    # Available drawable zone (respecting title block & generous space for stacked half-dims/lengths)
    tb_bbox = get_title_block_bbox(sheet) if sheet.show_title_block else None
    avail_left = sheet.left_margin + 36.0
    avail_right = sheet.width_mm - sheet.right_margin - 36.0
    avail_top = sheet.top_margin + 32.0
    avail_bottom = (
        (tb_bbox[1] - 26.0)
        if tb_bbox is not None
        else (sheet.height_mm - sheet.bottom_margin - 30.0)
    )
    avail_w = max(60.0, avail_right - avail_left)
    avail_h = max(50.0, avail_bottom - avail_top)

    unscaled_w = recognized.total_length + (recognized.max_outer_diameter if want_end_view else 0.0)
    unscaled_h = recognized.max_outer_diameter
    eff_avail_w = max(40.0, avail_w - (spacing if want_end_view else 0.0))

    if isinstance(scale, str) and scale.lower() == "auto":
        calc_scale = calculate_auto_scale(
            (unscaled_w, unscaled_h),
            (eff_avail_w, avail_h),
            margin_factor=0.82,
            enforce_iso_scale=enforce_iso_scale,
        )
    else:
        raw_s = float(scale)
        calc_scale = find_closest_iso_scale(raw_s) if enforce_iso_scale else raw_s

    scale_str = format_iso_scale(calc_scale)
    sheet.title_info.scale = format_iso_ratio(calc_scale)

    grp_cx = center[0] if center is not None else 0.5 * (avail_left + avail_right)
    grp_cy = center[1] if center is not None else 0.5 * (avail_top + avail_bottom)

    main_w = recognized.total_length * calc_scale
    end_w = recognized.max_outer_diameter * calc_scale if want_end_view else 0.0

    if want_end_view:
        total_w = main_w + spacing + end_w
        # First-angle ISO default: end view (looking from left) sits to the right, or left if right-side view.
        main_cx = grp_cx - total_w / 2.0 + main_w / 2.0
        end_cx = main_cx + main_w / 2.0 + spacing + end_w / 2.0
    else:
        main_cx = grp_cx
        end_cx = grp_cx

    if mode_key == "half_section":
        label = "HALF SECTION" if show_labels else None
        main_view = project_half_section_to_view(
            shape=shape,
            cutting_plane=long_plane,
            center_x=main_cx,
            center_y=grp_cy,
            scale=calc_scale,
            section_half=section_half,
            view_label=label,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
        )
    elif mode_key == "full_section":
        label = "SECTION A-A" if show_labels else ""
        main_view = project_section_to_view(
            shape=shape,
            cutting_plane=long_plane,
            center_x=main_cx,
            center_y=grp_cy,
            scale=calc_scale,
            view_label=label,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
        )
    else:
        label = "FRONT" if show_labels else None
        main_view = project_plane_to_view(
            shape=shape,
            plane=long_plane,
            center_x=main_cx,
            center_y=grp_cy,
            scale=calc_scale,
            show_hidden=show_hidden,
            view_label=label,
            view_type=ViewType.FRONT,
        )

    sheet.add_view(main_view)
    views_dict: dict[str, SheetView] = {"main": main_view}

    end_view: SheetView | None = None
    if want_end_view:
        end_view = project_plane_to_view(
            shape=shape,
            plane=end_plane,
            center_x=end_cx,
            center_y=grp_cy,
            scale=calc_scale,
            show_hidden=show_hidden,
            view_label="END VIEW" if show_labels else None,
            view_type=ViewType.RIGHT,
        )
        sheet.add_view(end_view)
        views_dict["end"] = end_view

        # Crosshair centerlines on the circular end view
        cx, cy = end_view.center_x, end_view.center_y
        r_ext = (recognized.max_outer_diameter * calc_scale) / 2.0 + 3.0
        Centerline(start=(cx - r_ext, cy), end=(cx + r_ext, cy), view=end_view)
        Centerline(start=(cx, cy - r_ext), end=(cx, cy + r_ext), view=end_view)

    layout_obj = TurnedLayout(
        scale=calc_scale,
        scale_str=scale_str,
        sheet=sheet,
        main_view=main_view,
        end_view=end_view,
        recognized=recognized,
        views=views_dict,
    )

    if auto_dimensions:
        layout_obj.auto_dimension(half_diameters=half_diameters, tolerance=tolerance)

    return layout_obj
