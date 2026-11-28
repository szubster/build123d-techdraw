"""Tests for the Sheet Metal Drafting Suite: unfolding, bend mechanics, punches, annotations, and exports."""

from __future__ import annotations

import math
from pathlib import Path

import build123d as bd
import pytest
from build123d.topology import Shape
from ezdxf.filemanagement import readfile as read_dxf

from build123d_techdraw import (
    K_FACTOR_PRESETS,
    BendDirection,
    BendLineAnnotation,
    BendTable,
    BuildDrawing,
    DrawingSheet,
    FlatPattern,
    FlatPatternLayout,
    FlatPatternView,
    PunchMarker,
    PunchTable,
    PunchType,
    SheetSize,
    Theme,
    ViewType,
    compute_bend_allowance,
    compute_bend_deduction,
    compute_outside_setback,
    detect_sheet_thickness,
    din6935_k_factor,
    recognize_flat_punches,
    resolve_k_factor,
    run_sheet_lint,
    unfold_sheet_metal,
)


def _make_l_bracket(
    *,
    leg1: float = 60.0,
    leg2: float = 40.0,
    width: float = 50.0,
    t: float = 2.0,
    r_in: float = 2.0,
) -> bd.Part:
    """Build a 90° UP L-bracket in XZ extruded along Y."""
    ro = r_in + t
    with bd.BuildPart() as bp:
        with bd.BuildSketch(bd.Plane.XZ):
            with bd.BuildLine():
                bd.Line((0.0, 0.0), (leg1 - ro, 0.0))
                bd.CenterArc((leg1 - ro, ro), ro, -90.0, 90.0)
                bd.Line((leg1, ro), (leg1, leg2))
                bd.Line((leg1, leg2), (leg1 - t, leg2))
                bd.Line((leg1 - t, leg2), (leg1 - t, ro))
                bd.CenterArc((leg1 - ro, ro), r_in, 0.0, -90.0)
                bd.Line((leg1 - ro, t), (0.0, t))
                bd.Line((0.0, t), (0.0, 0.0))
            bd.make_face()
        bd.extrude(amount=width)
    assert bp.part is not None
    return bp.part


def _make_u_channel(
    *,
    base_w: float = 80.0,
    leg_h: float = 35.0,
    width: float = 60.0,
    t: float = 2.0,
    r_in: float = 2.0,
) -> bd.Part:
    """Build a symmetric U-channel with two UP 90° bends."""
    ro = r_in + t
    half = base_w / 2.0
    with bd.BuildPart() as bp:
        with bd.BuildSketch(bd.Plane.XZ):
            with bd.BuildLine():
                bd.Line((-half, leg_h), (-half + t, leg_h))
                bd.Line((-half + t, leg_h), (-half + t, ro))
                bd.CenterArc((-half + ro, ro), r_in, 180.0, 90.0)
                bd.Line((-half + ro, t), (half - ro, t))
                bd.CenterArc((half - ro, ro), r_in, 270.0, 90.0)
                bd.Line((half - t, ro), (half - t, leg_h))
                bd.Line((half - t, leg_h), (half, leg_h))
                bd.Line((half, leg_h), (half, ro))
                bd.CenterArc((half - ro, ro), ro, 0.0, -90.0)
                bd.Line((half - ro, 0.0), (-half + ro, 0.0))
                bd.CenterArc((-half + ro, ro), ro, 270.0, -90.0)
                bd.Line((-half, ro), (-half, leg_h))
            bd.make_face()
        bd.extrude(amount=width)
    assert bp.part is not None
    return bp.part


