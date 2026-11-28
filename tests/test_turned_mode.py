"""Tests for Turned & Shaft Component Mode: DIN 509 undercuts, HalfDiameterDimension,
HalfSectionView, turned-part recognition, and TurnedPartLayout / auto-dimensioning.
"""

from pathlib import Path

import build123d as bd
import pytest

from build123d_techdraw import (
    Anchor,
    BuildDrawing,
    ChamferCallout,
    DIN509Spec,
    DrawingSheet,
    FrontView,
    HalfDiameterDimension,
    HalfSectionView,
    SheetSize,
    Tolerance,
    TurnedPartLayout,
    UndercutCallout,
    add_turned_part_views,
    auto_dimension_turned_view,
    get_din509_spec,
    list_din509_undercuts,
    match_din509_undercut,
    recognize_turned_part,
    recommend_din509_undercut,
    run_sheet_lint,
)


def _make_turned_shaft(
    *,
    axis: bd.Axis = bd.Axis.X,
    left_dia: float = 24.0,
    mid_dia: float = 48.0,
    right_dia: float = 32.0,
    bore_dia: float = 12.0,
    with_undercut: bool = True,
    with_chamfers: bool = True,
) -> bd.Part:
    """Build a stepped hollow revolved shaft with optional 45° chamfers and DIN 509 groove."""
    r1 = left_dia / 2.0
    r2 = mid_dia / 2.0
    r3 = right_dia / 2.0
    rb = bore_dia / 2.0

    pts: list[tuple[float, float]] = [(0.0, rb)]
    if with_chamfers:
        pts.extend([(0.0, r1 - 2.0), (2.0, r1)])
    else:
        pts.append((0.0, r1))

    if with_undercut:
        pts.extend([(27.5, r1), (27.5, r1 - 0.3), (30.0, r1 - 0.3)])
    else:
        pts.append((30.0, r1))

    pts.extend([(30.0, r2), (60.0, r2), (60.0, r3)])

    if with_chamfers:
        pts.extend([(98.0, r3), (100.0, r3 - 2.0)])
    else:
        pts.append((100.0, r3))

    pts.extend([(100.0, rb), (0.0, rb)])

    with bd.BuildPart() as bp:
        with bd.BuildSketch(bd.Plane.XZ):
            with bd.BuildLine():
                bd.Polyline(*pts)
            bd.make_face()
        bd.revolve(axis=bd.Axis.X)
    assert bp.part is not None
    part = bp.part
    if axis == bd.Axis.Z:
        part = part.rotate(bd.Axis.Y, -90.0)
    elif axis == bd.Axis.Y:
        part = part.rotate(bd.Axis.Z, 90.0)
    return part


def _make_solid_stepped_shaft() -> bd.Part:
    """Solid stepped shaft (no internal bore) revolved around Z."""
    pts = [
        (0.0, 0.0),
        (0.0, 10.0),
        (25.0, 10.0),
        (25.0, 20.0),
        (55.0, 20.0),
        (55.0, 14.0),
        (80.0, 14.0),
        (80.0, 0.0),
        (0.0, 0.0),
    ]
    with bd.BuildPart() as bp:
        with bd.BuildSketch(bd.Plane.XZ):
            with bd.BuildLine():
                bd.Polyline(*pts)
            bd.make_face()
        bd.revolve(axis=bd.Axis.X)
    assert bp.part is not None
    return bp.part.rotate(bd.Axis.Y, -90.0)


# ---------------------------------------------------------------------------
# 1. DIN 509 Undercut Database & UndercutCallout
# ---------------------------------------------------------------------------


