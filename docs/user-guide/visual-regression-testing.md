# Visual Regression Testing (CI/CD)

`build123d_techdraw.testing` provides a public visual regression harness for downstream CAD projects and GitHub Actions CI pipelines to verify **SVG**, **vector PDF 1.4**, and **raster PNG** drawings against committed golden baselines.

---

## Installation

Structural XML SVG diffing and pure-Python vector PDF stream diffing work out of the box. Install the optional `testing` extra for perceptual SSIM image diffs and Google PDFium (`pypdfium2`) PDF rasterization:

=== "uv"

    ```bash
    uv add --dev "build123d-techdraw[testing]"
    ```

=== "pip"

    ```bash
    pip install "build123d-techdraw[testing]"
    ```

---

## SVG Golden Testing

`assert_svg_matches` accepts a `DrawingSheet`, SVG file path, or raw SVG string and supports four comparison modes:

| Mode | Behaviour |
| :--- | :--- |
| `"canonical"` *(default)* | Normalizes XML attributes/indentation and compares embedded `<image data:image/png;base64,...>` GPU layers perceptually via SSIM. |
| `"exact"` | Byte-exact UTF-8 XML string comparison with unified diff output. |
| `"raster"` | Rasterizes both SVGs via `rasterize_svg` and runs pixel-perfect (or SSIM-bounded) comparison. |
| `"both"` | Runs `"canonical"` and `"raster"` together. |

```python
from pathlib import Path
import build123d as bd
from build123d_techdraw import BuildDrawing, FrontView, SheetSize, Theme
from build123d_techdraw.testing import assert_svg_matches


def test_bracket_svg_golden() -> None:
    part = bd.Box(40.0, 25.0, 10.0)
    with BuildDrawing(sheet_size=SheetSize.A4_LANDSCAPE, drawing_no="BRK-01") as sheet:
        FrontView(part, center=(120.0, 105.0), scale=1.5)

    assert_svg_matches(
        sheet,
        Path("tests/goldens/bracket_white.svg"),
        mode="canonical",
        theme=Theme.ISO_WHITE,
    )
```

---

## Vector & Raster PDF Golden Testing

`assert_pdf_matches` accepts a `DrawingSheet`, `DrawingBooklet`, file path, or raw PDF bytes:

- **Vector layer (`mode="vector"`):** Decompresses `FlateDecode` content streams, checks page count, `/MediaBox` dimensions in mm, `/Outlines` bookmarks, normalized PDF vector/text streams per page, and embedded Image XObjects (`/SMask` alpha composited).
- **Raster layer (`mode="raster"`):** Renders every page with Google PDFium (`pypdfium2`) at `dpi` (default `150`) and performs pixel-perfect or perceptual comparison with 3-panel `[Expected | Actual | Diff]` PNG artifacts.
- **Combined (`mode="both"`, default):** Runs both layers together.

```python
from pathlib import Path
from build123d_techdraw import Theme
from build123d_techdraw.testing import assert_pdf_matches


def test_bracket_pdf_golden(sheet) -> None:
    assert_pdf_matches(
        sheet,
        Path("tests/goldens/bracket.pdf"),
        mode="both",
        theme=Theme.ISO_WHITE,
        dpi=150,
    )
```

---

## Updating Baselines & GitHub Actions Artifacts

Two environment variables streamline local baseline updates and CI debugging:

- `TECHDRAW_UPDATE_GOLDENS=1` — writes missing or updated golden files in place instead of failing:
  ```bash
  TECHDRAW_UPDATE_GOLDENS=1 uv run pytest tests/test_drawings.py
  ```
- `TECHDRAW_DIFF_DIR=test-diffs` — writes diagnostic failure artifacts (`*_actual.*`, `*_diff.txt`, and 3-panel `*_diff.png`) on regression so GitHub Actions can upload them:

```yaml
name: Drawing Regression CI
on: [push, pull_request]

jobs:
  verify-drawings:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v7
      - run: uv sync --all-extras --all-groups
      - name: Run visual regression suite
        env:
          TECHDRAW_DIFF_DIR: test-diffs
        run: uv run pytest
      - name: Upload visual diffs on failure
        if: failure()
        uses: actions/upload-artifact@v7
        with:
          name: drawing-visual-diffs
          path: test-diffs/
          if-no-files-found: ignore
```
