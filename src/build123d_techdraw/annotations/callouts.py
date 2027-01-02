"""Callouts, leader notes, hole/thread callouts, BOM balloons, and section cutting lines."""

from __future__ import annotations

import html
import math
import weakref
from collections.abc import Sequence
from enum import Enum
from typing import TYPE_CHECKING, Any

import build123d as bd
from build123d.topology import Shape

from build123d_techdraw.annotations.anchors import Anchor
from build123d_techdraw.annotations.base import Annotation, BBox2D
from build123d_techdraw.annotations.centerlines import BoltCircle, Centerline, CenterMark
from build123d_techdraw.annotations.dimensions import format_dimension_value, render_arrowhead
from build123d_techdraw.annotations.resolver import (
    circle_from_resolved_anchor,
    ensure_anchor,
    is_topological_entity,
    resolve_circle_or_cylinder_to_sheet,
    resolve_point_to_sheet,
    stale_point_to_sheet,
)
from build123d_techdraw.annotations.threads import (
    ThreadSpec,
    coerce_thread_designation,
    get_clearance_hole,
    get_thread_spec,
)
from build123d_techdraw.annotations.undercuts import DIN509Spec, get_din509_spec
from build123d_techdraw.context import CURRENT_SHEET, CURRENT_VIEW

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet
    from build123d_techdraw.core.view import SheetView


def leader_bbox_2d(
    target: tuple[float, float], elbow_offset: tuple[float, float], shelf_length: float
) -> BBox2D:
    """Paper-space bounds of a leader from ``target`` via the elbow to the end of the shelf."""
    tx, ty = target
    ex = tx + elbow_offset[0]
    ey = ty + elbow_offset[1]
    sx = ex + (shelf_length if elbow_offset[0] >= 0 else -shelf_length)
    return (min(tx, ex, sx), min(ty, ey) - 4.0, max(tx, ex, sx), max(ty, ey) + 4.0)


Segment2D = tuple[float, float, float, float]
"""Paper-space line segment ``(x1, y1, x2, y2)`` in mm."""

# Approximate advance width of one character as a fraction of the font size (ISO 3098 type B
# lettering, monospace rendering), used to estimate leader text extents.
_CHAR_WIDTH_FACTOR = 0.62
# Clearance kept between a leader's text/landing shelf and the view's projected edges (mm).
_TEXT_CLEARANCE_MM = 0.8
# Paper length of one chord when sampling curved edges for collision tests (mm).
_SAMPLE_CHORD_MM = 1.5
# Minimum overlap (width, height) the sheet linter reports as OVERLAP_ANNOTATION (mm).
_OVERLAP_MIN_W_MM = 4.0
_OVERLAP_MIN_H_MM = 3.0
# When the requested landing collides with geometry, the elbow is pushed outward in steps of
# _ELBOW_STEP_MM, up to _ELBOW_MAX_EXTENSION_MM beyond the requested elbow distance.
_ELBOW_STEP_MM = 2.5
_ELBOW_MAX_EXTENSION_MM = 100.0

_VIEW_SEGMENT_CACHE: weakref.WeakKeyDictionary[
    SheetView, tuple[tuple[float, ...], list[Segment2D]]
] = weakref.WeakKeyDictionary()


def _segment_cache_key(view: SheetView) -> tuple[float, ...]:
    return (
        float(id(view.shape)),
        view.center_x,
        view.center_y,
        view.scale,
        view.orig_cx,
        view.orig_cy,
        view.width,
        view.height,
        float(len(view.breaks)),
    )


def view_geometry_segments(view: SheetView) -> list[Segment2D]:
    """Paper-space segments approximating every projected model edge drawn in ``view``.

    Edges are sampled from the view's 3D shape and projected with ``SheetView.to_sheet_3d``.
    For detail views the segments are clipped to the detail boundary (circle or square) and the
    boundary itself is added, since it is drawn as a continuous wide line. Rotated views and
    views without a build123d shape return no segments (no geometry is known to avoid).
    """
    shape = view.shape
    if not isinstance(shape, Shape) or view.rotation_angle_deg != 0.0:
        return []
    key = _segment_cache_key(view)
    cached = _VIEW_SEGMENT_CACHE.get(view)
    if cached is not None and cached[0] == key:
        return cached[1]

    cx, cy = view.center_x, view.center_y
    clip_r = view.width / 2.0
    detail = view.detail_shape

    def inside_clip(x: float, y: float) -> bool:
        if detail is None:
            return True
        if detail == "rect":
            return abs(x - cx) <= clip_r and abs(y - cy) <= clip_r
        return math.hypot(x - cx, y - cy) <= clip_r

    segments: list[Segment2D] = []
    for edge in shape.edges():
        n = max(1, min(256, math.ceil(edge.length * view.scale / _SAMPLE_CHORD_MM)))
        if edge.geom_type == bd.GeomType.LINE and detail is None:
            n = 1
        pts = [view.to_sheet_3d(*edge.position_at(i / n)) for i in range(n + 1)]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:], strict=False):
            if math.hypot(x2 - x1, y2 - y1) < 1e-6:
                continue
            if inside_clip(x1, y1) and inside_clip(x2, y2):
                segments.append((x1, y1, x2, y2))

    if detail == "rect":
        x0, y0, x1, y1 = cx - clip_r, cy - clip_r, cx + clip_r, cy + clip_r
        segments += [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]
    elif detail is not None:
        steps = 72
        ring = [
            (
                cx + clip_r * math.cos(2.0 * math.pi * i / steps),
                cy + clip_r * math.sin(2.0 * math.pi * i / steps),
            )
            for i in range(steps + 1)
        ]
        segments += [(a[0], a[1], b[0], b[1]) for a, b in zip(ring, ring[1:], strict=False)]

    _VIEW_SEGMENT_CACHE[view] = (key, segments)
    return segments


def segment_intersects_rect(seg: Segment2D, rect: BBox2D) -> bool:
    """True if segment ``seg`` touches the axis-aligned rectangle ``rect`` (Liang-Barsky clip)."""
    x1, y1, x2, y2 = seg
    rx0, ry0, rx1, ry1 = rect
    dx, dy = x2 - x1, y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x1 - rx0), (dx, rx1 - x1), (-dy, y1 - ry0), (dy, ry1 - y1)):
        if p == 0.0:
            if q < 0.0:
                return False
            continue
        r = q / p
        if p < 0.0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    return True


