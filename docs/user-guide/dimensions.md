# Dimensions & Text Annotations

`build123d-techdraw` renders all dimensions in **true 2D paper space (mm)**.

---

## 📏 Dimension Types

### 1. Horizontal Dimensions

```python
# Dimension between model X=-40.0 and X=+40.0 at baseline model Y=-10.0
layout.front.dim_horizontal(
    model_x1=-40.0,
    model_x2=40.0,
    model_y=-10.0,
    offset_y=12.0,  # Positive moves downward in paper space
    tolerance="±0.1",
    prefix="2x ",
)
```

### 2. Vertical Dimensions

```python
# Dimension between model Z=0.0 and Z=30.0 at baseline model X=-40.0
layout.front.dim_vertical(
    model_y1=0.0,
    model_y2=30.0,
    model_x=-40.0,
    offset_x=-15.0,  # Negative moves leftward in paper space
    tolerance="H7",
)
```

If the requested offset would put the dimension line or its text (rotated text and tolerance
suffix included) on or inside the view outline, the dimension is pushed outward to the first free
row: `FIRST_DIM_OFFSET_MM` (10 mm) from the view, then `DIM_STACK_STEP_MM` (7 mm) past any
parallel dimension already there (ISO 129-1). The offset you asked for is kept in
`requested_offset`. Text too long for the span goes on an extension of the dimension line.

### 3. Aligned (Skewed) Dimensions

```python
layout.front.dim_aligned(
    p1=(10.0, 10.0),
    p2=(40.0, 50.0),
    offset=8.0,
)
```

### 4. Radial Dimensions (R)

```python
# Radial dimension pointing to a fillet or round
sheet.add_radial_dimension(
    center=(100.0, 100.0),
    radius=15.0,
    angle_deg=45.0,
    tolerance="±0.05",
)
```

### 5. Diameter Dimensions (⌀)

```python
# Full diametral dimension with leader shelf
sheet.add_diameter_dimension(
    center=(100.0, 100.0),
    diameter=20.0,
    angle_deg=30.0,
    tolerance="H7",
)
```

The leader keeps its short default length when the landing shelf and text are clear of the view's
edges, bolt circles and other annotations. Otherwise it is lengthened until the text clears them,
at most to just outside the view's outline.

### 6. Diametral Centerline Half-Dimensions (ISO 129-1 §5.2.3)

For turned parts, shafts, and half-section views, `HalfDiameterDimension` draws a single extension
line and arrowhead on one cylindrical contour with the dimension line extending past the axis of
symmetry and displaying the full diameter (`⌀D`):

```python
from build123d_techdraw import Anchor, HalfDiameterDimension, Tolerance

# Directly from a cylindrical face or semantic Anchor (auto-detects diameter and axis)
HalfDiameterDimension(
    Anchor.of(journal_face, shape=shaft),
    offset=-14.0,
    tolerance=Tolerance.fit("h6"),
)

# Or via SheetView helper
section_view.dim_half_diameter(
    feature_point=(120.0, 130.0),
    centerline_coord=150.0,
    diameter=40.0,
    offset=-12.0,
)
```

### 7. Basic (TED) & Reference Dimensions (ISO 129-1)

All seven dimension classes (`LinearDimension`, `RadialDimension`, `DiameterDimension`,
`HalfDiameterDimension`, `AngularDimension`, `OrdinateDimension`, and `OrdinateDimensionSet`)
accept two mutually exclusive keyword flags:

- `basic=True` — encloses the dimension value in a continuous narrow rectangular frame
  (ISO 129-1 Theoretically Exact Dimension / ASME Basic), rendered across SVG, PDF, and DXF.
- `reference=True` — wraps the complete dimension indication in parentheses, e.g. `(80)`, `(⌀12)`,
  `(R5)`, `(45°)` (ISO 129-1 auxiliary / ASME reference dimension).

```python
from build123d_techdraw import DiameterDimension, LinearDimension

# ISO 129-1 theoretically exact (basic) dimension in a frame
LinearDimension(start=(20, 40), end=(80, 40), offset=-10, dim_type="horizontal", basic=True)

# ISO 129-1 auxiliary (reference) dimension in parentheses: (⌀12)
DiameterDimension(center=(90, 90), diameter=12, reference=True)
```

Passing both `basic=True` and `reference=True` raises `ValueError`.

### 8. DIN 509 Relief Undercut & Conical Chamfer Callouts

```python
from build123d_techdraw import (
    ChamferCallout,
    UndercutCallout,
    get_din509_spec,
    recommend_din509_undercut,
)

# Look up or recommend standard DIN 509 relief undercuts (Forms E, F, G, H)
spec = recommend_din509_undercut(diameter=26.0, form="E")  # DIN 509 - E 0.8 × 0.3
UndercutCallout(target=(140.0, 152.0), spec=spec, roughness="Ra 1.6")

# Conical chamfer faces automatically extract axial width and bevel angle
ChamferCallout(chamfer_cone_face)  # e.g. "2 × 45°"
```

---

## 🏷️ Centerlines & Crosshairs

### Center Crosshairs (`centermark`)

```python
# Draw center crosshairs on a hole at model coordinates (X, Y)
layout.front.centermark(model_x=0.0, model_y=15.0, size=8.0)
```

### Centerlines (`centerline_horizontal` / `centerline_vertical`)

```python
# Draw dash-dot centerlines through symmetry planes
layout.front.centerline_horizontal(model_y=0.0)
layout.front.centerline_vertical(model_x=0.0)
```

