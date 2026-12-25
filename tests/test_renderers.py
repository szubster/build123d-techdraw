"""Unit tests for SVG, PDF, and DXF renderers."""

import os
import tempfile

import build123d as bd
import matplotlib.pyplot as plt
import pytest
from matplotlib.colors import to_rgba

from build123d_techdraw.core.booklet import DrawingBooklet
from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.core.view import ViewType
from build123d_techdraw.renderers.dxf import DXFRenderer
from build123d_techdraw.renderers.pdf import MM_TO_PT, PDFRenderer
from build123d_techdraw.renderers.svg import SVGRenderer
from build123d_techdraw.renderers.theme import THEME_COLORS, Theme


def test_svg_dual_theming() -> None:
    box = bd.Box(30.0, 20.0, 10.0)
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet.add_view(box, view_type=ViewType.FRONT, center=(100.0, 100.0))

    # Dark Blueprint theme
    svg_dark = SVGRenderer.render_sheet(sheet, theme=Theme.DARK_BLUEPRINT)
    assert "theme-dark-blueprint" in svg_dark or "theme-iso-white" in svg_dark
    assert 'class="theme-dark-blueprint"' in svg_dark

    # Clean White ISO theme
    svg_white = SVGRenderer.render_sheet(sheet, theme=Theme.ISO_WHITE)
    assert 'class="theme-iso-white"' in svg_white


def test_pdf_export_and_booklet() -> None:
    box = bd.Box(40.0, 30.0, 20.0)
    sheet1 = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet1.add_view(box, view_type=ViewType.FRONT, center=(120.0, 100.0))

    sheet2 = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    sheet2.add_view(box, view_type=ViewType.TOP, center=(120.0, 100.0))

    booklet = DrawingBooklet(title="TEST BOOKLET")
    booklet.add_sheet(sheet1)
    booklet.add_sheet(sheet2)

    with tempfile.TemporaryDirectory() as tmpdir:
        # Export booklet SVGs
        svg_files = booklet.export_svgs(tmpdir)
        assert len(svg_files) == 2
        for f in svg_files:
            assert os.path.exists(f)

        # Export multi-page PDF
        pdf_path = os.path.join(tmpdir, "drawing_booklet.pdf")
        booklet.export_pdf(pdf_path)
        assert os.path.exists(pdf_path)
        assert os.path.getsize(pdf_path) > 1000

        # Export single sheet PDF
        sheet_pdf = os.path.join(tmpdir, "single_sheet.pdf")
        sheet1.export_pdf(sheet_pdf)
        assert os.path.exists(sheet_pdf)
        assert os.path.getsize(sheet_pdf) > 1000


def test_dxf_export() -> None:
    rect = bd.Rectangle(50.0, 30.0)
    circle = bd.Circle(15.0)
    with tempfile.TemporaryDirectory() as tmpdir:
        dxf_path = os.path.join(tmpdir, "part.dxf")
        DXFRenderer.export_shape_to_dxf(rect, dxf_path)
        assert os.path.exists(dxf_path)
        assert os.path.getsize(dxf_path) > 500

        dxf_circle_path = os.path.join(tmpdir, "circle.dxf")
        DXFRenderer.export_shape_to_dxf(circle, dxf_circle_path)
        assert os.path.exists(dxf_circle_path)
        assert os.path.getsize(dxf_circle_path) > 500


def test_svg_renderer_save() -> None:
    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE)
    with tempfile.TemporaryDirectory() as tmpdir:
        svg_path = os.path.join(tmpdir, "sheet.svg")
        SVGRenderer.save(sheet, svg_path)
        assert os.path.exists(svg_path)
        assert os.path.getsize(svg_path) > 500


def test_pdf_lineweight_calibration_stroke_guard_and_dim_knockout() -> None:
    """Verify MM_TO_PT lineweight scaling, fill stroke guard, and dimension text knockout."""
    svg_snippet = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" width="100mm" height="100mm">
  <line x1="0" y1="10" x2="50" y2="10" class="line-visible" stroke-width="0.50"/>
  <line x1="0" y1="20" x2="50" y2="20" class="dim-line"/>
  <rect x="2" y="2" width="96" height="96" class="border-main" fill="none"/>
  <polygon points="10,10 15,12 15,8" fill="#38BDF8"/>
  <polygon points="20,20 25,22 25,18" class="dim-arrow"/>
  <line x1="0" y1="30" x2="40" y2="30" stroke="#FF0000" stroke-width="0.40"/>
  <line x1="0" y1="40" x2="40" y2="40"/>
  <text x="50" y="50" class="dim-text" font-size="3.2">50.0</text>
  <text x="50" y="70" class="view-title" font-size="4.0">FRONT</text>
