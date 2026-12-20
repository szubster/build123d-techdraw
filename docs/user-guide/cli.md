# Command-Line Interface (`techdraw`)

Convert any `build123d` Python script or STEP file into a production-ready PDF, SVG, or DXF technical drawing directly from the terminal or CI pipeline.

---

## Quick Usage

```bash
# Generate an A3 ISO white PDF from a build123d script
techdraw generate bracket.py --size A3 --theme iso_white -o bracket.pdf

# Convert a STEP file into an SVG blueprint (defaults to dark_blueprint)
techdraw generate housing.step -o housing.svg

# Project semantic STEP AP242 PMI (datums, dimensions, GD&T) onto views
techdraw generate plate_ap242.step --include-pmi -o plate_pmi.svg

# Export a 1:1 CNC flat-pattern DXF
techdraw generate plate.py --flat-pattern -o plate_cnc.dxf

# Omit -o to write <input_stem>.pdf in the current working directory
techdraw generate bracket.py
```

You can also invoke the CLI via `python -m build123d_techdraw`.

---

## Input Resolution (`.py` and `.step` / `.stp`)

### STEP Files

`.step` and `.stp` files are imported via `build123d.import_step()` and automatically laid out onto a standard ISO 128-3 **first-angle** multiview sheet (`Front`, `Top`, `Right`, `Isometric`) with automatic ISO 5455 scaling, hidden lines, centerlines, and collision-avoiding dimensions.

Pass `--include-pmi` to ingest STEP AP242 semantic PMI (datums, dimensional tolerances, and GD&T feature control frames) via `read_step_pmi()` in a single XCAF transfer and project them onto orthographic views with `DrawingSheet.add_pmi()`. When `--include-pmi` is enabled, `--auto-dimensions` is automatically suppressed to avoid duplicate dimensions unless explicitly re-enabled with `--auto-dimensions`. Any PMI warnings or skipped entities are printed to `stderr`.

### Python Scripts

`.py` scripts are executed in isolation and inspected automatically:

1. **Explicit target (`--var NAME`):** Looks up a variable or zero-argument factory function (for example `--var make_bracket`).
2. **Canonical names:** Checks `booklet`, `drawing`, `sheet`, `part`, `assembly`, `model`, `result`, and `shape` in order.
3. **Last defined object:** Otherwise picks the last `DrawingBooklet`, `DrawingSheet` / `BuildDrawing`, `BuildPart`, `BuildSketch`, or `Shape` created in the script.

If the script already builds a `DrawingSheet`, `BuildDrawing`, or `DrawingBooklet`, `techdraw` exports that sheet/booklet directly (preserving your custom views, sections, and GD&T annotations) while honoring `-o`, `--theme`, and any title-block override flags.

---

## Options Reference (`techdraw generate`)

| Option | Default | Description |
| :--- | :--- | :--- |
| `-o`, `--output` | `<input_stem>.<format>` | Output path (`.pdf`, `.svg`, `.dxf`) |
| `-f`, `--format` | inferred / `pdf` | Force output format (`pdf`, `svg`, `dxf`) |
| `--size` | `A3` | Paper size (`A0`–`A4`, `A3_PORTRAIT`, `LETTER`, etc.) |
| `--theme` | `dark_blueprint` | Color theme (`dark_blueprint`, `iso_white`, `print`, `white`) |
| `--layout` | `first_angle` | Projection method (`first_angle` ISO default, or `third_angle` ASME) |
| `--scale` | `auto` | Scale factor: `auto`, float (`0.5`), or ratio (`1:2`, `2:1`) |
| `--views` | `front,top,right,isometric` | Comma-separated views (`front`, `top`, `right`, `left`, `rear`, `bottom`, `iso`, …) |
| `--hidden` / `--no-hidden` | enabled | Include hidden edges in orthographic views |
| `--auto-dimensions` / `--no-auto-dimensions` | enabled (disabled with `--include-pmi`) | Auto-place ISO 129-1 dimensions |
| `--include-pmi` | disabled | Read STEP AP242 semantic PMI and project onto orthographic views (STEP inputs only) |
| `--centerlines` / `--no-centerlines` | enabled | Auto-place centermarks and centerlines |
| `--flat-pattern` | disabled | Export 1:1 unannotated geometry when writing `.dxf` |
| `--var` | auto-detect | Variable or zero-argument factory name in a `.py` script |
| `--title`, `--drawing-no`, `--rev`, `--author`, `--material`, `--finish`, `--project` | from filename / shape | Override ISO 7200 title block fields |
| `--lint` | disabled | Run the drawing linter and print warnings/errors to `stderr` |
| `--strict` | disabled | Implies `--lint` and exit with code `2` if any lint issue is found |
| `-q`, `--quiet` | disabled | Suppress output path printing on `stdout` |

---

## CI Quality Gate (`--lint --strict`)

Use `--strict` in automated build pipelines to fail the job whenever views overlap the title block, annotations clip sheet margins, or zero-length dimensions appear:

```bash
techdraw generate bracket.py --size A3 --theme iso_white --strict -o dist/bracket.pdf
```
