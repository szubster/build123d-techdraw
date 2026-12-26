"""Unit tests for GD&T frames, datum tags, surface finish, centerlines, and callouts."""

from pathlib import Path

import build123d as bd
import pytest
from ezdxf.filemanagement import readfile as read_dxf

from build123d_techdraw.annotations.callouts import (
    BOMBalloon,
    LeaderNote,
    SectionCuttingLine,
)
from build123d_techdraw.annotations.centerlines import (
    BoltCircle,
    Centerline,
    CenterMark,
)
from build123d_techdraw.annotations.gdt import (
    DatumFeatureSymbol,
    DatumRef,
    DatumTarget,
    DatumTargetType,
    FeatureControlFrame,
    FeatureControlFrameTier,
    GDTCharacteristic,
)
from build123d_techdraw.annotations.surface import (
    MaterialRemoval,
    SurfaceFinishSymbol,
)
from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.core.view import ViewType


def test_gdt_feature_control_frames() -> None:
    # Position with 3 datums
    fcf = FeatureControlFrame(
        position=(50.0, 50.0),
        characteristic=GDTCharacteristic.POSITION,
        tolerance_value="⌀0.05 Ⓜ",
        datum_a="A",
        datum_b="B",
        datum_c="C",
    )
    svg = fcf.to_svg()
    assert "⌖" in svg
    assert "⌀0.05 Ⓜ" in svg
    assert "A" in svg
    assert "B" in svg
    assert "C" in svg

    # Perpendicularity
    fcf_perp = FeatureControlFrame(
        position=(100.0, 50.0),
        characteristic=GDTCharacteristic.PERPENDICULARITY,
        tolerance_value="0.02",
        datum_a="A",
    )
    svg_perp = fcf_perp.to_svg()
    assert "⟂" in svg_perp
    assert "0.02" in svg_perp


def test_fcf_leader_target() -> None:
    fcf = FeatureControlFrame(
        position=(50.0, 50.0),
        characteristic=GDTCharacteristic.FLATNESS,
        tolerance_value="0.05",
        leader_target=(30.0, 60.0),
    )
    svg = fcf.to_svg()
    assert 'class="dim-arrow"' in svg
    assert 'class="dim-line"' in svg
    assert "⏥" in svg


def test_datum_feature_symbols() -> None:
    for direction in ["up", "down", "left", "right"]:
        sym = DatumFeatureSymbol(target=(60.0, 60.0), label="B", direction=direction)
        svg = sym.to_svg()
        assert 'class="datum-symbol"' in svg
        assert "B" in svg


def test_datum_ref_formatting() -> None:
    assert DatumRef("A").formatted() == "A"
    assert DatumRef("A", ("Ⓜ",)).formatted() == "A Ⓜ"
    assert DatumRef(("A", "B")).formatted() == "A-B"
    assert DatumRef(("A", "B"), ("Ⓛ",)).formatted() == "A-B Ⓛ"
    nested = DatumRef((DatumRef("A", ("Ⓜ",)), DatumRef("B", ("Ⓛ",))))
    assert nested.formatted() == "A Ⓜ-B Ⓛ"


def test_fcf_unlimited_datums_compound_and_modifiers() -> None:
    refs: list[str | DatumRef] = [
        DatumRef(("A", "B"), ("Ⓜ",)),
        DatumRef("C", ("Ⓛ",)),
        "D",
        "E",
    ]
    fcf = FeatureControlFrame(
        characteristic=GDTCharacteristic.POSITION,
        tolerance_value="⌀0.1 Ⓜ",
        datum_refs=refs,
        position=(20.0, 30.0),
    )
    assert fcf.datum_refs == ("A-B Ⓜ", "C Ⓛ", "D", "E")
    layout = fcf.frame_layout()
    assert len(layout.tier_datums[0]) == 4
    # Compound/modified cells grow beyond the 7.0 mm minimum; plain cells stay 7.0 mm.
    assert layout.tier_datum_widths[0][0] > 7.0
    assert layout.tier_datum_widths[0][1] > 7.0
    assert layout.tier_datum_widths[0][2] == 7.0
    assert layout.tier_datum_widths[0][3] == 7.0
    svg = fcf.to_svg()
    for label in ("A-B Ⓜ", "C Ⓛ", "D", "E"):
        assert label in svg