</svg>"""
    fig, ax = plt.subplots()
    colors = THEME_COLORS[Theme.DARK_BLUEPRINT]
    try:
        PDFRenderer._render_svg_to_ax(ax, svg_snippet, 100.0, 100.0, colors)
        # patches[0] is canvas background rect
        user_patches = ax.patches[1:]
        assert len(user_patches) == 7

        # 1. Contours (0.50mm -> 1.42pt)
        assert user_patches[0].get_linewidth() == pytest.approx(0.50 * MM_TO_PT)
        # 2. Dimensions/Leaders (0.25mm -> 0.71pt)
        assert user_patches[1].get_linewidth() == pytest.approx(0.25 * MM_TO_PT)
        # 3. Borders (0.70mm -> 1.98pt)
        assert user_patches[2].get_linewidth() == pytest.approx(0.70 * MM_TO_PT)
        # 4. Filled shape without explicit stroke -> no accidental stroke (alpha == 0.0)
        assert to_rgba(user_patches[3].get_edgecolor())[3] == pytest.approx(0.0)
        # 5. dim-arrow -> solid fill without stroke outline
        assert to_rgba(user_patches[4].get_edgecolor())[3] == pytest.approx(0.0)
        # 6. Explicit inline stroke -> scaled by MM_TO_PT
        assert user_patches[5].get_linewidth() == pytest.approx(0.40 * MM_TO_PT)
        # 7. Unfilled shape without explicit stroke -> fallback 0.35 * MM_TO_PT
        assert user_patches[6].get_linewidth() == pytest.approx(0.35 * MM_TO_PT)

        # Dimension text background knockout vs regular text
        dim_txt = next(t for t in ax.texts if t.get_text() == "50.0")
        title_txt = next(t for t in ax.texts if t.get_text() == "FRONT")
        bbox_patch = dim_txt.get_bbox_patch()
        assert bbox_patch is not None
        assert to_rgba(bbox_patch.get_edgecolor())[3] == pytest.approx(0.0)
        assert title_txt.get_bbox_patch() is None
    finally:
        plt.close(fig)


def test_pdf_coordinate_scaling_one_to_one() -> None:
    """Verify that SVG millimeters map 1:1 to Matplotlib paper coordinates without clipping."""
    # A3 dimensions: 420 x 297 mm
    width_mm = 420.0
    height_mm = 297.0
    svg_snippet = f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width_mm} {height_mm}" width="{width_mm}mm" height="{height_mm}mm">
  <circle cx="300" cy="200" r="10" class="line-visible" />
  <text x="350" y="250" class="notes-text">A3 element</text>
</svg>"""

    fig, ax = plt.subplots()
    colors = THEME_COLORS[Theme.ISO_WHITE]
    try:
        PDFRenderer._render_svg_to_ax(ax, svg_snippet, width_mm, height_mm, colors)

        # ax.patches[0] is background rectangle [0, 420] x [0, 297]
        # ax.patches[1] is the circle patch
        circle_patch = ax.patches[1]
        bbox = circle_patch.get_path().get_extents()

        # Center should be at (300 mm, height_mm - 200 mm = 97 mm) with radius 10 mm
        assert bbox.x0 == pytest.approx(290.0, rel=1e-3)
        assert bbox.x1 == pytest.approx(310.0, rel=1e-3)
        assert bbox.y0 == pytest.approx(87.0, rel=1e-3)
        assert bbox.y1 == pytest.approx(107.0, rel=1e-3)

        # Verify element is strictly within canvas limits [0, 420] x [0, 297]
        xlim = ax.get_xlim()
        ylim = ax.get_ylim()
        assert bbox.x1 <= xlim[1]
        assert bbox.y1 <= ylim[1]

        # Verify text position is at (350 mm, height_mm - 250 mm = 47 mm)
        txt = next(t for t in ax.texts if t.get_text() == "A3 element")
        pos = txt.get_position()
        assert pos[0] == pytest.approx(350.0, rel=1e-3)
        assert pos[1] == pytest.approx(47.0, rel=1e-3)
        assert pos[0] <= xlim[1]
        assert pos[1] <= ylim[1]
    finally:
        plt.close(fig)


