"""Core technical drawing primitives, sheets, views, and title blocks."""

from build123d_techdraw.core.booklet import DrawingBooklet
from build123d_techdraw.core.chrome import (
    bom_table_bbox,
    chrome_bboxes,
    notes_bbox,
    revision_table_bbox,
    title_block_bbox,
)
from build123d_techdraw.core.directive import SheetDirective
from build123d_techdraw.core.mesh import (
    SampledEdge,
    SampledEdgeSet,
    TessellatedMesh,
    extract_leaf_shapes,
    extract_sharp_crease_edges,
    sample_shape_edges,
    tessellate_shape,
)
from build123d_techdraw.core.projection_pool import (
    ProjectionOptions,
    project_views_payloads,
    shutdown_projection_pool,
)
from build123d_techdraw.core.scale import (
    calculate_auto_scale,
    find_closest_iso_scale,
    format_iso_ratio,
    format_iso_scale,
)
from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.core.step_pmi import (
    PmiDatum,
    PmiDatumRef,
    PmiDimension,
    PmiDimensionKind,
    PmiGeometryRef,
    PmiGeomTolerance,
    PmiPlaneHint,
    StepPmiDocument,
    read_step_pmi,
)
from build123d_techdraw.core.template import SheetTemplate, TemplateMode
from build123d_techdraw.core.title_block import BOMItem, RevisionEntry, TitleBlockInfo
from build123d_techdraw.core.view import SheetView, ViewType

__all__ = [
    "BOMItem",
    "DrawingBooklet",
    "DrawingSheet",
    "PmiDatum",
    "PmiDatumRef",
    "PmiDimension",
    "PmiDimensionKind",
    "PmiGeomTolerance",
    "PmiGeometryRef",
    "PmiPlaneHint",
    "ProjectionOptions",
    "RevisionEntry",
    "SampledEdge",
    "SampledEdgeSet",
    "SheetDirective",
    "SheetSize",
    "SheetTemplate",
    "SheetView",
    "StepPmiDocument",
    "TemplateMode",
    "TessellatedMesh",
    "TitleBlockInfo",
    "ViewType",
    "bom_table_bbox",
    "calculate_auto_scale",
    "chrome_bboxes",
    "extract_leaf_shapes",
    "extract_sharp_crease_edges",
    "find_closest_iso_scale",
    "format_iso_ratio",
    "format_iso_scale",
    "notes_bbox",
    "project_views_payloads",
    "read_step_pmi",
    "revision_table_bbox",
    "sample_shape_edges",
    "shutdown_projection_pool",
    "tessellate_shape",
    "title_block_bbox",
]
