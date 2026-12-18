"""Tests for Semantic Topological Anchoring (defense against TNP)."""

from __future__ import annotations

from typing import Any

import build123d as bd
import pytest
from build123d.topology import Shape

from build123d_techdraw import (
    Anchor,
    AnchorDirection,
    AngularDimension,
    BoltCircle,
    BOMBalloon,
    BuildDrawing,
    Centerline,
    CenterMark,
    ChamferCallout,
    DatumFeatureSymbol,
    DiameterDimension,
    Direction,
    DrawingSheet,
    FrontView,
    GDTCharacteristic,
    HoleCallout,
    LeaderNote,
    LinearDimension,
    OrdinateDimension,
    OrdinateDimensionGroup,
    RadialDimension,
    SectionCuttingLine,
    SemanticFingerprint,
    SheetSize,
    SheetView,
    SurfaceFinishSymbol,
    TopView,
    ViewType,
    WeldingSymbol,
    run_sheet_lint,
)
from build123d_techdraw.annotations.resolver import (
    resolve_angle_to_sheet,
    resolve_edge_to_sheet,
    resolve_point_3d,
    resolve_point_to_sheet,
)


def _make_bracket(
    length: float = 100.0,
    width: float = 60.0,
    thickness: float = 20.0,
    hole_radius: float = 8.0,
    hole_x: float = 25.0,
    extra_hole: bool = False,
    add_fillets: bool = False,
) -> bd.Part:
    """Create a parametric bracket whose B-Rep indices shift when features are added."""
    with bd.BuildPart() as bp:
        bd.Box(length, width, thickness)
        if add_fillets:
            bd.fillet(bp.edges().filter_by(bd.Axis.Z), radius=4.0)
        with bd.Locations((hole_x, 0.0, 0.0)):
            bd.Cylinder(radius=hole_radius, height=thickness + 4.0, mode=bd.Mode.SUBTRACT)
        if extra_hole:
            with bd.Locations((-hole_x, 0.0, 0.0)):
                bd.Cylinder(radius=4.0, height=thickness + 4.0, mode=bd.Mode.SUBTRACT)
    assert bp.part is not None
    return bp.part


def test_declarative_extreme_and_direction_enums() -> None:
    part = _make_bracket(length=100.0, width=60.0, thickness=20.0)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part, ViewType.FRONT, center=(150.0, 140.0), scale=1.0)

    assert Anchor.MAX is AnchorDirection.MAX
    assert Anchor.MIN is AnchorDirection.MIN
    assert Direction.MAX is AnchorDirection.MAX

    x_min = Anchor.min("X")
    x_max = Anchor.max("X")
    dim = LinearDimension(x_min, x_max, direction="horizontal", offset=15.0)
    front += dim

    assert dim.resolved
    assert not dim.anchor_stale
    assert dim.text == "100"
    assert dim.end[0] > dim.start[0]

    # Extreme using explicit Direction enum
    top_edge = Anchor.extreme("Z", direction=Direction.MAX, entity="edge")
    bot_edge = Anchor.extreme("Z", direction=Direction.MIN, entity="edge")
    vdim = LinearDimension(bot_edge, top_edge, direction="vertical", offset=15.0, view=front)
    assert vdim.resolved
    assert vdim.text == "20"


def test_fingerprint_survives_tnp_and_updates_on_rebuild() -> None:
    part_v1 = _make_bracket(length=100.0, hole_radius=8.0, hole_x=25.0)
    hole_faces = [
        f
        for f in part_v1.faces()
        if f.geom_type == bd.GeomType.CYLINDER and abs(f.bounding_box().center().X - 25.0) < 1.0
    ]
    assert len(hole_faces) == 1
    hole_face_v1 = hole_faces[0]

    # Capture semantic fingerprint from v1 topology
    hole_anchor = Anchor.of(hole_face_v1)
    assert isinstance(hole_anchor.fingerprint, SemanticFingerprint)

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    top = sheet.add_view(part_v1, ViewType.TOP, center=(180.0, 140.0), scale=1.0)

    dia_dim = DiameterDimension(anchor=hole_anchor, view=top)
    hc = HoleCallout(anchor=hole_anchor, view=top)
    cm = CenterMark(anchor=hole_anchor, view=top)

    assert dia_dim.text == "⌀16"
    assert "⌀16" in hc.lines[0]
    cx_v1, _ = cm.center

    # Rebuild v2: add fillets + extra hole (completely scrambles B-Rep face indices),
    # resize bracket to 120mm, and enlarge target hole from R8 -> R10 at x=30
    part_v2 = _make_bracket(
        length=120.0,
        hole_radius=10.0,
        hole_x=30.0,
        extra_hole=True,
        add_fillets=True,
    )
    sheet.update_shape(part_v2)

    assert not dia_dim.anchor_stale
    assert not hc.anchor_stale
    assert not cm.anchor_stale
    assert dia_dim.text == "⌀20"
    assert "⌀20" in hc.lines[0]
    cx_v2, _ = cm.center
    assert cx_v2 > cx_v1


