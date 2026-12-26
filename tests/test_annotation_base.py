"""Tests for the static annotation / sheet-item types that replaced runtime duck typing."""

import build123d as bd
import pytest

from build123d_techdraw import (
    AngularDimension,
    Annotation,
    BoltCircle,
    BuildDrawing,
    Centerline,
    CenterMark,
    DatumRef,
    DatumTarget,
    DatumTargetType,
    DrawingBooklet,
    DrawingSheet,
    FeatureControlFrame,
    FeatureControlFrameTier,
    GDTCharacteristic,
    GeneralNotes,
    LeaderNote,
    LinearDimension,
    OrdinateDimension,
    OrdinateDimensionSet,
    RadialDimension,
    SectionCuttingLine,
    SheetDirective,
    SheetSize,
    Table,
    TitleBlock,
    ViewType,
    add_standard_multiview,
    run_sheet_lint,
)


class _Marker(Annotation):
    """Minimal user-defined annotation."""

    def __init__(self, x: float, y: float) -> None:
        self.x = x
        self.y = y

    def to_svg(self) -> str:
        return f'<circle cx="{self.x}" cy="{self.y}" r="2" class="dim-line" fill="none"/>'

    def bounding_box_2d(self) -> tuple[float, float, float, float]:
        return (self.x - 2.0, self.y - 2.0, self.x + 2.0, self.y + 2.0)


def test_annotation_is_abstract() -> None:
    with pytest.raises(TypeError):
        Annotation()  # type: ignore[abstract]  # asserting the ABC refuses instantiation


def test_custom_annotation_on_view_registers_on_sheet_and_lints() -> None:
    sheet = DrawingSheet(SheetSize.A4_LANDSCAPE)
    view = sheet.add_view(bd.Box(20.0, 10.0, 5.0), ViewType.FRONT, center=(100.0, 100.0))
    marker = _Marker(2.0, 2.0)  # inside the sheet margin -> COLLISION_MARGIN
    view += marker

    assert marker.view is view
    assert marker in view.annotations
    assert marker in sheet.annotations
    assert marker.to_svg() in sheet.to_svg()
    assert any(i.element is marker and i.code == "COLLISION_MARGIN" for i in run_sheet_lint(sheet))


def test_view_add_rejects_non_annotations() -> None:
    sheet = DrawingSheet()
    view = sheet.add_view(bd.Box(20.0, 10.0, 5.0))
    with pytest.raises(TypeError):
        view.add(42)  # type: ignore[arg-type]  # asserting the runtime guard
    with pytest.raises(TypeError):
        sheet.add("not an annotation")  # type: ignore[arg-type]  # asserting the runtime guard


def test_bounding_boxes_match_linter_conventions() -> None:
    h = LinearDimension(start=(10.0, 20.0), end=(50.0, 20.0), offset=8.0, dim_type="horizontal")
    assert h.bounding_box_2d() == (10.0, 24.5, 50.0, 30.0)
    v = LinearDimension(start=(10.0, 20.0), end=(10.0, 60.0), offset=-8.0, dim_type="vertical")
    assert v.bounding_box_2d() == (-1.5, 20.0, 4.0, 60.0)

    note = LeaderNote("NOTE", target=(100.0, 100.0), elbow_offset=(10.0, -5.0), shelf_length=20.0)
    assert note.bounding_box_2d() == (100.0, 91.0, 130.0, 104.0)

    cm = CenterMark(center=(50.0, 50.0), size=10.0)
    assert cm.bounding_box_2d() == (45.0, 45.0, 55.0, 55.0)

    fcf = FeatureControlFrame(GDTCharacteristic.FLATNESS, "0.05", position=(30.0, 40.0))
    assert fcf.bounding_box_2d() == (30.0, 40.0, 51.0, 40.0 + fcf.frame_height)

    fcf_full = FeatureControlFrame(
        GDTCharacteristic.POSITION,
        "⌀0.05 Ⓜ",
        datum_refs=["A", "B", "C"],
        position=(30.0, 40.0),
    )
    assert fcf_full.bounding_box_2d() == pytest.approx(
        (30.0, 40.0, 30.0 + 7.0 + (7 * 2.2 + 4.0) + 21.0, 40.0 + fcf_full.frame_height)
    )

    fcf_composite = FeatureControlFrame(
        tiers=[
            FeatureControlFrameTier(
                GDTCharacteristic.POSITION, "⌀0.5 Ⓜ", (DatumRef(("A", "B"), ("Ⓜ",)), "C")
            ),
            FeatureControlFrameTier(GDTCharacteristic.POSITION, "⌀0.1", ("A",)),
        ],
        composite=True,
        position=(30.0, 40.0),
    )
    comp_layout = fcf_composite.frame_layout()
    assert fcf_composite.bounding_box_2d() == pytest.approx(
        (30.0, 40.0, 30.0 + comp_layout.total_w, 40.0 + 2.0 * fcf_composite.frame_height)
    )

    dt = DatumTarget(
        label="A1",
        target=(50.0, 60.0),
        target_type=DatumTargetType.CIRCLE,
        area_text="⌀5",
        position=(70.0, 45.0),
    )
    r = dt.radius()
    assert dt.bounding_box_2d() == pytest.approx((50.0 - 0.7, 45.0 - r, 70.0 + r, 60.0 + 0.7))

    table = Table(headers=["A"], rows=[["1"]], position=(5.0, 6.0))
    assert table.bounding_box_2d() == (5.0, 6.0, 5.0 + table.width, 6.0 + table.height)


