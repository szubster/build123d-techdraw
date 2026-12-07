"""Non-cylindrical 3D B-Rep feature recognition and CNC machined housing drawing example.

Demonstrates unified B-Rep Attributed Adjacency Graph (AAG) recognition via
``recognize_features()`` on a CNC machined aluminum housing containing:

- A blind filleted rectangular pocket (``28 x 22 x 8 mm``, ``R4`` corners)
- A through obround slot (``10 x 26 mm`` THRU) with ISO centerline
- An open channel slot (``10 x 6 mm``) across the right flange
- An external rectangular boss (``28 x 28 x 14 mm``) with a ``Ø16 mm`` bore and
  broached DIN 6885 hub keyway (``5 x 2.3 mm``)
- A stiffening gusset rib (``6 mm`` thick) bracing the rectangular boss
- Mounting holes (``2x Ø7 mm`` THRU)

And renders a lint-clean A3 ISO first-angle engineering drawing at true ``1:1``
scale in Builder Mode using SDF-guided collision-avoiding auto-dimensioning.
"""

from __future__ import annotations

import sys
from pathlib import Path

import build123d as bd

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from build123d_techdraw import (
    BuildDrawing,
    GeneralNotes,
    MultiviewOptions,
    SheetSize,
    StandardMultiview,
    Theme,
    TitleBlock,
    recognize_features,
    run_sheet_lint,
)
from build123d_techdraw.layout.auto_dimension import auto_dimension_sheet


def build_machined_housing() -> bd.Compound | bd.Solid:
    """Build the CNC machined aluminum housing with all 6 recognized feature families."""
    with bd.BuildPart() as bp:
        # Base mounting plate: 116 x 74 x 18 mm
        bd.Box(116.0, 74.0, 18.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))

        # External rectangular boss (28 x 28 x 14 mm)
        with bd.Locations((4.0, -4.0, 18.0)):
            bd.Box(28.0, 28.0, 14.0, align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN))

        # Stiffening gusset rib bracing the -X boss face (6 mm thick along Y)
        with bd.BuildSketch(bd.Plane.XZ.offset(4.0)):
            with bd.BuildLine():
                bd.Polyline((-10.0, 18.0), (-10.0, 30.0), (-20.0, 18.0), close=True)
            bd.make_face()
        bd.extrude(amount=3.0, both=True)

        # Blind filleted rectangular pocket (28 x 22 x 8 mm, R4)
        with bd.BuildSketch(bd.Plane.XY.offset(18.0)), bd.Locations((-38.0, -14.0)):
            bd.RectangleRounded(28.0, 22.0, 4.0)
        bd.extrude(amount=-8.0, mode=bd.Mode.SUBTRACT)

        # Through obround slot (10 x 26 mm THRU)
        with bd.BuildSketch(bd.Plane.XY.offset(18.0)), bd.Locations((-37.0, 19.0)):
            bd.SlotOverall(26.0, 10.0)
        bd.extrude(amount=-18.0, mode=bd.Mode.SUBTRACT)

        # Open channel slot across the right flange (10 mm wide x 6 mm deep)
        with bd.Locations((45.0, 0.0, 18.0)):
            bd.Box(
                10.0,
                76.0,
                6.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MAX),
                mode=bd.Mode.SUBTRACT,
            )

        # Central through bore (Ø16 mm) + broached hub keyway (5 x 2.3 mm)
        with bd.Locations((4.0, -4.0, 0.0)):
            bd.Cylinder(
                8.0,
                32.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )
        with bd.Locations((4.0, -4.0 + 8.0 + 2.3 / 2.0 - 0.5, 0.0)):
            bd.Box(
                5.0,
                2.3 + 1.0,
                32.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )

        # 2x Ø7 mm THRU mounting holes clear of the boss, gusset, and channel
        with bd.Locations((27.0, 24.0, 0.0), (27.0, -24.0, 0.0)):
            bd.Cylinder(
                3.5,
                18.0,
                align=(bd.Align.CENTER, bd.Align.CENTER, bd.Align.MIN),
                mode=bd.Mode.SUBTRACT,
            )

    assert bp.part is not None
    return bp.part


