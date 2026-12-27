"""Headless command-line interface for generating 2D technical drawings."""

from __future__ import annotations

import argparse
import runpy
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TypeAlias

import build123d as bd
from build123d.topology import Shape

from build123d_techdraw import __version__
from build123d_techdraw.core.booklet import DrawingBooklet
from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.core.step_pmi import StepPmiDocument, read_step_pmi
from build123d_techdraw.core.view import ViewType
from build123d_techdraw.layout.multiview import (
    FIRST_ANGLE,
    THIRD_ANGLE,
    MultiviewOptions,
    add_standard_multiview,
)
from build123d_techdraw.layout.pmi_projection import PmiProjectionOptions, PmiProjectionReport
from build123d_techdraw.renderers.theme import Theme

CLITarget: TypeAlias = Shape[Any] | StepPmiDocument | DrawingSheet | DrawingBooklet

_SUPPORTED_FORMATS: tuple[str, ...] = ("pdf", "svg", "dxf")
_STEP_SUFFIXES: tuple[str, ...] = (".step", ".stp")
_CANONICAL_NAMES: tuple[str, ...] = (
    "booklet",
    "drawing",
    "sheet",
    "part",
    "assembly",
    "model",
    "result",
    "shape",
)
_DEFAULT_VIEWS: list[ViewType] = [
    ViewType.FRONT,
    ViewType.TOP,
    ViewType.RIGHT,
    ViewType.ISOMETRIC,
]
_GENERIC_SHAPE_LABELS: frozenset[str] = frozenset(
    {"", "COMPOUND", "SOLID", "SHELL", "FACE", "WIRE", "VERTEX"}
)
_VIEW_ALIASES: dict[str, ViewType] = {
    "front": ViewType.FRONT,
    "top": ViewType.TOP,
    "right": ViewType.RIGHT,
    "left": ViewType.LEFT,
    "rear": ViewType.REAR,
    "bottom": ViewType.BOTTOM,
    "isometric": ViewType.ISOMETRIC,
    "iso": ViewType.ISOMETRIC,
    "isometric_left": ViewType.ISOMETRIC_LEFT,
    "iso_left": ViewType.ISOMETRIC_LEFT,
    "isometric_rear": ViewType.ISOMETRIC_REAR,
    "iso_rear": ViewType.ISOMETRIC_REAR,
}


class CLIError(Exception):
    """Raised when CLI inputs, scripts, or export options are invalid."""


def parse_theme(value: str) -> Theme:
    """Parse a CLI theme string into a :class:`Theme` enum value."""
    normalized = value.strip().lower().replace("-", "_").replace(" ", "_")
    try:
        return Theme.coerce(normalized)
    except ValueError as exc:
        raise CLIError(str(exc)) from exc


def parse_scale(value: str) -> float | str:
    """Parse a scale string (``'auto'``, float like ``'0.5'``, or ratio like ``'1:2'``)."""
    raw = value.strip()
    if raw.lower() == "auto":
        return "auto"
    if ":" in raw:
        parts = raw.split(":")
        if len(parts) != 2:
            raise CLIError(f"Invalid scale ratio '{value}'. Expected format like '1:2' or '2:1'.")
        try:
            num = float(parts[0].strip())
            den = float(parts[1].strip())
        except ValueError as exc:
            raise CLIError(f"Invalid scale ratio '{value}'. Both sides must be numbers.") from exc
        if num <= 0.0 or den <= 0.0:
            raise CLIError(f"Scale ratio '{value}' must use positive numbers.")
        return num / den
    try:
        scale_val = float(raw)
    except ValueError as exc:
        raise CLIError(
            f"Invalid scale '{value}'. Use 'auto', a number (e.g. 0.5), or a ratio (e.g. 1:2)."
        ) from exc
    if scale_val <= 0.0:
        raise CLIError(f"Scale '{value}' must be greater than zero.")
    return scale_val


def parse_views(value: str) -> list[ViewType]:
    """Parse a comma-separated list of view names into deduplicated :class:`ViewType` values."""
    tokens = [tok.strip().lower().replace("-", "_") for tok in value.split(",") if tok.strip()]
    if not tokens:
        raise CLIError("View list cannot be empty.")
    views: list[ViewType] = []
    for tok in tokens:
        if tok not in _VIEW_ALIASES:
            valid = ", ".join(sorted(_VIEW_ALIASES))
            raise CLIError(f"Unknown view '{tok}'. Valid views: {valid}.")
        vt = _VIEW_ALIASES[tok]
        if vt not in views:
            views.append(vt)
    return views