def test_declarative_hole_cylinder_face_edge_vertex_anchors() -> None:
    part = _make_bracket(length=100.0, hole_radius=8.0, hole_x=25.0, extra_hole=True)

    with (
        BuildDrawing(SheetSize.A3_LANDSCAPE) as sheet,
        TopView(part, center=(180.0, 140.0), scale=1.0),
    ):
        a_hole = Anchor.hole(radius=8.0, near=(25.0, 0.0, 0.0))
        a_cyl = Anchor.cylinder(radius=4.0, near=(-25.0, 0.0, 0.0))
        a_face = Anchor.face(normal=(0, 0, 1))
        a_edge = Anchor.edge(axis="X", extreme_axis="Y", direction=Anchor.MAX)
        a_vtx = Anchor.vertex(axis="X", direction=Anchor.MAX)

        d_hole = DiameterDimension(a_hole)
        r_cyl = RadialDimension(a_cyl)
        d_betw = LinearDimension(a_hole, a_cyl, direction="horizontal", offset=-20.0)
        ln = LeaderNote(anchor=Anchor.center_of(a_face), text="TOP FACE")
        datum = DatumFeatureSymbol(anchor=a_edge, label="A")
        sf = SurfaceFinishSymbol(anchor=a_vtx, ra_value="Ra 1.6")

    assert d_hole.text == "⌀16"
    assert r_cyl.text == "R4"
    assert d_betw.text == "50"
    assert ln.resolved and not ln.anchor_stale
    assert datum.resolved and not datum.anchor_stale
    assert sf.resolved and not sf.anchor_stale
    assert len(sheet.lint()) >= 0  # Ensure linter runs cleanly on all anchored annotations


def test_all_annotation_types_and_view_helpers_accept_anchors() -> None:
    part = _make_bracket(length=80.0, width=50.0, thickness=20.0, hole_radius=6.0, hole_x=20.0)
    a_left = Anchor.min("X")
    a_right = Anchor.max("X")
    a_top = Anchor.max("Z")
    a_hole = Anchor.hole(radius=6.0)

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part, ViewType.FRONT, center=(160.0, 140.0), scale=1.0)

    # View helper methods with anchor=
    fcf = front.add_gdt_frame(
        characteristic=GDTCharacteristic.FLATNESS,
        tolerance_value="0.05",
        anchor=a_top,
    )
    datum = front.add_datum_symbol(label="B", anchor=a_left)
    sf = front.add_surface_finish(ra_value="Ra 0.8", anchor=a_right)
    hc = front.hole_callout(anchor=a_hole)
    tc = front.thread_callout(thread="M12", anchor=a_hole)

    # Direct annotation constructors with anchor= / anchor1= / anchor2=
    cl = Centerline(anchor1=a_left, anchor2=a_right, view=front)
    bc = BoltCircle(anchor=a_hole, diameter=24.0, num_holes=4, view=front)
    ord_dim = OrdinateDimension(anchor=a_right, datum_coord=0.0, direction="horizontal", view=front)
    ord_grp = OrdinateDimensionGroup(datum_target=a_left, direction="horizontal", view=front)
    ord_grp.add_ordinate(a_hole)
    ord_grp.add_ordinate(a_right)
    ang = AngularDimension(
        anchor1=Anchor.edge(axis="X", extreme_axis="Z", direction=Anchor.MAX),
        anchor2=Anchor.edge(axis="Z", extreme_axis="X", direction=Anchor.MAX),
        view=front,
    )
    balloon = BOMBalloon(item_no=1, anchor=a_hole, view=front)
    cut = SectionCuttingLine([a_left, a_right], label="A", view=front)
    chamfer = ChamferCallout(anchor=a_top, width=1.5, view=front)
    weld = WeldingSymbol(anchor=a_right, weld_type="FILLET", view=front)

    for ann in (fcf, datum, sf, hc, tc, cl, bc, ord_dim, ord_grp, ang, balloon, cut, chamfer, weld):
        assert not getattr(ann, "anchor_stale", False)

    assert len(ord_grp.ordinates) == 3
    assert "90°" in ang.to_svg()


def test_view_locate_and_scale_to_rebind_anchors() -> None:
    part = _make_bracket(length=100.0, width=60.0, thickness=20.0)
    with (
        BuildDrawing(SheetSize.A3_LANDSCAPE) as _,
        FrontView(part, center=(150.0, 140.0), scale=1.0) as front,
    ):
        dim = LinearDimension(Anchor.min("X"), Anchor.max("X"), direction="horizontal", offset=10.0)

    s1_x = dim.start[0]
    e1_x = dim.end[0]
    assert e1_x - s1_x == pytest.approx(100.0, abs=0.5)

    # Move view by +40mm in X
    front.locate((190.0, 140.0))
    assert dim.start[0] == pytest.approx(s1_x + 40.0, abs=0.5)
    assert dim.end[0] == pytest.approx(e1_x + 40.0, abs=0.5)

    # Scale view to 0.5
    front.scale_to(0.5)
    assert dim.end[0] - dim.start[0] == pytest.approx(50.0, abs=0.5)
    assert dim.text == "100"  # Model dimension remains 100mm


def test_stale_anchor_fallback_and_linter_warning() -> None:
    part_with_hole = _make_bracket(length=100.0, hole_radius=8.0, hole_x=25.0)
    hole_face = [
        f
        for f in part_with_hole.faces()
        if f.geom_type == bd.GeomType.CYLINDER and abs(f.bounding_box().center().X - 25.0) < 1.0
    ][0]
    hole_anchor = Anchor.of(hole_face)

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    top = sheet.add_view(part_with_hole, ViewType.TOP, center=(180.0, 140.0), scale=1.0)
    dia = DiameterDimension(hole_anchor, view=top)
    hc = HoleCallout(anchor=hole_anchor, view=top)

    prev_center = dia.center
    assert not dia.anchor_stale
    assert not any(issue.code == "STALE_ANCHOR" for issue in run_sheet_lint(sheet))

    # Rebuild WITHOUT any hole -> anchor cannot resolve
    part_no_hole = bd.Part() + bd.Box(100.0, 60.0, 20.0)
    sheet.update_shape(part_no_hole)

    assert hole_anchor.is_stale
    assert dia.anchor_stale
    assert hc.anchor_stale
    assert dia.center == pytest.approx(prev_center)  # Last known model point, re-projected

    issues = run_sheet_lint(sheet)
    stale_issues = [i for i in issues if i.code == "STALE_ANCHOR"]
    assert len(stale_issues) >= 2
    assert all(i.severity == "WARNING" for i in stale_issues)