def leader_text_rect(
    target: tuple[float, float],
    elbow_offset: tuple[float, float],
    lines: Sequence[str],
    font_size: float,
    shelf_length: float,
    going_left: bool,
) -> BBox2D:
    """Paper-space box enclosing a leader's landing shelf and text block, as drawn by ``to_svg``.

    Includes a ``_TEXT_CLEARANCE_MM`` margin on every side.
    """
    ex = target[0] + elbow_offset[0]
    ey = target[1] + elbow_offset[1]
    text_w = max((len(line) for line in lines), default=0) * font_size * _CHAR_WIDTH_FACTOR
    run = max(shelf_length, text_w + 2.0)
    x0, x1 = (ex - run, ex) if going_left else (ex, ex + run)
    top = ey - 1.2 - (max(len(lines), 1) - 1) * 3.4 - 0.8 * font_size
    bottom = ey + 0.1
    pad = _TEXT_CLEARANCE_MM
    return (x0 - pad, top - pad, x1 + pad, bottom + pad)


def _rect_inside_sheet(rect: BBox2D, sheet: DrawingSheet | None) -> bool:
    if sheet is None:
        return True
    return (
        rect[0] >= sheet.left_margin
        and rect[1] >= sheet.top_margin
        and rect[2] <= sheet.width_mm - sheet.right_margin
        and rect[3] <= sheet.height_mm - sheet.bottom_margin
    )


def _significant_overlap(a: BBox2D, b: BBox2D) -> bool:
    """Overlap large enough for the sheet linter's ``OVERLAP_ANNOTATION`` check."""
    ox = min(a[2], b[2]) - max(a[0], b[0])
    oy = min(a[3], b[3]) - max(a[1], b[1])
    return ox > _OVERLAP_MIN_W_MM and oy > _OVERLAP_MIN_H_MM


def _rects_overlap(a: BBox2D, b: BBox2D) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def clear_elbow_offset(
    view: SheetView,
    target: tuple[float, float],
    requested: tuple[float, float],
    lines: Sequence[str],
    font_size: float,
    shelf_length: float,
    align_right: bool | None,
    obstacles: Sequence[BBox2D] = (),
) -> tuple[float, float]:
    """Return an elbow offset whose landing shelf and text do not cross ``view``'s edges.

    The requested offset is kept when it is already clear of the view's projected edges (an
    explicit clear interior region is honoured). Otherwise the elbow is pushed outward along the
    requested direction and along its mirror images, and the shortest candidate of the best
    tier wins:

    1. text block outside the view's extents and leader clear of ``obstacles``
       (other annotations' boxes);
    2. text block clear of the view's edges and leader clear of ``obstacles``;
    3. text block outside the view's extents;
    4. text block clear of the view's edges.

    Every candidate stays inside the drawing frame; only the leader line itself may cross the
    view outline. If nothing qualifies, the requested offset is returned unchanged.
    """
    dx, dy = requested
    length = math.hypot(dx, dy)
    if length == 0.0:
        return requested
    segments = view_geometry_segments(view)
    if not segments:
        return requested
    sheet = view.sheet or CURRENT_SHEET.get()
    view_box = (view.min_x, view.min_y, view.max_x, view.max_y)

    def text_rect(offset: tuple[float, float]) -> BBox2D:
        going_left = (offset[0] < 0) if align_right is None else align_right
        return leader_text_rect(target, offset, lines, font_size, shelf_length, going_left)

    def clear_of_geometry(offset: tuple[float, float]) -> bool:
        rect = text_rect(offset)
        if not _rect_inside_sheet(rect, sheet):
            return False
        return not any(segment_intersects_rect(seg, rect) for seg in segments)

    if clear_of_geometry(requested):
        return requested

    steps = int(_ELBOW_MAX_EXTENSION_MM / _ELBOW_STEP_MM)
    candidates = [
        (dx * sx * k, dy * sy * k)
        for sx, sy in ((1.0, 1.0), (-1.0, 1.0), (1.0, -1.0), (-1.0, -1.0))
        for k in (1.0 + i * _ELBOW_STEP_MM / length for i in range(steps + 1))
    ]
    # Shortest leader first; ties keep the requested direction ahead of its mirror images.
    clear = sorted((c for c in candidates if clear_of_geometry(c)), key=lambda c: math.hypot(*c))
    if not clear:
        return requested

    def outside_view(offset: tuple[float, float]) -> bool:
        return not _rects_overlap(text_rect(offset), view_box)

    def free_of_obstacles(offset: tuple[float, float]) -> bool:
        box = leader_bbox_2d(target, offset, shelf_length)
        return not any(_significant_overlap(box, other) for other in obstacles)

    for tier in (
        lambda c: outside_view(c) and free_of_obstacles(c),
        free_of_obstacles,
        outside_view,
    ):
        for candidate in clear:
            if tier(candidate):
                return candidate
    return clear[0]