def _make_z_bracket(
    *,
    seg1: float = 50.0,
    seg2: float = 35.0,
    seg3: float = 30.0,
    width: float = 40.0,
    t: float = 2.0,
    r1: float = 2.0,
    r2: float = 1.5,
) -> bd.Part:
    """Build a Z-bracket with UP 90° R1 and DOWN 45° R2 bends with clean flat ends."""
    ro1 = r1 + t
    ro2 = r2 + t
    a45 = math.radians(45.0)
    c2_x, c2_z = seg1 - t + r2 + t, seg2
    dir_3 = (math.cos(a45), math.sin(a45))
    p_in_tan = (c2_x - r2 * math.cos(a45), c2_z + r2 * math.sin(a45))
    p_out_tan = (c2_x - ro2 * math.cos(a45), c2_z + ro2 * math.sin(a45))
    p_in_end = (p_in_tan[0] + seg3 * dir_3[0], p_in_tan[1] + seg3 * dir_3[1])
    p_out_end = (p_out_tan[0] + seg3 * dir_3[0], p_out_tan[1] + seg3 * dir_3[1])

    with bd.BuildPart() as bp:
        with bd.BuildSketch(bd.Plane.XZ):
            with bd.BuildLine():
                bd.Line((0.0, 0.0), (0.0, t))
                bd.Line((0.0, t), (seg1 - ro1, t))
                bd.CenterArc((seg1 - ro1, ro1), r1, 270.0, 90.0)
                bd.Line((seg1 - t, ro1), (seg1 - t, seg2))
                bd.CenterArc((c2_x, c2_z), ro2, 180.0, -45.0)
                bd.Line(p_out_tan, p_out_end)
                bd.Line(p_out_end, p_in_end)
                bd.Line(p_in_end, p_in_tan)
                bd.CenterArc((c2_x, c2_z), r2, 135.0, 45.0)
                bd.Line((seg1, seg2), (seg1, ro1))
                bd.CenterArc((seg1 - ro1, ro1), ro1, 0.0, -90.0)
                bd.Line((seg1 - ro1, 0.0), (0.0, 0.0))
            bd.make_face()
        bd.extrude(amount=width)
    assert bp.part is not None
    return bp.part


# ---------------------------------------------------------------------------
# 1. DIN 6935 K-factor & Bend Mechanics
# ---------------------------------------------------------------------------


def test_din6935_k_factor_and_presets() -> None:
    assert din6935_k_factor(0.0, 2.0) == pytest.approx(0.25)
    assert din6935_k_factor(1.0, 2.0) == pytest.approx(0.25)
    assert din6935_k_factor(1.6, 2.0) == pytest.approx(0.325 + 0.25 * math.log10(0.8), abs=1e-9)
    assert din6935_k_factor(2.0, 2.0) == pytest.approx(0.325, abs=1e-9)
    assert din6935_k_factor(4.0, 2.0) == pytest.approx(0.325 + 0.25 * math.log10(2.0), abs=1e-9)
    assert din6935_k_factor(10.0, 2.0) == pytest.approx(0.50)
    assert din6935_k_factor(20.0, 2.0) == pytest.approx(0.50)

    assert resolve_k_factor("din6935", 2.0, 2.0) == pytest.approx(0.325)
    assert resolve_k_factor("auto", 10.0, 2.0) == pytest.approx(0.50)
    assert resolve_k_factor(0.42, 2.0, 2.0) == pytest.approx(0.42)
    assert resolve_k_factor("stainless_304", 2.0, 2.0) == pytest.approx(
        K_FACTOR_PRESETS["stainless_304"]
    )

    with pytest.raises(ValueError):
        din6935_k_factor(1.0, 0.0)
    with pytest.raises(ValueError):
        din6935_k_factor(-1.0, 2.0)
    with pytest.raises(ValueError):
        resolve_k_factor(1.2, 2.0, 2.0)
    with pytest.raises(ValueError):
        resolve_k_factor("unobtanium", 2.0, 2.0)


@pytest.mark.parametrize("angle_deg", [30.0, 45.0, 60.0, 90.0, 135.0, 170.0])
def test_bend_allowance_setback_deduction_identity(angle_deg: float) -> None:
    """Verify L1 + BA + L2 == A1 + A2 - BD across bend angles."""
    t = 2.5
    r_i = 3.0
    k = 0.40
    a1 = 50.0
    a2 = 40.0
    ossb = compute_outside_setback(angle_deg, r_i, t)
    ba = compute_bend_allowance(angle_deg, r_i, t, k)
    bd_val = compute_bend_deduction(angle_deg, r_i, t, k)
    l1 = a1 - ossb
    l2 = a2 - ossb
    assert (l1 + ba + l2) == pytest.approx(a1 + a2 - bd_val, abs=1e-9)
    assert compute_bend_allowance(180.0, r_i, t, k) == pytest.approx(math.pi * (r_i + k * t))


