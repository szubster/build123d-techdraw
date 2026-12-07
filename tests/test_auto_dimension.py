"""Tests for smart collision-avoiding auto-dimension placement and canonical view de-duplication."""

from __future__ import annotations

import build123d as bd

from build123d_techdraw import (
    BuildDrawing,
    DrawingSheet,
    FrontView,
    MultiviewOptions,
    SheetSize,
    StandardMultiview,
    ViewType,
    add_standard_multiview,
)
from build123d_techdraw.annotations.callouts import HoleCallout, LeaderNote
from build123d_techdraw.annotations.centerlines import Centerline
from build123d_techdraw.annotations.dimensions import DimensionType, LinearDimension
from build123d_techdraw.layout.auto_dimension import auto_dimension_sheet
from build123d_techdraw.layout.linter import run_sheet_lint
from build123d_techdraw.recognizers.features import (
    recognize_bosses,
    recognize_holes,
    recognize_steps,
)


def _make_stepped_part_with_holes() -> bd.Solid:
    """Create a stepped bracket with two distinct Z-axis holes and a cylindrical boss."""
    base = bd.Box(80.0, 50.0, 12.0)
    step = bd.Pos(-20.0, 0.0, 10.0) * bd.Box(40.0, 50.0, 8.0)
    part = base + step
    # Two distinct holes along Z
    h1 = bd.Pos(-25.0, 10.0, 0.0) * bd.Cylinder(radius=3.0, height=30.0)  # Ø6
    h2 = bd.Pos(20.0, -10.0, 0.0) * bd.Cylinder(radius=5.0, height=30.0)  # Ø10
    part = part - h1 - h2
    return part  # type: ignore[return-value]


def test_recognizers_distinguish_holes_bosses_and_steps() -> None:
    """Verify recognize_holes excludes external bosses and recognize_bosses/steps work."""
    plate = bd.Box(80.0, 60.0, 10.0)
    boss = bd.Pos(15.0, 0.0, 10.0) * bd.Cylinder(radius=8.0, height=10.0)
    hole = bd.Pos(-20.0, 0.0, 0.0) * bd.Cylinder(radius=4.0, height=30.0)
    step = bd.Pos(-20.0, 0.0, 7.5) * bd.Box(40.0, 60.0, 5.0)
    part = plate + boss + step - hole

    holes = recognize_holes(part)
    assert len(holes) == 1
    assert holes[0].diameter == 8.0

    bosses = recognize_bosses(part)
    assert len(bosses) == 1
    assert bosses[0].diameter == 16.0

    steps = recognize_steps(part)
    assert any(s.axis == "X" for s in steps)
    assert any(s.axis == "Z" for s in steps)


def test_iso_stacking_10mm_7mm_and_inner_to_outer() -> None:
    """Verify parallel dimensions stack at 10 mm first offset + 7 mm step, shortest innermost."""
    part = _make_stepped_part_with_holes()
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    layout = add_standard_multiview(
        sheet=sheet,
        shape=part,
        options=MultiviewOptions(
            scale=1.0,
            show_labels=False,
            auto_dimensions=True,
        ),
    )

    assert layout.front is not None
    front_h_dims = [
        a
        for a in layout.front.annotations
        if isinstance(a, LinearDimension) and a.dim_type == DimensionType.HORIZONTAL
    ]
    assert len(front_h_dims) >= 2  # step X (40) + overall X (80)

    offsets = sorted(abs(d.offset) for d in front_h_dims)
    assert offsets[0] == 10.0
    for i in range(1, len(offsets)):
        assert abs((offsets[i] - offsets[i - 1]) - 7.0) < 1e-6

    # Shortest span must be closest (10 mm), longest span outermost
    by_offset = sorted(front_h_dims, key=lambda d: abs(d.offset))
    spans = [abs(d.end[0] - d.start[0]) for d in by_offset]
    assert spans == sorted(spans)

    # With view labels enabled on a view with clear space below, bottom dims keep ISO
    # 10 mm + 7 mm stacking and shift bottom_annotation_y so FRONT sits below the stack.
    # Third-angle puts the Top view above the Front view, so Front dims go below it.
    sheet_lbl = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    layout_lbl = add_standard_multiview(
        sheet=sheet_lbl,
        shape=part,
        options=MultiviewOptions(
            layout="third_angle",
            scale=1.0,
            show_labels=True,
            auto_dimensions=True,
        ),
    )
    assert layout_lbl.front is not None
    lbl_offsets = sorted(
        abs(a.offset)
        for a in layout_lbl.front.annotations
        if isinstance(a, LinearDimension) and a.dim_type == DimensionType.HORIZONTAL
    )
    assert lbl_offsets[0] == 10.0
    for i in range(1, len(lbl_offsets)):
        assert abs((lbl_offsets[i] - lbl_offsets[i - 1]) - 7.0) < 1e-6
    assert layout_lbl.front.bottom_annotation_y >= layout_lbl.front.max_y + lbl_offsets[-1] + 2.0
    assert run_sheet_lint(sheet_lbl) == []