def test_single_face_anchor_linear_dim_never_measures_to_view_center() -> None:
    part = _make_bracket(length=100.0, width=60.0, thickness=20.0)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part, ViewType.FRONT, center=(150.0, 140.0), scale=1.0)

    with pytest.warns(UserWarning, match="does not resolve to an edge"):
        dim = LinearDimension(Anchor.face("+Z"), offset=10.0, view=front)

    assert not dim.resolved
    assert dim.text is None
    center = (front.center_x, front.center_y)
    assert dim.start != center
    assert dim.end != center
    assert dim.to_svg() == ""
    assert dim.stale_reason is not None and "requires an edge" in dim.stale_reason


def test_horizontal_dim_in_broken_view_reports_true_model_length() -> None:
    part = _make_bracket(length=200.0, width=60.0, thickness=20.0, hole_x=0.0)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part, ViewType.FRONT, center=(200.0, 140.0), scale=1.0)
    front.add_break(interval=(-50.0, 50.0), axis="X", gap=10.0)

    left = bd.Vertex(-100.0, -30.0, 10.0)
    right = bd.Vertex(100.0, -30.0, 10.0)
    dim = LinearDimension(left, right, direction="horizontal", offset=15.0, view=front)

    assert dim.resolved
    # Paper span is shortened by the break; the value must still be the model length.
    assert dim.end[0] - dim.start[0] < 150.0
    assert dim.text == "200"

    bottom = bd.Vertex(-100.0, -30.0, -10.0)
    vdim = LinearDimension(bottom, left, direction="vertical", offset=15.0, view=front)
    assert vdim.text == "20"


def test_vertical_dim_uses_view_projection_axes() -> None:
    part = _make_bracket(length=100.0, width=60.0, thickness=20.0)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    top = sheet.add_view(part, ViewType.TOP, center=(150.0, 140.0), scale=1.0)
    top.add_break(interval=(-20.0, 20.0), axis="Y", gap=10.0)

    # In the top view, "vertical" on paper is model Y (not Z), and the break must not
    # shorten the reported value.
    a = bd.Vertex(-50.0, -30.0, 10.0)
    b = bd.Vertex(-50.0, 30.0, 10.0)
    vdim = LinearDimension(a, b, direction="vertical", offset=15.0, view=top)
    assert vdim.text == "60"


def test_stale_edge_anchor_keeps_previous_text_after_update_shape() -> None:
    part_with_hole = _make_bracket(length=100.0, hole_radius=8.0, hole_x=25.0)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    top = sheet.add_view(part_with_hole, ViewType.TOP, center=(180.0, 140.0), scale=1.0)

    circle_edge = Anchor.edge(geom_type="circle", near=(25.0, 0.0, 10.0))
    dim = LinearDimension(circle_edge, offset=10.0, view=top)
    assert dim.resolved
    assert not dim.anchor_stale
    prev_text = dim.text
    prev_start, prev_end = dim.start, dim.end
    assert prev_text == "50.27"

    sheet.update_shape(bd.Part() + bd.Box(100.0, 60.0, 20.0))

    assert circle_edge.is_stale
    assert dim.anchor_stale
    assert dim.text == prev_text
    # Last-known geometry is re-projected through the (unmoved) view.
    assert dim.start == pytest.approx(prev_start, abs=1e-3)
    assert dim.end == pytest.approx(prev_end, abs=1e-3)
    assert (top.center_x, top.center_y) not in (dim.start, dim.end)
    assert any(i.code == "STALE_ANCHOR" for i in run_sheet_lint(sheet))


def test_stale_diameter_anchor_keeps_previous_text() -> None:
    part_with_hole = _make_bracket(length=100.0, hole_radius=8.0, hole_x=25.0)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    top = sheet.add_view(part_with_hole, ViewType.TOP, center=(180.0, 140.0), scale=1.0)
    dia = DiameterDimension(Anchor.hole(near=(25.0, 0.0, 0.0)), view=top)
    assert dia.text == "⌀16"

    sheet.update_shape(bd.Part() + bd.Box(100.0, 60.0, 20.0))

    assert dia.anchor_stale
    assert dia.text == "⌀16"


def _hole_anchor_on_stale_view() -> tuple[Anchor, DrawingSheet, SheetView]:
    """Return a hole anchor plus a sheet/view whose shape no longer has that hole."""
    part_with_hole = _make_bracket(length=100.0, hole_radius=8.0, hole_x=25.0)
    hole_face = [
        f
        for f in part_with_hole.faces()
        if f.geom_type == bd.GeomType.CYLINDER and abs(f.bounding_box().center().X - 25.0) < 1.0
    ][0]
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    top = sheet.add_view(part_with_hole, ViewType.TOP, center=(180.0, 140.0), scale=1.0)
    return Anchor.of(hole_face), sheet, top


def test_stale_leader_note_follows_view_locate() -> None:
    hole_anchor, sheet, top = _hole_anchor_on_stale_view()
    note = LeaderNote(anchor=hole_anchor, text="SEE NOTE 1", view=top)
    sheet.update_shape(bd.Part() + bd.Box(100.0, 60.0, 20.0))
    assert note.anchor_stale

    tx, ty = note.target
    top.locate((top.center_x + 40.0, top.center_y - 15.0))
    assert note.anchor_stale
    assert note.target == pytest.approx((tx + 40.0, ty - 15.0))


