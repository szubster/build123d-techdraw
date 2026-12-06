"""2D sheet occupancy tracking and collision-free leader placement helpers."""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from typing import TYPE_CHECKING

from build123d_techdraw.annotations.base import Annotation, BBox2D
from build123d_techdraw.annotations.callouts import leader_bbox_2d
from build123d_techdraw.annotations.centerlines import BoltCircle, Centerline, CenterMark
from build123d_techdraw.core.chrome import (
    bom_table_bbox,
    notes_bbox,
    revision_table_bbox,
    title_block_bbox,
)

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet
    from build123d_techdraw.core.view import SheetView

__all__ = [
    "SheetOccupancy",
    "bbox_is_linter_clean",
    "bboxes_overlap",
    "find_collision_free_leader_offset",
    "is_linter_clean_leader",
    "leader_shelf_bbox",
    "peer_target_boxes",
    "radial_leader_directions",
]


def bboxes_overlap(
    b1: BBox2D,
    b2: BBox2D,
    pad: float = 1.0,
) -> bool:
    """Return True if two 2D bounding boxes overlap (with optional padding)."""
    return not (
        b1[2] + pad <= b2[0] or b1[0] - pad >= b2[2] or b1[3] + pad <= b2[1] or b1[1] - pad >= b2[3]
    )


class SheetOccupancy:
    """Tracks occupied 2D regions on a DrawingSheet using linter-compatible bounding boxes."""

    def __init__(self, sheet: DrawingSheet) -> None:
        self.sheet = sheet
        self.bounds: BBox2D = (
            sheet.left_margin,
            sheet.top_margin,
            sheet.width_mm - sheet.right_margin,
            sheet.height_mm - sheet.bottom_margin,
        )
        self.tb_bbox: BBox2D | None = title_block_bbox(sheet)
        self.view_bboxes: list[tuple[SheetView, BBox2D]] = []
        self.label_bboxes: list[BBox2D] = []
        self.movable_label_views: set[int] = set()

        self.ann_bboxes: list[BBox2D] = []
        for sheet_box in (
            bom_table_bbox(sheet),
            revision_table_bbox(sheet),
            notes_bbox(sheet),
        ):
            if sheet_box is not None:
                self.ann_bboxes.append(sheet_box)
        for ann in sheet.annotations:
            if isinstance(ann, (CenterMark, Centerline, BoltCircle)):
                continue
            bb = ann.bounding_box_2d()
            if bb is not None:
                self.ann_bboxes.append(bb)

        for v in sheet.views:
            self.view_bboxes.append((v, (v.min_x, v.min_y, v.max_x, v.max_y)))
            if v.view_label:
                has_below = any(
                    ov is not v
                    and ov.center_y > v.center_y + 5.0
                    and abs(ov.center_x - v.center_x) < 120.0
                    for ov in sheet.views
                )
                probe_below = (v.center_x - 24.0, v.max_y + 2.0, v.center_x + 24.0, v.max_y + 38.0)
                below_clear = (
                    not has_below
                    and v.max_y + 38.0 <= self.bounds[3]
                    and (
                        self.tb_bbox is None
                        or not bboxes_overlap(probe_below, self.tb_bbox, pad=1.0)
                    )
                    and not any(bboxes_overlap(probe_below, ab, pad=1.0) for ab in self.ann_bboxes)
                )
                if below_clear:
                    self.movable_label_views.add(id(v))
                else:
                    self.label_bboxes.append(
                        (v.center_x - 22.0, v.max_y + 1.5, v.center_x + 22.0, v.max_y + 11.5)
                    )

    def in_bounds(self, bbox: BBox2D) -> bool:
        """Return True if ``bbox`` lies strictly inside sheet drawable margins."""
        return (
            bbox[0] >= self.bounds[0]
            and bbox[1] >= self.bounds[1]
            and bbox[2] <= self.bounds[2]
            and bbox[3] <= self.bounds[3]
        )

    def collides(
        self,
        bbox: BBox2D,
        *,
        ignore_view: SheetView | None = None,
        check_own_view_geom: bool = False,
    ) -> bool:
        """Return True if ``bbox`` collides with margins, title block, views, labels, or annotations."""
        if not self.in_bounds(bbox):
            return True
        if self.tb_bbox is not None and bboxes_overlap(bbox, self.tb_bbox, pad=1.5):
            return True
        for v, v_bb in self.view_bboxes:
            if not check_own_view_geom and v is ignore_view:
                continue
            if bboxes_overlap(bbox, v_bb, pad=1.5):
                return True
        for l_bb in self.label_bboxes:
            if bboxes_overlap(bbox, l_bb, pad=1.0):
                return True
        return any(bboxes_overlap(bbox, a_bb, pad=1.0) for a_bb in self.ann_bboxes)

    def register(self, ann: Annotation) -> None:
        """Register a newly placed annotation's 2D bounding box."""
        bb = ann.bounding_box_2d()
        if bb is not None:
            self.ann_bboxes.append(bb)


