"""Generate all example drawings in SVG, PDF, DXF, HTML, and GPU-shaded PNG formats."""

import argparse
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from build123d_techdraw import is_gpu_enabled

# Examples whose SVG outputs are 100% deterministic across CPU/OS and checked byte-for-byte in CI.
DETERMINISTIC_SVG_PREFIXES: tuple[str, ...] = (
    "quickstart_enclosure",
    "assembly_drawing",
    "stepped_bracket",
    "algebraic_mode_bracket",
    "builder_mode_bracket",
    "advanced_views",
    "precision_flange",
    "turned_shaft",
    "welded_frame_booklet",
    "interactive_3d_blueprint",
    "sdf_smart_layout",
    "sheet_metal_bracket",
    "custom_title_block_template",
    "machined_housing_features",
    "step_ap242_pmi",
    "composite_gdt_fixture",
)

# Examples whose outputs depend on GPU/Vulkan shader rasterization and are verified perceptually
# via SSIM + pixel tolerance in CI (tests/raster_diff.py).
GPU_EXAMPLE_PREFIXES: tuple[str, ...] = (
    "shaded_technical_views",
    "gpu_hlr_assembly",
)


def deterministic_svg_paths(repo_root: Path) -> list[Path]:
    """Return all deterministic golden SVG paths under examples/output and docs/assets/examples."""
    roots = (
        repo_root / "examples" / "output",
        repo_root / "docs" / "assets" / "examples",
    )
    matched: list[Path] = []
    for root in roots:
        for prefix in DETERMINISTIC_SVG_PREFIXES:
            svgs = sorted(root.glob(f"{prefix}*.svg"))
            if not svgs:
                raise FileNotFoundError(f"No golden SVG files matched '{prefix}*.svg' in {root}")
            matched.extend(svgs)
    return matched


def generate_all(output_dir: Path, sync_docs: bool = True, include_gpu: bool | None = None) -> None:
    """Run all example generators and optionally sync SVG/PNG/HTML assets to docs/assets/examples/."""
    from advanced_views import generate_advanced_views
    from algebraic_mode_bracket import generate_algebraic_mode_drawing
    from assembly_bom import generate_assembly_bom
    from builder_mode_bracket import generate_builder_mode_drawing
    from composite_gdt_fixture import generate_composite_gdt_fixture
    from custom_title_block_template import generate_custom_title_block_template
    from gpu_hlr_assembly import generate_gpu_hlr_assembly
    from interactive_3d_blueprint import generate_interactive_3d_blueprint
    from machined_housing_features import generate_machined_housing_features
    from precision_flange import generate_precision_flange
    from quickstart_enclosure import generate_quickstart
    from sdf_smart_layout import generate_sdf_smart_layout
    from shaded_technical_views import generate_shaded_technical_views
    from sheet_metal_bracket import generate_sheet_metal_bracket
    from step_ap242_pmi import generate_step_ap242_pmi
    from stepped_bracket import generate_stepped_bracket
    from turned_shaft import generate_turned_shaft
    from welded_frame_booklet import generate_welded_frame_booklet

    repo_root = Path(__file__).resolve().parent.parent
    docs_assets = repo_root / "docs" / "assets" / "examples"

    output_dir.mkdir(parents=True, exist_ok=True)

    cpu_generators: list[tuple[str, Callable[[Path], None]]] = [
        ("Quickstart Enclosure", generate_quickstart),
        ("Assembly BOM", generate_assembly_bom),
        ("Stepped Bracket", generate_stepped_bracket),
        ("Algebraic Mode Bracket", generate_algebraic_mode_drawing),
        ("Builder Mode Bracket", generate_builder_mode_drawing),
        ("Advanced Views", generate_advanced_views),
        ("Precision Flange", generate_precision_flange),
        ("Turned Shaft", generate_turned_shaft),
        ("Welded Frame Booklet", generate_welded_frame_booklet),
        ("Interactive 3D Blueprint", generate_interactive_3d_blueprint),
        ("SDF Smart Layout", generate_sdf_smart_layout),
        ("Sheet Metal Bracket", generate_sheet_metal_bracket),
        ("Custom Title Block Template", generate_custom_title_block_template),
        ("Machined Housing Features", generate_machined_housing_features),
        ("STEP AP242 PMI", generate_step_ap242_pmi),
        ("Composite GD&T Fixture", generate_composite_gdt_fixture),
    ]

    gpu_generators: list[tuple[str, Callable[[Path], None]]] = [
        ("Shaded Technical Views (GPU)", generate_shaded_technical_views),
        ("GPU HLR Assembly", generate_gpu_hlr_assembly),
    ]

    for name, fn in cpu_generators:
        print(f"Generating {name} drawing...")
        fn(output_dir)

    run_gpu = is_gpu_enabled() if include_gpu is None else include_gpu
    if run_gpu:
        for name, fn in gpu_generators:
            print(f"Generating {name} drawing...")
            fn(output_dir)
    else:
        print("Skipping GPU-only examples (GPU disabled or optional [gpu] extra not installed).")

    if sync_docs:
        docs_assets.mkdir(parents=True, exist_ok=True)
        print("Copying SVG, PNG, and HTML outputs to docs/assets/examples/...")
        for pattern in ("*.svg", "*.png", "*.html"):
            for asset_file in output_dir.glob(pattern):
                shutil.copy2(asset_file, docs_assets / asset_file.name)

    print("All example outputs generated successfully!")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Optional custom output directory (skips syncing docs/assets/examples/).",
    )
    parser.add_argument(
        "--no-gpu",
        action="store_true",
        help="Skip GPU-only examples even when GPU support is available.",
    )
    parser.add_argument(
        "--check-deterministic-svgs",
        action="store_true",
        help="Verify committed deterministic golden SVGs match git HEAD via git diff --exit-code.",
    )
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    if args.check_deterministic_svgs:
        rel_paths = [str(p.relative_to(repo_root)) for p in deterministic_svg_paths(repo_root)]
        result = subprocess.run(
            ["git", "diff", "--exit-code", "--", *rel_paths],
            cwd=repo_root,
            check=False,
        )
        sys.exit(result.returncode)

    include_gpu = False if args.no_gpu else None
    if args.output_dir is not None:
        generate_all(args.output_dir, sync_docs=False, include_gpu=include_gpu)
    else:
        generate_all(repo_root / "examples" / "output", sync_docs=True, include_gpu=include_gpu)


if __name__ == "__main__":
    main()