def test_din509_database_lookup_and_recommendations() -> None:
    spec_e = get_din509_spec("E 0.8x0.3")
    assert isinstance(spec_e, DIN509Spec)
    assert spec_e.form == "E"
    assert spec_e.radius == pytest.approx(0.8)
    assert spec_e.depth == pytest.approx(0.3)
    assert spec_e.width == pytest.approx(2.5)
    assert spec_e.face_depth is None
    assert spec_e.designation == "DIN 509 - E 0.8 × 0.3"

    # Accepts full DIN prefix, unicode ×, comma decimals, and pass-through DIN509Spec
    assert get_din509_spec("DIN 509 - F 1.2 × 0.4").face_depth == pytest.approx(0.3)
    assert get_din509_spec("e 0,4 x 0,2").width == pytest.approx(2.0)
    assert get_din509_spec(spec_e) is spec_e

    # Recommended first-choice selection by diameter
    assert recommend_din509_undercut(2.5, form="E").short_code == "E 0.2 × 0.1"
    assert recommend_din509_undercut(12.0, form="E").short_code == "E 0.4 × 0.2"
    assert recommend_din509_undercut(30.0, form="E").short_code == "E 0.8 × 0.3"
    assert recommend_din509_undercut(100.0, form="F").short_code == "F 1.2 × 0.4"
    assert recommend_din509_undercut(25.0, form="H").form == "H"

    # Listing & matching
    assert len(list_din509_undercuts()) >= 24
    assert all(s.form == "F" for s in list_din509_undercuts("F"))
    matched = match_din509_undercut(0.3, width=2.5, shaft_diameter=26.0, form="E")
    assert matched is not None
    assert matched.short_code == "E 0.8 × 0.3"
    assert match_din509_undercut(9.9, form="E") is None

    # Error handling
    with pytest.raises(ValueError, match="Invalid DIN 509"):
        get_din509_spec("NOT_A_SPEC")
    with pytest.raises(ValueError, match="Unknown DIN 509 undercut size"):
        get_din509_spec("E 9.9x9.9")
    with pytest.raises(ValueError, match="positive"):
        recommend_din509_undercut(-5.0)
    with pytest.raises(ValueError, match="Unknown DIN 509 form"):
        recommend_din509_undercut(20.0, form="Z")


def test_undercut_callout_and_conical_chamfer_callout() -> None:
    part = _make_turned_shaft()
    cone_faces = [f for f in part.faces() if f.geom_type == bd.GeomType.CONE]
    assert len(cone_faces) == 2

    with (
        BuildDrawing(SheetSize.A3_LANDSCAPE) as sheet,
        FrontView(part, center=(180.0, 140.0), scale=1.0) as front,
    ):
        uc1 = UndercutCallout(
            target=(160.0, 152.0),
            spec="E 0.8x0.3",
            roughness="Ra 1.6",
            quantity=2,
        )
        uc2 = front.undercut_callout(
            target=(170.0, 152.0),
            spec="CUSTOM RELIEF",
            include_standard=False,
        )
        ch = ChamferCallout(cone_faces[0])

    assert uc1.text == "2x DIN 509 - E 0.8 × 0.3 - Ra 1.6"
    assert uc1.din509_spec is not None
    assert uc2.text == "CUSTOM RELIEF"
    assert ch.width == pytest.approx(2.0, abs=0.05)
    assert ch.angle_deg == pytest.approx(45.0, abs=0.5)
    assert "2 × 45°" in ch.text

    svg = sheet.to_svg()
    assert "DIN 509 - E 0.8 × 0.3" in svg
    assert "2 × 45°" in svg


# ---------------------------------------------------------------------------
# 2. HalfDiameterDimension (ISO 129-1 §5.2.3)
# ---------------------------------------------------------------------------


def test_half_diameter_dimension_explicit_vertical_and_horizontal() -> None:
    # Vertical half-dimension (horizontal shaft axis at y=150, top edge at y=130 -> Ø40)
    hdim_v = HalfDiameterDimension(
        feature_point=(120.0, 130.0),
        centerline_coord=150.0,
        orientation="vertical",
        offset=-12.0,
        past_centerline=5.0,
        tolerance=Tolerance.fit("h6"),
    )
    svg_v = hdim_v.to_svg()
    assert 'class="half-diameter-dim"' in svg_v
    assert "⌀40 h6" in svg_v
    # Exactly ONE arrowhead (half-dimension has no second arrowhead)
    assert svg_v.count('class="dim-arrow"') == 1
    # Line extends past centerline y=150 down to y=155
    assert 'y2="155.00"' in svg_v
    bb_v = hdim_v.bounding_box_2d()
    assert bb_v[1] <= 130.0 and bb_v[3] >= 155.0

    # Horizontal half-dimension (vertical shaft axis at x=200, right edge at x=215 -> Ø30)
    hdim_h = HalfDiameterDimension(
        feature_point=(215.0, 100.0),
        centerline_coord=200.0,
        orientation="horizontal",
        offset=-10.0,
        past_centerline=6.0,
    )
    svg_h = hdim_h.to_svg()
    assert "⌀30" in svg_h
    assert svg_h.count('class="dim-arrow"') == 1
    assert 'x2="194.00"' in svg_h
    bb_h = hdim_h.bounding_box_2d()
    assert bb_h[0] <= 194.0 and bb_h[2] >= 215.0


