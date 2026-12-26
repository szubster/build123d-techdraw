"""ISO 1101 and ASME Y14.5 Geometric Dimensioning and Tolerancing (GD&T) annotations."""

from __future__ import annotations

import html
import math
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any

import build123d as bd

from build123d_techdraw.annotations.anchors import Anchor
from build123d_techdraw.annotations.base import Annotation, BBox2D
from build123d_techdraw.annotations.dimensions import format_dimension_value, render_arrowhead
from build123d_techdraw.annotations.resolver import (
    ensure_anchor,
    is_topological_entity,
    resolve_point_to_sheet,
    stale_point_to_sheet,
)
from build123d_techdraw.context import CURRENT_SHEET, CURRENT_VIEW

if TYPE_CHECKING:
    from build123d_techdraw.core.view import SheetView


class GDTCharacteristic(Enum):
    """Geometric tolerance characteristics according to ISO 1101."""

    POSITION = "⌖"
    FLATNESS = "⏥"
    STRAIGHTNESS = "—"
    CIRCULARITY = "○"
    CYLINDRICITY = "⌭"
    PROFILE_SURFACE = "⌓"
    PROFILE_LINE = "⌒"
    PERPENDICULARITY = "⟂"
    PARALLELISM = "∥"
    ANGULARITY = "∠"
    CONCENTRICITY = "◎"
    SYMMETRY = "⌯"
    CIRCULAR_RUNOUT = "↗"
    TOTAL_RUNOUT = "⇗"


FORM_CHARACTERISTICS: frozenset[GDTCharacteristic] = frozenset(
    {
        GDTCharacteristic.STRAIGHTNESS,
        GDTCharacteristic.FLATNESS,
        GDTCharacteristic.CIRCULARITY,
        GDTCharacteristic.CYLINDRICITY,
    }
)
"""Form tolerances (ISO 1101 Table 2): they control a single feature and never take a datum."""

DATUM_DIRECTIONS: tuple[str, ...] = ("up", "down", "left", "right")
"""Sheet directions in which a datum feature symbol's frame can be placed from its triangle."""


def _sheet_direction_name(dx: float, dy: float) -> str:
    """Map a sheet-space vector (y grows downwards) to the nearest of ``DATUM_DIRECTIONS``."""
    if abs(dy) >= abs(dx):
        return "up" if dy < 0.0 else "down"
    return "left" if dx < 0.0 else "right"


def outward_sheet_direction(
    entity: Any, point: tuple[float, float], view: SheetView
) -> tuple[float, float]:
    """Return the unit sheet-space direction pointing *out of the material* at ``point``.

    For a planar ``Face`` the outward surface normal is projected through ``view``; a face seen
    edge-on (the usual case for a datum or texture surface) then yields a vector perpendicular to
    its projected edge, away from the part. When the entity is not a face, or the face is seen
    face-on so its normal projects to (almost) nothing, the direction from the view centre to
    ``point`` is used instead, which points outside the view silhouette. Falls back to "up"
    (``(0, -1)``) when ``point`` coincides with the view centre.
    """
    if isinstance(entity, bd.Face):
        center = entity.center()
        normal = entity.normal_at(center)
        p0 = view.to_sheet_3d(float(center.X), float(center.Y), float(center.Z))
        p1 = view.to_sheet_3d(
            float(center.X + normal.X), float(center.Y + normal.Y), float(center.Z + normal.Z)
        )
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        length = math.hypot(dx, dy)
        # Ignore normals that are (nearly) parallel to the viewing direction.
        if length > 0.1 * view.scale:
            return (dx / length, dy / length)

    dx, dy = point[0] - view.center_x, point[1] - view.center_y
    length = math.hypot(dx, dy)
    if length < 1e-9:
        return (0.0, -1.0)
    return (dx / length, dy / length)


def _resolve_target_anchor(
    raw_target: Any, view: SheetView
) -> tuple[Any, tuple[float, float], bool, str | None]:
    """Bind ``raw_target`` to an ``Anchor`` and resolve its sheet point and stale state."""
    bound = raw_target
    if not isinstance(bound, (tuple, list)):
        bound = ensure_anchor(bound, view.shape) or bound
    pt = resolve_point_to_sheet(bound, view)
    if isinstance(bound, Anchor) and bound.is_stale:
        return bound, stale_point_to_sheet(bound, view) or pt, True, bound.stale_reason
    return bound, pt, False, None


