"""Custom Corporate Title Block & Template Engine example: branded A3 SVG template with dynamic placeholders."""

from pathlib import Path

import build123d as bd

from build123d_techdraw import (
    BuildDrawing,
    GeneralNotes,
    MultiviewOptions,
    SheetTemplate,
    StandardMultiview,
    Theme,
    TitleBlock,
    run_sheet_lint,
)

CORPORATE_A3_TEMPLATE_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="420mm" height="297mm" viewBox="0 0 420 297">
  <defs>
    <linearGradient id="corpLogoGrad" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#0284C7"/>
      <stop offset="100%" stop-color="#0EA5E9"/>
    </linearGradient>
  </defs>

  <!-- Outer trim & ISO drawing frame -->
  <rect x="2" y="2" width="416" height="293" fill="none" stroke="#888888" stroke-width="0.25"/>
  <rect x="15" y="8" width="397" height="281" fill="none" stroke="#000000" stroke-width="0.7"/>

  <!-- Centering ticks -->
  <line x1="213.5" y1="0" x2="213.5" y2="8" stroke="#000000" stroke-width="0.6"/>
  <line x1="213.5" y1="289" x2="213.5" y2="297" stroke="#000000" stroke-width="0.6"/>
  <line x1="0" y1="148.5" x2="15" y2="148.5" stroke="#000000" stroke-width="0.6"/>
  <line x1="412" y1="148.5" x2="420" y2="148.5" stroke="#000000" stroke-width="0.6"/>

  <!-- Corporate Title Block (bottom-right, flush with inner frame) -->
  <g id="corporate_title_block" data-techdraw="title_block" transform="translate(242, 247)">
    <rect x="0" y="0" width="170" height="42" fill="#FFFFFF" stroke="#000000" stroke-width="0.65"/>

    <!-- Vertical grid lines -->
    <line x1="34" y1="0" x2="34" y2="42" stroke="#666666" stroke-width="0.3"/>
    <line x1="68" y1="33" x2="68" y2="42" stroke="#666666" stroke-width="0.3"/>
    <line x1="78" y1="24" x2="78" y2="33" stroke="#666666" stroke-width="0.3"/>
    <line x1="100" y1="33" x2="100" y2="42" stroke="#666666" stroke-width="0.3"/>
    <line x1="115" y1="0" x2="115" y2="10" stroke="#666666" stroke-width="0.3"/>
    <line x1="118" y1="24" x2="118" y2="33" stroke="#666666" stroke-width="0.3"/>
    <line x1="132" y1="33" x2="132" y2="42" stroke="#666666" stroke-width="0.3"/>
    <line x1="134" y1="10" x2="134" y2="24" stroke="#666666" stroke-width="0.3"/>
    <line x1="144" y1="24" x2="144" y2="33" stroke="#666666" stroke-width="0.3"/>
    <line x1="152" y1="0" x2="152" y2="10" stroke="#666666" stroke-width="0.3"/>

    <!-- Horizontal grid lines -->
    <line x1="34" y1="10" x2="170" y2="10" stroke="#666666" stroke-width="0.3"/>
    <line x1="34" y1="24" x2="170" y2="24" stroke="#666666" stroke-width="0.3"/>
    <line x1="34" y1="33" x2="170" y2="33" stroke="#666666" stroke-width="0.3"/>

    <!-- Brand emblem (chromatic colors preserved across dark & light themes) -->
    <polygon points="17,5 28,11.5 28,24.5 17,31 6,24.5 6,11.5" fill="url(#corpLogoGrad)" stroke="none"/>
    <polygon points="17,10.5 23,14 23,22 17,25.5 11,22 11,14" fill="#0F172A" stroke="none"/>
    <circle cx="17" cy="18" r="2.8" fill="#F43F5E" stroke="none"/>
    <text x="17" y="38.5" font-size="2.5" font-weight="bold" text-anchor="middle" fill="#0284C7">${COMPANY:-APEX MOTION}</text>

    <!-- Row 1: Project, Drawing No, Revision -->
    <text x="36.5" y="3.3" font-size="2.0" font-weight="bold" fill="#666666">PROJECT</text>
    <text x="36.5" y="7.8" font-size="2.7" font-weight="bold" fill="#000000">${PROJECT}</text>

    <text x="117.5" y="3.3" font-size="2.0" font-weight="bold" fill="#666666">DRAWING NO.</text>
    <text x="117.5" y="7.8" font-size="3.1" font-weight="bold" fill="#000000">${DWG_NO}</text>

    <text x="161" y="3.3" font-size="2.0" font-weight="bold" text-anchor="middle" fill="#666666">REV</text>
    <text x="161" y="7.8" font-size="3.1" font-weight="bold" text-anchor="middle" fill="#F43F5E">${REV}</text>

    <!-- Row 2: Title & Dynamic Projection Symbol Slot -->
    <text x="36.5" y="13.5" font-size="2.0" font-weight="bold" fill="#666666">TITLE</text>
    <text x="36.5" y="19.5" font-size="3.4" font-weight="bold" fill="#0284C7">${TITLE}</text>

    <text x="152" y="13.3" font-size="1.9" font-weight="bold" text-anchor="middle" fill="#666666">PROJECTION</text>
    <rect x="137" y="14.2" width="30" height="9.0" fill="none" stroke="none" data-techdraw="projection_symbol"/>

    <!-- Row 3: Material, Finish, Scale, Sheet -->
    <text x="36.5" y="27.3" font-size="2.0" font-weight="bold" fill="#666666">MATERIAL</text>
    <text x="36.5" y="31.2" font-size="2.5" fill="#000000">${MATERIAL}</text>

    <text x="80.5" y="27.3" font-size="2.0" font-weight="bold" fill="#666666">FINISH</text>
    <text x="80.5" y="31.2" font-size="2.4" fill="#000000">${FINISH}</text>

    <text x="120.5" y="27.3" font-size="2.0" font-weight="bold" fill="#666666">SCALE</text>
    <text x="120.5" y="31.2" font-size="2.6" font-weight="bold" fill="#000000">${SCALE}</text>

    <text x="146.5" y="27.3" font-size="2.0" font-weight="bold" fill="#666666">SHEET</text>
    <text x="146.5" y="31.2" font-size="2.5" fill="#000000">${SHEET}</text>

    <!-- Row 4: Engineering Sign-off & ERP Code -->
    <text x="36.5" y="36.2" font-size="2.0" font-weight="bold" fill="#666666">DRAWN BY</text>
    <text x="36.5" y="40.2" font-size="2.4" fill="#000000">${DRAWN_BY}</text>

    <text x="70.5" y="36.2" font-size="2.0" font-weight="bold" fill="#666666">CHECKED</text>
    <text x="70.5" y="40.2" font-size="2.4" fill="#000000">${CHECKED_BY:-M. KOWALSKI}</text>

    <text x="102.5" y="36.2" font-size="2.0" font-weight="bold" fill="#666666">DATE</text>
    <text x="102.5" y="40.2" font-size="2.4" fill="#000000">${DATE}</text>

    <text x="134.5" y="36.2" font-size="2.0" font-weight="bold" fill="#666666">ERP PART ID</text>
    <text x="134.5" y="40.2" font-size="2.4" font-weight="bold" fill="#000000">${ERP_CODE}</text>
  </g>
