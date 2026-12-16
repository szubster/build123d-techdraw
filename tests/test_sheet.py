"""Unit tests for DrawingSheet, SheetSize, ISO 5457 borders, and title blocks."""

from pathlib import Path

import pytest

from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.core.title_block import TitleBlockInfo


def test_sheet_sizes() -> None:
    assert SheetSize.A4_LANDSCAPE.width == 297.0
    assert SheetSize.A4_LANDSCAPE.height == 210.0
    assert SheetSize.A4_PORTRAIT.width == 210.0
    assert SheetSize.A4_PORTRAIT.height == 297.0
    assert SheetSize.A3_LANDSCAPE.width == 420.0
    assert SheetSize.A3_LANDSCAPE.height == 297.0
    assert SheetSize.A2_LANDSCAPE.width == 594.0
    assert SheetSize.A1_LANDSCAPE.width == 841.0
    assert SheetSize.A0_LANDSCAPE.width == 1189.0


def test_sheet_initialization_and_borders() -> None:
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    assert sheet.width_mm == 420.0
    assert sheet.height_mm == 297.0

    border_svg = sheet.render_border_and_grid()
    assert 'class="sheet-bg"' in border_svg
    assert 'class="border-main"' in border_svg
    assert 'class="grid-ticks"' in border_svg
    assert 'class="zone-labels"' in border_svg


def test_sheet_title_block_and_tables() -> None:
    title_info = TitleBlockInfo(
        drawing_title="CYLINDER BASEPLATE ASSEMBLY",
        drawing_no="DWG-042",
        author="TEST ENG",
        third_angle=True,
    )
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE, title_info=title_info)
    sheet.add_bom_item(1, 4, "M5-16", "ISO 4762 Socket Head Screw", "A2 Stainless")
    sheet.add_revision("B", "ADD MOUNTING HOLES", "2026-11-06", "SZ")
    sheet.set_notes(["1. NOTE ONE", "2. NOTE TWO"])

    svg = sheet.to_svg()
    assert "CYLINDER BASEPLATE ASSEMBLY" in svg
    assert "DWG-042" in svg
    assert "TEST ENG" in svg
    assert "M5-16" in svg
    assert "ADD MOUNTING HOLES" in svg
    assert "NOTE ONE" in svg
    assert "PROJECTION" in svg


def test_custom_size_and_first_angle() -> None:
    title_info = TitleBlockInfo(
        drawing_title="A VERY LONG PART TITLE THAT TRIGGERS TITLE WRAPPING LOGIC",
        drawing_no="DWG-099",
        third_angle=False,
    )
    sheet = DrawingSheet(custom_size=(500.0, 350.0), title_info=title_info)
    assert sheet.width_mm == 500.0
    assert sheet.height_mm == 350.0
    svg = sheet.to_svg()
    assert "DWG-099" in svg


def test_set_title_block_and_exports(tmp_path: Path) -> None:
    import build123d as bd

    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet.set_title_block(
        title="WIDGET BRACKET",
        drawing_number="WB-001",
        sheet_num=1,
        num_sheets=3,
        scale="1:2",
        rev="REV C",
        date="2026-11-06",
        material="AL 6061",
        finish="ANODIZED",
        author="DEV",
        project="PROJECT X",
        status="RELEASED",
        units="INCHES",
        third_angle=True,
    )
    assert sheet.title_info.drawing_title == "WIDGET BRACKET"
    assert sheet.title_info.drawing_no == "WB-001"
    assert sheet.title_info.sheet_no == "1 OF 3"
    assert sheet.title_info.scale == "1:2"
    assert sheet.title_info.rev == "REV C"

    # Test export_dxf without views
    dxf_empty = str(tmp_path / "empty.dxf")
    sheet.export_dxf(dxf_empty)
    assert (tmp_path / "empty.dxf").exists()

    # Add a view with shape and test export_dxf
    box = bd.Box(20.0, 10.0, 5.0)
    sheet.add_view(box, center=(100.0, 100.0))
    dxf_with_view = str(tmp_path / "part.dxf")
    sheet.export_dxf(dxf_with_view)
    assert (tmp_path / "part.dxf").exists()