def test_fcf_composite_and_stacked_multi_tier() -> None:
    composite = FeatureControlFrame(
        tiers=[
            FeatureControlFrameTier(
                GDTCharacteristic.POSITION, "⌀0.5 Ⓜ", (DatumRef(("A", "B")), "C")
            ),
            FeatureControlFrameTier(GDTCharacteristic.POSITION, "⌀0.1 Ⓜ", ("A",)),
        ],
        composite=True,
        position=(40.0, 50.0),
        leader_target=(20.0, 56.0),
    )
    layout = composite.frame_layout()
    assert layout.total_h == pytest.approx(2.0 * composite.frame_height)
    assert layout.tier_widths[0] > layout.tier_widths[1]
    assert layout.total_w == pytest.approx(layout.tier_widths[0])
    svg = composite.to_svg()
    # Composite shares ONE characteristic glyph across both rows.
    assert svg.count(GDTCharacteristic.POSITION.value) == 1
    assert 'height="12.00"' in svg
    assert "⌀0.5 Ⓜ" in svg
    assert "⌀0.1 Ⓜ" in svg
    assert "A-B" in svg

    stacked = FeatureControlFrame(
        tiers=[
            FeatureControlFrameTier(GDTCharacteristic.POSITION, "⌀0.2 Ⓜ", ("A", "B")),
            FeatureControlFrameTier(GDTCharacteristic.PERPENDICULARITY, "⌀0.05", ("A",)),
        ],
        composite=False,
        position=(40.0, 80.0),
        leader_target=(120.0, 83.0),
    )
    stacked_svg = stacked.to_svg()
    assert GDTCharacteristic.POSITION.value in stacked_svg
    assert GDTCharacteristic.PERPENDICULARITY.value in stacked_svg
    assert stacked_svg.count('class="tb-title"') == 2

    with pytest.raises(ValueError, match="at least one tier"):
        FeatureControlFrame(tiers=[])
    with pytest.raises(ValueError, match="same GDTCharacteristic"):
        FeatureControlFrame(
            tiers=[
                FeatureControlFrameTier(GDTCharacteristic.POSITION, "⌀0.2", ("A",)),
                FeatureControlFrameTier(GDTCharacteristic.PERPENDICULARITY, "0.05", ("A",)),
            ],
            composite=True,
        )


def test_datum_target_rendering_and_topological_binding() -> None:
    assert DatumTarget.format_area_text(DatumTargetType.CIRCLE, 5.0) == "⌀5"
    assert DatumTarget.format_area_text(DatumTargetType.RECTANGLE, 8.0, 4.0) == "8×4"
    assert DatumTarget.format_area_text(DatumTargetType.LINE, 10.0) == "10"
    assert DatumTarget.format_area_text(DatumTargetType.POINT) is None

    pt_target = DatumTarget(
        label="A1",
        target=(50.0, 60.0),
        target_type=DatumTargetType.POINT,
        leader_offset=(15.0, -12.0),
    )
    svg_pt = pt_target.to_svg()
    assert 'class="datum-target"' in svg_pt
    assert 'class="dim-arrow"' in svg_pt
    assert ">A1<" in svg_pt

    area_target = DatumTarget(
        label="A2",
        target=(80.0, 60.0),
        target_type=DatumTargetType.CIRCLE,
        area_text="⌀5",
        position=(100.0, 45.0),
    )
    svg_area = area_target.to_svg()
    assert 'class="datum-target"' in svg_area
    assert ">⌀5<" in svg_area
    assert ">A2<" in svg_area
    assert 'r="0.70"' in svg_area

    # Wide area label expands circle radius rather than clipping.
    wide = DatumTarget(label="A3", area_text="12.5×6.5", position=(50.0, 50.0))
    assert wide.radius() > area_target.radius()

    # Topological binding + rebind on SheetView
    box = bd.Box(40, 30, 20)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    view = sheet.add_view(box, ViewType.FRONT, center=(120.0, 120.0), scale=1.0)
    bound = DatumTarget(
        label="B1",
        target=box.faces().sort_by(bd.Axis.Z)[0],
        target_type=DatumTargetType.RECTANGLE,
        area_text="8×4",
        view=view,
    )
    assert bound.resolved
    assert bound.target_point is not None
    old_pt = bound.target_point
    view.locate((160.0, 120.0))
    assert bound.target_point is not None
    assert bound.target_point[0] == pytest.approx(old_pt[0] + 40.0, abs=1e-3)

    with pytest.raises(ValueError, match="empty"):
        DatumTarget(label="   ", position=(10.0, 10.0))
    with pytest.raises(ValueError, match="positive"):
        DatumTarget(label="A1", diameter=0.0, position=(10.0, 10.0))


