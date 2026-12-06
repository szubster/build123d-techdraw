"""Unit tests for layout.occupancy and layout.dim_stacking."""

from __future__ import annotations

import build123d as bd
import pytest

from build123d_techdraw import (
    BoltCircle,
    Centerline,
    CenterMark,
    DrawingSheet,
    LinearDimension,
    SheetSize,
    ViewType,
    run_sheet_lint,
)
from build123d_techdraw.gpu import compute_sheet_sdf
from build123d_techdraw.layout.dim_stacking import (
    DIM_STACK_STEP_MM,
    FIRST_DIM_OFFSET_MM,
    PlannedLinearDim,
    place_stacked_linear_dims,
    preferred_sides_for_view,
)
from build123d_techdraw.layout.occupancy import (
    SheetOccupancy,
    bbox_is_linter_clean,
    bboxes_overlap,
    find_collision_free_leader_offset,
    is_linter_clean_leader,
    leader_shelf_bbox,
    peer_target_boxes,
)


def test_bboxes_overlap_and_linter_clean_helpers() -> None:
    """Verify bbox overlap, peer protection boxes, shelf bounds, and linter-clean checks."""
    assert bboxes_overlap((0.0, 0.0, 10.0, 10.0), (5.0, 5.0, 15.0, 15.0), pad=0.0)
    assert bboxes_overlap((0.0, 0.0, 10.0, 10.0), (10.5, 0.0, 20.0, 10.0), pad=1.0)
    assert not bboxes_overlap((0.0, 0.0, 10.0, 10.0), (12.0, 0.0, 20.0, 10.0), pad=1.0)

    peers = peer_target_boxes((50.0, 50.0), [(50.2, 50.1), (80.0, 60.0)])
    assert peers == [(76.0, 56.0, 84.0, 64.0)]

    assert leader_shelf_bbox((10.0, 20.0), (5.0, -4.0), 18.0) == (15.0, 9.5, 33.0, 18.0)
    assert leader_shelf_bbox((50.0, 20.0), (-5.0, -4.0), 18.0) == (27.0, 9.5, 45.0, 18.0)

    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    occ = SheetOccupancy(sheet)
    assert bbox_is_linter_clean((60.0, 60.0, 80.0, 70.0), occ)
    assert not bbox_is_linter_clean((0.0, 0.0, 20.0, 20.0), occ)
    assert occ.tb_bbox is not None
    assert not bbox_is_linter_clean(occ.tb_bbox, occ)
    assert not bbox_is_linter_clean(
        (60.0, 60.0, 80.0, 70.0), occ, reserved_boxes=[(62.0, 61.0, 75.0, 68.0)]
    )
    assert is_linter_clean_leader((60.0, 60.0), (12.0, -10.0), 18.0, occ)


