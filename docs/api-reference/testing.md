# Visual Regression Testing API

Public SVG, vector PDF, and raster comparison helpers in `build123d_techdraw.testing`.

## Environment Controls

::: build123d_techdraw.testing._common
    options:
      members:
        - UPDATE_GOLDENS_ENV_VAR
        - DIFF_DIR_ENV_VAR

## SVG Comparison & Rasterization

::: build123d_techdraw.testing.svg
    options:
      members:
        - SvgInput
        - SvgCompareMode
        - SvgRasterBackend
        - SvgDiffResult
        - rasterize_svg
        - compare_svgs
        - assert_svg_matches

## Vector & Raster PDF Comparison

::: build123d_techdraw.testing.pdf
    options:
      members:
        - PdfInput
        - PdfCompareMode
        - PdfPageInfo
        - PdfDocumentInfo
        - PdfPageDiff
        - PdfDiffResult
        - extract_pdf_streams
        - inspect_pdf
        - rasterize_pdf
        - compare_pdfs
        - assert_pdf_matches

## Raster Image Comparison

::: build123d_techdraw.testing.raster
    options:
      members:
        - ImageInput
        - RasterDiffResult
        - compare_images
        - assert_images_match
        - extract_embedded_pngs_from_svg