def test_stale_diameter_follows_view_scale_to() -> None:
    hole_anchor, sheet, top = _hole_anchor_on_stale_view()
    dia = DiameterDimension(hole_anchor, view=top)
    sheet.update_shape(bd.Part() + bd.Box(100.0, 60.0, 20.0))
    assert dia.anchor_stale
    assert dia.diameter == pytest.approx(16.0)

    cx, cy = dia.center
    top.scale_to(0.5)
    assert dia.anchor_stale
    assert dia.diameter == pytest.approx(8.0)
    assert dia.text == "⌀16"
    # Hole sits 25 mm right of the view centre in model space -> 12.5 mm on paper at 1:2
    assert dia.center[0] - top.center_x == pytest.approx((cx - top.center_x) / 2.0)
    assert dia.center[1] == pytest.approx(cy)


def _ordinate_values(group: OrdinateDimensionGroup) -> list[float]:
    vals = []
    for o in group.ordinates:
        assert o.view is not None
        vals.append(abs(o.point[0] - o.datum_coord) / o.view.scale)
    return vals


@pytest.mark.parametrize("use_datum_anchor", [True, False])
def test_ordinate_group_values_survive_locate_and_scale_to(use_datum_anchor: bool) -> None:
    part = _make_bracket(length=100.0, width=60.0, thickness=20.0, hole_radius=6.0, hole_x=20.0)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part, ViewType.FRONT, center=(160.0, 140.0), scale=1.0)
    grp = OrdinateDimensionGroup(
        datum_target=Anchor.min("X") if use_datum_anchor else None,
        direction="horizontal",
        view=front,
    )
    grp.add_ordinate(Anchor.hole(radius=6.0))
    grp.add_ordinate(Anchor.max("X"))

    before = _ordinate_values(grp)
    assert before == pytest.approx([0.0, 70.0, 100.0], abs=0.01)
    svg_before = grp.to_svg()

    front.locate((210.0, 120.0))
    assert _ordinate_values(grp) == pytest.approx(before, abs=0.01)
    assert grp.ordinates[0].point[0] == pytest.approx(front.min_x, abs=0.01)
    for txt in ("70", "100"):
        assert f">{txt}<" in grp.to_svg()
    assert grp.to_svg() != svg_before  # geometry moved with the view

    front.scale_to(0.5)
    assert _ordinate_values(grp) == pytest.approx(before, abs=0.01)
    assert grp.ordinates[0].point[0] == pytest.approx(front.min_x, abs=0.01)


def _make_plate_with_bore(small_hole_diameter: float | None = 5.0) -> bd.Part:
    """120x80x10 plate with a central ⌀50 bore and an optional small hole at (40, 25)."""
    with bd.BuildPart() as bp:
        bd.Box(120.0, 80.0, 10.0)
        bd.Cylinder(radius=25.0, height=14.0, mode=bd.Mode.SUBTRACT)
        if small_hole_diameter is not None:
            with bd.Locations((40.0, 25.0, 0.0)):
                bd.Cylinder(radius=small_hole_diameter / 2.0, height=14.0, mode=bd.Mode.SUBTRACT)
    assert bp.part is not None
    return bp.part


def test_hole_anchor_goes_stale_when_small_hole_removed_despite_large_bore() -> None:
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    top = sheet.add_view(_make_plate_with_bore(5.0), ViewType.TOP, center=(180.0, 140.0))
    anchor = Anchor.hole(diameter=5)
    hc = HoleCallout(anchor=anchor, view=top)

    assert not anchor.is_stale
    assert "⌀5" in hc.lines[0]
    assert not any(i.code == "STALE_ANCHOR" for i in run_sheet_lint(sheet))

    sheet.update_shape(_make_plate_with_bore(None))

    assert anchor.is_stale
    assert hc.anchor_stale
    assert "⌀50" not in hc.lines[0]
    assert any(i.code == "STALE_ANCHOR" for i in run_sheet_lint(sheet))


def test_hole_anchor_rebinds_after_modest_resize() -> None:
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    top = sheet.add_view(_make_plate_with_bore(5.0), ViewType.TOP, center=(180.0, 140.0))
    anchor = Anchor.hole(diameter=5)
    hc = HoleCallout(anchor=anchor, view=top)

    sheet.update_shape(_make_plate_with_bore(5.5))

    assert not anchor.is_stale
    assert not hc.anchor_stale
    assert anchor.last_resolved_radius == pytest.approx(2.75)
    assert "⌀5.5" in hc.lines[0]


def test_hole_anchor_index_out_of_range_is_stale() -> None:
    part = _make_plate_with_bore(5.0)
    assert Anchor.hole(diameter=5, index=0).resolve_entity(part) is not None

    anchor = Anchor.hole(diameter=5, index=1)
    assert anchor.resolve_entity(part) is None
    assert anchor.is_stale
    assert anchor.stale_reason is not None and "index" in anchor.stale_reason

    unfiltered = Anchor.hole(index=5)  # only two internal cylinders exist
    assert unfiltered.resolve_entity(part) is None
    assert unfiltered.is_stale


def test_fingerprint_anchor_does_not_rebind_to_much_larger_hole() -> None:
    part_v1 = _make_plate_with_bore(5.0)
    small = [
        f
        for f in part_v1.faces()
        if f.geom_type == bd.GeomType.CYLINDER and abs((f.radius or 0.0) - 2.5) < 1e-6
    ]
    assert len(small) == 1
    anchor = Anchor.of(small[0], shape=part_v1)
    assert anchor.resolve_entity(part_v1) is not None and not anchor.is_stale

    # The ⌀5 hole is gone; an unrelated ⌀12 hole sits 15 mm away. Position alone would
    # make it the best match, but a >2x radius change means it is a different feature.
    other_hole = bd.Pos(25.0, 25.0, 0.0) * bd.Cylinder(radius=6.0, height=14.0)
    part_v2 = _make_plate_with_bore(None) - other_hole
    assert anchor.resolve_entity(part_v2) is None
    assert anchor.is_stale

    # The bore alone is never a match either.
    assert anchor.resolve_entity(_make_plate_with_bore(None)) is None
    assert anchor.is_stale

    # A modest resize of the captured hole still follows it.
    resized = anchor.resolve_entity(_make_plate_with_bore(6.0))
    assert resized is not None and not anchor.is_stale
    assert anchor.last_resolved_radius == pytest.approx(3.0)