class LeaderNote(Annotation):
    """Multi-line leader note with pointer dot/arrow, elbow, and horizontal shelf."""

    def __init__(
        self,
        target_or_text: Any = None,
        lines_or_target: Any = None,
        elbow_offset: tuple[float, float] = (15.0, -12.0),
        shelf_length: float = 20.0,
        align_right: bool | None = None,
        terminator: str = "dot",
        font_size: float = 2.8,
        target: Any = None,
        lines: list[str] | str | None = None,
        text: str | list[str] | None = None,
        leader_offset: tuple[float, float] | None = None,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
    ):
        if target is None and anchor is not None:
            target = anchor

        self.shelf_length = shelf_length
        self.align_right = align_right
        self.terminator = terminator
        self.font_size = font_size
        self.requested_elbow_offset: tuple[float, float] = leader_offset or elbow_offset
        self.elbow_offset = self.requested_elbow_offset
        self.view = view
        self.raw_target: Any = None
        self.target: tuple[float, float] = (0.0, 0.0)
        self.resolved = False
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None

        # Parse text / lines
        raw_text = text or lines
        if raw_text is None:
            if isinstance(target_or_text, (str, list)):
                raw_text = target_or_text
                self.raw_target = target or lines_or_target
            elif isinstance(lines_or_target, (str, list)):
                raw_text = lines_or_target
                self.raw_target = target or target_or_text
        else:
            self.raw_target = target or target_or_text

        if isinstance(raw_text, str):
            self.lines = [raw_text]
        elif isinstance(raw_text, list):
            self.lines = list(raw_text)
        else:
            self.lines = ["NOTE"]

        if (
            self.raw_target is not None
            and not is_topological_entity(self.raw_target)
            and isinstance(self.raw_target, (tuple, list))
            and len(self.raw_target) == 2
        ):
            self.target = (float(self.raw_target[0]), float(self.raw_target[1]))
            self.resolved = True
            self._explicit_coords = True

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)
        else:
            target_sheet = CURRENT_SHEET.get()
            if target_sheet is not None and self not in target_sheet.annotations:
                target_sheet.annotations.append(self)

    @property
    def text(self) -> str:
        return " ".join(self.lines)

    def _rebind_to_view(self, view: SheetView) -> None:
        if not self._explicit_coords:
            self.resolved = False
            self._attach_to_view(view)

    def _attach_to_view(
        self, view: SheetView, *, resolved_target: tuple[float, float] | None = None
    ) -> None:
        """Attach to ``view``, resolving ``raw_target`` to sheet coordinates.

        Subclasses that already resolved ``raw_target`` (an Anchor) on this view may pass
        the resulting sheet point as ``resolved_target`` to skip a second resolution.
        """
        self.view = view
        if not self.resolved and self.raw_target is not None:
            if not isinstance(self.raw_target, (tuple, list)):
                self.raw_target = ensure_anchor(self.raw_target, view.shape) or self.raw_target
            self.target = (
                resolved_target
                if resolved_target is not None
                else resolve_point_to_sheet(self.raw_target, view)
            )
            if isinstance(self.raw_target, Anchor) and self.raw_target.is_stale:
                self.anchor_stale = True
                self.stale_reason = self.raw_target.stale_reason
                self.target = stale_point_to_sheet(self.raw_target, view) or self.target
            else:
                self.anchor_stale = False
                self.stale_reason = None
            self.resolved = True
        elif not self.resolved and self.raw_target is None:
            self.target = (view.center_x, view.center_y)
            self.resolved = True

        # Keep the landing shelf and text clear of the view's projected edges.
        self.elbow_offset = clear_elbow_offset(
            view,
            self.target,
            self.requested_elbow_offset,
            self.lines,
            self.font_size,
            self.shelf_length,
            self.align_right,
            obstacles=self._other_annotation_boxes(view),
        )
        self._register(view)

    def _other_annotation_boxes(self, view: SheetView) -> list[BBox2D]:
        """Boxes of the other annotations already placed on ``view``'s sheet (or the view)."""
        sheet = view.sheet or CURRENT_SHEET.get()
        pool = sheet.annotations if sheet is not None else view.annotations
        boxes: list[BBox2D] = []
        for ann in pool:
            if ann is self or isinstance(ann, (CenterMark, Centerline, BoltCircle)):
                continue
            box = ann.bounding_box_2d()
            if box is not None:
                boxes.append(box)
        return boxes

    def bounding_box_2d(self) -> BBox2D:
        return leader_bbox_2d(self.target, self.elbow_offset, self.shelf_length)

    def to_svg(self) -> str:
        tx, ty = self.target
        ex = tx + self.elbow_offset[0]
        ey = ty + self.elbow_offset[1]

        going_left = (self.elbow_offset[0] < 0) if self.align_right is None else self.align_right
        sx = ex + (-self.shelf_length if going_left else self.shelf_length)

        elements: list[str] = []

        # Terminator at target
        if self.terminator == "arrow":
            dir_x = tx - ex
            dir_y = ty - ey
            elements.append(render_arrowhead(tx, ty, dir_x, dir_y, length=2.2, half_width=0.6))
        else:
            elements.append(
                f'<circle cx="{tx:.2f}" cy="{ty:.2f}" r="0.6" class="leader-dot" fill="currentColor"/>'
            )

        # Leader polyline
        elements.append(
            f'<polyline points="{tx:.2f},{ty:.2f} {ex:.2f},{ey:.2f} {sx:.2f},{ey:.2f}" class="dim-line" stroke-width="0.3" fill="none"/>'
        )

        # Text lines
        text_x = ex - 2.0 if going_left else ex + 2.0
        text_anchor = "end" if going_left else "start"

        for i, line in enumerate(self.lines):
            ly = ey - 1.2 - ((len(self.lines) - 1 - i) * 3.4)
            elements.append(
                f'<text x="{text_x:.2f}" y="{ly:.2f}" class="leader-text" text-anchor="{text_anchor}" font-size="{self.font_size:.2f}">{html.escape(line)}</text>'
            )

        return f'<g class="leader-note">{"".join(elements)}</g>'


class HoleCallout(LeaderNote):
    """Standard ISO / ASME hole and countersink/counterbore callout helper."""

    def __init__(
        self,
        target_or_center: Any = None,
        diameter: float | None = None,
        depth: float | str | None = None,
        countersink_dia: float | None = None,
        countersink_angle: float = 90.0,
        counterbore_dia: float | None = None,
        counterbore_depth: float | None = None,
        quantity: int | None = None,
        tolerance: str | None = None,
        clearance_for: Any | None = None,
        fit: str = "medium",
        center: Any = None,
        target: Any = None,
        elbow_offset: tuple[float, float] = (15.0, -12.0),
        leader_offset: tuple[float, float] | None = None,
        shelf_length: float = 20.0,
        align_right: bool | None = None,
        terminator: str = "arrow",
        font_size: float = 2.8,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
    ):
        self.clearance_for = clearance_for
        self.fit = fit
        if diameter is None and clearance_for is not None:
            diameter = get_clearance_hole(clearance_for, fit=fit)
        self._explicit_diameter = diameter is not None
        self.diameter = diameter
        self.depth = depth
        self.countersink_dia = countersink_dia
        self.countersink_angle = countersink_angle
        self.counterbore_dia = counterbore_dia
        self.counterbore_depth = counterbore_depth
        self.quantity = quantity
        self.tolerance = str(tolerance) if tolerance is not None else None

        effective_target = (
            center
            if center is not None
            else (
                target
                if target is not None
                else (anchor if anchor is not None else target_or_center)
            )
        )
        callout_text = self._format_callout(self.diameter)

        super().__init__(
            target=effective_target,
            lines=[callout_text],
            elbow_offset=elbow_offset,
            leader_offset=leader_offset,
            shelf_length=shelf_length,
            align_right=align_right,
            terminator=terminator,
            font_size=font_size,
            view=view,
        )

    def _format_callout(self, dia: float | None) -> str:
        qty_prefix = f"{self.quantity}x " if (self.quantity and self.quantity > 1) else ""
        dia_str = f"⌀{format_dimension_value(float(dia))}" if dia is not None else "⌀"
        tol_str = f" {self.tolerance}" if self.tolerance else ""

        if self.depth is None or (isinstance(self.depth, str) and self.depth.upper() == "THRU"):
            depth_str = " THRU"
        elif isinstance(self.depth, (int, float)):
            depth_str = f" ↧{format_dimension_value(float(self.depth))}"
        elif isinstance(self.depth, str) and self.depth.strip():
            depth_str = f" {self.depth.strip()}"
        else:
            depth_str = ""

        csink_str = ""
        if self.countersink_dia is not None:
            csink_str = (
                f" ⌵ ⌀{format_dimension_value(float(self.countersink_dia))}"
                f" × {format_dimension_value(float(self.countersink_angle))}°"
            )

        cbore_str = ""
        if self.counterbore_dia is not None:
            cbore_str = f" ⌴ ⌀{format_dimension_value(float(self.counterbore_dia))}"
            if self.counterbore_depth is not None:
                cbore_str += f" ↧{format_dimension_value(float(self.counterbore_depth))}"

        return f"{qty_prefix}{dia_str}{tol_str}{depth_str}{csink_str}{cbore_str}"

    def _attach_to_view(
        self, view: SheetView, *, resolved_target: tuple[float, float] | None = None
    ) -> None:
        if self.raw_target is not None and not isinstance(self.raw_target, (tuple, list)):
            self.raw_target = ensure_anchor(self.raw_target, view.shape) or self.raw_target
        if not self._explicit_diameter and self.raw_target is not None:
            try:
                if (
                    isinstance(self.raw_target, Anchor)
                    and not self.resolved
                    and resolved_target is None
                ):
                    # Resolve once; reuse the point for the leader instead of re-resolving.
                    ent, pt_3d = self.raw_target.resolve(view.shape)
                    resolved_target = view.to_sheet_3d(*pt_3d)
                    _, _, model_r = circle_from_resolved_anchor(self.raw_target, ent, view)
                else:
                    _, _, model_r = resolve_circle_or_cylinder_to_sheet(self.raw_target, view)
                if not (isinstance(self.raw_target, Anchor) and self.raw_target.is_stale):
                    self.diameter = 2.0 * model_r
                    self.lines = [self._format_callout(self.diameter)]
            except TypeError:
                pass
        super()._attach_to_view(view, resolved_target=resolved_target)


