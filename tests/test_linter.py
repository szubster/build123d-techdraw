"""Unit tests for drawing linter: Margins, Title block clearance, Zero-length dims, and Overlaps."""

import build123d as bd

from build123d_techdraw.annotations.centerlines import BoltCircle, Centerline
from build123d_techdraw.annotations.dimensions import (
    DiameterDimension,
    DimensionType,
    HalfDiameterDimension,
    LinearDimension,
    RadialDimension,
)
from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.core.view import ViewType
from build123d_techdraw.layout.linter import run_sheet_lint


def test_clean_sheet_lint() -> None:
    """Test that a well-placed view and dimension produce no critical errors."""
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    box = bd.Box(40, 40, 10)
    view = sheet.add_view(box, view_type=ViewType.TOP, center=(100.0, 100.0))
    sheet.add_dimension(
        start=(80.0, 80.0),
        end=(120.0, 80.0),
        offset=-10.0,
        view=view,
    )

    issues = sheet.lint()
    errors = [i for i in issues if i.severity == "ERROR"]
    assert len(errors) == 0


def test_margin_violation_lint() -> None:
    """Test detecting views and annotations violating margin bounds."""
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE, margin=10.0)
    # Place an annotation very close to edge (< 10mm)
    dim_out = LinearDimension(
        start=(5.0, 50.0),
        end=(8.0, 50.0),
        offset=-2.0,
        dim_type=DimensionType.HORIZONTAL,
    )
    sheet.annotations.append(dim_out)

    issues = run_sheet_lint(sheet)
    margin_issues = [i for i in issues if i.code == "COLLISION_MARGIN"]
    assert len(margin_issues) >= 1


def test_title_block_collision_lint() -> None:
    """Test detecting annotations placed inside the title block exclusion zone."""
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE, margin=10.0)
    # Title block is at bottom right: X > W - 180 - 10, Y > H - 55 - 10
    tb_x = sheet.width_mm - 50.0
    tb_y = sheet.height_mm - 25.0

    dim_in_tb = LinearDimension(
        start=(tb_x - 10, tb_y),
        end=(tb_x + 10, tb_y),
        offset=0.0,
        dim_type=DimensionType.HORIZONTAL,
    )
    sheet.annotations.append(dim_in_tb)

    issues = sheet.lint()
    tb_issues = [i for i in issues if i.code == "COLLISION_TITLE_BLOCK"]
    assert len(tb_issues) >= 1
    assert "title block" in tb_issues[0].message.lower()


def test_zero_length_dimension_lint() -> None:
    """Test detecting zero length dimensions."""
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    zero_dim = LinearDimension(
        start=(50.0, 50.0),
        end=(50.0, 50.0),
        offset=10.0,
        dim_type=DimensionType.HORIZONTAL,
    )
    sheet.annotations.append(zero_dim)

    issues = sheet.lint()
    zero_issues = [i for i in issues if i.code == "ZERO_LENGTH_DIMENSION"]
    assert len(zero_issues) == 1
    assert zero_issues[0].severity == "ERROR"


def test_annotation_overlap_lint() -> None:
    """Test detecting duplicate/overlapping annotations."""
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    dim1 = LinearDimension(
        start=(50.0, 50.0),
        end=(90.0, 50.0),
        offset=-10.0,
        dim_type=DimensionType.HORIZONTAL,
    )
    dim2 = LinearDimension(
        start=(50.0, 50.0),
        end=(90.0, 50.0),
        offset=-10.0,
        dim_type=DimensionType.HORIZONTAL,
    )
    sheet.annotations.extend([dim1, dim2])

    issues = sheet.lint()
    overlap_issues = [i for i in issues if i.code == "OVERLAP_ANNOTATION"]
    assert len(overlap_issues) >= 1


def test_raw_svg_lint_visibility() -> None:
    """Test that RawSVG bounds (explicit size/bbox or inferred <rect>/<svg>) are linted."""
    from build123d_techdraw.annotations.tables import RawSVG

    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    raw1 = RawSVG(
        '<rect x="0" y="0" width="40" height="20" class="panel-bg"/>',
        position=(50.0, 50.0),
    )
    raw2 = RawSVG(
        "<text>Overlap</text>",
        position=(60.0, 55.0),
        size=(30.0, 15.0),
    )
    raw_margin = RawSVG(
        '<svg viewBox="0 0 20 20"><circle cx="10" cy="10" r="5"/></svg>',
        position=(2.0, 2.0),
    )
    sheet.annotations.extend([raw1, raw2, raw_margin])

    issues = sheet.lint()
    codes = {i.code for i in issues}
    assert "OVERLAP_ANNOTATION" in codes
    assert "COLLISION_MARGIN" in codes