def test_pdf_import_sets_mplconfigdir_before_matplotlib() -> None:
    """Verify MPLCONFIGDIR is configured before matplotlib probes HOME on import."""
    import subprocess
    import sys

    with tempfile.TemporaryDirectory() as tmpdir:
        mpl_dir = os.path.join(tmpdir, "mpl_cfg")
        env = {
            "HOME": "/nonexistent_home_for_test",
            "PATH": os.environ.get("PATH", ""),
            "MPLCONFIGDIR": mpl_dir,
        }
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                "import build123d_techdraw.renderers.pdf, matplotlib; "
                "print(matplotlib.get_configdir())",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert proc.stdout.strip() == mpl_dir

        # Also verify default fallback when MPLCONFIGDIR is unset
        env_default = {
            "HOME": "/nonexistent_home_for_test",
            "PATH": os.environ.get("PATH", ""),
        }
        proc_default = subprocess.run(
            [
                sys.executable,
                "-c",
                "import os, build123d_techdraw.renderers.pdf, matplotlib; "
                "print(os.environ.get('MPLCONFIGDIR')); "
                "print(matplotlib.get_configdir())",
            ],
            env=env_default,
            capture_output=True,
            text=True,
            check=True,
        )
        lines = proc_default.stdout.strip().splitlines()
        assert lines[0] == "/tmp/matplotlib"
        assert lines[1] == "/tmp/matplotlib"


