"""Unit tests for linear, aligned, radial, and diameter dimensions in paper space."""

import math
from collections.abc import Callable
from pathlib import Path

import build123d as bd
import pytest
from ezdxf.entities.polyline import Polyline
from ezdxf.entities.text import Text
from ezdxf.filemanagement import readfile as read_dxf

from build123d_techdraw.annotations.base import Annotation
from build123d_techdraw.annotations.dimensions import (
    AngularDimension,
    DiameterDimension,
    DimensionType,
    HalfDiameterDimension,
    LinearDimension,
    OrdinateDimension,
    OrdinateDimensionSet,
    RadialDimension,
    format_dimension_value,
    render_arrowhead,
)
from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.core.view import ViewType
from build123d_techdraw.renderers.theme import Theme


def test_format_dimension_value() -> None:
    assert format_dimension_value(50.0) == "50"
    assert format_dimension_value(50.5) == "50.5"
    assert format_dimension_value(50.25) == "50.25"
    assert format_dimension_value(50.001, precision=2) == "50"


def test_render_arrowhead() -> None:
    arrow = render_arrowhead(10.0, 10.0, 1.0, 0.0, length=3.0)
    assert 'class="dim-arrow"' in arrow
    assert "10.00,10.00" in arrow


def test_linear_dimensions_horizontal_and_vertical() -> None:
    # Horizontal
    dim_h = LinearDimension(
        start=(20.0, 50.0),
        end=(80.0, 50.0),
        offset=-10.0,
        dim_type=DimensionType.HORIZONTAL,
        prefix="2x ",
        suffix=" mm",
        tolerance="±0.1",
    )
    svg_h = dim_h.to_svg()
    assert "2x 60 mm ±0.1" in svg_h
    assert 'class="dim-line"' in svg_h
    assert 'class="dim-arrow"' in svg_h
    assert 'class="dim-text"' in svg_h

    # Vertical
    dim_v = LinearDimension(
        start=(50.0, 20.0),
        end=(50.0, 70.0),
        offset=12.0,
        dim_type=DimensionType.VERTICAL,
        tolerance="H7",
    )
    svg_v = dim_v.to_svg()
    assert "50 H7" in svg_v
    assert "rotate(-90" in svg_v


def test_aligned_dimension() -> None:
    dim_a = LinearDimension(
        start=(10.0, 10.0),
        end=(40.0, 50.0),
        offset=8.0,
        dim_type=DimensionType.ALIGNED,
    )
    svg_a = dim_a.to_svg()
    assert "50" in svg_a  # hypot(30, 40) = 50
    assert "rotate(" in svg_a


def test_radial_and_diameter_dimensions() -> None:
    # Radial
    dim_r = RadialDimension(
        center=(100.0, 100.0),
        radius=15.0,
        angle_deg=45.0,
        tolerance="±0.05",
    )
    svg_r = dim_r.to_svg()
    assert "R15 ±0.05" in svg_r
    assert 'class="radial-dim"' in svg_r

    # Diameter
    dim_d = DiameterDimension(
        center=(100.0, 100.0),
        diameter=30.0,
        angle_deg=30.0,
        prefix="",
    )
    svg_d = dim_d.to_svg()
    assert "⌀30" in svg_d
    assert 'class="diameter-dim"' in svg_d


