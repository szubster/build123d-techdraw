"""Vector stream and PDFium raster PDF visual regression comparison helpers."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeAlias

from PIL import Image

from build123d_techdraw.renderers.theme import Theme
from build123d_techdraw.testing._common import (
    TESTING_INSTALL_HINT,
    UPDATE_GOLDENS_ENV_VAR,
    format_unified_diff,
    resolve_diff_dir,
    sanitize_artifact_stem,
    should_update_goldens,
    write_bytes_artifact,
    write_text_artifact,
)
from build123d_techdraw.testing._pdf_parser import (
    PdfDocumentInfo,
    PdfInput,
    PdfPageInfo,
    _load_pdf_bytes,
    extract_pdf_streams,
    inspect_pdf,
)
from build123d_techdraw.testing.raster import RasterDiffResult, compare_images

PdfCompareMode: TypeAlias = Literal["vector", "raster", "both"]

_VALID_MODES: frozenset[str] = frozenset({"vector", "raster", "both"})

__all__ = [
    "PdfCompareMode",
    "PdfDiffResult",
    "PdfDocumentInfo",
    "PdfInput",
    "PdfPageDiff",
    "PdfPageInfo",
    "assert_pdf_matches",
    "compare_pdfs",
    "extract_pdf_streams",
    "inspect_pdf",
    "rasterize_pdf",
]


@dataclass(frozen=True)
class PdfPageDiff:
    """Per-page structural and/or raster comparison result between two PDFs."""

    page_index: int
    passed: bool
    size_match: bool
    actual_size_mm: tuple[float, float]
    expected_size_mm: tuple[float, float]
    vector_match: bool | None = None
    unified_diff: str = ""
    raster_result: RasterDiffResult | None = None


@dataclass(frozen=True)
class PdfDiffResult:
    """Comparison result between an actual PDF and an expected PDF baseline."""

    passed: bool
    mode: PdfCompareMode
    page_count_match: bool
    actual_page_count: int
    expected_page_count: int
    outlines_match: bool
    page_diffs: tuple[PdfPageDiff, ...]
    embedded_image_results: tuple[RasterDiffResult, ...] = ()
    actual_embedded_image_count: int = 0
    expected_embedded_image_count: int = 0
    diff_artifact_paths: tuple[Path, ...] = ()


def rasterize_pdf(
    pdf: PdfInput,
    *,
    dpi: int = 150,
    pages: Sequence[int] | None = None,
    theme: Theme | str = Theme.DARK_BLUEPRINT,
) -> list[Image.Image]:
    """Rasterize PDF pages via Google PDFium (``pypdfium2``) into RGBA ``PIL.Image`` instances."""
    if dpi <= 0:
        raise ValueError(f"dpi must be positive, got {dpi}")
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ImportError(TESTING_INSTALL_HINT) from exc

    pdf_bytes = _load_pdf_bytes(pdf, theme=theme)
    doc = pdfium.PdfDocument(pdf_bytes)
    rendered: list[Image.Image] = []
    try:
        total = len(doc)
        indices = list(range(total)) if pages is None else list(pages)
        scale = dpi / 72.0
        for idx in indices:
            if idx < 0 or idx >= total:
                raise IndexError(f"PDF page index {idx} out of range for {total}-page document.")
            page: Any = doc[idx]
            try:
                bitmap = page.render(scale=scale)
                rendered.append(bitmap.to_pil().convert("RGBA"))
            finally:
                page.close()
    finally:
        doc.close()
    return rendered


def compare_pdfs(
    actual: PdfInput,
    expected: PdfInput,
    *,
    mode: PdfCompareMode = "both",
    theme: Theme | str = Theme.DARK_BLUEPRINT,
    dpi: int = 150,
    size_tolerance_mm: float = 0.05,
    check_outlines: bool = True,
    min_ssim: float = 1.0,
    max_diff_pixel_ratio: float = 0.0,
    pixel_tolerance: int = 0,
    embedded_min_ssim: float = 0.985,
    embedded_max_diff_pixel_ratio: float = 0.015,
    embedded_pixel_tolerance: int = 4,
    diff_dir: Path | str | None = None,
    label: str = "pdf",
) -> PdfDiffResult:
    """Compare two PDFs structurally (vector streams & MediaBoxes), raster-wise, or both."""
    if mode not in _VALID_MODES:
        raise ValueError(
            f"Unknown PDF compare mode {mode!r}; expected 'vector', 'raster', or 'both'."
        )

    actual_bytes = _load_pdf_bytes(actual, theme=theme)
    expected_bytes = _load_pdf_bytes(expected, theme=theme)

    act_info = inspect_pdf(actual_bytes, theme=theme)
    exp_info = inspect_pdf(expected_bytes, theme=theme)

    page_count_match = act_info.page_count == exp_info.page_count
    outlines_match = True if not check_outlines else (act_info.outlines == exp_info.outlines)

    resolved_diff_dir = resolve_diff_dir(diff_dir)
    stem = sanitize_artifact_stem(label)
    artifacts: list[Path] = []

    act_rasters: list[Image.Image] = []
    exp_rasters: list[Image.Image] = []
    if mode in ("raster", "both"):
        act_rasters = rasterize_pdf(actual_bytes, dpi=dpi, theme=theme)
        exp_rasters = rasterize_pdf(expected_bytes, dpi=dpi, theme=theme)

    embedded_results: list[RasterDiffResult] = []
    embedded_passed = True
    if mode in ("vector", "both"):
        if len(act_info.embedded_images) != len(exp_info.embedded_images):
            embedded_passed = False
        else:
            for idx, (act_im, exp_im) in enumerate(
                zip(act_info.embedded_images, exp_info.embedded_images, strict=True)
            ):
                emb_diff_path = (
                    resolved_diff_dir / f"{stem}_image_{idx}_diff.png"
                    if resolved_diff_dir is not None
                    else None
                )
                emb_res = compare_images(
                    act_im,
                    exp_im,
                    min_ssim=embedded_min_ssim,
                    max_diff_pixel_ratio=embedded_max_diff_pixel_ratio,
                    pixel_tolerance=embedded_pixel_tolerance,
                    save_diff_to=emb_diff_path,
                )
                embedded_results.append(emb_res)
                if not emb_res.passed:
                    embedded_passed = False
                    if emb_res.diff_image_path is not None:
                        artifacts.append(emb_res.diff_image_path)

    is_pixel_perfect = min_ssim >= 1.0 and max_diff_pixel_ratio == 0.0 and pixel_tolerance == 0
    common_pages = min(act_info.page_count, exp_info.page_count)
    page_diffs: list[PdfPageDiff] = []

    for i in range(common_pages):
        ap = act_info.pages[i]
        ep = exp_info.pages[i]
        size_match = (
            abs(ap.width_mm - ep.width_mm) <= size_tolerance_mm
            and abs(ap.height_mm - ep.height_mm) <= size_tolerance_mm
        )

        vector_match: bool | None = None
        unified_diff = ""
        if mode in ("vector", "both"):
            vector_match = ap.content_stream == ep.content_stream
            if not vector_match:
                unified_diff = format_unified_diff(
                    ep.content_stream,
                    ap.content_stream,
                    fromfile=f"expected_page_{i + 1}.stream",
                    tofile=f"actual_page_{i + 1}.stream",
                )
                if resolved_diff_dir is not None and unified_diff:
                    artifacts.append(
                        write_text_artifact(
                            resolved_diff_dir / f"{stem}_page_{i + 1}_diff.txt", unified_diff
                        )
                    )

        raster_res: RasterDiffResult | None = None
        if mode in ("raster", "both"):
            page_diff_png = (
                resolved_diff_dir / f"{stem}_page_{i + 1}_diff.png"
                if resolved_diff_dir is not None
                else None
            )
            raster_res = compare_images(
                act_rasters[i],
                exp_rasters[i],
                min_ssim=min_ssim,
                max_diff_pixel_ratio=max_diff_pixel_ratio,
                pixel_tolerance=pixel_tolerance,
                pixel_perfect=is_pixel_perfect,
                save_diff_to=page_diff_png,
            )
            if not raster_res.passed and raster_res.diff_image_path is not None:
                artifacts.append(raster_res.diff_image_path)

        page_ok = size_match
        if vector_match is not None:
            page_ok = page_ok and vector_match
        if raster_res is not None:
            page_ok = page_ok and raster_res.passed

        page_diffs.append(
            PdfPageDiff(
                page_index=i,
                passed=page_ok,
                size_match=size_match,
                actual_size_mm=(ap.width_mm, ap.height_mm),
                expected_size_mm=(ep.width_mm, ep.height_mm),
                vector_match=vector_match,
                unified_diff=unified_diff,
                raster_result=raster_res,
            )
        )

    passed = (
        page_count_match
        and outlines_match
        and embedded_passed
        and all(pd.passed for pd in page_diffs)
    )
    if not passed and resolved_diff_dir is not None:
        artifacts.append(
            write_bytes_artifact(resolved_diff_dir / f"{stem}_actual.pdf", actual_bytes)
        )

    return PdfDiffResult(
        passed=passed,
        mode=mode,
        page_count_match=page_count_match,
        actual_page_count=act_info.page_count,
        expected_page_count=exp_info.page_count,
        outlines_match=outlines_match,
        page_diffs=tuple(page_diffs),
        embedded_image_results=tuple(embedded_results),
        actual_embedded_image_count=len(act_info.embedded_images),
        expected_embedded_image_count=len(exp_info.embedded_images),
        diff_artifact_paths=tuple(artifacts),
    )


def assert_pdf_matches(
    actual: PdfInput,
    expected: Path | str,
    *,
    mode: PdfCompareMode = "both",
    theme: Theme | str = Theme.DARK_BLUEPRINT,
    dpi: int = 150,
    size_tolerance_mm: float = 0.05,
    check_outlines: bool = True,
    min_ssim: float = 1.0,
    max_diff_pixel_ratio: float = 0.0,
    pixel_tolerance: int = 0,
    embedded_min_ssim: float = 0.985,
    embedded_max_diff_pixel_ratio: float = 0.015,
    embedded_pixel_tolerance: int = 4,
    diff_dir: Path | str | None = None,
    label: str | None = None,
    update: bool | None = None,
) -> PdfDiffResult:
    """Assert that ``actual`` PDF matches the ``expected`` golden baseline."""
    target_path = Path(expected)
    resolved_label = label or target_path.name

    if should_update_goldens(update):
        actual_bytes = _load_pdf_bytes(actual, theme=theme)
        write_bytes_artifact(target_path, actual_bytes)
        info = inspect_pdf(actual_bytes, theme=theme)
        return PdfDiffResult(
            passed=True,
            mode=mode,
            page_count_match=True,
            actual_page_count=info.page_count,
            expected_page_count=info.page_count,
            outlines_match=True,
            page_diffs=(),
        )

    if not target_path.exists():
        raise AssertionError(
            f"Missing golden baseline PDF for {resolved_label!r}: {target_path}. "
            f"Re-run with {UPDATE_GOLDENS_ENV_VAR}=1 to create it."
        )

    result = compare_pdfs(
        actual,
        target_path,
        mode=mode,
        theme=theme,
        dpi=dpi,
        size_tolerance_mm=size_tolerance_mm,
        check_outlines=check_outlines,
        min_ssim=min_ssim,
        max_diff_pixel_ratio=max_diff_pixel_ratio,
        pixel_tolerance=pixel_tolerance,
        embedded_min_ssim=embedded_min_ssim,
        embedded_max_diff_pixel_ratio=embedded_max_diff_pixel_ratio,
        embedded_pixel_tolerance=embedded_pixel_tolerance,
        diff_dir=diff_dir,
        label=resolved_label,
    )
    if not result.passed:
        reasons: list[str] = []
        if not result.page_count_match:
            reasons.append(
                f"page_count actual={result.actual_page_count} != expected={result.expected_page_count}"
            )
        if not result.outlines_match:
            reasons.append("PDF outlines/bookmarks differ")
        if result.embedded_image_results and any(
            not r.passed for r in result.embedded_image_results
        ):
            reasons.append("embedded PDF raster XObjects diverged")
        elif (
            mode in ("vector", "both")
            and result.actual_embedded_image_count != result.expected_embedded_image_count
        ):
            reasons.append(
                f"embedded image XObject count actual={result.actual_embedded_image_count} "
                f"!= expected={result.expected_embedded_image_count}"
            )

        diff_blocks: list[str] = []
        for pd in result.page_diffs:
            if pd.passed:
                continue
            p_notes: list[str] = []
            if not pd.size_match:
                p_notes.append(
                    f"MediaBox {pd.actual_size_mm[0]:.2f}x{pd.actual_size_mm[1]:.2f}mm "
                    f"!= {pd.expected_size_mm[0]:.2f}x{pd.expected_size_mm[1]:.2f}mm"
                )
            if pd.vector_match is False:
                p_notes.append("vector stream differs")
            if pd.raster_result is not None and not pd.raster_result.passed:
                r = pd.raster_result
                p_notes.append(
                    f"raster(ssim={r.ssim:.5f}, ratio={r.diff_pixel_ratio:.5f}, max={r.max_abs_diff})"
                )
            reasons.append(f"page {pd.page_index + 1}: " + ", ".join(p_notes))
            if pd.unified_diff:
                diff_blocks.append(pd.unified_diff)

        if result.diff_artifact_paths:
            reasons.append("artifacts=" + ", ".join(str(p) for p in result.diff_artifact_paths))

        msg = f"PDF regression detected for {resolved_label!r} (mode={mode!r}): " + "; ".join(
            reasons
        )
        if diff_blocks:
            msg += "\n" + "\n".join(diff_blocks)
        raise AssertionError(msg)

    return result
