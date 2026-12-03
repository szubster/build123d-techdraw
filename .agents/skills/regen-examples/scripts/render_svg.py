"""Rasterize drawing SVGs to PNG so an agent (or a human) can look at them.

Uses Playwright's Chromium when available (`uv run --with playwright python ...`),
or falls back to the offline Matplotlib `PDFRenderer._render_svg_to_ax` backend when
Playwright is not installed. Usage:

    uv run python .agents/skills/regen-examples/scripts/render_svg.py \
        [--out DIR] [--scale 1.5] [--backend auto|playwright|matplotlib] FILE.svg ...

With no files, renders every SVG under examples/output/ that differs from git HEAD.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PREINSTALLED_CHROMIUM = Path("/opt/pw-browsers/chromium")


def _strip_xml_decl(text: str) -> str:
    return text.split("?>", 1)[1] if text.lstrip().startswith("<?xml") else text


def changed_svgs() -> list[Path]:
    out = subprocess.run(
        ["git", "status", "--porcelain", "--", "examples/output/*.svg"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [Path(line[3:]) for line in out.splitlines() if line.strip()]


def _render_playwright(files: list[Path], out_dir: Path, scale: float) -> None:
    from playwright.sync_api import sync_playwright

    launch: dict[str, object] = {}
    exe = os.environ.get("CHROMIUM_PATH") or (
        str(PREINSTALLED_CHROMIUM) if PREINSTALLED_CHROMIUM.exists() else shutil.which("chromium")
    )
    if exe:
        launch["executable_path"] = exe

    with sync_playwright() as pw:
        browser = pw.chromium.launch(**launch)
        page = browser.new_page(device_scale_factor=scale)
        for svg in files:
            page.set_content(
                "<!doctype html><style>html,body{margin:0}svg{display:block}</style>"
                + _strip_xml_decl(svg.read_text(encoding="utf-8"))
            )
            w, h = page.evaluate(
                "() => { const r = document.querySelector('svg').getBoundingClientRect();"
                " return [Math.ceil(r.width), Math.ceil(r.height)]; }"
            )
            page.set_viewport_size({"width": max(w, 1), "height": max(h, 1)})
            target = out_dir / (svg.stem + ".png")
            page.locator("svg").first.screenshot(path=str(target), animations="disabled")
            print(target)
        browser.close()


def _render_matplotlib(files: list[Path], out_dir: Path, scale: float) -> None:
    os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "techdraw-mpl"))
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from build123d_techdraw.renderers.pdf import PDFRenderer
    from build123d_techdraw.renderers.theme import THEME_COLORS, Theme

    dpi = max(96, int(round(120 * scale)))
    for svg in files:
        svg_code = svg.read_text(encoding="utf-8")
        theme = Theme.ISO_WHITE if svg.stem.endswith("_white") else Theme.DARK_BLUEPRINT
        m = re.search(r'viewBox="0 0 ([0-9.]+) ([0-9.]+)"', svg_code)
        w_mm, h_mm = (float(m.group(1)), float(m.group(2))) if m else (420.0, 297.0)
        fig = plt.figure(figsize=(w_mm / 25.4, h_mm / 25.4), dpi=dpi)
        ax = fig.add_axes((0.0, 0.0, 1.0, 1.0))
        PDFRenderer._render_svg_to_ax(ax, svg_code, w_mm, h_mm, THEME_COLORS[theme])
        target = out_dir / (svg.stem + ".png")
        fig.savefig(target, dpi=dpi, pad_inches=0.0)
        plt.close(fig)
        print(target)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument(
        "--out", type=Path, default=Path(tempfile.gettempdir()) / "techdraw-renders"
    )
    parser.add_argument("--scale", type=float, default=1.5, help="device pixels per CSS px")
    parser.add_argument("--backend", choices=("auto", "playwright", "matplotlib"), default="auto")
    args = parser.parse_args()

    files = args.files or changed_svgs()
    if not files:
        print("No changed SVGs under examples/output/.")
        return 0
    args.out.mkdir(parents=True, exist_ok=True)

    if args.backend in ("auto", "playwright"):
        try:
            _render_playwright(files, args.out, args.scale)
            return 0
        except ImportError:
            if args.backend == "playwright":
                print(
                    "playwright missing: run via `uv run --with playwright python ...`",
                    file=sys.stderr,
                )
                return 2

    _render_matplotlib(files, args.out, args.scale)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
