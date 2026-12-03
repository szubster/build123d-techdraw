"""Smart collision-avoiding auto-dimension placement and canonical view de-duplication.

Implements ISO 129-1 / ASME Y14.5 dimension stacking (10 mm first offset from
geometry contour, 7 mm step between parallel dimension lines) and assigns each
recognized 3D feature to a single canonical orthographic view to prevent
duplicate dimensions across views.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

import build123d as bd

from build123d_techdraw.annotations.base import Annotation, BBox2D
from build123d_techdraw.annotations.callouts import (
    BOMBalloon,
    HoleCallout,
    LeaderNote,
    leader_bbox_2d,
)
from build123d_techdraw.annotations.centerlines import Centerline, CenterMark
from build123d_techdraw.annotations.dimensions import (
    DimensionType,
    LinearDimension,
    format_dimension_value,
)
from build123d_techdraw.core.view import VIEW_VECTORS, ViewType
from build123d_techdraw.gpu.sdf import (
    SheetDistanceField,
    _sheet_bom_table_bbox,
    _sheet_notes_bbox,
    _sheet_revision_table_bbox,
    compute_sheet_sdf,
)
from build123d_techdraw.layout.linter import get_title_block_bbox
from build123d_techdraw.recognizers.features import (
    RecognizedFeatures,
    recognize_features,
)

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet
    from build123d_techdraw.core.view import SheetView

FIRST_DIM_OFFSET_MM = 10.0
DIM_STACK_STEP_MM = 7.0
MAX_STACK_TIERS = 8


@dataclass
class PlannedLinearDim:
    """Intermediate representation of a linear dimension before collision-free stacking."""

    view: SheetView
    orientation: str  # "horizontal" or "vertical"
    p1_sheet: float  # X for horizontal, Y for vertical
    p2_sheet: float  # X for horizontal, Y for vertical
    span_mm: float
    prefix: str = ""
    tolerance: str | None = None
    preferred_side: str | None = None  # "top"|"bottom" for horizontal, "left"|"right" for vertical


def _bboxes_overlap(
    b1: tuple[float, float, float, float],
    b2: tuple[float, float, float, float],
    pad: float = 1.0,
) -> bool:
    """Return True if two 2D bounding boxes overlap (with optional padding)."""
    return not (
        b1[2] + pad <= b2[0] or b1[0] - pad >= b2[2] or b1[3] + pad <= b2[1] or b1[1] - pad >= b2[3]
    )


class SheetOccupancy:
    """Tracks occupied 2D regions on a DrawingSheet using linter-compatible bounding boxes."""

    def __init__(self, sheet: DrawingSheet) -> None:
        self.sheet = sheet
        self.bounds = (
            sheet.left_margin,
            sheet.top_margin,
            sheet.width_mm - sheet.right_margin,
            sheet.height_mm - sheet.bottom_margin,
        )
        self.tb_bbox: tuple[float, float, float, float] | None = (
            get_title_block_bbox(sheet) if sheet.show_title_block else None
        )
        self.view_bboxes: list[tuple[SheetView, tuple[float, float, float, float]]] = []
        self.label_bboxes: list[tuple[float, float, float, float]] = []
        self.movable_label_views: set[int] = set()

        self.ann_bboxes: list[tuple[float, float, float, float]] = []
        for sheet_box in (
            _sheet_bom_table_bbox(sheet),
            _sheet_revision_table_bbox(sheet),
            _sheet_notes_bbox(sheet),
        ):
            if sheet_box is not None:
                self.ann_bboxes.append(sheet_box)
        for ann in sheet.annotations:
            if isinstance(ann, CenterMark):
                continue
            bb = ann.bounding_box_2d()
            if bb is not None:
                self.ann_bboxes.append(bb)

        for v in sheet.views:
            self.view_bboxes.append((v, (v.min_x, v.min_y, v.max_x, v.max_y)))
            if v.view_label:
                has_below = any(
                    ov is not v
                    and ov.center_y > v.center_y + 5.0
                    and abs(ov.center_x - v.center_x) < 120.0
                    for ov in sheet.views
                )
                probe_below = (v.center_x - 24.0, v.max_y + 2.0, v.center_x + 24.0, v.max_y + 38.0)
                below_clear = (
                    not has_below
                    and v.max_y + 38.0 <= self.bounds[3]
                    and (
                        self.tb_bbox is None
                        or not _bboxes_overlap(probe_below, self.tb_bbox, pad=1.0)
                    )
                    and not any(_bboxes_overlap(probe_below, ab, pad=1.0) for ab in self.ann_bboxes)
                )
                if below_clear:
                    self.movable_label_views.add(id(v))
                else:
                    self.label_bboxes.append(
                        (v.center_x - 22.0, v.max_y + 1.5, v.center_x + 22.0, v.max_y + 11.5)
                    )

    def in_bounds(self, bbox: tuple[float, float, float, float]) -> bool:
        """Return True if bbox lies strictly inside sheet drawable margins."""
        return (
            bbox[0] >= self.bounds[0]
            and bbox[1] >= self.bounds[1]
            and bbox[2] <= self.bounds[2]
            and bbox[3] <= self.bounds[3]
        )

    def collides(
        self,
        bbox: tuple[float, float, float, float],
        *,
        ignore_view: SheetView | None = None,
        check_own_view_geom: bool = False,
    ) -> bool:
        """Return True if bbox collides with margins, title block, views, labels, or annotations."""
        if not self.in_bounds(bbox):
            return True
        if self.tb_bbox is not None and _bboxes_overlap(bbox, self.tb_bbox, pad=1.5):
            return True
        for v, v_bb in self.view_bboxes:
            if not check_own_view_geom and v is ignore_view:
                continue
            if _bboxes_overlap(bbox, v_bb, pad=1.5):
                return True
        for l_bb in self.label_bboxes:
            if _bboxes_overlap(bbox, l_bb, pad=1.0):
                return True
        return any(_bboxes_overlap(bbox, a_bb, pad=1.0) for a_bb in self.ann_bboxes)

    def register(self, ann: Annotation) -> None:
        """Register a newly placed annotation's 2D bounding box."""
        bb = ann.bounding_box_2d()
        if bb is not None:
            self.ann_bboxes.append(bb)


