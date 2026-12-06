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
from build123d_techdraw.core.scale import (
    calculate_auto_scale,
    find_closest_iso_scale,
    format_iso_ratio,
    format_iso_scale,
)
from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.core.template import SheetTemplate, TemplateMode
from build123d_techdraw.core.title_block import BOMItem, RevisionEntry, TitleBlockInfo
from build123d_techdraw.core.view import SheetView, ViewType

__all__ = [
    "BOMItem",
    "DrawingBooklet",
    "DrawingSheet",
    "RevisionEntry",
    "SheetDirective",
    "SheetSize",
    "SheetTemplate",
    "SheetView",
    "TemplateMode",
    "TitleBlockInfo",
    "ViewType",
    "bom_table_bbox",
    "calculate_auto_scale",
    "chrome_bboxes",
    "find_closest_iso_scale",
    "format_iso_ratio",
    "format_iso_scale",
    "notes_bbox",
    "revision_table_bbox",
    "title_block_bbox",
]
