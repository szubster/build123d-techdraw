"""Assembly Blueprint & Automated BOM example."""

from pathlib import Path

import build123d as bd

from build123d_techdraw import (
    DrawingSheet,
    MultiviewOptions,
    PartInfo,
    SheetSize,
    Theme,
    add_assembly_bom_and_balloons,
    add_standard_multiview,
    set_part_info,
)


def generate_assembly_bom(output_dir: Path) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)

    # 1. Build an assembly of labeled components
    base = bd.Box(120.0, 80.0, 20.0)
    base.label = "Machined Baseplate"
    base.material = "alu_g6061_t6"
    set_part_info(base, PartInfo(part_no="BP-001", material_spec="AL 6061-T6"))

    pin1 = bd.Cylinder(radius=6.0, height=30.0).move(bd.Location((30.0, 20.0, 25.0)))
    pin1.label = "Dowel Pin"
    pin1.material = "alloy_steel"
    set_part_info(pin1, PartInfo(part_no="DP-002", material_spec="STEEL A2"))

    pin2 = bd.Cylinder(radius=6.0, height=30.0).move(bd.Location((-30.0, -20.0, 25.0)))
    pin2.label = "Dowel Pin"
    pin2.material = "alloy_steel"
    set_part_info(pin2, PartInfo(part_no="DP-002", material_spec="STEEL A2"))

    assembly = bd.Compound(children=[base, pin1, pin2])

    # 2. Create sheet and multi-view layout
    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    sheet.set_title_block(
        title="BASE ASSEMBLY",
        drawing_number="ASM-001",
        author="J. DOE",
        material="SEE BOM",
    )
    layout = add_standard_multiview(
        sheet,
        assembly,
        MultiviewOptions(
            scale="auto",
            show_hidden=True,
            auto_centerlines=True,
        ),
    )

    # 3. Automatically tally quantities, populate BOM table, and place radiating balloons
    assert layout.isometric is not None
    _bom, _balloons = add_assembly_bom_and_balloons(
        sheet=sheet,
        assembly=assembly,
        target_view=layout.isometric,
        balloon_distance=30.0,
    )

    # 4. Export to SVG (dark and white), PDF, and DXF
    sheet.export_svg(str(output_dir / "assembly_drawing.svg"), theme=Theme.DARK_BLUEPRINT)
    sheet.export_svg(str(output_dir / "assembly_drawing_white.svg"), theme=Theme.ISO_WHITE)
    sheet.export_pdf(str(output_dir / "assembly_drawing.pdf"))
    sheet.export_dxf(str(output_dir / "assembly_drawing.dxf"))
    print("Generated assembly drawing outputs.")


if __name__ == "__main__":
    generate_assembly_bom(Path(__file__).parent / "output")