def generate_machined_housing_features(output_dir: Path) -> None:
    """Verify B-Rep feature recognition and generate the machined housing drawing."""
    output_dir.mkdir(parents=True, exist_ok=True)
    part = build_machined_housing()

    feats = recognize_features(part)
    assert len(feats.pockets) == 1
    assert feats.pockets[0].shape_kind == "rectangular"
    assert abs(feats.pockets[0].width - 22.0) < 0.2
    assert abs(feats.pockets[0].length - 28.0) < 0.2
    assert feats.pockets[0].depth == 8.0
    assert abs((feats.pockets[0].corner_radius or 0.0) - 4.0) < 0.2

    slot_kinds = {s.slot_kind for s in feats.slots}
    assert slot_kinds == {"obround", "channel"}

    assert len(feats.keyways) == 1
    assert feats.keyways[0].keyway_kind == "hub"
    assert abs(feats.keyways[0].width - 5.0) < 0.2
    assert abs(feats.keyways[0].depth - 2.3) < 0.2

    assert len(feats.bosses) == 1
    assert feats.bosses[0].shape_kind == "rectangular"
    assert abs((feats.bosses[0].width or 0.0) - 28.0) < 0.2
    assert abs(feats.bosses[0].height - 14.0) < 0.2

    assert len(feats.ribs) == 1
    assert feats.ribs[0].rib_kind == "gusset"
    assert abs(feats.ribs[0].thickness - 6.0) < 0.2

    hole_dias = sorted(round(h.diameter, 1) for h in feats.holes)
    assert 7.0 in hole_dias and 16.0 in hole_dias
    assert all(h.depth == "THRU" for h in feats.holes if abs(h.diameter - 7.0) < 0.2)
    # Pocket R4 corners and obround R5 ends must not leak into recognize_holes()
    assert all(round(h.diameter, 1) not in (8.0, 10.0) for h in feats.holes)

    with BuildDrawing(SheetSize.A3_LANDSCAPE) as sheet:
        TitleBlock(
            title="MACHINED HOUSING FEATURES",
            subtitle="B-REP AAG FEATURE RECOGNITION & AUTO-DIMENSIONING",
            drawing_number="MH-301",
            rev="REV A",
            date="2026-12-03",
            author="TECHDRAW AAG",
            material="AL 6061-T6",
            finish="CLEAR ANODIZE",
        )
        StandardMultiview(
            shape=part,
            options=MultiviewOptions(
                scale=1.0,
                spacing=28.0,
                show_hidden=True,
                auto_dimensions=False,
                auto_centerlines=True,
            ),
        )
        GeneralNotes(
            [
                "1. REMOVE ALL BURRS AND BREAK SHARP EDGES 0.3 x 45°.",
                "2. GENERAL TOLERANCES PER ISO 2768-mK.",
                "3. HUB KEYWAY PER DIN 6885-A (5 x 2.3 mm).",
            ]
        )

    auto_dimension_sheet(sheet, part, use_sdf=True, gpu=False)

    lint_issues = run_sheet_lint(sheet)
    if lint_issues:
        details = "; ".join(f"{i.code}: {i.message}" for i in lint_issues)
        raise RuntimeError(f"Expected 0 lint issues on machined housing drawing, got: {details}")

    sheet.export_svg(str(output_dir / "machined_housing_features.svg"), theme=Theme.DARK_BLUEPRINT)
    sheet.export_svg(str(output_dir / "machined_housing_features_white.svg"), theme=Theme.ISO_WHITE)
    sheet.export_pdf(str(output_dir / "machined_housing_features.pdf"))
    sheet.export_dxf(str(output_dir / "machined_housing_features.dxf"))
    print("Generated machined_housing_features outputs (lint_issues=0).")


if __name__ == "__main__":
    generate_machined_housing_features(Path(__file__).parent / "output")