# ---------------------------------------------------------------------------
# 2. Exact 3D B-Rep Unfolding
# ---------------------------------------------------------------------------


def test_unfold_l_bracket_and_u_channel() -> None:
    l_part = _make_l_bracket(leg1=60.0, leg2=40.0, width=50.0, t=2.0, r_in=2.0)
    assert detect_sheet_thickness(l_part) == pytest.approx(2.0, abs=1e-3)

    fp_l = unfold_sheet_metal(l_part, k_factor=0.40)
    expected_l = (60.0 - 4.0) + math.pi / 2.0 * (2.0 + 0.40 * 2.0) + (40.0 - 4.0)
    assert fp_l.thickness == pytest.approx(2.0, abs=1e-3)
    assert fp_l.blank_width == pytest.approx(expected_l, abs=1e-3)
    assert fp_l.blank_height == pytest.approx(50.0, abs=1e-3)
    assert len(fp_l.bends) == 1
    assert fp_l.bends[0].direction == BendDirection.UP
    assert fp_l.bends[0].angle_deg == pytest.approx(90.0, abs=1e-2)
    assert fp_l.bends[0].inner_radius == pytest.approx(2.0, abs=1e-2)

    u_part = _make_u_channel(base_w=80.0, leg_h=35.0, width=60.0, t=2.0, r_in=2.0)
    fp_u = unfold_sheet_metal(u_part, k_factor=0.40)
    ba = math.pi / 2.0 * (2.0 + 0.40 * 2.0)
    expected_u = (35.0 - 4.0) * 2.0 + (80.0 - 8.0) + 2.0 * ba
    assert fp_u.blank_width == pytest.approx(expected_u, abs=1e-3)
    assert fp_u.blank_height == pytest.approx(60.0, abs=1e-3)
    assert len(fp_u.bends) == 2
    assert all(b.direction == BendDirection.UP for b in fp_u.bends)
    assert len(fp_u.shape_2d.faces()) == 1  # Internal bend seams fused cleanly


def test_unfold_z_bracket_and_custom_base_face() -> None:
    z_part = _make_z_bracket(seg1=50.0, seg2=35.0, seg3=30.0, width=40.0, t=2.0, r1=2.0, r2=1.5)
    fp_z = unfold_sheet_metal(z_part, k_factor=0.40)
    ba1 = math.pi / 2.0 * (2.0 + 0.40 * 2.0)
    ba2 = math.pi / 4.0 * (1.5 + 0.40 * 2.0)
    expected_w = (50.0 - 4.0) + ba1 + (35.0 - 4.0) + ba2 + 30.0
    assert fp_z.blank_width == pytest.approx(expected_w, abs=1e-3)
    assert len(fp_z.bends) == 2
    assert fp_z.bends[0].direction == BendDirection.UP
    assert fp_z.bends[0].angle_deg == pytest.approx(90.0, abs=1e-2)
    assert fp_z.bends[1].direction == BendDirection.DOWN
    assert fp_z.bends[1].angle_deg == pytest.approx(45.0, abs=1e-2)
    assert fp_z.bends[1].inner_radius == pytest.approx(1.5, abs=1e-2)

    # Flipping base_face to the underside of the first flange flips UP <-> DOWN
    bottom_face = min(
        [f for f in z_part.faces() if f.geom_type == bd.GeomType.PLANE and f.normal_at().Z < -0.9],
        key=lambda f: f.center().Z,
    )
    fp_flipped = unfold_sheet_metal(z_part, k_factor=0.40, base_face=bottom_face)
    assert fp_flipped.bends[0].direction == BendDirection.DOWN
    assert fp_flipped.bends[1].direction == BendDirection.UP
    assert fp_flipped.blank_width == pytest.approx(expected_w, abs=1e-3)


