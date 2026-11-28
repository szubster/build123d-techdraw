"""Turned Shaft example: ISO 128-3 half-section, diametral half-dimensions, chamfers, and DIN 509 undercuts."""

from pathlib import Path

import build123d as bd

from build123d_techdraw import (
    BuildDrawing,
    GeneralNotes,
    MaterialRemoval,
    SheetSize,
    SurfaceFinishSymbol,
    Theme,
    TitleBlock,
    TurnedPartLayout,
    recognize_turned_part,
    run_sheet_lint,
)


def make_stepped_drive_spindle() -> bd.Part:
    """Build a revolved hollow stepped drive shaft with 45° chamfers and DIN 509 Form E undercut.

    Dimensions (mm, revolved about X axis, X in [0, 110]):
      - Left bearing journal: Ø26 × 32 mm (with 2 × 45° lead-in chamfer and DIN 509 E 0.8 × 0.3 relief groove)
      - Central flange collar: Ø56 × 28 mm
      - Right drive journal: Ø36 × 50 mm (with 2 × 45° lead-in chamfer)
      - Internal stepped bore: Ø14 through-bore + Ø22 × 36 mm counterbore from right end
    """
    pts = [
        (0.0, 7.0),  # left bore inner edge
        (0.0, 11.0),  # start of 2 × 45° left chamfer
        (2.0, 13.0),  # Ø26 journal start
        (29.5, 13.0),  # DIN 509 E 0.8 × 0.3 undercut start (f = 2.5, t1 = 0.3)
        (29.5, 12.7),  # undercut floor Ø25.4
        (32.0, 12.7),  # shoulder wall
        (32.0, 28.0),  # Ø56 central flange
        (60.0, 28.0),  # right shoulder
        (60.0, 18.0),  # Ø36 drive journal
        (108.0, 18.0),  # start of 2 × 45° right chamfer
        (110.0, 16.0),  # right end face
        (110.0, 11.0),  # Ø22 right counterbore start
        (74.0, 11.0),  # counterbore step (depth 36 mm)
        (74.0, 7.0),  # Ø14 through bore
        (0.0, 7.0),
    ]
    with bd.BuildPart() as bp:
        with bd.BuildSketch(bd.Plane.XZ):
            with bd.BuildLine():
                bd.Polyline(*pts)
            bd.make_face()
        bd.revolve(axis=bd.Axis.X)
    assert bp.part is not None
    return bp.part


def generate_turned_shaft(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    spindle = make_stepped_drive_spindle()

    info = recognize_turned_part(spindle)
    assert info is not None
    assert len(info.external_steps) == 3
    assert len(info.internal_bores) == 2
    assert len(info.chamfers) == 2
    assert len(info.undercuts) == 1

    with BuildDrawing(sheet_size=SheetSize.A3_LANDSCAPE) as sheet:
        TitleBlock(
            title="STEPPED DRIVE SPINDLE",
            drawing_number="SHF-310",
            rev="REV A",
            author="SZUBA",
            material="42CrMo4",
            finish="GROUND Ra 0.8",
        )
        GeneralNotes(
            [
                "1. ALL DIMENSIONS IN MILLIMETERS (mm).",
                "2. GENERAL TOLERANCES: ISO 2768-mK.",
                "3. RELIEF UNDERCUTS PER DIN 509.",
                "4. BREAK UNSPECIFIED SHARP EDGES 0.3 x 45°.",
            ]
        )

        with TurnedPartLayout(
            spindle,
            section_mode="half_section",
            section_half="top",
            include_end_view=True,
            scale="auto",
            spacing=54.0,
            auto_dimensions=True,
            half_diameters=True,
        ) as layout:
            # Add surface roughness callout touching the Ø36 ground drive journal contour
            journal_pt = layout.main_view.to_sheet_3d(85.0, 0.0, 18.0)
            SurfaceFinishSymbol(
                position=journal_pt,
                ra_value="Ra 0.8",
                material_removal=MaterialRemoval.REQUIRED,
                view=layout.main_view,
            )

    issues = run_sheet_lint(sheet)
    errors = [i for i in issues if i.severity == "ERROR"]
    assert not errors, f"Unexpected lint errors: {errors}"

    sheet.export_svg(str(output_dir / "turned_shaft.svg"), theme=Theme.DARK_BLUEPRINT)
    sheet.export_svg(str(output_dir / "turned_shaft_white.svg"), theme=Theme.ISO_WHITE)
    sheet.export_pdf(str(output_dir / "turned_shaft.pdf"))
    sheet.export_dxf(str(output_dir / "turned_shaft.dxf"))
    print("Generated turned shaft outputs.")


if __name__ == "__main__":
    generate_turned_shaft(Path(__file__).parent / "output")
