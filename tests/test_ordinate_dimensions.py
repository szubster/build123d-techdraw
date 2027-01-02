"""Tests for OrdinateDimensionSet functionality."""

import build123d as bd
import pytest

from build123d_techdraw import (
    Anchor,
    BuildDrawing,
    DrawingSheet,
    FrontView,
    OrdinateDimensionGroup,
    OrdinateDimensionSet,
    SheetSize,
    ViewType,
    run_sheet_lint,
)


def test_ordinate_dimension_set_x_direction() -> None:
    """Verify OrdinateDimensionSet along X axis renders datum 0 and coordinates with baseline offset."""
    plate = bd.Box(150.0, 80.0, 10.0)

    with (
        BuildDrawing(sheet_size="A3") as sheet,
        FrontView(plate, center=(120.0, 100.0), scale=1.0) as fv,
    ):
        ords = OrdinateDimensionSet(
            datum_origin=(0.0, 0.0),
            direction="X",
            coordinates=[0.0, 15.0, 30.0, 57.5, 85.0, 127.0],
            baseline_offset=-16.0,
            jog=False,
        )

    assert len(fv.annotations) == 1
    assert ords in fv.annotations
    assert ords.direction == "X"

    svg = sheet.to_svg()
    assert "ordinate-dim-set" in svg
    assert "ordinate-dim" in svg
    assert ">0</text>" in svg
    assert ">15</text>" in svg or ">15.00</text>" in svg
    assert ">30</text>" in svg or ">30.00</text>" in svg
    assert ">57.5" in svg
    assert ">85" in svg
    assert ">127" in svg


def test_ordinate_dimension_set_auto_jog() -> None:
    """Verify witness lines auto-jog when coordinates are tightly spaced (<5mm)."""
    plate = bd.Box(60.0, 60.0, 10.0)

    with BuildDrawing(sheet_size="A3"), FrontView(plate, center=(100.0, 100.0), scale=1.0):
        ords = OrdinateDimensionSet(
            datum_origin=(0.0, 0.0),
            direction="X",
            coordinates=[0.0, 2.0, 4.5, 20.0],
            baseline_offset=-15.0,
            jog=True,
        )

    svg = ords.to_svg()
    # Closely spaced ordinates should have 4-point polyline witness lines (jogs)
    lines_and_polys = svg.count("<polyline points=")
    assert lines_and_polys == 4
    # The jog coordinates differ in X between feature and baseline
    assert "ordinate-dim" in svg


def test_ordinate_dimension_set_y_direction() -> None:
    """Verify OrdinateDimensionSet along Y axis."""
    plate = bd.Box(80.0, 120.0, 10.0)

    with BuildDrawing(sheet_size="A3"), FrontView(plate, center=(120.0, 100.0), scale=1.0):
        ords = OrdinateDimensionSet(
            datum_origin=(0.0, 0.0),
            direction="Y",
            coordinates=[0.0, 25.0, 50.0, 100.0],
            baseline_offset=20.0,
            jog=True,
        )

    svg = ords.to_svg()
    assert ords.direction == "Y"
    assert ">0</text>" in svg
    assert ">25</text>" in svg or ">25.00</text>" in svg
    assert ">50</text>" in svg or ">50.00</text>" in svg
    assert ">100</text>" in svg or ">100.00</text>" in svg


def test_ordinate_dimension_set_topological_datum() -> None:
    """A vertex datum (resolved to an ``Anchor``) renders offsets from its sheet position."""
    plate = bd.Box(150.0, 80.0, 10.0)
    datum_vertex = plate.vertices().sort_by(bd.Axis.X)[0]

    with (
        BuildDrawing(sheet_size="A3"),
        FrontView(plate, center=(120.0, 100.0), scale=1.0),
    ):
        ords = OrdinateDimensionSet(
            anchor=datum_vertex, direction="X", coordinates=[0.0, 50.0], jog=False
        )

    # Left edge of a 150 mm plate centred at x=120 on the sheet.
    assert ords.datum_sheet[0] == pytest.approx(45.0)
    svg = ords.to_svg()
    assert 'x="45.00"' in svg
    assert 'x="95.00"' in svg