def test_unfold_split_coaxial_bend_flat_plate_2d_and_shell() -> None:
    # Split coaxial bend (central relief notch separates two bend cylinders on one flange)
    l_part = _make_l_bracket(leg1=60.0, leg2=40.0, width=60.0, t=2.0, r_in=2.0)
    notch = bd.Box(20.0, 12.0, 20.0).move(bd.Location((60.0, -30.0, 5.0)))
    split_part = l_part - notch
    assert isinstance(split_part, Shape)
    fp_split = unfold_sheet_metal(split_part, k_factor="din6935")
    assert len(fp_split.bends) == 2
    assert all(b.direction == BendDirection.UP for b in fp_split.bends)

    # Flat plate (0 bends)
    plate = bd.Box(100.0, 50.0, 1.5)
    fp_plate = unfold_sheet_metal(plate)
    assert fp_plate.thickness == pytest.approx(1.5, abs=1e-3)
    assert fp_plate.blank_width == pytest.approx(100.0, abs=1e-3)
    assert fp_plate.blank_height == pytest.approx(50.0, abs=1e-3)
    assert fp_plate.bends == []

    # 2D Face via FlatPattern.from_flat_shape
    face_2d = bd.Face.make_rect(80.0, 40.0) - bd.Face(bd.Wire.make_circle(5.0))
    assert isinstance(face_2d, Shape)
    fp_2d = FlatPattern.from_flat_shape(face_2d, thickness=1.5)
    fp_2d.add_bend((20.0, 0.0), (20.0, 40.0), direction="UP", angle_deg=90.0, inner_radius=1.5)
    assert fp_2d.blank_width == pytest.approx(80.0, abs=1e-3)
    assert len(fp_2d.bends) == 1
    assert len(fp_2d.punches) == 1
    assert fp_2d.punches[0].punch_type == PunchType.ROUND

    # Zero-thickness Shell (inner skin: 2 planar faces + 1 inner cylinder)
    inner_cyl = [
        f
        for f in l_part.faces()
        if f.geom_type == bd.GeomType.CYLINDER and abs(float(f.radius or 0.0) - 2.0) < 0.05
    ][0]
    inner_planes = [
        f
        for f in l_part.faces()
        if f.geom_type == bd.GeomType.PLANE
        and (
            (f.normal_at().Z > 0.9 and 1.5 < f.center().Z < 5.0)
            or (f.normal_at().X < -0.9 and f.center().X < 59.0)
        )
    ]
    shell_shape = bd.Shell([inner_planes[0], inner_cyl, inner_planes[1]])
    with pytest.raises(ValueError, match="thickness"):
        unfold_sheet_metal(shell_shape)
    fp_shell = unfold_sheet_metal(shell_shape, thickness=2.0, k_factor=0.40)
    assert len(fp_shell.bends) == 1
    assert fp_shell.blank_width == pytest.approx(
        (60.0 - 4.0) + math.pi / 2.0 * (2.0 + 0.8) + (40.0 - 4.0), abs=1e-2
    )


# ---------------------------------------------------------------------------
# 3. Punch Recognition & Flange Holes
# ---------------------------------------------------------------------------


