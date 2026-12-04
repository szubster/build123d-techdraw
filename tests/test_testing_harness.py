"""Tests for the public ``build123d_techdraw.testing`` visual regression harness."""

from __future__ import annotations

import base64
import builtins
import io
from pathlib import Path
from typing import Any

import build123d as bd
import numpy as np
import pytest
from PIL import Image, ImageDraw

from build123d_techdraw import (
    BuildDrawing,
    DrawingBooklet,
    DrawingSheet,
    FrontView,
    LinearDimension,
    SheetSize,
    Theme,
)
from build123d_techdraw.testing import (
    DIFF_DIR_ENV_VAR,
    UPDATE_GOLDENS_ENV_VAR,
    assert_images_match,
    assert_pdf_matches,
    assert_svg_matches,
    compare_images,
    compare_pdfs,
    compare_svgs,
    extract_pdf_streams,
    inspect_pdf,
    rasterize_pdf,
    rasterize_svg,
)


def _sample_sheet(
    *,
    width: float = 40.0,
    height: float = 25.0,
    sheet_size: SheetSize = SheetSize.A4_LANDSCAPE,
    drawing_no: str = "TST-001",
    title: str = "TEST BRACKET",
) -> DrawingSheet:
    part = bd.Box(width, height, 10.0) - bd.Cylinder(radius=5.0, height=20.0)
    with (
        BuildDrawing(sheet_size=sheet_size, drawing_no=drawing_no, title=title) as sheet,
        FrontView(part, center=(120.0, 105.0), scale=1.5) as view,
    ):
        LinearDimension(
            start=(-width / 2.0, -height / 2.0),
            end=(width / 2.0, -height / 2.0),
            offset=-12.0,
            prefix="⌀",
            tolerance="±0.05",
            view=view,
        )
    return sheet


