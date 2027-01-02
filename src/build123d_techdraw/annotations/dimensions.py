"""ISO 129 compliant engineering dimensioning in true 2D paper space."""

from __future__ import annotations

import html
import math
import warnings
from enum import Enum
from typing import TYPE_CHECKING, Any

from build123d.topology import Shape

from build123d_techdraw.annotations.anchors import Anchor
from build123d_techdraw.annotations.base import Annotation, BBox2D
from build123d_techdraw.annotations.centerlines import BoltCircle
from build123d_techdraw.annotations.resolver import (
    ensure_anchor,
    is_topological_entity,
    resolve_point_3d,
    resolve_point_to_sheet,
    stale_point_to_sheet,
    stale_radius_to_paper,
    stale_reason_of,
)
from build123d_techdraw.context import CURRENT_SHEET, CURRENT_VIEW

if TYPE_CHECKING:
    from build123d_techdraw.core.view import SheetView


class DimensionType(Enum):
    HORIZONTAL = "horizontal"
    VERTICAL = "vertical"
    ALIGNED = "aligned"
    RADIAL = "radial"
    DIAMETER = "diameter"
    HALF_DIAMETER = "half_diameter"
    ANGULAR = "angular"
    ORDINATE = "ordinate"


def format_dimension_value(value: float, precision: int = 2) -> str:
    """Format dimension numerical value cleanly without redundant trailing zeros."""
    formatted = f"{value:.{precision}f}"
    if "." in formatted:
        formatted = formatted.rstrip("0").rstrip(".")
    return formatted


_TEXT_CHAR_WIDTH_FACTOR = 0.6
"""Approximate advance width of one dimension-text character, as a fraction of font size."""

_JOG_HALF_WIDTH_MM = 3.5
"""Half the length of the break jog drawn in a dimension line across a view break."""


def _estimate_text_width(text: str, font_size: float) -> float:
    """Approximate paper width (mm) of a single line of dimension text."""
    return len(text) * font_size * _TEXT_CHAR_WIDTH_FACTOR


_TED_BOX_PAD_X_FACTOR = 0.32
_TED_BOX_PAD_X_MIN_MM = 0.8
_TED_BOX_TOP_FACTOR = 0.96
_TED_BOX_BOTTOM_FACTOR = 0.30
_TED_BOX_LINE_GAP_MM = 0.45


def _validate_basic_reference(*, basic: bool, reference: bool) -> None:
    if basic and reference:
        raise ValueError(
            "Dimension cannot be both 'basic' (ISO 129-1 TED) and 'reference' (auxiliary)."
        )


def _format_dim_display(text: str, *, reference: bool) -> str:
    return f"({text})" if reference else text


def _ted_box_pad_x(font_size: float) -> float:
    return max(_TED_BOX_PAD_X_MIN_MM, _TED_BOX_PAD_X_FACTOR * font_size)


def _ted_line_offset(
    base_offset: float, font_size: float, *, basic: bool, centered_y: bool = False
) -> float:
    if not basic:
        return base_offset
    margin = (
        0.5 * (_TED_BOX_TOP_FACTOR + _TED_BOX_BOTTOM_FACTOR) * font_size
        if centered_y
        else _TED_BOX_BOTTOM_FACTOR * font_size
    )
    return max(base_offset, margin + _TED_BOX_LINE_GAP_MM)


def _ted_box_rect(
    x: float,
    y: float,
    text: str,
    font_size: float,
    *,
    text_anchor: str = "middle",
    centered_y: bool = False,
) -> tuple[float, float, float, float]:
    text_w = _estimate_text_width(text, font_size)
    pad_x = _ted_box_pad_x(font_size)
    offset_x = 0.0 if text_anchor == "start" else (-text_w if text_anchor == "end" else -text_w / 2)
    bh = (_TED_BOX_TOP_FACTOR + _TED_BOX_BOTTOM_FACTOR) * font_size
    by = y - bh / 2.0 if centered_y else y - _TED_BOX_TOP_FACTOR * font_size
    return x + offset_x - pad_x, by, text_w + 2.0 * pad_x, bh


def _union_ted_box(
    base: BBox2D,
    x: float,
    y: float,
    text: str,
    font_size: float,
    *,
    basic: bool,
    text_anchor: str = "middle",
    rotate_deg: float | None = None,
) -> BBox2D:
    if not basic:
        return base
    bx, by, bw, bh = _ted_box_rect(
        x, y, text, font_size, text_anchor=text_anchor, centered_y=rotate_deg is not None
    )
    if rotate_deg is not None and abs(rotate_deg) > 1e-9:
        rad = math.radians(rotate_deg)
        cos_a, sin_a = math.cos(rad), math.sin(rad)
        pts = [
            (x + (px - x) * cos_a - (py - y) * sin_a, y + (px - x) * sin_a + (py - y) * cos_a)
            for px, py in ((bx, by), (bx + bw, by), (bx + bw, by + bh), (bx, by + bh))
        ]
        ted_bb: BBox2D = (
            min(p[0] for p in pts),
            min(p[1] for p in pts),
            max(p[0] for p in pts),
            max(p[1] for p in pts),
        )
    else:
        ted_bb = (bx, by, bx + bw, by + bh)
    return _union_boxes(base, ted_bb)


def _dim_text_svg(
    x: float,
    y: float,
    text: str,
    font_size: float,
    *,
    text_anchor: str = "middle",
    rotate_deg: float | None = None,
    basic: bool = False,
) -> str:
    """Emit ``<text class="dim-text">`` followed by an optional ISO 129-1 TED ``<rect>``."""
    tf = ""
    if rotate_deg is not None:
        rot_str = "-90" if rotate_deg == -90.0 else f"{rotate_deg:.1f}"
        tf = f' transform="rotate({rot_str} {x:.2f} {y:.2f})"'
    db = ' dominant-baseline="central"' if (basic and rotate_deg is not None) else ""
    out = (
        f'<text x="{x:.2f}" y="{y:.2f}"{tf} class="dim-text" text-anchor="{text_anchor}"'
        f'{db} font-size="{font_size:.2f}">{html.escape(text)}</text>'
    )
    if not basic:
        return out
    bx, by, bw, bh = _ted_box_rect(
        x, y, text, font_size, text_anchor=text_anchor, centered_y=rotate_deg is not None
    )
    return (
        f'{out}<rect x="{bx:.2f}" y="{by:.2f}" width="{bw:.2f}" height="{bh:.2f}"'
        f'{tf} class="dim-line" stroke-width="0.25" fill="none"/>'
    )


def _text_centre_clear_of_jogs(
    lo: float, hi: float, jogs: list[float], text_len: float, reserve: float
) -> float:
    """Centre position for text on a dimension line ``lo``..``hi`` that avoids break jogs.

    Keeps the text centred on the line when that is clear of every jog; otherwise centres it on
    the longest jog-free piece of the line (``reserve`` mm at each end is kept for arrowheads).
    """
    centre = (lo + hi) / 2.0
    clearance = _JOG_HALF_WIDTH_MM + 1.0
    if all(abs(centre - j) >= clearance + text_len / 2.0 for j in jogs):
        return centre
    cuts = [lo + reserve]
    for j in sorted(jogs):
        cuts.extend((j - clearance, j + clearance))
    cuts.append(hi - reserve)
    pieces = [(cuts[i], cuts[i + 1]) for i in range(0, len(cuts), 2)]
    a, b = max(pieces, key=lambda piece: piece[1] - piece[0])
    return (a + b) / 2.0


Segment2D = tuple[tuple[float, float], tuple[float, float]]
"""Paper-space line segment ``((x0, y0), (x1, y1))`` in mm."""

_SAMPLE_STEP_MM = 1.0
"""Paper-space spacing used to sample curved model edges into segments."""


def _view_contour_segments(view: SheetView) -> list[Segment2D]:
    """Paper-space polyline approximation of every edge of the view's shape.

    All model edges are projected (visible and hidden alike), which is conservative for
    placing text clear of the drawn geometry. Views without a build123d shape yield nothing.
    """
    shape = view.shape
    if not isinstance(shape, Shape):
        return []
    segments: list[Segment2D] = []
    for edge in shape.edges():
        paper_len = float(edge.length) * view.scale
        n = max(1, min(720, math.ceil(paper_len / _SAMPLE_STEP_MM)))
        pts = [
            view.to_sheet_3d(v.X, v.Y, v.Z) for v in edge.positions([i / n for i in range(n + 1)])
        ]
        segments.extend((pts[i], pts[i + 1]) for i in range(n))
    return segments


def _circle_segments(center: tuple[float, float], radius: float) -> list[Segment2D]:
    """Polyline approximation of a paper-space circle."""
    n = max(12, min(720, math.ceil(2.0 * math.pi * radius / _SAMPLE_STEP_MM)))
    pts = [
        (
            center[0] + radius * math.cos(2.0 * math.pi * i / n),
            center[1] + radius * math.sin(2.0 * math.pi * i / n),
        )
        for i in range(n + 1)
    ]
    return [(pts[i], pts[i + 1]) for i in range(n)]


def _segment_hits_box(seg: Segment2D, box: BBox2D) -> bool:
    """True if the segment touches the axis-aligned box (Liang-Barsky clipping)."""
    (x0, y0), (x1, y1) = seg
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - box[0]), (dx, box[2] - x0), (-dy, y0 - box[1]), (dy, box[3] - y0)):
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


