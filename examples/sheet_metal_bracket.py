"""Sheet Metal Bracket example: automated B-Rep unfolding, UP/DOWN bend lines, K-factor & punch schedules, and 1:1 CNC DXF."""

import math
from pathlib import Path

import build123d as bd

from build123d_techdraw import (
    BuildDrawing,
    FlatPatternLayout,
    GeneralNotes,
    SheetSize,
    Theme,
    TitleBlock,
    run_sheet_lint,
)


def make_electronics_bracket() -> bd.Part:
    """Build a 2.0 mm AL 5052-H32 mounting bracket with UP/DOWN bends and multi-type punches.

    Features:
      - Base flange (130 x 90 mm, t = 2.0 mm): 4x Ø5.5 mm mounting holes, 16x6 mm obround cable
        slot, and 12x12 mm square switch cutout.
      - Left flange: UP 90° R2 (height 40 mm) with an 18x10 mm rectangular connector cutout.
      - Right flange: UP 90° R2 (height 40 mm) + DOWN 45° R1.5 return lip (24 mm) with 2x Ø4.5 mm
        holes.
      - Front short tab: DOWN 90° R2 (32 mm wide x 22 mm deep) centered on the front edge.
    """
    t = 2.0
    r_up = 2.0
    ro_up = r_up + t
    r_lip = 1.5
    ro_lip = r_lip + t

    # Main cross-section in XZ (extruded along Y in [-45, 45])
    # Base top face at Z = t, bottom face at Z = 0, X span [-65, +65] before bend radii
    bx = 65.0
    h_left = 40.0
    h_right = 40.0
    l_lip = 24.0
    a45 = math.radians(45.0)

    # Left vertical flange inner face at X = -bx, outer face at X = -bx - t
    # Right vertical flange inner face at X = +bx, outer face at X = +bx + t
    # Bend centers: left (-bx + r_up, ro_up), right (bx - r_up, ro_up)
    lc_x, lc_z = -bx + r_up, ro_up
    rc_x, rc_z = bx - r_up, ro_up

    # Top of right vertical leg meets 45 deg DOWN bend centered at (bx + ro_lip - ..., h_right)
    # Center of right DOWN bend sits at X = bx + ro_lip? Wait: outer face of right leg is at X = bx + t,
    # inner face is at X = bx. Bending outward (+X) 45 deg puts bend center at (bx + r_lip, h_right).
    rc2_x, rc2_z = bx + t + r_lip, h_right
    # Wait: inner face of DOWN bend is at X = bx + t (radius r_lip), outer face is at X = bx (radius r_lip + t = ro_lip)!
    # Tangent at vertical leg: inner X = bx + t (angle 180 deg from +X), outer X = bx (angle 180 deg).
    # Sweeping -45 deg (clockwise toward +X, +Z -> angle 180 -> 135 deg):
    # Inner arc radius r_lip from 180 to 135; outer arc radius ro_lip from 180 to 135.
    dir_lip = (math.cos(math.radians(45.0)), math.sin(math.radians(45.0)))  # (+0.707, +0.707)
    n_lip_out = (-math.sin(math.radians(45.0)), math.cos(math.radians(45.0)))  # (-0.707, +0.707)
    p_in_tan = (rc2_x - r_lip * math.cos(a45), rc2_z + r_lip * math.sin(a45))
    p_out_tan = (rc2_x - ro_lip * math.cos(a45), rc2_z + ro_lip * math.sin(a45))
    p_in_end = (p_in_tan[0] + l_lip * dir_lip[0], p_in_tan[1] + l_lip * dir_lip[1])
    p_out_end = (p_out_tan[0] + l_lip * dir_lip[0], p_out_tan[1] + l_lip * dir_lip[1])
    # Sanity: p_out_end - p_in_end == t * n_lip_out

    with bd.BuildPart() as bp:
        with bd.BuildSketch(bd.Plane.XZ):
            with bd.BuildLine():
                # Start at top of left flange (outer to inner), trace down to base, right, and up lip
                bd.Line((-bx - t, h_left), (-bx, h_left))
                bd.Line((-bx, h_left), (-bx, ro_up))
                bd.CenterArc((lc_x, lc_z), r_up, 180.0, 90.0)
                bd.Line((lc_x, t), (rc_x, t))
                bd.CenterArc((rc_x, rc_z), r_up, 270.0, 90.0)
                bd.Line((bx, ro_up), (bx, h_right))
                bd.CenterArc((rc2_x, rc2_z), ro_lip, 180.0, -45.0)
                bd.Line(p_out_tan, p_out_end)
                bd.Line(p_out_end, p_in_end)
                bd.Line(p_in_end, p_in_tan)
                bd.CenterArc((rc2_x, rc2_z), r_lip, 135.0, 45.0)
                bd.Line((bx + t, h_right), (bx + t, ro_up))
                bd.CenterArc((rc_x, rc_z), ro_up, 0.0, -90.0)
                bd.Line((rc_x, 0.0), (lc_x, 0.0))
                bd.CenterArc((lc_x, lc_z), ro_up, 270.0, -90.0)
                bd.Line((-bx - t, ro_up), (-bx - t, h_left))
            bd.make_face()
        bd.extrude(amount=45.0, both=True)

        # Front short tab (DOWN 90° R2, 32 mm wide centered at X=0, attached cleanly at Y = -45)
        tab_h = 22.0
        tc_y, tc_z = -45.0, -r_up
        with bd.BuildSketch(bd.Plane.YZ):
            with bd.BuildLine():
                bd.Line((-45.0, t), (-45.0, 0.0))
                bd.CenterArc((tc_y, tc_z), r_up, 90.0, 90.0)
                bd.Line((-45.0 - r_up, -r_up), (-45.0 - r_up, -tab_h))
                bd.Line((-45.0 - r_up, -tab_h), (-45.0 - ro_up, -tab_h))
                bd.Line((-45.0 - ro_up, -tab_h), (-45.0 - ro_up, -r_up))
                bd.CenterArc((tc_y, tc_z), ro_up, 180.0, -90.0)
            bd.make_face()
        bd.extrude(amount=16.0, both=True)

        # Base flange punches: 4x Ø5.5 mm holes, 16x6 mm obround slot, 12x12 mm square cutout
        with bd.Locations(
            (-42.0, -28.0, 0.0),
            (42.0, -28.0, 0.0),
            (-42.0, 28.0, 0.0),
            (42.0, 28.0, 0.0),
        ):
            bd.Cylinder(radius=2.75, height=10.0, mode=bd.Mode.SUBTRACT)

        with bd.BuildSketch(bd.Plane.XY.offset(-2.0)):
            with bd.Locations((0.0, 22.0)):
                bd.SlotOverall(16.0, 6.0)
            with bd.Locations((0.0, -14.0)):
                bd.Rectangle(12.0, 12.0)
        bd.extrude(amount=8.0, mode=bd.Mode.SUBTRACT)

        # Left flange 18x10 mm rectangular connector cutout (X = -bx)
        with bd.BuildSketch(bd.Plane.YZ.offset(-bx - 5.0)), bd.Locations((0.0, 24.0)):
            bd.Rectangle(18.0, 10.0)
        bd.extrude(amount=10.0, mode=bd.Mode.SUBTRACT)

        # Right return lip 2x Ø4.5 mm mounting holes along lip normal
        lip_mid = (0.5 * (p_in_tan[0] + p_in_end[0]), 0.5 * (p_in_tan[1] + p_in_end[1]))
        lip_plane = bd.Plane(
            origin=(lip_mid[0], 0.0, lip_mid[1]),
            x_dir=(dir_lip[0], 0.0, dir_lip[1]),
            z_dir=(n_lip_out[0], 0.0, n_lip_out[1]),
        )
        with bd.BuildSketch(lip_plane.offset(-4.0)), bd.Locations((0.0, -22.0), (0.0, 22.0)):
            bd.Circle(radius=2.25)
        bd.extrude(amount=10.0, mode=bd.Mode.SUBTRACT)

    assert bp.part is not None
    return bp.part