def _attach_to_active_context(annotation: Annotation, view: SheetView | None, attach: Any) -> None:
    """Attach ``annotation`` to ``view`` (or active view/sheet context)."""
    target_view = view or CURRENT_VIEW.get()
    if target_view is not None:
        attach(target_view)
    else:
        target_sheet = CURRENT_SHEET.get()
        if target_sheet is not None and annotation not in target_sheet.annotations:
            target_sheet.annotations.append(annotation)


class DatumTargetType(Enum):
    """ISO 5459 datum target geometry kinds."""

    POINT = "point"
    LINE = "line"
    CIRCLE = "circle"
    RECTANGLE = "rectangle"
    AREA = "area"


@dataclass(frozen=True)
class DatumRef:
    """One datum compartment in a Feature Control Frame (ISO 1101 / ISO 5459).

    Supports a single datum (``"A"``), a compound/common datum (``("A", "B")`` -> ``"A-B"``),
    per-datum modifiers via nested ``DatumRef`` entries (``"A Ⓜ-B Ⓛ"``), and compartment-level
    ISO modifiers (e.g. ``("Ⓜ",)``).
    """

    label: str | tuple[str | DatumRef, ...]
    modifiers: tuple[str, ...] = ()

    def formatted(self) -> str:
        """Render the compartment text (e.g. ``'A'``, ``'A-B'``, ``'A Ⓜ'``, ``'A-B Ⓜ'``)."""
        if isinstance(self.label, tuple):
            parts = [
                part.formatted() if isinstance(part, DatumRef) else part for part in self.label
            ]
            base = "-".join(p for p in parts if p)
        else:
            base = self.label
        extras = [m for m in self.modifiers if m]
        return " ".join([base, *extras]) if extras else base


@dataclass(frozen=True)
class FeatureControlFrameTier:
    """One horizontal segment (tier) of a single- or multi-tier Feature Control Frame (ISO 1101)."""

    characteristic: GDTCharacteristic
    tolerance_value: str
    datum_refs: tuple[str | DatumRef, ...] = ()

    def __post_init__(self) -> None:
        if self.characteristic in FORM_CHARACTERISTICS and self.formatted_datums():
            raise ValueError(
                f"{self.characteristic.name} is an ISO 1101 form tolerance and must not reference "
                "a datum; use an orientation tolerance (e.g. PARALLELISM) to relate it to a datum."
            )

    def formatted_datums(self) -> tuple[str, ...]:
        """Return non-empty formatted datum compartment strings in precedence order."""
        out: list[str] = []
        for ref in self.datum_refs:
            text = ref.formatted() if isinstance(ref, DatumRef) else ref
            if text:
                out.append(text)
        return tuple(out)


@dataclass(frozen=True)
class FeatureControlFrameLayout:
    """Computed paper-space dimensions (mm) for a single- or multi-tier Feature Control Frame."""

    sym_w: float
    tol_w: float
    tier_datums: tuple[tuple[str, ...], ...]
    tier_datum_widths: tuple[tuple[float, ...], ...]
    tier_widths: tuple[float, ...]
    total_w: float
    total_h: float