def test_remaining_annotation_bounding_boxes() -> None:
    """Verify bounding_box_2d() for Radial, Angular, Ordinate, SectionCuttingLine, Centerline, BoltCircle."""
    # RadialDimension (right and left shelf directions)
    rad_r = RadialDimension(center=(100.0, 100.0), radius=20.0, angle_deg=0.0, shelf_length=12.0)
    assert rad_r.bounding_box_2d() == pytest.approx((120.0, 95.6, 142.0, 100.0))
    rad_l = RadialDimension(
        center=(100.0, 100.0), radius=20.0, angle_deg=180.0, shelf_length=8.0, text="R20 H7"
    )
    assert rad_l.bounding_box_2d()[0] < 70.0 - 8.0
    assert rad_l.bounding_box_2d()[2] == pytest.approx(80.0)

    # AngularDimension sweeping across 90 deg and 180 deg cardinal extrema
    ang = AngularDimension(
        apex=(100.0, 100.0), radius=25.0, start_angle_deg=45.0, end_angle_deg=225.0
    )
    ang_bb = ang.bounding_box_2d()
    assert ang_bb[0] <= 75.0  # 180 deg cardinal point (100 - 25)
    assert ang_bb[1] <= 75.0  # 90 deg cardinal point (100 - 25)
    assert ang_bb[2] >= 100.0  # apex
    assert ang_bb[3] >= 100.0 + 27.0 * (2**0.5) / 2.0 - 0.1  # 225 deg extension

    # OrdinateDimension (horizontal and vertical with jog)
    ord_h = OrdinateDimension(
        target=(120.0, 80.0),
        datum_coord=100.0,
        direction="horizontal",
        extension_length=12.0,
        jog=4.0,
    )
    assert ord_h.bounding_box_2d() == pytest.approx((120.0, 63.6, 125.92, 80.0))
    ord_v = OrdinateDimension(
        target=(80.0, 120.0),
        datum_coord=100.0,
        direction="vertical",
        extension_length=12.0,
        jog=-3.0,
    )
    assert ord_v.bounding_box_2d() == pytest.approx((62.66, 114.8, 80.0, 120.0))

    # OrdinateDimensionSet on a SheetView + empty coordinates -> None
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    view = sheet.add_view(bd.Box(60.0, 40.0, 10.0), ViewType.FRONT, center=(150.0, 150.0))
    ord_set_x = OrdinateDimensionSet(
        datum_origin=(-30.0, -20.0),
        direction="X",
        coordinates=[0.0, 3.0, 60.0],
        baseline_offset=-16.0,
        jog=True,
        view=view,
    )
    os_bb = ord_set_x.bounding_box_2d()
    assert os_bb is not None
    assert os_bb[0] <= view.min_x and os_bb[2] >= view.max_x
    assert os_bb[1] < view.min_y - 16.0 and os_bb[3] == pytest.approx(view.min_y)

    ord_empty = OrdinateDimensionSet(coordinates=[], view=view)
    assert ord_empty.bounding_box_2d() is None

    # SectionCuttingLine (stepped cut with arrows and labels)
    sec = SectionCuttingLine(
        points=[(60.0, 140.0), (100.0, 140.0), (100.0, 160.0), (140.0, 160.0)],
        label="A",
        arrow_dir="up",
    )
    sec_bb = sec.bounding_box_2d()
    assert sec_bb is not None
    assert sec_bb[0] < 60.0 and sec_bb[2] > 140.0
    assert sec_bb[1] == pytest.approx(139.6)
    assert sec_bb[3] > 160.0 + 9.5

    # Centerline (non-zero and zero-length)
    cl = Centerline(start=(40.0, 90.0), end=(120.0, 90.0))
    assert cl.bounding_box_2d() == (40.0, 90.0, 120.0, 90.0)
    cl_zero = Centerline(start=(40.0, 90.0), end=(40.0, 90.0))
    assert cl_zero.bounding_box_2d() == (40.0, 90.0, 40.0, 90.0)

    # BoltCircle (with and without hole crosshairs)
    bc_plain = BoltCircle(center=(100.0, 100.0), diameter=60.0, num_holes=0)
    assert bc_plain.bounding_box_2d() == (70.0, 70.0, 130.0, 130.0)
    bc_holes = BoltCircle(
        center=(100.0, 100.0), diameter=60.0, num_holes=4, start_angle_deg=0.0, hole_cross_size=4.0
    )
    assert bc_holes.bounding_box_2d() == pytest.approx((68.0, 68.0, 132.0, 132.0))


def test_sheet_directives_apply_to_sheet() -> None:
    sheet = DrawingSheet()
    title = TitleBlock(title="BRACKET", drawing_no="DWG-042")
    notes = GeneralNotes(["1. NOTE"])
    assert isinstance(title, SheetDirective)
    sheet += [title, notes]
    assert sheet.title_info.drawing_title == "BRACKET"
    assert sheet.title_info.drawing_no == "DWG-042"
    assert sheet.notes == ["1. NOTE"]

    layout = add_standard_multiview(DrawingSheet(), bd.Box(30.0, 20.0, 10.0))
    target = DrawingSheet()
    target += layout
    assert set(target.views) == set(layout.views.values())


def test_build_drawing_is_a_drawing_sheet() -> None:
    with BuildDrawing(SheetSize.A4_LANDSCAPE, title="PLATE") as dwg:
        pass
    assert isinstance(dwg, DrawingSheet)
    assert dwg.title_info.drawing_title == "PLATE"
    booklet = DrawingBooklet(sheets=[dwg])
    assert booklet.sheets == [dwg]