def _union_boxes(a: BBox2D, b: BBox2D) -> BBox2D:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _boxes_overlap(a: BBox2D, b: BBox2D) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _view_axis_delta(
    view: SheetView,
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    horizontal: bool,
) -> float:
    """Model-space distance between two 3D points along a view's horizontal or vertical axis.

    Uses the view's own projection axes (``proj_x``/``proj_y``) when available, otherwise the
    axes derived from ``VIEW_VECTORS`` for its view type. Unlike ``to_sheet_3d`` this ignores
    break-line shifts, so the value is the true model length.
    """
    import build123d as bd

    from build123d_techdraw.core.view import VIEW_VECTORS, ViewType

    axis = view.proj_x if horizontal else view.proj_y
    if axis is None:
        look_from, look_up = VIEW_VECTORS.get(view.view_type, VIEW_VECTORS[ViewType.FRONT])
        p_dir = bd.Vector(look_from).normalized()
        p_x = bd.Vector(look_up).normalized().cross(p_dir)
        axis = p_x if horizontal else p_dir.cross(p_x)
    delta = bd.Vector(p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
    return abs(float(delta.dot(axis)))


class Tolerance(str):
    """Engineering dimension tolerance specification (bilateral, symmetric, unilateral, ISO fit, or limits)."""

    kind: str
    upper_val: float | None
    lower_val: float | None
    fit_class: str | None

    def __new__(
        cls,
        text: str,
        *,
        kind: str = "custom",
        upper: float | None = None,
        lower: float | None = None,
        fit_class: str | None = None,
    ) -> Tolerance:
        instance = super().__new__(cls, text)
        instance.kind = kind
        instance.upper_val = upper
        instance.lower_val = lower
        instance.fit_class = fit_class
        return instance

    @classmethod
    def bilateral(
        cls,
        upper: float,
        lower: float | None = None,
        precision: int = 2,
    ) -> Tolerance:
        """Format a bilateral tolerance (e.g. Tolerance.bilateral(+0.2, -0.1) -> '+0.2 / -0.1')."""
        if lower is None:
            val_str = format_dimension_value(abs(upper), precision)
            return cls(f"±{val_str}", kind="symmetric", upper=abs(upper), lower=-abs(upper))
        u_str = (
            f"+{format_dimension_value(upper, precision)}"
            if upper > 0
            else (f"-{format_dimension_value(abs(upper), precision)}" if upper < 0 else "0")
        )
        l_str = (
            f"+{format_dimension_value(lower, precision)}"
            if lower > 0
            else (f"-{format_dimension_value(abs(lower), precision)}" if lower < 0 else "0")
        )
        return cls(f"{u_str} / {l_str}", kind="bilateral", upper=upper, lower=lower)

    @classmethod
    def symmetric(cls, value: float, precision: int = 2) -> Tolerance:
        """Format a symmetric plus-minus tolerance (e.g. '±0.1')."""
        val_str = format_dimension_value(abs(value), precision)
        return cls(f"±{val_str}", kind="symmetric", upper=abs(value), lower=-abs(value))

    @classmethod
    def unilateral(cls, upper: float, lower: float = 0.0, precision: int = 2) -> Tolerance:
        """Format a unilateral tolerance where one limit is typically zero."""
        return cls.bilateral(upper, lower, precision=precision)

    @classmethod
    def fit(cls, fit_class: str) -> Tolerance:
        """Format an ISO 286 hole/shaft tolerance fit class (e.g. 'H7', 'g6', 'H7/g6')."""
        clean = fit_class.strip()
        return cls(clean, kind="fit", fit_class=clean)

    @classmethod
    def limits(cls, upper_limit: float, lower_limit: float, precision: int = 2) -> Tolerance:
        """Format explicit upper and lower limit dimensions."""
        u_str = format_dimension_value(upper_limit, precision)
        l_str = format_dimension_value(lower_limit, precision)
        return cls(f"{u_str} / {l_str}", kind="limits", upper=upper_limit, lower=lower_limit)


def render_arrowhead(
    tip_x: float,
    tip_y: float,
    dir_x: float,
    dir_y: float,
    length: float = 2.5,
    half_width: float = 0.7,
) -> str:
    """Render a closed filled 30-degree ISO arrowhead pointing in direction (dir_x, dir_y)."""
    dist = math.hypot(dir_x, dir_y)
    if dist == 0.0:
        return ""
    ux = dir_x / dist
    uy = dir_y / dist
    # Perpendicular unit vector
    nx = -uy
    ny = ux

    base_x = tip_x - ux * length
    base_y = tip_y - uy * length

    p1_x = base_x + nx * half_width
    p1_y = base_y + ny * half_width
    p2_x = base_x - nx * half_width
    p2_y = base_y - ny * half_width

    return f'<polygon points="{tip_x:.2f},{tip_y:.2f} {p1_x:.2f},{p1_y:.2f} {p2_x:.2f},{p2_y:.2f}" class="dim-arrow"/>'


class LinearDimension(Annotation):
    """Linear dimension (Horizontal, Vertical, or Aligned) in true 2D paper space."""

    def __init__(
        self,
        target_or_start: Any = None,
        target2_or_end: Any = None,
        offset: float = 8.0,
        dim_type: DimensionType | str = DimensionType.ALIGNED,
        text: str | None = None,
        tolerance: str | Tolerance | None = None,
        prefix: str = "",
        suffix: str = "",
        font_size: float = 3.2,
        arrow_size: float = 2.5,
        start: tuple[float, float] | None = None,
        end: tuple[float, float] | None = None,
        direction: str | None = None,
        nominal: float | None = None,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
        anchor1: Any = None,
        anchor2: Any = None,
        basic: bool = False,
        reference: bool = False,
    ):
        _validate_basic_reference(basic=basic, reference=reference)
        if target_or_start is None:
            target_or_start = anchor1 if anchor1 is not None else anchor
        if target2_or_end is None and anchor2 is not None:
            target2_or_end = anchor2

        self.offset = offset
        self.requested_offset = offset
        self.dim_type = (
            dim_type if isinstance(dim_type, DimensionType) else DimensionType(dim_type.lower())
        )
        self.nominal = nominal
        self._explicit_text = text is not None or nominal is not None
        self._last_auto_text: str | None = None
        if text is None and nominal is not None:
            self.text: str | None = format_dimension_value(float(nominal))
        else:
            self.text = text
        self.tolerance = str(tolerance) if tolerance is not None else None
        self.prefix = prefix
        self.suffix = suffix
        self.basic = basic
        self.reference = reference
        self.font_size = font_size
        self.arrow_size = arrow_size
        self.direction = direction
        self.view = view
        self.target: Any = None
        self.target2: Any = None
        self.resolved = False
        self._explicit_coords = False
        self.has_break = False
        self.anchor_stale = False
        self.stale_reason: str | None = None

        if start is not None and end is not None:
            self.start = (float(start[0]), float(start[1]))
            self.end = (float(end[0]), float(end[1]))
            self.resolved = True
            self._explicit_coords = True
        elif (
            target_or_start is not None
            and target2_or_end is not None
            and not is_topological_entity(target_or_start)
            and not is_topological_entity(target2_or_end)
            and isinstance(target_or_start, (tuple, list))
            and isinstance(target2_or_end, (tuple, list))
        ):
            self.start = (float(target_or_start[0]), float(target_or_start[1]))
            self.end = (float(target2_or_end[0]), float(target2_or_end[1]))
            self.resolved = True
            self._explicit_coords = True
        else:
            self.start = (0.0, 0.0)
            self.end = (0.0, 0.0)
            self.target = target_or_start
            self.target2 = target2_or_end

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)
        else:
            target_sheet = CURRENT_SHEET.get()
            if target_sheet is not None and self not in target_sheet.annotations:
                target_sheet.annotations.append(self)

    def _rebind_to_view(self, view: SheetView) -> None:
        """Re-resolve semantic anchors or topological entities against an updated view."""
        if not self._explicit_coords:
            self.resolved = False
            if not self._explicit_text:
                self._last_auto_text = self.text
                self.text = None
            self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if self.direction:
            d_str = self.direction.lower()
            if d_str == "horizontal":
                self.dim_type = DimensionType.HORIZONTAL
            elif d_str == "vertical":
                self.dim_type = DimensionType.VERTICAL
            elif d_str == "aligned":
                self.dim_type = DimensionType.ALIGNED

        if not self.resolved and self.target is not None:
            from build123d_techdraw.annotations.resolver import resolve_edge_to_sheet

            v_shape = view.shape
            self.target = ensure_anchor(self.target, v_shape) or self.target
            self.target2 = ensure_anchor(self.target2, v_shape) or self.target2

            prev_start = self.start
            prev_end = self.end
            prev_text = self._last_auto_text

            if self.target2 is None:
                has_prev = prev_start != (0.0, 0.0) or prev_end != (0.0, 0.0)
                edge_len: float | None
                unresolved_reason: str | None = None
                try:
                    s0, s1, edge_len = resolve_edge_to_sheet(self.target, view)
                except TypeError as exc:
                    # A single target must resolve to an edge. Never invent a second
                    # point (e.g. the view centre): keep the last good geometry if the
                    # anchor went stale, otherwise leave the dimension unresolved.
                    s0, s1, edge_len = prev_start, prev_end, None
                    unresolved_reason = str(exc)

                stale_anchor = (
                    self.target
                    if isinstance(self.target, Anchor) and self.target.is_stale
                    else None
                )
                stale = stale_anchor is not None
                if stale_anchor is not None:
                    self.anchor_stale = True
                    self.stale_reason = stale_anchor.stale_reason
                    if prev_text is not None and not self._explicit_text:
                        self.text = prev_text
                else:
                    self.anchor_stale = False
                    self.stale_reason = None

                if edge_len is None and not (stale and has_prev):
                    self.stale_reason = (
                        self.stale_reason
                        or "Single-target linear dimension requires an edge; "
                        f"target did not resolve to one ({unresolved_reason})."
                    )
                    if not stale:
                        warnings.warn(
                            f"LinearDimension target {type(self.target).__name__} does not "
                            "resolve to an edge; the dimension is left unresolved. Pass an "
                            "edge, or two points/vertices to measure between.",
                            UserWarning,
                            stacklevel=3,
                        )
                    self._register(view)
                    return

                self.start = s0
                self.end = s1
                if self.text is None and edge_len is not None:
                    self.text = format_dimension_value(edge_len)
                dx = abs(s1[0] - s0[0])
                dy = abs(s1[1] - s0[1])
                if self.dim_type == DimensionType.ALIGNED and self.direction is None:
                    if dy < 1e-2:
                        self.dim_type = DimensionType.HORIZONTAL
                    elif dx < 1e-2:
                        self.dim_type = DimensionType.VERTICAL
            else:
                p0_3d = resolve_point_3d(self.target, view)
                p1_3d = resolve_point_3d(self.target2, view)
                # Reuse the resolved 3D points; only 2D tuples need resolve_point_to_sheet
                s0 = (
                    view.to_sheet_3d(*p0_3d)
                    if p0_3d is not None
                    else resolve_point_to_sheet(self.target, view)
                )
                s1 = (
                    view.to_sheet_3d(*p1_3d)
                    if p1_3d is not None
                    else resolve_point_to_sheet(self.target2, view)
                )

                stale1 = isinstance(self.target, Anchor) and self.target.is_stale
                stale2 = isinstance(self.target2, Anchor) and self.target2.is_stale
                if stale1 or stale2:
                    self.anchor_stale = True
                    self.stale_reason = stale_reason_of(self.target, self.target2)
                    s0 = stale_point_to_sheet(self.target, view) or s0
                    s1 = stale_point_to_sheet(self.target2, view) or s1
                    if prev_text is not None and not self._explicit_text:
                        self.text = prev_text
                else:
                    self.anchor_stale = False
                    self.stale_reason = None

                self.start = s0
                self.end = s1
                if self.text is None:
                    if self.dim_type in (DimensionType.HORIZONTAL, DimensionType.VERTICAL):
                        horizontal = self.dim_type == DimensionType.HORIZONTAL
                        if p0_3d is not None and p1_3d is not None:
                            # Measure in model space along the view's projection axis so
                            # breaks (which shorten the paper span) do not leak in.
                            model_dist = _view_axis_delta(view, p0_3d, p1_3d, horizontal)
                        else:
                            paper_span = abs(s1[0] - s0[0]) if horizontal else abs(s1[1] - s0[1])
                            model_dist = paper_span / view.scale if view.scale else paper_span
                    elif p0_3d is not None and p1_3d is not None:
                        model_dist = math.dist(p0_3d, p1_3d)
                    else:
                        paper_dist = math.hypot(s1[0] - s0[0], s1[1] - s0[1])
                        model_dist = paper_dist / view.scale if view.scale else paper_dist
                    self.text = format_dimension_value(float(model_dist))
            self.resolved = True
        elif not self.resolved and self.target is None:
            unbroken_w = view.unbroken_width
            unbroken_h = view.unbroken_height
            if self.dim_type == DimensionType.VERTICAL:
                x_ref = view.min_x if self.offset < 0 else view.max_x
                self.start = (x_ref, view.min_y)
                self.end = (x_ref, view.max_y)
                if self.text is None:
                    model_h = unbroken_h / view.scale if view.scale else unbroken_h
                    if self.nominal is None:
                        self.nominal = float(model_h)
                    self.text = format_dimension_value(float(model_h))
            else:
                self.dim_type = DimensionType.HORIZONTAL
                y_ref = view.min_y if self.offset < 0 else view.max_y
                self.start = (view.min_x, y_ref)
                self.end = (view.max_x, y_ref)
                if self.text is None:
                    model_w = unbroken_w / view.scale if view.scale else view.width
                    if self.nominal is None:
                        self.nominal = float(model_w)
                    self.text = format_dimension_value(float(model_w))
                if self.offset > 0:
                    view.bottom_annotation_y = max(
                        view.bottom_annotation_y, y_ref + self.offset + 4.0
                    )
            self.resolved = True

        if self.resolved:
            self._update_break_flag(view)
            self._keep_clear_of_view(view)
        self._register(view)

    def _update_break_flag(self, view: SheetView) -> None:
        """Flag a horizontal/vertical dimension whose span crosses a break of ``view``."""
        if self.dim_type == DimensionType.HORIZONTAL:
            lo, hi = sorted((self.start[0], self.end[0]))
            gaps = view.break_gap_centers("X")
        elif self.dim_type == DimensionType.VERTICAL:
            lo, hi = sorted((self.start[1], self.end[1]))
            gaps = view.break_gap_centers("Y")
        else:
            self.has_break = False
            return
        self.has_break = any(lo < g < hi for g in gaps)

    def _text_band(self, line_pos: float) -> tuple[float, float]:
        """Extent of dimension line + text perpendicular to the line, for a line at ``line_pos``.

        Text sits above a horizontal dimension line and, rotated counter-clockwise, to the left
        of a vertical one, so the band always extends towards smaller paper coordinates.
        """
        if self.basic:
            if self.dim_type == DimensionType.VERTICAL:
                off = _ted_line_offset(1.4, self.font_size, basic=True, centered_y=True)
                half_h = 0.5 * (_TED_BOX_TOP_FACTOR + _TED_BOX_BOTTOM_FACTOR) * self.font_size
                return (line_pos - off - half_h, line_pos)
            off = _ted_line_offset(1.4, self.font_size, basic=True)
            return (line_pos - off - _TED_BOX_TOP_FACTOR * self.font_size, line_pos)
        return (line_pos - 1.4 - self.font_size, line_pos)

    def _line_geometry(self) -> tuple[float, float, float, float] | None:
        """``(base, line, span_lo, span_hi)`` across/along the line for H/V dimensions."""
        x1, y1 = self.start
        x2, y2 = self.end
        if self.dim_type == DimensionType.VERTICAL:
            base = (x1 + x2) / 2.0
            return (base, base + self.offset, min(y1, y2), max(y1, y2))
        if self.dim_type == DimensionType.HORIZONTAL:
            base = (y1 + y2) / 2.0
            return (base, base + self.offset, min(x1, x2), max(x1, x2))
        return None

    def _keep_clear_of_view(self, view: SheetView) -> None:
        """Push a dimension line that lands on or inside the view outline out of the view.

        ISO 129-1 places dimension lines outside the outline where possible. When the requested
        offset puts the line or its text on/inside the view's outline, the line is moved to the
        first free row beyond the outline on the requested side: ``FIRST_DIM_OFFSET_MM`` from
        the outline, then every ``DIM_STACK_STEP_MM`` past rows already taken by parallel
        dimensions of the view. Dimensions already outside the outline keep their offset.
        """
        from build123d_techdraw.layout.dim_stacking import (
            DIM_STACK_STEP_MM,
            FIRST_DIM_OFFSET_MM,
        )

        self.offset = self.requested_offset
        geom = self._line_geometry()
        if geom is None:
            return
        base, line, span_lo, span_hi = geom
        vertical = self.dim_type == DimensionType.VERTICAL
        along_lo, along_hi = (view.min_y, view.max_y) if vertical else (view.min_x, view.max_x)
        across_lo, across_hi = (view.min_x, view.max_x) if vertical else (view.min_y, view.max_y)
        if span_hi <= along_lo or span_lo >= along_hi:
            return
        touch = 1.0
        band = self._text_band(line)
        if band[1] <= across_lo - touch or band[0] >= across_hi + touch:
            return

        side = -1.0 if self.requested_offset < 0 else 1.0
        edge = across_lo if side < 0 else across_hi
        taken: list[tuple[float, float]] = []
        for ann in view.annotations:
            if ann is self or not isinstance(ann, LinearDimension):
                continue
            if ann.dim_type != self.dim_type or not ann.resolved:
                continue
            other = ann._line_geometry()
            if other is None or other[3] <= span_lo or other[2] >= span_hi:
                continue
            taken.append(ann._text_band(other[1]))
        target = edge + side * FIRST_DIM_OFFSET_MM
        for _ in range(20):
            lo, hi = self._text_band(target)
            if not any(lo < t_hi + touch and t_lo - touch < hi for t_lo, t_hi in taken):
                break
            target += side * DIM_STACK_STEP_MM
        self.offset = target - base

    def _jog_positions(self, lo: float, hi: float, axis: str) -> list[float]:
        """Positions of break jogs on a dimension line spanning ``lo``..``hi`` along ``axis``.

        Jogs sit where the view is actually broken; without view information (or if no break
        gap falls on the line) a single jog is drawn at the middle.
        """
        if not self.has_break:
            return []
        margin = _JOG_HALF_WIDTH_MM + self.arrow_size
        jogs: list[float] = []
        if self.view is not None:
            jogs = [g for g in self.view.break_gap_centers(axis) if lo + margin < g < hi - margin]
        return jogs or [(lo + hi) / 2.0]

    def _full_text(self, dist: float) -> str:
        disp_val = self.text if self.text is not None else format_dimension_value(dist)
        full_str = f"{self.prefix}{disp_val}{self.suffix}"
        if self.tolerance:
            full_str += f" {self.tolerance}"
        return _format_dim_display(full_str, reference=self.reference)

    def _text_overflows(self, dist: float, full_str: str) -> bool:
        """True when the text does not fit between the terminations of a non-narrow dim."""
        if dist < 2.0 * self.arrow_size + 4.0:
            return False
        return _estimate_text_width(full_str, self.font_size) + 2.0 > dist

    def _horiz_text_layout(
        self, left_x: float, right_x: float, full_str: str
    ) -> tuple[float, str, list[float], float | None]:
        dist = right_x - left_x
        if dist < (2.0 * self.arrow_size + 4.0):
            return (
                right_x + 6.0 if dist < 8.0 else (left_x + right_x) / 2.0,
                "start" if dist < 8.0 else "middle",
                [],
                None,
            )
        jogs = self._jog_positions(left_x, right_x, "X")
        text_w = _estimate_text_width(full_str, self.font_size)
        if not jogs and self._text_overflows(dist, full_str):
            return right_x + 1.5 + text_w / 2.0, "middle", jogs, right_x + text_w + 3.0
        return (
            _text_centre_clear_of_jogs(left_x, right_x, jogs, text_w, self.arrow_size),
            "middle",
            jogs,
            None,
        )

    def _vert_text_layout(
        self, top_y: float, bottom_y: float, full_str: str
    ) -> tuple[float, list[float], float | None]:
        dist = bottom_y - top_y
        is_narrow = dist < (2.0 * self.arrow_size + 4.0)
        jogs = [] if is_narrow else self._jog_positions(top_y, bottom_y, "Y")
        text_w = _estimate_text_width(full_str, self.font_size)
        if not is_narrow and not jogs and self._text_overflows(dist, full_str):
            return top_y - 1.5 - text_w / 2.0, jogs, top_y - text_w - 3.0
        if jogs:
            return (
                _text_centre_clear_of_jogs(top_y, bottom_y, jogs, text_w, self.arrow_size),
                jogs,
                None,
            )
        return (top_y + bottom_y) / 2.0, jogs, None

    def _aligned_text_layout(
        self, x1: float, y1: float, x2: float, y2: float
    ) -> tuple[float, float, float, float] | None:
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy)
        if length == 0.0:
            return None
        nx, ny = -dy / length, dx / length
        angle_deg = math.degrees(math.atan2(dy, dx))
        if angle_deg > 90.0 or angle_deg <= -90.0:
            angle_deg += 180.0
        text_off = _ted_line_offset(1.5, self.font_size, basic=self.basic, centered_y=self.basic)
        mid_x = (x1 + x2) / 2.0 + nx * (self.offset + text_off)
        mid_y = (y1 + y2) / 2.0 + ny * (self.offset + text_off)
        return mid_x, mid_y, angle_deg, length

    def bounding_box_2d(self) -> BBox2D:
        x1, y1 = self.start
        x2, y2 = self.end
        if self.dim_type == DimensionType.HORIZONTAL:
            dim_y = (y1 + y2) / 2.0 + self.offset
            left_x, right_x = min(x1, x2), max(x1, x2)
            dist = right_x - left_x
            full_str = self._full_text(dist)
            hi_x = right_x + (
                _estimate_text_width(full_str, self.font_size) + 3.0
                if not self.has_break and self._text_overflows(dist, full_str)
                else 0.0
            )
            base_bb: BBox2D = (left_x, dim_y - 3.5, hi_x, dim_y + 2.0)
            if not self.basic:
                return base_bb
            text_x, text_anchor, _, _ = self._horiz_text_layout(left_x, right_x, full_str)
            text_y = dim_y - _ted_line_offset(1.2, self.font_size, basic=True)
            return _union_ted_box(
                base_bb,
                text_x,
                text_y,
                full_str,
                self.font_size,
                basic=True,
                text_anchor=text_anchor,
            )
        if self.dim_type == DimensionType.VERTICAL:
            dim_x = (x1 + x2) / 2.0 + self.offset
            top_y, bottom_y = min(y1, y2), max(y1, y2)
            dist = bottom_y - top_y
            full_str = self._full_text(dist)
            lo_y = top_y - (
                _estimate_text_width(full_str, self.font_size) + 3.0
                if not self.has_break and self._text_overflows(dist, full_str)
                else 0.0
            )
            base_bb = (dim_x - 3.5, lo_y, dim_x + 2.0, bottom_y)
            if not self.basic:
                return base_bb
            mid_y, _, _ = self._vert_text_layout(top_y, bottom_y, full_str)
            text_x = dim_x - _ted_line_offset(1.4, self.font_size, basic=True, centered_y=True)
            return _union_ted_box(
                base_bb, text_x, mid_y, full_str, self.font_size, basic=True, rotate_deg=-90.0
            )
        base_bb = (min(x1, x2) - 2.0, min(y1, y2) - 2.0, max(x1, x2) + 2.0, max(y1, y2) + 2.0)
        if self.basic and (aligned := self._aligned_text_layout(x1, y1, x2, y2)) is not None:
            tx, ty, angle_deg, length = aligned
            return _union_ted_box(
                base_bb,
                tx,
                ty,
                self._full_text(length),
                self.font_size,
                basic=True,
                rotate_deg=angle_deg,
            )
        return base_bb

    def to_svg(self) -> str:
        if not self.resolved and self.target is not None:
            # Target could not be resolved to geometry: draw nothing rather than garbage.
            return ""
        x1, y1 = self.start
        x2, y2 = self.end
        ext_gap = 1.5
        ext_overshoot = 2.0

        if self.dim_type == DimensionType.HORIZONTAL:
            # Horizontal dimension across x1, x2
            left_x = min(x1, x2)
            right_x = max(x1, x2)
            base_y = (y1 + y2) / 2.0
            dim_y = base_y + self.offset
            dist = right_x - left_x

            full_str = self._full_text(dist)

            gap_dir = 1.0 if self.offset >= 0 else -1.0
            ext_y_start = base_y + gap_dir * ext_gap
            ext_y_end = dim_y + gap_dir * ext_overshoot

            text_x, text_anchor, jogs, run_end = self._horiz_text_layout(left_x, right_x, full_str)
            text_y = dim_y - _ted_line_offset(1.2, self.font_size, basic=self.basic)
            if dist < (2.0 * self.arrow_size + 4.0):
                arrow_elems = [
                    f'<line x1="{left_x - 5.0:.2f}" y1="{dim_y:.2f}" x2="{left_x:.2f}" y2="{dim_y:.2f}" class="dim-line" stroke-width="0.3"/>',
                    render_arrowhead(left_x, dim_y, 1.0, 0.0, length=self.arrow_size),
                    f'<line x1="{right_x:.2f}" y1="{dim_y:.2f}" x2="{right_x + 5.0:.2f}" y2="{dim_y:.2f}" class="dim-line" stroke-width="0.3"/>',
                    render_arrowhead(right_x, dim_y, -1.0, 0.0, length=self.arrow_size),
                ]
            else:
                arrow_elems = [
                    render_arrowhead(left_x, dim_y, -1.0, 0.0, length=self.arrow_size),
                    render_arrowhead(right_x, dim_y, 1.0, 0.0, length=self.arrow_size),
                ]
                if run_end is not None:
                    # ISO 129-1: text too long for the space goes on an extension of the
                    # dimension line beyond the right-hand termination.
                    arrow_elems.append(
                        f'<line x1="{right_x:.2f}" y1="{dim_y:.2f}" x2="{run_end:.2f}" y2="{dim_y:.2f}" class="dim-line" stroke-width="0.3"/>'
                    )

            # Dimension line
            if jogs:
                jw, jh = _JOG_HALF_WIDTH_MM, 2.5
                parts: list[str] = []
                seg_start = left_x
                for jog_x in jogs:
                    parts.append(
                        f'<line x1="{seg_start:.2f}" y1="{dim_y:.2f}" x2="{jog_x - jw:.2f}" y2="{dim_y:.2f}" class="dim-line" stroke-width="0.3"/>'
                        f'<polyline points="{jog_x - jw:.2f},{dim_y:.2f} {jog_x - jw / 3.0:.2f},{dim_y - jh:.2f} {jog_x + jw / 3.0:.2f},{dim_y + jh:.2f} {jog_x + jw:.2f},{dim_y:.2f}" class="dim-line break-jog" stroke-width="0.3" fill="none"/>'
                    )
                    seg_start = jog_x + jw
                parts.append(
                    f'<line x1="{seg_start:.2f}" y1="{dim_y:.2f}" x2="{right_x:.2f}" y2="{dim_y:.2f}" class="dim-line" stroke-width="0.3"/>'
                )
                dim_line_elem = "".join(parts)
            else:
                dim_line_elem = f'<line x1="{left_x:.2f}" y1="{dim_y:.2f}" x2="{right_x:.2f}" y2="{dim_y:.2f}" class="dim-line" stroke-width="0.3"/>'

            elements = [
                # Extension lines
                f'<line x1="{left_x:.2f}" y1="{ext_y_start:.2f}" x2="{left_x:.2f}" y2="{ext_y_end:.2f}" class="dim-line" stroke-width="0.25"/>',
                f'<line x1="{right_x:.2f}" y1="{ext_y_start:.2f}" x2="{right_x:.2f}" y2="{ext_y_end:.2f}" class="dim-line" stroke-width="0.25"/>',
                # Dimension line
                dim_line_elem,
                *arrow_elems,
                _dim_text_svg(
                    text_x,
                    text_y,
                    full_str,
                    self.font_size,
                    text_anchor=text_anchor,
                    basic=self.basic,
                ),
            ]
            return "".join(elements)

        elif self.dim_type == DimensionType.VERTICAL:
            # Vertical dimension across y1, y2
            top_y = min(y1, y2)
            bottom_y = max(y1, y2)
            base_x = (x1 + x2) / 2.0
            dim_x = base_x + self.offset
            dist = bottom_y - top_y

            full_str = self._full_text(dist)

            gap_dir = 1.0 if self.offset >= 0 else -1.0
            ext_x_start = base_x + gap_dir * ext_gap
            ext_x_end = dim_x + gap_dir * ext_overshoot

            mid_y, jogs, run_end = self._vert_text_layout(top_y, bottom_y, full_str)
            if dist < (2.0 * self.arrow_size + 4.0):
                arrow_elems = [
                    f'<line x1="{dim_x:.2f}" y1="{top_y - 5.0:.2f}" x2="{dim_x:.2f}" y2="{top_y:.2f}" class="dim-line" stroke-width="0.3"/>',
                    render_arrowhead(dim_x, top_y, 0.0, 1.0, length=self.arrow_size),
                    f'<line x1="{dim_x:.2f}" y1="{bottom_y:.2f}" x2="{dim_x:.2f}" y2="{bottom_y + 5.0:.2f}" class="dim-line" stroke-width="0.3"/>',
                    render_arrowhead(dim_x, bottom_y, 0.0, -1.0, length=self.arrow_size),
                ]
            else:
                arrow_elems = [
                    render_arrowhead(dim_x, top_y, 0.0, -1.0, length=self.arrow_size),
                    render_arrowhead(dim_x, bottom_y, 0.0, 1.0, length=self.arrow_size),
                ]
                if run_end is not None:
                    arrow_elems.append(
                        f'<line x1="{dim_x:.2f}" y1="{run_end:.2f}" x2="{dim_x:.2f}" y2="{top_y:.2f}" class="dim-line" stroke-width="0.3"/>'
                    )

            if jogs:
                jw, jh = 2.5, _JOG_HALF_WIDTH_MM
                v_parts: list[str] = []
                seg_start = top_y
                for jog_y in jogs:
                    v_parts.append(
                        f'<line x1="{dim_x:.2f}" y1="{seg_start:.2f}" x2="{dim_x:.2f}" y2="{jog_y - jh:.2f}" class="dim-line" stroke-width="0.3"/>'
                        f'<polyline points="{dim_x:.2f},{jog_y - jh:.2f} {dim_x - jw:.2f},{jog_y - jh / 3.0:.2f} {dim_x + jw:.2f},{jog_y + jh / 3.0:.2f} {dim_x:.2f},{jog_y + jh:.2f}" class="dim-line break-jog" stroke-width="0.3" fill="none"/>'
                    )
                    seg_start = jog_y + jh
                v_parts.append(
                    f'<line x1="{dim_x:.2f}" y1="{seg_start:.2f}" x2="{dim_x:.2f}" y2="{bottom_y:.2f}" class="dim-line" stroke-width="0.3"/>'
                )
                dim_line_elem = "".join(v_parts)
            else:
                dim_line_elem = f'<line x1="{dim_x:.2f}" y1="{top_y:.2f}" x2="{dim_x:.2f}" y2="{bottom_y:.2f}" class="dim-line" stroke-width="0.3"/>'

            text_x = dim_x - _ted_line_offset(
                1.4, self.font_size, basic=self.basic, centered_y=self.basic
            )
            elements = [
                # Extension lines
                f'<line x1="{ext_x_start:.2f}" y1="{top_y:.2f}" x2="{ext_x_end:.2f}" y2="{top_y:.2f}" class="dim-line" stroke-width="0.25"/>',
                f'<line x1="{ext_x_start:.2f}" y1="{bottom_y:.2f}" x2="{ext_x_end:.2f}" y2="{bottom_y:.2f}" class="dim-line" stroke-width="0.25"/>',
                # Dimension line
                dim_line_elem,
                *arrow_elems,
                # Rotated dimension text
                _dim_text_svg(
                    text_x, mid_y, full_str, self.font_size, rotate_deg=-90.0, basic=self.basic
                ),
            ]
            return "".join(elements)

        else:
            # General aligned dimension along arbitrary vector
            aligned = self._aligned_text_layout(x1, y1, x2, y2)
            if aligned is None:
                return ""
            text_x, text_y, angle_deg, length = aligned
            ux, uy = (x2 - x1) / length, (y2 - y1) / length
            nx, ny = -uy, ux

            dim_x1 = x1 + nx * self.offset
            dim_y1 = y1 + ny * self.offset
            dim_x2 = x2 + nx * self.offset
            dim_y2 = y2 + ny * self.offset

            full_str = self._full_text(length)

            gap_dir = 1.0 if self.offset >= 0 else -1.0
            ext1_start_x = x1 + nx * gap_dir * ext_gap
            ext1_start_y = y1 + ny * gap_dir * ext_gap
            ext1_end_x = dim_x1 + nx * gap_dir * ext_overshoot
            ext1_end_y = dim_y1 + ny * gap_dir * ext_overshoot

            ext2_start_x = x2 + nx * gap_dir * ext_gap
            ext2_start_y = y2 + ny * gap_dir * ext_gap
            ext2_end_x = dim_x2 + nx * gap_dir * ext_overshoot
            ext2_end_y = dim_y2 + ny * gap_dir * ext_overshoot

            elements = [
                # Extension lines
                f'<line x1="{ext1_start_x:.2f}" y1="{ext1_start_y:.2f}" x2="{ext1_end_x:.2f}" y2="{ext1_end_y:.2f}" class="dim-line" stroke-width="0.25"/>',
                f'<line x1="{ext2_start_x:.2f}" y1="{ext2_start_y:.2f}" x2="{ext2_end_x:.2f}" y2="{ext2_end_y:.2f}" class="dim-line" stroke-width="0.25"/>',
                # Dimension line
                f'<line x1="{dim_x1:.2f}" y1="{dim_y1:.2f}" x2="{dim_x2:.2f}" y2="{dim_y2:.2f}" class="dim-line" stroke-width="0.3"/>',
                # Arrowheads
                render_arrowhead(dim_x1, dim_y1, -ux, -uy, length=self.arrow_size),
                render_arrowhead(dim_x2, dim_y2, ux, uy, length=self.arrow_size),
                # Aligned text
                _dim_text_svg(
                    text_x, text_y, full_str, self.font_size, rotate_deg=angle_deg, basic=self.basic
                ),
            ]
            return "".join(elements)