def test_recognize_all_punch_types_and_flange_holes() -> None:
    with bd.BuildSketch() as sk:
        bd.Rectangle(200.0, 120.0)
        with bd.Locations((-70.0, 30.0)):
            bd.Circle(radius=4.5, mode=bd.Mode.SUBTRACT)  # ROUND Ø9
        with bd.Locations((-25.0, 30.0)):
            bd.SlotOverall(20.0, 8.0, rotation=30.0, mode=bd.Mode.SUBTRACT)  # Angled OBROUND 20x8
        with bd.Locations((25.0, 30.0)):
            bd.Rectangle(12.0, 12.0, mode=bd.Mode.SUBTRACT)  # SQUARE 12
        with bd.Locations((70.0, 30.0)):
            bd.RectangleRounded(22.0, 10.0, radius=2.0, mode=bd.Mode.SUBTRACT)
        with bd.Locations((-50.0, -25.0)):
            # D-hole: Ø16 circle clipped at x=+5 (flat_distance = 8 + 5 = 13)
            with bd.BuildLine(mode=bd.Mode.PRIVATE) as d_line:
                bd.CenterArc(
                    (0.0, 0.0),
                    8.0,
                    math.degrees(math.acos(5.0 / 8.0)),
                    360.0 - 2.0 * math.degrees(math.acos(5.0 / 8.0)),
                )
                y_cut = math.sqrt(8.0**2 - 5.0**2)
                bd.Line((5.0, -y_cut), (5.0, y_cut))
            bd.make_face(d_line.edges(), mode=bd.Mode.SUBTRACT)
        with bd.Locations((40.0, -25.0)):
            bd.RegularPolygon(radius=8.0, side_count=3, mode=bd.Mode.SUBTRACT)  # CUSTOM triangle

    assert sk.sketch is not None
    punches = recognize_flat_punches(sk.sketch)
    by_type = {p.punch_type: p for p in punches}
    assert PunchType.ROUND in by_type
    assert by_type[PunchType.ROUND].width == pytest.approx(9.0, abs=1e-2)
    assert PunchType.OBROUND in by_type
    assert by_type[PunchType.OBROUND].length == pytest.approx(20.0, abs=1e-2)
    assert by_type[PunchType.OBROUND].width == pytest.approx(8.0, abs=1e-2)
    assert abs(by_type[PunchType.OBROUND].angle_deg - 30.0) < 0.5
    assert PunchType.SQUARE in by_type
    assert by_type[PunchType.SQUARE].width == pytest.approx(12.0, abs=1e-2)
    assert PunchType.RECTANGLE in by_type
    assert by_type[PunchType.RECTANGLE].corner_radius == pytest.approx(2.0, abs=1e-2)
    assert PunchType.D_HOLE in by_type
    assert by_type[PunchType.D_HOLE].width == pytest.approx(16.0, abs=1e-2)
    assert PunchType.CUSTOM in by_type

    # Hole on bent flange of an L-bracket survives unfolding at right position
    l_part = _make_l_bracket(leg1=60.0, leg2=40.0, width=50.0, t=2.0, r_in=2.0)
    hole_cyl = bd.Cylinder(radius=3.5, height=10.0).moved(
        bd.Location((60.0, -25.0, 25.0), (0.0, 1.0, 0.0), 90.0)
    )
    bent_hole_part = l_part - hole_cyl
    assert isinstance(bent_hole_part, Shape)
    fp_bent_hole = unfold_sheet_metal(bent_hole_part, k_factor=0.40)
    assert len(fp_bent_hole.punches) == 1
    assert fp_bent_hole.punches[0].width == pytest.approx(7.0, abs=1e-2)


# ---------------------------------------------------------------------------
# 4. Annotations, Tables, Dual-Mode Parity & update_shape
# ---------------------------------------------------------------------------


def test_annotations_and_tables() -> None:
    fp = FlatPattern.from_flat_shape(
        bd.Face.make_rect(120.0, 60.0) - bd.Face(bd.Wire.make_circle(4.0)),
        thickness=2.0,
    )
    b_long = fp.add_bend(
        (30.0, 0.0), (30.0, 60.0), direction="UP", angle_deg=90.0, inner_radius=2.0
    )
    b_short = fp.add_bend(
        (90.0, 20.0), (90.0, 32.0), direction="DOWN", angle_deg=45.0, inner_radius=1.5
    )
    fp.add_punch((60.0, 30.0), punch_type=PunchType.LOUVER, width=12.0, length=20.0, tool_id="L-1")

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    view = sheet.add_flat_pattern(
        fp, center=(150.0, 140.0), scale=1.0, annotate_bends=False, annotate_punches=False
    )

    ann_long = BendLineAnnotation(b_long, show_bend_extents=True, label_mode="auto", view=view)
    ann_short = BendLineAnnotation(b_short, label_mode="auto", view=view)
    assert ann_long._resolved_geometry()[4] == "inline"
    assert ann_short._resolved_geometry()[4] == "leader"
    assert "line-bend-tangent" in ann_long.to_svg()
    assert "line-bend-up" in ann_long.to_svg()
    assert "line-bend-down" in ann_short.to_svg()
    assert ann_long.bounding_box_2d() is not None
    assert ann_short.bounding_box_2d() is not None

    pm = PunchMarker(fp.punches[1], show_callout=True, view=view)
    assert "punch-marker" in pm.to_svg()
    assert pm.bounding_box_2d() is not None

    bt = BendTable(fp, position=(290.0, 200.0), sheet=sheet)
    pt_grouped = PunchTable(fp, position=(290.0, 150.0), grouped=True, sheet=sheet)
    pt_item = PunchTable(fp, position=(10.0, 10.0), grouped=False)
    assert "BEND SCHEDULE" in bt.to_svg()
    assert "bend-note-up" in bt.to_svg()
    assert "QTY" in pt_grouped.to_svg()
    assert "X (mm)" in pt_item.to_svg()


