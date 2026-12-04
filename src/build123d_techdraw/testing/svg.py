"""Vector and raster SVG visual regression comparison helpers."""

from __future__ import annotations

import importlib
import io
import os
import re
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, TypeAlias

from PIL import Image

from build123d_techdraw.renderers.theme import THEME_COLORS, Theme
from build123d_techdraw.testing._common import (
    UPDATE_GOLDENS_ENV_VAR,
    format_unified_diff,
    resolve_diff_dir,
    sanitize_artifact_stem,
    should_update_goldens,
    write_text_artifact,
)
from build123d_techdraw.testing.raster import RasterDiffResult, compare_images

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet

SvgInput: TypeAlias = "DrawingSheet | Path | str"
SvgCompareMode: TypeAlias = Literal["exact", "canonical", "raster", "both"]
SvgRasterBackend: TypeAlias = Literal["matplotlib", "playwright"]

_VALID_MODES: frozenset[str] = frozenset({"exact", "canonical", "raster", "both"})
_VALID_BACKENDS: frozenset[str] = frozenset({"matplotlib", "playwright"})
_XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
_PNG_DATA_URI_RE = re.compile(
    r"^data:image/png(?:;[^;,]+)*;base64,(.*)$", flags=re.IGNORECASE | re.DOTALL
)
_PREINSTALLED_CHROMIUM = Path("/opt/pw-browsers/chromium")
_PRESERVE_TEXT_TAGS = frozenset({"text", "tspan", "style", "script"})


@dataclass(frozen=True)
class SvgDiffResult:
    """Comparison result between an actual SVG and an expected SVG baseline."""

    passed: bool
    mode: SvgCompareMode
    exact_match: bool
    structural_match: bool | None = None
    unified_diff: str = ""
    embedded_image_results: tuple[RasterDiffResult, ...] = ()
    raster_result: RasterDiffResult | None = None
    diff_artifact_paths: tuple[Path, ...] = ()


def _is_svg_xml_string(value: str) -> bool:
    return value.lstrip().startswith("<")


def _detect_svg_theme(svg_code: str, theme: Theme | str | None) -> Theme:
    if theme is not None:
        return Theme.coerce(theme)
    head = svg_code[:4096]
    if "theme-iso-white" in head:
        return Theme.ISO_WHITE
    return Theme.DARK_BLUEPRINT


def _coerce_svg_text(source: SvgInput, *, theme: Theme | str | None = None) -> str:
    from build123d_techdraw.core.sheet import DrawingSheet

    if isinstance(source, DrawingSheet):
        resolved = Theme.coerce(theme) if theme is not None else Theme.DARK_BLUEPRINT
        return source.to_svg(theme=resolved)
    if isinstance(source, Path):
        return source.read_text(encoding="utf-8")
    if isinstance(source, str):
        if _is_svg_xml_string(source):
            return source
        return Path(source).read_text(encoding="utf-8")
    raise TypeError(f"Expected DrawingSheet, Path, or SVG str; got {type(source).__name__}")


def _decode_png_data_uri(href: str) -> Image.Image | None:
    import base64

    match = _PNG_DATA_URI_RE.match(href.strip())
    if not match:
        return None
    b64_payload = re.sub(r"\s+", "", match.group(1))
    raw_bytes = base64.b64decode(b64_payload)
    with Image.open(io.BytesIO(raw_bytes)) as img:
        return img.convert("RGBA")


def _canonicalize_svg(
    svg_text: str, *, extract_embedded_pngs: bool
) -> tuple[str, list[Image.Image]]:
    """Return multi-line canonical XML plus extracted embedded PNG layers."""
    root = ET.fromstring(svg_text)
    images: list[Image.Image] = []

    for elem in root.iter():
        local_tag = elem.tag.rsplit("}", 1)[-1] if "}" in elem.tag else elem.tag
        if local_tag not in _PRESERVE_TEXT_TAGS and elem.text is not None and not elem.text.strip():
            elem.text = None
        if elem.tail is not None and not elem.tail.strip():
            elem.tail = None

        if extract_embedded_pngs and local_tag == "image":
            for attr_name in ("href", _XLINK_HREF):
                href = elem.attrib.get(attr_name)
                if not href:
                    continue
                decoded = _decode_png_data_uri(href)
                if decoded is not None:
                    placeholder = f"data:image/png;base64,__TECHDRAW_EMBEDDED_PNG_{len(images)}__"
                    elem.attrib[attr_name] = placeholder
                    images.append(decoded)
                    break

    raw_xml = ET.tostring(root, encoding="unicode")
    canon_xml = ET.canonicalize(raw_xml)
    canon_root = ET.fromstring(canon_xml)
    ET.indent(canon_root, space="  ")
    return ET.tostring(canon_root, encoding="unicode"), images