def test_view_model_anchored_dimensions() -> None:
    part = bd.Box(80.0, 40.0, 20.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    view = sheet.add_view(part, view_type=ViewType.FRONT, center=(150.0, 150.0), scale=1.0)

    # Model space dimensions
    dim1 = view.dim_horizontal(-40.0, 40.0, -10.0, offset_y=12.0)
    dim2 = view.dim_vertical(-10.0, 10.0, -40.0, offset_x=-15.0)
    dim_ov_h = view.add_overall_horizontal(offset_y=-10.0)
    dim_ov_v = view.add_overall_vertical(offset_x=12.0)

    assert len(sheet.annotations) == 4
    assert dim1.dim_type == DimensionType.HORIZONTAL
    assert dim2.dim_type == DimensionType.VERTICAL
    assert dim_ov_h.dim_type == DimensionType.HORIZONTAL
    assert dim_ov_v.dim_type == DimensionType.VERTICAL

    svg = sheet.to_svg()
    assert 'class="dim-line"' in svg
    assert "80" in svg
    assert "20" in svg


def test_basic_and_reference_all_seven_dimension_classes() -> None:
    """Verify ISO 129-1 basic (TED box), reference (dim), and mutual exclusion on all 7 classes."""
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    view = sheet.add_view(
        bd.Box(40.0, 20.0, 10.0), ViewType.FRONT, center=(120.0, 120.0), scale=1.0
    )

    factories: list[tuple[str, Callable[..., Annotation], str, bool]] = [
        (
            "linear_h",
            lambda **kw: LinearDimension(
                start=(20.0, 40.0), end=(80.0, 40.0), offset=-10.0, dim_type="horizontal", **kw
            ),
            "(60)",
            False,
        ),
        (
            "linear_h_narrow",
            lambda **kw: LinearDimension(
                start=(20.0, 40.0), end=(25.0, 40.0), offset=-8.0, dim_type="horizontal", **kw
            ),
            "(5)",
            False,
        ),
        (
            "linear_v",
            lambda **kw: LinearDimension(
                start=(50.0, 20.0), end=(50.0, 70.0), offset=-12.0, dim_type="vertical", **kw
            ),
            "(50)",
            True,
        ),
        (
            "linear_aligned",
            lambda **kw: LinearDimension(
                start=(10.0, 10.0), end=(40.0, 50.0), offset=-10.0, dim_type="aligned", **kw
            ),
            "(50)",
            True,
        ),
        (
            "radial_left",
            lambda **kw: RadialDimension(center=(90.0, 90.0), radius=12.0, angle_deg=145.0, **kw),
            "(R12)",
            False,
        ),
        (
            "diameter_right",
            lambda **kw: DiameterDimension(
                center=(90.0, 90.0), diameter=20.0, angle_deg=35.0, **kw
            ),
            "(⌀20)",
            False,
        ),
        (
            "half_diameter_v",
            lambda **kw: HalfDiameterDimension(
                feature_point=(100.0, 80.0),
                centerline_coord=100.0,
                diameter=40.0,
                orientation="vertical",
                dim_pos=90.0,
                **kw,
            ),
            "(⌀40)",
            True,
        ),
        (
            "angular",
            lambda **kw: AngularDimension(
                apex=(100.0, 100.0), radius=18.0, start_angle_deg=10.0, end_angle_deg=65.0, **kw
            ),
            "(55°)",
            False,
        ),
        (
            "ordinate_v",
            lambda **kw: OrdinateDimension(
                target=(120.0, 95.0), datum_coord=70.0, direction="vertical", **kw
            ),
            "(25)",
            False,
        ),
        (
            "ordinate_set_x",
            lambda **kw: OrdinateDimensionSet(
                datum_origin=(-20.0, -10.0), direction="X", coordinates=[0.0, 20.0], view=view, **kw
            ),
            "(20)",
            False,
        ),
    ]

    for label, make_dim, expected_ref, is_rotated in factories:
        plain, basic_dim, ref_dim = make_dim(), make_dim(basic=True), make_dim(reference=True)
        with pytest.raises(ValueError, match="basic"):
            make_dim(basic=True, reference=True)

        plain_svg, basic_svg, ref_svg = plain.to_svg(), basic_dim.to_svg(), ref_dim.to_svg()
        assert "<rect " not in plain_svg and "<rect " not in ref_svg, label
        assert expected_ref in ref_svg, label
        assert (
            "<rect " in basic_svg and 'class="dim-line"' in basic_svg and 'fill="none"' in basic_svg
        ), label
        assert basic_svg.rfind("<rect ") > basic_svg.find("<text "), label
        if is_rotated:
            assert 'dominant-baseline="central"' in basic_svg, label
            assert 'transform="rotate(' in basic_svg[basic_svg.rfind("<rect ") :], label

        plain_bb, basic_bb = plain.bounding_box_2d(), basic_dim.bounding_box_2d()
        assert plain_bb is not None and basic_bb is not None
        plain_area = (plain_bb[2] - plain_bb[0]) * (plain_bb[3] - plain_bb[1])
        basic_area = (basic_bb[2] - basic_bb[0]) * (basic_bb[3] - basic_bb[1])
        assert basic_area >= plain_area - 1e-6, label


def test_basic_and_reference_export_svg_pdf_dxf(tmp_path: Path) -> None:
    """Verify TED frames and reference text export cleanly to SVG (both themes), PDF, and DXF."""
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet.annotations.extend(
        [
            LinearDimension(
                start=(30.0, 50.0),
                end=(90.0, 50.0),
                offset=-10.0,
                dim_type="horizontal",
                basic=True,
            ),
            LinearDimension(
                start=(110.0, 40.0),
                end=(110.0, 90.0),
                offset=-12.0,
                dim_type="vertical",
                basic=True,
            ),
            DiameterDimension(center=(60.0, 120.0), diameter=20.0, angle_deg=35.0, reference=True),
            AngularDimension(
                apex=(160.0, 80.0),
                radius=18.0,
                start_angle_deg=10.0,
                end_angle_deg=60.0,
                basic=True,
            ),
        ]
    )

    for theme in (Theme.DARK_BLUEPRINT, Theme.ISO_WHITE):
        svg_str = sheet.to_svg(theme=theme)
        assert svg_str.count("<rect ") >= 3
        assert "(⌀20)" in svg_str

    pdf_path = tmp_path / "ted_ref.pdf"
    sheet.export_pdf(str(pdf_path), theme=Theme.ISO_WHITE)
    assert pdf_path.read_bytes().startswith(b"%PDF-")

    dxf_path = tmp_path / "ted_ref.dxf"
    sheet.export_dxf(str(dxf_path))
    doc = read_dxf(str(dxf_path))
    msp = doc.modelspace()
    closed_rect_boxes = [
        e
        for e in msp
        if isinstance(e, Polyline)
        and e.dxf.layer == "DIMENSIONS"
        and len(list(e.vertices)) == 5
        and math.hypot(
            list(e.vertices)[0].dxf.location.x - list(e.vertices)[-1].dxf.location.x,
            list(e.vertices)[0].dxf.location.y - list(e.vertices)[-1].dxf.location.y,
        )
        < 1e-3
    ]
    assert len(closed_rect_boxes) == 3
    dim_texts = {e.dxf.text for e in msp if isinstance(e, Text) and e.dxf.layer == "DIMENSIONS"}
    assert "(⌀20)" in dim_texts
    assert {"60", "50", "50°"}.issubset(dim_texts)