def resolve_output_and_format(
    input_path: Path,
    output: Path | None,
    fmt: str | None,
) -> tuple[Path, str]:
    """Resolve final output path and export format (``'pdf'``, ``'svg'``, or ``'dxf'``)."""
    norm_fmt: str | None = None
    if fmt is not None:
        norm_fmt = fmt.strip().lower().lstrip(".")
        if norm_fmt not in _SUPPORTED_FORMATS:
            raise CLIError(
                f"Unsupported output format '{fmt}'. Expected one of: {', '.join(_SUPPORTED_FORMATS)}."
            )

    if output is None:
        resolved_fmt = norm_fmt or "pdf"
        return Path(f"{input_path.stem}.{resolved_fmt}"), resolved_fmt

    if norm_fmt is not None:
        return output, norm_fmt

    suffix = output.suffix.lower().lstrip(".")
    if suffix not in _SUPPORTED_FORMATS:
        raise CLIError(
            f"Cannot infer output format from '{output}'. "
            f"Use a .pdf, .svg, or .dxf extension or pass --format."
        )
    return output, suffix


def _unwrap_target(value: Any, name: str) -> CLITarget | None:
    """Convert supported build123d / techdraw objects into a canonical :data:`CLITarget`."""
    if isinstance(value, (DrawingBooklet, DrawingSheet)):
        return value
    if isinstance(value, bd.BuildPart):
        part = value.part
        if not isinstance(part, Shape):
            raise CLIError(f"BuildPart '{name}' is empty (has no solid part).")
        return part
    if isinstance(value, bd.BuildSketch):
        sketch = value.sketch
        if not isinstance(sketch, Shape):
            raise CLIError(f"BuildSketch '{name}' is empty (has no sketch).")
        return sketch
    if isinstance(value, Shape):
        return value
    return None


def load_python_target(script_path: Path, var_name: str | None = None) -> CLITarget:
    """Execute a build123d Python script and extract its shape, sheet, or booklet."""
    script_dir = str(script_path.parent.resolve())
    inserted = False
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
        inserted = True
    try:
        namespace = runpy.run_path(str(script_path), run_name="__techdraw_input__")
    except Exception as exc:
        raise CLIError(f"Failed to execute '{script_path}': {exc}") from exc
    finally:
        if inserted and script_dir in sys.path:
            sys.path.remove(script_dir)

    if var_name is not None:
        if var_name not in namespace:
            raise CLIError(f"Symbol '{var_name}' was not found in '{script_path}'.")
        raw_value = namespace[var_name]
        if callable(raw_value) and not isinstance(raw_value, type):
            try:
                raw_value = raw_value()
            except Exception as exc:
                raise CLIError(f"Calling '{var_name}()' in '{script_path}' failed: {exc}") from exc
        target = _unwrap_target(raw_value, var_name)
        if target is None:
            raise CLIError(
                f"Symbol '{var_name}' in '{script_path}' has unsupported type "
                f"{type(raw_value).__name__}. Expected a build123d Shape, BuildPart, "
                f"DrawingSheet, or DrawingBooklet."
            )
        return target

    for name in _CANONICAL_NAMES:
        if name in namespace:
            candidate = _unwrap_target(namespace[name], name)
            if candidate is not None:
                return candidate

    booklets: list[DrawingBooklet] = []
    sheets: list[DrawingSheet] = []
    shapes: list[Shape[Any]] = []
    for name, value in namespace.items():
        if name.startswith("_"):
            continue
        candidate = _unwrap_target(value, name)
        if isinstance(candidate, DrawingBooklet):
            booklets.append(candidate)
        elif isinstance(candidate, DrawingSheet):
            sheets.append(candidate)
        elif isinstance(candidate, Shape):
            shapes.append(candidate)

    if booklets:
        return booklets[-1]
    if sheets:
        return sheets[-1]
    if shapes:
        return shapes[-1]

    raise CLIError(
        f"No build123d Shape, BuildPart, DrawingSheet, or DrawingBooklet found in '{script_path}'. "
        "Assign your model to 'part = ...' or pass --var NAME."
    )