### Bolt Circle / Pitch Circle Diameter (`bolt_circle`)

```python
# 6-hole bolt circle with diameter 50mm
layout.front.bolt_circle(
    center_model=(0.0, 0.0),
    diameter_model=50.0,
    num_holes=6,
    start_angle_deg=0.0,
)
```

---

## 📝 Leaders & Multi-Line Notes

```python
layout.front.leader(
    model_x=12.0,
    model_y=10.0,
    lines=[
        "2x M6x1.0 THRU",
        "C'BORE ⌀10.5 x 6.0 DEEP",
    ],
    elbow_dx=18.0,
    elbow_dy=-14.0,
    terminator="arrow",  # or "dot"
)
```

Leader callouts (`LeaderNote`, `HoleCallout`, `ThreadCallout`, `ChamferCallout`) keep the
requested elbow offset when the text is clear of the view's edges. If it is not, the elbow is
moved outward in 2.5 mm steps, along the requested direction or its mirror images, until the text
clears the edges, preferring the shortest leader that keeps the text outside the view and away
from other annotations. The offset you asked for stays in `requested_elbow_offset`; `elbow_offset`
is the one drawn. The check uses the part's edges, so the side outlines of curved surfaces are
not considered, and rotated views are skipped.

### Welding Symbols (ISO 2553, system A)

`WeldingSymbol` draws the solid reference line with a dashed identification line 1.5 mm below
it. The arrow-side weld symbol (`arrow_side=True`) sits on the solid line; the other-side symbol
(`arrow_side=False`) hangs below the dashed line, so neither line crosses the text. The tail fork
is at the far end of the reference line, and the field-weld flag is drawn filled at the elbow.
Weld symbols do not move away from geometry by themselves; choose `elbow_offset` accordingly.

---

## 🛠️ Sheet Metal Bend Lines, Schedules & Punch Markers

`BendLineAnnotation` draws `UP` bends (`line-bend-up`, ISO 128-2 dash-dot-dot) and `DOWN` bends
(`line-bend-down`, dashed) with ISO 3098 bottom/right-readable inline callouts (automatically
falling back to a collision-free leader on short bend lines). `PunchMarker` adds oriented
crosshairs and tooling tags (`ROUND`, `OBROUND`, `SQUARE`, `RECTANGLE`, `D_HOLE`, `LOUVER`,
`EMBOSS`, `KNOCKOUT`).

```python
from build123d_techdraw import BendTable, PunchTable, unfold_sheet_metal

fp = unfold_sheet_metal(bracket_part, k_factor="din6935")
flat_view = sheet.add_flat_pattern(fp, center=(135.0, 140.0), scale=0.5)
flat_view.auto_dimension_flat_pattern()

BendTable(fp, position=(303.0, 210.0), sheet=sheet)
PunchTable(fp, position=(318.0, 160.0), grouped=True, sheet=sheet)
```

---

## 🔍 3D B-Rep Feature Recognition & Canonical Auto-Dimensioning

`recognize_features(shape)` builds a B-Rep Attributed Adjacency Graph (AAG) over your `build123d` solid and classifies manufacturing features with strict mutual exclusion so cylindrical pocket fillets and obround slot end-caps never leak into `recognize_holes()`:

- **Holes & Bolt Circles** (`recognize_holes`, `recognize_bolt_circles`) — simple, counterbored, countersunk, and threaded holes (`> 200°` cylindrical sweep) plus concentric bolt circles (PCD).
- **Blind & Polygonal Pockets** (`recognize_pockets`) — sharp and filleted rectangular cavities or arbitrary closed polygonal pockets (`include_through=True` also yields square/short through cutouts with `L/W < 1.5`).
- **Slots** (`recognize_slots`) — blind or through `obround` slots, two-wall open `channel` slots, `half_open` end slots, and elongated through cutouts (`rectangular_through`, `L/W >= 1.5`).
- **Keyways** (`recognize_keyways`) — DIN 6885 external `shaft` keyways, internal bore `hub` keyways, and DIN 6888 `woodruff` keyseats.
- **External Bosses** (`recognize_bosses`) — `cylindrical`, `rectangular` (sharp or filleted), `obround`, and `polygonal` bosses, including bosses braced by gusset ribs.
- **Stiffening Ribs** (`recognize_ribs`) — triangular `gusset` ribs, `rectangular` flange ribs, and interior pocket `web` ribs, with automatic `quantity` grouping for radial/periodic patterns.
- **Planar Steps** (`recognize_steps`) — interior shoulders (`exclude_features=True` by default omits faces already claimed by pockets, slots, keyways, bosses, and ribs).

When you enable `MultiviewOptions(auto_dimensions=True)` on `StandardMultiview` / `add_standard_multiview` or call `layout.auto_dimension()` / `auto_dimension_sheet(..., use_sdf=True)`, each recognized feature is assigned once to its canonical ISO orthographic view (width/length/height stacked per ISO 129-1, slot centerlines on plan views, and non-overlapping `LeaderNote` / `HoleCallout` annotations).

```python
from build123d_techdraw import recognize_features
from build123d_techdraw.layout.auto_dimension import auto_dimension_sheet

feats = recognize_features(part)
print(len(feats.pockets), len(feats.slots), len(feats.keyways), len(feats.ribs))
auto_dimension_sheet(sheet, part, use_sdf=True)
```