class FeatureControlFrame(Annotation):
    """ISO 1101 Feature Control Frame (single-tier, stacked, or composite multi-tier).

    Supports arbitrary datum reference counts (no 3-datum cap), compound datums (``"A-B"`` or
    ``DatumRef(("A", "B"))``), datum cell modifiers (``DatumRef("A", ("Ⓜ",))``), and multi-tier
    frames via ``tiers`` (with ``composite=True`` sharing one leading characteristic cell).

    Raises:
        ValueError: if any tier gives a form characteristic (``FORM_CHARACTERISTICS``) datum
            references, if ``tiers`` is empty, or if ``composite=True`` spans mismatched
            characteristics.
    """

    def __init__(
        self,
        characteristic: GDTCharacteristic = GDTCharacteristic.FLATNESS,
        tolerance_value: str = "0.05",
        datum_a: str | DatumRef | None = None,
        datum_b: str | DatumRef | None = None,
        datum_c: str | DatumRef | None = None,
        position: tuple[float, float] | None = None,
        target: Any = None,
        leader_offset: tuple[float, float] = (12.0, -10.0),
        frame_height: float = 6.0,
        symbol_font_size: float = 3.6,
        text_font_size: float = 3.0,
        leader_target: tuple[float, float] | None = None,
        datum_refs: Sequence[str | DatumRef] | None = None,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
        tiers: Sequence[FeatureControlFrameTier] | None = None,
        composite: bool = False,
    ):
        if target is None and anchor is not None:
            target = anchor

        self.frame_height = frame_height
        self.symbol_font_size = symbol_font_size
        self.text_font_size = text_font_size
        self.leader_offset = leader_offset
        self.view = view
        self.target = target if target is not None else leader_target
        self.resolved = False
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None
        self.composite = composite

        if tiers is not None:
            if not tiers:
                raise ValueError("FeatureControlFrame requires at least one tier.")
            self.tiers: tuple[FeatureControlFrameTier, ...] = tuple(tiers)
            if composite:
                first_char = self.tiers[0].characteristic
                if any(t.characteristic != first_char for t in self.tiers[1:]):
                    raise ValueError(
                        "Composite FeatureControlFrame tiers must share the same GDTCharacteristic."
                    )
            self.characteristic = self.tiers[0].characteristic
            self.tolerance_value = self.tiers[0].tolerance_value
        else:
            raw_datums: tuple[str | DatumRef, ...]
            if datum_refs is not None:
                raw_datums = tuple(d for d in datum_refs if d)
            else:
                raw_datums = tuple(d for d in (datum_a, datum_b, datum_c) if d is not None and d)
            primary = FeatureControlFrameTier(
                characteristic=characteristic,
                tolerance_value=tolerance_value,
                datum_refs=raw_datums,
            )
            self.tiers = (primary,)
            self.characteristic = primary.characteristic
            self.tolerance_value = primary.tolerance_value

        if position is not None:
            self.position = (float(position[0]), float(position[1]))
            self.position_explicit = True
        else:
            self.position = (100.0, 100.0)
            self.position_explicit = False

        self.leader_target: tuple[float, float] | None
        if leader_target is not None and not is_topological_entity(leader_target):
            self.leader_target = (float(leader_target[0]), float(leader_target[1]))
            self.resolved = True
            self._explicit_coords = True
        else:
            self.leader_target = None

        _attach_to_active_context(self, view, self._attach_to_view)

    @property
    def datum_refs(self) -> tuple[str, ...]:
        """Formatted datum compartment strings for the primary (top) tier."""
        return self.tiers[0].formatted_datums()

    def _rebind_to_view(self, view: SheetView) -> None:
        if not self._explicit_coords:
            self.resolved = False
            self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if not self.resolved and self.target is not None:
            self.target, target_pt, self.anchor_stale, self.stale_reason = _resolve_target_anchor(
                self.target, view
            )
            self.leader_target = target_pt
            if not self.position_explicit:
                self.position = (
                    target_pt[0] + self.leader_offset[0],
                    target_pt[1] + self.leader_offset[1],
                )
            self.resolved = True
        elif not self.resolved and self.target is None and not self.position_explicit:
            self.position = (view.center_x, view.center_y)
            self.resolved = True

        self._register(view)

    def frame_layout(self) -> FeatureControlFrameLayout:
        """Compute paper-space compartment widths and overall extents (mm)."""
        sym_w = 7.0
        tol_w = max(14.0, max(len(t.tolerance_value) * 2.2 + 4.0 for t in self.tiers))
        tier_datums: list[tuple[str, ...]] = []
        tier_datum_widths: list[tuple[float, ...]] = []
        tier_widths: list[float] = []
        for tier in self.tiers:
            datums = tier.formatted_datums()
            widths = tuple(max(7.0, len(d) * 2.2 + 3.0) for d in datums)
            tier_datums.append(datums)
            tier_datum_widths.append(widths)
            tier_widths.append(sym_w + tol_w + sum(widths))
        return FeatureControlFrameLayout(
            sym_w=sym_w,
            tol_w=tol_w,
            tier_datums=tuple(tier_datums),
            tier_datum_widths=tuple(tier_datum_widths),
            tier_widths=tuple(tier_widths),
            total_w=max(tier_widths),
            total_h=self.frame_height * len(self.tiers),
        )

    def bounding_box_2d(self) -> BBox2D:
        x, y = self.position
        layout = self.frame_layout()
        return (x, y, x + layout.total_w, y + layout.total_h)

    def _leader_svg(self, layout: FeatureControlFrameLayout) -> str:
        if self.leader_target is None:
            return ""
        x, y = self.position
        h = self.frame_height
        tx, ty = self.leader_target
        if len(self.tiers) == 1:
            total_w = layout.total_w
            att_x = x if tx < x else (x + total_w if tx > x + total_w else x + total_w / 2.0)
            att_y = y + h / 2.0
        elif tx < x:
            att_x = x
            att_y = y + layout.total_h / 2.0
        elif tx > x + layout.total_w:
            att_x = x + layout.tier_widths[0]
            att_y = y + h / 2.0
        else:
            att_x = x + layout.tier_widths[0] / 2.0
            att_y = y if ty < y else y + layout.total_h
        dx = att_x - tx
        dy = att_y - ty
        dist = math.hypot(dx, dy)
        arrow_svg = (
            render_arrowhead(tx, ty, -dx, -dy, length=2.5, half_width=0.7) if dist > 0 else ""
        )
        return f"""
            {arrow_svg}
            <line x1="{tx:.2f}" y1="{ty:.2f}" x2="{att_x:.2f}" y2="{att_y:.2f}" class="dim-line" stroke-width="0.3"/>
            """

    def _tier_datum_cells_svg(
        self,
        start_x: float,
        row_y: float,
        datums: tuple[str, ...],
        widths: tuple[float, ...],
    ) -> list[str]:
        h = self.frame_height
        out: list[str] = []
        curr_x = start_x
        for d, cell_w in zip(datums, widths, strict=True):
            out.append(
                f'<line x1="{curr_x:.2f}" y1="{row_y:.2f}" x2="{curr_x:.2f}" y2="{row_y + h:.2f}" class="border-sub" stroke-width="0.3"/>'
            )
            out.append(
                f'<text x="{curr_x + cell_w / 2.0:.2f}" y="{row_y + h * 0.68:.2f}" class="tb-field-val-bold" text-anchor="middle" font-size="{self.text_font_size:.2f}">{html.escape(d)}</text>'
            )
            curr_x += cell_w
        return out

    def to_svg(self) -> str:
        x, y = self.position
        h = self.frame_height
        layout = self.frame_layout()
        sym_w = layout.sym_w
        tol_w = layout.tol_w
        elements: list[str] = [self._leader_svg(layout)]

        if self.composite and len(self.tiers) > 1:
            # Shared tall characteristic symbol compartment spanning all tiers.
            elements.extend(
                [
                    f'<rect x="{x:.2f}" y="{y:.2f}" width="{sym_w:.2f}" height="{layout.total_h:.2f}" class="title-bg" stroke-width="0.35"/>',
                    f'<text x="{x + sym_w / 2.0:.2f}" y="{y + layout.total_h / 2.0 + self.symbol_font_size * 0.30:.2f}" class="tb-title" text-anchor="middle" font-size="{self.symbol_font_size:.2f}">{self.tiers[0].characteristic.value}</text>',
                ]
            )
            for idx, tier in enumerate(self.tiers):
                row_y = y + idx * h
                rest_w = layout.tier_widths[idx] - sym_w
                elements.extend(
                    [
                        f'<rect x="{x + sym_w:.2f}" y="{row_y:.2f}" width="{rest_w:.2f}" height="{h:.2f}" class="title-bg" stroke-width="0.35"/>',
                        f'<text x="{x + sym_w + tol_w / 2.0:.2f}" y="{row_y + h * 0.68:.2f}" class="dim-text" text-anchor="middle" font-size="{self.text_font_size:.2f}">{html.escape(tier.tolerance_value)}</text>',
                    ]
                )
                elements.extend(
                    self._tier_datum_cells_svg(
                        x + sym_w + tol_w,
                        row_y,
                        layout.tier_datums[idx],
                        layout.tier_datum_widths[idx],
                    )
                )
        else:
            # Single-tier or stacked independent tiers (each row owns its symbol cell).
            for idx, tier in enumerate(self.tiers):
                row_y = y + idx * h
                row_w = layout.tier_widths[idx]
                elements.extend(
                    [
                        f'<rect x="{x:.2f}" y="{row_y:.2f}" width="{row_w:.2f}" height="{h:.2f}" class="title-bg" stroke-width="0.35"/>',
                        f'<line x1="{x + sym_w:.2f}" y1="{row_y:.2f}" x2="{x + sym_w:.2f}" y2="{row_y + h:.2f}" class="border-sub" stroke-width="0.3"/>',
                        f'<text x="{x + sym_w / 2.0:.2f}" y="{row_y + h * 0.68:.2f}" class="tb-title" text-anchor="middle" font-size="{self.symbol_font_size:.2f}">{tier.characteristic.value}</text>',
                        f'<text x="{x + sym_w + tol_w / 2.0:.2f}" y="{row_y + h * 0.68:.2f}" class="dim-text" text-anchor="middle" font-size="{self.text_font_size:.2f}">{html.escape(tier.tolerance_value)}</text>',
                    ]
                )
                elements.extend(
                    self._tier_datum_cells_svg(
                        x + sym_w + tol_w,
                        row_y,
                        layout.tier_datums[idx],
                        layout.tier_datum_widths[idx],
                    )
                )

        return f'<g class="gdt-fcf">{"".join(elements)}</g>'