def _pick_view(
    views_map: dict[ViewType, SheetView],
    candidates: list[ViewType],
) -> SheetView | None:
    """Return the first available SheetView matching candidate ViewTypes."""
    for vt in candidates:
        if vt in views_map:
            return views_map[vt]
    return None


def _preferred_sides_for_view(
    view: SheetView,
    all_views: list[SheetView],
) -> dict[str, list[str]]:
    """Choose outer/unobstructed side order ('top'/'bottom', 'left'/'right') for a view."""
    # Check if other views sit above, below, left, or right of this view
    has_above = any(
        ov is not view
        and ov.center_y < view.center_y - 5.0
        and abs(ov.center_x - view.center_x) < 120.0
        for ov in all_views
    )
    has_below = any(
        ov is not view
        and ov.center_y > view.center_y + 5.0
        and abs(ov.center_x - view.center_x) < 120.0
        for ov in all_views
    )
    has_left = any(
        ov is not view
        and ov.center_x < view.center_x - 5.0
        and abs(ov.center_y - view.center_y) < 120.0
        for ov in all_views
    )
    has_right = any(
        ov is not view
        and ov.center_x > view.center_x + 5.0
        and abs(ov.center_y - view.center_y) < 120.0
        for ov in all_views
    )

    h_sides = ["bottom", "top"]
    if has_below and not has_above:
        h_sides = ["top", "bottom"]
    elif not has_below and has_above:
        h_sides = ["bottom", "top"]

    v_sides = ["left", "right"]
    if has_left and not has_right:
        v_sides = ["right", "left"]
    elif not has_left and has_right:
        v_sides = ["left", "right"]

    return {"horizontal": h_sides, "vertical": v_sides}