class ThreadCallout(LeaderNote):
    """Standard ISO / ASME tapped thread callout helper."""

    def __init__(
        self,
        target_or_center: Any = None,
        thread: str | Any = "M5x0.8",
        depth: float | str | None = "THRU",
        class_fit: str | None = None,
        quantity: int | None = None,
        countersink_dia: float | None = None,
        countersink_angle: float = 90.0,
        show_tap_drill: bool = False,
        center: Any = None,
        target: Any = None,
        elbow_offset: tuple[float, float] = (15.0, -12.0),
        leader_offset: tuple[float, float] | None = None,
        shelf_length: float = 20.0,
        align_right: bool | None = None,
        terminator: str = "arrow",
        font_size: float = 2.8,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
    ):
        self.raw_thread = thread
        self.show_tap_drill = show_tap_drill
        self.thread_spec: ThreadSpec | None = None
        self.pitch: float | None = None
        self.tap_drill: float | None = None
        self.major_diameter: float | None = None
        thread_str = coerce_thread_designation(thread)
        try:
            spec = get_thread_spec(thread_str)
        except ValueError:
            self.thread = thread_str
        else:
            self.thread_spec = spec
            self.thread = spec.designation
            self.pitch = spec.pitch
            self.tap_drill = spec.tap_drill
            self.major_diameter = spec.major_diameter

        self.depth = depth
        self.class_fit = class_fit
        self.quantity = quantity
        self.countersink_dia = countersink_dia
        self.countersink_angle = countersink_angle

        effective_target = (
            center
            if center is not None
            else (
                target
                if target is not None
                else (anchor if anchor is not None else target_or_center)
            )
        )
        callout_text = self._format_callout()

        super().__init__(
            target=effective_target,
            lines=[callout_text],
            elbow_offset=elbow_offset,
            leader_offset=leader_offset,
            shelf_length=shelf_length,
            align_right=align_right,
            terminator=terminator,
            font_size=font_size,
            view=view,
        )

    def _format_callout(self) -> str:
        qty_prefix = f"{self.quantity}x " if (self.quantity and self.quantity > 1) else ""
        fit_str = f" - {self.class_fit}" if self.class_fit else ""

        if self.depth is None or (isinstance(self.depth, str) and self.depth.upper() == "THRU"):
            depth_str = " THRU"
        elif isinstance(self.depth, (int, float)):
            depth_str = f" ↧{format_dimension_value(float(self.depth))}"
        elif isinstance(self.depth, str) and self.depth.strip():
            depth_str = f" {self.depth.strip()}"
        else:
            depth_str = ""

        csink_str = ""
        if self.countersink_dia is not None:
            csink_str = (
                f" ⌵ ⌀{format_dimension_value(float(self.countersink_dia))}"
                f" × {format_dimension_value(float(self.countersink_angle))}°"
            )

        tap_str = ""
        if self.show_tap_drill and self.tap_drill is not None:
            tap_str = f" (⌀{format_dimension_value(self.tap_drill)} TAP)"

        return f"{qty_prefix}{self.thread}{fit_str}{depth_str}{csink_str}{tap_str}"