class DatumFeatureSymbol(Annotation):
    """ISO 5459 datum feature indicator: a filled triangle on the feature joined to a framed letter.

    The triangle's base sits on the feature's outline (``target``) and the frame is placed on the
    side *outside the material*. With ``direction=None`` (the default) and a topological target,
    that side is found from the face's outward normal projected into the view (or, for edges,
    vertices and face-on faces, from the side away from the view centre). Pass ``"up"``,
    ``"down"``, ``"left"`` or ``"right"`` to force a side; explicit 2D coordinates without a
    direction default to ``"up"``.
    """

    def __init__(
        self,
        label: str = "A",
        target: Any = None,
        stem_length: float = 7.0,
        box_size: float = 5.5,
        direction: str | None = None,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
    ):
        if target is None and anchor is not None:
            target = anchor

        if direction is not None and direction not in DATUM_DIRECTIONS:
            raise ValueError(
                f"direction must be one of {DATUM_DIRECTIONS} or None, got {direction!r}"
            )

        self.label = label
        self.stem_length = stem_length
        self.box_size = box_size
        self._auto_direction = direction is None
        self.direction: str = direction if direction is not None else "up"
        self.view = view
        self.raw_target = target
        self.target: tuple[float, float] = (0.0, 0.0)
        self.resolved = False
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None

        if (
            target is not None
            and not is_topological_entity(target)
            and isinstance(target, (tuple, list))
        ):
            self.target = (float(target[0]), float(target[1]))
            self.resolved = True
            self._explicit_coords = True

        _attach_to_active_context(self, view, self._attach_to_view)

    def _rebind_to_view(self, view: SheetView) -> None:
        if not self._explicit_coords:
            self.resolved = False
            self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if not self.resolved and self.raw_target is not None:
            self.raw_target, self.target, self.anchor_stale, self.stale_reason = (
                _resolve_target_anchor(self.raw_target, view)
            )
            if self._auto_direction:
                entity = (
                    self.raw_target.last_resolved_entity
                    if isinstance(self.raw_target, Anchor)
                    else self.raw_target
                )
                dx, dy = outward_sheet_direction(entity, self.target, view)
                self.direction = _sheet_direction_name(dx, dy)
            self.resolved = True
        elif not self.resolved and self.raw_target is None:
            self.target = (view.center_x, view.min_y)
            if self._auto_direction:
                self.direction = "up"
            self.resolved = True

        self._register(view)

    def _geometry(
        self,
    ) -> tuple[list[tuple[float, float]], tuple[float, float], tuple[float, float]]:
        """Return (triangle points, stem end, frame top-left corner) in sheet mm.

        The triangle's base lies on the feature outline at ``target`` and its apex points away
        from the material, towards the frame (ISO 5459).
        """
        tx, ty = self.target
        half = 2.4  # half base width
        height = half * 1.5
        ux, uy = {"up": (0.0, -1.0), "down": (0.0, 1.0), "left": (-1.0, 0.0)}.get(
            self.direction, (1.0, 0.0)
        )
        # Perpendicular to the outward direction, along the feature outline.
        px, py = -uy, ux
        tri = [
            (tx + px * half, ty + py * half),
            (tx - px * half, ty - py * half),
            (tx + ux * height, ty + uy * height),
        ]
        stem_end = (tx + ux * self.stem_length, ty + uy * self.stem_length)
        b = self.box_size
        if self.direction == "up":
            box = (stem_end[0] - b / 2.0, stem_end[1] - b)
        elif self.direction == "down":
            box = (stem_end[0] - b / 2.0, stem_end[1])
        elif self.direction == "left":
            box = (stem_end[0] - b, stem_end[1] - b / 2.0)
        else:
            box = (stem_end[0], stem_end[1] - b / 2.0)
        return tri, stem_end, box

    def bounding_box_2d(self) -> BBox2D:
        tri, _stem_end, (box_x, box_y) = self._geometry()
        xs = [p[0] for p in tri] + [box_x, box_x + self.box_size]
        ys = [p[1] for p in tri] + [box_y, box_y + self.box_size]
        return (min(xs), min(ys), max(xs), max(ys))

    def to_svg(self) -> str:
        tx, ty = self.target
        tri, (stem_end_x, stem_end_y), (box_x, box_y) = self._geometry()
        tri_pts = " ".join(f"{px:.2f},{py:.2f}" for px, py in tri)

        elements = [
            f'<polygon points="{tri_pts}" class="dim-arrow"/>',
            f'<line x1="{tx:.2f}" y1="{ty:.2f}" x2="{stem_end_x:.2f}" y2="{stem_end_y:.2f}" class="dim-line" stroke-width="0.35"/>',
            f'<rect x="{box_x:.2f}" y="{box_y:.2f}" width="{self.box_size:.2f}" height="{self.box_size:.2f}" class="title-bg" stroke-width="0.4"/>',
            f'<text x="{box_x + self.box_size / 2.0:.2f}" y="{box_y + self.box_size * 0.72:.2f}" class="tb-field-val-bold" text-anchor="middle" font-size="3.4">{html.escape(self.label)}</text>',
        ]

        return f'<g class="datum-symbol">{"".join(elements)}</g>'