def test_sheet_occupancy_chrome_views_and_construction_exemptions() -> None:
    """SheetOccupancy tracks chrome/views, exempts construction lines, and marks movable labels."""
    part = bd.Box(60.0, 40.0, 20.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    sheet.add_bom_item(1, 1, "P-01", "Block", "Steel")
    front = sheet.add_view(
        part, ViewType.FRONT, center=(120.0, 90.0), scale=1.0, view_label="FRONT"
    )
    top = sheet.add_view(part, ViewType.TOP, center=(120.0, 175.0), scale=1.0, view_label="TOP")
    base_chrome_count = len(SheetOccupancy(sheet).ann_bboxes)
    assert base_chrome_count == 3  # BOM, revision table, and general notes

    CenterMark(center=(front.center_x, front.center_y), size=10.0, view=front)
    Centerline(start=(front.min_x, front.center_y), end=(front.max_x, front.center_y), view=front)
    BoltCircle(center=(top.center_x, top.center_y), diameter=20.0, num_holes=4, view=top)

    occ = SheetOccupancy(sheet)
    # Construction geometry must not add entries beyond the sheet chrome boxes.
    assert len(occ.ann_bboxes) == base_chrome_count
    assert id(top) in occ.movable_label_views
    assert id(front) not in occ.movable_label_views
    assert len(occ.label_bboxes) == 1

    inside_front = (
        front.center_x - 5.0,
        front.center_y - 5.0,
        front.center_x + 5.0,
        front.center_y + 5.0,
    )
    assert occ.collides(inside_front, ignore_view=front, check_own_view_geom=True)
    assert not occ.collides(inside_front, ignore_view=front, check_own_view_geom=False)

    dim = LinearDimension(
        start=(top.min_x, top.min_y),
        end=(top.max_x, top.min_y),
        offset=-10.0,
        view=top,
    )
    occ.register(dim)
    assert len(occ.ann_bboxes) == base_chrome_count + 1


def test_find_collision_free_leader_offset_avoids_neighbor_view() -> None:
    """Radial leader search steers away from an adjacent blocking view."""
    part = bd.Box(40.0, 30.0, 15.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    v_main = sheet.add_view(part, ViewType.TOP, center=(120.0, 130.0), scale=1.0)
    v_right = sheet.add_view(part, ViewType.RIGHT, center=(175.0, 130.0), scale=1.0)
    occ = SheetOccupancy(sheet)

    target = (v_main.max_x - 2.0, v_main.center_y)
    off = find_collision_free_leader_offset(
        v_main,
        target,
        occ,
        shelf_length=20.0,
        strict_distances=(18.0, 26.0, 34.0),
        relaxed_distances=(18.0, 26.0),
        require_linter_clean=True,
    )
    cand_bb = leader_shelf_bbox(target, off, 20.0)
    assert not bboxes_overlap(
        cand_bb, (v_right.min_x, v_right.min_y, v_right.max_x, v_right.max_y), pad=1.0
    )


def test_preferred_sides_for_view_neighbors() -> None:
    """Outer unobstructed sides are preferred ahead of sides facing neighboring views."""
    part = bd.Box(40.0, 30.0, 20.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part, ViewType.FRONT, center=(180.0, 100.0), scale=1.0)
    top = sheet.add_view(part, ViewType.TOP, center=(180.0, 175.0), scale=1.0)
    right = sheet.add_view(part, ViewType.RIGHT, center=(110.0, 100.0), scale=1.0)

    prefs_front = preferred_sides_for_view(front, sheet.views)
    assert prefs_front["horizontal"] == ["top", "bottom"]
    assert prefs_front["vertical"] == ["right", "left"]

    prefs_top = preferred_sides_for_view(top, sheet.views)
    assert prefs_top["horizontal"] == ["bottom", "top"]
    assert preferred_sides_for_view(right, sheet.views)["vertical"] == ["left", "right"]


def test_place_stacked_linear_dims_stacking_dedup_scaled_and_label_shift() -> None:
    """Verify stacking tiers, span dedup, scaled nominals, and movable label shifting."""
    part = bd.Box(80.0, 40.0, 20.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    view = sheet.add_view(part, ViewType.TOP, center=(180.0, 130.0), scale=0.5, view_label="TOP")
    initial_bot = view.bottom_annotation_y
    occ = SheetOccupancy(sheet)

    x0 = view.min_x
    x_mid = view.center_x
    x1 = view.max_x
    planned = [
        PlannedLinearDim(
            view=view, orientation="horizontal", p1_sheet=x0, p2_sheet=x0, span_mm=0.0
        ),
        PlannedLinearDim(
            view=view, orientation="horizontal", p1_sheet=x0, p2_sheet=x1, span_mm=x1 - x0
        ),
        PlannedLinearDim(
            view=view, orientation="horizontal", p1_sheet=x0, p2_sheet=x_mid, span_mm=x_mid - x0
        ),
        # Duplicate span should be deduplicated
        PlannedLinearDim(
            view=view,
            orientation="horizontal",
            p1_sheet=x0 + 0.001,
            p2_sheet=x_mid,
            span_mm=x_mid - x0,
        ),
    ]

    placed = place_stacked_linear_dims(planned, occ, sheet.views)
    assert len(placed) == 2
    # Shorter span placed innermost at FIRST_DIM_OFFSET_MM, overall outermost at +DIM_STACK_STEP_MM
    assert placed[0].text == "40"
    assert placed[1].text == "80"
    assert abs(placed[0].offset) == pytest.approx(FIRST_DIM_OFFSET_MM)
    assert abs(placed[1].offset) == pytest.approx(FIRST_DIM_OFFSET_MM + DIM_STACK_STEP_MM)
    # Bottom label shifted clear of outermost bottom dim
    assert view.bottom_annotation_y > initial_bot
    assert view.view_label_pos is not None
    assert view.view_label_pos[1] == pytest.approx(view.bottom_annotation_y + 8.0)


def test_place_stacked_linear_dims_with_sdf_prefers_clear_side() -> None:
    """SDF-guided stacking routes dimensions away from an adjacent obstacle toward clear sheet space."""
    part = bd.Box(60.0, 40.0, 20.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    view = sheet.add_view(part, ViewType.TOP, center=(200.0, 140.0), scale=1.0)
    # Place an obstructing note box right below the view so the top side is clearly preferred
    sheet.add_leader_note(
        target=(200.0, view.max_y + 12.0),
        lines=["KEEP CLEAR"],
        elbow_offset=(12.0, 0.0),
        shelf_length=25.0,
    )

    occ = SheetOccupancy(sheet)
    sdf = compute_sheet_sdf(sheet, gpu=False)
    planned = [
        PlannedLinearDim(
            view=view,
            orientation="horizontal",
            p1_sheet=view.min_x,
            p2_sheet=view.max_x,
            span_mm=view.max_x - view.min_x,
        )
    ]
    placed = place_stacked_linear_dims(planned, occ, sheet.views, sdf=sdf)
    assert len(placed) == 1
    assert placed[0].offset < 0.0
    assert not [i for i in run_sheet_lint(sheet) if i.code == "OVERLAP_ANNOTATION"]
