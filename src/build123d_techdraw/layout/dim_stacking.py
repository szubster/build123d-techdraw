"""ISO 129-1 / ASME Y14.5 collision-avoiding linear dimension stacking."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, NamedTuple

from build123d_techdraw.annotations.base import BBox2D
from build123d_techdraw.annotations.dimensions import (
    DimensionType,
    LinearDimension,
    format_dimension_value,
)
from build123d_techdraw.layout.occupancy import SheetOccupancy

if TYPE_CHECKING:
    from build123d_techdraw.core.view import SheetView
    from build123d_techdraw.gpu.sdf import SheetDistanceField

__all__ = [
    "DIM_STACK_STEP_MM",
    "FIRST_DIM_OFFSET_MM",
    "MAX_STACK_TIERS",
    "PlannedLinearDim",
    "dim_tier_candidate",
    "extension_hits_labels",
    "has_extension_crossing",
    "place_stacked_linear_dims",
    "preferred_sides_for_view",
]

FIRST_DIM_OFFSET_MM = 10.0
DIM_STACK_STEP_MM = 7.0
MAX_STACK_TIERS = 8

_TierChoice = tuple[tuple[float, float], tuple[float, float], float]
_PlacedSpanRecord = tuple[float, float, float, float, float]


class _SpanMetrics(NamedTuple):
    lo: float
    hi: float
    mid: float
    half_width: float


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


def preferred_sides_for_view(
    view: SheetView,
    all_views: Sequence[SheetView],
) -> dict[str, list[str]]:
    """Choose outer/unobstructed side order ('top'/'bottom', 'left'/'right') for a view."""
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


def dim_tier_candidate(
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
        bbox: BBox2D = (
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


def extension_hits_labels(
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


def has_extension_crossing(
    side_records: Sequence[_PlacedSpanRecord],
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


def _dedupe_and_sort_group(items: Sequence[PlannedLinearDim]) -> list[PlannedLinearDim]:
    """Deduplicate identical spans on the same view & orientation and sort inner-to-outer."""
    deduped: list[PlannedLinearDim] = []
    seen_spans: set[tuple[float, float]] = set()
    for it in items:
        a, b = min(it.p1_sheet, it.p2_sheet), max(it.p1_sheet, it.p2_sheet)
        sig = (round(a, 2), round(b, 2))
        if sig not in seen_spans:
            seen_spans.add(sig)
            deduped.append(it)
    deduped.sort(key=lambda d: d.span_mm)
    return deduped


def _order_sides_by_sdf(
    view: SheetView,
    orientation: str,
    side_prefs: list[str],
    n_items: int,
    occupancy: SheetOccupancy,
    sdf: SheetDistanceField,
) -> list[str]:
    """Re-order candidate sides so dense groups gravitate to unobstructed SDF space."""
    if len(side_prefs) != 2 or n_items == 0:
        return side_prefs

    n_check = min(n_items, MAX_STACK_TIERS)
    side_scores: list[tuple[int, float]] = []
    for side in side_prefs:
        clear_tiers = 0
        clr_sum = 0.0
        for tier in range(n_check):
            dist = FIRST_DIM_OFFSET_MM + tier * DIM_STACK_STEP_MM
            if orientation == "horizontal":
                y_ref = view.max_y if side == "bottom" else view.min_y
                dim_y = y_ref + (dist if side == "bottom" else -dist)
                probe: BBox2D = (view.min_x, dim_y - 3.5, view.max_x, dim_y + 2.0)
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
        side_scores[1][0] == side_scores[0][0] and side_scores[1][1] > side_scores[0][1] + 6.0
    ):
        return [side_prefs[1], side_prefs[0]]
    return side_prefs


def _has_extension_conflict(
    item: PlannedLinearDim,
    side: str,
    tier: int,
    offset: float,
    occupancy: SheetOccupancy,
    side_records: Sequence[_PlacedSpanRecord],
    span: _SpanMetrics,
) -> bool:
    """Return True if placing ``item`` on ``(side, tier)`` crosses labels or inner text."""
    return extension_hits_labels(
        item,
        side,
        tier,
        orientation=item.orientation,
        view=item.view,
        label_bboxes=occupancy.label_bboxes,
    ) or has_extension_crossing(
        side_records, abs(offset), span.lo, span.hi, span.mid, span.half_width
    )


def _select_tier_occupancy(
    item: PlannedLinearDim,
    sides_to_try: Sequence[str],
    occupancy: SheetOccupancy,
    side_placed: dict[str, list[_PlacedSpanRecord]],
    span: _SpanMetrics,
) -> tuple[_TierChoice, str] | None:
    """Choose the first non-colliding ``(choice, side)`` using 2D AABB occupancy."""
    for strict in (True, False):
        for side in sides_to_try:
            side_recs = side_placed.get(side, ())
            for tier in range(MAX_STACK_TIERS):
                start, end, offset, cand_bbox = dim_tier_candidate(
                    item.view, item, item.orientation, side, tier
                )
                if occupancy.collides(cand_bbox, ignore_view=item.view):
                    continue
                if strict and _has_extension_conflict(
                    item, side, tier, offset, occupancy, side_recs, span
                ):
                    continue
                return (start, end, offset), side
    return None


def _select_tier_sdf(
    item: PlannedLinearDim,
    sides_to_try: Sequence[str],
    occupancy: SheetOccupancy,
    sdf: SheetDistanceField,
    side_placed: dict[str, list[_PlacedSpanRecord]],
    span: _SpanMetrics,
) -> tuple[_TierChoice, str] | None:
    """Choose the best ``(choice, side)`` using SDF clearance + ISO 129-1 side stacking."""
    best_choice: _TierChoice | None = None
    best_side: str = sides_to_try[0]
    best_rank: tuple[int, int, int, int, float] | None = None

    for side_idx, side in enumerate(sides_to_try):
        side_recs = side_placed.get(side, ())
        found_clean_on_side = False
        for tier in range(MAX_STACK_TIERS):
            start, end, offset, cand_bbox = dim_tier_candidate(
                item.view, item, item.orientation, side, tier
            )
            if occupancy.collides(cand_bbox, ignore_view=item.view):
                continue
            clean_ext = (
                0
                if _has_extension_conflict(item, side, tier, offset, occupancy, side_recs, span)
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
                best_side = side
            if clean_ext == 1 and bucket == 2:
                found_clean_on_side = True
                break
        if found_clean_on_side:
            break

    if best_choice is None:
        return None
    return best_choice, best_side


def _shift_movable_view_label(view: SheetView, dim_bb: BBox2D) -> None:
    """Push a movable bottom view label below an outermost bottom dimension."""
    new_bot = max(view.bottom_annotation_y, dim_bb[3] + 2.0)
    view.bottom_annotation_y = new_bot
    if view.view_label_pos is not None:
        view.view_label_pos = (view.view_label_pos[0], new_bot + 8.0)


def place_stacked_linear_dims(
    planned: Sequence[PlannedLinearDim],
    occupancy: SheetOccupancy,
    all_views: Sequence[SheetView],
    *,
    sdf: SheetDistanceField | None = None,
) -> list[LinearDimension]:
    """Stack planned linear dimensions inner-to-outer (10 mm + 7 mm * k) avoiding collisions."""
    placed: list[LinearDimension] = []

    groups: dict[tuple[int, str], list[PlannedLinearDim]] = {}
    for item in planned:
        if item.span_mm < 1e-3:
            continue
        groups.setdefault((id(item.view), item.orientation), []).append(item)

    for (_, orientation), items in groups.items():
        view = items[0].view
        deduped = _dedupe_and_sort_group(items)
        side_prefs = preferred_sides_for_view(view, all_views)[orientation]
        if sdf is not None:
            side_prefs = _order_sides_by_sdf(
                view, orientation, side_prefs, len(deduped), occupancy, sdf
            )

        side_placed: dict[str, list[_PlacedSpanRecord]] = {}
        view_scale = view.scale if abs(view.scale) > 1e-6 else 1.0

        for it in deduped:
            sides_to_try = list(side_prefs)
            if it.preferred_side and it.preferred_side in sides_to_try:
                sides_to_try.remove(it.preferred_side)
                sides_to_try.insert(0, it.preferred_side)

            val_str = f"{it.prefix}{format_dimension_value(it.span_mm / view_scale)}"
            c_lo = min(it.p1_sheet, it.p2_sheet)
            c_hi = max(it.p1_sheet, it.p2_sheet)
            span = _SpanMetrics(
                lo=c_lo,
                hi=c_hi,
                mid=0.5 * (c_lo + c_hi),
                half_width=max(4.5, 0.5 * len(val_str) * 2.2 + 1.5),
            )

            selected = (
                _select_tier_occupancy(it, sides_to_try, occupancy, side_placed, span)
                if sdf is None
                else _select_tier_sdf(it, sides_to_try, occupancy, sdf, side_placed, span)
            )

            if selected is None:
                start, end, offset, _ = dim_tier_candidate(
                    view, it, orientation, sides_to_try[0], 0
                )
                chosen: _TierChoice = (start, end, offset)
                chosen_side = sides_to_try[0]
            else:
                chosen, chosen_side = selected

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
                (
                    span.lo,
                    span.hi,
                    span.mid - span.half_width,
                    span.mid + span.half_width,
                    abs(chosen[2]),
                )
            )
            if (
                orientation == "horizontal"
                and chosen[2] > 0.0
                and id(view) in occupancy.movable_label_views
            ):
                _shift_movable_view_label(view, dim.bounding_box_2d())
            if sdf is not None:
                dim_bb = dim.bounding_box_2d()
                if orientation == "horizontal" and abs(chosen[1][0] - chosen[0][0]) < 12.0:
                    dim_bb = (dim_bb[0] - 4.0, dim_bb[1], dim_bb[2] + 4.0, dim_bb[3])
                sdf.mark_occupied_box(dim_bb, pad_mm=0.5)
            placed.append(dim)

    return placed