# Familiar build123d-style alias
DatumFeature = DatumFeatureSymbol


class DatumTarget(Annotation):
    """ISO 5459 datum target frame: divided circle with optional area size and target ID.

    The circular frame is divided horizontally: the upper half shows the target area size
    (e.g. ``'⌀5'`` or ``'8×4'``) when applicable, and the lower half shows the datum target
    identifier (e.g. ``'A1'``). A leader connects the circle perimeter to the on-feature
    target symbol (``×`` for point/line targets or a dot for area targets).
    """

    _CROSS_HALF_MM = 1.4

    def __init__(
        self,
        label: str = "A1",
        target: Any = None,
        target_type: DatumTargetType = DatumTargetType.POINT,
        area_text: str | None = None,
        position: tuple[float, float] | None = None,
        leader_offset: tuple[float, float] = (12.0, -10.0),
        diameter: float = 9.0,
        font_size: float = 2.4,
        view: SheetView | None = None,
        *,
        anchor: Any = None,
    ):
        if target is None and anchor is not None:
            target = anchor

        cleaned_label = label.strip()
        if not cleaned_label:
            raise ValueError("DatumTarget label must not be empty.")
        if diameter <= 0.0:
            raise ValueError(f"DatumTarget diameter must be positive, got {diameter!r}.")

        self.label = cleaned_label
        self.target_type = target_type
        self.area_text = area_text.strip() if area_text and area_text.strip() else None
        self.leader_offset = leader_offset
        self.diameter = diameter
        self.font_size = font_size
        self.view = view
        self.raw_target = target
        self.resolved = False
        self._explicit_coords = False
        self.anchor_stale = False
        self.stale_reason: str | None = None

        self.target_point: tuple[float, float] | None = None
        if (
            target is not None
            and not is_topological_entity(target)
            and isinstance(target, (tuple, list))
        ):
            self.target_point = (float(target[0]), float(target[1]))
            self.resolved = True
            self._explicit_coords = True

        if position is not None:
            self.position = (float(position[0]), float(position[1]))
            self.position_explicit = True
        elif self.target_point is not None:
            self.position = (
                self.target_point[0] + self.leader_offset[0],
                self.target_point[1] + self.leader_offset[1],
            )
            self.position_explicit = False
        else:
            self.position = (100.0, 100.0)
            self.position_explicit = False

        _attach_to_active_context(self, view, self._attach_to_view)

    @staticmethod
    def format_area_text(
        target_type: DatumTargetType,
        length: float | None = None,
        width: float | None = None,
    ) -> str | None:
        """Format ISO 5459 upper-half target area text from geometry dimensions."""
        if target_type is DatumTargetType.CIRCLE and length is not None and length > 0.0:
            return f"⌀{format_dimension_value(length, precision=4)}"
        if (
            target_type is DatumTargetType.RECTANGLE
            and length is not None
            and length > 0.0
            and width is not None
            and width > 0.0
        ):
            return (
                f"{format_dimension_value(length, precision=4)}"
                f"×{format_dimension_value(width, precision=4)}"
            )
        if target_type is DatumTargetType.LINE and length is not None and length > 0.0:
            return format_dimension_value(length, precision=4)
        return None

    def radius(self) -> float:
        """Return effective paper-space circle radius (mm), expanding to fit wide labels."""
        max_chars = max(len(self.label), len(self.area_text or ""))
        eff_diam = max(self.diameter, max_chars * (self.font_size * 0.72) + 2.8)
        return eff_diam / 2.0

    def _rebind_to_view(self, view: SheetView) -> None:
        if not self._explicit_coords:
            self.resolved = False
            self._attach_to_view(view)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if not self.resolved and self.raw_target is not None:
            self.raw_target, pt, self.anchor_stale, self.stale_reason = _resolve_target_anchor(
                self.raw_target, view
            )
            self.target_point = pt
            if not self.position_explicit:
                self.position = (
                    pt[0] + self.leader_offset[0],
                    pt[1] + self.leader_offset[1],
                )
            self.resolved = True
        elif not self.resolved and self.raw_target is None and not self.position_explicit:
            self.position = (view.center_x, view.center_y)
            self.resolved = True

        self._register(view)

    def bounding_box_2d(self) -> BBox2D:
        cx, cy = self.position
        r = self.radius()
        xs = [cx - r, cx + r]
        ys = [cy - r, cy + r]
        if self.target_point is not None:
            tx, ty = self.target_point
            pad = (
                self._CROSS_HALF_MM
                if self.target_type
                in (
                    DatumTargetType.POINT,
                    DatumTargetType.LINE,
                )
                else 0.7
            )
            xs.extend([tx - pad, tx + pad])
            ys.extend([ty - pad, ty + pad])
        return (min(xs), min(ys), max(xs), max(ys))

    def to_svg(self) -> str:
        cx, cy = self.position
        r = self.radius()
        elements: list[str] = []

        if self.target_point is not None:
            tx, ty = self.target_point
            dx = cx - tx
            dy = cy - ty
            dist = math.hypot(dx, dy)
            if dist > r:
                end_x = cx - (dx / dist) * r
                end_y = cy - (dy / dist) * r
            else:
                end_x, end_y = cx, cy

            if self.target_type in (DatumTargetType.POINT, DatumTargetType.LINE):
                c = self._CROSS_HALF_MM
                elements.append(
                    f'<line x1="{tx - c:.2f}" y1="{ty - c:.2f}" x2="{tx + c:.2f}" y2="{ty + c:.2f}" class="dim-line" stroke-width="0.35"/>'
                )
                elements.append(
                    f'<line x1="{tx - c:.2f}" y1="{ty + c:.2f}" x2="{tx + c:.2f}" y2="{ty - c:.2f}" class="dim-line" stroke-width="0.35"/>'
                )
                if dist > 0.0:
                    elements.append(render_arrowhead(tx, ty, -dx, -dy, length=2.5, half_width=0.7))
            else:
                elements.append(f'<circle cx="{tx:.2f}" cy="{ty:.2f}" r="0.70" class="dim-arrow"/>')
            elements.append(
                f'<line x1="{tx:.2f}" y1="{ty:.2f}" x2="{end_x:.2f}" y2="{end_y:.2f}" class="dim-line" stroke-width="0.3"/>'
            )

        elements.extend(
            [
                f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" class="title-bg" stroke-width="0.35"/>',
                f'<line x1="{cx - r:.2f}" y1="{cy:.2f}" x2="{cx + r:.2f}" y2="{cy:.2f}" class="border-sub" stroke-width="0.3"/>',
            ]
        )
        if self.area_text:
            elements.append(
                f'<text x="{cx:.2f}" y="{cy - r * 0.25:.2f}" class="dim-text" text-anchor="middle" font-size="{self.font_size:.2f}">{html.escape(self.area_text)}</text>'
            )
        elements.append(
            f'<text x="{cx:.2f}" y="{cy + r * 0.62:.2f}" class="tb-field-val-bold" text-anchor="middle" font-size="{self.font_size:.2f}">{html.escape(self.label)}</text>'
        )

        return f'<g class="datum-target">{"".join(elements)}</g>'