class RadialDimension(Annotation):
    """Radius dimension (R) pointing to circular arc."""

    def __init__(
        self,
        target_or_center: Any = None,
        radius: float | None = None,
        angle_deg: float = 45.0,
        prefix: str = "",
        suffix: str = "",
        text: str | None = None,
        tolerance: str | Tolerance | None = None,
        shelf_length: float = 12.0,
        arrow_size: float = 2.5,
        font_size: float = 3.2,
        center: tuple[float, float] | None = None,
        nominal: float | None = None,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
        basic: bool = False,
        reference: bool = False,
    ):
        _validate_basic_reference(basic=basic, reference=reference)
        if target_or_center is None and anchor is not None:
            target_or_center = anchor

        self.angle_deg = angle_deg
        self.prefix = prefix
        self.suffix = suffix
        self.basic = basic
        self.reference = reference
        self.nominal = nominal
        self._explicit_text = text is not None or nominal is not None
        self._last_auto_text: str | None = None
        if text is None and nominal is not None:
            self.text: str | None = f"R{format_dimension_value(float(nominal))}"
        else:
            self.text = text
        self.tolerance = str(tolerance) if tolerance is not None else None
        self.shelf_length = shelf_length
        self.arrow_size = arrow_size
        self.font_size = font_size
        self.view = view
        self.target: Any = None
        self.resolved = False
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None

        if center is not None and radius is not None:
            self.center = (float(center[0]), float(center[1]))
            self.radius = float(radius)
            self.resolved = True
            self._explicit_coords = True
        elif (
            target_or_center is not None
            and radius is not None
            and not is_topological_entity(target_or_center)
            and isinstance(target_or_center, (tuple, list))
        ):
            self.center = (float(target_or_center[0]), float(target_or_center[1]))
            self.radius = float(radius)
            self.resolved = True
            self._explicit_coords = True
        else:
            self.center = (0.0, 0.0)
            self.radius = float(radius) if radius is not None else 0.0
            self.target = target_or_center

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
            if not self._explicit_text:
                self._last_auto_text = self.text
                self.text = None
            self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if not self.resolved and self.target is not None:
            from build123d_techdraw.annotations.resolver import resolve_circle_or_cylinder_to_sheet

            if not isinstance(self.target, (tuple, list)):
                self.target = ensure_anchor(self.target, view.shape) or self.target
            prev_text = self._last_auto_text

            try:
                paper_c, paper_r, model_r = resolve_circle_or_cylinder_to_sheet(self.target, view)
                self.center = paper_c
                self.radius = paper_r
                if self.text is None:
                    self.text = f"R{format_dimension_value(model_r)}"
            except TypeError:
                self.center = resolve_point_to_sheet(self.target, view)

            if isinstance(self.target, Anchor) and self.target.is_stale:
                self.anchor_stale = True
                self.stale_reason = self.target.stale_reason
                self.center = stale_point_to_sheet(self.target, view) or self.center
                stale_r = stale_radius_to_paper(self.target, view)
                if stale_r is not None:
                    self.radius = stale_r
                if prev_text is not None and not self._explicit_text:
                    self.text = prev_text
            else:
                self.anchor_stale = False
                self.stale_reason = None
            self.resolved = True
        elif not self.resolved and self.target is None:
            self.center = (view.center_x, view.center_y)
            self.resolved = True

        self._register(view)

    def _display_text(self) -> str:
        disp_val = self.text if self.text is not None else f"R{format_dimension_value(self.radius)}"
        full_str = f"{self.prefix}{disp_val}{self.suffix}"
        if self.tolerance:
            full_str += f" {self.tolerance}"
        return _format_dim_display(full_str, reference=self.reference)

    def _layout(
        self,
    ) -> tuple[float, float, float, float, float, float, float, float, float, str]:
        cx, cy = self.center
        rad = math.radians(self.angle_deg)
        ux = math.cos(rad)
        uy = -math.sin(rad)  # SVG y is inverted

        arc_x = cx + ux * self.radius
        arc_y = cy + uy * self.radius

        leader_len = 10.0
        elbow_x = arc_x + ux * leader_len
        elbow_y = arc_y + uy * leader_len

        shelf_dir = 1.0 if ux >= 0 else -1.0
        shelf_x = elbow_x + shelf_dir * self.shelf_length
        full_str = self._display_text()
        text_w = _estimate_text_width(full_str, self.font_size)
        extra_w = 2.0 * _ted_box_pad_x(self.font_size) if self.basic else 0.0
        far_x = elbow_x + shelf_dir * max(self.shelf_length, 2.0 + text_w + extra_w)
        text_anchor = "start" if shelf_dir > 0 else "end"
        text_x = elbow_x + (2.0 if shelf_dir > 0 else -2.0)
        return (arc_x, arc_y, elbow_x, elbow_y, shelf_x, far_x, text_x, ux, uy, text_anchor)

    def bounding_box_2d(self) -> BBox2D:
        arc_x, arc_y, elbow_x, elbow_y, _shelf_x, far_x, text_x, _ux, _uy, text_anchor = (
            self._layout()
        )
        xs = [arc_x, elbow_x, far_x]
        ys = [arc_y, elbow_y - 1.2 - self.font_size, elbow_y]
        text_y = elbow_y - _ted_line_offset(1.2, self.font_size, basic=self.basic)
        return _union_ted_box(
            (min(xs), min(ys), max(xs), max(ys)),
            text_x,
            text_y,
            self._display_text(),
            self.font_size,
            basic=self.basic,
            text_anchor=text_anchor,
        )

    def to_svg(self) -> str:
        arc_x, arc_y, elbow_x, elbow_y, shelf_x, _far_x, text_x, ux, uy, text_anchor = (
            self._layout()
        )
        text_y = elbow_y - _ted_line_offset(1.2, self.font_size, basic=self.basic)

        elements = [
            f'<polyline points="{arc_x:.2f},{arc_y:.2f} {elbow_x:.2f},{elbow_y:.2f} {shelf_x:.2f},{elbow_y:.2f}" class="dim-line" stroke-width="0.3" fill="none"/>',
            render_arrowhead(arc_x, arc_y, -ux, -uy, length=self.arrow_size),
            _dim_text_svg(
                text_x,
                text_y,
                self._display_text(),
                self.font_size,
                text_anchor=text_anchor,
                basic=self.basic,
            ),
        ]
        return f'<g class="radial-dim">{"".join(elements)}</g>'


