"""ISO 1101 / ISO 5459 composite GD&T, compound datums (B-C), and datum targets example.

Models a precision locating fixture plate with:
- Three datum targets (A1, A2 circular Ø8; A3 point) establishing primary datum plane A
- A rectangular datum target (B1, 10×5) and two locating bores forming compound datum B-C
- A composite two-tier position FCF (PLTZF + FRTZF) on the 4-hole mounting pattern
- A stacked multi-tier FCF (position + perpendicularity) with datum cell modifiers
- Verified 0 sheet-lint issues in ISO first-angle multiview projection (1:1 ISO 5455 scale)
"""

from __future__ import annotations

import math
from pathlib import Path

import build123d as bd

from build123d_techdraw import (
    CenterMark,
    DatumFeature,
    DatumRef,
    DatumTarget,
    DatumTargetType,
    DrawingSheet,
    FeatureControlFrame,
    FeatureControlFrameTier,
    GDTCharacteristic,
    LinearDimension,
    MultiviewOptions,
    SheetSize,
    Theme,
    add_standard_multiview,
    run_sheet_lint,
)


def _build_fixture_plate() -> bd.Part:
    """Create a 100×60×16 mm machined fixture plate with 2 locating bores and 4 mounting holes."""
    with bd.BuildPart() as bp:
        bd.Box(100.0, 60.0, 16.0)
        # Raised central boss (50×34×6 mm) on top face (Z = 8..14)
        with bd.Locations((0.0, 0.0, 11.0)):
            bd.Box(50.0, 34.0, 6.0)
        # Two precision Ø12 locating bores (compound datum B-C)
        with bd.Locations((-16.0, 0.0, 0.0), (16.0, 0.0, 0.0)):
            bd.Cylinder(6.0, 40.0, mode=bd.Mode.SUBTRACT)
        # Four Ø6.6 mounting holes around the perimeter
        for sx in (-38.0, 38.0):
            for sy in (-20.0, 20.0):
                with bd.Locations((sx, sy, 0.0)):
                    bd.Cylinder(3.3, 30.0, mode=bd.Mode.SUBTRACT)
    assert bp.part is not None
    return bp.part