def test_theme_print_and_html_steering() -> None:
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    svg_print = sheet.to_svg(theme="print")
    assert 'class="theme-iso-white"' in svg_print
    # No inline UI buttons or scripts inside clean CAD SVG output
    assert "theme-switcher-btn" not in svg_print
    assert "<script" not in svg_print
    # Styles support steering from external HTML/JS
    assert ".theme-dark-blueprint" in svg_print
    assert ".theme-iso-white" in svg_print

    svg_dark = sheet.to_svg(theme="dark_blueprint")
    assert 'class="theme-dark-blueprint"' in svg_dark
    assert "theme-switcher-btn" not in svg_dark
    assert "<script" not in svg_dark


def _projection_symbol_geometry(svg: str) -> tuple[float, float, float]:
    """Return (large-end x, small-end x, end-view circle cx) of an ISO 5456-2 symbol."""
    import re

    pts_match = re.search(r'<polygon points="([^"]+)"', svg)
    assert pts_match is not None
    pts = [tuple(float(c) for c in p.split(",")) for p in pts_match.group(1).split()]
    large_x = {x for x, y in pts if abs(y) == 7.0}
    small_x = {x for x, y in pts if abs(y) == 4.0}
    assert len(large_x) == 1 and len(small_x) == 1
    circle_cx = {float(c) for c in re.findall(r'<circle cx="([-\d.]+)" cy="0" r="[47]"', svg)}
    assert len(circle_cx) == 1
    return large_x.pop(), small_x.pop(), circle_cx.pop()


def test_iso_projection_symbols() -> None:
    from build123d_techdraw.core.title_block import render_title_block_svg

    # ISO 5456-2: the truncated cone is drawn with its large end on the left. Its end
    # view (two visible circles) is the view from the small end.
    # Third angle (method A): end view placed on the side it is seen from -> circles right.
    ti_third = TitleBlockInfo(drawing_title="TITLE", drawing_no="DWG-001", third_angle=True)
    svg_third = render_title_block_svg(ti_third, 100.0, 100.0)
    large_x, small_x, circle_cx = _projection_symbol_geometry(svg_third)
    assert large_x < small_x < circle_cx
    assert 'stroke-dasharray="8,1.5,1.5,1.5"' in svg_third

    # First angle (method E, ISO default): end view placed opposite -> circles left.
    ti_first = TitleBlockInfo(drawing_title="TITLE", drawing_no="DWG-001", third_angle=False)
    svg_first = render_title_block_svg(ti_first, 100.0, 100.0)
    large_x, small_x, circle_cx = _projection_symbol_geometry(svg_first)
    assert circle_cx < large_x < small_x


def test_title_block_defaults_to_iso_first_angle() -> None:
    assert TitleBlockInfo(drawing_title="T", drawing_no="D").third_angle is False
    assert DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE).title_info.third_angle is False


def test_default_revision_row_alone() -> None:
    sheet = DrawingSheet()
    assert len(sheet.revision_rows) == 1
    row = sheet.revision_rows[0]
    assert row.rev == "A"
    assert row.description == "INITIAL ENGINEERING RELEASE"
    assert row.approved_by == "APPROVED"
    assert "INITIAL ENGINEERING RELEASE" in sheet.to_svg()


def test_first_explicit_revision_replaces_default() -> None:
    sheet = DrawingSheet()
    sheet.add_revision("A", "INITIAL ENGINEERING RELEASE", "2026-11-01", "SZ")
    assert len(sheet.revision_rows) == 1
    assert sheet.revision_rows[0].approved_by == "SZ"
    assert sheet.to_svg().count("INITIAL ENGINEERING RELEASE") == 1

    other = DrawingSheet()
    other.add_revision("B", "ADD MOUNTING HOLES", "2026-11-06", "SZ")
    assert [r.rev for r in other.revision_rows] == ["B"]


def test_multiple_explicit_revisions_are_kept() -> None:
    sheet = DrawingSheet()
    sheet.add_revision("A", "INITIAL ENGINEERING RELEASE", "2026-11-01", "SZ")
    sheet.add_revision("B", "ADD MOUNTING HOLES", "2026-11-06", "SZ")
    sheet.add_revision("A", "DUPLICATE LETTER IS KEPT", "2026-11-07", "SZ")
    assert [r.rev for r in sheet.revision_rows] == ["A", "B", "A"]
    assert [r.description for r in sheet.revision_rows] == [
        "INITIAL ENGINEERING RELEASE",
        "ADD MOUNTING HOLES",
        "DUPLICATE LETTER IS KEPT",
    ]


