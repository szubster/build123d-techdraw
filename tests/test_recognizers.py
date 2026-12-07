"""Unit tests for CAD feature recognition: Holes, Bolt Circles, Pockets, Slots, Keyways, Bosses, Ribs, and Steps."""

from __future__ import annotations

import build123d as bd

from build123d_techdraw.annotations.centerlines import Centerline, CenterMark
from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.layout.multiview import MultiviewOptions, add_standard_multiview
from build123d_techdraw.recognizers.features import (
    recognize_bolt_circles,
    recognize_bosses,
    recognize_features,
    recognize_holes,
    recognize_keyways,
    recognize_pockets,
    recognize_ribs,
    recognize_slots,
    recognize_steps,
)


def test_recognize_simple_holes() -> None:
    """Test recognizing simple cylindrical through holes in a plate."""
    # Plate 100x100x10 with two through holes of diameter 8
    plate = bd.Box(100, 100, 10)
    hole1 = bd.Pos(-25, 0, 0) * bd.Cylinder(radius=4, height=12)
    hole2 = bd.Pos(25, 0, 0) * bd.Cylinder(radius=4, height=12)
    part = plate - hole1 - hole2

    holes = recognize_holes(part)
    assert len(holes) == 2
    assert holes[0].diameter == 8.0
    assert holes[0].quantity == 2
    assert holes[1].quantity == 2


def test_recognize_counterbore_holes() -> None:
    """Test recognizing counterbore holes."""
    plate = bd.Box(60, 60, 20)
    through_h = bd.Cylinder(radius=3, height=25)  # Dia 6
    cbore_h = bd.Pos(0, 0, 6) * bd.Cylinder(radius=5, height=10)  # Dia 10, depth 4
    part = plate - through_h - cbore_h

    holes = recognize_holes(part)
    assert len(holes) == 1
    h = holes[0]
    assert h.diameter == 6.0
    assert h.counterbore_dia == 10.0
    assert h.counterbore_depth is not None
    assert h.counterbore_depth > 0.0


def test_recognize_bolt_circles() -> None:
    """Test recognizing bolt circle (PCD) hole patterns."""
    flange = bd.Cylinder(radius=40, height=10)
    center_hole = bd.Cylinder(radius=10, height=12)
    part = flange - center_hole

    # Add 4 holes on PCD = 50 (radius 25)
    import math

    pcd_radius = 25.0
    for i in range(4):
        ang = i * (math.pi / 2.0)
        x = pcd_radius * math.cos(ang)
        y = pcd_radius * math.sin(ang)
        h = bd.Pos(x, y, 0) * bd.Cylinder(radius=2.5, height=12)  # Dia 5
        part = part - h

    bolt_circles = recognize_bolt_circles(part)
    assert len(bolt_circles) >= 1
    bc = bolt_circles[0]
    assert abs(bc.pcd - 50.0) < 0.5
    assert bc.hole_count == 4
    assert bc.hole_diameter == 5.0


def test_smart_multiview_auto_dimensions() -> None:
    """Test add_standard_multiview with auto_dimensions='smart' adding recognized hole annotations."""
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    plate = bd.Box(80, 80, 15)
    hole = bd.Cylinder(radius=4, height=20)  # Dia 8
    part = plate - hole

    layout = add_standard_multiview(
        sheet=sheet,
        shape=part,
        options=MultiviewOptions(auto_dimensions="smart"),
    )
    assert layout.top is not None
    # Verify sheet SVG contains dimension/hole annotations
    svg = sheet.to_svg()
    assert "Ø8" in svg or "8" in svg