def rasterize_svg(
    svg: SvgInput,
    *,
    theme: Theme | str | None = None,
    dpi: int = 150,
    backend: SvgRasterBackend = "matplotlib",
) -> Image.Image:
    """Rasterize an SVG drawing or ``DrawingSheet`` to an RGBA ``PIL.Image``.

    Args:
        svg: A ``DrawingSheet``, path to an ``.svg`` file, or SVG XML string.
        theme: Explicit theme override; auto-detected from the SVG root class when ``None``.
        dpi: Target rasterization resolution in dots per inch (must be positive).
        backend: ``"matplotlib"`` (deterministic offline vector parser, default) or
            ``"playwright"`` (Chromium headless browser render).
    """
    if dpi <= 0:
        raise ValueError(f"dpi must be positive, got {dpi}")
    if backend not in _VALID_BACKENDS:
        raise ValueError(
            f"Unknown SVG raster backend {backend!r}; expected 'matplotlib' or 'playwright'."
        )

    svg_code = _coerce_svg_text(svg, theme=theme)
    resolved_theme = _detect_svg_theme(svg_code, theme)

    if backend == "matplotlib":
        os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib")
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        from build123d_techdraw.renderers.pdf import PDFRenderer

        w_mm, h_mm = PDFRenderer._parse_svg_dimensions_mm(svg_code)
        fig = plt.figure(figsize=(w_mm / 25.4, h_mm / 25.4), dpi=dpi)
        try:
            ax = fig.add_axes((0.0, 0.0, 1.0, 1.0))
            PDFRenderer._render_svg_to_ax(ax, svg_code, w_mm, h_mm, THEME_COLORS[resolved_theme])
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=dpi)
            buf.seek(0)
            with Image.open(buf) as img:
                return img.convert("RGBA")
        finally:
            plt.close(fig)

    try:
        pw_sync_api = importlib.import_module("playwright.sync_api")
    except ImportError as exc:
        raise ImportError(
            "The 'playwright' SVG backend requires playwright to be installed "
            "(e.g. `pip install playwright && playwright install chromium`)."
        ) from exc

    body = svg_code.split("?>", 1)[1] if svg_code.lstrip().startswith("<?xml") else svg_code
    launch: dict[str, Any] = {}
    exe = os.environ.get("CHROMIUM_PATH") or (
        str(_PREINSTALLED_CHROMIUM) if _PREINSTALLED_CHROMIUM.exists() else shutil.which("chromium")
    )
    if exe:
        launch["executable_path"] = exe

    with pw_sync_api.sync_playwright() as pw:
        browser = pw.chromium.launch(**launch)
        try:
            page = browser.new_page(device_scale_factor=dpi / 96.0)
            page.set_content(
                "<!doctype html><style>html,body{margin:0}svg{display:block}</style>" + body
            )
            dims = page.evaluate(
                "() => { const r = document.querySelector('svg').getBoundingClientRect();"
                " return [Math.ceil(r.width), Math.ceil(r.height)]; }"
            )
            page.set_viewport_size({"width": max(int(dims[0]), 1), "height": max(int(dims[1]), 1)})
            png_bytes = page.locator("svg").first.screenshot(animations="disabled")
        finally:
            browser.close()

    with Image.open(io.BytesIO(png_bytes)) as img:
        return img.convert("RGBA")