def load_input_target(
    input_path: Path,
    var_name: str | None = None,
    *,
    include_pmi: bool = False,
) -> CLITarget:
    """Load a build123d Python script or STEP file into a :data:`CLITarget`."""
    if not input_path.is_file():
        raise CLIError(f"Input file not found: '{input_path}'.")

    suffix = input_path.suffix.lower()
    if suffix == ".py":
        if include_pmi:
            raise CLIError("--include-pmi can only be used with STEP (.step / .stp) input files.")
        return load_python_target(input_path, var_name=var_name)
    if suffix in _STEP_SUFFIXES:
        if var_name is not None:
            raise CLIError("--var can only be used with Python (.py) input scripts.")
        try:
            if include_pmi:
                return read_step_pmi(input_path)
            return bd.import_step(str(input_path))
        except Exception as exc:
            raise CLIError(f"Failed to import STEP file '{input_path}': {exc}") from exc

    raise CLIError(
        f"Unsupported input file '{input_path}'. Expected a .py script or .step/.stp file."
    )


def _apply_title_overrides(
    sheet: DrawingSheet,
    *,
    title: str | None = None,
    drawing_no: str | None = None,
    rev: str | None = None,
    author: str | None = None,
    material: str | None = None,
    finish: str | None = None,
    project: str | None = None,
) -> None:
    """Apply explicit CLI title-block overrides onto an existing :class:`DrawingSheet`."""
    if any(val is not None for val in (title, drawing_no, rev, author, material, finish, project)):
        sheet.set_title_block(
            title=title,
            drawing_no=drawing_no,
            rev=rev,
            author=author,
            material=material,
            finish=finish,
            project=project,
        )


def build_sheet_from_shape(
    shape: Shape[Any],
    input_path: Path,
    *,
    sheet_size: SheetSize,
    layout: str,
    scale: float | str,
    views: list[ViewType] | None,
    show_hidden: bool,
    auto_dimensions: bool,
    auto_centerlines: bool,
    title: str | None = None,
    drawing_no: str | None = None,
    rev: str | None = None,
    author: str | None = None,
    material: str | None = None,
    finish: str | None = None,
    project: str | None = None,
) -> DrawingSheet:
    """Wrap a 3D/2D :class:`Shape` into a dimensioned multiview :class:`DrawingSheet`."""
    sheet = DrawingSheet(sheet_size=sheet_size)
    shape_label = shape.label.strip().upper()
    if title is not None:
        resolved_title = title
    elif shape_label not in _GENERIC_SHAPE_LABELS:
        resolved_title = shape_label.replace("_", " ").replace("-", " ")
    else:
        resolved_title = input_path.stem.replace("_", " ").replace("-", " ").upper()
    resolved_dwg_no = drawing_no if drawing_no is not None else input_path.stem.upper()

    sheet.set_title_block(
        title=resolved_title,
        drawing_no=resolved_dwg_no,
        rev=rev,
        author=author,
        material=material,
        finish=finish,
        project=project,
        third_angle=(layout == THIRD_ANGLE),
    )

    add_standard_multiview(
        sheet=sheet,
        shape=shape,
        options=MultiviewOptions(
            views=list(_DEFAULT_VIEWS if views is None else views),
            layout=layout,
            scale=scale,
            show_hidden=show_hidden,
            auto_dimensions=auto_dimensions,
            auto_centerlines=auto_centerlines,
        ),
    )
    return sheet


def _export_single_sheet(
    sheet: DrawingSheet,
    output_path: Path,
    fmt: str,
    theme: Theme,
    *,
    flat_pattern: bool,
) -> list[Path]:
    """Export a single :class:`DrawingSheet` to PDF, SVG, or DXF."""
    out_str = str(output_path)
    if fmt == "svg":
        sheet.export_svg(out_str, theme=theme)
    elif fmt == "pdf":
        sheet.export_pdf(out_str, theme=theme)
    elif fmt == "dxf":
        sheet.export_dxf(out_str, flat_pattern=flat_pattern)
    else:
        raise CLIError(f"Unsupported output format '{fmt}'.")
    return [output_path]