class BOMBalloon(Annotation):
    """ISO BOM balloon callout circle connected to component via leader."""

    def __init__(
        self,
        item_no: int | None = None,
        target: Any = None,
        balloon_center: tuple[float, float] | None = None,
        radius: float = 4.5,
        terminator: str = "dot",
        leader_offset: tuple[float, float] = (15.0, -15.0),
        view: SheetView | None = None,
        *,
        item: int | None = None,
        elbow_offset: tuple[float, float] | None = None,
        balloon_no: int | None = None,
        position: tuple[float, float] | None = None,
        anchor: Any = None,
    ):
        if target is None and anchor is not None:
            target = anchor
        resolved_no = (
            item
            if item is not None
            else (item_no if item_no is not None else (balloon_no if balloon_no is not None else 1))
        )
        self.item_no = int(resolved_no)
        self.radius = radius
        self.terminator = terminator
        self.leader_offset = elbow_offset if elbow_offset is not None else leader_offset
        self.view = view

        self.raw_target = target
        self.raw_position = position
        self.target: tuple[float, float] = (0.0, 0.0)
        self.resolved = False
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None

        if balloon_center is not None:
            self.balloon_center = (float(balloon_center[0]), float(balloon_center[1]))
            self.center_explicit = True
        elif target is not None and position is not None:
            self.balloon_center = (float(position[0]), float(position[1]))
            self.center_explicit = True
        else:
            self.balloon_center = (0.0, 0.0)
            self.center_explicit = False

        if position is not None and target is None:
            self.target = (float(position[0]), float(position[1]))
            if not self.center_explicit:
                self.balloon_center = (
                    self.target[0] + self.leader_offset[0],
                    self.target[1] + self.leader_offset[1],
                )
            self.resolved = True
            self._explicit_coords = True

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)
        else:
            if (
                target is not None
                and not is_topological_entity(target)
                and isinstance(target, (tuple, list))
                and len(target) == 2
            ):
                self.target = (float(target[0]), float(target[1]))
                if not self.center_explicit:
                    self.balloon_center = (
                        self.target[0] + self.leader_offset[0],
                        self.target[1] + self.leader_offset[1],
                    )
                self.resolved = True
                self._explicit_coords = True
            target_sheet = CURRENT_SHEET.get()
            if target_sheet is not None and self not in target_sheet.annotations:
                target_sheet.annotations.append(self)

    @property
    def balloon_no(self) -> int:
        return self.item_no

    @balloon_no.setter
    def balloon_no(self, val: int) -> None:
        self.item_no = int(val)

    @property
    def position(self) -> tuple[float, float]:
        return self.target

    def _rebind_to_view(self, view: SheetView) -> None:
        if not self._explicit_coords:
            self.resolved = False
            self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if not self.resolved and self.raw_target is not None:
            if isinstance(self.raw_target, (tuple, list)):
                if len(self.raw_target) == 2:
                    self.target = view.to_sheet_coords(
                        float(self.raw_target[0]), float(self.raw_target[1])
                    )
                elif len(self.raw_target) == 3:
                    self.target = view.to_sheet_3d(
                        float(self.raw_target[0]),
                        float(self.raw_target[1]),
                        float(self.raw_target[2]),
                    )
                else:
                    self.target = (float(self.raw_target[0]), float(self.raw_target[1]))
            else:
                self.raw_target = ensure_anchor(self.raw_target, view.shape) or self.raw_target
                self.target = resolve_point_to_sheet(self.raw_target, view)
                if isinstance(self.raw_target, Anchor) and self.raw_target.is_stale:
                    self.anchor_stale = True
                    self.stale_reason = self.raw_target.stale_reason
                    self.target = stale_point_to_sheet(self.raw_target, view) or self.target
                else:
                    self.anchor_stale = False
                    self.stale_reason = None

            if not self.center_explicit:
                self.balloon_center = (
                    self.target[0] + self.leader_offset[0],
                    self.target[1] + self.leader_offset[1],
                )
            self.resolved = True
        elif not self.resolved and self.raw_target is None:
            self.target = (view.center_x, view.center_y)
            if not self.center_explicit:
                self.balloon_center = (
                    self.target[0] + self.leader_offset[0],
                    self.target[1] + self.leader_offset[1],
                )
            self.resolved = True

        self._register(view)

    def bounding_box_2d(self) -> BBox2D:
        bx, by = self.balloon_center
        r = self.radius
        return (bx - r, by - r, bx + r, by + r)

    def to_svg(self) -> str:
        tx, ty = self.target
        bx, by = self.balloon_center
        r = self.radius

        # Calculate intersection with balloon perimeter
        dx = bx - tx
        dy = by - ty
        dist = math.hypot(dx, dy)
        if dist > r:
            end_x = bx - (dx / dist) * r
            end_y = by - (dy / dist) * r
        else:
            end_x, end_y = bx, by

        if self.terminator == "arrow" and dist > 0.0:
            term_elem = render_arrowhead(tx, ty, -dx, -dy, length=2.5, half_width=0.7)
        else:
            term_elem = f'<circle cx="{tx:.2f}" cy="{ty:.2f}" r="0.8" class="balloon-dot"/>'

        return f"""
        <g class="bom-balloon">
            {term_elem}
            <line x1="{tx:.2f}" y1="{ty:.2f}" x2="{end_x:.2f}" y2="{end_y:.2f}" class="balloon-leader" stroke-width="0.3"/>
            <circle cx="{bx:.2f}" cy="{by:.2f}" r="{r:.2f}" class="balloon-circle" stroke-width="0.4"/>
            <text x="{bx:.2f}" y="{by + 1.2:.2f}" class="balloon-text" text-anchor="middle" font-size="3.6" font-weight="bold">{html.escape(str(self.item_no))}</text>
        </g>
        """