</svg>
"""


def make_actuator_flange() -> bd.Part:
    """Build a CNC-machined servo actuator mounting flange."""
    with bd.BuildPart() as bp:
        with bd.BuildSketch():
            bd.RectangleRounded(100.0, 76.0, 10.0)
        bd.extrude(amount=12.0)

        with bd.BuildSketch(bd.Plane.XY.offset(12.0)):
            bd.Circle(28.0)
        bd.extrude(amount=18.0)

        with bd.Locations((0.0, 0.0, 30.0)):
            bd.CounterBoreHole(radius=12.0, counter_bore_radius=16.0, counter_bore_depth=6.0)

        with bd.Locations(
            (34.0, 20.0, 12.0), (-34.0, 20.0, 12.0), (34.0, -20.0, 12.0), (-34.0, -20.0, 12.0)
        ):
            bd.Hole(radius=4.5, depth=12.0)

        with (
            bd.BuildSketch(bd.Plane.XY.offset(30.0)),
            bd.PolarLocations(radius=22.0, count=4, start_angle=45.0),
        ):
            bd.Circle(2.2)
        bd.extrude(amount=-10.0, mode=bd.Mode.SUBTRACT)

    assert bp.part is not None
    return bp.part


def generate_custom_title_block_template(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    flange = make_actuator_flange()

    template = SheetTemplate.from_svg(
        CORPORATE_A3_TEMPLATE_SVG,
        margins=(15.0, 8.0, 8.0, 8.0),
        title_block_bbox_mm=(242.0, 247.0, 412.0, 289.0),
        defaults={
            "COMPANY": "APEX MOTION",
            "PROJECT": "ACTUATOR SERIES X4",
            "AUTHOR": "T. SZUBA",
            "CHECKED_BY": "M. KOWALSKI",
            "DATE": "2026-11-28",
        },
    )

    with BuildDrawing(template=template) as sheet:
        TitleBlock(
            title="SERVO ACTUATOR FLANGE",
            drawing_no="AMX-402-01",
            rev="C",
            material="AL 7075-T651",
            finish="HARD ANODIZE",
            fields={"ERP_CODE": "104-8821-03"},
        )
        GeneralNotes(
            [
                "1. ALL DIMENSIONS IN MILLIMETERS (mm).",
                "2. GENERAL TOLERANCES ACCORDING TO ISO 2768-mK.",
                "3. BREAK ALL SHARP EDGES 0.3 x 45°.",
                "4. PROTECT PILOT BORE DURING ANODIZING.",
            ]
        )
        StandardMultiview(
            flange,
            options=MultiviewOptions(
                scale="auto",
                spacing=24.0,
                auto_dimensions=True,
                auto_centerlines=True,
            ),
        )

    issues = run_sheet_lint(sheet)
    errors = [i for i in issues if i.severity == "ERROR"]
    assert not errors, f"Unexpected lint errors: {errors}"

    sheet.export_svg(
        str(output_dir / "custom_title_block_template.svg"), theme=Theme.DARK_BLUEPRINT
    )
    sheet.export_svg(
        str(output_dir / "custom_title_block_template_white.svg"), theme=Theme.ISO_WHITE
    )
    sheet.export_pdf(str(output_dir / "custom_title_block_template.pdf"))
    sheet.export_dxf(str(output_dir / "custom_title_block_template.dxf"))
    print("Generated custom title block template outputs.")


if __name__ == "__main__":
    generate_custom_title_block_template(Path(__file__).parent / "output")