class DiameterDimension(Annotation):
    """Diameter dimension (⌀) across full circle or with leader."""

    def __init__(
        self,
        target_or_center: Any = None,
        diameter: float | None = None,
        angle_deg: float = 45.0,
        prefix: str = "",
        suffix: str = "",
        text: str | None = None,
        tolerance: str | Tolerance | None = None,
        shelf_length: float = 12.0,
        arrow_size: float = 2.5,
        font_size: float = 3.2,
        center: tuple[float, float] | None = None,
        nominal: float | None = None,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
        basic: bool = False,
        reference: bool = False,
    ):
        _validate_basic_reference(basic=basic, reference=reference)
        if target_or_center is None and anchor is not None:
            target_or_center = anchor

        self.angle_deg = angle_deg
        self.prefix = prefix
        self.suffix = suffix
        self.basic = basic
        self.reference = reference
        self.nominal = nominal
        self._explicit_text = text is not None or nominal is not None
        self._last_auto_text: str | None = None
        if text is None and nominal is not None:
            self.text: str | None = f"⌀{format_dimension_value(float(nominal))}"
        else:
            self.text = text
        self.tolerance = str(tolerance) if tolerance is not None else None
        self.shelf_length = shelf_length
        self.arrow_size = arrow_size
        self.font_size = font_size
        self.view = view
        self.target: Any = None
        self.resolved = False
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None
        self._leader_cache: tuple[tuple[object, ...], float] | None = None
        self._contour_cache: tuple[tuple[object, ...], list[Segment2D]] | None = None
        self._placing_leader = False

        if center is not None and diameter is not None:
            self.center = (float(center[0]), float(center[1]))
            self.diameter = float(diameter)
            self.resolved = True
            self._explicit_coords = True
        elif (
            target_or_center is not None
            and diameter is not None
            and not is_topological_entity(target_or_center)
            and isinstance(target_or_center, (tuple, list))
        ):
            self.center = (float(target_or_center[0]), float(target_or_center[1]))
            self.diameter = float(diameter)
            self.resolved = True
            self._explicit_coords = True
        else:
            self.center = (0.0, 0.0)
            self.diameter = float(diameter) if diameter is not None else 0.0
            self.target = target_or_center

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
            if not self._explicit_text:
                self._last_auto_text = self.text
                self.text = None
            self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if not self.resolved and self.target is not None:
            from build123d_techdraw.annotations.resolver import resolve_circle_or_cylinder_to_sheet

            if not isinstance(self.target, (tuple, list)):
                self.target = ensure_anchor(self.target, view.shape) or self.target
            prev_text = self._last_auto_text

            try:
                paper_c, paper_r, model_r = resolve_circle_or_cylinder_to_sheet(self.target, view)
                self.center = paper_c
                self.diameter = 2.0 * paper_r
                if self.text is None:
                    self.text = f"⌀{format_dimension_value(2.0 * model_r)}"
            except TypeError:
                self.center = resolve_point_to_sheet(self.target, view)

            if isinstance(self.target, Anchor) and self.target.is_stale:
                self.anchor_stale = True
                self.stale_reason = self.target.stale_reason
                self.center = stale_point_to_sheet(self.target, view) or self.center
                stale_r = stale_radius_to_paper(self.target, view)
                if stale_r is not None:
                    self.diameter = 2.0 * stale_r
                if prev_text is not None and not self._explicit_text:
                    self.text = prev_text
            else:
                self.anchor_stale = False
                self.stale_reason = None
            self.resolved = True
        elif not self.resolved and self.target is None:
            self.center = (view.center_x, view.center_y)
            self.resolved = True

        self._register(view)

    _DEFAULT_LEADER_MM = 10.0
    _CLEARANCE_MM = 1.0

    def _display_text(self) -> str:
        disp_val = (
            self.text if self.text is not None else f"⌀{format_dimension_value(self.diameter)}"
        )
        full_str = f"{self.prefix}{disp_val}{self.suffix}"
        if self.tolerance:
            full_str += f" {self.tolerance}"
        return _format_dim_display(full_str, reference=self.reference)

    def _direction(self) -> tuple[float, float]:
        rad = math.radians(self.angle_deg)
        return (math.cos(rad), -math.sin(rad))

    def _landing(self, leader_len: float) -> tuple[float, float, float, BBox2D]:
        """Elbow point, shelf end X and the shelf + text box for a given leader length."""
        cx, cy = self.center
        ux, uy = self._direction()
        reach = self.diameter / 2.0 + leader_len
        elbow_x = cx + ux * reach
        elbow_y = cy + uy * reach
        shelf_dir = 1.0 if ux >= 0 else -1.0
        full_str = self._display_text()
        text_w = _estimate_text_width(full_str, self.font_size)
        extra_w = 2.0 * _ted_box_pad_x(self.font_size) if self.basic else 0.0
        far_x = elbow_x + shelf_dir * max(self.shelf_length, 2.0 + text_w + extra_w)
        box = _union_ted_box(
            (min(elbow_x, far_x), elbow_y - 1.2 - self.font_size, max(elbow_x, far_x), elbow_y),
            elbow_x + (2.0 if shelf_dir > 0 else -2.0),
            elbow_y - _ted_line_offset(1.2, self.font_size, basic=self.basic),
            full_str,
            self.font_size,
            basic=self.basic,
            text_anchor="start" if shelf_dir > 0 else "end",
        )
        shelf_x = elbow_x + shelf_dir * self.shelf_length
        return elbow_x, elbow_y, shelf_x, box

    def _obstacles(self, view: SheetView) -> tuple[list[Segment2D], list[BBox2D]]:
        """Drawn geometry (as segments) and other annotation boxes the landing must avoid."""
        key: tuple[object, ...] = (
            id(view.shape),
            view.center_x,
            view.center_y,
            view.scale,
            tuple((b.interval, b.gap) for b in view.breaks),
        )
        if self._contour_cache is None or self._contour_cache[0] != key:
            self._contour_cache = (key, _view_contour_segments(view))
        segments = list(self._contour_cache[1])
        boxes: list[BBox2D] = []
        for ann in view.annotations:
            if ann is self or isinstance(ann, DiameterDimension):
                continue
            if isinstance(ann, BoltCircle):
                segments.extend(_circle_segments(ann.center, ann.diameter / 2.0))
                continue
            bbox = ann.bounding_box_2d()
            if bbox is not None:
                boxes.append(bbox)
        return segments, boxes

    def _leader_length(self) -> float:
        """Leader length (mm, beyond the circle) that lands the shelf and text in clear space.

        The default short leader is kept when its text is clear of the view's geometry and of
        other annotations (a clear interior region). Otherwise the leader is extended along
        ``angle_deg`` until the landing is clear, at most to just outside the view outline.
        """
        view = self.view
        if view is None or self._placing_leader:
            return self._DEFAULT_LEADER_MM
        key: tuple[object, ...] = (
            self.center,
            self.diameter,
            self.angle_deg,
            self._display_text(),
            self.basic,
            view.center_x,
            view.center_y,
            view.scale,
            id(view.shape),
            len(view.annotations),
        )
        if self._leader_cache is not None and self._leader_cache[0] == key:
            return self._leader_cache[1]

        self._placing_leader = True
        try:
            cx, cy = self.center
            ux, uy = self._direction()
            # Distance along the ray at which it leaves the view's bounding box.
            exits = []
            if ux > 1e-9:
                exits.append((view.max_x - cx) / ux)
            elif ux < -1e-9:
                exits.append((view.min_x - cx) / ux)
            if uy > 1e-9:
                exits.append((view.max_y - cy) / uy)
            elif uy < -1e-9:
                exits.append((view.min_y - cy) / uy)
            exit_dist = max(0.0, min(exits)) if exits else 0.0
            max_len = max(
                self._DEFAULT_LEADER_MM,
                exit_dist - self.diameter / 2.0 + self.font_size + 1.2 + 2.0 * self._CLEARANCE_MM,
            )

            segments, boxes = self._obstacles(view)
            # Only obstacles near any candidate landing matter.
            reach_box = _union_boxes(
                self._landing(self._DEFAULT_LEADER_MM)[3], self._landing(max_len)[3]
            )
            near = [s for s in segments if _segment_hits_box(s, reach_box)]
            pad = self._CLEARANCE_MM

            def clear(length: float) -> bool:
                b = self._landing(length)[3]
                padded = (b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad)
                if any(_boxes_overlap(padded, other) for other in boxes):
                    return False
                return not any(_segment_hits_box(s, padded) for s in near)

            length = self._DEFAULT_LEADER_MM
            while length < max_len and not clear(length):
                length += 1.0
            length = min(length, max_len)
        finally:
            self._placing_leader = False
        self._leader_cache = (key, length)
        return length

    def bounding_box_2d(self) -> BBox2D:
        cx, cy = self.center
        ux, uy = self._direction()
        r = self.diameter / 2.0
        _, _, shelf_x, box = self._landing(self._leader_length())
        xs = [cx - ux * r, cx + ux * r, shelf_x, box[0], box[2]]
        ys = [cy - uy * r, cy + uy * r, box[1], box[3]]
        return (min(xs), min(ys), max(xs), max(ys))

    def to_svg(self) -> str:
        cx, cy = self.center
        radius = self.diameter / 2.0
        ux, uy = self._direction()

        p1_x = cx - ux * radius
        p1_y = cy - uy * radius
        p2_x = cx + ux * radius
        p2_y = cy + uy * radius

        elbow_x, elbow_y, shelf_x, _ = self._landing(self._leader_length())
        shelf_dir = 1.0 if ux >= 0 else -1.0
        full_str = self._display_text()

        text_anchor = "start" if shelf_dir > 0 else "end"
        text_x = elbow_x + (2.0 if shelf_dir > 0 else -2.0)
        text_y = elbow_y - _ted_line_offset(1.2, self.font_size, basic=self.basic)

        elements = [
            f'<line x1="{p1_x:.2f}" y1="{p1_y:.2f}" x2="{p2_x:.2f}" y2="{p2_y:.2f}" class="dim-line" stroke-width="0.3"/>',
            f'<polyline points="{p2_x:.2f},{p2_y:.2f} {elbow_x:.2f},{elbow_y:.2f} {shelf_x:.2f},{elbow_y:.2f}" class="dim-line" stroke-width="0.3" fill="none"/>',
            render_arrowhead(p1_x, p1_y, -ux, -uy, length=self.arrow_size),
            render_arrowhead(p2_x, p2_y, ux, uy, length=self.arrow_size),
            _dim_text_svg(
                text_x, text_y, full_str, self.font_size, text_anchor=text_anchor, basic=self.basic
            ),
        ]
        return f'<g class="diameter-dim">{"".join(elements)}</g>'