def export_target(
    target: DrawingSheet | DrawingBooklet,
    output_path: Path,
    fmt: str,
    theme: Theme,
    *,
    flat_pattern: bool = False,
) -> list[Path]:
    """Export a :class:`DrawingSheet` or :class:`DrawingBooklet` and return written file paths."""
    if isinstance(target, DrawingSheet):
        return _export_single_sheet(target, output_path, fmt, theme, flat_pattern=flat_pattern)

    if not target.sheets:
        raise CLIError("DrawingBooklet contains no sheets to export.")

    if fmt == "pdf":
        target.export_pdf(str(output_path), theme=theme)
        return [output_path]

    if len(target.sheets) == 1:
        return _export_single_sheet(
            target.sheets[0], output_path, fmt, theme, flat_pattern=flat_pattern
        )

    if fmt == "svg":
        out_dir = output_path.with_suffix("") if output_path.suffix else output_path
        exported = target.export_svgs(str(out_dir), theme=theme)
        return [Path(p) for p in exported]

    raise CLIError(
        "DXF export supports only single-sheet drawings; cannot export multi-sheet DrawingBooklet to DXF."
    )


def _report_pmi_diagnostics(pmi: StepPmiDocument, report: PmiProjectionReport) -> None:
    """Print STEP PMI warnings and skipped entity notices to stderr."""
    if not (pmi.dimensions or pmi.datums or pmi.geometric_tolerances):
        source = str(pmi.source_path) if pmi.source_path is not None else "STEP input"
        if pmi.presentations:
            print(
                f"[PMI INFO] No semantic PMI entities found in '{source}'; "
                f"found {len(pmi.presentations)} graphic presentation(s).",
                file=sys.stderr,
            )
        else:
            print(
                f"[PMI WARNING] No semantic PMI entities found in '{source}'.",
                file=sys.stderr,
            )
    for warning in report.warnings:
        print(f"[PMI WARNING] {warning}", file=sys.stderr)
    for skipped in report.skipped:
        print(f"[PMI SKIPPED] {skipped}", file=sys.stderr)


