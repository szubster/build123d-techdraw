# STEP AP242 PMI Ingestion

Read semantic Product and Manufacturing Information (PMI) — datums, dimensional tolerances, and
GD&T feature control frames — directly from STEP AP242 files via OCCT XCAF and project them onto
2D orthographic drawing views with automated collision checks and `run_sheet_lint()` validation.

![STEP AP242 PMI Locating Plate](../assets/examples/step_ap242_pmi.svg#only-dark)
![STEP AP242 PMI Locating Plate](../assets/examples/step_ap242_pmi_white.svg#only-light)

See the runnable script at [`examples/step_ap242_pmi.py`](https://github.com/szubster/build123d-techdraw/blob/main/examples/step_ap242_pmi.py).

## Why single-transfer XCAF matters

`read_step_pmi(path)` reads the STEP file once through `STEPCAFControl_Reader` (`SetGDTMode(True)`)
and returns `StepPmiDocument.shape` from that exact same XCAF document. Sub-shape references in
`refs` therefore keep `TopoDS` TShape identity (`IsSame`) with `shape.faces()`, `shape.edges()`,
and `shape.vertices()`.

Graphic presentation coordinates (`plane`, `point`, `text_point`) are stored only as optional
view-affinity hints — final 2D positions are computed in paper space (mm) via `layout.occupancy`.

## Algebraic mode

```python
from build123d_techdraw import (
    DrawingSheet,
    MultiviewOptions,
    SheetSize,
    add_standard_multiview,
    read_step_pmi,
)

pmi = read_step_pmi("part_ap242.step")

sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
add_standard_multiview(sheet, pmi.shape, options=MultiviewOptions(auto_dimensions=False))
report = sheet.add_pmi(pmi)

assert report.is_lint_clean, report.lint_issues
sheet.export_svg("part_pmi.svg")
```

## Builder mode

```python
from build123d_techdraw import (
    BuildDrawing,
    MultiviewOptions,
    PmiProjectionOptions,
    ProjectPmi,
    SheetSize,
    StandardMultiview,
    read_step_pmi,
)

pmi = read_step_pmi("part_ap242.step")

with BuildDrawing(SheetSize.A3_LANDSCAPE) as sheet:
    StandardMultiview(pmi.shape, options=MultiviewOptions(auto_dimensions=False))
    pmi_step = ProjectPmi(pmi, options=PmiProjectionOptions(include_dimensions=True))

print(len(pmi_step.report.projected), pmi_step.report.skipped, pmi_step.report.warnings)
```

## CLI

Project semantic AP242 PMI directly from the command line via `--include-pmi`:

```bash
# Project AP242 PMI onto orthographic views (auto-dimensions disabled by default)
techdraw generate part_ap242.step --include-pmi --strict -o part_pmi.svg

# Combine PMI projection with automatic ISO 129-1 dimensions
techdraw generate part_ap242.step --include-pmi --auto-dimensions -o part_pmi.pdf
```

See the [CLI User Guide](cli.md) for all formatting, layout, and title-block options.

## Reporting and scope

`PmiProjectionReport` never drops unsupported entities silently:

- `projected`: created `Annotation` instances (`DatumFeatureSymbol`, `FeatureControlFrame`,
  `LinearDimension`, `DiameterDimension`, `RadialDimension`, `AngularDimension`, plus
  `GraphicPmi` fallbacks) — including ISO 129-1 boxed TED (`basic=True`) and parenthesized
  auxiliary (`reference=True`) dimensions decoded from canonical CAx-IF AP242 `'theoretical'` /
  `'auxiliary'` modifiers (`DESCRIPTIVE_REPRESENTATION_ITEM` and raw STEP `TYPE_QUALIFIER`).
- `graphic_fallbacks`: subset of `projected` containing `GraphicPmi` annotations produced via
  OCCT `XCAFDimTolObjects::GetPresentation()` / `XCAFDoc_DimTolTool::GetGDTPresentations()` when
  semantic PMI entities are absent, empty, or unsupported (projected through `SheetView.to_sheet_3d`
  onto CSS classes `.pmi-presentation` / `.pmi-presentation-fill` and DXF layer
  `PMI_PRESENTATION`; disable with `PmiProjectionOptions(include_graphic_fallback=False)`).
- `skipped`: entities deferred, ambiguous, or invalid (e.g. datum targets, unsupported XCAF
  dimension types without a graphic presentation, non-canonical/ambiguous or conflicting AP242
  TED/reference modifiers, or ISO 1101 form tolerances illegally referencing datums).
- `warnings`: non-fatal diagnostics (e.g. >3 datums truncated, rotated view notice, graphic
  presentation fallback notices, or ISO 129-1 basic/reference dimensions carrying an individual
  tolerance).
- `lint_issues`: output of `run_sheet_lint(sheet)` when `run_lint=True`.

Follow-up AP242 projection enhancements (compound datums, datum targets, composite FCF
projection, and unlinked raw `StepVisual_TessellatedAnnotationOccurrence` entities) are tracked
on the roadmap (`TD-36`, `TD-52`, `TD-57`).