def test_composite_fcf_and_datum_target_sheet_export(tmp_path: Path) -> None:
    from build123d_techdraw.layout.linter import run_sheet_lint

    sheet = DrawingSheet(SheetSize.A4_LANDSCAPE)
    sheet.annotations.extend(
        [
            FeatureControlFrame(
                tiers=[
                    FeatureControlFrameTier(
                        GDTCharacteristic.POSITION,
                        "⌀0.5 Ⓜ",
                        (DatumRef(("A", "B"), ("Ⓜ",)), DatumRef("C", ("Ⓛ",)), "D", "E"),
                    ),
                    FeatureControlFrameTier(GDTCharacteristic.POSITION, "⌀0.1 Ⓜ", ("A",)),
                ],
                composite=True,
                position=(45.0, 40.0),
                leader_target=(28.0, 46.0),
            ),
            DatumTarget(
                label="A1",
                target=(45.0, 90.0),
                target_type=DatumTargetType.POINT,
                position=(65.0, 80.0),
            ),
            DatumTarget(
                label="A2",
                target=(95.0, 90.0),
                target_type=DatumTargetType.CIRCLE,
                area_text="⌀5",
                position=(115.0, 80.0),
            ),
        ]
    )
    assert run_sheet_lint(sheet) == []

    svg = sheet.to_svg()
    assert 'class="gdt-fcf"' in svg
    assert 'class="datum-target"' in svg

    pdf_path = tmp_path / "gdt.pdf"
    sheet.export_pdf(str(pdf_path))
    assert pdf_path.read_bytes().startswith(b"%PDF")

    dxf_path = tmp_path / "gdt.dxf"
    sheet.export_dxf(str(dxf_path))
    dxf_doc = read_dxf(str(dxf_path))
    assert "ANNOTATIONS" in dxf_doc.layers


def test_surface_finish_symbols() -> None:
    sym_req = SurfaceFinishSymbol(
        position=(80.0, 80.0),
        ra_value="Ra 1.6",
        material_removal=MaterialRemoval.REQUIRED,
        process="GROUND",
    )
    svg_req = sym_req.to_svg()
    assert "Ra 1.6" in svg_req
    assert "GROUND" in svg_req
    assert 'class="surface-finish-symbol"' in svg_req

    sym_proh = SurfaceFinishSymbol(
        position=(120.0, 80.0),
        ra_value="Ra 3.2",
        material_removal=MaterialRemoval.PROHIBITED,
    )
    svg_proh = sym_proh.to_svg()
    assert "Ra 3.2" in svg_proh
    assert "<circle" in svg_proh


def test_centerlines_and_bolt_circles() -> None:
    cl = Centerline(start=(10.0, 10.0), end=(50.0, 10.0))
    assert 'class="line-center"' in cl.to_svg()

    cm = CenterMark(center=(40.0, 40.0), size=8.0)
    assert 'class="centermark"' in cm.to_svg()

    bc = BoltCircle(center=(100.0, 100.0), diameter=60.0, num_holes=6)
    svg_bc = bc.to_svg()
    assert 'class="bolt-circle"' in svg_bc
    assert svg_bc.count("<line") == 12  # 6 holes * 2 lines per hole cross