def _run_lint_checks(target: DrawingSheet | DrawingBooklet, *, strict: bool) -> int:
    """Run :func:`run_sheet_lint` across target sheet(s) and return exit code (0 or 2)."""
    sheets = target.sheets if isinstance(target, DrawingBooklet) else [target]
    issue_count = 0
    for idx, sheet in enumerate(sheets, start=1):
        label = sheet.title_info.drawing_no or f"Sheet {idx}"
        for issue in sheet.lint():
            issue_count += 1
            print(
                f"[LINT {issue.severity}] {label}: {issue.code} - {issue.message}",
                file=sys.stderr,
            )
    if strict and issue_count > 0:
        return 2
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the top-level ``techdraw`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="techdraw",
        description="Headless CLI for generating 2D ISO/ASME technical drawings from build123d.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)
    gen = subparsers.add_parser(
        "generate",
        help="Generate a PDF, SVG, or DXF drawing from a build123d .py script or .step file.",
    )
    gen.add_argument(
        "input",
        type=Path,
        help="Input build123d Python script (.py) or STEP file (.step / .stp).",
    )
    gen.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output file path (.pdf, .svg, .dxf). Defaults to <input_stem>.<format> in CWD.",
    )
    gen.add_argument(
        "-f",
        "--format",
        dest="fmt",
        choices=_SUPPORTED_FORMATS,
        default=None,
        help="Override output format (defaults to extension of -o, or 'pdf').",
    )
    gen.add_argument(
        "--size",
        default="A3",
        help="Sheet size (e.g. A3, A4, A3_PORTRAIT, LETTER). Default: A3.",
    )
    gen.add_argument(
        "--theme",
        default="dark_blueprint",
        help="Color theme (dark_blueprint, iso_white, print, white). Default: dark_blueprint.",
    )
    gen.add_argument(
        "--layout",
        choices=(FIRST_ANGLE, THIRD_ANGLE),
        default=FIRST_ANGLE,
        help="Projection method (ISO first_angle default, or ASME third_angle).",
    )
    gen.add_argument(
        "--scale",
        default="auto",
        help="Drawing scale: 'auto', float (e.g. 0.5), or ratio (e.g. 1:2, 2:1). Default: auto.",
    )
    gen.add_argument(
        "--views",
        default=None,
        help="Comma-separated view list (e.g. front,top,right,iso).",
    )
    gen.add_argument(
        "--hidden",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Show hidden edges in orthographic views (default: enabled).",
    )
    gen.add_argument(
        "--auto-dimensions",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "Automatically place ISO 129-1 dimensions "
            "(default: enabled; disabled when --include-pmi is set)."
        ),
    )
    gen.add_argument(
        "--include-pmi",
        action="store_true",
        default=False,
        help=(
            "Read STEP AP242 semantic PMI (datums, dimensions, GD&T) and project onto views "
            "(STEP inputs only; suppresses --auto-dimensions unless explicitly enabled)."
        ),
    )
    gen.add_argument(
        "--centerlines",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Automatically add centermarks and centerlines (default: enabled).",
    )
    gen.add_argument(
        "--flat-pattern",
        action="store_true",
        default=False,
        help="For DXF output, export 1:1 unannotated geometry instead of full drawing sheet.",
    )
    gen.add_argument(
        "--var",
        default=None,
        help="Variable or zero-argument factory name to load from a .py input script.",
    )

    tb_group = gen.add_argument_group("title block metadata")
    tb_group.add_argument("--title", default=None, help="Override title block drawing title.")
    tb_group.add_argument("--drawing-no", default=None, help="Override title block drawing number.")
    tb_group.add_argument("--rev", default=None, help="Override revision string.")
    tb_group.add_argument("--author", default=None, help="Override author / drawn-by field.")
    tb_group.add_argument("--material", default=None, help="Override material specification.")
    tb_group.add_argument("--finish", default=None, help="Override surface finish field.")
    tb_group.add_argument("--project", default=None, help="Override project name.")

    lint_group = gen.add_argument_group("quality checks")
    lint_group.add_argument(
        "--lint",
        action="store_true",
        default=False,
        help="Run drawing linter and print any issues to stderr.",
    )
    lint_group.add_argument(
        "--strict",
        action="store_true",
        default=False,
        help="Implies --lint and exit with code 2 if any lint issues are detected.",
    )
    gen.add_argument(
        "-q",
        "--quiet",
        action="store_true",
        default=False,
        help="Suppress stdout path confirmation.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point returning a POSIX exit code."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        try:
            sheet_size = SheetSize.coerce(args.size)
        except (TypeError, ValueError) as exc:
            raise CLIError(str(exc)) from exc

        theme = parse_theme(args.theme)
        scale = parse_scale(args.scale)
        views = parse_views(args.views) if args.views is not None else None
        output_path, fmt = resolve_output_and_format(args.input, args.output, args.fmt)

        auto_dimensions = (
            (not args.include_pmi) if args.auto_dimensions is None else args.auto_dimensions
        )

        target = load_input_target(
            args.input,
            var_name=args.var,
            include_pmi=args.include_pmi,
        )
        if isinstance(target, (Shape, StepPmiDocument)):
            shape = target.shape if isinstance(target, StepPmiDocument) else target
            sheet = build_sheet_from_shape(
                shape,
                args.input,
                sheet_size=sheet_size,
                layout=args.layout,
                scale=scale,
                views=views,
                show_hidden=args.hidden,
                auto_dimensions=auto_dimensions,
                auto_centerlines=args.centerlines,
                title=args.title,
                drawing_no=args.drawing_no,
                rev=args.rev,
                author=args.author,
                material=args.material,
                finish=args.finish,
                project=args.project,
            )
            if isinstance(target, StepPmiDocument):
                pmi_report = sheet.add_pmi(
                    target,
                    options=PmiProjectionOptions(run_lint=False),
                )
                _report_pmi_diagnostics(target, pmi_report)
            render_target: DrawingSheet | DrawingBooklet = sheet
        elif isinstance(target, DrawingSheet):
            _apply_title_overrides(
                target,
                title=args.title,
                drawing_no=args.drawing_no,
                rev=args.rev,
                author=args.author,
                material=args.material,
                finish=args.finish,
                project=args.project,
            )
            render_target = target
        else:
            render_target = target

        written = export_target(
            render_target,
            output_path,
            fmt,
            theme,
            flat_pattern=args.flat_pattern,
        )
        if not args.quiet:
            for path in written:
                print(path)

        if args.lint or args.strict:
            return _run_lint_checks(render_target, strict=args.strict)
        return 0
    except CLIError as exc:
        print(f"techdraw: error: {exc}", file=sys.stderr)
        return 1