def compare_svgs(
    actual: SvgInput,
    expected: SvgInput,
    *,
    mode: SvgCompareMode = "canonical",
    theme: Theme | str | None = None,
    dpi: int = 150,
    raster_backend: SvgRasterBackend = "matplotlib",
    min_ssim: float = 1.0,
    max_diff_pixel_ratio: float = 0.0,
    pixel_tolerance: int = 0,
    embedded_min_ssim: float = 0.985,
    embedded_max_diff_pixel_ratio: float = 0.015,
    embedded_pixel_tolerance: int = 4,
    diff_dir: Path | str | None = None,
    label: str = "svg",
) -> SvgDiffResult:
    """Compare two SVGs structurally, raster-wise, or both.

    Args:
        actual: Actual ``DrawingSheet``, SVG file path, or SVG XML string.
        expected: Expected ``DrawingSheet``, SVG file path, or SVG XML string.
        mode: ``"exact"`` (byte-exact XML string), ``"canonical"`` (canonicalized XML DOM
            plus perceptual comparison of embedded base64 PNG layers, default), ``"raster"``
            (rasterized image diff), or ``"both"`` (``"canonical"`` + ``"raster"``).
        theme: Theme applied when ``actual``/``expected`` is a ``DrawingSheet`` or during
            rasterization; when ``None``, auto-detected from ``expected`` if available.
        dpi: Rasterization DPI used for ``"raster"`` and ``"both"`` modes.
        raster_backend: SVG rasterizer backend (``"matplotlib"`` or ``"playwright"``).
        min_ssim: Minimum SSIM for raster mode (default ``1.0`` = pixel-perfect).
        max_diff_pixel_ratio: Max failing pixel fraction for raster mode (default ``0.0``).
        pixel_tolerance: Per-channel tolerance for raster mode (default ``0``).
        embedded_min_ssim: Minimum SSIM for embedded GPU ``<image>`` PNGs in canonical mode.
        embedded_max_diff_pixel_ratio: Max failing pixel fraction for embedded PNGs.
        embedded_pixel_tolerance: Per-channel tolerance for embedded PNGs.
        diff_dir: Optional directory for diagnostic artifacts (defaults to ``TECHDRAW_DIFF_DIR``).
        label: Diagnostic label used for artifact filenames and error messages.
    """
    if mode not in _VALID_MODES:
        raise ValueError(
            f"Unknown SVG compare mode {mode!r}; expected 'exact', 'canonical', 'raster', or 'both'."
        )

    expected_text = _coerce_svg_text(expected, theme=theme)
    effective_theme = theme if theme is not None else _detect_svg_theme(expected_text, None)
    actual_text = _coerce_svg_text(actual, theme=effective_theme)

    exact_match = actual_text == expected_text
    resolved_diff_dir = resolve_diff_dir(diff_dir)
    stem = sanitize_artifact_stem(label)
    artifacts: list[Path] = []

    structural_match: bool | None = None
    unified_diff = ""
    embedded_results: list[RasterDiffResult] = []

    if mode == "exact":
        structural_match = exact_match
        if not exact_match:
            unified_diff = format_unified_diff(
                expected_text, actual_text, fromfile="expected.svg", tofile="actual.svg"
            )
    elif mode in ("canonical", "both"):
        act_canon, act_imgs = _canonicalize_svg(actual_text, extract_embedded_pngs=True)
        exp_canon, exp_imgs = _canonicalize_svg(expected_text, extract_embedded_pngs=True)
        dom_match = act_canon == exp_canon
        if not dom_match:
            unified_diff = format_unified_diff(
                exp_canon,
                act_canon,
                fromfile="expected.canonical.svg",
                tofile="actual.canonical.svg",
            )

        imgs_match = len(act_imgs) == len(exp_imgs)
        if not imgs_match:
            note = f"Embedded PNG layer count mismatch: actual={len(act_imgs)} vs expected={len(exp_imgs)}"
            unified_diff = f"{note}\n{unified_diff}".strip() if unified_diff else note
        else:
            for idx, (act_im, exp_im) in enumerate(zip(act_imgs, exp_imgs, strict=True)):
                emb_diff_path = (
                    resolved_diff_dir / f"{stem}_embedded_{idx}_diff.png"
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
                    imgs_match = False
                    if emb_res.diff_image_path is not None:
                        artifacts.append(emb_res.diff_image_path)

        structural_match = dom_match and imgs_match

    raster_result: RasterDiffResult | None = None
    if mode in ("raster", "both"):
        act_raster = rasterize_svg(
            actual_text, theme=effective_theme, dpi=dpi, backend=raster_backend
        )
        exp_raster = rasterize_svg(
            expected_text, theme=effective_theme, dpi=dpi, backend=raster_backend
        )
        is_pixel_perfect = min_ssim >= 1.0 and max_diff_pixel_ratio == 0.0 and pixel_tolerance == 0
        raster_diff_path = (
            resolved_diff_dir / f"{stem}_diff.png" if resolved_diff_dir is not None else None
        )
        raster_result = compare_images(
            act_raster,
            exp_raster,
            min_ssim=min_ssim,
            max_diff_pixel_ratio=max_diff_pixel_ratio,
            pixel_tolerance=pixel_tolerance,
            pixel_perfect=is_pixel_perfect,
            save_diff_to=raster_diff_path,
        )
        if not raster_result.passed and raster_result.diff_image_path is not None:
            artifacts.append(raster_result.diff_image_path)

    passed = True
    if structural_match is not None:
        passed = passed and structural_match
    if raster_result is not None:
        passed = passed and raster_result.passed

    if not passed and resolved_diff_dir is not None:
        artifacts.append(write_text_artifact(resolved_diff_dir / f"{stem}_actual.svg", actual_text))
        if unified_diff:
            artifacts.append(
                write_text_artifact(resolved_diff_dir / f"{stem}_diff.txt", unified_diff)
            )

    return SvgDiffResult(
        passed=passed,
        mode=mode,
        exact_match=exact_match,
        structural_match=structural_match,
        unified_diff=unified_diff,
        embedded_image_results=tuple(embedded_results),
        raster_result=raster_result,
        diff_artifact_paths=tuple(artifacts),
    )


def assert_svg_matches(
    actual: SvgInput,
    expected: Path | str,
    *,
    mode: SvgCompareMode = "canonical",
    theme: Theme | str | None = None,
    dpi: int = 150,
    raster_backend: SvgRasterBackend = "matplotlib",
    min_ssim: float = 1.0,
    max_diff_pixel_ratio: float = 0.0,
    pixel_tolerance: int = 0,
    embedded_min_ssim: float = 0.985,
    embedded_max_diff_pixel_ratio: float = 0.015,
    embedded_pixel_tolerance: int = 4,
    diff_dir: Path | str | None = None,
    label: str | None = None,
    update: bool | None = None,
) -> SvgDiffResult:
    """Assert that ``actual`` SVG matches the ``expected`` baseline, supporting golden updates."""
    is_path_target = isinstance(expected, Path) or (
        isinstance(expected, str) and not _is_svg_xml_string(expected)
    )
    resolved_label = label or (Path(expected).name if is_path_target else "svg")

    if should_update_goldens(update) and is_path_target:
        target_path = Path(expected)
        inferred_theme = theme
        if inferred_theme is None and target_path.stem.endswith("_white"):
            inferred_theme = Theme.ISO_WHITE
        actual_text = _coerce_svg_text(actual, theme=inferred_theme)
        write_text_artifact(target_path, actual_text)
        return SvgDiffResult(passed=True, mode=mode, exact_match=True, structural_match=True)

    if is_path_target and not Path(expected).exists():
        raise AssertionError(
            f"Missing golden baseline SVG for {resolved_label!r}: {expected}. "
            f"Re-run with {UPDATE_GOLDENS_ENV_VAR}=1 to create it."
        )

    result = compare_svgs(
        actual,
        expected,
        mode=mode,
        theme=theme,
        dpi=dpi,
        raster_backend=raster_backend,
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
        parts = [f"SVG regression detected for {resolved_label!r} (mode={mode!r})"]
        if result.raster_result is not None and not result.raster_result.passed:
            r = result.raster_result
            parts.append(
                f"raster: ssim={r.ssim:.5f}, diff_pixel_ratio={r.diff_pixel_ratio:.5f}, "
                f"max_abs_diff={r.max_abs_diff}"
            )
        failed_emb = [
            f"#{i}(ssim={r.ssim:.5f}, ratio={r.diff_pixel_ratio:.5f})"
            for i, r in enumerate(result.embedded_image_results)
            if not r.passed
        ]
        if failed_emb:
            parts.append("embedded_pngs=" + ", ".join(failed_emb))
        if result.diff_artifact_paths:
            parts.append("artifacts=" + ", ".join(str(p) for p in result.diff_artifact_paths))
        header = "; ".join(parts)
        if result.unified_diff:
            raise AssertionError(f"{header}\n{result.unified_diff}")
        raise AssertionError(header)
    return result
