# API Reference Overview

Welcome to the `build123d-techdraw` API Reference.

- [Core Modules](core.md): `DrawingSheet`, `SheetSize`, `SheetView`, `DrawingBooklet`, `TitleBlockInfo`, `SheetTemplate`, `TemplateMode`, `BOMItem`, `RevisionEntry`, `PartInfo`, `TessellatedMesh`, `tessellate_shape`, `extract_sharp_crease_edges`, `sample_shape_edges`, `ProjectionOptions`, `project_views_payloads`, `shutdown_projection_pool`.
- [Annotations](annotations.md): `LinearDimension`, `RadialDimension`, `DiameterDimension`, `FeatureControlFrame`, `DatumFeatureSymbol`, `SurfaceFinishSymbol`, `Centerline`, `CenterMark`, `BoltCircle`, `LeaderNote`, `BOMBalloon`, `SectionCuttingLine`.
- [Layout](layout.md): `add_standard_multiview`, `MultiviewOptions`, `ShadingOptions`, `MultiviewLayout`, `generate_assembly_bom`, `add_assembly_bom_and_balloons`, `auto_dimension_sheet`, `auto_dimension_view`, `place_balloons_sdf`, `place_leaders_sdf`.
- [Recognizers](recognizers.md): `recognize_features`, `recognize_holes`, `recognize_bolt_circles`, `recognize_pockets`, `recognize_slots`, `recognize_keyways`, `recognize_bosses`, `recognize_ribs`, `recognize_steps`.
- [Renderers](renderers.md): `SVGRenderer`, `PDFRenderer`, `DXFRenderer`, `HTMLRenderer`, `render_interactive_html`, `render_viewer_component`, `export_interactive_html`, `Theme`, `ThemeColors`.
- [GPU Acceleration](gpu.md): `is_gpu_available`, `is_gpu_enabled`, `gpu_info`, `ViewStyle`, `render_shaded_view`, `project_shape_gpu_hlr`, `compute_sheet_sdf`, `SheetDistanceField`.
- [Visual Regression Testing](testing.md): `assert_svg_matches`, `assert_pdf_matches`, `assert_images_match`, `compare_svgs`, `compare_pdfs`, `compare_images`, `inspect_pdf`, `rasterize_svg`, `rasterize_pdf`.