class SectionCuttingLine(Annotation):
    """ISO 128-3 cutting plane line with thick ends, corner bends, and viewing arrows."""

    def __init__(
        self,
        points: Sequence[Any],
        label: str = "A",
        arrow_dir: str | tuple[float, float] = "up",
        thick_length: float = 8.0,
        arrow_length: float = 6.0,
        view: SheetView | None = None,
    ):
        if len(points) < 2:
            raise ValueError("SectionCuttingLine requires at least 2 points.")

        self.label = label
        self.arrow_dir = arrow_dir
        self.thick_length = thick_length
        self.arrow_length = arrow_length
        self.view = view
        self.raw_points: list[Any] = list(points)
        self.points: list[tuple[float, float]] = []
        self.anchor_stale = False
        self.stale_reason: str | None = None

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)
        else:
            resolved_points: list[tuple[float, float]] = []
            for pt in points:
                if isinstance(pt, (tuple, list)) and len(pt) >= 2:
                    resolved_points.append((float(pt[0]), float(pt[1])))
                else:
                    raise TypeError(
                        "SectionCuttingLine requires 2D (x, y) tuples when no view is attached."
                    )
            self.points = resolved_points
            target_sheet = CURRENT_SHEET.get()
            if target_sheet is not None and self not in target_sheet.annotations:
                target_sheet.annotations.append(self)

    def _rebind_to_view(self, view: SheetView) -> None:
        self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        resolved_points: list[tuple[float, float]] = []
        stale_reasons: list[str] = []
        view_shape = view.shape

        for idx, pt in enumerate(self.raw_points):
            pt = ensure_anchor(pt, view_shape) or pt
            self.raw_points[idx] = pt
            resolved_pt = resolve_point_to_sheet(pt, view)
            if isinstance(pt, Anchor) and pt.is_stale:
                stale_reasons.append(pt.stale_reason or "Stale anchor")
                resolved_pt = stale_point_to_sheet(pt, view) or resolved_pt
            resolved_points.append(resolved_pt)

        self.points = resolved_points
        self.anchor_stale = bool(stale_reasons)
        self.stale_reason = "; ".join(stale_reasons) if stale_reasons else None

        self._register(view)

    def _arrow_normal(self, ux: float, uy: float) -> tuple[float, float]:
        if isinstance(self.arrow_dir, (tuple, list)):
            adx, ady = float(self.arrow_dir[0]), float(self.arrow_dir[1])
            alen = math.hypot(adx, ady)
            return (adx / alen, ady / alen) if alen > 0.0 else (0.0, 1.0)
        if self.arrow_dir in ("up", "left"):
            return -uy, ux
        return uy, -ux

    def _segments(
        self,
    ) -> list[tuple[tuple[float, float], tuple[float, float], float, float, float]]:
        pts = self.points
        if len(pts) < 2:
            return []
        segments: list[tuple[tuple[float, float], tuple[float, float], float, float, float]] = []
        for i in range(len(pts) - 1):
            x1, y1 = pts[i]
            x2, y2 = pts[i + 1]
            dx, dy = x2 - x1, y2 - y1
            seg_len = math.hypot(dx, dy)
            if seg_len > 1e-9:
                segments.append(((x1, y1), (x2, y2), dx / seg_len, dy / seg_len, seg_len))
        return segments

    def bounding_box_2d(self) -> BBox2D | None:
        segments = self._segments()
        if not segments:
            return None

        xs: list[float] = []
        ys: list[float] = []
        for x, y in self.points:
            xs.extend((x - 0.4, x + 0.4))
            ys.extend((y - 0.4, y + 0.4))

        al = self.arrow_length
        (p0, _, ux0, uy0, _) = segments[0]
        nx0, ny0 = self._arrow_normal(ux0, uy0)
        (_, p_last, ux_last, uy_last, _) = segments[-1]
        nx_last, ny_last = self._arrow_normal(ux_last, uy_last)

        half_lbl_w = max(2.0, len(self.label) * 5.0 * _CHAR_WIDTH_FACTOR / 2.0)
        for (px, py), (nx, ny) in ((p0, (nx0, ny0)), (p_last, (nx_last, ny_last))):
            ax, ay = px + nx * al, py + ny * al
            xs.extend((ax - abs(ny) * 0.9, ax + abs(ny) * 0.9))
            ys.extend((ay - abs(nx) * 0.9, ay + abs(nx) * 0.9))
            lx, ly = px + nx * (al + 3.5), py + ny * (al + 3.5) + 1.5
            xs.extend((lx - half_lbl_w, lx + half_lbl_w))
            ys.extend((ly - 4.5, ly + 1.0))

        return (min(xs), min(ys), max(xs), max(ys))

    def to_svg(self) -> str:
        segments = self._segments()
        if not segments:
            return ""

        elements: list[str] = []
        num_segs = len(segments)
        bend_len = self.thick_length * 0.6

        for idx, ((x1, y1), (x2, y2), ux, uy, seg_len) in enumerate(segments):
            start_thick = min(self.thick_length if idx == 0 else bend_len, seg_len / 3.0)
            end_thick = min(self.thick_length if idx == num_segs - 1 else bend_len, seg_len / 3.0)

            sx, sy = x1 + ux * start_thick, y1 + uy * start_thick
            ex, ey = x2 - ux * end_thick, y2 - uy * end_thick

            # Central chain-thin line
            elements.append(
                f'<line x1="{sx:.2f}" y1="{sy:.2f}" x2="{ex:.2f}" y2="{ey:.2f}" '
                f'class="line-center" stroke-dasharray="10,2,2,2" stroke-width="0.35"/>'
            )
            # Start thick segment (outer end or corner bend)
            elements.append(
                f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{sx:.2f}" y2="{sy:.2f}" '
                f'class="line-section-thick" stroke-width="0.8"/>'
            )
            # End thick segment (outer end or corner bend)
            elements.append(
                f'<line x1="{ex:.2f}" y1="{ey:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" '
                f'class="line-section-thick" stroke-width="0.8"/>'
            )

        # Viewing direction arrows & labels at the two outer ends
        al = self.arrow_length
        (p0, _, ux0, uy0, _) = segments[0]
        nx0, ny0 = self._arrow_normal(ux0, uy0)
        (_, p_last, ux_last, uy_last, _) = segments[-1]
        nx_last, ny_last = self._arrow_normal(ux_last, uy_last)

        for (px, py), (nx, ny) in ((p0, (nx0, ny0)), (p_last, (nx_last, ny_last))):
            ax, ay = px + nx * al, py + ny * al
            lx, ly = px + nx * (al + 3.5), py + ny * (al + 3.5) + 1.5
            elements.append(
                f'<line x1="{px:.2f}" y1="{py:.2f}" x2="{ax:.2f}" y2="{ay:.2f}" '
                f'class="line-section-thick" stroke-width="0.6"/>'
            )
            elements.append(render_arrowhead(ax, ay, nx, ny, length=3.0, half_width=0.9))
            elements.append(
                f'<text x="{lx:.2f}" y="{ly:.2f}" class="section-label-text" '
                f'font-size="5.0" font-weight="bold" text-anchor="middle">{html.escape(self.label)}</text>'
            )

        return f'<g class="section-cutting-plane">{"".join(elements)}</g>'


class ChamferCallout(LeaderNote):
    """ISO / ASME chamfer callout (e.g. '2 x 45°' or 'C2')."""

    def __init__(
        self,
        target_or_edge: Any = None,
        width: float | None = None,
        angle_deg: float = 45.0,
        style: str = "iso",
        quantity: int | None = None,
        elbow_offset: tuple[float, float] = (15.0, -12.0),
        shelf_length: float = 18.0,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
    ):
        self._explicit_width = width is not None
        self.width = width
        self.angle_deg = angle_deg
        self.style = style.lower()
        self.quantity = quantity

        effective_target = (
            anchor if target_or_edge is None and anchor is not None else target_or_edge
        )
        callout_text = self._format_chamfer(self.width, self.angle_deg)
        super().__init__(
            target=effective_target,
            lines=[callout_text],
            elbow_offset=elbow_offset,
            shelf_length=shelf_length,
            terminator="arrow",
            view=view,
        )

    def _format_chamfer(self, w: float | None, a: float) -> str:
        qty_prefix = f"{self.quantity}x " if (self.quantity and self.quantity > 1) else ""
        w_val = format_dimension_value(float(w)) if w is not None else "2"
        if self.style in ("c", "compact"):
            return f"{qty_prefix}C{w_val}"
        a_val = format_dimension_value(float(a))
        return f"{qty_prefix}{w_val} × {a_val}°"

    def _attach_to_view(
        self, view: SheetView, *, resolved_target: tuple[float, float] | None = None
    ) -> None:
        if self.raw_target is not None and not isinstance(self.raw_target, (tuple, list)):
            self.raw_target = ensure_anchor(self.raw_target, view.shape) or self.raw_target
        if not self._explicit_width and self.raw_target is not None:
            entity = self.raw_target
            if isinstance(entity, Anchor):
                if not self.resolved and resolved_target is None:
                    # Resolve once; reuse the point for the leader instead of re-resolving.
                    entity, pt_3d = entity.resolve(view.shape)
                    resolved_target = view.to_sheet_3d(*pt_3d)
                else:
                    entity = entity.resolve_entity(view.shape)
            if (
                entity is not None
                and isinstance(entity, bd.Face)
                and entity.geom_type == bd.GeomType.CONE
            ):
                axis = entity.axis_of_rotation
                if axis is not None:
                    radii: list[float] = []
                    axial_coords: list[float] = []
                    for edge in entity.edges():
                        if edge.geom_type == bd.GeomType.CIRCLE:
                            radii.append(float(edge.radius))
                            c_vec = edge.arc_center - axis.position
                            axial_coords.append(float(c_vec.dot(axis.direction)))
                    if len(radii) >= 2 and len(axial_coords) >= 2:
                        dr = abs(max(radii) - min(radii))
                        dz = abs(max(axial_coords) - min(axial_coords))
                        if dz > 1e-4:
                            self.width = round(dz, 2)
                            if dr > 1e-4:
                                self.angle_deg = round(math.degrees(math.atan2(dr, dz)), 1)
                            self.lines = [self._format_chamfer(self.width, self.angle_deg)]
            elif (
                entity is not None
                and isinstance(entity, bd.Edge)
                and entity.geom_type == bd.GeomType.CIRCLE
            ):
                self.width = float(entity.radius) * 0.1
                self.lines = [self._format_chamfer(self.width, self.angle_deg)]
        super()._attach_to_view(view, resolved_target=resolved_target)