def test_linter_respects_show_title_block_for_views() -> None:
    """Views overlapping the bottom-right corner are only flagged when a title block is active."""
    box = bd.Box(80.0, 30.0, 10.0)

    sheet_no_tb = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE, show_title_block=False)
    sheet_no_tb.add_view(box, view_type=ViewType.FRONT, center=(220.0, 175.0))
    assert [i for i in run_sheet_lint(sheet_no_tb) if i.code == "COLLISION_TITLE_BLOCK"] == []

    sheet_with_tb = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE, show_title_block=True)
    sheet_with_tb.add_view(box, view_type=ViewType.FRONT, center=(220.0, 175.0))
    assert any(i.code == "COLLISION_TITLE_BLOCK" for i in run_sheet_lint(sheet_with_tb))


def test_zero_length_centerline_lint() -> None:
    """Zero-length Centerline must be flagged with a Centerline-specific error message."""
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    zero_cl = Centerline(start=(50.0, 50.0), end=(50.0, 50.0))
    sheet.annotations.append(zero_cl)

    issues = run_sheet_lint(sheet)
    zero_issues = [i for i in issues if i.code == "ZERO_LENGTH_DIMENSION"]
    assert len(zero_issues) == 1
    assert zero_issues[0].severity == "ERROR"
    assert zero_issues[0].element is zero_cl
    assert "centerline" in zero_issues[0].message.lower()
    assert "linear dimension" not in zero_issues[0].message.lower()


def test_construction_annotations_exempt_from_overlap_but_not_bounds() -> None:
    """Centerline and BoltCircle skip OVERLAP_ANNOTATION while still checking margins/title block."""
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    bc = BoltCircle(center=(120.0, 120.0), diameter=70.0, num_holes=4, start_angle_deg=45.0)
    dia = DiameterDimension(center=(120.0, 120.0), diameter=30.0, angle_deg=135.0)
    rad = RadialDimension(center=(120.0, 120.0), radius=50.0, angle_deg=-30.0)
    cl = Centerline(start=(80.0, 120.0), end=(160.0, 120.0))
    hdim = HalfDiameterDimension(
        feature_point=(100.0, 100.0), centerline_coord=120.0, orientation="vertical", dim_pos=75.0
    )
    sheet.annotations.extend([bc, dia, rad, cl, hdim])

    overlap_issues = [i for i in run_sheet_lint(sheet) if i.code == "OVERLAP_ANNOTATION"]
    assert overlap_issues == []

    # Out-of-bounds Centerline triggers COLLISION_MARGIN
    cl_oob = Centerline(start=(2.0, 50.0), end=(30.0, 50.0))
    sheet.annotations.append(cl_oob)
    assert any(i.code == "COLLISION_MARGIN" and i.element is cl_oob for i in run_sheet_lint(sheet))


def test_title_block_exclusion_uses_145mm_width_and_extra_field_rows() -> None:
    """Built-in title block exclusion matches rendered 145 mm width and 7 mm extra-field rows."""
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE, margin=8.0)
    # A4 width=297, right_margin=8 -> right_x=289; 145 mm block starts at 144, old 180 started at 109.
    clear_box = bd.Box(20.0, 20.0, 5.0)
    sheet.add_view(clear_box, view_type=ViewType.FRONT, center=(125.0, sheet.height_mm - 20.0))
    assert [i for i in run_sheet_lint(sheet) if i.code == "COLLISION_TITLE_BLOCK"] == []

    # With 1 extra field (1 band row = 7.0 mm -> total height = 43.0 mm -> top_y = 210 - 8 - 43 = 159)
    sheet.title_info.apply_custom_fields({"HEAT_TREAT": "T6"})
    dim_in_extra_band = LinearDimension(
        start=(160.0, 161.0),
        end=(200.0, 161.0),
        offset=0.0,
        dim_type=DimensionType.HORIZONTAL,
    )
    sheet.annotations.append(dim_in_extra_band)
    assert any(
        i.code == "COLLISION_TITLE_BLOCK" and i.element is dim_in_extra_band
        for i in run_sheet_lint(sheet)
    )