def test_canonical_view_deduplication_and_zero_lint_overlaps() -> None:
    """Verify no duplicate overall/hole dimensions across views and zero lint collisions."""
    part = _make_stepped_part_with_holes()
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    layout = add_standard_multiview(
        sheet=sheet,
        shape=part,
        options=MultiviewOptions(
            scale=1.0,
            auto_dimensions=True,
        ),
    )

    # Hole callouts should appear ONLY on Top view (circular view for Z-axis holes)
    assert layout.top is not None
    assert layout.front is not None
    assert layout.right is not None
    top_callouts = [a for a in layout.top.annotations if isinstance(a, HoleCallout)]
    front_callouts = [a for a in layout.front.annotations if isinstance(a, HoleCallout)]
    right_callouts = [a for a in layout.right.annotations if isinstance(a, HoleCallout)]
    assert len(top_callouts) == 2
    assert len(front_callouts) == 0
    assert len(right_callouts) == 0

    # Overall X (80mm) should appear only once (on Front), not repeated on Top
    all_dims = [a for a in sheet.annotations if isinstance(a, LinearDimension)]
    overall_80 = [d for d in all_dims if abs(abs(d.end[0] - d.start[0]) - 80.0) < 0.1]
    assert len(overall_80) == 1

    # Linter must find zero annotation overlaps, zero margin/title-block collisions
    issues = run_sheet_lint(sheet)
    bad = [
        i
        for i in issues
        if i.code in ("OVERLAP_ANNOTATION", "COLLISION_TITLE_BLOCK", "COLLISION_MARGIN")
    ]
    assert bad == [], f"Unexpected lint issues: {bad}"


def test_builder_mode_and_single_view_parity() -> None:
    """Verify StandardMultiview (Builder Mode) and SheetView.auto_dimension() work identically."""
    part = _make_stepped_part_with_holes()

    with BuildDrawing(sheet_size=SheetSize.A3_LANDSCAPE) as s:
        mv = StandardMultiview(part, options=MultiviewOptions(scale=1.0, auto_dimensions=True))

    assert mv.front is not None
    assert len(s.annotations) >= 6
    issues = s.lint()
    assert not [i for i in issues if i.code == "OVERLAP_ANNOTATION"]

    # Single-view auto_dimension() in Builder Mode
    with BuildDrawing(sheet_size=SheetSize.A4_LANDSCAPE) as s2:
        v = FrontView(part, center=(120.0, 100.0), scale=1.0)
        dims = v.auto_dimension()

    assert len(dims) >= 2
    assert not [i for i in s2.lint() if i.code == "OVERLAP_ANNOTATION"]