class HalfDiameterDimension(Annotation):
    """ISO 129-1 §5.2.3 diametral centerline half-dimension for turned/symmetrical parts.

    Draws a single witness/extension line and single arrowhead on one cylindrical contour,
    with the dimension line extending past the axis of symmetry (centerline) by
    ``past_centerline`` mm and carrying the full diameter value (``⌀D``).
    """

    def __init__(
        self,
        target: Any = None,
        axis_point: Any = None,
        diameter: float | None = None,
        orientation: str = "auto",
        side: str = "auto",
        offset: float = 0.0,
        dim_pos: float | None = None,
        past_centerline: float = 5.0,
        prefix: str = "⌀",
        suffix: str = "",
        text: str | None = None,
        tolerance: str | Tolerance | None = None,
        nominal: float | None = None,
        font_size: float = 3.2,
        arrow_size: float = 2.5,
        feature_point: tuple[float, float] | None = None,
        centerline_coord: float | None = None,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
        basic: bool = False,
        reference: bool = False,
    ):
        _validate_basic_reference(basic=basic, reference=reference)
        if target is None and anchor is not None:
            target = anchor

        self.orientation = orientation.lower()
        self.side = side.lower()
        self.offset = float(offset)
        self.dim_pos = float(dim_pos) if dim_pos is not None else None
        self.past_centerline = float(past_centerline)
        self.prefix = prefix
        self.suffix = suffix
        self.basic = basic
        self.reference = reference
        self.nominal = nominal
        self._explicit_diameter = diameter is not None
        self._explicit_text = text is not None or nominal is not None
        self._last_auto_text: str | None = None
        if text is not None:
            self.text: str | None = text
        elif nominal is not None:
            self.text = format_dimension_value(float(nominal))
        elif diameter is not None:
            self.text = format_dimension_value(float(diameter))
        else:
            self.text = None
        self.tolerance = str(tolerance) if tolerance is not None else None
        self.font_size = font_size
        self.arrow_size = arrow_size
        self.view = view
        self.target: Any = None
        self.axis_target: Any = axis_point
        self._explicit_centerline_coord: float | None = centerline_coord
        self.diameter: float = float(diameter) if diameter is not None else 0.0
        self.feature_point: tuple[float, float] = (0.0, 0.0)
        self.axis_coord: float = 0.0
        self.dim_coord: float = 0.0
        self.resolved_orientation: str = (
            "horizontal" if self.orientation == "horizontal" else "vertical"
        )
        self.resolved = False
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None

        if feature_point is not None and (centerline_coord is not None or axis_point is not None):
            fx, fy = float(feature_point[0]), float(feature_point[1])
            self._init_explicit_coords(fx, fy, centerline_coord, axis_point)
        elif (
            target is not None
            and not is_topological_entity(target)
            and isinstance(target, (tuple, list))
            and len(target) == 2
            and (centerline_coord is not None or axis_point is not None)
        ):
            fx, fy = float(target[0]), float(target[1])
            self._init_explicit_coords(fx, fy, centerline_coord, axis_point)
        else:
            self.target = target

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)
        else:
            target_sheet = CURRENT_SHEET.get()
            if target_sheet is not None and self not in target_sheet.annotations:
                target_sheet.annotations.append(self)

    def _init_explicit_coords(
        self,
        fx: float,
        fy: float,
        centerline_coord: float | None,
        axis_point: Any,
    ) -> None:
        self.feature_point = (fx, fy)
        is_horiz = self.orientation == "horizontal"
        idx = 0 if is_horiz else 1
        if centerline_coord is not None:
            ax_c = float(centerline_coord)
        elif isinstance(axis_point, (tuple, list)):
            ax_c = float(axis_point[idx])
        elif axis_point is not None:
            ax_c = float(axis_point)
        else:
            ax_c = 0.0
        self.resolved_orientation = "horizontal" if is_horiz else "vertical"
        self.axis_coord = ax_c
        self.dim_coord = (
            self.dim_pos if self.dim_pos is not None else ((fy if is_horiz else fx) + self.offset)
        )
        if self.text is None:
            paper_r = abs((fx - ax_c) if is_horiz else (fy - ax_c))
            self.diameter = 2.0 * paper_r
            self.text = format_dimension_value(self.diameter)
        self.resolved = True
        self._explicit_coords = True

    def _rebind_to_view(self, view: SheetView) -> None:
        if not self._explicit_coords:
            self.resolved = False
            if not self._explicit_text and not self._explicit_diameter:
                self._last_auto_text = self.text
                self.text = None
            self._attach_to_view(view)

    def _pick_side(self, view: SheetView, *, is_internal: bool, horizontal_axis: bool) -> str:
        if self.side != "auto":
            return self.side
        sec_half = view.section_half
        if horizontal_axis:
            if sec_half in ("top", "bottom"):
                if is_internal:
                    return sec_half
                return "bottom" if sec_half == "top" else "top"
            return "top"
        if sec_half in ("left", "right"):
            if is_internal:
                return sec_half
            return "left" if sec_half == "right" else "right"
        return "right"

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if not self.resolved and self.target is not None:
            import build123d as bd

            from build123d_techdraw.recognizers.features import _is_internal_cylinder

            v_shape = view.shape
            if not isinstance(self.target, (tuple, list)):
                self.target = ensure_anchor(self.target, v_shape) or self.target
            if self.axis_target is not None and not isinstance(
                self.axis_target, (int, float, tuple, list)
            ):
                self.axis_target = ensure_anchor(self.axis_target, v_shape) or self.axis_target

            prev_text = self._last_auto_text
            eff_target: Any = self.target
            if isinstance(self.target, Anchor):
                resolved_ent = self.target.resolve_entity(v_shape)
                if resolved_ent is None and self.target.is_stale:
                    resolved_ent = self.target.last_resolved_entity
                if resolved_ent is not None:
                    eff_target = resolved_ent

            resolved_geom = False
            if isinstance(eff_target, bd.Face) and eff_target.geom_type == bd.GeomType.CYLINDER:
                axis = eff_target.axis_of_rotation
                r_val = eff_target.radius
                if axis is not None and r_val is not None and float(r_val) > 0.0:
                    model_r = float(r_val)
                    paper_r = model_r * view.scale
                    is_int = _is_internal_cylinder(eff_target)

                    # Find axial span of cylindrical face along its revolution axis
                    ax_pos = axis.position
                    ax_dir = axis.direction.normalized()
                    t_vals: list[float] = []
                    for v in eff_target.vertices():
                        t_vals.append(float((bd.Vector(v.X, v.Y, v.Z) - ax_pos).dot(ax_dir)))
                    if t_vals:
                        t_min, t_max = min(t_vals), max(t_vals)
                    else:
                        t_min, t_max = -5.0, 5.0
                    p0_3d = ax_pos + ax_dir * t_min
                    p1_3d = ax_pos + ax_dir * t_max
                    s0 = view.to_sheet_3d(float(p0_3d.X), float(p0_3d.Y), float(p0_3d.Z))
                    s1 = view.to_sheet_3d(float(p1_3d.X), float(p1_3d.Y), float(p1_3d.Z))

                    if self.orientation == "auto":
                        horizontal_axis = abs(s1[0] - s0[0]) >= abs(s1[1] - s0[1])
                    else:
                        horizontal_axis = self.orientation == "vertical"

                    side = self._pick_side(
                        view, is_internal=is_int, horizontal_axis=horizontal_axis
                    )
                    if horizontal_axis:
                        self.resolved_orientation = "vertical"
                        ax_y = 0.5 * (s0[1] + s1[1])
                        x_lo, x_hi = min(s0[0], s1[0]), max(s0[0], s1[0])
                        edge_y = ax_y - paper_r if side == "top" else ax_y + paper_r
                        if self.dim_pos is not None:
                            dim_x = self.dim_pos
                            edge_x = x_lo if dim_x < x_lo else (x_hi if dim_x > x_hi else dim_x)
                        elif self.offset < 0.0:
                            edge_x = x_lo
                            dim_x = x_lo + self.offset
                        elif self.offset > 0.0:
                            edge_x = x_hi
                            dim_x = x_hi + self.offset
                        else:
                            edge_x = 0.5 * (x_lo + x_hi)
                            dim_x = edge_x
                        self.feature_point = (edge_x, edge_y)
                        self.axis_coord = ax_y
                        self.dim_coord = dim_x
                    else:
                        self.resolved_orientation = "horizontal"
                        ax_x = 0.5 * (s0[0] + s1[0])
                        y_lo, y_hi = min(s0[1], s1[1]), max(s0[1], s1[1])
                        edge_x = ax_x - paper_r if side == "left" else ax_x + paper_r
                        if self.dim_pos is not None:
                            dim_y = self.dim_pos
                            edge_y = y_lo if dim_y < y_lo else (y_hi if dim_y > y_hi else dim_y)
                        elif self.offset < 0.0:
                            edge_y = y_lo
                            dim_y = y_lo + self.offset
                        elif self.offset > 0.0:
                            edge_y = y_hi
                            dim_y = y_hi + self.offset
                        else:
                            edge_y = 0.5 * (y_lo + y_hi)
                            dim_y = edge_y
                        self.feature_point = (edge_x, edge_y)
                        self.axis_coord = ax_x
                        self.dim_coord = dim_y

                    if not self._explicit_diameter:
                        self.diameter = 2.0 * model_r
                    if self.text is None:
                        self.text = format_dimension_value(self.diameter)
                    resolved_geom = True

            elif isinstance(eff_target, bd.Edge) and eff_target.geom_type == bd.GeomType.CIRCLE:
                c = eff_target.arc_center
                model_r = float(eff_target.radius)
                paper_r = model_r * view.scale
                n = eff_target.normal()
                s0 = view.to_sheet_3d(float(c.X), float(c.Y), float(c.Z))
                s1 = view.to_sheet_3d(float(c.X + n.X), float(c.Y + n.Y), float(c.Z + n.Z))
                if self.orientation == "auto":
                    horizontal_axis = abs(s1[0] - s0[0]) >= abs(s1[1] - s0[1])
                else:
                    horizontal_axis = self.orientation == "vertical"
                side = self._pick_side(view, is_internal=False, horizontal_axis=horizontal_axis)
                if horizontal_axis:
                    self.resolved_orientation = "vertical"
                    edge_y = s0[1] - paper_r if side == "top" else s0[1] + paper_r
                    self.feature_point = (s0[0], edge_y)
                    self.axis_coord = s0[1]
                    self.dim_coord = (
                        self.dim_pos if self.dim_pos is not None else s0[0] + self.offset
                    )
                else:
                    self.resolved_orientation = "horizontal"
                    edge_x = s0[0] - paper_r if side == "left" else s0[0] + paper_r
                    self.feature_point = (edge_x, s0[1])
                    self.axis_coord = s0[0]
                    self.dim_coord = (
                        self.dim_pos if self.dim_pos is not None else s0[1] + self.offset
                    )
                if not self._explicit_diameter:
                    self.diameter = 2.0 * model_r
                if self.text is None:
                    self.text = format_dimension_value(self.diameter)
                resolved_geom = True

            if not resolved_geom:
                pt = resolve_point_to_sheet(self.target, view)
                self.feature_point = pt
                if self.axis_target is not None:
                    if isinstance(self.axis_target, (int, float)):
                        ax_pt = (float(self.axis_target), float(self.axis_target))
                    else:
                        ax_pt = resolve_point_to_sheet(self.axis_target, view)
                else:
                    ax_pt = (view.center_x, view.center_y)

                if self.orientation == "horizontal":
                    self.resolved_orientation = "horizontal"
                    self.axis_coord = (
                        float(self._explicit_centerline_coord)
                        if self._explicit_centerline_coord is not None
                        else ax_pt[0]
                    )
                    self.dim_coord = (
                        self.dim_pos if self.dim_pos is not None else pt[1] + self.offset
                    )
                    paper_r = abs(pt[0] - self.axis_coord)
                else:
                    self.resolved_orientation = "vertical"
                    self.axis_coord = (
                        float(self._explicit_centerline_coord)
                        if self._explicit_centerline_coord is not None
                        else ax_pt[1]
                    )
                    self.dim_coord = (
                        self.dim_pos if self.dim_pos is not None else pt[0] + self.offset
                    )
                    paper_r = abs(pt[1] - self.axis_coord)

                if not self._explicit_diameter:
                    self.diameter = 2.0 * paper_r / (view.scale if view.scale else 1.0)
                if self.text is None:
                    self.text = format_dimension_value(self.diameter)

            stale1 = isinstance(self.target, Anchor) and self.target.is_stale
            stale2 = isinstance(self.axis_target, Anchor) and self.axis_target.is_stale
            if stale1 or stale2:
                self.anchor_stale = True
                self.stale_reason = stale_reason_of(self.target, self.axis_target)
                if prev_text is not None and not self._explicit_text:
                    self.text = prev_text
            else:
                self.anchor_stale = False
                self.stale_reason = None
            self.resolved = True

        self._register(view)

    def _display_string(self) -> str:
        disp_val = self.text if self.text is not None else format_dimension_value(self.diameter)
        # Avoid doubling the diameter prefix when user passes e.g. text="⌀40"
        eff_prefix = "" if (self.prefix and disp_val.startswith(self.prefix)) else self.prefix
        full_str = f"{eff_prefix}{disp_val}{self.suffix}"
        if self.tolerance:
            full_str += f" {self.tolerance}"
        return _format_dim_display(full_str, reference=self.reference)

    def _line_span_1d(self) -> tuple[float, float, float]:
        """Return ``(edge_coord, end_coord, text_coord)`` along the measurement axis."""
        full_str = self._display_string()
        text_w = _estimate_text_width(full_str, self.font_size) + (
            2.0 * _ted_box_pad_x(self.font_size) if self.basic else 0.0
        )
        if self.resolved_orientation == "vertical":
            edge_c = self.feature_point[1]
        else:
            edge_c = self.feature_point[0]
        axis_c = self.axis_coord
        side_sign = -1.0 if edge_c < axis_c else 1.0
        radius_paper = abs(edge_c - axis_c)
        end_c = axis_c - side_sign * self.past_centerline

        # Feature-side span clear of the arrowhead
        arrow_base = edge_c - side_sign * self.arrow_size
        feature_clear = radius_paper - self.arrow_size
        if feature_clear >= text_w + 2.0:
            # Place text cleanly on the feature side, clear of the centerline dash-dot
            text_c = 0.5 * (arrow_base + axis_c)
        else:
            # Ensure the half-dimension line past the centerline accommodates the label cleanly
            min_total = self.arrow_size + text_w + 2.5
            cur_total = radius_paper + self.past_centerline
            if cur_total < min_total:
                end_c = edge_c - side_sign * min_total
            text_c = 0.5 * (arrow_base + end_c)
        return edge_c, end_c, text_c

    def bounding_box_2d(self) -> BBox2D:
        edge_c, end_c, text_c = self._line_span_1d()
        if self.resolved_orientation == "vertical":
            dim_x = self.dim_coord
            lo_y, hi_y = min(edge_c, end_c), max(edge_c, end_c)
            tx = dim_x - _ted_line_offset(
                1.4, self.font_size, basic=self.basic, centered_y=self.basic
            )
            return _union_ted_box(
                (dim_x - 4.5, lo_y - 1.0, dim_x + 2.0, hi_y + 1.0),
                tx,
                text_c,
                self._display_string(),
                self.font_size,
                basic=self.basic,
                rotate_deg=-90.0,
            )
        dim_y = self.dim_coord
        lo_x, hi_x = min(edge_c, end_c), max(edge_c, end_c)
        ty = dim_y - _ted_line_offset(1.2, self.font_size, basic=self.basic)
        return _union_ted_box(
            (lo_x - 1.0, dim_y - 4.5, hi_x + 1.0, dim_y + 2.0),
            text_c,
            ty,
            self._display_string(),
            self.font_size,
            basic=self.basic,
        )

    def to_svg(self) -> str:
        if not self.resolved and self.target is not None:
            return ""
        full_str = self._display_string()
        edge_c, end_c, text_c = self._line_span_1d()
        ext_gap = 1.5
        ext_overshoot = 2.0
        elements: list[str] = []

        if self.resolved_orientation == "vertical":
            edge_x, edge_y = self.feature_point[0], edge_c
            dim_x = self.dim_coord
            side_sign = -1.0 if edge_y < self.axis_coord else 1.0

            # Single witness / extension line when dimension line is offset from feature edge
            if abs(dim_x - edge_x) > ext_gap:
                ext_dir = 1.0 if dim_x >= edge_x else -1.0
                ext_x1 = edge_x + ext_dir * ext_gap
                ext_x2 = dim_x + ext_dir * ext_overshoot
                elements.append(
                    f'<line x1="{ext_x1:.2f}" y1="{edge_y:.2f}" x2="{ext_x2:.2f}" y2="{edge_y:.2f}" '
                    f'class="dim-line" stroke-width="0.25"/>'
                )

            # Half-dimension line crossing axis of symmetry
            elements.append(
                f'<line x1="{dim_x:.2f}" y1="{edge_y:.2f}" x2="{dim_x:.2f}" y2="{end_c:.2f}" '
                f'class="dim-line" stroke-width="0.3"/>'
            )
            # Single arrowhead at the feature contour
            elements.append(render_arrowhead(dim_x, edge_y, 0.0, side_sign, length=self.arrow_size))
            # ISO 3098 aligned text reading from the right
            tx = dim_x - _ted_line_offset(
                1.4, self.font_size, basic=self.basic, centered_y=self.basic
            )
            elements.append(
                _dim_text_svg(
                    tx, text_c, full_str, self.font_size, rotate_deg=-90.0, basic=self.basic
                )
            )
        else:
            edge_x, edge_y = edge_c, self.feature_point[1]
            dim_y = self.dim_coord
            side_sign = -1.0 if edge_x < self.axis_coord else 1.0

            # Single witness / extension line when dimension line is offset from feature edge
            if abs(dim_y - edge_y) > ext_gap:
                ext_dir = 1.0 if dim_y >= edge_y else -1.0
                ext_y1 = edge_y + ext_dir * ext_gap
                ext_y2 = dim_y + ext_dir * ext_overshoot
                elements.append(
                    f'<line x1="{edge_x:.2f}" y1="{ext_y1:.2f}" x2="{edge_x:.2f}" y2="{ext_y2:.2f}" '
                    f'class="dim-line" stroke-width="0.25"/>'
                )

            # Half-dimension line crossing axis of symmetry
            elements.append(
                f'<line x1="{edge_x:.2f}" y1="{dim_y:.2f}" x2="{end_c:.2f}" y2="{dim_y:.2f}" '
                f'class="dim-line" stroke-width="0.3"/>'
            )
            # Single arrowhead at the feature contour
            elements.append(render_arrowhead(edge_x, dim_y, side_sign, 0.0, length=self.arrow_size))
            # ISO 3098 upright text above dimension line
            ty = dim_y - _ted_line_offset(1.2, self.font_size, basic=self.basic)
            elements.append(_dim_text_svg(text_c, ty, full_str, self.font_size, basic=self.basic))

        return f'<g class="half-diameter-dim">{"".join(elements)}</g>'