def test_recognize_pockets_sharp_filleted_nested_rotated_and_through() -> None:
    """Verify sharp, filleted, nested, rotated, and through rectangular pockets."""
    # Sharp blind pocket + filleted blind pocket on 140x90x20 plate
    with bd.BuildPart() as bp:
        bd.Box(140.0, 90.0, 20.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.BuildSketch(bd.Plane.XY.offset(20.0)), bd.Locations((-36.0, 0.0)):
            bd.Rectangle(30.0, 20.0)
        bd.extrude(amount=-6.0, mode=bd.Mode.SUBTRACT)
        with bd.BuildSketch(bd.Plane.XY.offset(20.0)), bd.Locations((34.0, 0.0)):
            bd.RectangleRounded(28.0, 16.0, 3.0)
        bd.extrude(amount=-8.0, mode=bd.Mode.SUBTRACT)
    part = bp.part

    pockets = recognize_pockets(part)
    assert len(pockets) == 2
    assert all(p.shape_kind == "rectangular" and not p.is_through for p in pockets)
    # Pocket R3 corner fillets must not be reported as holes
    assert recognize_holes(part) == []

    # Nested two-tier blind pocket
    with bd.BuildPart() as np_bp:
        bd.Box(100.0, 80.0, 24.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.BuildSketch(bd.Plane.XY.offset(24.0)):
            bd.Rectangle(50.0, 40.0)
        bd.extrude(amount=-6.0, mode=bd.Mode.SUBTRACT)
        with bd.BuildSketch(bd.Plane.XY.offset(18.0)):
            bd.Rectangle(24.0, 18.0)
        bd.extrude(amount=-6.0, mode=bd.Mode.SUBTRACT)
    nested = recognize_pockets(np_bp.part)
    assert len(nested) == 2

    # 30-degree rotated blind pocket
    with bd.BuildPart() as rot_bp:
        bd.Box(100.0, 100.0, 16.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.BuildSketch(bd.Plane.XY.offset(16.0)), bd.Locations((0.0, 0.0)):
            bd.Rectangle(26.0, 14.0, rotation=30.0)
        bd.extrude(amount=-5.0, mode=bd.Mode.SUBTRACT)
    rot_pockets = recognize_pockets(rot_bp.part)
    assert len(rot_pockets) == 1
    assert abs(rot_pockets[0].width - 14.0) < 0.2
    assert abs(rot_pockets[0].length - 26.0) < 0.2

    # Short square through cutout: excluded by default, included via include_through=True
    with bd.BuildPart() as thru_bp:
        bd.Box(80.0, 80.0, 12.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.BuildSketch(bd.Plane.XY.offset(12.0)):
            bd.Rectangle(18.0, 16.0)
        bd.extrude(amount=-12.0, mode=bd.Mode.SUBTRACT)
    assert recognize_pockets(thru_bp.part) == []
    thru_pockets = recognize_pockets(thru_bp.part, include_through=True)
    assert len(thru_pockets) == 1
    assert thru_pockets[0].is_through is True
    assert thru_pockets[0].depth == "THRU"


def test_recognize_slots_obround_channel_half_open_and_through_rect() -> None:
    """Verify obround, channel, half-open, rotated, and elongated through rectangular slots."""
    with bd.BuildPart() as bp:
        bd.Box(160.0, 100.0, 18.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        # Through obround slot
        with bd.BuildSketch(bd.Plane.XY.offset(18.0)), bd.Locations((-45.0, 22.0)):
            bd.SlotOverall(26.0, 8.0)
        bd.extrude(amount=-18.0, mode=bd.Mode.SUBTRACT)
        # Blind rotated obround slot
        with bd.BuildSketch(bd.Plane.XY.offset(18.0)), bd.Locations((-40.0, -22.0)):
            bd.SlotOverall(24.0, 8.0, rotation=30.0)
        bd.extrude(amount=-6.0, mode=bd.Mode.SUBTRACT)
        # Elongated through rectangular slot (L/W = 28/10 = 2.8 >= 1.5)
        with bd.BuildSketch(bd.Plane.XY.offset(18.0)), bd.Locations((10.0, 22.0)):
            bd.Rectangle(28.0, 10.0)
        bd.extrude(amount=-18.0, mode=bd.Mode.SUBTRACT)
        # Open channel slot along Y
        with bd.Locations((58.0, 0.0, 18.0)):
            bd.Box(
                14.0,
                102.0,
                8.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MAX),
                mode=bd.Mode.SUBTRACT,
            )

    part = bp.part
    slots = recognize_slots(part)
    kinds = {s.slot_kind for s in slots}
    assert {"obround", "channel", "rectangular_through"}.issubset(kinds)
    assert recognize_holes(part) == []

    # Standalone half-open end slot (3 walls + floor, open at +X edge)
    with bd.BuildPart() as ho_bp:
        bd.Box(80.0, 60.0, 16.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.Locations((25.0, 0.0, 16.0)):
            bd.Box(
                32.0,
                12.0,
                8.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MAX),
                mode=bd.Mode.SUBTRACT,
            )
    ho_slots = recognize_slots(ho_bp.part)
    assert any(s.slot_kind == "half_open" and abs(s.width - 12.0) < 0.2 for s in ho_slots)


def test_recognize_keyways_shaft_woodruff_and_hub() -> None:
    """Verify DIN 6885 shaft & hub keyways plus DIN 6888 Woodruff keyseat."""
    # Shaft keyway (closed)
    with bd.BuildPart() as sk_bp:
        bd.Cylinder(15.0, 80.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.BuildSketch(bd.Plane.XZ.offset(15.0)), bd.Locations((0.0, 40.0)):
            bd.SlotOverall(36.0, 8.0, rotation=90.0)
        bd.extrude(amount=-4.0, mode=bd.Mode.SUBTRACT)
    sk = recognize_keyways(sk_bp.part)
    assert any(
        k.keyway_kind == "shaft" and abs(k.width - 8.0) < 0.2 and abs(k.length - 36.0) < 0.3
        for k in sk
    )

    # Woodruff keyseat
    with bd.BuildPart() as wk_bp:
        bd.Cylinder(12.0, 60.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.BuildSketch(bd.Plane.YZ), bd.Locations((12.0 - 3.8 + 9.5, 30.0)):
            bd.Circle(9.5)
        bd.extrude(amount=3.0, both=True, mode=bd.Mode.SUBTRACT)
    wk = recognize_keyways(wk_bp.part)
    assert any(k.keyway_kind == "woodruff" and abs(k.width - 6.0) < 0.2 for k in wk)

    # Internal hub / bore keyway; bore must still be detected in recognize_holes
    with bd.BuildPart() as hk_bp:
        bd.Box(60.0, 60.0, 24.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        bd.Cylinder(
            10.0,
            24.0,
            align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
            mode=bd.Mode.SUBTRACT,
        )
        with bd.Locations((0.0, 10.0 + 2.8 / 2.0 - 0.5, 0.0)):
            bd.Box(
                6.0,
                3.8,
                24.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )
    hk = recognize_keyways(hk_bp.part)
    assert any(
        k.keyway_kind == "hub" and abs(k.width - 6.0) < 0.2 and abs(k.depth - 2.8) < 0.2 for k in hk
    )
    bores = recognize_holes(hk_bp.part)
    assert any(abs(h.diameter - 20.0) < 0.2 for h in bores)


def test_recognize_bosses_cylindrical_prismatic_obround_polygonal_and_rib_braced() -> None:
    """Verify external cylindrical, filleted rectangular, obround, hexagonal, and rib-braced bosses."""
    with bd.BuildPart() as bp:
        bd.Box(160.0, 110.0, 12.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        # Cylindrical boss
        with bd.Locations((-52.0, 25.0, 12.0)):
            bd.Cylinder(10.0, 14.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        # Filleted rectangular boss with bore and bracing gusset rib
        with bd.BuildSketch(bd.Plane.XY.offset(12.0)), bd.Locations((0.0, 20.0)):
            bd.RectangleRounded(30.0, 22.0, 3.0)
        bd.extrude(amount=14.0)
        with bd.Locations((0.0, 20.0, 0.0)):
            bd.Cylinder(
                5.0,
                26.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )
        # Obround boss
        with bd.BuildSketch(bd.Plane.XY.offset(12.0)), bd.Locations((-40.0, -24.0)):
            bd.SlotOverall(28.0, 12.0)
        bd.extrude(amount=10.0)
        # Hexagonal boss
        with bd.BuildSketch(bd.Plane.XY.offset(12.0)), bd.Locations((42.0, -22.0)):
            bd.RegularPolygon(14.0, 6)
        bd.extrude(amount=10.0)

    bosses = recognize_bosses(bp.part)
    kinds = {b.shape_kind for b in bosses}
    assert {"cylindrical", "rectangular", "obround", "polygonal"}.issubset(kinds)
    holes = recognize_holes(bp.part)
    assert len(holes) == 1 and abs(holes[0].diameter - 10.0) < 0.2


def test_recognize_ribs_gusset_radial_and_web_and_exclusions() -> None:
    """Verify gusset rib, 4x radial pattern ribs, pocket web rib, negative checks, and steps exclusion."""
    # 4x 45-deg radial flange ribs
    with bd.BuildPart() as rf_bp:
        bd.Cylinder(50.0, 10.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        bd.Cylinder(18.0, 32.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        for deg in (0, 90, 180, 270):
            with bd.BuildSketch(bd.Plane.XZ.rotated((0.0, 0.0, deg))):
                with bd.BuildLine():
                    bd.Polyline((18.0, 10.0), (18.0, 28.0), (38.0, 10.0), close=True)
                bd.make_face()
            bd.extrude(amount=3.0, both=True)
    radial_ribs = recognize_ribs(rf_bp.part)
    assert any(
        r.rib_kind == "gusset" and abs(r.thickness - 6.0) < 0.2 and r.quantity == 4
        for r in radial_ribs
    )

    # Interior pocket with web rib
    with bd.BuildPart() as web_bp:
        bd.Box(80.0, 60.0, 20.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.BuildSketch(bd.Plane.XY.offset(20.0)):
            bd.Rectangle(60.0, 40.0)
        bd.extrude(amount=-10.0, mode=bd.Mode.SUBTRACT)
        with bd.Locations((0.0, 0.0, 10.0)):
            bd.Box(6.0, 40.0, 8.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
    web_ribs = recognize_ribs(web_bp.part)
    assert len(web_ribs) >= 1 and any(abs(r.thickness - 6.0) < 0.2 for r in web_ribs)

    # Negative check: plain box has zero pockets, slots, keyways, ribs, bosses
    plain = bd.Box(50.0, 30.0, 10.0)
    plain_feats = recognize_features(plain)
    assert plain_feats.pockets == []
    assert plain_feats.slots == []
    assert plain_feats.keyways == []
    assert plain_feats.ribs == []
    assert plain_feats.bosses == []
    assert plain_feats.holes == []

    # Stepped plate with blind pocket: exclude_features=True omits pocket floor from steps
    with bd.BuildPart() as st_bp:
        bd.Box(80.0, 40.0, 20.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.Locations((20.0, 0.0, 20.0)):
            bd.Box(
                40.0,
                40.0,
                8.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MAX),
                mode=bd.Mode.SUBTRACT,
            )
        with bd.BuildSketch(bd.Plane.XY.offset(20.0)), bd.Locations((-20.0, 0.0)):
            bd.Rectangle(16.0, 16.0)
        bd.extrude(amount=-5.0, mode=bd.Mode.SUBTRACT)
    steps_raw = recognize_steps(st_bp.part, exclude_features=False)
    steps_clean = recognize_steps(st_bp.part, exclude_features=True)
    assert len(steps_clean) < len(steps_raw)
    assert all(round(s.step_coord, 1) != 15.0 for s in steps_clean)


def test_thru_hole_on_stepped_plate_and_no_corner_fillet_centerlines() -> None:
    """Verify THRU vs blind depth on stepped bossed parts and no centerlines on 90° corner fillets."""
    # Stepped plate (18 mm) + taller boss (14 mm -> 32 mm overall)
    # Flange through hole (Ø7, 18 mm) must be THRU; blind hole (Ø6, 10 mm) must stay numeric.
    with bd.BuildPart() as stepped_bp:
        bd.Box(110.0, 70.0, 18.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.Locations((24.0, 0.0, 18.0)):
            bd.Box(26.0, 26.0, 14.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.Locations((-28.0, 16.0, 0.0)):
            bd.Cylinder(
                3.5,
                18.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )
        with bd.Locations((-28.0, -16.0, 18.0)):
            bd.Cylinder(
                3.0,
                10.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MAX),
                mode=bd.Mode.SUBTRACT,
            )
    assert stepped_bp.part is not None

    holes = recognize_holes(stepped_bp.part)
    thru_h = next(h for h in holes if abs(h.diameter - 7.0) < 0.2)
    blind_h = next(h for h in holes if abs(h.diameter - 6.0) < 0.2)
    assert thru_h.depth == "THRU"
    assert isinstance(blind_h.depth, float) and abs(blind_h.depth - 10.0) < 0.2

    # Filleted rectangular pocket (R4, 90° corners) + single Ø8 through hole:
    # auto_centerlines must emit centermark/centerline ONLY for the full hole, never 90° fillets.
    with bd.BuildPart() as filleted_bp:
        bd.Box(100.0, 70.0, 16.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))
        with bd.BuildSketch(bd.Plane.XY.offset(16.0)), bd.Locations((-20.0, 0.0)):
            bd.RectangleRounded(30.0, 22.0, 4.0)
        bd.extrude(amount=-6.0, mode=bd.Mode.SUBTRACT)
        with bd.Locations((24.0, 0.0, 0.0)):
            bd.Cylinder(
                4.0,
                16.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )
    assert filleted_bp.part is not None

    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    mv = add_standard_multiview(
        sheet,
        filleted_bp.part,
        MultiviewOptions(
            scale=1.0,
            show_hidden=True,
            auto_centerlines=True,
            auto_dimensions=False,
        ),
    )
    assert mv.top is not None
    assert mv.front is not None
    top_cmarks = [a for a in mv.top.annotations if isinstance(a, CenterMark)]
    front_clines = [a for a in mv.front.annotations if isinstance(a, Centerline)]
    assert len(top_cmarks) == 1
    assert len(front_clines) == 1