def _make_multi_feature_housing() -> bd.Compound | bd.Solid:
    """Create a multi-feature housing (pocket, obround slot, channel, boss+keyway, rib, holes)."""
    with bd.BuildPart() as bp:
        bd.Box(140.0, 90.0, 18.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.Locations((14.0, -4.0, 18.0)):
            bd.Box(34.0, 34.0, 14.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.BuildSketch(bd.Plane.XZ.offset(4.0)):
            with bd.BuildLine():
                bd.Polyline((-3.0, 18.0), (-3.0, 30.0), (-19.0, 18.0), close=True)
            bd.make_face()
        bd.extrude(amount=3.0, both=True)
        with bd.BuildSketch(bd.Plane.XY.offset(18.0)), bd.Locations((-42.0, -14.0)):
            bd.RectangleRounded(34.0, 24.0, 4.0)
        bd.extrude(amount=-8.0, mode=bd.Mode.SUBTRACT)
        with bd.BuildSketch(bd.Plane.XY.offset(18.0)), bd.Locations((-42.0, 22.0)):
            bd.SlotOverall(28.0, 10.0)
        bd.extrude(amount=-18.0, mode=bd.Mode.SUBTRACT)
        with bd.Locations((54.0, 0.0, 18.0)):
            bd.Box(
                12.0,
                92.0,
                6.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MAX),
                mode=bd.Mode.SUBTRACT,
            )
        with bd.Locations((14.0, -4.0, 0.0)):
            bd.Cylinder(
                8.0,
                32.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )
        with bd.Locations((14.0, -4.0 + 8.0 + 2.3 / 2.0 - 0.5, 0.0)):
            bd.Box(
                5.0,
                2.3 + 1.0,
                32.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )
        with bd.Locations((14.0, 30.0, 0.0), (-10.0, 30.0, 0.0)):
            bd.Cylinder(
                3.5,
                18.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )
    assert bp.part is not None
    return bp.part


def test_auto_dimension_non_cylindrical_builder_algebraic_and_sdf_parity() -> None:
    """Verify non-cylindrical feature auto-dimensioning parity across Builder, Algebraic, and SDF."""
    part = _make_multi_feature_housing()

    # 1. Builder Mode
    with BuildDrawing(sheet_size=SheetSize.A3_LANDSCAPE) as s_builder:
        mv_b = StandardMultiview(
            part,
            options=MultiviewOptions(
                scale=0.8,
                spacing=30.0,
                show_hidden=True,
                auto_dimensions=True,
                infer_threads=False,
            ),
        )
    assert mv_b.top is not None
    b_notes = [a for a in s_builder.annotations if isinstance(a, LeaderNote)]
    b_dims = [a for a in s_builder.annotations if isinstance(a, LinearDimension)]
    b_centerlines = [a for a in s_builder.annotations if isinstance(a, Centerline)]
    b_holes = [a for a in s_builder.annotations if isinstance(a, HoleCallout)]
    assert any(d.text == "140" for d in b_dims)
    assert not any(d.text == "112" for d in b_dims)
    assert len(b_centerlines) >= 1
    assert any("KEYWAY" in n.text for n in b_notes)
    assert any("SLOT" in n.text for n in b_notes)
    assert any("RIB" in n.text for n in b_notes)
    assert len(b_holes) >= 2

    # 2. Algebraic Mode + SDF
    s_alg = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    mv_a = add_standard_multiview(
        s_alg,
        part,
        MultiviewOptions(
            scale=0.8,
            spacing=30.0,
            show_hidden=True,
            auto_dimensions=False,
            auto_centerlines=True,
        ),
    )
    created = mv_a.auto_dimension(infer_threads=False, use_sdf=True, gpu=False)
    assert len(created) > 0
    a_notes = [a for a in s_alg.annotations if isinstance(a, LeaderNote)]
    assert any("KEYWAY" in n.text for n in a_notes)
    assert any("SLOT" in n.text for n in a_notes)
    assert any("RIB" in n.text for n in a_notes)
    issues = run_sheet_lint(s_alg)
    assert not [
        i
        for i in issues
        if i.code in ("OVERLAP_ANNOTATION", "COLLISION_TITLE_BLOCK", "COLLISION_MARGIN")
    ]

    # 3. Single-view SheetView.auto_dimension(..., use_sdf=True)
    with bd.BuildPart() as sv_bp:
        bd.Box(110.0, 70.0, 16.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.BuildSketch(bd.Plane.XY.offset(16.0)), bd.Locations((-24.0, -8.0)):
            bd.RectangleRounded(32.0, 22.0, 3.0)
        bd.extrude(amount=-6.0, mode=bd.Mode.SUBTRACT)
        with bd.BuildSketch(bd.Plane.XY.offset(16.0)), bd.Locations((24.0, 14.0)):
            bd.SlotOverall(26.0, 8.0)
        bd.extrude(amount=-16.0, mode=bd.Mode.SUBTRACT)
    assert sv_bp.part is not None
    s_single = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    top_v = s_single.add_view(sv_bp.part, view_type=ViewType.TOP, center=(200.0, 145.0), scale=1.0)
    anns_single = top_v.auto_dimension(infer_threads=False, use_sdf=True, gpu=False)
    assert len(anns_single) >= 5
    assert any(isinstance(a, Centerline) for a in anns_single)
    assert not [i for i in run_sheet_lint(s_single) if i.code == "OVERLAP_ANNOTATION"]

    # 4. auto_dimension_sheet parity on Builder sheet
    with BuildDrawing(sheet_size=SheetSize.A3_LANDSCAPE) as s_sheet:
        StandardMultiview(
            part,
            options=MultiviewOptions(
                scale=0.8,
                spacing=30.0,
                show_hidden=True,
                auto_dimensions=False,
            ),
        )
    anns_sheet = auto_dimension_sheet(s_sheet, part, use_sdf=True, gpu=False)
    assert len(anns_sheet) >= 10
    assert run_sheet_lint(s_sheet) == []


def test_view_label_shifts_below_dims_respects_bom_and_no_redundant_boss_height() -> None:
    """Verify scaled values, non-redundant boss height, and BOM-aware bottom label behavior."""
    # Stepped base + boss already constrained by overall + base height (no redundant boss dim)
    with bd.BuildPart() as bp:
        bd.Box(100.0, 60.0, 12.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.Locations((15.0, 0.0, 12.0)):
            bd.Box(26.0, 26.0, 14.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.Locations((-28.0, -16.0, 0.0), (-28.0, 16.0, 0.0)):
            bd.Cylinder(
                3.0,
                12.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )
    assert bp.part is not None

    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    mv = add_standard_multiview(
        sheet,
        bp.part,
        MultiviewOptions(
            scale=0.5,
            spacing=28.0,
            show_labels=True,
            auto_dimensions=True,
        ),
    )
    assert mv.front is not None
    dims = [a for a in sheet.annotations if isinstance(a, LinearDimension)]
    front_v_dims = [
        a
        for a in mv.front.annotations
        if isinstance(a, LinearDimension) and a.dim_type == DimensionType.VERTICAL
    ]
    # Scaled 0.5 view still outputs model dimensions (100, 60, 26), never paper-scaled (50)
    assert any(d.text == "100" for d in dims)
    assert not any(d.text == "50" for d in dims)
    # Redundant boss-only Z height (14) omitted on Front view because 26 overall and 12 base constrain it
    assert any(d.text == "12" for d in front_v_dims)
    assert any(d.text == "26" for d in front_v_dims)
    assert not any(d.text == "14" for d in front_v_dims)
    # Unobstructed bottom view label shifts below outermost bottom dim on TOP view
    assert mv.top is not None
    assert mv.top.bottom_annotation_y > mv.top.max_y + 6.0

    # When a BOM table sits directly under a right-side view, label must stay fixed above BOM
    bom_sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    bom_sheet.add_bom_item(1, 1, "PART-01", "Plate", "6061-T6")
    bom_sheet.add_bom_item(2, 2, "PART-02", "Pin", "304 SS")
    top_right_view = bom_sheet.add_view(
        bp.part, view_type=ViewType.TOP, center=(310.0, 180.0), scale=0.8
    )
    initial_bottom_y = top_right_view.bottom_annotation_y
    top_right_view.auto_dimension(use_sdf=True, gpu=False)
    assert top_right_view.bottom_annotation_y == initial_bottom_y
    assert not [
        i
        for i in run_sheet_lint(bom_sheet)
        if i.code in ("OVERLAP_ANNOTATION", "COLLISION_TITLE_BLOCK")
    ]