def _make_png_data_uri(img: Image.Image) -> str:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _make_gradient(size: tuple[int, int] = (48, 48)) -> Image.Image:
    w, h = size
    xs = np.linspace(10, 230, w, dtype=np.uint8)
    ys = np.linspace(20, 210, h, dtype=np.uint8)
    gx, gy = np.meshgrid(xs, ys)
    arr = np.stack([gx, gy, ((gx + gy) // 2).astype(np.uint8), np.full_like(gx, 255)], axis=-1)
    return Image.fromarray(arr, mode="RGBA")


def _svg_with_embedded_image(
    img: Image.Image, *, line_x2: int = 80, reordered_attrs: bool = False
) -> str:
    uri = _make_png_data_uri(img)
    if reordered_attrs:
        return (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg height="100mm" width="100mm" viewBox="0 0 100 100" '
            'xmlns="http://www.w3.org/2000/svg">\n'
            '  <g id="layer_visible">\n'
            f'    <image href="{uri}" height="48" width="48" y="10" x="10"/>\n'
            f'    <line y2="20" x2="{line_x2}" y1="20" x1="10" class="line-visible"/>\n'
            "  </g>\n"
            "</svg>\n"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" '
        'width="100mm" height="100mm">\n'
        '  <g id="layer_visible">\n'
        f'    <image x="10" y="10" width="48" height="48" href="{uri}"/>\n'
        f'    <line x1="10" y1="20" x2="{line_x2}" y2="20" class="line-visible"/>\n'
        "  </g>\n"
        "</svg>\n"
    )


# ---------------------------------------------------------------------------
# 1. Raster comparison, pixel-perfect mode, golden updates & error handling
# ---------------------------------------------------------------------------


def test_raster_pixel_perfect_catches_one_lsb_and_updates_golden(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ref = _make_gradient((48, 48))
    arr = np.asarray(ref, dtype=np.uint8).copy()
    arr[10, 10, 0] = int(arr[10, 10, 0]) ^ 1
    one_lsb = Image.fromarray(arr, mode="RGBA")

    # Perceptual mode allows 1-LSB rounding noise
    assert compare_images(one_lsb, ref).passed is True

    # Pixel-perfect mode rejects even a 1-LSB change on a single pixel
    res_pp = compare_images(one_lsb, ref, pixel_perfect=True)
    assert res_pp.passed is False
    assert res_pp.max_abs_diff == 1

    golden_path = tmp_path / "goldens" / "ref.png"
    with pytest.raises(AssertionError, match=UPDATE_GOLDENS_ENV_VAR):
        assert_images_match(ref, golden_path, label="ref_png")

    monkeypatch.setenv(UPDATE_GOLDENS_ENV_VAR, "1")
    updated = assert_images_match(ref, golden_path, label="ref_png")
    assert updated.passed is True
    assert golden_path.exists()

    monkeypatch.setenv(UPDATE_GOLDENS_ENV_VAR, "0")
    diff_dir = tmp_path / "ci_diffs"
    monkeypatch.setenv(DIFF_DIR_ENV_VAR, str(diff_dir))
    assert assert_images_match(ref, golden_path, pixel_perfect=True, label="ref_png").passed is True

    with pytest.raises(AssertionError, match="Visual regression detected for 'ref_png'"):
        assert_images_match(one_lsb, golden_path, pixel_perfect=True, label="ref_png")
    assert (diff_dir / "ref_png_diff.png").exists()


def test_missing_skimage_raises_clear_install_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    ref = _make_gradient((16, 16))
    other = Image.new("RGBA", (16, 16), (255, 0, 0, 255))
    real_import = builtins.__import__

    def _blocked_skimage(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith("skimage"):
            raise ImportError("blocked for test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked_skimage)
    # Identical fast-path still works without skimage
    assert compare_images(ref, ref.copy()).passed is True
    with pytest.raises(ImportError, match="build123d-techdraw\\[testing\\]"):
        compare_images(other, ref)


# ---------------------------------------------------------------------------
# 2. SVG comparison (exact, canonical, raster, both) & rasterization
# ---------------------------------------------------------------------------


def test_svg_canonical_exact_and_embedded_png_tolerance(tmp_path: Path) -> None:
    base_img = _make_gradient((48, 48))
    noisy_arr = np.asarray(base_img, dtype=np.int16).copy()
    noisy_arr[:, :, 0] = np.clip(noisy_arr[:, :, 0] + 2, 0, 255)
    noisy_img = Image.fromarray(noisy_arr.astype(np.uint8), mode="RGBA")

    svg_a = _svg_with_embedded_image(base_img, line_x2=80, reordered_attrs=False)
    svg_b = _svg_with_embedded_image(noisy_img, line_x2=80, reordered_attrs=True)

    # Exact mode catches attribute ordering & base64 payload difference
    exact_res = compare_svgs(svg_b, svg_a, mode="exact")
    assert exact_res.passed is False
    assert exact_res.exact_match is False
    assert "@@" in exact_res.unified_diff

    # Canonical mode normalizes XML attributes and tolerates +/-2 LSB GPU raster noise
    canon_res = compare_svgs(svg_b, svg_a, mode="canonical")
    assert canon_res.passed is True
    assert canon_res.structural_match is True
    assert len(canon_res.embedded_image_results) == 1
    assert canon_res.embedded_image_results[0].passed is True

    # Vector change fails canonical mode with readable unified diff + artifacts
    svg_shifted = _svg_with_embedded_image(base_img, line_x2=92, reordered_attrs=False)
    diff_dir = tmp_path / "svg_diffs"
    shifted_res = compare_svgs(
        svg_shifted, svg_a, mode="canonical", diff_dir=diff_dir, label="bracket_svg"
    )
    assert shifted_res.passed is False
    assert 'x2="92"' in shifted_res.unified_diff
    assert (diff_dir / "bracket_svg_actual.svg").exists()
    assert (diff_dir / "bracket_svg_diff.txt").exists()

    # Large embedded PNG regression also fails canonical mode and saves 3-panel diff PNG
    broken_img = base_img.copy()
    ImageDraw.Draw(broken_img).rectangle([8, 8, 40, 40], fill=(255, 0, 0, 255))
    svg_broken_img = _svg_with_embedded_image(broken_img)
    emb_fail = compare_svgs(
        svg_broken_img, svg_a, mode="canonical", diff_dir=diff_dir, label="shaded_svg"
    )
    assert emb_fail.passed is False
    assert (diff_dir / "shaded_svg_embedded_0_diff.png").exists()


def test_svg_sheet_raster_both_modes_and_golden_update(tmp_path: Path) -> None:
    sheet = _sample_sheet()
    golden_svg = tmp_path / "goldens" / "bracket_white.svg"

    # Explicit golden creation from DrawingSheet (auto-infers ISO_WHITE from *_white.svg)
    res_up = assert_svg_matches(sheet, golden_svg, update=True)
    assert res_up.passed is True
    assert "theme-iso-white" in golden_svg.read_text(encoding="utf-8")

    # Both canonical + pixel-perfect raster pass on identical sheet
    res_both = assert_svg_matches(sheet, golden_svg, mode="both", dpi=96)
    assert res_both.passed is True
    assert res_both.raster_result is not None
    assert res_both.raster_result.passed is True

    # Dark vs white rasterization smoke check
    dark_img = rasterize_svg(sheet, theme=Theme.DARK_BLUEPRINT, dpi=72)
    white_img = rasterize_svg(sheet, theme=Theme.ISO_WHITE, dpi=72)
    assert dark_img.mode == "RGBA" and white_img.mode == "RGBA"
    assert dark_img.size == white_img.size

    # Changed geometry triggers SVG regression error with diff artifacts
    changed_sheet = _sample_sheet(width=55.0)
    diff_dir = tmp_path / "svg_fail_diffs"
    with pytest.raises(AssertionError, match="SVG regression detected"):
        assert_svg_matches(
            changed_sheet,
            golden_svg,
            mode="both",
            dpi=72,
            diff_dir=diff_dir,
            label="bracket_changed",
        )
    assert (diff_dir / "bracket_changed_diff.png").exists()
    assert (diff_dir / "bracket_changed_actual.svg").exists()

    with pytest.raises(ValueError, match="Unknown SVG compare mode"):
        compare_svgs(sheet, golden_svg, mode="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unknown SVG raster backend"):
        rasterize_svg(sheet, backend="invalid")  # type: ignore[arg-type]


def test_svg_playwright_missing_raises_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def _blocked_pw(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith("playwright"):
            raise ImportError("no playwright")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked_pw)
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" width="20mm" height="20mm"/>'
    with pytest.raises(ImportError, match="playwright"):
        rasterize_svg(svg, backend="playwright")


# ---------------------------------------------------------------------------
# 3. PDF inspection, stream extraction, rasterization & vector+raster diffing
# ---------------------------------------------------------------------------


def test_pdf_inspect_extract_streams_and_booklet_outlines(tmp_path: Path) -> None:
    s1 = _sample_sheet(drawing_no="DWG-001", title="FIRST SHEET")
    s2 = _sample_sheet(
        width=60.0,
        sheet_size=SheetSize.A3_LANDSCAPE,
        drawing_no="DWG-002",
        title="SECOND SHEET",
    )
    booklet = DrawingBooklet(title="TEST BOOKLET")
    booklet.add_sheet(s1)
    booklet.add_sheet(s2)

    pdf_path = tmp_path / "booklet.pdf"
    booklet.export_pdf(str(pdf_path), theme=Theme.ISO_WHITE, bookmarks=True)

    streams = extract_pdf_streams(pdf_path)
    assert len(streams) >= 2

    info = inspect_pdf(pdf_path)
    assert info.page_count == 2
    assert info.pages[0].width_mm == pytest.approx(297.0, abs=0.2)
    assert info.pages[0].height_mm == pytest.approx(210.0, abs=0.2)
    assert info.pages[1].width_mm == pytest.approx(420.0, abs=0.2)
    assert info.pages[1].height_mm == pytest.approx(297.0, abs=0.2)
    assert info.outlines == (
        "TEST BOOKLET",
        "DWG-001 - FIRST SHEET",
        "DWG-002 - SECOND SHEET",
    )

    pages = rasterize_pdf(pdf_path, dpi=72)
    assert len(pages) == 2
    assert pages[0].mode == "RGBA"
    assert pages[1].width > pages[0].width


def test_pdf_vector_and_raster_comparison_modes(tmp_path: Path) -> None:
    sheet_ref = _sample_sheet()
    golden_pdf = tmp_path / "goldens" / "bracket.pdf"

    with pytest.raises(AssertionError, match=UPDATE_GOLDENS_ENV_VAR):
        assert_pdf_matches(sheet_ref, golden_pdf)

    assert assert_pdf_matches(sheet_ref, golden_pdf, theme=Theme.ISO_WHITE, update=True).passed

    # Identical sheet passes in both vector + pixel-perfect PDFium raster modes
    res_ok = assert_pdf_matches(sheet_ref, golden_pdf, mode="both", theme=Theme.ISO_WHITE, dpi=96)
    assert res_ok.passed is True
    assert res_ok.page_count_match is True
    assert res_ok.page_diffs[0].vector_match is True
    assert res_ok.page_diffs[0].raster_result is not None
    assert res_ok.page_diffs[0].raster_result.passed is True

    # Changed geometry fails both vector stream diff and PDFium pixel diff
    sheet_wide = _sample_sheet(width=55.0)
    diff_dir = tmp_path / "pdf_diffs"
    with pytest.raises(AssertionError, match="PDF regression detected"):
        assert_pdf_matches(
            sheet_wide,
            golden_pdf,
            mode="both",
            theme=Theme.ISO_WHITE,
            dpi=96,
            diff_dir=diff_dir,
            label="wide_pdf",
        )
    assert (diff_dir / "wide_pdf_actual.pdf").exists()
    assert (diff_dir / "wide_pdf_page_1_diff.txt").exists()
    assert (diff_dir / "wide_pdf_page_1_diff.png").exists()

    # MediaBox size mismatch (A4 vs A3)
    sheet_a3 = _sample_sheet(sheet_size=SheetSize.A3_LANDSCAPE)
    res_size = compare_pdfs(sheet_a3, golden_pdf, mode="vector", theme=Theme.ISO_WHITE)
    assert res_size.passed is False
    assert res_size.page_diffs[0].size_match is False

    # Page count & outline mismatch
    b1 = DrawingBooklet(title="B1")
    b1.add_sheet(_sample_sheet(drawing_no="A1", title="ONE"))
    b2 = DrawingBooklet(title="B1")
    b2.add_sheet(_sample_sheet(drawing_no="A1", title="ONE"))
    b2.add_sheet(_sample_sheet(drawing_no="A2", title="TWO"))
    res_pages = compare_pdfs(b2, b1, mode="vector", theme=Theme.ISO_WHITE)
    assert res_pages.passed is False
    assert res_pages.page_count_match is False
    assert res_pages.outlines_match is False

    # Identical page content with different booklet bookmark title: check_outlines toggles pass/fail
    b1_alt = DrawingBooklet(title="B1 ALT")
    b1_alt.add_sheet(_sample_sheet(drawing_no="A1", title="ONE"))
    res_outline_strict = compare_pdfs(
        b1_alt, b1, mode="both", theme=Theme.ISO_WHITE, dpi=72, check_outlines=True
    )
    assert res_outline_strict.passed is False
    assert res_outline_strict.outlines_match is False
    res_outline_ignored = compare_pdfs(
        b1_alt, b1, mode="both", theme=Theme.ISO_WHITE, dpi=72, check_outlines=False
    )
    assert res_outline_ignored.passed is True
    assert res_outline_ignored.outlines_match is True


def test_pdf_embedded_smask_image_comparison_and_missing_pypdfium2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from build123d_techdraw.renderers.pdf import PDFRenderer

    # Build two SVGs with embedded transparent RGBA raster layers differing by 2 LSBs
    img1 = Image.new("RGBA", (24, 24), (0, 0, 0, 0))
    ImageDraw.Draw(img1).rectangle([4, 4, 19, 19], fill=(56, 189, 248, 200))
    arr2 = np.asarray(img1, dtype=np.int16).copy()
    arr2[4:20, 4:20, 0] = np.clip(arr2[4:20, 4:20, 0] + 2, 0, 255)
    img2 = Image.fromarray(arr2.astype(np.uint8), mode="RGBA")

    svg1 = _svg_with_embedded_image(img1)
    svg2 = _svg_with_embedded_image(img2)

    p1 = tmp_path / "a.pdf"
    p2 = tmp_path / "b.pdf"
    PDFRenderer.render_sheets_to_pdf([svg1], str(p1), theme=Theme.DARK_BLUEPRINT)
    PDFRenderer.render_sheets_to_pdf([svg2], str(p2), theme=Theme.DARK_BLUEPRINT)

    info1 = inspect_pdf(p1)
    assert len(info1.embedded_images) == 1
    assert info1.embedded_images[0].size == (24, 24)

    res_vec = compare_pdfs(p1, p2, mode="vector")
    assert res_vec.passed is True
    assert len(res_vec.embedded_image_results) == 1
    assert res_vec.embedded_image_results[0].passed is True

    # Vector mode continues working even if pypdfium2 is absent; raster mode fails clearly
    real_import = builtins.__import__

    def _blocked_pdfium(name: str, *args: Any, **kwargs: Any) -> Any:
        if name.startswith("pypdfium2"):
            raise ImportError("no pypdfium2")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", _blocked_pdfium)
    assert compare_pdfs(p1, p2, mode="vector").passed is True
    with pytest.raises(ImportError, match="build123d-techdraw\\[testing\\]"):
        rasterize_pdf(p1)
    with pytest.raises(ImportError, match="build123d-techdraw\\[testing\\]"):
        compare_pdfs(p1, p2, mode="both")