def generate_sheet_metal_bracket(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    bracket = make_electronics_bracket()

    with BuildDrawing(sheet_size=SheetSize.A3_LANDSCAPE) as sheet:
        TitleBlock(
            title="ALUMINUM MOUNTING BRACKET",
            drawing_number="SM-402",
            rev="REV A",
            author="SZUBA",
            material="AL 5052-H32 (2.0mm)",
            finish="CLEAR ANODIZE",
        )
        GeneralNotes(
            [
                "1. ALL DIMENSIONS IN MILLIMETERS (mm).",
                "2. K-FACTOR PER DIN 6935; BEND ALLOWANCE COMPUTED.",
                "3. GENERAL TOLERANCES: ISO 2768-mK.",
                "4. DEBURR ALL LASER-CUT EDGES 0.2mm MAX.",
            ]
        )

        layout = FlatPatternLayout(
            bracket,
            k_factor="din6935",
            include_formed_iso=True,
            include_bend_annotations=True,
            include_bend_extents=False,
            include_bend_table=True,
            include_punch_markers=True,
            include_punch_table=True,
            punch_table_grouped=True,
            auto_dimensions=True,
        )

    assert len(layout.flat_pattern.bends) == 4
    assert len(layout.flat_pattern.punches) == 9

    issues = run_sheet_lint(sheet)
    assert not issues, f"Unexpected lint issues: {issues}"

    sheet.export_svg(str(output_dir / "sheet_metal_bracket.svg"), theme=Theme.DARK_BLUEPRINT)
    sheet.export_svg(str(output_dir / "sheet_metal_bracket_white.svg"), theme=Theme.ISO_WHITE)
    sheet.export_pdf(str(output_dir / "sheet_metal_bracket.pdf"))
    sheet.export_dxf(str(output_dir / "sheet_metal_bracket.dxf"))
    sheet.export_dxf(str(output_dir / "sheet_metal_bracket_flat.dxf"), flat_pattern=True)
    print("Generated sheet metal bracket outputs.")


if __name__ == "__main__":
    generate_sheet_metal_bracket(Path(__file__).parent / "output")