def _dim_tier_candidate(
    view: SheetView,
    item: PlannedLinearDim,
    orientation: str,
    side: str,
    tier: int,
) -> tuple[tuple[float, float], tuple[float, float], float, BBox2D]:
    """Compute ``(start, end, offset, cand_bbox)`` for a single stacked dimension tier."""
    dist = FIRST_DIM_OFFSET_MM + tier * DIM_STACK_STEP_MM
    if orientation == "horizontal":
        y_ref = view.max_y if side == "bottom" else view.min_y
        offset = dist if side == "bottom" else -dist
        dim_y = y_ref + offset
        bbox = (
            min(item.p1_sheet, item.p2_sheet),
            dim_y - 3.5,
            max(item.p1_sheet, item.p2_sheet),
            dim_y + 2.0,
        )
        return (item.p1_sheet, y_ref), (item.p2_sheet, y_ref), offset, bbox
    x_ref = view.max_x if side == "right" else view.min_x
    offset = dist if side == "right" else -dist
    dim_x = x_ref + offset
    bbox = (
        dim_x - 3.5,
        min(item.p1_sheet, item.p2_sheet),
        dim_x + 2.0,
        max(item.p1_sheet, item.p2_sheet),
    )
    return (x_ref, item.p1_sheet), (x_ref, item.p2_sheet), offset, bbox


def _bbox_is_linter_clean(
    bbox: BBox2D,
    occupancy: SheetOccupancy,
    reserved_boxes: Sequence[BBox2D] = (),
) -> bool:
    """Return True if ``bbox`` stays in bounds and avoids title block and overlap lints."""
    if not occupancy.in_bounds(bbox):
        return False
    if occupancy.tb_bbox is not None and _bboxes_overlap(bbox, occupancy.tb_bbox, pad=0.5):
        return False
    for existing in occupancy.ann_bboxes:
        ox = max(0.0, min(bbox[2], existing[2]) - max(bbox[0], existing[0]))
        oy = max(0.0, min(bbox[3], existing[3]) - max(bbox[1], existing[1]))
        if ox > 3.5 and oy > 2.5:
            return False
    for reserved in reserved_boxes:
        ox = max(0.0, min(bbox[2], reserved[2]) - max(bbox[0], reserved[0]))
        oy = max(0.0, min(bbox[3], reserved[3]) - max(bbox[1], reserved[1]))
        if ox > 3.5 and oy > 2.5:
            return False
    return True


def _peer_target_boxes(
    target_xy: tuple[float, float],
    peer_points: Sequence[tuple[float, float]],
) -> list[BBox2D]:
    """Build 8x8 mm protection boxes around peer leader targets so earlier leaders don't trap them."""
    return [
        (px - 4.0, py - 4.0, px + 4.0, py + 4.0)
        for px, py in peer_points
        if math.hypot(px - target_xy[0], py - target_xy[1]) > 0.5
    ]


def _extension_hits_labels(
    cand_item: PlannedLinearDim,
    side: str,
    tier: int,
    *,
    orientation: str,
    view: SheetView,
    label_bboxes: Sequence[BBox2D],
) -> bool:
    """Return True if a bottom horizontal extension line would intersect a fixed view label."""
    if orientation != "horizontal" or side != "bottom":
        return False
    dist = FIRST_DIM_OFFSET_MM + tier * DIM_STACK_STEP_MM
    y_lo = view.max_y
    y_hi = view.max_y + dist
    x_a = min(cand_item.p1_sheet, cand_item.p2_sheet)
    x_b = max(cand_item.p1_sheet, cand_item.p2_sheet)
    return any(
        y_hi >= l_bb[1]
        and y_lo <= l_bb[3]
        and ((l_bb[0] - 1.5 <= x_a <= l_bb[2] + 1.5) or (l_bb[0] - 1.5 <= x_b <= l_bb[2] + 1.5))
        for l_bb in label_bboxes
    )