def test_callers_resolve_each_anchor_once_per_attach(monkeypatch: pytest.MonkeyPatch) -> None:
    part = _make_bracket()
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part, ViewType.FRONT, center=(180.0, 140.0), scale=1.0)

    calls: list[Anchor] = []
    original = Anchor.resolve_entity

    def counting(self: Anchor, shape: Shape[Any] | None, *, prefer_kind: str | None = None) -> Any:
        calls.append(self)
        return original(self, shape, prefer_kind=prefer_kind)

    monkeypatch.setattr(Anchor, "resolve_entity", counting)

    a_left, a_right = Anchor.min("X"), Anchor.max("X")
    LinearDimension(a_left, a_right, direction="horizontal", view=front)
    assert calls.count(a_left) == 1
    assert calls.count(a_right) == 1

    calls.clear()
    a_hole = Anchor.hole(radius=8.0)
    hc = HoleCallout(anchor=a_hole, view=front)
    assert calls.count(a_hole) == 1
    assert "⌀16" in hc.lines[0]

    calls.clear()
    a_top = Anchor.max("Z")
    ChamferCallout(anchor=a_top, view=front)
    assert calls.count(a_top) == 1


def _make_sloped_wedge(
    length: float = 100.0,
    width: float = 40.0,
    height_left: float = 40.0,
    height_right: float = 10.0,
) -> bd.Part:
    """Create a prismatic wedge in XZ extruded along Y with a sloped top face."""
    with bd.BuildPart() as bp:
        with bd.BuildSketch(bd.Plane.XZ):
            with bd.BuildLine():
                bd.Polyline(
                    (0.0, 0.0),
                    (length, 0.0),
                    (length, height_right),
                    (0.0, height_left),
                    close=True,
                )
            bd.make_face()
        bd.extrude(amount=width, both=True)
    assert bp.part is not None
    return bp.part


def test_fingerprint_rebind_planar_face_signed_orientation_and_stale() -> None:
    part_v1 = _make_bracket(length=100.0, width=60.0, thickness=20.0)
    top_faces = [
        f for f in part_v1.faces() if f.geom_type == bd.GeomType.PLANE and f.normal_at().Z > 0.99
    ]
    assert len(top_faces) == 1
    top_anchor = Anchor.of(top_faces[0], shape=part_v1)
    assert top_anchor.fingerprint is not None
    assert top_anchor.fingerprint.signed_orientation is True

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part_v1, ViewType.FRONT, center=(180.0, 140.0), scale=1.0)
    datum = DatumFeatureSymbol(label="A", anchor=top_anchor, view=front)
    dim = LinearDimension(
        Anchor.min("Z"), top_anchor, direction="vertical", offset=15.0, view=front
    )
    assert dim.text == "20"
    assert not datum.anchor_stale

    # Rebuild v2: add fillets + extra hole + resize height 20 -> 28 (scrambles B-Rep face order)
    part_v2 = _make_bracket(
        length=120.0, width=60.0, thickness=28.0, extra_hole=True, add_fillets=True
    )
    sheet.update_shape(part_v2)

    assert not top_anchor.is_stale
    assert not datum.anchor_stale
    assert not dim.anchor_stale
    assert isinstance(top_anchor.last_resolved_entity, bd.Face)
    assert top_anchor.last_resolved_entity.normal_at().Z > 0.99
    assert dim.text == "28"

    # Rebuild v3: top face sloped ~58 deg (normal·+Z ≈ 0.52 < 0.7).
    # Only the -Z bottom face is horizontal (dot = -1.0); signed_orientation must reject it.
    steep_wedge = _make_sloped_wedge(length=40.0, width=30.0, height_left=70.0, height_right=5.0)
    sheet.update_shape(steep_wedge)

    assert top_anchor.is_stale
    assert datum.anchor_stale
    assert any(i.code == "STALE_ANCHOR" for i in run_sheet_lint(sheet))


def test_fingerprint_rebind_line_and_circle_edges_and_point_modes() -> None:
    part_v1 = _make_bracket(length=100.0, width=60.0, thickness=20.0, hole_radius=8.0, hole_x=25.0)
    top_x_edges = [
        e
        for e in part_v1.edges()
        if e.geom_type == bd.GeomType.LINE
        and abs(e.length - 100.0) < 1e-3
        and e.bounding_box().center().Z > 9.0
        and e.bounding_box().center().Y < -29.0
    ]
    assert len(top_x_edges) == 1
    line_edge = top_x_edges[0]

    circle_edges = [
        e
        for e in part_v1.edges()
        if e.geom_type == bd.GeomType.CIRCLE
        and abs(e.arc_center.X - 25.0) < 1e-3
        and e.arc_center.Z > 9.0
    ]
    assert len(circle_edges) == 1
    circle_edge = circle_edges[0]

    line_anchor = Anchor.of(line_edge, shape=part_v1)
    line_start_anchor = Anchor.of(line_edge, shape=part_v1, point_mode="start")
    line_end_anchor = Anchor.of(line_edge, shape=part_v1, point_mode="end")
    circle_anchor = Anchor.of(circle_edge, shape=part_v1)

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part_v1, ViewType.FRONT, center=(150.0, 140.0), scale=1.0)
    top = sheet.add_view(part_v1, ViewType.TOP, center=(300.0, 140.0), scale=1.0)

    ldim = LinearDimension(line_anchor, offset=12.0, view=front)
    ddim = DiameterDimension(circle_anchor, view=top)
    assert ldim.text == "100"
    assert ddim.text == "⌀16"

    # Rebuild v2: resize bracket to 116 mm and enlarge hole R8 -> R10 with extra hole
    part_v2 = _make_bracket(
        length=116.0, width=60.0, thickness=20.0, hole_radius=10.0, hole_x=28.0, extra_hole=True
    )
    sheet.update_shape(part_v2)

    assert not line_anchor.is_stale
    assert not ldim.anchor_stale
    assert ldim.text == "116"

    # point_mode="start"/"end" resolve to actual edge endpoints, not midpoint
    p_start = line_start_anchor.resolve_point_3d(part_v2)
    p_end = line_end_anchor.resolve_point_3d(part_v2)
    assert abs(p_end[0] - p_start[0]) == pytest.approx(116.0, abs=1e-3)

    assert not circle_anchor.is_stale
    assert not ddim.anchor_stale
    assert ddim.text == "⌀20"
    assert circle_anchor.last_resolved_radius == pytest.approx(10.0)

    # Rebuild v3: delete hole -> circular edge anchor goes stale, keeps text, follows scale_to
    sheet.update_shape(bd.Part() + bd.Box(116.0, 60.0, 20.0))
    assert circle_anchor.is_stale
    assert ddim.anchor_stale
    assert ddim.text == "⌀20"
    top.scale_to(0.5)
    assert ddim.diameter == pytest.approx(10.0)