def test_half_diameter_dimension_topological_and_tnp_rebind() -> None:
    shaft_v1 = _make_turned_shaft(mid_dia=48.0, with_undercut=False, with_chamfers=False)
    mid_cyl = max(
        (f for f in shaft_v1.faces() if f.geom_type == bd.GeomType.CYLINDER),
        key=lambda f: float(f.radius or 0.0),
    )

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    view = sheet.add_half_section_view(
        shaft_v1,
        cutting_plane=bd.Plane.XZ,
        center=(180.0, 140.0),
        scale=1.0,
        section_half="top",
    )
    dim = view.dim_half_diameter(
        Anchor.of(mid_cyl, shape=shaft_v1),
        offset=-14.0,
        tolerance="h6",
    )
    assert dim.diameter == pytest.approx(48.0, abs=0.1)
    assert "⌀48 h6" in dim.to_svg()
    # External cylinder on top-sectioned half-section defaults to bottom (external) half
    assert dim.feature_point[1] > dim.axis_coord

    # Resize shaft mid diameter to 54 mm and re-bind via update_shape (TNP immunity)
    shaft_v2 = _make_turned_shaft(mid_dia=54.0, with_undercut=False, with_chamfers=False)
    sheet.update_shape(shaft_v2)
    assert dim.diameter == pytest.approx(54.0, abs=0.1)
    assert "⌀54 h6" in dim.to_svg()
    assert not dim.anchor_stale


# ---------------------------------------------------------------------------
# 3. HalfSectionView (ISO 128-3)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("section_half", ["top", "bottom", "left", "right"])
def test_half_section_view_builder_algebraic_and_exports(tmp_path: Path, section_half: str) -> None:
    part = _make_turned_shaft()
    plane = bd.Plane.XZ if section_half in ("top", "bottom") else bd.Plane.YZ

    with (
        BuildDrawing(SheetSize.A3_LANDSCAPE) as sheet,
        HalfSectionView(
            part,
            cutting_plane=plane,
            center=(180.0, 140.0),
            scale=1.0,
            section_half=section_half,
            view_label=f"HALF SECTION ({section_half.upper()})",
        ) as hsv,
    ):
        pass

    assert hsv.section_half == section_half
    svg = sheet.to_svg()
    assert 'class="sheet-view half-section-view"' in svg
    assert 'class="section-hatch-fill"' in svg

    if section_half == "top":
        assert hsv.width == pytest.approx(100.0, abs=1.5)
        assert hsv.height == pytest.approx(48.0, abs=1.5)
        svg_p = tmp_path / "half.svg"
        pdf_p = tmp_path / "half.pdf"
        dxf_p = tmp_path / "half.dxf"
        sheet.export_svg(str(svg_p))
        sheet.export_pdf(str(pdf_p))
        sheet.export_dxf(str(dxf_p))
        assert svg_p.stat().st_size > 0
        assert pdf_p.stat().st_size > 0
        assert dxf_p.stat().st_size > 0

    with pytest.raises(ValueError, match="section_half"):
        HalfSectionView(part, cutting_plane=bd.Plane.XZ, section_half="diagonal")


