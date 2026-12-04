"""Public visual regression testing harness for SVG, vector PDF, and raster outputs.

Designed for both internal ``build123d-techdraw`` CI and downstream CAD projects
running in GitHub Actions:

- Perceptual SSIM and pixel-perfect raster comparisons with 3-panel PNG diff artifacts
- Exact, XML-canonical, and rasterized SVG golden baseline assertions
- Dual-layer PDF 1.4 diffing: pure-Python vector stream/MediaBox/outline inspection
  plus pixel-perfect Google PDFium (``pypdfium2``) page rasterization
- Golden baseline updates via ``TECHDRAW_UPDATE_GOLDENS=1`` and CI failure artifact
  collection via ``TECHDRAW_DIFF_DIR``
"""

from build123d_techdraw.testing._common import DIFF_DIR_ENV_VAR, UPDATE_GOLDENS_ENV_VAR
from build123d_techdraw.testing.pdf import (
    PdfCompareMode,
    PdfDiffResult,
    PdfDocumentInfo,
    PdfInput,
    PdfPageDiff,
    PdfPageInfo,
    assert_pdf_matches,
    compare_pdfs,
    extract_pdf_streams,
    inspect_pdf,
    rasterize_pdf,
)
from build123d_techdraw.testing.raster import (
    ImageInput,
    RasterDiffResult,
    assert_images_match,
    compare_images,
    extract_embedded_pngs_from_svg,
)
from build123d_techdraw.testing.svg import (
    SvgCompareMode,
    SvgDiffResult,
    SvgInput,
    SvgRasterBackend,
    assert_svg_matches,
    compare_svgs,
    rasterize_svg,
)

__all__ = [
    "DIFF_DIR_ENV_VAR",
    "ImageInput",
    "PdfCompareMode",
    "PdfDiffResult",
    "PdfDocumentInfo",
    "PdfInput",
    "PdfPageDiff",
    "PdfPageInfo",
    "RasterDiffResult",
    "SvgCompareMode",
    "SvgDiffResult",
    "SvgInput",
    "SvgRasterBackend",
    "UPDATE_GOLDENS_ENV_VAR",
    "assert_images_match",
    "assert_pdf_matches",
    "assert_svg_matches",
    "compare_images",
    "compare_pdfs",
    "compare_svgs",
    "extract_embedded_pngs_from_svg",
    "extract_pdf_streams",
    "inspect_pdf",
    "rasterize_pdf",
    "rasterize_svg",
]