def test_ordinate_dimension_set_rebind_scale_negative_and_stale_datum() -> None:
    """Verify OrdinateDimensionSet re-binds on update_shape, scales, and flags stale datums."""
    plate_v1 = bd.Box(100.0, 60.0, 10.0) - bd.Pos(-20.0, 0.0, 0.0) * bd.Cylinder(5.0, 14.0)
    plate_v2 = bd.Box(100.0, 60.0, 10.0) - bd.Pos(-10.0, 0.0, 0.0) * bd.Cylinder(5.0, 14.0)
    plate_no_hole = bd.Box(100.0, 60.0, 10.0)

    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(plate_v1, ViewType.FRONT, center=(160.0, 140.0), scale=0.5)
    ords = OrdinateDimensionSet(
        anchor=Anchor.hole(diameter=10.0),
        direction="X",
        coordinates=[-10.0, 0.0, 30.0],
        baseline_offset=-14.0,
        jog=False,
        view=front,
    )

    assert not ords.anchor_stale
    # Hole at X=-20 at scale 0.5 around center 160 -> datum_sheet X = 150.0
    assert ords.datum_sheet[0] == pytest.approx(150.0, abs=0.05)
    svg_v1 = ords.to_svg()
    assert ">-10</text>" in svg_v1
    assert ">0</text>" in svg_v1
    assert ">30</text>" in svg_v1
    # Coordinates at scale=0.5: 150 + (-10)*0.5 = 145.0, 150.0, 165.0
    assert 'x="145.00"' in svg_v1
    assert 'x="165.00"' in svg_v1

    # Hole shifts to X=-10 -> rebind updates datum_sheet to 155.0
    front.update_shape(plate_v2)
    assert not ords.anchor_stale
    assert ords.datum_sheet[0] == pytest.approx(155.0, abs=0.05)
    assert 'x="170.00"' in ords.to_svg()

    # Hole deleted -> anchor_stale + stale_reason + STALE_ANCHOR lint + tracks view.locate()
    front.update_shape(plate_no_hole)
    assert ords.anchor_stale
    assert ords.stale_reason
    stale_issues = [
        i for i in run_sheet_lint(sheet) if i.code == "STALE_ANCHOR" and i.element is ords
    ]
    assert len(stale_issues) == 1

    front.locate((200.0, 140.0))
    assert ords.datum_sheet[0] == pytest.approx(195.0, abs=0.05)

    # Restoring the hole clears anchor_stale cleanly
    front.update_shape(plate_v1)
    assert not ords.anchor_stale
    assert ords.stale_reason is None
    assert ords.datum_sheet[0] == pytest.approx(190.0, abs=0.05)


def test_ordinate_dimension_group_stale_datum_propagates_and_recovers() -> None:
    """Stale topological datum on OrdinateDimensionGroup flags sibling ordinates and recovers."""
    plate_with_hole = bd.Box(100.0, 60.0, 10.0) - bd.Pos(-20.0, 0.0, 0.0) * bd.Cylinder(5.0, 14.0)
    plate_no_hole = bd.Box(100.0, 60.0, 10.0)

    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(plate_with_hole, ViewType.FRONT, center=(160.0, 140.0), scale=1.0)
    grp = OrdinateDimensionGroup(
        datum_target=Anchor.hole(diameter=10.0),
        direction="horizontal",
        view=front,
    )
    dim_right = grp.add_ordinate(Anchor.max("X"))
    assert not dim_right.anchor_stale
    assert abs(dim_right.point[0] - dim_right.datum_coord) == pytest.approx(70.0, abs=0.1)

    front.update_shape(plate_no_hole)
    assert all(o.anchor_stale for o in grp.ordinates)
    assert dim_right.stale_reason is not None
    stale_elements = {i.element for i in run_sheet_lint(sheet) if i.code == "STALE_ANCHOR"}
    assert dim_right in stale_elements

    front.locate((190.0, 140.0))
    assert grp.datum_point[0] == pytest.approx(170.0, abs=0.1)

    front.update_shape(plate_with_hole)
    assert all(not o.anchor_stale for o in grp.ordinates)
    assert all(o.stale_reason is None for o in grp.ordinates)