class AngularDimension(Annotation):
    """ISO 129 compliant angular dimension measuring angles between edges, faces, or rays."""

    def __init__(
        self,
        target1: Any = None,
        target2: Any = None,
        radius: float = 20.0,
        text: str | None = None,
        tolerance: str | Tolerance | None = None,
        prefix: str = "",
        suffix: str = "°",
        arrow_size: float = 2.5,
        font_size: float = 3.2,
        apex: tuple[float, float] | None = None,
        start_angle_deg: float | None = None,
        end_angle_deg: float | None = None,
        nominal: float | None = None,
        view: SheetView | None = None,
        *,
        anchor1: Any = None,
        anchor2: Any = None,
        basic: bool = False,
        reference: bool = False,
    ):
        _validate_basic_reference(basic=basic, reference=reference)
        if target1 is None and anchor1 is not None:
            target1 = anchor1
        if target2 is None and anchor2 is not None:
            target2 = anchor2

        self.radius = radius
        self.prefix = prefix
        self.suffix = suffix
        self.basic = basic
        self.reference = reference
        self.arrow_size = arrow_size
        self.font_size = font_size
        self.tolerance = str(tolerance) if tolerance is not None else None
        self.view = view
        self.target1 = target1
        self.target2 = target2
        self._explicit_text = text is not None or nominal is not None
        self._last_auto_text: str | None = None
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None

        if text is not None:
            self.text: str | None = text
        elif nominal is not None:
            self.text = f"{format_dimension_value(float(nominal))}{suffix}"
        else:
            self.text = None

        if apex is not None and start_angle_deg is not None and end_angle_deg is not None:
            self.apex = (float(apex[0]), float(apex[1]))
            self.start_angle_deg = float(start_angle_deg)
            self.end_angle_deg = float(end_angle_deg)
            self.resolved = True
            self._explicit_coords = True
        else:
            self.apex = (0.0, 0.0)
            self.start_angle_deg = 0.0
            self.end_angle_deg = 90.0
            self.resolved = False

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
            if not self._explicit_text:
                self._last_auto_text = self.text
                self.text = None
            self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if not self.resolved and self.target1 is not None and self.target2 is not None:
            from build123d_techdraw.annotations.resolver import resolve_angle_to_sheet

            v_shape = view.shape
            self.target1 = ensure_anchor(self.target1, v_shape) or self.target1
            self.target2 = ensure_anchor(self.target2, v_shape) or self.target2

            prev_text = self._last_auto_text

            ap, a1, a2, angle_val = resolve_angle_to_sheet(self.target1, self.target2, view)

            stale1 = isinstance(self.target1, Anchor) and self.target1.is_stale
            stale2 = isinstance(self.target2, Anchor) and self.target2.is_stale
            if stale1 or stale2:
                self.anchor_stale = True
                self.stale_reason = stale_reason_of(self.target1, self.target2)
                if prev_text is not None and not self._explicit_text:
                    self.text = prev_text
            else:
                self.anchor_stale = False
                self.stale_reason = None

            self.apex = ap
            self.start_angle_deg = a1
            self.end_angle_deg = a2
            if self.text is None:
                self.text = f"{format_dimension_value(angle_val)}{self.suffix}"
            self.resolved = True
        elif not self.resolved:
            self.apex = (view.center_x, view.center_y)
            self.resolved = True

        self._register(view)

    def _display_text(self, diff: float) -> str:
        disp_val = (
            self.text if self.text is not None else f"{format_dimension_value(diff)}{self.suffix}"
        )
        full_str = f"{self.prefix}{disp_val}"
        if self.tolerance:
            full_str += f" {self.tolerance}"
        return _format_dim_display(full_str, reference=self.reference)

    def bounding_box_2d(self) -> BBox2D:
        cx, cy = self.apex
        r = self.radius
        a1 = self.start_angle_deg % 360.0
        a2 = self.end_angle_deg % 360.0
        diff = (a2 - a1) % 360.0
        rad1 = math.radians(a1)
        rad2 = math.radians(a2)

        ext1_x = cx + (r + 2.0) * math.cos(rad1)
        ext1_y = cy - (r + 2.0) * math.sin(rad1)
        ext2_x = cx + (r + 2.0) * math.cos(rad2)
        ext2_y = cy - (r + 2.0) * math.sin(rad2)

        xs = [cx, ext1_x, ext2_x]
        ys = [cy, ext1_y, ext2_y]
        for card in (0.0, 90.0, 180.0, 270.0):
            if ((card - a1) % 360.0) <= diff + 1e-9:
                crad = math.radians(card)
                xs.append(cx + r * math.cos(crad))
                ys.append(cy - r * math.sin(crad))

        mid_rad = math.radians((a1 + diff / 2.0) % 360.0)
        text_r = r + 3.0
        text_x = cx + text_r * math.cos(mid_rad)
        text_y = cy - text_r * math.sin(mid_rad)
        full_str = self._display_text(diff)
        text_w = _estimate_text_width(full_str, self.font_size)
        xs.extend((text_x - text_w / 2.0, text_x + text_w / 2.0))
        ys.extend((text_y - self.font_size, text_y + 0.5))
        return _union_ted_box(
            (min(xs), min(ys), max(xs), max(ys)),
            text_x,
            text_y,
            full_str,
            self.font_size,
            basic=self.basic,
        )

    def to_svg(self) -> str:
        cx, cy = self.apex
        r = self.radius
        a1 = self.start_angle_deg % 360.0
        a2 = self.end_angle_deg % 360.0
        diff = (a2 - a1) % 360.0

        rad1 = math.radians(a1)
        rad2 = math.radians(a2)

        # SVG y is downwards, math angles go CCW
        p1_x = cx + r * math.cos(rad1)
        p1_y = cy - r * math.sin(rad1)
        p2_x = cx + r * math.cos(rad2)
        p2_y = cy - r * math.sin(rad2)

        large_arc = 1 if diff > 180.0 else 0
        # In SVG y-down, moving CCW uses sweep-flag = 0
        arc_d = f"M {p1_x:.2f} {p1_y:.2f} A {r:.2f} {r:.2f} 0 {large_arc} 0 {p2_x:.2f} {p2_y:.2f}"

        # Tangent vectors
        # Tangent along CCW direction at a1: (-sin(a1), -cos(a1) in svg)
        t1_x = -math.sin(rad1)
        t1_y = -math.cos(rad1)
        # Tangent along CW direction at a2 (pointing into the arc from p2): (sin(a2), cos(a2) in svg)
        t2_x = math.sin(rad2)
        t2_y = math.cos(rad2)

        # Extension lines from apex out to arc
        ext1_x = cx + (r + 2.0) * math.cos(rad1)
        ext1_y = cy - (r + 2.0) * math.sin(rad1)
        ext2_x = cx + (r + 2.0) * math.cos(rad2)
        ext2_y = cy - (r + 2.0) * math.sin(rad2)

        # Mid angle for label
        mid_rad = math.radians((a1 + diff / 2.0) % 360.0)
        text_r = r + 3.0
        text_x = cx + text_r * math.cos(mid_rad)
        text_y = cy - text_r * math.sin(mid_rad)

        full_str = self._display_text(diff)

        elements = [
            f'<line x1="{cx:.2f}" y1="{cy:.2f}" x2="{ext1_x:.2f}" y2="{ext1_y:.2f}" class="dim-line" stroke-width="0.25"/>',
            f'<line x1="{cx:.2f}" y1="{cy:.2f}" x2="{ext2_x:.2f}" y2="{ext2_y:.2f}" class="dim-line" stroke-width="0.25"/>',
            f'<path d="{arc_d}" class="dim-line" stroke-width="0.3" fill="none"/>',
            render_arrowhead(p1_x, p1_y, -t1_x, -t1_y, length=self.arrow_size),
            render_arrowhead(p2_x, p2_y, -t2_x, -t2_y, length=self.arrow_size),
            _dim_text_svg(text_x, text_y, full_str, self.font_size, basic=self.basic),
        ]
        return f'<g class="angular-dim">{"".join(elements)}</g>'


