"""Tests for the headless ``techdraw`` CLI tool."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import build123d as bd
import pytest
from ezdxf.filemanagement import readfile as read_dxf

from build123d_techdraw.cli import (
    CLIError,
    _report_pmi_diagnostics,
    main,
    parse_scale,
    parse_theme,
    parse_views,
    resolve_output_and_format,
)
from build123d_techdraw.core.step_pmi import StepPmiDocument
from build123d_techdraw.core.view import ViewType
from build123d_techdraw.layout.pmi_projection import PmiProjectionReport
from build123d_techdraw.renderers.theme import Theme
from tests.test_step_pmi import _write_ap242_fixture


def test_parse_scale_variants() -> None:
    assert parse_scale("auto") == "auto"
    assert parse_scale(" AUTO ") == "auto"
    assert parse_scale("0.5") == pytest.approx(0.5)
    assert parse_scale("1:2") == pytest.approx(0.5)
    assert parse_scale("2:1") == pytest.approx(2.0)

    for bad in ("0", "-1", "1:0", "1:2:3", "abc", "a:b"):
        with pytest.raises(CLIError):
            parse_scale(bad)


def test_parse_theme_variants() -> None:
    assert parse_theme("dark_blueprint") == Theme.DARK_BLUEPRINT
    assert parse_theme("dark") == Theme.DARK_BLUEPRINT
    assert parse_theme("iso_white") == Theme.ISO_WHITE
    assert parse_theme("ISO-WHITE") == Theme.ISO_WHITE
    assert parse_theme("print") == Theme.ISO_WHITE
    assert parse_theme("white") == Theme.ISO_WHITE

    with pytest.raises(CLIError):
        parse_theme("neon_pink")


def test_parse_views_variants() -> None:
    assert parse_views("front, top, iso, front") == [
        ViewType.FRONT,
        ViewType.TOP,
        ViewType.ISOMETRIC,
    ]
    assert parse_views("left,rear,iso-left") == [
        ViewType.LEFT,
        ViewType.REAR,
        ViewType.ISOMETRIC_LEFT,
    ]

    for bad in ("", " , ", "perspective"):
        with pytest.raises(CLIError):
            parse_views(bad)


def test_resolve_output_and_format() -> None:
    in_file = Path("/tmp/bracket.py")
    assert resolve_output_and_format(in_file, None, None) == (Path("bracket.pdf"), "pdf")
    assert resolve_output_and_format(in_file, None, "svg") == (Path("bracket.svg"), "svg")
    assert resolve_output_and_format(in_file, Path("out/custom.dxf"), None) == (
        Path("out/custom.dxf"),
        "dxf",
    )
    assert resolve_output_and_format(in_file, Path("out/custom.out"), "pdf") == (
        Path("out/custom.out"),
        "pdf",
    )

    with pytest.raises(CLIError):
        resolve_output_and_format(in_file, Path("out/custom.png"), None)
    with pytest.raises(CLIError):
        resolve_output_and_format(in_file, None, "png")


def test_generate_from_python_script_all_formats(tmp_path: Path) -> None:
    script = tmp_path / "bracket.py"
    script.write_text(
        "import build123d as bd\n"
        "base = bd.Box(80.0, 50.0, 15.0)\n"
        "hole = bd.Cylinder(radius=5.0, height=20.0)\n"
        "part = base - hole\n",
        encoding="utf-8",
    )

    pdf_out = tmp_path / "bracket.pdf"
    assert main(["generate", str(script), "-o", str(pdf_out)]) == 0
    assert pdf_out.is_file()
    assert pdf_out.read_bytes().startswith(b"%PDF-")

    svg_out = tmp_path / "bracket_white.svg"
    assert (
        main(
            [
                "generate",
                str(script),
                "--size",
                "A3",
                "--theme",
                "iso_white",
                "--layout",
                "third_angle",
                "--scale",
                "1:2",
                "--title",
                "CUSTOM BRACKET",
                "--drawing-no",
                "BRK-042",
                "--author",
                "CLI TEST",
                "-o",
                str(svg_out),
            ]
        )
        == 0
    )
    svg_text = svg_out.read_text(encoding="utf-8")
    assert "theme-iso-white" in svg_text
    assert 'width="420.0mm"' in svg_text
    assert 'height="297.0mm"' in svg_text
    assert "CUSTOM BRACKET" in svg_text
    assert "BRK-042" in svg_text

    dxf_out = tmp_path / "bracket.dxf"
    assert main(["generate", str(script), "-o", str(dxf_out)]) == 0
    doc = read_dxf(str(dxf_out))
    assert len(list(doc.modelspace())) > 0

    flat_dxf = tmp_path / "bracket_flat.dxf"
    assert main(["generate", str(script), "--flat-pattern", "-o", str(flat_dxf)]) == 0
    flat_doc = read_dxf(str(flat_dxf))
    assert len(list(flat_doc.modelspace())) > 0


def test_generate_default_output_in_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "mount_plate.py"
    script.write_text(
        "import build123d as bd\npart = bd.Box(40.0, 30.0, 10.0)\n",
        encoding="utf-8",
    )
    work_dir = tmp_path / "cwd"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)

    assert main(["generate", str(script)]) == 0
    assert (work_dir / "mount_plate.pdf").read_bytes().startswith(b"%PDF-")

    assert main(["generate", str(script), "--format", "svg", "--no-hidden"]) == 0
    assert "<svg" in (work_dir / "mount_plate.svg").read_text(encoding="utf-8")


def test_generate_buildpart_and_buildsketch_autodiscovery(tmp_path: Path) -> None:
    bp_script = tmp_path / "bp_part.py"
    bp_script.write_text(
        "import build123d as bd\nwith bd.BuildPart() as bp:\n    bd.Box(50.0, 30.0, 12.0)\n",
        encoding="utf-8",
    )
    bp_svg = tmp_path / "bp.svg"
    assert main(["generate", str(bp_script), "-o", str(bp_svg)]) == 0
    assert "<svg" in bp_svg.read_text(encoding="utf-8")

    bs_script = tmp_path / "bs_sketch.py"
    bs_script.write_text(
        "import build123d as bd\nwith bd.BuildSketch() as bs:\n    bd.Rectangle(40.0, 20.0)\n",
        encoding="utf-8",
    )
    bs_svg = tmp_path / "bs.svg"
    assert (
        main(
            [
                "generate",
                str(bs_script),
                "--views",
                "top",
                "--no-auto-dimensions",
                "--no-centerlines",
                "-o",
                str(bs_svg),
            ]
        )
        == 0
    )
    assert "<svg" in bs_svg.read_text(encoding="utf-8")


def test_generate_with_var_variable_and_factory(tmp_path: Path) -> None:
    script = tmp_path / "multi_parts.py"
    script.write_text(
        "import build123d as bd\n"
        "first_box = bd.Box(20.0, 20.0, 20.0)\n"
        "second_box = bd.Box(60.0, 30.0, 10.0)\n"
        "def make_part() -> bd.Part:\n"
        "    return bd.Box(45.0, 25.0, 15.0)\n",
        encoding="utf-8",
    )

    out_var = tmp_path / "second.svg"
    assert main(["generate", str(script), "--var", "second_box", "-o", str(out_var)]) == 0
    assert "<svg" in out_var.read_text(encoding="utf-8")

    out_fn = tmp_path / "factory.svg"
    assert main(["generate", str(script), "--var", "make_part", "-o", str(out_fn)]) == 0
    assert "<svg" in out_fn.read_text(encoding="utf-8")


def test_generate_from_existing_sheet_and_booklet(tmp_path: Path) -> None:
    sheet_script = tmp_path / "custom_sheet.py"
    sheet_script.write_text(
        "import build123d as bd\n"
        "from build123d_techdraw import BuildDrawing, FrontView, SheetSize, TitleBlock\n"
        "part = bd.Box(50.0, 30.0, 20.0)\n"
        "with BuildDrawing(SheetSize.A4_LANDSCAPE) as drawing:\n"
        "    TitleBlock(title='ORIGINAL TITLE', drawing_number='ORIG-01')\n"
        "    with FrontView(part, center=(120.0, 100.0), scale=1.0):\n"
        "        pass\n",
        encoding="utf-8",
    )
    sheet_svg = tmp_path / "custom_sheet.svg"
    assert (
        main(
            [
                "generate",
                str(sheet_script),
                "--theme",
                "iso_white",
                "--title",
                "OVERRIDDEN TITLE",
                "-o",
                str(sheet_svg),
            ]
        )
        == 0
    )
    svg_text = sheet_svg.read_text(encoding="utf-8")
    assert "OVERRIDDEN TITLE" in svg_text
    assert "theme-iso-white" in svg_text

    booklet_script = tmp_path / "pkg_booklet.py"
    booklet_script.write_text(
        "import build123d as bd\n"
        "from build123d_techdraw import DrawingBooklet, DrawingSheet, MultiviewOptions, SheetSize, add_standard_multiview\n"
        "s1 = DrawingSheet(SheetSize.A4_LANDSCAPE)\n"
        "s1.set_title_block(title='PAGE ONE', drawing_number='PKG-01')\n"
        "add_standard_multiview(s1, bd.Box(30.0, 20.0, 10.0), MultiviewOptions(views=[]))\n"
        "s2 = DrawingSheet(SheetSize.A4_LANDSCAPE)\n"
        "s2.set_title_block(title='PAGE TWO', drawing_number='PKG-02')\n"
        "add_standard_multiview(s2, bd.Box(40.0, 20.0, 10.0), MultiviewOptions(views=[]))\n"
        "booklet = DrawingBooklet(title='TEST PACKAGE', sheets=[s1, s2])\n",
        encoding="utf-8",
    )

    booklet_pdf = tmp_path / "booklet.pdf"
    assert main(["generate", str(booklet_script), "-o", str(booklet_pdf)]) == 0
    assert booklet_pdf.read_bytes().startswith(b"%PDF-")

    booklet_svg = tmp_path / "booklet_svgs.svg"
    assert main(["generate", str(booklet_script), "-o", str(booklet_svg)]) == 0
    assert (tmp_path / "booklet_svgs" / "01_pkg_01.svg").is_file()
    assert (tmp_path / "booklet_svgs" / "02_pkg_02.svg").is_file()

    booklet_dxf = tmp_path / "booklet.dxf"
    assert main(["generate", str(booklet_script), "-o", str(booklet_dxf)]) == 1


def test_generate_from_step_file(tmp_path: Path) -> None:
    step_path = tmp_path / "step_bracket.step"
    part = bd.Box(60.0, 40.0, 20.0) - bd.Cylinder(radius=5.0, height=25.0)
    bd.export_step(part, str(step_path))

    pdf_out = tmp_path / "step_out.pdf"
    svg_out = tmp_path / "step_out.svg"
    dxf_out = tmp_path / "step_out.dxf"

    assert main(["generate", str(step_path), "--theme", "iso_white", "-o", str(pdf_out)]) == 0
    assert pdf_out.read_bytes().startswith(b"%PDF-")

    assert main(["generate", str(step_path), "-o", str(svg_out)]) == 0
    assert "STEP BRACKET" in svg_out.read_text(encoding="utf-8")

    assert main(["generate", str(step_path), "-o", str(dxf_out)]) == 0
    assert dxf_out.stat().st_size > 0


def test_generate_from_step_with_include_pmi(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    step_path = tmp_path / "plate_ap242.step"
    _write_ap242_fixture(step_path)

    svg_pmi = tmp_path / "plate_pmi.svg"
    code = main(["generate", str(step_path), "--include-pmi", "--strict", "-o", str(svg_pmi)])
    captured = capsys.readouterr()
    assert code == 0
    assert str(svg_pmi) in captured.out
    assert captured.err == ""

    pmi_svg_text = svg_pmi.read_text(encoding="utf-8")
    assert 'class="gdt-fcf"' in pmi_svg_text
    assert 'class="datum-symbol"' in pmi_svg_text
    assert "±0.2" in pmi_svg_text
    assert "⌀12 H" in pmi_svg_text

    # Explicit --auto-dimensions re-enables auto-dimensioning alongside PMI.
    svg_both = tmp_path / "plate_pmi_and_auto.svg"
    assert (
        main(
            [
                "generate",
                str(step_path),
                "--include-pmi",
                "--auto-dimensions",
                "-o",
                str(svg_both),
            ]
        )
        == 0
    )
    both_svg_text = svg_both.read_text(encoding="utf-8")
    assert 'class="gdt-fcf"' in both_svg_text
    assert both_svg_text.count('class="dim-text"') > pmi_svg_text.count('class="dim-text"')

    # PDF export with --include-pmi succeeds cleanly.
    pdf_pmi = tmp_path / "plate_pmi.pdf"
    assert main(["generate", str(step_path), "--include-pmi", "-o", str(pdf_pmi)]) == 0
    assert pdf_pmi.read_bytes().startswith(b"%PDF-")


def test_generate_include_pmi_diagnostics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Plain STEP without PMI emits a non-fatal warning on stderr and still generates output.
    plain_step = tmp_path / "plain.step"
    bd.export_step(bd.Box(40.0, 25.0, 10.0), str(plain_step))
    plain_svg = tmp_path / "plain.svg"
    assert main(["generate", str(plain_step), "--include-pmi", "-o", str(plain_svg)]) == 0
    plain_err = capsys.readouterr().err
    assert "[PMI WARNING] No semantic PMI entities found" in plain_err
    assert "<svg" in plain_svg.read_text(encoding="utf-8")

    # Isometric-only view list reports real skipped PMI entities on stderr.
    ap242_step = tmp_path / "plate_ap242.step"
    _write_ap242_fixture(ap242_step)
    iso_svg = tmp_path / "iso_only.svg"
    assert (
        main(
            [
                "generate",
                str(ap242_step),
                "--include-pmi",
                "--views",
                "iso",
                "-o",
                str(iso_svg),
            ]
        )
        == 0
    )
    iso_err = capsys.readouterr().err
    assert "[PMI SKIPPED] No axis-aligned view found for linear PMI (80)." in iso_err

    # Both warning and skipped report entries are surfaced cleanly on stderr.
    pmi_doc = StepPmiDocument(shape=bd.Box(10.0, 10.0, 10.0), source_path=ap242_step)
    report = PmiProjectionReport(
        warnings=["Sample PMI warning."],
        skipped=["Datum target 'A1' deferred."],
    )
    _report_pmi_diagnostics(pmi_doc, report)
    diag_err = capsys.readouterr().err
    assert "[PMI WARNING] Sample PMI warning." in diag_err
    assert "[PMI SKIPPED] Datum target 'A1' deferred." in diag_err


def test_lint_and_strict_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad_sheet_script = tmp_path / "bad_sheet.py"
    bad_sheet_script.write_text(
        "import build123d as bd\n"
        "from build123d_techdraw import DrawingSheet, LinearDimension, SheetSize\n"
        "sheet = DrawingSheet(SheetSize.A4_LANDSCAPE)\n"
        "sheet.add_view(bd.Box(20.0, 20.0, 20.0), center=(140.0, 100.0), scale=1.0)\n"
        "sheet += LinearDimension((100.0, 100.0), (100.0, 100.0), offset=10.0)\n",
        encoding="utf-8",
    )

    out_svg = tmp_path / "linted.svg"
    code_warn = main(["generate", str(bad_sheet_script), "--lint", "-o", str(out_svg)])
    captured_warn = capsys.readouterr()
    assert code_warn == 0
    assert "ZERO_LENGTH_DIMENSION" in captured_warn.err

    code_strict = main(
        ["generate", str(bad_sheet_script), "--strict", "--quiet", "-o", str(out_svg)]
    )
    captured_strict = capsys.readouterr()
    assert code_strict == 2
    assert captured_strict.out == ""
    assert "ZERO_LENGTH_DIMENSION" in captured_strict.err


def test_cli_error_cases(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    empty_py = tmp_path / "empty.py"
    empty_py.write_text("x = 42\n", encoding="utf-8")

    bad_ext = tmp_path / "model.stl"
    bad_ext.write_text("solid empty\nendsolid empty\n", encoding="utf-8")

    step_file = tmp_path / "dummy.step"
    step_file.write_text("ISO-10303-21;\n", encoding="utf-8")

    cases = [
        ["generate", str(tmp_path / "missing.py")],
        ["generate", str(empty_py), "-o", str(tmp_path / "out.svg")],
        ["generate", str(empty_py), "--var", "does_not_exist", "-o", str(tmp_path / "out.svg")],
        ["generate", str(empty_py), "--var", "x", "-o", str(tmp_path / "out.svg")],
        ["generate", str(bad_ext), "-o", str(tmp_path / "out.svg")],
        ["generate", str(empty_py), "--include-pmi", "-o", str(tmp_path / "out.svg")],
        ["generate", str(step_file), "--var", "part", "-o", str(tmp_path / "out.svg")],
        ["generate", str(step_file), "--include-pmi", "-o", str(tmp_path / "out.svg")],
        [
            "generate",
            str(step_file),
            "--include-pmi",
            "--var",
            "part",
            "-o",
            str(tmp_path / "out.svg"),
        ],
        ["generate", str(empty_py), "--size", "INVALID_PAPER"],
        ["generate", str(empty_py), "--theme", "invalid"],
        ["generate", str(empty_py), "--scale", "-2"],
        ["generate", str(empty_py), "-o", str(tmp_path / "out.png")],
    ]
    for argv in cases:
        code = main(argv)
        err = capsys.readouterr().err
        assert code == 1
        assert "techdraw: error:" in err


def test_subprocess_entrypoints() -> None:
    mod_res = subprocess.run(
        [sys.executable, "-m", "build123d_techdraw", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert mod_res.returncode == 0
    assert "techdraw " in mod_res.stdout

    techdraw_bin = Path(sys.executable).parent / "techdraw"
    assert techdraw_bin.is_file()
    bin_res = subprocess.run(
        [str(techdraw_bin), "generate", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bin_res.returncode == 0
    assert "--theme" in bin_res.stdout
    assert "--include-pmi" in bin_res.stdout