def generate_composite_gdt_fixture(output_dir: Path) -> None:
    """Generate SVG (dark + ISO white), PDF, and DXF for the composite GD&T fixture."""
    output_dir.mkdir(parents=True, exist_ok=True)
    part = _build_fixture_plate()

    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    sheet.set_title_block(
        title="COMPOSITE GD&T FIXTURE PLATE",
        drawing_number="GDT-330-A",
        rev="REV A",
        author="SZUBA",
        material="AL 7075-T6",
        finish="HARD ANODIZED",
    )

    layout = add_standard_multiview(
        sheet=sheet,
        shape=part,
        options=MultiviewOptions(
            scale=1.0,
            spacing=44.0,
            show_hidden=True,
            auto_dimensions=False,
        ),
    )

    assert layout.front is not None
    assert layout.top is not None
    assert layout.right is not None

    front = layout.front
    top = layout.top
    right = layout.right

    # --- Front view: ISO 129-1 dims from exact corners, bore axes, Datum A, stacked FCF ---
    # Boss width (50) from boss top corners (-25, 14) to (25, 14)
    front.dim_horizontal(model_x1=-25.0, model_x2=25.0, model_y=14.0, offset_y=-10.0)
    # Base thickness (16) from plate left edge (-50, -8) to (-50, 8)
    front.dim_vertical(model_y1=-8.0, model_y2=8.0, model_x=-50.0, offset_x=-12.0)
    # Total height (22) from exact bottom-left plate corner (-50, -8) to top-left boss corner (-25, 14)
    # Note: LinearDimension offsets from midpoint X (-37.5); -33.5 places the line 21 mm left of X=-50
    # (9 mm clear outside the 16 mm base dimension at X=-62).
    LinearDimension(
        start=front.to_sheet_3d(-50.0, 0.0, -8.0),
        end=front.to_sheet_3d(-25.0, 0.0, 14.0),
        direction="vertical",
        offset=-33.5,
        nominal=22.0,
        view=front,
    )
    front.centerline_vertical(model_x=-16.0, model_y1=-8.0, model_y2=14.0, overhang=2.5)
    front.centerline_vertical(model_x=16.0, model_y1=-8.0, model_y2=14.0, overhang=2.5)

    # Datum feature A on bottom face, offset left of the centered FRONT title
    datum_a_pt = front.to_sheet_3d(-32.0, 0.0, -8.0)
    DatumFeature(label="A", target=datum_a_pt, direction="down", stem_length=6.0, view=front)

    # Stacked multi-tier FCF (position + perpendicularity) on the top-right corner of the boss
    boss_tr_pt = front.to_sheet_3d(25.0, 0.0, 14.0)
    FeatureControlFrame(
        tiers=[
            FeatureControlFrameTier(
                GDTCharacteristic.POSITION,
                "⌀0.2 Ⓜ",
                (DatumRef("A"), DatumRef(("B", "C"), ("Ⓜ",))),
            ),
            FeatureControlFrameTier(
                GDTCharacteristic.PERPENDICULARITY,
                "⌀0.05",
                ("A",),
            ),
        ],
        composite=False,
        leader_target=boss_tr_pt,
        position=(boss_tr_pt[0] + 34.0, boss_tr_pt[1] - 18.0),
        view=front,
    )

    # --- Right view: depth dim from exact outer walls (Z = 8), target B1, and Datum D ---
    right.dim_horizontal(model_x1=-30.0, model_x2=30.0, model_y=8.0, offset_y=-16.0)
    b1_pt = right.to_sheet_3d(0.0, -30.0, 0.0)
    DatumTarget(
        label="B1",
        target=b1_pt,
        target_type=DatumTargetType.RECTANGLE,
        area_text=DatumTarget.format_area_text(DatumTargetType.RECTANGLE, 10.0, 5.0),
        position=(b1_pt[0] - 24.0, b1_pt[1] + 20.0),
        view=right,
    )
    datum_d_pt = right.to_sheet_3d(0.0, 30.0, 0.0)
    DatumFeature(label="D", target=datum_d_pt, direction="right", stem_length=7.0, view=right)

    # --- Top view: overall length (100), center marks, Datums B & C, composite FCF, targets A1-A3 ---
    top.dim_horizontal(model_x1=-50.0, model_x2=50.0, model_y=30.0, offset_y=-11.0)
    cyl_faces = sorted(
        (f for f in part.faces() if f.geom_type == bd.GeomType.CYLINDER),
        key=lambda f: (round(f.radius or 0.0, 2), round(f.center().X, 1), round(f.center().Y, 1)),
    )
    for cyl in cyl_faces:
        CenterMark(cyl, size=5.0, view=top)

    # Datum B (left Ø12 bore) and Datum C (right Ø12 bore) inside boss clearance
    bore_b_pt = top.to_sheet_3d(-16.0, 6.0, 14.0)
    bore_c_pt = top.to_sheet_3d(16.0, 6.0, 14.0)
    DatumFeature(
        label="B", target=bore_b_pt, direction="up", stem_length=4.5, box_size=4.8, view=top
    )
    DatumFeature(
        label="C", target=bore_c_pt, direction="up", stem_length=4.5, box_size=4.8, view=top
    )

    # Composite two-tier Position FCF attached to circumference of upper-right mounting hole
    r_hole = 3.3
    hole_ur_edge = top.to_sheet_3d(
        38.0 + r_hole * math.cos(math.radians(30.0)),
        20.0 + r_hole * math.sin(math.radians(30.0)),
        8.0,
    )
    FeatureControlFrame(
        tiers=[
            FeatureControlFrameTier(
                GDTCharacteristic.POSITION,
                "⌀0.4 Ⓜ",
                ("A", DatumRef(("B", "C"), ("Ⓜ",)), DatumRef("D", ("Ⓛ",))),
            ),
            FeatureControlFrameTier(
                GDTCharacteristic.POSITION,
                "⌀0.1 Ⓜ",
                ("A",),
            ),
        ],
        composite=True,
        leader_target=hole_ur_edge,
        position=(hole_ur_edge[0] + 22.0, hole_ur_edge[1] - 12.0),
        view=top,
    )

    # Three ISO 5459 datum targets (A1, A2 circular Ø8; A3 point) defining plane A
    a1_pt = top.to_sheet_3d(-38.0, 0.0, -8.0)
    a2_pt = top.to_sheet_3d(38.0, -4.0, -8.0)
    a3_pt = top.to_sheet_3d(0.0, -22.0, -8.0)
    area_d8 = DatumTarget.format_area_text(DatumTargetType.CIRCLE, 8.0)

    DatumTarget(
        label="A1",
        target=a1_pt,
        target_type=DatumTargetType.CIRCLE,
        area_text=area_d8,
        position=(a1_pt[0] - 24.0, a1_pt[1] + 6.0),
        view=top,
    )
    DatumTarget(
        label="A2",
        target=a2_pt,
        target_type=DatumTargetType.CIRCLE,
        area_text=area_d8,
        position=(a2_pt[0] + 24.0, a2_pt[1] + 18.0),
        view=top,
    )
    DatumTarget(
        label="A3",
        target=a3_pt,
        target_type=DatumTargetType.POINT,
        position=(a3_pt[0] - 24.0, a3_pt[1] + 20.0),
        view=top,
    )

    issues = run_sheet_lint(sheet)
    assert not issues, f"Sheet lint reported issues: {issues}"

    sheet.export_svg(str(output_dir / "composite_gdt_fixture.svg"), theme=Theme.DARK_BLUEPRINT)
    sheet.export_svg(str(output_dir / "composite_gdt_fixture_white.svg"), theme=Theme.ISO_WHITE)
    sheet.export_pdf(str(output_dir / "composite_gdt_fixture.pdf"))
    sheet.export_dxf(str(output_dir / "composite_gdt_fixture.dxf"))
    print("Generated composite GD&T fixture outputs.")


if __name__ == "__main__":
    generate_composite_gdt_fixture(Path(__file__).parent / "output")
