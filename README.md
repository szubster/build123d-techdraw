# build123d-techdraw

[![CI](https://github.com/szubster/build123d-techdraw/actions/workflows/ci.yml/badge.svg)](https://github.com/szubster/build123d-techdraw/actions/workflows/ci.yml)
[![Docs](https://github.com/szubster/build123d-techdraw/actions/workflows/docs.yml/badge.svg)](https://szubster.github.io/build123d-techdraw/)
[![PyPI](https://img.shields.io/pypi/v/build123d-techdraw.svg?color=blue)](https://pypi.org/project/build123d-techdraw/)
[![Python Versions](https://img.shields.io/pypi/pyversions/build123d-techdraw.svg)](https://pypi.org/project/build123d-techdraw/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Mypy](https://img.shields.io/badge/types-mypy%20strict-blue.svg)](https://mypy-lang.org/)

**build123d-techdraw** is a modern, high-performance, Apache 2.0-licensed 2D technical drawing and blueprint engine for [`build123d`](https://github.com/gumyr/build123d) (v0.13.0+) and Python CAD.

---

## 🎯 Comparison Matrix

| Feature | `build123d-techdraw` | `draftwright` | `build123d-drafting-helpers` |
| :--- | :--- | :--- | :--- |
| **Open Source License** | **Apache 2.0** (Permissive, enterprise friendly) | AGPLv3 (Copyleft, restrictive) | MIT |
| **build123d Compatibility** | **>= 0.13.0** (Strictly stable public APIs) | < 0.12 (Crashes on OCP symbols) | Legacy |
| **Annotation Architecture** | **True 2D Paper-Space (mm)** | 3D B-Rep sketch faces (bloats kernel) | Pure 2D overlay |
| **Dual-Theme SVG** | **Yes** (Dark Blueprint & Clean White ISO via CSS variables; live toggle in 3D HTML5) | No (Raster/Basic SVG) | No |
| **GPU Shaded + Vector Views** | **Yes** (Opt-in WebGPU: Gooch, Toon, Blueprint, BOM, X-Ray + SSAO) | No | No |
| **GPU Visibility-Buffer HLR** | **Yes** (Fast WebGPU depth + Face-ID HLR with crisp vector output) | No | No |
| **SDF / JFA Smart Layout** | **Yes** (2D Euclidean clearance field for dims, balloons & leaders) | No | No |
| **Interactive 3D HTML5 Export** | **Yes** (Zero-CDN `<techdraw-viewer>` WebGL2 viewport, section cut, explode, BOM linking) | No | No |
| **Standard ISO 5457 Borders** | **Yes** (A0–A4 portrait/landscape, grid marks) | Custom templates | Partial |
| **ISO 7200 Title Blocks** | **Yes** (Configurable fields, projection cones) | Hardcoded | Minimal |
| **GD&T Feature Control Frames** | **Yes** (ISO 1101 composite/multi-tier FCF, ISO 5459 datums & datum targets) | No | No |
| **STEP AP242 PMI Ingestion** | **Yes** (Semantic datums, dims, GD&T & graphic presentation fallback) | No | No |
| **ISO 1302 Surface Roughness** | **Yes** (Machining required/prohibited symbols) | No | No |
| **Automated Multi-View Layout** | **Yes** (ISO first-angle default, auto-scale solver, parallel projection) | Manual view placement | Manual |
| **Automated Assembly BOM** | **Yes** (Recursive component discovery & balloons) | Manual BOM tables | No |
| **Multi-Format Export** | **SVG, Native PDF 1.4 (16×–30× faster), 1:1 DXF, 3D HTML5** | SVG / PDF | SVG |

---

## 🏗️ Core Architecture: Paper-Space Hybrid

Traditional automated drafting tools often generate dimension arrows and text as 3D planar B-Rep faces directly in the CAD kernel. This causes severe computational slowdowns, bloats the OpenCASCADE kernel memory, and causes text sizes to distort when views are scaled.

**build123d-techdraw** implements a **paper-space hybrid vector architecture**:
1. **Geometry Projection:** 3D shapes are projected via `build123d.Drawing` into pure 2D vector path segments.
2. **Paper-Space Annotations:** Dimensions, GD&T frames, surface finish symbols, BOM balloons, centerlines, and ISO 7200 title blocks are rendered directly in true 2D paper space ($mm$).
3. **Invariant Typography:** Text heights ($2.5\text{ mm}$ for dimensions, $3.5\text{ mm}$ for headers) and arrowheads remain crisp, invariant, and fast, regardless of whether a view is scaled $1:1$, $1:5$, or $10:1$.

---

## 📦 Installation

```bash
# Core package (100% GPU-free, with uv)
uv add build123d-techdraw

# Optional WebGPU acceleration (shaded views, GPU HLR, WGSL SDF layout)
uv add build123d-techdraw --extra gpu

# With pip
pip install build123d-techdraw
pip install "build123d-techdraw[gpu]"
```

---

## 🚀 GPU Shading, Visibility-Buffer HLR, SDF Layout & Interactive 3D HTML5

- **WebGPU Shaded + Vector-Edge Views:** Render Gooch + SSAO, Blueprint Shaded, Toon, BOM Part Colors, or X-Ray Fresnel views underneath exact vector edges in both SVG and native PDF 1.4 (`examples/shaded_technical_views.py`).
- **GPU Visibility-Buffer HLR:** Accelerate hidden-line removal on large assemblies (`hlr="gpu" | "auto"`) while keeping crisp vector SVG/PDF/DXF output (`examples/gpu_hlr_assembly.py`).
- **SDF / Jump-Flooding Smart Layout:** Compute a 2D sheet clearance field (`compute_sheet_sdf`, WebGPU JFA+1 with automatic CPU SciPy EDT fallback) for zero-overlap dimensions, balloons, and leaders (`examples/sdf_smart_layout.py`).
- **Zero-CDN Interactive 3D-in-2D HTML5:** Export a single `.html` file (`sheet.export_html(...)`) with a live WebGL2 3D viewport, custom GLSL shaders, X/Y/Z section-plane cuts, assembly explode, and BOM hover/click linking (`examples/interactive_3d_blueprint.py`).
- **Fast Core CPU & Native PDF 1.4:** 4D spatial-hash hidden-edge deduplication (~11× faster), parallel multi-view projection, and native PDF 1.4 output (16×–30× faster; run `uv run python examples/benchmark_performance.py`).

<p align="center">
  <img src="examples/output/shaded_technical_views.svg" alt="WebGPU Shaded Technical Views" width="100%">
</p>

---

## ⚡ Quickstart

```python
import build123d as bd
from build123d_techdraw import (
    DrawingSheet,
    MultiviewOptions,
    SheetSize,
    add_standard_multiview,
)

# 1. Model a 3D CAD part
part = bd.Box(100.0, 50.0, 30.0)

# 2. Set up an ISO A3 drawing sheet
sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
sheet.set_title_block(
    title="ENCLOSURE BASE",
    drawing_number="DWG-001",
    author="J. DOE",
    material="AL 6061-T6",
)

# 3. Add standard orthographic multi-view layout with auto-scaling
layout = add_standard_multiview(
    sheet=sheet,
    shape=part,
    options=MultiviewOptions(
        scale="auto",  # Automatically selects standard ISO 5455 scale
        auto_dimensions=True,  # Adds overall Length, Height, and Depth dimensions
        # layout="first_angle" is the ISO default; pass "third_angle" for ASME / US drawings
    ),
)

# 4. Export to interactive SVG, print-ready vector PDF, and 1:1 DXF
sheet.export_svg("blueprint.svg")
sheet.export_pdf("drawing.pdf")
sheet.export_dxf("flat_pattern.dxf")
```

### 🖼️ Generated Output Preview

<p align="center">
  <img src="examples/output/quickstart_enclosure.svg" alt="Enclosure Base Blueprint" width="100%">
</p>

> [!TIP]
> View full interactive SVG, vector PDF, and 1:1 DXF files in the [`examples/output/`](examples/output/) directory. Run this script directly with `uv run python examples/quickstart_enclosure.py`.

---

## 🎨 Native build123d Paradigms: Builder & Algebraic Modes

`build123d-techdraw` supports **both programming modes** that `build123d` users love, with **direct 3D topological selections** (`edges()`, `faces()`, `vertices()`):

### 1. 🏗️ Builder Mode (Context Managers & Auto-Registration)

```python
import build123d as bd
from build123d_techdraw import (
    BuildDrawing,
    CenterMark,
    DatumFeature,
    FeatureControlFrame,
    FrontView,
    GDTCharacteristic,
    GeneralNotes,
    IsometricView,
    LinearDimension,
    SheetSize,
    TitleBlock,
    TopView,
)

with BuildDrawing(SheetSize.A3_LANDSCAPE) as sheet:
    TitleBlock(title="BRACKET BLUEPRINT", drawing_no="DWG-001", material="AL 6061-T6")
    GeneralNotes(["1. ALL DIMENSIONS IN MILLIMETERS.", "2. ISO 2768-mK."])

    # Front View with topological annotations
    with FrontView(part, center=(150.0, 105.0), scale=1.0) as front:
        CenterMark(part.faces().filter_by(bd.GeomType.CYLINDER)[0])
        LinearDimension(part.edges().filter_by(bd.Axis.Z).sort_by(bd.Axis.X)[0], offset=-15.0)
        DatumFeature("A", target=part.faces().sort_by(bd.Axis.Z)[0])
        FeatureControlFrame(
            GDTCharacteristic.PARALLELISM,
            tolerance_value="0.05",
            datum_refs=["A"],
            target=part.faces().sort_by(bd.Axis.Z)[-1],
        )

    # Top View below the Front View (ISO first-angle), dimensioned along its front edge
    with TopView(part, center=(150.0, 180.0), scale=1.0):
        front_edge = part.vertices().group_by(bd.Axis.Y)[0]
        v_min = front_edge.sort_by(bd.Axis.X)[0]
        v_max = front_edge.sort_by(bd.Axis.X)[-1]
        LinearDimension(v_min, v_max, offset=15.0, direction="horizontal")

    with IsometricView(part, center=(265.0, 105.0), scale=0.8):
        pass

sheet.export_svg("bracket_builder.svg")
```

### 2. ⚡ Algebraic Mode (Operators, Chaining & Composition)

```python
import build123d as bd
from build123d_techdraw import (
    CenterMark,
    DrawingSheet,
    FrontView,
    IsometricView,
    LinearDimension,
    SheetSize,
    TitleBlock,
    TopView,
)

sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
sheet += TitleBlock(title="BRACKET BLUEPRINT", drawing_no="DWG-001", material="AL 6061-T6")

# Create views and layout relatively
front = FrontView(part, scale=1.0).locate((150.0, 105.0))
top = TopView(part, scale=1.0).align_to(front, direction="below", spacing=25.0)
iso = IsometricView(part, scale=0.8).align_to(front, direction="right", spacing=50.0)

# Attach dimensions directly to views
front += CenterMark(part.faces().filter_by(bd.GeomType.CYLINDER)[0])
front += LinearDimension(part.edges().filter_by(bd.Axis.Z).sort_by(bd.Axis.X)[0], offset=-15.0)
front_edge = part.vertices().group_by(bd.Axis.Y)[0].sort_by(bd.Axis.X)
top += LinearDimension(front_edge[0], front_edge[-1], offset=15.0)

# Compose onto sheet via operators
sheet += [front, top, iso]
sheet.export_svg("bracket_algebraic.svg")
```

---

## 🔩 Assembly Blueprint & Automated BOM

```python
import build123d as bd
from build123d_techdraw import (
    DrawingSheet,
    SheetSize,
    add_assembly_bom_and_balloons,
    add_standard_multiview,
)

# 1. Build an assembly of labeled components
base = bd.Box(120.0, 80.0, 20.0)
base.label = "Machined Baseplate"

pin1 = bd.Cylinder(radius=6.0, height=30.0).move(bd.Location((30.0, 20.0, 25.0)))
pin1.label = "Dowel Pin"

pin2 = bd.Cylinder(radius=6.0, height=30.0).move(bd.Location((-30.0, -20.0, 25.0)))
pin2.label = "Dowel Pin"

assembly = bd.Compound(children=[base, pin1, pin2])

# 2. Create sheet and multi-view layout
sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
layout = add_standard_multiview(sheet, assembly)

# 3. Automatically tally quantities, populate BOM table, and place radiating balloons
bom, balloons = add_assembly_bom_and_balloons(
    sheet=sheet,
    assembly=assembly,
    target_view=layout.isometric,
    balloon_distance=30.0,
)

sheet.export_svg("assembly_drawing.svg")
```

### 🖼️ Generated Output Preview

<p align="center">
  <img src="examples/output/assembly_drawing.svg" alt="Assembly Drawing with Automated BOM and Balloons" width="100%">
</p>

> [!TIP]
> Run this example directly with `uv run python examples/assembly_bom.py`. Output files are saved to [`examples/output/`](examples/output/).

---

## 🎨 Dual-Theme SVG

Exported SVGs embed CSS custom properties for both themes (`theme-dark-blueprint` and `theme-iso-white`), letting you choose the export theme directly (`Theme.DARK_BLUEPRINT` or `Theme.ISO_WHITE`) or switch CSS classes live inside the interactive 3D HTML5 `<techdraw-viewer>`:

- **Dark Engineering Blueprint:** Deep navy background (`#0B192C`), crisp white visible lines (`#FFFFFF`), sky-cyan dimensions and borders (`#38BDF8`), and blueprint-blue section hatching (`#0284C7`).
- **Clean White ISO Archival:** Pure white paper (`#FFFFFF`), solid black visible lines and dimensions (`#000000`), slate-gray dashed hidden lines (`#64748B`), and standard engineering typography.

---

## 🖥️ Headless CLI

Generate production-ready PDF, SVG, or DXF blueprints directly from a `build123d` Python script or STEP file without writing drawing boilerplate:

```bash
# From a build123d Python script
techdraw generate bracket.py --size A3 --theme iso_white -o bracket.pdf

# From a STEP file
techdraw generate housing.step -o housing.svg

# From a STEP AP242 file with semantic PMI (datums, dims, GD&T)
techdraw generate plate_ap242.step --include-pmi -o plate_pmi.svg
```

---

## 🧪 Development & Quality Standards

`build123d-techdraw` adheres to modern Python packaging and CI/CD standards:

- **Package Manager:** `uv` (`uv run`, `uv lock`).
- **Build Backend:** `hatchling` + `hatch-vcs` for dynamic Git-tag versioning.
- **Linter & Formatter:** `ruff` with line length 100.
- **Type Checkers:** `mypy` in **strict mode** and `pyright` (100% typed public APIs).
- **Test Matrix:** `pytest` + `pytest-cov` across Python 3.11, 3.12, 3.13, 3.14.

```bash
# Run linters
uv run ruff check
uv run ruff format --check

# Run strict type checking
uv run mypy src examples
uv run pyright

# Run test suite with coverage
uv run pytest

# Build documentation
uv run mkdocs build --strict
```

---

## 📄 License

Licensed under the [Apache License, Version 2.0](LICENSE).