def test_top_right_bom_clears_multirow_revision_table() -> None:
    """Top-right BOM sits cleanly below multi-row revision tables in both SVG and SDF bounds."""
    import re

    from build123d_techdraw.core.chrome import bom_table_bbox, revision_table_bbox
    from build123d_techdraw.core.title_block import BOMItem

    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet.bom_position = "top_right"
    sheet.add_revision("A", "INITIAL RELEASE", "2026-11-01", "SZ")
    sheet.add_revision("B", "ADD CHAMFERS", "2026-11-05", "SZ")
    sheet.add_revision("C", "TIGHTEN TOLERANCE", "2026-11-10", "SZ")
    sheet.bom_items.append(
        BOMItem(
            item_no=1,
            qty=1,
            part_no="BRK-001",
            description="BRACKET",
            material="AL6061",
        )
    )

    rev_bbox = revision_table_bbox(sheet)
    bom_bbox = bom_table_bbox(sheet)
    assert rev_bbox is not None and bom_bbox is not None
    assert bom_bbox[1] > rev_bbox[3]

    svg = sheet.to_svg()
    match = re.search(r'<g class="bom-table" transform="translate\([^,]+,\s*([0-9.]+)\)">', svg)
    assert match is not None
    svg_bom_y = float(match.group(1))
    assert svg_bom_y > rev_bbox[3]
    assert svg_bom_y == bom_bbox[1]


def test_chrome_bounds_single_source_alignment() -> None:
    """core.chrome bounds match inspect_layout(), rendered SVG BOM/extra-field positions, and SDF."""
    import re

    from build123d_techdraw.core.chrome import (
        bom_table_bbox,
        chrome_bboxes,
        notes_bbox,
        revision_table_bbox,
        title_block_bbox,
    )
    from build123d_techdraw.core.title_block import BOMItem

    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE, margin=8.0)
    sheet.set_title_block(
        title="CHROME BOUNDS",
        drawing_no="CHR-01",
        fields={"HEAT_TREAT": "T6", "COATING": "ANODIZE", "CLASS": "A", "SPEC": "ISO 2768"},
    )
    sheet.notes = ["1. FIRST NOTE.", "2. SECOND NOTE."]
    sheet.bom_items.append(
        BOMItem(item_no=1, qty=2, part_no="P-01", description="BOLT", material="A2")
    )

    tb_bb = title_block_bbox(sheet)
    assert tb_bb is not None
    # 4 extra fields -> 2 rows of 7.0 mm above 36.0 mm base = 50.0 mm tall, 145.0 mm wide
    assert tb_bb == pytest.approx((420.0 - 8.0 - 145.0, 297.0 - 8.0 - 50.0, 412.0, 289.0))
    assert sheet.inspect_layout()["title_block_bounds"] == [round(v, 2) for v in tb_bb]

    bom_bb = bom_table_bbox(sheet)
    assert bom_bb is not None
    svg = sheet.to_svg()
    match = re.search(r'<g class="bom-table" transform="translate\([^,]+,\s*([0-9.]+)\)">', svg)
    assert match is not None
    assert float(match.group(1)) == pytest.approx(bom_bb[1])

    assert revision_table_bbox(sheet) is not None
    assert notes_bbox(sheet) is not None
    assert len(chrome_bboxes(sheet)) == 4
    assert len(chrome_bboxes(sheet, include_notes=False)) == 3


def test_sheet_size_tuple_and_custom_size_precedence() -> None:
    """Tuple sheet_size works directly, custom_size takes precedence, invalid types raise TypeError."""
    tuple_sheet = DrawingSheet(sheet_size=(500.0, 350.0))
    assert tuple_sheet.width_mm == 500.0
    assert tuple_sheet.height_mm == 350.0

    override_sheet = DrawingSheet(sheet_size=(500.0, 350.0), custom_size=(600.0, 400.0))
    assert override_sheet.width_mm == 600.0
    assert override_sheet.height_mm == 400.0

    with pytest.raises(TypeError, match="Expected SheetSize, str, or 2-tuple"):
        DrawingSheet(sheet_size=123)  # type: ignore[arg-type]
