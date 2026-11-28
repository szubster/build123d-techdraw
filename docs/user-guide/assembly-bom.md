# Assemblies & Bill of Materials (BOM)

`build123d-techdraw` provides automated assembly drafting with recursive component identification, structured BOM table generation, and outward-radiating balloon callouts.

---

## 🔩 Labeling Assembly Components

In `build123d`, assign labels to parts or sub-assemblies before combining them into a `bd.Compound`:

```python
import build123d as bd

# 1. Component 1: Aluminum Base
base = bd.Box(100.0, 60.0, 15.0)
base.label = "Base Plate"

# 2. Component 2: Steel Pins (Quantity = 2)
pin1 = bd.Cylinder(radius=5.0, height=20.0).move(bd.Location((25.0, 15.0, 17.5)))
pin1.label = "Alignment Pin"

pin2 = bd.Cylinder(radius=5.0, height=20.0).move(bd.Location((-25.0, -15.0, 17.5)))
pin2.label = "Alignment Pin"

# Combine into compound
assembly = bd.Compound(children=[base, pin1, pin2])
```

### Part numbers and materials

The BOM groups components by `label`. Part number and material text come from a typed
`PartInfo` attached with `set_part_info`. When `material_spec` is empty, the BOM uses the
shape's build123d `material` (e.g. `"alu_g6061_t6"` -> `ALU G6061 T6`), else `STANDARD`:

```python
from build123d_techdraw import PartInfo, set_part_info

base.material = "alu_g6061_t6"  # build123d's own material field
set_part_info(base, PartInfo(part_no="BP-001", material_spec="AL 6061-T6"))
set_part_info(pin1, PartInfo(part_no="DP-002"))  # material from pin1.material, if set
```

`PartInfo` survives `copy`/`moved()`, but a boolean operation (`a - b`) returns a new shape
without it, so attach it to the finished component.

---

## 📋 Generating the BOM Table

Use `generate_assembly_bom` to tally quantities:

```python
from build123d_techdraw import generate_assembly_bom

bom_items = generate_assembly_bom(assembly)
for item in bom_items:
    print(f"Item #{item.item_no}: {item.qty}x {item.description} ({item.part_no})")
# Output:
# Item #1: 1x Base Plate (PART-001)
# Item #2: 2x Alignment Pin (PART-002)
```

---

## 🎈 Automated Balloon Callouts

Use `add_assembly_bom_and_balloons` to automatically populate the sheet's BOM table and place numbered balloon circles pointing directly to each part's center in 3D space:

```python
from build123d_techdraw import (
    DrawingSheet,
    SheetSize,
    add_assembly_bom_and_balloons,
    add_standard_multiview,
)

sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
sheet.set_title_block(title="BASE ASSEMBLY", drawing_number="ASM-001")

# Create multi-view layout
layout = add_standard_multiview(sheet, assembly, scale="auto")

# Auto-place BOM table and radiating balloons on the Isometric view
bom, balloons = add_assembly_bom_and_balloons(
    sheet=sheet,
    assembly=assembly,
    target_view=layout.isometric,
    balloon_distance=30.0,
)

sheet.export_svg("assembly_drawing.svg")
```

---

## 🖼️ Generated Output Preview

The rendered assembly drawing with populated BOM table and balloon callouts:

![Assembly Drawing with BOM and Balloons](../assets/examples/assembly_drawing.svg#only-dark)
![Assembly Drawing with BOM and Balloons](../assets/examples/assembly_drawing_white.svg#only-light)

!!! tip "Try It Yourself"
    Run the complete assembly script:
    ```bash
    uv run python examples/assembly_bom.py
    ```
    Generated outputs are available in `examples/output/assembly_drawing.svg`, `assembly_drawing.pdf`, and `assembly_drawing.dxf`.
