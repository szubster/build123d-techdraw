"""Sheet metal flat-pattern layout solver and automated blank/bend dimensioning."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

import build123d as bd

from build123d_techdraw.annotations.base import Annotation
from build123d_techdraw.annotations.dimensions import (
    DimensionType,
    LinearDimension,
    format_dimension_value,
)
from build123d_techdraw.annotations.sheet_metal import (
    BendLineAnnotation,
    BendTable,
    PunchTable,
)
from build123d_techdraw.core.directive import SheetDirective
from build123d_techdraw.core.scale import (
    calculate_auto_scale,
    find_closest_iso_scale,
    format_iso_ratio,
)
from build123d_techdraw.core.view import (
    SheetView,
    ViewType,
    project_flat_pattern_to_view,
    project_shape_to_view,
)
from build123d_techdraw.layout.auto_dimension import (
    PlannedLinearDim,
    SheetOccupancy,
    _place_stacked_linear_dims,
)
from build123d_techdraw.layout.linter import get_title_block_bbox
from build123d_techdraw.recognizers.sheet_metal import FlatPattern, unfold_sheet_metal

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet


@dataclass
class SheetMetalLayout(SheetDirective):
    """Container returned by ``add_sheet_metal_views`` holding the flat pattern, views, and tables."""

    scale: float
    scale_str: str
    sheet: DrawingSheet
    flat_view: SheetView
    flat_pattern: FlatPattern
    iso_view: SheetView | None = None
    bend_table: BendTable | None = None
    punch_table: PunchTable | None = None
    views: dict[str, SheetView] = field(default_factory=dict)

    def _apply_to_sheet(self, sheet: DrawingSheet) -> None:
        for v in self.views.values():
            sheet.add_view(v)
        for tbl in (self.bend_table, self.punch_table):
            if tbl is not None and tbl not in sheet.annotations:
                sheet.annotations.append(tbl)
                tbl.sheet = sheet
        sheet.title_info.scale = self.scale_str

    def auto_dimension(
        self,
        *,
        include_overall: bool = True,
        include_bend_stations: bool = True,
        include_punch_dims: bool = False,
        tolerance: str | None = None,
    ) -> list[Annotation]:
        """Auto-dimension the flat pattern view with overall blank and bend-station dims."""
        return auto_dimension_flat_pattern_view(
            self.flat_view,
            flat_pattern=self.flat_pattern,
            include_overall=include_overall,
            include_bend_stations=include_bend_stations,
            include_punch_dims=include_punch_dims,
            tolerance=tolerance,
        )


def _notes_bbox(sheet: DrawingSheet) -> tuple[float, float, float, float] | None:
    """Return conservative bounding box for bottom-left general notes if rendered."""
    if not sheet.show_notes or not sheet.notes:
        return None
    bx = sheet.left_margin + 4.0
    by = sheet.height_mm - sheet.bottom_margin - 34.0
    max_len = max(len(n) for n in sheet.notes)
    bw = min(sheet.width_mm * 0.45, max(90.0, max_len * 1.45 + 6.0))
    bh = 6.0 + len(sheet.notes) * 4.2
    return (bx, by, bx + bw, by + bh)


def _choose_bend_leader_offset(
    view: SheetView,
    bend_ann: BendLineAnnotation,
    occupancy: SheetOccupancy,
) -> tuple[float, float]:
    """Select a collision-free leader offset for a short bend line."""
    _, _, mx, my, _, lbl, lbl_w = bend_ann._resolved_geometry()
    shelf_w = lbl_w + 2.0
    # Prefer pushing outward from view center
    sx_pref = 1.0 if mx >= view.center_x else -1.0
    sy_pref = -1.0 if my <= view.center_y else 1.0
    dirs = [
        (sx_pref, sy_pref),
        (-sx_pref, sy_pref),
        (sx_pref, -sy_pref),
        (-sx_pref, -sy_pref),
        (0.0, sy_pref),
        (sx_pref, 0.0),
    ]
    for dist in (14.0, 20.0, 26.0, 34.0):
        for ux, uy in dirs:
            dx = ux * dist if abs(ux) > 1e-3 else (10.0 * sx_pref)
            dy = uy * dist if abs(uy) > 1e-3 else (10.0 * sy_pref)
            ex = mx + dx
            ey = my + dy
            sx = ex + (shelf_w if dx >= 0.0 else -shelf_w)
            cand_bbox = (min(ex, sx), ey - 3.6, max(ex, sx), ey + 0.6)
            if not occupancy.collides(cand_bbox, ignore_view=view, check_own_view_geom=False):
                return (dx, dy)
    return (12.0 * sx_pref, 12.0 * sy_pref)


def auto_dimension_flat_pattern_view(
    view: SheetView,
    *,
    flat_pattern: FlatPattern | None = None,
    include_overall: bool = True,
    include_bend_stations: bool = True,
    include_punch_dims: bool = False,
    tolerance: str | None = None,
) -> list[Annotation]:
    """Place collision-free bend-station and overall blank dimensions on a flat pattern view."""
    fp = flat_pattern or view.flat_pattern
    if fp is None or view.sheet is None:
        return []

    sheet = view.sheet
    occupancy = SheetOccupancy(sheet)
    notes_bb = _notes_bbox(sheet)
    if notes_bb is not None:
        occupancy.ann_bboxes.append(notes_bb)

    planned: list[PlannedLinearDim] = []
    w_model = fp.blank_width
    h_model = fp.blank_height

    if include_bend_stations and fp.bends:
        # Vertical bends (running roughly along Y) -> measure X station from left datum x=0
        x_stations: list[float] = []
        # Horizontal bends (running roughly along X) -> measure Y station from bottom datum y=0
        y_stations: list[float] = []
        for b in fp.bends:
            dx = abs(b.end_2d[0] - b.start_2d[0])
            dy = abs(b.end_2d[1] - b.start_2d[1])
            mx, my = b.midpoint_2d
            if (
                dx <= 0.5
                and dy > 1.0
                and 1.0 < mx < w_model - 1.0
                and not any(abs(mx - xs) < 0.5 for xs in x_stations)
            ):
                x_stations.append(mx)
            elif (
                dy <= 0.5
                and dx > 1.0
                and 1.0 < my < h_model - 1.0
                and not any(abs(my - ys) < 0.5 for ys in y_stations)
            ):
                y_stations.append(my)

        x_stations.sort()
        y_stations.sort()

        x0_s = view.to_sheet_x(0.0)
        for xs in x_stations:
            planned.append(
                PlannedLinearDim(
                    view=view,
                    orientation="horizontal",
                    p1_sheet=x0_s,
                    p2_sheet=view.to_sheet_x(xs),
                    span_mm=xs,
                    tolerance=tolerance,
                    preferred_side="top",
                )
            )

        y0_s = view.to_sheet_y(0.0)
        for ys in y_stations:
            planned.append(
                PlannedLinearDim(
                    view=view,
                    orientation="vertical",
                    p1_sheet=view.to_sheet_y(ys),
                    p2_sheet=y0_s,
                    span_mm=ys,
                    tolerance=tolerance,
                    preferred_side="left",
                )
            )

    if include_punch_dims and fp.punches:
        x0_s = view.to_sheet_x(0.0)
        y0_s = view.to_sheet_y(0.0)
        for p in fp.punches[:4]:
            px, py = p.center_2d
            if 1.0 < px < w_model - 1.0:
                planned.append(
                    PlannedLinearDim(
                        view=view,
                        orientation="horizontal",
                        p1_sheet=x0_s,
                        p2_sheet=view.to_sheet_x(px),
                        span_mm=px,
                        preferred_side="bottom",
                    )
                )
            if 1.0 < py < h_model - 1.0:
                planned.append(
                    PlannedLinearDim(
                        view=view,
                        orientation="vertical",
                        p1_sheet=view.to_sheet_y(py),
                        p2_sheet=y0_s,
                        span_mm=py,
                        preferred_side="right",
                    )
                )

    if include_overall and w_model > 1e-3 and h_model > 1e-3:
        planned.append(
            PlannedLinearDim(
                view=view,
                orientation="horizontal",
                p1_sheet=view.min_x,
                p2_sheet=view.max_x,
                span_mm=w_model,
                tolerance=tolerance,
                preferred_side="top",
            )
        )
        planned.append(
            PlannedLinearDim(
                view=view,
                orientation="vertical",
                p1_sheet=view.min_y,
                p2_sheet=view.max_y,
                span_mm=h_model,
                tolerance=tolerance,
                preferred_side="left",
            )
        )

    dims: list[LinearDimension] = _place_stacked_linear_dims(planned, occupancy, sheet.views)
    for dim in dims:
        paper_span = (
            abs(dim.end[0] - dim.start[0])
            if dim.dim_type == DimensionType.HORIZONTAL
            else abs(dim.end[1] - dim.start[1])
        )
        model_val = paper_span / view.scale if view.scale else paper_span
        dim.nominal = model_val
        dim.text = format_dimension_value(model_val)
    return list(dims)


def add_sheet_metal_views(
    sheet: DrawingSheet,
    shape: Any,
    *,
    k_factor: float | str = "din6935",
    thickness: float | None = None,
    base_face: bd.Face | None = None,
    scale: float | str = "auto",
    enforce_iso_scale: bool = True,
    include_formed_iso: bool = True,
    include_bend_annotations: bool = True,
    include_bend_extents: bool = False,
    include_bend_table: bool = True,
    include_punch_markers: bool = True,
    include_punch_table: bool = True,
    punch_table_grouped: bool = True,
    auto_dimensions: bool = True,
    label_mode: Literal["auto", "inline", "leader"] = "auto",
    flat_view_label: str = "FLAT PATTERN",
    iso_view_label: str = "FORMED ISOMETRIC",
    tolerance: str | None = None,
) -> SheetMetalLayout:
    """Create a complete sheet metal drawing layout (flat pattern, 3D iso, bend & punch schedules)."""
    if isinstance(shape, FlatPattern):
        fp = shape
        source_3d = fp.source_shape
    else:
        fp = unfold_sheet_metal(
            shape,
            k_factor=k_factor,
            thickness=thickness,
            base_face=base_face,
        )
        source_3d = shape

    w_sheet = sheet.width_mm
    h_sheet = sheet.height_mm
    margin_l = sheet.left_margin
    margin_r = sheet.right_margin
    margin_t = sheet.top_margin
    margin_b = sheet.bottom_margin

    tb_bbox = (
        get_title_block_bbox(sheet)
        if sheet.show_title_block
        else (
            w_sheet - margin_r,
            h_sheet - margin_b,
            w_sheet - margin_r,
            h_sheet - margin_b,
        )
    )
    tb_top_y = tb_bbox[1]
    rev_h = (
        (4.2 + len(sheet.revision_rows) * 4.2 + 4.0)
        if (sheet.show_title_block and sheet.revision_rows)
        else 0.0
    )
    right_col_top_y = margin_t + rev_h + 2.0

    notes_bb = _notes_bbox(sheet)
    notes_top_y = notes_bb[1] - 4.0 if notes_bb is not None else (h_sheet - margin_b - 6.0)

    # Pre-construct schedules to know exact table dimensions for non-overlapping placement
    bend_table: BendTable | None = (
        BendTable(fp, position=(0.0, 0.0), sheet=sheet) if include_bend_table else None
    )
    punch_table: PunchTable | None = (
        PunchTable(fp, position=(0.0, 0.0), grouped=punch_table_grouped, sheet=sheet)
        if (include_punch_table and fp.punches)
        else None
    )

    right_col_w = 0.0
    if bend_table is not None:
        right_col_w = max(right_col_w, bend_table.width)
    if punch_table is not None:
        right_col_w = max(right_col_w, punch_table.width)
    if include_formed_iso and source_3d is not None:
        right_col_w = max(right_col_w, 95.0)

    right_edge = w_sheet - margin_r - 2.0
    left_zone_max_x = (
        (right_edge - right_col_w - 14.0) if right_col_w > 0.0 else (w_sheet - margin_r - 24.0)
    )
    left_zone_min_x = margin_l + 24.0
    left_zone_min_y = margin_t + 22.0
    left_zone_max_y = min(notes_top_y - 16.0, h_sheet - margin_b - 28.0)

    avail_w = max(40.0, left_zone_max_x - left_zone_min_x)
    avail_h = max(40.0, left_zone_max_y - left_zone_min_y)

    if isinstance(scale, str) and scale.lower() == "auto":
        eff_scale = calculate_auto_scale(
            (max(fp.blank_width, 1.0), max(fp.blank_height, 1.0)),
            (avail_w, avail_h),
            margin_factor=0.82,
            enforce_iso_scale=enforce_iso_scale,
        )
    else:
        raw_scale = float(scale)
        eff_scale = find_closest_iso_scale(raw_scale) if enforce_iso_scale else raw_scale

    flat_cx = 0.5 * (left_zone_min_x + left_zone_max_x)
    flat_cy = 0.5 * (left_zone_min_y + left_zone_max_y)

    flat_view = project_flat_pattern_to_view(
        fp,
        center_x=flat_cx,
        center_y=flat_cy,
        scale=eff_scale,
        k_factor=k_factor,
        thickness=fp.thickness,
        base_face=base_face,
        view_label=flat_view_label,
    )
    sheet.add_view(flat_view)

    # Place right-column schedules cleanly above title block
    curr_bottom_y = tb_top_y - 3.0
    if bend_table is not None:
        bt_x = right_edge - bend_table.width
        bt_y = curr_bottom_y - bend_table.height
        bend_table.position = (bt_x, bt_y)
        sheet.add(bend_table)
        curr_bottom_y = bt_y - 4.0

    iso_zone_bottom_y = curr_bottom_y
    if punch_table is not None:
        pt_x = right_edge - punch_table.width
        pt_y = curr_bottom_y - punch_table.height
        # If placing punch_table above bend_table leaves too little space for iso_view, try left of bend_table
        if (
            include_formed_iso
            and source_3d is not None
            and bend_table is not None
            and (pt_y - right_col_top_y) < 58.0
            and (right_edge - bend_table.width - 4.0 - punch_table.width)
            > max(flat_view.max_x + 12.0, notes_bb[2] + 4.0 if notes_bb else 0.0)
        ):
            pt_x = right_edge - bend_table.width - 4.0 - punch_table.width
            pt_y = tb_top_y - 3.0 - punch_table.height
        else:
            iso_zone_bottom_y = pt_y - 4.0
        punch_table.position = (pt_x, pt_y)
        sheet.add(punch_table)

    iso_view: SheetView | None = None
    if include_formed_iso and source_3d is not None and source_3d is not fp.shape_2d:
        iso_left_x = max(flat_view.max_x + 14.0, right_edge - max(right_col_w, 138.0))
        iso_avail_w = max(30.0, right_edge - iso_left_x)
        iso_avail_h = max(30.0, iso_zone_bottom_y - right_col_top_y - 12.0)
        probe_iso = project_shape_to_view(
            source_3d,
            ViewType.ISOMETRIC,
            0.0,
            0.0,
            scale=1.0,
            show_hidden=False,
        )
        iso_scale = calculate_auto_scale(
            (max(probe_iso.width, 1.0), max(probe_iso.height, 1.0)),
            (iso_avail_w, iso_avail_h),
            margin_factor=0.86,
            enforce_iso_scale=enforce_iso_scale,
        )
        iso_cx = 0.5 * (iso_left_x + right_edge)
        iso_cy = 0.5 * (right_col_top_y + iso_zone_bottom_y - 10.0)
        iso_view = project_shape_to_view(
            source_3d,
            ViewType.ISOMETRIC,
            center_x=iso_cx,
            center_y=iso_cy,
            scale=iso_scale,
            show_hidden=False,
            view_label=iso_view_label,
        )
        sheet.add_view(iso_view)

    # Update title block scale
    scale_str = format_iso_ratio(eff_scale)
    sheet.title_info.scale = scale_str

    # Annotate punches first so bend leader placement sees punch tags in SheetOccupancy
    if include_punch_markers and fp.punches:
        flat_view.add_punch_markers(show_tag=True, show_callout=False)

    if include_bend_annotations and fp.bends:
        occupancy = SheetOccupancy(sheet)
        if notes_bb is not None:
            occupancy.ann_bboxes.append(notes_bb)
        for bend in fp.bends:
            b_ann = BendLineAnnotation(
                bend,
                show_bend_extents=include_bend_extents,
                label_mode=label_mode,
                view=flat_view,
            )
            _, _, _, _, eff_mode, _, _ = b_ann._resolved_geometry()
            if eff_mode == "leader" and b_ann.leader_offset is None:
                b_ann.leader_offset = _choose_bend_leader_offset(flat_view, b_ann, occupancy)
            occupancy.register(b_ann)

    if auto_dimensions:
        auto_dimension_flat_pattern_view(
            flat_view,
            flat_pattern=fp,
            include_overall=True,
            include_bend_stations=True,
            include_punch_dims=False,
            tolerance=tolerance,
        )

    views_dict: dict[str, SheetView] = {"flat": flat_view}
    if iso_view is not None:
        views_dict["iso"] = iso_view

    return SheetMetalLayout(
        scale=eff_scale,
        scale_str=scale_str,
        sheet=sheet,
        flat_view=flat_view,
        flat_pattern=fp,
        iso_view=iso_view,
        bend_table=bend_table,
        punch_table=punch_table,
        views=views_dict,
    )