def _has_extension_crossing(
    side_records: Sequence[tuple[float, float, float, float, float]],
    abs_off: float,
    c_lo: float,
    c_hi: float,
    c_mid: float,
    c_hw: float,
) -> bool:
    """Return True if extension lines of ``abs_off`` would bisect an inner tier's dimension text."""
    for p_lo, p_hi, p_tlo, p_thi, p_off in side_records:
        if p_off < abs_off - 0.1 and ((p_tlo <= c_lo <= p_thi) or (p_tlo <= c_hi <= p_thi)):
            return True
        if p_off > abs_off + 0.1 and (
            (c_mid - c_hw <= p_lo <= c_mid + c_hw) or (c_mid - c_hw <= p_hi <= c_mid + c_hw)
        ):
            return True
    return False


def _place_stacked_linear_dims(
    planned: list[PlannedLinearDim],
    occupancy: SheetOccupancy,
    all_views: list[SheetView],
    *,
    sdf: SheetDistanceField | None = None,
) -> list[LinearDimension]:
    """Stack planned linear dimensions inner-to-outer (10 mm + 7 mm * k) avoiding collisions."""
    placed: list[LinearDimension] = []

    # Group by (id(view), orientation)
    groups: dict[tuple[int, str], list[PlannedLinearDim]] = {}
    for item in planned:
        if item.span_mm < 1e-3:
            continue
        key = (id(item.view), item.orientation)
        groups.setdefault(key, []).append(item)

    for (_, orientation), items in groups.items():
        view = items[0].view
        # Deduplicate identical spans on the same view & orientation
        deduped: list[PlannedLinearDim] = []
        seen_spans: set[tuple[float, float]] = set()
        for it in items:
            a, b = min(it.p1_sheet, it.p2_sheet), max(it.p1_sheet, it.p2_sheet)
            sig = (round(a, 2), round(b, 2))
            if sig not in seen_spans:
                seen_spans.add(sig)
                deduped.append(it)

        # Sort innermost (shortest span) to outermost (overall span)
        deduped.sort(key=lambda d: d.span_mm)

        side_prefs = _preferred_sides_for_view(view, all_views)[orientation]

        if sdf is not None and len(side_prefs) == 2 and deduped:
            # Evaluate how many stacked tiers fit cleanly on each side using the SDF
            # so dense dimension groups naturally gravitate to unobstructed sheet space.
            n_check = min(len(deduped), MAX_STACK_TIERS)
            side_scores: list[tuple[int, float]] = []
            for side in side_prefs:
                clear_tiers = 0
                clr_sum = 0.0
                for tier in range(n_check):
                    dist = FIRST_DIM_OFFSET_MM + tier * DIM_STACK_STEP_MM
                    if orientation == "horizontal":
                        y_ref = view.max_y if side == "bottom" else view.min_y
                        dim_y = y_ref + (dist if side == "bottom" else -dist)
                        probe = (view.min_x, dim_y - 3.5, view.max_x, dim_y + 2.0)
                    else:
                        x_ref = view.max_x if side == "right" else view.min_x
                        dim_x = x_ref + (dist if side == "right" else -dist)
                        probe = (dim_x - 3.5, view.min_y, dim_x + 2.0, view.max_y)
                    if not occupancy.collides(probe, ignore_view=view):
                        clr = sdf.box_min_clearance(*probe)
                        if clr >= 1.0:
                            clear_tiers += 1
                            clr_sum += min(clr, 40.0)
                side_scores.append((clear_tiers, clr_sum))
            if side_scores[1][0] > side_scores[0][0] or (
                side_scores[1][0] == side_scores[0][0]
                and side_scores[1][1] > side_scores[0][1] + 6.0
            ):
                side_prefs = [side_prefs[1], side_prefs[0]]

        side_placed: dict[str, list[tuple[float, float, float, float, float]]] = {}
        view_scale = view.scale if abs(view.scale) > 1e-6 else 1.0

        for it in deduped:
            sides_to_try = list(side_prefs)
            if it.preferred_side and it.preferred_side in sides_to_try:
                sides_to_try.remove(it.preferred_side)
                sides_to_try.insert(0, it.preferred_side)

            val_str = f"{it.prefix}{format_dimension_value(it.span_mm / view_scale)}"
            c_lo = min(it.p1_sheet, it.p2_sheet)
            c_hi = max(it.p1_sheet, it.p2_sheet)
            c_mid = 0.5 * (c_lo + c_hi)
            c_hw = max(4.5, 0.5 * len(val_str) * 2.2 + 1.5)

            chosen: tuple[tuple[float, float], tuple[float, float], float] | None = None
            chosen_side = sides_to_try[0]

            if sdf is None:
                for strict in (True, False):
                    for side in sides_to_try:
                        side_recs = side_placed.get(side, ())
                        for tier in range(MAX_STACK_TIERS):
                            start, end, offset, cand_bbox = _dim_tier_candidate(
                                view, it, orientation, side, tier
                            )
                            if occupancy.collides(cand_bbox, ignore_view=view):
                                continue
                            if strict and (
                                _extension_hits_labels(
                                    it,
                                    side,
                                    tier,
                                    orientation=orientation,
                                    view=view,
                                    label_bboxes=occupancy.label_bboxes,
                                )
                                or _has_extension_crossing(
                                    side_recs, abs(offset), c_lo, c_hi, c_mid, c_hw
                                )
                            ):
                                continue
                            chosen = (start, end, offset)
                            chosen_side = side
                            break
                        if chosen is not None:
                            break
                    if chosen is not None:
                        break
            else:
                # SDF-guided tier selection: preserve ISO 129-1 single-side stacking
                # while checking true 2D SDF clearance against tables, notes, and contours.
                best_choice: tuple[tuple[float, float], tuple[float, float], float] | None = None
                best_rank: tuple[int, int, int, int, float] | None = None

                for side_idx, side in enumerate(sides_to_try):
                    side_recs = side_placed.get(side, ())
                    found_clean_on_side = False
                    for tier in range(MAX_STACK_TIERS):
                        start, end, offset, cand_bbox = _dim_tier_candidate(
                            view, it, orientation, side, tier
                        )
                        if occupancy.collides(cand_bbox, ignore_view=view):
                            continue
                        clean_ext = (
                            0
                            if (
                                _extension_hits_labels(
                                    it,
                                    side,
                                    tier,
                                    orientation=orientation,
                                    view=view,
                                    label_bboxes=occupancy.label_bboxes,
                                )
                                or _has_extension_crossing(
                                    side_recs, abs(offset), c_lo, c_hi, c_mid, c_hw
                                )
                            )
                            else 1
                        )
                        clr = sdf.box_min_clearance(*cand_bbox)
                        # ISO 129-1 7 mm stacking leaves 1.5 mm gap between adjacent 5.5 mm
                        # dim boxes; with 0.5 mm dim padding, adjacent clean tiers have >=0.5 mm.
                        bucket = 2 if clr >= 0.5 else (1 if clr > 0.0 else 0)
                        rank = (clean_ext, bucket, -side_idx, -tier, min(clr, 6.0))
                        if best_rank is None or rank > best_rank:
                            best_rank = rank
                            best_choice = (start, end, offset)
                            chosen_side = side
                        if clean_ext == 1 and bucket == 2:
                            found_clean_on_side = True
                            break
                    if found_clean_on_side:
                        break
                chosen = best_choice

            if chosen is None:
                start, end, offset, _ = _dim_tier_candidate(
                    view, it, orientation, sides_to_try[0], 0
                )
                chosen = (start, end, offset)
                chosen_side = sides_to_try[0]

            dim_type = (
                DimensionType.HORIZONTAL if orientation == "horizontal" else DimensionType.VERTICAL
            )
            dim = LinearDimension(
                start=chosen[0],
                end=chosen[1],
                offset=chosen[2],
                dim_type=dim_type,
                prefix=it.prefix,
                tolerance=it.tolerance,
                nominal=it.span_mm / view_scale,
                view=view,
            )
            occupancy.register(dim)
            side_placed.setdefault(chosen_side, []).append(
                (c_lo, c_hi, c_mid - c_hw, c_mid + c_hw, abs(chosen[2]))
            )
            if (
                orientation == "horizontal"
                and chosen[2] > 0.0
                and id(view) in occupancy.movable_label_views
            ):
                dim_bb = dim.bounding_box_2d()
                new_bot = max(view.bottom_annotation_y, dim_bb[3] + 2.0)
                view.bottom_annotation_y = new_bot
                if view.view_label_pos is not None:
                    view.view_label_pos = (view.view_label_pos[0], new_bot + 8.0)
            if sdf is not None:
                dim_bb = dim.bounding_box_2d()
                if orientation == "horizontal" and abs(chosen[1][0] - chosen[0][0]) < 12.0:
                    dim_bb = (dim_bb[0] - 4.0, dim_bb[1], dim_bb[2] + 4.0, dim_bb[3])
                sdf.mark_occupied_box(dim_bb, pad_mm=0.5)
            placed.append(dim)

    return placed