class UndercutCallout(LeaderNote):
    """DIN 509 relief undercut callout for turned shafts and bores (e.g. ``DIN 509 - E 0.8 × 0.3``)."""

    def __init__(
        self,
        target: Any = None,
        spec: str | DIN509Spec = "E 0.8x0.3",
        roughness: str | None = None,
        quantity: int | None = None,
        include_standard: bool = True,
        elbow_offset: tuple[float, float] = (15.0, -12.0),
        leader_offset: tuple[float, float] | None = None,
        shelf_length: float | None = None,
        align_right: bool | None = None,
        terminator: str = "arrow",
        font_size: float = 2.8,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
    ):
        self.raw_spec = spec
        self.din509_spec: DIN509Spec | None = None
        if isinstance(spec, DIN509Spec):
            self.din509_spec = spec
            self.spec_text = spec.designation if include_standard else spec.short_code
        else:
            try:
                parsed = get_din509_spec(spec)
            except ValueError:
                self.spec_text = str(spec).strip()
            else:
                self.din509_spec = parsed
                self.spec_text = parsed.designation if include_standard else parsed.short_code

        self.roughness = roughness.strip() if roughness else None
        self.quantity = quantity
        self.include_standard = include_standard

        callout_text = self._format_callout()
        eff_shelf = (
            float(shelf_length)
            if shelf_length is not None
            else max(24.0, len(callout_text) * font_size * 0.62 + 4.0)
        )
        effective_target = anchor if target is None and anchor is not None else target

        super().__init__(
            target=effective_target,
            lines=[callout_text],
            elbow_offset=elbow_offset,
            leader_offset=leader_offset,
            shelf_length=eff_shelf,
            align_right=align_right,
            terminator=terminator,
            font_size=font_size,
            view=view,
        )

    def _format_callout(self) -> str:
        qty_prefix = f"{self.quantity}x " if (self.quantity and self.quantity > 1) else ""
        rough_suffix = f" - {self.roughness}" if self.roughness else ""
        return f"{qty_prefix}{self.spec_text}{rough_suffix}"


class WeldType(Enum):
    """ISO 2553 elementary weld symbols."""

    FILLET = "△"
    SQUARE_BUTT = "||"
    V_BUTT = "V"
    BEVEL_BUTT = "Y"
    U_BUTT = "U"
    PLUG = "⌴"
    SEAM = "○"


WELD_IDENT_LINE_GAP_MM = 1.5
"""Distance from the continuous reference line to the dashed identification line (ISO 2553)."""
WELD_TEXT_GAP_MM = 0.6
"""Gap between a weld symbol/dimension text and the line it is written on."""
_CAP_HEIGHT_FACTOR = 0.75
"""Approximate cap height of the lettering as a fraction of the font size."""
_WELD_GLYPH_BELOW_LINE: dict[WeldType, str] = {
    WeldType.FILLET: "▽",
    WeldType.V_BUTT: "Λ",
    WeldType.U_BUTT: "∩",
}
"""Mirror images of the elementary symbols drawn below the reference line (ISO 2553)."""


