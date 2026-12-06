"""Single-source paper-space exclusion bounds for drawing sheet chrome.

Provides canonical bounding boxes in sheet millimetres for the ISO 7200 title
block, revision table, BOM table, and general notes block, matching the exact
geometry rendered by :mod:`build123d_techdraw.core.title_block` and
:meth:`build123d_techdraw.core.sheet.DrawingSheet.render_notes`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from build123d_techdraw.annotations.base import BBox2D
from build123d_techdraw.core.template import TemplateMode
from build123d_techdraw.core.title_block import (
    BOM_HEADER_HEIGHT_MM,
    BOM_ROW_HEIGHT_MM,
    BOM_TABLE_WIDTH_MM,
    REVISION_HEADER_HEIGHT_MM,
    REVISION_ROW_HEIGHT_MM,
    REVISION_TABLE_WIDTH_MM,
    TITLE_BLOCK_BASE_HEIGHT_MM,
    TITLE_BLOCK_EXTRA_COLS,
    TITLE_BLOCK_EXTRA_ROW_HEIGHT_MM,
    TITLE_BLOCK_WIDTH_MM,
)

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet

__all__ = [
    "bom_table_bbox",
    "chrome_bboxes",
    "has_revision_table",
    "has_title_block",
    "notes_bbox",
    "revision_table_bbox",
    "title_block_bbox",
]

NOTES_OFFSET_X_MM: float = 5.0
NOTES_OFFSET_BOTTOM_MM: float = 30.0
NOTES_FIRST_LINE_Y_MM: float = 4.5
NOTES_LINE_STEP_MM: float = 4.2


def has_title_block(sheet: DrawingSheet) -> bool:
    """Return True when a title block (built-in or template) is rendered on ``sheet``."""
    return sheet.show_title_block or (
        sheet.template is not None and sheet.template.mode is TemplateMode.SHEET
    )


def has_revision_table(sheet: DrawingSheet) -> bool:
    """Return True when the top-right revision table is rendered on ``sheet``."""
    if sheet.template is not None and sheet.template.mode is TemplateMode.SHEET:
        show_rev = sheet.template.show_revision_table
        return bool(sheet.revision_rows) and (
            (show_rev is True) or (show_rev is None and not sheet._revision_placeholder)
        )
    return bool(sheet.show_title_block and sheet.revision_rows)


def _default_title_block_bbox(sheet: DrawingSheet) -> BBox2D:
    """Return the built-in ISO 7200 title block bounds regardless of visibility flag."""
    extra = sheet.title_info.extra_fields
    if extra:
        cols = min(TITLE_BLOCK_EXTRA_COLS, len(extra))
        extra_rows = (len(extra) + cols - 1) // cols
    else:
        extra_rows = 0
    tb_h = TITLE_BLOCK_BASE_HEIGHT_MM + extra_rows * TITLE_BLOCK_EXTRA_ROW_HEIGHT_MM
    x1 = sheet.width_mm - sheet.right_margin
    y1 = sheet.height_mm - sheet.bottom_margin
    return (x1 - TITLE_BLOCK_WIDTH_MM, y1 - tb_h, x1, y1)


def title_block_bbox(sheet: DrawingSheet) -> BBox2D | None:
    """Return the active title block exclusion box ``(min_x, min_y, max_x, max_y)``, or ``None``."""
    if not has_title_block(sheet):
        return None
    if sheet.template is not None:
        return sheet.template.title_block_bbox(sheet)
    return _default_title_block_bbox(sheet)


def revision_table_bbox(sheet: DrawingSheet) -> BBox2D | None:
    """Return the top-right revision table bounding box when rendered, else ``None``."""
    if not has_revision_table(sheet):
        return None
    total_h = REVISION_HEADER_HEIGHT_MM + len(sheet.revision_rows) * REVISION_ROW_HEIGHT_MM
    x0 = sheet.width_mm - sheet.right_margin - REVISION_TABLE_WIDTH_MM
    y0 = sheet.top_margin
    return (x0, y0, x0 + REVISION_TABLE_WIDTH_MM, y0 + total_h)


def bom_table_bbox(sheet: DrawingSheet) -> BBox2D | None:
    """Return the BOM table bounding box matching ``DrawingSheet.to_svg``, else ``None``."""
    if not sheet.bom_items:
        return None
    bom_h = BOM_HEADER_HEIGHT_MM + len(sheet.bom_items) * BOM_ROW_HEIGHT_MM
    x0 = sheet.width_mm - sheet.right_margin - BOM_TABLE_WIDTH_MM
    if sheet.bom_position == "top_right":
        rev_bb = revision_table_bbox(sheet)
        rev_h = (rev_bb[3] - rev_bb[1]) if rev_bb is not None else 0.0
        top_y = sheet.top_margin + rev_h + 2.0
    elif sheet.template is not None:
        tb_y = sheet.template.title_block_bbox(sheet)[1]
        top_y = tb_y - bom_h - 1.0
    else:
        tb_y = _default_title_block_bbox(sheet)[1]
        top_y = tb_y - bom_h - 1.0
    return (x0, top_y, x0 + BOM_TABLE_WIDTH_MM, top_y + bom_h)


def notes_bbox(sheet: DrawingSheet) -> BBox2D | None:
    """Return the bottom-left general notes exclusion box when rendered, else ``None``."""
    if not (sheet.show_notes and sheet.notes):
        return None
    bx = sheet.left_margin + NOTES_OFFSET_X_MM
    by = sheet.height_mm - sheet.bottom_margin - NOTES_OFFSET_BOTTOM_MM
    max_chars = max(len(line) for line in sheet.notes)
    est_w = max(45.0, min(145.0, max_chars * 1.48 + 4.0))
    est_bottom = (
        by + NOTES_FIRST_LINE_Y_MM + max(0, len(sheet.notes) - 1) * NOTES_LINE_STEP_MM + 2.5
    )
    return (bx - 1.5, by - 3.5, bx + est_w, est_bottom)


def chrome_bboxes(sheet: DrawingSheet, *, include_notes: bool = True) -> list[BBox2D]:
    """Return all active sheet chrome exclusion boxes in paper-space mm."""
    boxes: list[BBox2D] = []
    candidates: tuple[BBox2D | None, ...] = (
        title_block_bbox(sheet),
        revision_table_bbox(sheet),
        bom_table_bbox(sheet),
        notes_bbox(sheet) if include_notes else None,
    )
    for box in candidates:
        if box is not None:
            boxes.append(box)
    return boxes