def _is_linter_clean_leader(
    target_xy: tuple[float, float],
    elbow_offset: tuple[float, float],
    shelf_length: float,
    occupancy: SheetOccupancy,
    reserved_target_boxes: Sequence[BBox2D] = (),
) -> bool:
    """Return True if a leader note with ``elbow_offset`` produces zero sheet lint warnings."""
    return _bbox_is_linter_clean(
        leader_bbox_2d(target_xy, elbow_offset, shelf_length),
        occupancy,
        reserved_target_boxes,
    )


def _leader_shelf_bbox(
    target_xy: tuple[float, float],
    elbow_offset: tuple[float, float],
    shelf_length: float,
    text_height_mm: float = 8.0,
) -> BBox2D:
    """Return the visual text-shelf bounding box for a leader note or hole callout."""
    ex = target_xy[0] + elbow_offset[0]
    ey = target_xy[1] + elbow_offset[1]
    sx = ex + (shelf_length if elbow_offset[0] >= 0.0 else -shelf_length)
    return (min(ex, sx), ey - text_height_mm + 1.5, max(ex, sx), ey + 2.0)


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
        validator=lambda off: _is_linter_clean_leader(
            target_sheet, off, est_shelf, occupancy, reserved_target_boxes
        ),
    )
    if reserved_target_boxes and not _is_linter_clean_leader(
        target_sheet, elbow_offset, est_shelf, occupancy
    ):
        elbow_offset = sdf.find_best_leader_elbow(
            target_sheet,
            shelf_length_mm=est_shelf,
            text_height_mm=8.0,
            min_dist_mm=12.0,
            max_dist_mm=65.0,
            avoid_leader_crossings=True,
            validator=lambda off: _is_linter_clean_leader(target_sheet, off, est_shelf, occupancy),
        )

    hc = HoleCallout(
        center=target_sheet,
        elbow_offset=elbow_offset,
        shelf_length=est_shelf,
        view=view,
        **callout_kwargs,
    )
    occupancy.register(hc)
    shelf_box = _leader_shelf_bbox(target_sheet, elbow_offset, est_shelf, text_height_mm=8.0)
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
    tx, ty = target_sheet
    eff_shelf = max(float(shelf_length), _estimate_hole_callout_shelf(callout_kwargs))
    # Radial outward direction from view center
    vx = tx - view.center_x
    vy = ty - view.center_y
    v_len = math.hypot(vx, vy)
    if v_len > 1e-3:
        ux, uy = vx / v_len, vy / v_len
    else:
        ux, uy = 0.707, -0.707

    base_dirs = [
        (ux, uy),
        (0.75, -0.65),
        (-0.75, -0.65),
        (0.75, 0.65),
        (-0.75, 0.65),
        (0.95, -0.35),
        (-0.95, -0.35),
        (0.95, 0.35),
        (-0.95, 0.35),
    ]

    best_offset: tuple[float, float] | None = None
    for dist in (18.0, 26.0, 34.0):
        for dx_u, dy_u in base_dirs:
            dx = dx_u * dist
            dy = dy_u * dist
            ex = tx + dx
            ey = ty + dy
            sx = ex + (eff_shelf if dx >= 0 else -eff_shelf)
            cand_bbox = (
                min(tx, ex, sx),
                min(ty, ey) - 4.0,
                max(tx, ex, sx),
                max(ty, ey) + 4.0,
            )
            # Check strictly outside view geometry first, then allow inside own view if needed
            if not occupancy.collides(cand_bbox, ignore_view=view, check_own_view_geom=True):
                best_offset = (dx, dy)
                break
        if best_offset is not None:
            break

    if best_offset is None:
        for dist in (18.0, 26.0):
            for dx_u, dy_u in base_dirs:
                dx = dx_u * dist
                dy = dy_u * dist
                ex = tx + dx
                ey = ty + dy
                sx = ex + (eff_shelf if dx >= 0 else -eff_shelf)
                cand_bbox = (
                    min(tx, ex, sx),
                    min(ty, ey) - 4.0,
                    max(tx, ex, sx),
                    max(ty, ey) + 4.0,
                )
                if not occupancy.collides(cand_bbox, ignore_view=view, check_own_view_geom=False):
                    best_offset = (dx, dy)
                    break
            if best_offset is not None:
                break

    if best_offset is None:
        best_offset = (20.0, -15.0)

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
            validator=lambda off: _is_linter_clean_leader(
                target_sheet, off, eff_shelf, occupancy, reserved_target_boxes
            ),
        )
        if reserved_target_boxes and not _is_linter_clean_leader(
            target_sheet, elbow_offset, eff_shelf, occupancy
        ):
            elbow_offset = active_sdf.find_best_leader_elbow(
                target_sheet,
                shelf_length_mm=eff_shelf,
                text_height_mm=text_h,
                min_dist_mm=12.0,
                max_dist_mm=65.0,
                avoid_leader_crossings=True,
                validator=lambda off: _is_linter_clean_leader(
                    target_sheet, off, eff_shelf, occupancy
                ),
            )
    else:
        tx, ty = target_sheet
        vx = tx - view.center_x
        vy = ty - view.center_y
        v_len = math.hypot(vx, vy)
        ux, uy = (vx / v_len, vy / v_len) if v_len > 1e-3 else (0.707, -0.707)
        base_dirs = [
            (ux, uy),
            (0.75, -0.65),
            (-0.75, -0.65),
            (0.75, 0.65),
            (-0.75, 0.65),
            (0.95, -0.35),
            (-0.95, -0.35),
            (0.95, 0.35),
            (-0.95, 0.35),
        ]
        elbow_offset = (20.0, -15.0)
        found = False
        for check_geom in (True, False):
            for dist in (18.0, 26.0, 34.0):
                for dx_u, dy_u in base_dirs:
                    off = (dx_u * dist, dy_u * dist)
                    cand_bbox = leader_bbox_2d(target_sheet, off, eff_shelf)
                    if not occupancy.collides(
                        cand_bbox, ignore_view=view, check_own_view_geom=check_geom
                    ) and _bbox_is_linter_clean(cand_bbox, occupancy, reserved_target_boxes):
                        elbow_offset = off
                        found = True
                        break
                if found:
                    break
            if found:
                break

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
        shelf_box = _leader_shelf_bbox(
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
        _place_stacked_linear_dims(planned_linear, occupancy, all_views, sdf=active_sdf)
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
                peer_boxes = _peer_target_boxes(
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
                peer_boxes = _peer_target_boxes(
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
        return _bbox_is_linter_clean(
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
        peer_boxes = _peer_target_boxes(target_sheet, [resolved[j][0] for j in remaining])

        def _validate_leader(
            off: tuple[float, float],
            *,
            ts: tuple[float, float] = target_sheet,
            sl: float = eff_shelf,
            pb: list[BBox2D] = peer_boxes,
        ) -> bool:
            return _is_linter_clean_leader(ts, off, sl, occupancy, pb)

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
        shelf_box = _leader_shelf_bbox(target_sheet, elbow_offset, eff_shelf, text_height_mm=text_h)
        active_sdf.mark_occupied_box(shelf_box, pad_mm=1.5)
        active_sdf.register_leader_segment(
            target_sheet,
            (target_sheet[0] + elbow_offset[0], target_sheet[1] + elbow_offset[1]),
        )
        placed_by_idx[idx] = note

    return [placed_by_idx[i] for i in range(len(resolved))]