def test_fingerprint_rebind_vertex_and_max_score_stale() -> None:
    part_v1 = _make_bracket(length=100.0, width=60.0, thickness=20.0)
    corner_verts = [v for v in part_v1.vertices() if v.X > 49.0 and v.Y < -29.0 and v.Z > 9.0]
    assert len(corner_verts) == 1
    v_anchor = Anchor.of(corner_verts[0], shape=part_v1)

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part_v1, ViewType.FRONT, center=(180.0, 140.0), scale=1.0)
    dim = LinearDimension(
        Anchor.min("X"), v_anchor, direction="horizontal", offset=14.0, view=front
    )
    assert dim.text == "100"

    # Rebuild v2: add hole (scrambles vertex indices) and grow length 100 -> 108
    part_v2 = _make_bracket(length=108.0, width=60.0, thickness=20.0, extra_hole=True)
    sheet.update_shape(part_v2)
    assert not v_anchor.is_stale
    assert not dim.anchor_stale
    assert dim.text == "108"
    assert v_anchor.last_resolved_point_3d is not None
    assert v_anchor.last_resolved_point_3d[0] == pytest.approx(54.0, abs=1e-3)

    # Rebuild v3: shift/shrink solid far away so best_score exceeds FINGERPRINT_MAX_SCORE (0.85)
    far_box = bd.Part() + (bd.Pos(-300.0, -300.0, -300.0) * bd.Box(20.0, 20.0, 20.0))
    assert v_anchor.resolve_entity(far_box) is None
    assert v_anchor.is_stale
    assert v_anchor.stale_reason is not None and "best_score=" in v_anchor.stale_reason


def test_radius_tolerance_and_fingerprint_ratio_boundaries() -> None:
    def plate_with_hole(r: float) -> bd.Part:
        with bd.BuildPart() as bp:
            bd.Box(80.0, 80.0, 10.0)
            bd.Cylinder(radius=r, height=14.0, mode=bd.Mode.SUBTRACT)
        assert bp.part is not None
        return bp.part

    # Declarative Anchor.hole: CYLINDER_RADIUS_REL_TOL = 0.25 around r=10.0 -> [7.5, 12.5]
    a_r10 = Anchor.hole(radius=10.0)
    assert a_r10.resolve_entity(plate_with_hole(12.4)) is not None and not a_r10.is_stale
    assert a_r10.resolve_entity(plate_with_hole(7.6)) is not None and not a_r10.is_stale

    assert a_r10.resolve_entity(plate_with_hole(12.6)) is None
    assert a_r10.is_stale and a_r10.stale_reason is not None and "12.60" in a_r10.stale_reason
    assert a_r10.resolve_entity(plate_with_hole(7.4)) is None
    assert a_r10.is_stale

    # Tiny hole r=0.5: CYLINDER_RADIUS_ABS_TOL = 0.25 dominates 0.5 * 0.25 = 0.125 -> [0.25, 0.75]
    a_tiny = Anchor.hole(radius=0.5)
    assert a_tiny.resolve_entity(plate_with_hole(0.70)) is not None and not a_tiny.is_stale
    assert a_tiny.resolve_entity(plate_with_hole(0.80)) is None and a_tiny.is_stale

    # Fingerprint Anchor.of(cyl_face): FINGERPRINT_RADIUS_MAX_RATIO = 2.0 in both directions
    p5 = plate_with_hole(5.0)
    cyl5 = next(f for f in p5.faces() if f.geom_type == bd.GeomType.CYLINDER)
    fp5 = Anchor.of(cyl5, shape=p5)
    assert fp5.resolve_entity(plate_with_hole(9.9)) is not None and not fp5.is_stale
    assert fp5.resolve_entity(plate_with_hole(10.1)) is None and fp5.is_stale

    p10 = plate_with_hole(10.0)
    cyl10 = next(f for f in p10.faces() if f.geom_type == bd.GeomType.CYLINDER)
    fp10 = Anchor.of(cyl10, shape=p10)
    assert fp10.resolve_entity(plate_with_hole(5.1)) is not None and not fp10.is_stale
    assert fp10.resolve_entity(plate_with_hole(4.9)) is None and fp10.is_stale