def test_dxf_3d_plate_plane_adaptive_and_strict() -> None:
    """Verify DXFRenderer auto-detects primary flat face, projects on plane, and surfaces errors."""
    from ezdxf.filemanagement import readfile

    plate = bd.Rot(90, 0, 0) * bd.Box(60.0, 40.0, 5.0)
    ellipse = bd.Ellipse(20.0, 10.0)

    with tempfile.TemporaryDirectory() as tmpdir:
        plate_dxf = os.path.join(tmpdir, "plate.dxf")
        DXFRenderer.export_shape_to_dxf(plate, plate_dxf)
        doc = readfile(plate_dxf)
        lines = list(doc.modelspace().query("LINE"))
        assert len(lines) == 4

        plane_dxf = os.path.join(tmpdir, "plane.dxf")
        DXFRenderer.export_shape_to_dxf(plate, plane_dxf, plane=bd.Plane.XZ)
        doc2 = readfile(plane_dxf)
        assert len(list(doc2.modelspace())) >= 4

        ellipse_dxf = os.path.join(tmpdir, "ellipse.dxf")
        DXFRenderer.export_shape_to_dxf(ellipse, ellipse_dxf, tolerance=0.001)
        doc_e = readfile(ellipse_dxf)
        ellipses = list(doc_e.modelspace().query("ELLIPSE"))
        assert len(ellipses) == 1

        def _broken_add_edge(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("broken edge")

        line = bd.Edge.make_line((0.0, 0.0, 0.0), (10.0, 0.0, 0.0))
        broken_dxf = os.path.join(tmpdir, "broken.dxf")
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(bd.ExportDXF, "add_shape", _broken_add_edge)
            with pytest.warns(RuntimeWarning, match="Failed to export edge 0"):
                DXFRenderer.export_shape_to_dxf(line, broken_dxf)
            with pytest.raises(RuntimeError, match="broken edge"):
                DXFRenderer.export_shape_to_dxf(line, broken_dxf, strict=True)


def test_borderless_svg_fragment_pdf_ergonomics_and_nested_svg() -> None:
    """Verify borderless=True, project_shape_to_svg_fragment, PDFRenderer inputs, and nested <svg>."""
    from build123d_techdraw import BuildDrawing, project_shape_to_svg_fragment

    box = bd.Box(30.0, 20.0, 10.0)
    with BuildDrawing(sheet_size=SheetSize.A4_PORTRAIT, borderless=True) as bs:
        assert bs.show_border is False
        assert bs.show_title_block is False

    frag = project_shape_to_svg_fragment(box, view_type=ViewType.ISOMETRIC, center=(80.0, 80.0))
    assert "<g " in frag
    assert "<svg" not in frag

    sheet = DrawingSheet(sheet_size=SheetSize.A4_LANDSCAPE, borderless=True)
    sheet.add_view(box, view_type=ViewType.FRONT, center=(100.0, 100.0))

    with tempfile.TemporaryDirectory() as tmpdir:
        svg_path = os.path.join(tmpdir, "sheet.svg")
        SVGRenderer.save(sheet, svg_path)

        pdf_path = os.path.join(tmpdir, "mixed.pdf")
        PDFRenderer.render_sheets_to_pdf(
            [sheet, svg_path, (297.0, 210.0, sheet.to_svg())],
            pdf_path,
            theme=Theme.ISO_WHITE,
        )
        assert os.path.exists(pdf_path)
        assert os.path.getsize(pdf_path) > 1000

    nested_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200" width="200mm" height="200mm">'
        '<svg x="20" y="30" width="50" height="50">'
        '<rect x="10" y="10" width="20" height="20" class="line-visible"/>'
        "</svg>"
        "</svg>"
    )
    fig, ax = plt.subplots(figsize=(200 / 25.4, 200 / 25.4))
    try:
        PDFRenderer._render_svg_to_ax(ax, nested_svg, 200.0, 200.0, THEME_COLORS[Theme.ISO_WHITE])
        assert len(ax.patches) >= 2
        extents = ax.patches[1].get_path().get_extents()
        assert extents.x0 == pytest.approx(30.0, rel=1e-3)
        assert extents.x1 == pytest.approx(50.0, rel=1e-3)
        assert extents.y0 == pytest.approx(140.0, rel=1e-3)
        assert extents.y1 == pytest.approx(160.0, rel=1e-3)
    finally:
        plt.close(fig)

    nested_only_root_vb = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 297 210">'
        '<svg x="20" y="30" width="50" height="50"></svg>'
        "</svg>"
    )
    assert PDFRenderer._parse_svg_dimensions_mm(nested_only_root_vb) == (297.0, 210.0)
    assert PDFRenderer._parse_svg_dimensions_mm('<svg width="10in" height="5in"></svg>') == (
        254.0,
        127.0,
    )


def test_theme_coerce() -> None:
    """Theme.coerce resolves enum values and canonical/alias strings and rejects invalid names."""
    assert Theme.coerce(Theme.ISO_WHITE) is Theme.ISO_WHITE
    assert Theme.coerce(Theme.DARK_BLUEPRINT) is Theme.DARK_BLUEPRINT
    for raw in ("iso_white", "ISO_WHITE", " white ", "print"):
        assert Theme.coerce(raw) is Theme.ISO_WHITE
    for raw in ("dark_blueprint", "DARK", " blueprint "):
        assert Theme.coerce(raw) is Theme.DARK_BLUEPRINT
    with pytest.raises(ValueError, match="Unknown theme"):
        Theme.coerce("sepia")


def test_tb_field_val_css_class_defined_for_both_themes() -> None:
    """SurfaceFinishSymbol.process and WeldingSymbol.tail_text rely on .tb-field-val."""
    from build123d_techdraw.annotations.callouts import WeldingSymbol
    from build123d_techdraw.annotations.surface import SurfaceFinishSymbol
    from build123d_techdraw.renderers.theme import generate_theme_css

    for theme in (Theme.DARK_BLUEPRINT, Theme.ISO_WHITE):
        css = generate_theme_css(theme)
        assert ".tb-field-val { fill: var(--text-main); font-weight: 500; }" in css

    surface_svg = SurfaceFinishSymbol(position=(10.0, 20.0), ra_value="Ra 1.6", process="GROUND")
    weld_svg = WeldingSymbol(target=(10.0, 20.0), tail_text="GMAW 135")
    assert 'class="tb-field-val"' in surface_svg.to_svg()
    assert 'class="tb-field-val"' in weld_svg.to_svg()