def test_callouts_and_balloons() -> None:
    # Leader note with dot terminator
    note_dot = LeaderNote(
        target=(50.0, 50.0),
        lines=["2x M6x1.0 THRU", "C'BORE ⌀10.5 x 6 DEEP"],
        terminator="dot",
    )
    svg_dot = note_dot.to_svg()
    assert "2x M6x1.0 THRU" in svg_dot
    assert "leader-dot" in svg_dot

    # Leader note with arrow terminator
    note_arr = LeaderNote(
        target=(80.0, 80.0),
        lines=["DATUM TARGET"],
        terminator="arrow",
    )
    svg_arr = note_arr.to_svg()
    assert 'class="dim-arrow"' in svg_arr

    # BOM balloon
    balloon = BOMBalloon(item_no=3, target=(40.0, 40.0), balloon_center=(60.0, 25.0))
    svg_b = balloon.to_svg()
    assert 'class="bom-balloon"' in svg_b
    assert ">3<" in svg_b

    # Section cutting line
    cut = SectionCuttingLine(points=[(30.0, 100.0), (120.0, 100.0)], label="B", arrow_dir="up")
    svg_cut = cut.to_svg()
    assert 'class="section-cutting-plane"' in svg_cut
    assert ">B<" in svg_cut


def test_view_anchored_annotations_integration() -> None:
    part = bd.Cylinder(radius=25.0, height=30.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    view = sheet.add_view(part, view_type=ViewType.FRONT, center=(150.0, 150.0), scale=1.0)

    # Attach annotations via view methods
    view.centermark(0.0, 0.0)
    view.centerline_horizontal(0.0)
    view.centerline_vertical(0.0)
    view.bolt_circle((0.0, 0.0), diameter_model=35.0, num_holes=4)
    view.leader(12.0, 10.0, "CHAMFER 1.0 x 45°")
    view.balloon(1, -20.0, 0.0, 100.0, 120.0)
    view.add_gdt_frame(0.0, -20.0, GDTCharacteristic.POSITION, "⌀0.02", datum_a="A")
    view.add_datum_symbol(0.0, -15.0, label="A")
    view.add_surface_finish(15.0, 15.0, ra_value="Ra 0.8")

    assert len(sheet.annotations) == 9

    svg = sheet.to_svg()
    assert "CHAMFER 1.0 x 45°" in svg
    assert "Ra 0.8" in svg
    assert "⌀0.02" in svg
    assert 'class="centermark"' in svg
    assert 'class="bolt-circle"' in svg


def test_projection_cone_symbols() -> None:
    from build123d_techdraw.annotations.symbols import render_projection_cone_svg

    svg_third = render_projection_cone_svg((100.0, 100.0), third_angle=True)
    assert 'class="projection-symbol"' in svg_third
    assert "<polygon" in svg_third

    svg_first = render_projection_cone_svg((100.0, 100.0), third_angle=False)
    assert 'class="projection-symbol"' in svg_first
    assert "<polygon" in svg_first

    # Same geometry as the title block symbol; default is ISO first-angle.
    assert render_projection_cone_svg((100.0, 100.0)) == svg_first
    assert 'points="-8,-7 0,-4 0,4 -8,7"' in svg_third
    assert '<circle cx="8"' in svg_third
    assert 'points="0,-7 8,-4 8,4 0,7"' in svg_first
    assert '<circle cx="-8"' in svg_first


def test_sheet_direct_annotation_methods() -> None:
    sheet = DrawingSheet(sheet_size=SheetSize.A4_PORTRAIT)
    sheet.add_dimension((20.0, 30.0), (80.0, 30.0), offset=10.0)
    sheet.add_radial_dimension((50.0, 50.0), radius=15.0)
    sheet.add_diameter_dimension((50.0, 50.0), diameter=30.0)
    sheet.add_centerline((10.0, 50.0), (90.0, 50.0))
    sheet.add_centermark((50.0, 50.0))
    sheet.add_bolt_circle((50.0, 50.0), diameter=40.0, num_holes=4)
    sheet.add_leader((50.0, 50.0), ["NOTE 1"])
    sheet.add_balloon(1, target=(50.0, 50.0), balloon_center=(70.0, 40.0))
    sheet.add_gdt_frame((50.0, 60.0), GDTCharacteristic.FLATNESS, "0.01")
    sheet.add_datum_symbol((50.0, 70.0), label="A")
    sheet.add_surface_finish((50.0, 80.0), ra_value="Ra 1.6")
    sheet.add_section_cut([(20.0, 100.0), (80.0, 100.0)], label="A")

    assert len(sheet.annotations) == 12
    svg = sheet.to_svg()
    assert "NOTE 1" in svg
    assert "Ra 1.6" in svg
    assert "0.01" in svg