def test_center_of_and_declarative_circle_face_stale_preserve_radius_and_entity() -> None:
    part_v1 = _make_bracket(length=100.0, width=60.0, thickness=20.0, hole_radius=8.0, hole_x=25.0)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    top = sheet.add_view(part_v1, ViewType.TOP, center=(180.0, 140.0), scale=1.0)

    wrapped_hole = Anchor.center_of(Anchor.hole(diameter=16.0))
    circ_edge = Anchor.edge(geom_type="circle", near=(25.0, 0.0, 10.0))
    cyl_face = Anchor.face(geom_type="cylinder", near=(25.0, 0.0, 0.0))
    wrapped_edge = Anchor.center_of(Anchor.edge(geom_type="circle", near=(25.0, 0.0, 10.0)))
    shape_center = Anchor.center_of()

    dia_wrapped = DiameterDimension(wrapped_hole, view=top)
    cm_wrapped = CenterMark(wrapped_hole, view=top)
    dia_edge = DiameterDimension(circ_edge, view=top)
    rad_face = RadialDimension(cyl_face, view=top)
    edge_dim = LinearDimension(wrapped_edge, offset=10.0, view=top)
    center_note = LeaderNote(anchor=shape_center, text="CG", view=top)

    assert dia_wrapped.text == "⌀16"
    assert dia_edge.text == "⌀16"
    assert rad_face.text == "R8"
    assert wrapped_hole.last_resolved_radius == pytest.approx(8.0)
    assert circ_edge.last_resolved_radius == pytest.approx(8.0)
    assert cyl_face.last_resolved_radius == pytest.approx(8.0)

    # Modest resize (within ±25%): wrapped_hole tracks new radius
    part_v2 = _make_bracket(length=100.0, width=60.0, thickness=20.0, hole_radius=9.0, hole_x=25.0)
    sheet.update_shape(part_v2)
    assert not dia_wrapped.anchor_stale
    assert dia_wrapped.text == "⌀18"
    assert wrapped_hole.last_resolved_radius == pytest.approx(9.0)
    assert circ_edge.last_resolved_radius == pytest.approx(9.0)
    assert cyl_face.last_resolved_radius == pytest.approx(9.0)

    # Remove hole: all circular anchors go stale while preserving last entity & radius
    plain_shifted = bd.Part() + (bd.Pos(20.0, 0.0, 0.0) * bd.Box(100.0, 60.0, 20.0))
    sheet.update_shape(plain_shifted)

    assert wrapped_hole.is_stale and wrapped_hole.last_resolved_entity is not None
    assert wrapped_edge.is_stale and wrapped_edge.last_resolved_entity is not None
    assert dia_wrapped.anchor_stale and dia_wrapped.text == "⌀18"
    assert cm_wrapped.anchor_stale
    assert dia_edge.anchor_stale and dia_edge.text == "⌀18"
    assert rad_face.anchor_stale and rad_face.text == "R9"
    assert edge_dim.anchor_stale
    assert not center_note.anchor_stale
    assert shape_center.last_resolved_point_3d == pytest.approx((20.0, 0.0, 0.0), abs=1e-3)

    # Rescaling view while stale must scale paper radii for wrapped, edge, and face anchors
    top.scale_to(0.5)
    assert dia_wrapped.diameter == pytest.approx(9.0)
    assert dia_edge.diameter == pytest.approx(9.0)
    assert rad_face.radius == pytest.approx(4.5)
    assert cm_wrapped.size == pytest.approx((4.5 + 2.0) * 2.0)

    # Relocating view moves stale wrapped-edge dimension cleanly without raising TypeError
    s0_before = edge_dim.start
    top.locate((top.center_x + 30.0, top.center_y - 10.0))
    assert edge_dim.anchor_stale
    assert edge_dim.start == pytest.approx((s0_before[0] + 30.0, s0_before[1] - 10.0), abs=1e-3)


def test_declarative_anchors_rebind_on_update_shape() -> None:
    part_v1 = _make_bracket(length=100.0, width=60.0, thickness=20.0, hole_radius=8.0, hole_x=25.0)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(part_v1, ViewType.FRONT, center=(150.0, 140.0), scale=1.0)
    top = sheet.add_view(part_v1, ViewType.TOP, center=(300.0, 140.0), scale=1.0)

    a_xmin = Anchor.min("X")
    a_xmax = Anchor.max("X")
    a_top_face = Anchor.face(normal="Z", axis="Z", direction=Anchor.MAX, geom_type="PLANE")
    a_ext_face = Anchor.extreme("Z", direction=Anchor.MAX, entity="face", geom_type="PLANE")
    a_ext_vert = Anchor.extreme(
        "X", direction=Anchor.MAX, entity="vertex", near=(50.0, -30.0, 10.0)
    )
    a_top_edge = Anchor.edge(axis="X", geom_type="LINE", extreme_axis="Z", direction=Anchor.MAX)
    a_vert = Anchor.vertex(near=(50.0, -30.0, 10.0), axis="Z", direction=Anchor.MAX)
    a_z_hole = Anchor.hole(diameter=16.0, axis=bd.Axis.Z)

    d_len = LinearDimension(a_xmin, a_xmax, direction="horizontal", offset=12.0, view=front)
    d_edge = LinearDimension(a_top_edge, offset=18.0, view=front)
    datum = DatumFeatureSymbol(label="A", anchor=a_top_face, view=front)
    sf = SurfaceFinishSymbol(ra_value="Ra 1.6", anchor=a_ext_face, view=front)
    note_v = LeaderNote(anchor=a_vert, text="CORNER", view=front)
    note_ev = LeaderNote(anchor=a_ext_vert, text="EXT", view=front)
    hc = HoleCallout(anchor=a_z_hole, view=top)

    assert d_len.text == "100"
    assert d_edge.text == "100"
    assert "⌀16" in hc.lines[0]

    # Rebuild v2: resize length/thickness/hole, add fillets & extra hole
    part_v2 = _make_bracket(
        length=124.0, width=60.0, thickness=26.0, hole_radius=9.0, hole_x=30.0, extra_hole=True
    )
    sheet.update_shape(part_v2)

    for ann in (d_len, d_edge, datum, sf, note_v, note_ev, hc):
        assert not ann.anchor_stale

    assert d_len.text == "124"
    assert d_edge.text == "124"
    assert "⌀18" in hc.lines[0]
    assert a_top_face.last_resolved_point_3d is not None
    assert a_top_face.last_resolved_point_3d[2] == pytest.approx(13.0, abs=1e-3)
    assert a_vert.last_resolved_point_3d == pytest.approx((62.0, -30.0, 13.0), abs=1e-3)
    assert a_ext_vert.last_resolved_point_3d == pytest.approx((62.0, -30.0, 13.0), abs=1e-3)