class OrdinateDimension(Annotation):
    """Single ordinate dimension point with extension line, jog, and coordinate text."""

    def __init__(
        self,
        target: Any = None,
        datum_coord: float = 0.0,
        direction: str = "horizontal",
        jog: float = 0.0,
        extension_length: float = 12.0,
        font_size: float = 3.2,
        prefix: str = "",
        suffix: str = "",
        view: SheetView | None = None,
        *,
        anchor: Any = None,
        group: OrdinateDimensionGroup | None = None,
        basic: bool = False,
        reference: bool = False,
    ):
        _validate_basic_reference(basic=basic, reference=reference)
        if target is None and anchor is not None:
            target = anchor

        self.datum_coord = datum_coord
        # When owned by a group, ``datum_coord`` is re-derived from the group's datum on every
        # attach/rebind so it always matches the view's current placement and scale.
        self.group = group
        self.direction = direction.lower()
        self.jog = jog
        self.extension_length = extension_length
        self.font_size = font_size
        self.prefix = prefix
        self.suffix = suffix
        self.basic = basic
        self.reference = reference
        self.view = view
        self.target = target
        self.point = (0.0, 0.0)
        self.resolved = False
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None

        if (
            isinstance(target, (tuple, list))
            and len(target) == 2
            and not is_topological_entity(target)
        ):
            self.point = (float(target[0]), float(target[1]))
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
        self.anchor_stale = False
        self.stale_reason = None
        if self.group is not None:
            self.datum_coord = self.group._datum_coord(view)
        if not self.resolved and self.target is None and self.group is not None:
            # Group's own datum (0) ordinate when the datum is the view's lower-left corner.
            self.point = self.group.datum_point
            self.resolved = True
        if not self.resolved and self.target is not None:
            if not isinstance(self.target, (tuple, list)):
                self.target = ensure_anchor(self.target, view.shape) or self.target
            self.point = resolve_point_to_sheet(self.target, view)
            if isinstance(self.target, Anchor) and self.target.is_stale:
                self.anchor_stale = True
                self.stale_reason = self.target.stale_reason
                self.point = stale_point_to_sheet(self.target, view) or self.point
            self.resolved = True
        if (
            not self.anchor_stale
            and self.group is not None
            and isinstance(self.group.datum_target, Anchor)
            and self.group.datum_target.is_stale
        ):
            self.anchor_stale = True
            self.stale_reason = self.group.datum_target.stale_reason

        self._register(view)

    def _display_string(self) -> str:
        px, py = self.point
        scale = self.view.scale if self.view and self.view.scale else 1.0
        coord = px if self.direction == "horizontal" else py
        coord_val = abs(coord - self.datum_coord) / scale
        return _format_dim_display(
            f"{self.prefix}{format_dimension_value(coord_val)}{self.suffix}",
            reference=self.reference,
        )

    def bounding_box_2d(self) -> BBox2D:
        px, py = self.point
        disp_str = self._display_string()
        text_w = _estimate_text_width(disp_str, self.font_size)
        if self.direction == "horizontal":
            end_y = py - self.extension_length
            text_x = px + self.jog
            text_y = end_y - _ted_line_offset(1.2, self.font_size, basic=self.basic)
            xs = [px, text_x - text_w / 2.0, text_x + text_w / 2.0]
            ys = [py, end_y, text_y - self.font_size, text_y + 0.5]
            return _union_ted_box(
                (min(xs), min(ys), max(xs), max(ys)),
                text_x,
                text_y,
                disp_str,
                self.font_size,
                basic=self.basic,
            )
        end_x = px - self.extension_length
        text_y = py + self.jog
        x_off = (
            max(1.5, _ted_box_pad_x(self.font_size) + _TED_BOX_LINE_GAP_MM) if self.basic else 1.5
        )
        text_x = end_x - x_off
        xs = [px, end_x, text_x - text_w, text_x]
        ys = [py, text_y + 1.0 - self.font_size, text_y + 1.5]
        return _union_ted_box(
            (min(xs), min(ys), max(xs), max(ys)),
            text_x,
            text_y + 1.0,
            disp_str,
            self.font_size,
            basic=self.basic,
            text_anchor="end",
        )

    def to_svg(self) -> str:
        px, py = self.point
        disp_str = self._display_string()
        if self.direction == "horizontal":
            end_y = py - self.extension_length
            if self.jog != 0.0:
                mid_y = (py + end_y) / 2.0
                pts = f"{px:.2f},{py:.2f} {px:.2f},{mid_y:.2f} {px + self.jog:.2f},{mid_y:.2f} {px + self.jog:.2f},{end_y:.2f}"
                text_x = px + self.jog
            else:
                pts = f"{px:.2f},{py:.2f} {px:.2f},{end_y:.2f}"
                text_x = px
            text_y = end_y - _ted_line_offset(1.2, self.font_size, basic=self.basic)
            text_svg = _dim_text_svg(text_x, text_y, disp_str, self.font_size, basic=self.basic)
            return f"""<g class="ordinate-dim">
                <polyline points="{pts}" class="dim-line" stroke-width="0.25" fill="none"/>
                {text_svg}
            </g>"""
        end_x = px - self.extension_length
        if self.jog != 0.0:
            mid_x = (px + end_x) / 2.0
            pts = f"{px:.2f},{py:.2f} {mid_x:.2f},{py:.2f} {mid_x:.2f},{py + self.jog:.2f} {end_x:.2f},{py + self.jog:.2f}"
            text_y = py + self.jog
        else:
            pts = f"{px:.2f},{py:.2f} {end_x:.2f},{py:.2f}"
            text_y = py
        x_off = (
            max(1.5, _ted_box_pad_x(self.font_size) + _TED_BOX_LINE_GAP_MM) if self.basic else 1.5
        )
        text_svg = _dim_text_svg(
            end_x - x_off,
            text_y + 1.0,
            disp_str,
            self.font_size,
            text_anchor="end",
            basic=self.basic,
        )
        return f"""<g class="ordinate-dim">
            <polyline points="{pts}" class="dim-line" stroke-width="0.25" fill="none"/>
            {text_svg}
        </g>"""