class WeldingSymbol(Annotation):
    """ISO 2553 welding annotation symbol with reference line, joint arrow, and process codes."""

    def __init__(
        self,
        target: Any = None,
        weld_type: WeldType | str = WeldType.FILLET,
        size: str | float | None = "a5",
        length: str | float | None = None,
        pitch: str | float | None = None,
        all_around: bool = False,
        field_weld: bool = False,
        tail_text: str | None = None,
        arrow_side: bool = True,
        elbow_offset: tuple[float, float] = (16.0, -12.0),
        shelf_length: float = 24.0,
        font_size: float = 2.8,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
    ):
        if target is None and anchor is not None:
            target = anchor
        self.target_raw = target
        self.weld_type = (
            weld_type
            if isinstance(weld_type, WeldType)
            else WeldType[weld_type.upper().replace("-", "_")]
        )
        self.size = (
            f"a{format_dimension_value(float(size))}"
            if isinstance(size, (int, float))
            else (str(size) if size else "")
        )
        self.length = (
            format_dimension_value(float(length))
            if isinstance(length, (int, float))
            else (str(length) if length else "")
        )
        self.pitch = (
            format_dimension_value(float(pitch))
            if isinstance(pitch, (int, float))
            else (str(pitch) if pitch else "")
        )
        self.all_around = all_around
        self.field_weld = field_weld
        self.tail_text = tail_text
        self.arrow_side = arrow_side
        self.elbow_offset = elbow_offset
        self.shelf_length = shelf_length
        self.font_size = font_size
        self.view = view

        self.target: tuple[float, float] = (0.0, 0.0)
        self.resolved = False
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None

        if (
            isinstance(target, (tuple, list))
            and len(target) == 2
            and not is_topological_entity(target)
        ):
            self.target = (float(target[0]), float(target[1]))
            self.resolved = True
            self._explicit_coords = True

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)
        else:
            target_sheet = CURRENT_SHEET.get()
            if target_sheet is not None and self not in target_sheet.annotations:
                target_sheet.annotations.append(self)

    def _rebind_to_view(self, view: SheetView) -> None:
        if not self._explicit_coords:
            self.resolved = False
            self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if not self.resolved and self.target_raw is not None:
            if not isinstance(self.target_raw, (tuple, list)):
                self.target_raw = ensure_anchor(self.target_raw, view.shape) or self.target_raw
            self.target = resolve_point_to_sheet(self.target_raw, view)
            if isinstance(self.target_raw, Anchor) and self.target_raw.is_stale:
                self.anchor_stale = True
                self.stale_reason = self.target_raw.stale_reason
                self.target = stale_point_to_sheet(self.target_raw, view) or self.target
            else:
                self.anchor_stale = False
                self.stale_reason = None
            self.resolved = True
        elif not self.resolved:
            self.target = (view.center_x, view.center_y)
            self.resolved = True

        self._register(view)

    def bounding_box_2d(self) -> BBox2D:
        x0, y0, x1, y1 = leader_bbox_2d(self.target, self.elbow_offset, self.shelf_length)
        if not self.arrow_side:
            ey = self.target[1] + self.elbow_offset[1]
            below = WELD_IDENT_LINE_GAP_MM + WELD_TEXT_GAP_MM + 1.1 * self.font_size
            y1 = max(y1, ey + below)
        return (x0, y0, x1, y1)

    def to_svg(self) -> str:
        tx, ty = self.target
        ex = tx + self.elbow_offset[0]
        ey = ty + self.elbow_offset[1]
        going_left = self.elbow_offset[0] < 0
        shelf_dir = -1.0 if going_left else 1.0
        sx = ex + shelf_dir * self.shelf_length

        elements: list[str] = []

        # Arrowhead touching joint
        dx = ex - tx
        dy = ey - ty
        elements.append(render_arrowhead(tx, ty, -dx, -dy, length=2.5, half_width=0.7))

        # Leader line to elbow
        elements.append(
            f'<line x1="{tx:.2f}" y1="{ty:.2f}" x2="{ex:.2f}" y2="{ey:.2f}" class="dim-line" stroke-width="0.3"/>'
        )

        # Horizontal reference line
        elements.append(
            f'<line x1="{ex:.2f}" y1="{ey:.2f}" x2="{sx:.2f}" y2="{ey:.2f}" class="dim-line" stroke-width="0.35"/>'
        )

        # All-around circle at elbow junction
        if self.all_around:
            elements.append(
                f'<circle cx="{ex:.2f}" cy="{ey:.2f}" r="2.2" class="dim-line weld-all-around" stroke-width="0.3" fill="none"/>'
            )

        # Field weld flag at the junction of arrow line and reference line, pointing to the tail.
        if self.field_weld:
            flag_dir = -1.0 if going_left else 1.0
            elements.append(
                f'<path d="M {ex:.2f} {ey:.2f} L {ex:.2f} {ey - 4.5:.2f} L {ex + flag_dir * 3.5:.2f} {ey - 3.2:.2f} L {ex:.2f} {ey - 2.0:.2f}" class="dim-line dim-arrow weld-flag" stroke-width="0.3"/>'
            )

        # Dashed identification line parallel to and below the reference line (ISO 2553
        # system A). The arrow-side symbol sits on the continuous line (above it); the
        # other-side symbol hangs from the dashed line (below it), so neither line crosses text.
        dashed_y = ey + WELD_IDENT_LINE_GAP_MM
        elements.append(
            f'<line x1="{ex:.2f}" y1="{dashed_y:.2f}" x2="{sx:.2f}" y2="{dashed_y:.2f}" class="dim-line weld-ref-dashed" stroke-width="0.25" stroke-dasharray="2,1.5"/>'
        )

        mid_x = (ex + sx) / 2.0
        sym_size = self.font_size * 1.1
        if self.arrow_side:
            text_y = ey - WELD_TEXT_GAP_MM
            glyph = self.weld_type.value
        else:
            # Below the line the symbol is drawn mirrored, hanging from the dashed line.
            text_y = dashed_y + WELD_TEXT_GAP_MM + _CAP_HEIGHT_FACTOR * sym_size
            glyph = _WELD_GLYPH_BELOW_LINE.get(self.weld_type, self.weld_type.value)
        elements.append(
            f'<text x="{mid_x:.2f}" y="{text_y:.2f}" class="tb-title" text-anchor="middle" font-size="{sym_size:.2f}">{html.escape(glyph)}</text>'
        )

        # Dimensions: size on left of symbol, length(pitch) on right
        size_str = self.size
        len_pitch_str = ""
        if self.length:
            len_pitch_str = f" {self.length}"
            if self.pitch:
                len_pitch_str += f"({self.pitch})"

        if size_str:
            elements.append(
                f'<text x="{mid_x - 3.5:.2f}" y="{text_y:.2f}" class="dim-text" text-anchor="end" font-size="{self.font_size:.2f}">{html.escape(size_str)}</text>'
            )
        if len_pitch_str:
            elements.append(
                f'<text x="{mid_x + 3.5:.2f}" y="{text_y:.2f}" class="dim-text" text-anchor="start" font-size="{self.font_size:.2f}">{html.escape(len_pitch_str.strip())}</text>'
            )

        # Tail: fork opening away from the far end of the reference line, then the process text.
        if self.tail_text:
            fork_x = sx + shelf_dir * 3.0
            elements.append(
                f'<polyline points="{fork_x:.2f},{ey - 2.0:.2f} {sx:.2f},{ey:.2f} {fork_x:.2f},{ey + 2.0:.2f}" class="dim-line weld-tail" stroke-width="0.3" fill="none"/>'
            )
            t_anchor = "end" if going_left else "start"
            elements.append(
                f'<text x="{fork_x + shelf_dir * 1.5:.2f}" y="{ey + 1.0:.2f}" class="tb-field-val" text-anchor="{t_anchor}" font-size="{self.font_size:.2f}">{html.escape(self.tail_text)}</text>'
            )

        return f'<g class="welding-symbol">{"".join(elements)}</g>'


class StepBadge(Annotation):
    """Circular step number badge for assembly manuals and procedural drawings."""

    def __init__(
        self,
        step_number: int | str = 1,
        position: tuple[float, float] = (15.0, 15.0),
        radius: float = 6.0,
        label: str | None = None,
        font_size: float = 4.0,
        view: SheetView | None = None,
        sheet: DrawingSheet | None = None,
    ):
        self.step_number = step_number
        self.position = (float(position[0]), float(position[1]))
        self.radius = float(radius)
        self.label = label
        self.font_size = float(font_size)
        self.view = view
        self.sheet = sheet

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)
        else:
            target_sheet = sheet or CURRENT_SHEET.get()
            if target_sheet is not None and self not in target_sheet.annotations:
                target_sheet.annotations.append(self)
                self.sheet = target_sheet

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        self._register(view)

    def _attach_to_sheet(self, sheet: DrawingSheet) -> None:
        self.sheet = sheet

    def bounding_box_2d(self) -> BBox2D:
        cx, cy = self.position
        r = self.radius
        return (cx - r, cy - r, cx + r, cy + r)

    def to_svg(self) -> str:
        cx, cy = self.position
        r = self.radius
        elements = [
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" class="balloon-circle" stroke-width="0.6" fill="currentColor" fill-opacity="0.12"/>',
            f'<text x="{cx:.2f}" y="{cy + self.font_size * 0.35:.2f}" class="balloon-text" text-anchor="middle" font-size="{self.font_size:.2f}" font-weight="bold">{html.escape(str(self.step_number))}</text>',
        ]
        if self.label:
            elements.append(
                f'<text x="{cx + r + 3.0:.2f}" y="{cy + 1.2:.2f}" class="tb-title" text-anchor="start" font-size="{self.font_size * 0.85:.2f}">{html.escape(self.label)}</text>'
            )
        return f'<g class="step-badge">{"".join(elements)}</g>'