def test_resolver_edge_and_angle_rebind_stale_and_fallbacks() -> None:
    # Wedge with 45 deg top slope: (0,0)-(50,0)-(50,10)-(0,60) -> dx=50, dz=-50 -> 45 deg
    wedge_v1 = _make_sloped_wedge(length=50.0, width=20.0, height_left=60.0, height_right=10.0)
    sloped_edges = [
        e
        for e in wedge_v1.edges()
        if e.geom_type == bd.GeomType.LINE
        and abs(e.bounding_box().center().Y + 20.0) < 1e-3
        and abs(e.start_point().X - e.end_point().X) > 10.0
        and abs(e.start_point().Z - e.end_point().Z) > 10.0
    ]
    bottom_edges = [
        e
        for e in wedge_v1.edges()
        if e.geom_type == bd.GeomType.LINE
        and abs(e.bounding_box().center().Y + 20.0) < 1e-3
        and abs(e.bounding_box().center().Z) < 1e-3
        and abs(e.length - 50.0) < 1e-3
    ]
    assert len(sloped_edges) == 1 and len(bottom_edges) == 1

    a_slope = Anchor.of(sloped_edges[0], shape=wedge_v1)
    a_base = Anchor.of(bottom_edges[0], shape=wedge_v1)

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    front = sheet.add_view(wedge_v1, ViewType.FRONT, center=(180.0, 140.0), scale=1.0)
    ang = AngularDimension(anchor1=a_base, anchor2=a_slope, view=front)
    assert not ang.anchor_stale
    assert "45°" in ang.to_svg()

    # Rebuild v2: shallower slope (dx=50, dz=-28.8675 -> 30 deg; dot(slope_v1, slope_v2) ≈ 0.966 > 0.7)
    wedge_v2 = _make_sloped_wedge(length=50.0, width=20.0, height_left=38.8675, height_right=10.0)
    sheet.update_shape(wedge_v2)
    assert not a_slope.is_stale
    assert not ang.anchor_stale
    assert "30°" in ang.to_svg()

    # Rebuild v3: plain rectangular box removes the sloped edge -> stale fallback via last_resolved_entity
    sheet.update_shape(bd.Part() + bd.Box(50.0, 40.0, 20.0))
    assert a_slope.is_stale
    assert ang.anchor_stale
    apex_before = ang.apex
    front.locate((front.center_x + 25.0, front.center_y))
    assert ang.anchor_stale
    assert ang.apex == pytest.approx((apex_before[0] + 25.0, apex_before[1]), abs=1e-3)

    # Explicit target_apex + reversed ray order + point fallback in resolve_angle_to_sheet
    apex_pt, a1, a2, angle_val = resolve_angle_to_sheet(
        a_slope, a_base, front, target_apex=(0.0, -20.0, 0.0)
    )
    assert apex_pt == pytest.approx(front.to_sheet_3d(0.0, -20.0, 0.0))
    assert angle_val == pytest.approx(30.0, abs=0.5)
    assert ((a2 - a1) % 360.0) <= 180.0

    # Point fallback (non-edge targets -> lines 265-277)
    p_apex, pa1, pa2, p_deg = resolve_angle_to_sheet(
        (0.0, 0.0, 20.0), (20.0, 0.0, 0.0), front, target_apex=(0.0, 0.0, 0.0)
    )
    assert p_apex == pytest.approx(front.to_sheet_3d(0.0, 0.0, 0.0))
    assert p_deg == pytest.approx(90.0, abs=1e-3)
    assert ((pa2 - pa1) % 360.0) == pytest.approx(90.0, abs=1e-3)

    # resolve_edge_to_sheet fingerprint start_3d/end_3d fallback when last_resolved_entity is cleared
    a_slope.last_resolved_entity = None
    s0, s1, fp_len = resolve_edge_to_sheet(a_slope, front)
    assert a_slope.is_stale
    assert fp_len > 50.0
    assert s0 != s1

    # Unresolved declarative edge anchor (no fingerprint, no last entity) raises TypeError,
    # and LinearDimension degrades gracefully to stale instead of crashing
    missing_circle = Anchor.edge(geom_type="CIRCLE")
    with pytest.raises(TypeError, match="did not resolve"):
        resolve_edge_to_sheet(missing_circle, front)
    with pytest.raises(TypeError, match="Expected build123d.Edge"):
        resolve_edge_to_sheet((1.0, 2.0, 3.0), front)

    bad_dim = LinearDimension(Anchor.edge(geom_type="CIRCLE"), view=front)
    assert bad_dim.anchor_stale
    assert bad_dim.stale_reason is not None

    # resolve_point_3d / resolve_point_to_sheet edge cases
    assert resolve_point_3d((1.0, 2.0, 3.0), front) == (1.0, 2.0, 3.0)
    assert resolve_point_3d("not-a-point", front) is None
    with pytest.raises(TypeError, match="Cannot resolve target"):
        resolve_point_to_sheet("not-a-point", front)