def bbox_is_linter_clean(
    bbox: BBox2D,
    occupancy: SheetOccupancy,
    reserved_boxes: Sequence[BBox2D] = (),
) -> bool:
    """Return True if ``bbox`` stays in bounds and avoids title block and overlap lints."""
    if not occupancy.in_bounds(bbox):
        return False
    if occupancy.tb_bbox is not None and bboxes_overlap(bbox, occupancy.tb_bbox, pad=0.5):
        return False
    for other in itertools.chain(occupancy.ann_bboxes, reserved_boxes):
        ox = max(0.0, min(bbox[2], other[2]) - max(bbox[0], other[0]))
        oy = max(0.0, min(bbox[3], other[3]) - max(bbox[1], other[1]))
        if ox > 3.5 and oy > 2.5:
            return False
    return True


def peer_target_boxes(
    target_xy: tuple[float, float],
    peer_points: Sequence[tuple[float, float]],
) -> list[BBox2D]:
    """Build 8x8 mm protection boxes around peer leader targets so earlier leaders don't trap them."""
    return [
        (px - 4.0, py - 4.0, px + 4.0, py + 4.0)
        for px, py in peer_points
        if math.hypot(px - target_xy[0], py - target_xy[1]) > 0.5
    ]


def is_linter_clean_leader(
    target_xy: tuple[float, float],
    elbow_offset: tuple[float, float],
    shelf_length: float,
    occupancy: SheetOccupancy,
    reserved_target_boxes: Sequence[BBox2D] = (),
) -> bool:
    """Return True if a leader note with ``elbow_offset`` produces zero sheet lint warnings."""
    return bbox_is_linter_clean(
        leader_bbox_2d(target_xy, elbow_offset, shelf_length),
        occupancy,
        reserved_target_boxes,
    )


def leader_shelf_bbox(
    target_xy: tuple[float, float],
    elbow_offset: tuple[float, float],
    shelf_length: float,
    text_height_mm: float = 8.0,
) -> BBox2D:
    """Return the visual text-shelf bounding box for a leader note or hole callout."""
    ex = target_xy[0] + elbow_offset[0]
    ey = target_xy[1] + elbow_offset[1]
    sx = ex + (shelf_length if elbow_offset[0] >= 0.0 else -shelf_length)
    return (min(ex, sx), ey - text_height_mm + 1.5, max(ex, sx), ey + 2.0)


def radial_leader_directions(
    target_sheet: tuple[float, float],
    view: SheetView,
) -> list[tuple[float, float]]:
    """Return outward radial unit direction from ``view`` center followed by fallback diagonals."""
    vx = target_sheet[0] - view.center_x
    vy = target_sheet[1] - view.center_y
    v_len = math.hypot(vx, vy)
    ux, uy = (vx / v_len, vy / v_len) if v_len > 1e-3 else (0.707, -0.707)
    return [
        (ux, uy),
        (0.75, -0.65),
        (-0.75, -0.65),
        (0.75, 0.65),
        (-0.75, 0.65),
        (0.95, -0.35),
        (-0.95, -0.35),
        (0.95, 0.35),
        (-0.95, 0.35),
    ]


def find_collision_free_leader_offset(
    view: SheetView,
    target_sheet: tuple[float, float],
    occupancy: SheetOccupancy,
    shelf_length: float,
    *,
    strict_distances: Sequence[float] = (18.0, 26.0, 34.0),
    relaxed_distances: Sequence[float] = (18.0, 26.0, 34.0),
    require_linter_clean: bool = False,
    reserved_target_boxes: Sequence[BBox2D] = (),
    fallback: tuple[float, float] = (20.0, -15.0),
) -> tuple[float, float]:
    """Select the first collision-free outward leader elbow offset for ``target_sheet``."""
    base_dirs = radial_leader_directions(target_sheet, view)
    for check_own_geom, distances in (
        (True, strict_distances),
        (False, relaxed_distances),
    ):
        for dist in distances:
            for dx_u, dy_u in base_dirs:
                off = (dx_u * dist, dy_u * dist)
                cand_bbox = leader_bbox_2d(target_sheet, off, shelf_length)
                if occupancy.collides(
                    cand_bbox, ignore_view=view, check_own_view_geom=check_own_geom
                ):
                    continue
                if require_linter_clean and not bbox_is_linter_clean(
                    cand_bbox, occupancy, reserved_target_boxes
                ):
                    continue
                return off
    return fallback