# ---------------------------------------------------------------------------
# 4. Turned-Part Feature Recognition (X, Y, Z axes & non-turned rejection)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("axis", [bd.Axis.X, bd.Axis.Y, bd.Axis.Z])
def test_recognize_turned_part_any_axis(axis: bd.Axis) -> None:
    shaft = _make_turned_shaft(axis=axis)
    info = recognize_turned_part(shaft)
    assert info is not None
    assert info.total_length == pytest.approx(100.0, abs=0.2)
    assert info.max_outer_diameter == pytest.approx(48.0, abs=0.2)
    assert info.has_internal_features is True
    assert info.is_axisymmetric is True
    assert sorted(s.diameter for s in info.external_steps) == pytest.approx([24.0, 32.0, 48.0])
    assert [b.diameter for b in info.internal_bores] == pytest.approx([12.0])
    assert len(info.chamfers) == 2
    assert all(c.width == pytest.approx(2.0, abs=0.1) for c in info.chamfers)
    assert all(c.quantity == 2 for c in info.chamfers)
    assert len(info.undercuts) == 1
    assert info.undercuts[0].din509_spec is not None
    assert info.undercuts[0].din509_spec.short_code == "E 0.8 × 0.3"


def test_recognize_turned_part_rejects_prismatic_box() -> None:
    with bd.BuildPart() as bp:
        bd.Box(80.0, 50.0, 20.0)
        bd.Hole(radius=5.0)
    assert bp.part is not None
    assert recognize_turned_part(bp.part) is None


# ---------------------------------------------------------------------------
# 5. TurnedPartLayout & auto_dimension_turned_view (Builder & Algebraic)
# ---------------------------------------------------------------------------


def test_turned_part_layout_builder_and_algebraic_modes(tmp_path: Path) -> None:
    # Shaft modeled vertically along Z -> must be laid out horizontally automatically!
    shaft_z = _make_turned_shaft(axis=bd.Axis.Z)

    # Builder mode
    with BuildDrawing(SheetSize.A3_LANDSCAPE) as sheet_b:
        layout_b = TurnedPartLayout(
            shaft_z,
            section_mode="auto",
            include_end_view=True,
            auto_dimensions=True,
            half_diameters=True,
        )

    assert layout_b.main_view.section_half == "top"
    assert layout_b.main_view.width > layout_b.main_view.height
    assert layout_b.end_view is not None
    assert any(isinstance(a, HalfDiameterDimension) for a in layout_b.main_view.annotations)
    assert any(isinstance(a, ChamferCallout) for a in layout_b.main_view.annotations)
    assert any(isinstance(a, UndercutCallout) for a in layout_b.main_view.annotations)

    lint_errors = [i for i in run_sheet_lint(sheet_b) if i.severity == "ERROR"]
    assert not lint_errors, f"Unexpected lint errors: {lint_errors}"

    svg_p = tmp_path / "turned_builder.svg"
    pdf_p = tmp_path / "turned_builder.pdf"
    dxf_p = tmp_path / "turned_builder.dxf"
    sheet_b.export_svg(str(svg_p))
    sheet_b.export_pdf(str(pdf_p))
    sheet_b.export_dxf(str(dxf_p))
    svg_txt = svg_p.read_text(encoding="utf-8")
    assert "half-diameter-dim" in svg_txt
    assert "DIN 509 - E 0.8 × 0.3" in svg_txt
    assert "2x 2 × 45°" in svg_txt
    assert pdf_p.stat().st_size > 0
    assert dxf_p.stat().st_size > 0

    # Algebraic mode with solid shaft (no internal bore -> section_mode="auto" picks external view)
    solid_shaft = _make_solid_stepped_shaft()
    sheet_a = DrawingSheet(SheetSize.A3_LANDSCAPE)
    layout_a = add_turned_part_views(
        sheet_a,
        solid_shaft,
        section_mode="auto",
        include_end_view="auto",
        auto_dimensions=False,
    )
    assert layout_a.main_view.section_half is None
    assert layout_a.end_view is None  # Purely axisymmetric solid shaft needs only 1 view
    anns = auto_dimension_turned_view(layout_a.main_view, half_diameters=True)
    assert len(anns) >= 5
    assert not [i for i in run_sheet_lint(sheet_a) if i.severity == "ERROR"]

    # Detached Algebraic directive +=
    sheet_c = DrawingSheet(SheetSize.A3_LANDSCAPE)
    sheet_c += TurnedPartLayout(solid_shaft, section_mode="full_section", include_end_view=False)
    assert len(sheet_c.views) == 1

    # Invalid shape raises clear ValueError
    with pytest.raises(ValueError, match="Could not recognize a turned"):
        add_turned_part_views(DrawingSheet(SheetSize.A3_LANDSCAPE), bd.Box(20.0, 20.0, 20.0))