class OrdinateDimensionGroup(Annotation):
    """Collection of ordinate dimensions sharing a common datum origin (0)."""

    def __init__(
        self,
        datum_target: Any = None,
        direction: str = "horizontal",
        extension_length: float = 14.0,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
    ):
        if datum_target is None and anchor is not None:
            datum_target = anchor
        self.datum_target = datum_target
        self.direction = direction.lower()
        self.extension_length = extension_length
        self.view = view
        self.ordinates: list[OrdinateDimension] = []
        self.datum_point = (0.0, 0.0)

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)

    def _resolve_datum(self, view: SheetView) -> tuple[float, float]:
        """Re-resolve the datum against ``view`` as it is now and cache it in ``datum_point``."""
        self.view = view
        if self.datum_target is not None:
            if not isinstance(self.datum_target, (tuple, list)):
                self.datum_target = (
                    ensure_anchor(self.datum_target, view.shape) or self.datum_target
                )
            self.datum_point = resolve_point_to_sheet(self.datum_target, view)
            if isinstance(self.datum_target, Anchor) and self.datum_target.is_stale:
                self.datum_point = stale_point_to_sheet(self.datum_target, view) or self.datum_point
        else:
            self.datum_point = (view.min_x, view.min_y)
        return self.datum_point

    def _datum_coord(self, view: SheetView) -> float:
        """Sheet-space datum coordinate along this group's measuring axis for ``view``."""
        dp = self._resolve_datum(view)
        return dp[0] if self.direction == "horizontal" else dp[1]

    def _rebind_to_view(self, view: SheetView) -> None:
        # The group itself is not registered on the view; its ordinates are, and each one
        # re-derives its datum from this group when the view re-binds it. This method only
        # exists for callers that re-bind a detached group explicitly.
        for ord_dim in self.ordinates:
            ord_dim._rebind_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self._resolve_datum(view)
        # Add datum 0 ordinate (target None -> follows the view's lower-left corner)
        self.add_ordinate(self.datum_target)

    def add_ordinate(self, target: Any, jog: float = 0.0) -> OrdinateDimension:
        datum_c = self.datum_point[0] if self.direction == "horizontal" else self.datum_point[1]
        dim = OrdinateDimension(
            target=target,
            datum_coord=datum_c,
            direction=self.direction,
            jog=jog,
            extension_length=self.extension_length,
            view=self.view,
            group=self,
        )
        self.ordinates.append(dim)
        return dim

    def to_svg(self) -> str:
        return "".join(o.to_svg() for o in self.ordinates)


class OrdinateDimensionSet(Annotation):
    """A set of datum ordinate dimensions along an axis (X or Y) with auto-jogging for tightly-spaced values."""

    def __init__(
        self,
        datum_origin: tuple[float, float] | Any = (0.0, 0.0),
        direction: str = "X",
        coordinates: list[float] | list[Any] | None = None,
        baseline_offset: float = -16.0,
        jog: bool = True,
        font_size: float = 3.2,
        prefix: str = "",
        suffix: str = "",
        view: SheetView | None = None,
        *,
        anchor: Any = None,
        basic: bool = False,
        reference: bool = False,
    ):
        _validate_basic_reference(basic=basic, reference=reference)
        if anchor is not None:
            datum_origin = anchor
        self.datum_origin = datum_origin
        self.direction = direction.upper()
        self.coordinates = list(coordinates) if coordinates is not None else [0.0]
        self.baseline_offset = baseline_offset
        self.jog = jog
        self.font_size = font_size
        self.prefix = prefix
        self.suffix = suffix
        self.basic = basic
        self.reference = reference
        self.view = view
        self.datum_sheet: tuple[float, float] = (0.0, 0.0)
        self.resolved = False

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)
        else:
            target_sheet = CURRENT_SHEET.get()
            if target_sheet is not None and self not in target_sheet.annotations:
                target_sheet.annotations.append(self)

    def _rebind_to_view(self, view: SheetView) -> None:
        self.resolved = False
        self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        self.anchor_stale = False
        self.stale_reason = None
        if is_topological_entity(self.datum_origin):
            self.datum_origin = ensure_anchor(self.datum_origin, view.shape) or self.datum_origin
            self.datum_sheet = resolve_point_to_sheet(self.datum_origin, view)
            if isinstance(self.datum_origin, Anchor) and self.datum_origin.is_stale:
                self.anchor_stale = True
                self.stale_reason = self.datum_origin.stale_reason
                self.datum_sheet = stale_point_to_sheet(self.datum_origin, view) or self.datum_sheet
        elif isinstance(self.datum_origin, (tuple, list)):
            if len(self.datum_origin) == 3:
                self.datum_sheet = view.to_sheet_3d(*self.datum_origin)
            else:
                self.datum_sheet = view.to_sheet_coords(
                    float(self.datum_origin[0]), float(self.datum_origin[1])
                )
        else:
            self.datum_sheet = (view.min_x, view.min_y)

        self._register(view)
        self.resolved = True

    def _layout_entries(
        self,
    ) -> tuple[bool, float, float, list[tuple[float, float, str]]] | None:
        if (not self.view and not self.datum_sheet) or not self.coordinates:
            return None

        scale = self.view.scale if self.view and self.view.scale else 1.0
        is_x = self.direction in ("X", "HORIZONTAL")

        sorted_coords = sorted(
            self.coordinates,
            key=lambda c: float(c) if isinstance(c, (int, float)) else 0.0,
        )

        # A coordinate datum is mapped through the view (honours view breaks). A topological
        # datum (``Anchor``) only has a resolved sheet point, so offset linearly from that.
        view = self.view
        datum = self.datum_origin
        model_datum = datum if isinstance(datum, (tuple, list)) else None
        paper_locs: list[float] = []
        for c in sorted_coords:
            val = float(c) if isinstance(c, (int, float)) else 0.0
            if is_x:
                p_coord = (
                    view.to_sheet_x(float(model_datum[0]) + val)
                    if view and model_datum is not None
                    else (self.datum_sheet[0] + val * scale)
                )
            else:
                p_coord = (
                    view.to_sheet_y(float(model_datum[1]) + val)
                    if view and model_datum is not None
                    else (self.datum_sheet[1] - val * scale)
                )
            paper_locs.append(p_coord)

        jog_offsets: list[float] = [0.0] * len(sorted_coords)
        if self.jog:
            for i in range(1, len(sorted_coords)):
                gap = abs(paper_locs[i] - paper_locs[i - 1])
                if gap < 5.0:
                    jog_dir = 1.0 if (i % 2 == 1) else -1.0
                    jog_offsets[i] = jog_dir * max(3.5, 6.0 - gap)

        feature_baseline = (
            (self.view.min_y if self.baseline_offset < 0 else self.view.max_y)
            if (self.view and is_x)
            else (
                (self.view.min_x if self.baseline_offset < 0 else self.view.max_x)
                if (self.view and not is_x)
                else (self.datum_sheet[1] if is_x else self.datum_sheet[0])
            )
        )
        baseline_pos = feature_baseline + self.baseline_offset

        entries: list[tuple[float, float, str]] = []
        for i, c in enumerate(sorted_coords):
            val = float(c) if isinstance(c, (int, float)) else 0.0
            disp_str = "0" if abs(val) < 1e-4 else format_dimension_value(val)
            full_str = _format_dim_display(
                f"{self.prefix}{disp_str}{self.suffix}", reference=self.reference
            )
            entries.append((paper_locs[i], jog_offsets[i], full_str))
        return (is_x, feature_baseline, baseline_pos, entries)

    def _entry_text_pos(
        self, is_x: bool, baseline_pos: float, p_loc: float, jog: float
    ) -> tuple[float, float, str]:
        if is_x:
            y_off = (
                -_ted_line_offset(1.2, self.font_size, basic=self.basic)
                if self.baseline_offset < 0
                else (
                    max(3.0, _TED_BOX_TOP_FACTOR * self.font_size + _TED_BOX_LINE_GAP_MM)
                    if self.basic
                    else 3.0
                )
            )
            return p_loc + jog, baseline_pos + y_off, "middle"
        x_off = (
            max(1.5, _ted_box_pad_x(self.font_size) + _TED_BOX_LINE_GAP_MM) if self.basic else 1.5
        )
        if self.baseline_offset < 0:
            return baseline_pos - x_off, p_loc + jog + 1.0, "end"
        return baseline_pos + x_off, p_loc + jog + 1.0, "start"

    def bounding_box_2d(self) -> BBox2D | None:
        layout = self._layout_entries()
        if layout is None:
            return None
        is_x, feature_baseline, baseline_pos, entries = layout
        bb: BBox2D | None = None
        for p_loc, jog, full_str in entries:
            text_w = _estimate_text_width(full_str, self.font_size)
            text_x, text_y, anchor = self._entry_text_pos(is_x, baseline_pos, p_loc, jog)
            xs: tuple[float, ...]
            ys: tuple[float, ...]
            if is_x:
                xs = (p_loc, text_x - text_w / 2.0, text_x + text_w / 2.0)
                ys = (feature_baseline, baseline_pos, text_y - self.font_size, text_y + 0.5)
            else:
                xs = (
                    (feature_baseline, baseline_pos, text_x - text_w, text_x)
                    if anchor == "end"
                    else (feature_baseline, baseline_pos, text_x, text_x + text_w)
                )
                ys = (p_loc, text_y - self.font_size, text_y + 0.5)
            item_bb = _union_ted_box(
                (min(xs), min(ys), max(xs), max(ys)),
                text_x,
                text_y,
                full_str,
                self.font_size,
                basic=self.basic,
                text_anchor=anchor,
            )
            bb = item_bb if bb is None else _union_boxes(bb, item_bb)
        return bb

    def to_svg(self) -> str:
        layout = self._layout_entries()
        if layout is None:
            return ""

        is_x, feature_baseline, baseline_pos, entries = layout
        items_svg = []
        for p_loc, jog, full_str in entries:
            text_x, text_y, anchor = self._entry_text_pos(is_x, baseline_pos, p_loc, jog)
            if is_x:
                if jog != 0.0:
                    mid_y = (feature_baseline + baseline_pos) / 2.0
                    pts = (
                        f"{p_loc:.2f},{feature_baseline:.2f} {p_loc:.2f},{mid_y:.2f} "
                        f"{p_loc + jog:.2f},{mid_y:.2f} {p_loc + jog:.2f},{baseline_pos:.2f}"
                    )
                else:
                    pts = f"{p_loc:.2f},{feature_baseline:.2f} {p_loc:.2f},{baseline_pos:.2f}"
            else:
                if jog != 0.0:
                    mid_x = (feature_baseline + baseline_pos) / 2.0
                    pts = (
                        f"{feature_baseline:.2f},{p_loc:.2f} {mid_x:.2f},{p_loc:.2f} "
                        f"{mid_x:.2f},{p_loc + jog:.2f} {baseline_pos:.2f},{p_loc + jog:.2f}"
                    )
                else:
                    pts = f"{feature_baseline:.2f},{p_loc:.2f} {baseline_pos:.2f},{p_loc:.2f}"
            text_svg = _dim_text_svg(
                text_x, text_y, full_str, self.font_size, text_anchor=anchor, basic=self.basic
            )
            items_svg.append(f"""
                <g class="ordinate-dim">
                    <polyline points="{pts}" class="dim-line" stroke-width="0.25" fill="none"/>
                    {text_svg}
                </g>""")

        return f'<g class="ordinate-dim-set">{"".join(items_svg)}</g>'


class BaselineDimensionGroup(Annotation):
    """Group of linear dimensions stacked progressively from a single reference baseline."""

    def __init__(
        self,
        base_target: Any,
        targets: list[Any],
        direction: str = "horizontal",
        first_offset: float = 10.0,
        step_offset: float = 7.0,
        view: SheetView | None = None,
    ):
        self.base_target = base_target
        self.targets = targets
        self.direction = direction
        self.first_offset = first_offset
        self.step_offset = step_offset
        self.view = view
        self.dimensions: list[LinearDimension] = []

        sign = 1.0 if first_offset >= 0 else -1.0
        for i, target in enumerate(targets):
            offset = first_offset + sign * (i * step_offset)
            dim = LinearDimension(
                target_or_start=base_target,
                target2_or_end=target,
                offset=offset,
                direction=direction,
                view=view,
            )
            self.dimensions.append(dim)

    def _rebind_to_view(self, view: SheetView) -> None:
        self.view = view
        for d in self.dimensions:
            d._rebind_to_view(view)

    def to_svg(self) -> str:
        return "".join(d.to_svg() for d in self.dimensions)


class ChainDimensionGroup(Annotation):
    """Group of consecutive linear dimensions aligned in a single continuous chain."""

    def __init__(
        self,
        targets: list[Any],
        direction: str = "horizontal",
        offset: float = 8.0,
        view: SheetView | None = None,
    ):
        self.targets = targets
        self.direction = direction
        self.offset = offset
        self.view = view
        self.dimensions: list[LinearDimension] = []

        if len(targets) >= 2:
            for i in range(len(targets) - 1):
                dim = LinearDimension(
                    target_or_start=targets[i],
                    target2_or_end=targets[i + 1],
                    offset=offset,
                    direction=direction,
                    view=view,
                )
                self.dimensions.append(dim)

    def _rebind_to_view(self, view: SheetView) -> None:
        self.view = view
        for d in self.dimensions:
            d._rebind_to_view(view)

    def to_svg(self) -> str:
        return "".join(d.to_svg() for d in self.dimensions)