def test_builder_algebraic_parity_and_update_shape(tmp_path: Path) -> None:
    l1 = _make_l_bracket(leg1=60.0, leg2=40.0, width=50.0, t=2.0, r_in=2.0)
    l2 = _make_l_bracket(leg1=80.0, leg2=50.0, width=60.0, t=2.0, r_in=2.0)

    # Builder Mode
    with BuildDrawing(SheetSize.A3_LANDSCAPE) as builder_sheet:
        sm_builder = FlatPatternLayout(l1, k_factor="din6935")
    assert sm_builder.flat_view.view_type == ViewType.FLAT_PATTERN
    assert sm_builder.iso_view is not None
    assert len(builder_sheet.views) == 2

    # Algebraic Mode
    alg_sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    sm_alg = FlatPatternLayout(l1, k_factor="din6935")
    alg_sheet += sm_alg
    assert len(alg_sheet.views) == 2
    assert alg_sheet.title_info.scale == sm_alg.scale_str

    # FlatPatternView + update_shape
    s_upd = DrawingSheet(SheetSize.A3_LANDSCAPE)
    fp_view = FlatPatternView(l1, center=(150.0, 140.0), scale=1.0)
    s_upd += fp_view
    assert fp_view.flat_pattern is not None
    old_w = fp_view.flat_pattern.blank_width
    s_upd.update_shape(l2)
    assert fp_view.flat_pattern is not None
    assert fp_view.flat_pattern.blank_width > old_w + 20.0

    # Theme CSS isolation: plain non-sheet-metal sheet omits sheet metal CSS classes
    plain_sheet = DrawingSheet(SheetSize.A4_LANDSCAPE)
    assert ".line-bend-up" not in plain_sheet.to_svg()
    assert ".line-bend-up" in builder_sheet.to_svg(theme=Theme.DARK_BLUEPRINT)
    assert ".theme-iso-white .line-bend-down" in builder_sheet.to_svg(theme=Theme.ISO_WHITE)

    # PDF, full-sheet DXF, and 1:1 CNC flat-pattern DXF
    pdf_path = tmp_path / "sheet_metal.pdf"
    dxf_sheet_path = tmp_path / "sheet_metal.dxf"
    dxf_flat_path = tmp_path / "sheet_metal_flat.dxf"
    builder_sheet.export_pdf(str(pdf_path), theme=Theme.ISO_WHITE)
    builder_sheet.export_dxf(str(dxf_sheet_path), flat_pattern=False)
    builder_sheet.export_dxf(str(dxf_flat_path), flat_pattern=True)

    assert pdf_path.exists() and pdf_path.stat().st_size > 1000
    assert dxf_sheet_path.exists() and dxf_sheet_path.stat().st_size > 1000
    assert dxf_flat_path.exists() and dxf_flat_path.stat().st_size > 500

    doc_sheet = read_dxf(str(dxf_sheet_path))
    assert "BEND_UP" in doc_sheet.layers

    doc_flat = read_dxf(str(dxf_flat_path))
    for layer_name in ("CUT_OUTER", "BEND_UP"):
        assert layer_name in doc_flat.layers
    # Check 1:1 DXF exact blank span matches flat_pattern.blank_width
    xs: list[float] = []
    for ent in doc_flat.modelspace():
        if ent.dxftype() == "LINE":
            xs.extend([float(ent.dxf.start.x), float(ent.dxf.end.x)])
    assert max(xs) - min(xs) == pytest.approx(sm_builder.flat_pattern.blank_width, abs=1e-2)

    issues = run_sheet_lint(builder_sheet)
    assert not [i for i in issues if i.severity == "ERROR"]
