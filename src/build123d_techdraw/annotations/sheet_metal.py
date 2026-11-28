"""Sheet metal flat-pattern annotations: bend lines, punch markers, and manufacturing schedules."""

from __future__ import annotations

import html
import math
from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Literal

from build123d_techdraw.annotations.base import Annotation, BBox2D
from build123d_techdraw.annotations.tables import Table
from build123d_techdraw.context import CURRENT_SHEET, CURRENT_VIEW
from build123d_techdraw.recognizers.sheet_metal import (
    BendDirection,
    FlatPattern,
    PunchType,
    RecognizedBend,
    RecognizedPunch,
    _fmt_num,
)

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet
    from build123d_techdraw.core.view import SheetView


class BendLineAnnotation(Annotation):
    """Paper-space sheet metal bend centerline annotation with UP/DOWN styling and callout."""

    def __init__(
        self,
        bend: RecognizedBend | None = None,
        *,
        start: tuple[float, float] | None = None,
        end: tuple[float, float] | None = None,
        direction: BendDirection | str = BendDirection.UP,
        angle_deg: float = 90.0,
        inner_radius: float = 1.0,
        tag: str = "",
        bend_allowance: float | None = None,
        k_factor: float | None = None,
        tangent1: tuple[tuple[float, float], tuple[float, float]] | None = None,
        tangent2: tuple[tuple[float, float], tuple[float, float]] | None = None,
        show_label: bool = True,
        label_text: str | None = None,
        include_tag: bool = True,
        include_allowance: bool = False,
        show_bend_extents: bool = False,
        overhang: float = 2.0,
        label_mode: Literal["auto", "inline", "leader"] = "auto",
        leader_offset: tuple[float, float] | None = None,
        coords_are_model: bool = True,
        view: SheetView | None = None,
    ) -> None:
        self.bend = bend
        if bend is not None:
            self._model_start = (float(bend.start_2d[0]), float(bend.start_2d[1]))
            self._model_end = (float(bend.end_2d[0]), float(bend.end_2d[1]))
            self.direction = bend.direction
            self.angle_deg = bend.angle_deg
            self.inner_radius = bend.inner_radius
            self.tag = bend.tag
            self.bend_allowance: float | None = bend.bend_allowance
            self.k_factor: float | None = bend.k_factor
            self._model_tangent1: tuple[tuple[float, float], tuple[float, float]] | None = (
                bend.tangent1_start_2d,
                bend.tangent1_end_2d,
            )
            self._model_tangent2: tuple[tuple[float, float], tuple[float, float]] | None = (
                bend.tangent2_start_2d,
                bend.tangent2_end_2d,
            )
        else:
            if start is None or end is None:
                raise ValueError("Provide either 'bend' or explicit 'start' and 'end' coordinates.")
            self._model_start = (float(start[0]), float(start[1]))
            self._model_end = (float(end[0]), float(end[1]))
            self.direction = (
                direction
                if isinstance(direction, BendDirection)
                else BendDirection(str(direction).strip().upper())
            )
            self.angle_deg = float(angle_deg)
            self.inner_radius = float(inner_radius)
            self.tag = str(tag)
            self.bend_allowance = bend_allowance
            self.k_factor = k_factor
            self._model_tangent1 = tangent1
            self._model_tangent2 = tangent2

        self.show_label = show_label
        self.label_text = label_text
        self.include_tag = include_tag
        self.include_allowance = include_allowance
        self.show_bend_extents = show_bend_extents
        self.overhang = float(overhang)
        self.label_mode = label_mode
        self.leader_offset = (
            (float(leader_offset[0]), float(leader_offset[1]))
            if leader_offset is not None
            else None
        )
        self.coords_are_model = coords_are_model

        self.start: tuple[float, float] = self._model_start
        self.end: tuple[float, float] = self._model_end
        self.tangent1: tuple[tuple[float, float], tuple[float, float]] | None = self._model_tangent1
        self.tangent2: tuple[tuple[float, float], tuple[float, float]] | None = self._model_tangent2
        self.view: SheetView | None = view

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)
        else:
            target_sheet = CURRENT_SHEET.get()
            if target_sheet is not None and self not in target_sheet.annotations:
                target_sheet.annotations.append(self)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        if self.coords_are_model:
            self.start = view.to_sheet_coords(*self._model_start)
            self.end = view.to_sheet_coords(*self._model_end)
            if self._model_tangent1 is not None:
                self.tangent1 = (
                    view.to_sheet_coords(*self._model_tangent1[0]),
                    view.to_sheet_coords(*self._model_tangent1[1]),
                )
            if self._model_tangent2 is not None:
                self.tangent2 = (
                    view.to_sheet_coords(*self._model_tangent2[0]),
                    view.to_sheet_coords(*self._model_tangent2[1]),
                )
        else:
            self.start = self._model_start
            self.end = self._model_end
            self.tangent1 = self._model_tangent1
            self.tangent2 = self._model_tangent2
        self._register(view)

    def _rebind_to_view(self, view: SheetView) -> None:
        self._attach_to_view(view)

    def formatted_label(self) -> str:
        """Return the resolved callout text for this bend line."""
        if self.label_text is not None:
            return self.label_text
        if self.bend is not None:
            return self.bend.format_callout(
                include_tag=self.include_tag,
                include_allowance=self.include_allowance,
            )
        core = (
            f"{self.direction.value} {_fmt_num(self.angle_deg, 1)}° "
            f"R{_fmt_num(self.inner_radius, 2)}"
        )
        if self.include_allowance and self.bend_allowance is not None:
            core += f" (BA {_fmt_num(self.bend_allowance, 2)})"
        if self.include_tag and self.tag:
            return f"{self.tag}: {core}"
        return core

    def _resolved_geometry(
        self,
    ) -> tuple[
        tuple[float, float],
        tuple[float, float],
        float,
        float,
        str,
        str,
        float,
    ]:
        """Return ``(p1_ext, p2_ext, mx, my, effective_mode, label, label_width)``."""
        x1, y1 = self.start
        x2, y2 = self.end
        dx = x2 - x1
        dy = y2 - y1
        dist = math.hypot(dx, dy)
        if dist > 1e-6:
            ux, uy = dx / dist, dy / dist
            p1 = (x1 - ux * self.overhang, y1 - uy * self.overhang)
            p2 = (x2 + ux * self.overhang, y2 + uy * self.overhang)
        else:
            p1 = (x1, y1)
            p2 = (x2, y2)
        mx = 0.5 * (x1 + x2)
        my = 0.5 * (y1 + y2)

        lbl = self.formatted_label()
        lbl_w = max(8.0, len(lbl) * 1.55 + 2.0)

        if self.label_mode == "inline":
            eff_mode = "inline"
        elif self.label_mode == "leader":
            eff_mode = "leader"
        else:
            eff_mode = "inline" if dist >= lbl_w + 6.0 else "leader"
        return p1, p2, mx, my, eff_mode, lbl, lbl_w

    def bounding_box_2d(self) -> BBox2D | None:
        p1, p2, mx, my, eff_mode, _, lbl_w = self._resolved_geometry()
        if not self.show_label:
            return (min(p1[0], p2[0]), min(p1[1], p2[1]), max(p1[0], p2[0]), max(p1[1], p2[1]))

        if eff_mode == "inline":
            ang_rad = math.atan2(self.end[1] - self.start[1], self.end[0] - self.start[0])
            ang_deg = math.degrees(ang_rad)
            while ang_deg <= -90.0:
                ang_deg += 180.0
            while ang_deg > 90.0:
                ang_deg -= 180.0
            rad = math.radians(ang_deg)
            hw = 0.5 * lbl_w
            hh = 1.7
            rx = abs(hw * math.cos(rad)) + abs(hh * math.sin(rad))
            ry = abs(hw * math.sin(rad)) + abs(hh * math.cos(rad))
            return (mx - rx, my - ry, mx + rx, my + ry)

        dx_off, dy_off = self.leader_offset if self.leader_offset is not None else (12.0, -10.0)
        ex = mx + dx_off
        ey = my + dy_off
        shelf_w = lbl_w + 2.0
        sx = ex + (shelf_w if dx_off >= 0.0 else -shelf_w)
        return (min(ex, sx), ey - 3.6, max(ex, sx), ey + 0.6)

    def to_svg(self) -> str:
        p1, p2, mx, my, eff_mode, lbl, lbl_w = self._resolved_geometry()
        is_up = self.direction == BendDirection.UP
        line_cls = "line-bend-up" if is_up else "line-bend-down"
        text_cls = "bend-note-up" if is_up else "bend-note-down"

        parts: list[str] = []
        if self.show_bend_extents:
            for tan in (self.tangent1, self.tangent2):
                if tan is not None:
                    (tx1, ty1), (tx2, ty2) = tan
                    parts.append(
                        f'<line x1="{tx1:.2f}" y1="{ty1:.2f}" x2="{tx2:.2f}" y2="{ty2:.2f}" '
                        'class="line-bend-tangent" stroke-width="0.18"/>'
                    )

        parts.append(
            f'<line x1="{p1[0]:.2f}" y1="{p1[1]:.2f}" x2="{p2[0]:.2f}" y2="{p2[1]:.2f}" '
            f'class="{line_cls}" stroke-width="0.25"/>'
        )

        if self.show_label and lbl:
            if eff_mode == "inline":
                ang_deg = math.degrees(
                    math.atan2(self.end[1] - self.start[1], self.end[0] - self.start[0])
                )
                while ang_deg <= -90.0:
                    ang_deg += 180.0
                while ang_deg > 90.0:
                    ang_deg -= 180.0
                text_y = 0.0 if abs(ang_deg) > 0.01 else 0.85
                tf = (
                    f"translate({mx:.2f}, {my:.2f}) rotate({ang_deg:.2f})"
                    if abs(ang_deg) > 0.01
                    else f"translate({mx:.2f}, {my:.2f})"
                )
                parts.append(
                    f'<g transform="{tf}">'
                    f'<rect x="{-lbl_w * 0.5:.2f}" y="-1.70" width="{lbl_w:.2f}" height="3.40" '
                    'rx="0.4" class="bend-knockout"/>'
                    f'<text x="0" y="{text_y:.2f}" class="bend-note-text {text_cls}" '
                    f'font-size="2.5" text-anchor="middle">{html.escape(lbl)}</text>'
                    "</g>"
                )
            else:
                dx_off, dy_off = (
                    self.leader_offset if self.leader_offset is not None else (12.0, -10.0)
                )
                ex = mx + dx_off
                ey = my + dy_off
                shelf_w = lbl_w + 2.0
                sx = ex + (shelf_w if dx_off >= 0.0 else -shelf_w)
                tx = 0.5 * (ex + sx)
                parts.append(f'<circle cx="{mx:.2f}" cy="{my:.2f}" r="0.65" class="{text_cls}"/>')
                parts.append(
                    f'<polyline points="{mx:.2f},{my:.2f} {ex:.2f},{ey:.2f} {sx:.2f},{ey:.2f}" '
                    f'class="{line_cls}" stroke-dasharray="none" stroke-width="0.25" fill="none"/>'
                )
                parts.append(
                    f'<text x="{tx:.2f}" y="{ey - 1.0:.2f}" class="bend-note-text {text_cls}" '
                    f'font-size="2.5" text-anchor="middle">{html.escape(lbl)}</text>'
                )

        return f'<g class="bend-annotation">{"".join(parts)}</g>'


class PunchMarker(Annotation):
    """Paper-space CNC punch / cutout marker with crosshair, tooling symbol, and tag."""

    def __init__(
        self,
        punch: RecognizedPunch | None = None,
        *,
        center: tuple[float, float] | None = None,
        punch_type: PunchType | str = PunchType.ROUND,
        tag: str = "",
        width: float = 0.0,
        length: float = 0.0,
        angle_deg: float = 0.0,
        callout: str | None = None,
        show_tag: bool = True,
        show_callout: bool = False,
        leader_offset: tuple[float, float] = (14.0, -10.0),
        crosshair_extension: float = 2.0,
        coords_are_model: bool = True,
        view: SheetView | None = None,
    ) -> None:
        self.punch = punch
        if punch is not None:
            self._model_center = (float(punch.center_2d[0]), float(punch.center_2d[1]))
            self.punch_type = punch.punch_type
            self.tag = punch.tag
            self.width = punch.width
            self.length = punch.length
            self.angle_deg = punch.angle_deg
            self.callout = callout if callout is not None else punch.format_callout()
        else:
            if center is None:
                raise ValueError("Provide either 'punch' or explicit 'center' coordinates.")
            self._model_center = (float(center[0]), float(center[1]))
            self.punch_type = (
                punch_type
                if isinstance(punch_type, PunchType)
                else PunchType(str(punch_type).strip().upper())
            )
            self.tag = str(tag)
            self.width = float(width)
            self.length = float(length) if length > 0.0 else float(width)
            self.angle_deg = float(angle_deg)
            self.callout = callout if callout is not None else (self.tag or self.punch_type.value)

        self.show_tag = show_tag
        self.show_callout = show_callout
        self.leader_offset = (float(leader_offset[0]), float(leader_offset[1]))
        self.crosshair_extension = float(crosshair_extension)
        self.coords_are_model = coords_are_model

        self.center: tuple[float, float] = self._model_center
        self.view: SheetView | None = view

        target_view = view or CURRENT_VIEW.get()
        if target_view is not None:
            self._attach_to_view(target_view)
        else:
            target_sheet = CURRENT_SHEET.get()
            if target_sheet is not None and self not in target_sheet.annotations:
                target_sheet.annotations.append(self)

    def _attach_to_view(self, view: SheetView) -> None:
        self.view = view
        self.center = (
            view.to_sheet_coords(*self._model_center)
            if self.coords_are_model
            else self._model_center
        )
        self._register(view)

    def _rebind_to_view(self, view: SheetView) -> None:
        self._attach_to_view(view)

    def _tag_position(self) -> tuple[float, float]:
        """Compute upper-right tag text anchor position clear of the punch contour."""
        cx, cy = self.center
        scale = self.view.scale if self.view is not None else 1.0
        hl = 0.5 * self.length * scale
        hw = 0.5 * self.width * scale
        rad = math.radians(self.angle_deg)
        rx = abs(hl * math.cos(rad)) + abs(hw * math.sin(rad))
        ry = abs(hl * math.sin(rad)) + abs(hw * math.cos(rad))
        dx = max(2.0, rx + 1.0) if max(rx, ry) > 1.8 else 2.0
        dy = -max(1.4, ry + 0.8) if max(rx, ry) > 1.8 else -1.4
        return (cx + dx, cy + dy)

    def bounding_box_2d(self) -> BBox2D | None:
        cx, cy = self.center
        if self.show_callout and self.callout:
            dx, dy = self.leader_offset
            ex, ey = cx + dx, cy + dy
            shelf_w = max(12.0, len(self.callout) * 1.5 + 3.0)
            sx = ex + (shelf_w if dx >= 0.0 else -shelf_w)
            return (min(ex, sx), ey - 3.5, max(ex, sx), ey + 0.5)
        if self.show_tag and self.tag:
            tx, ty = self._tag_position()
            tw = max(4.0, len(self.tag) * 1.45)
            return (tx - 0.2, ty - 2.4, tx + tw, ty + 0.4)
        return (cx - 2.0, cy - 2.0, cx + 2.0, cy + 2.0)

    def to_svg(self) -> str:
        cx, cy = self.center
        arm = 2.0 + self.crosshair_extension
        rad = math.radians(-self.angle_deg)  # SVG Y is down
        ca, sa = math.cos(rad), math.sin(rad)

        # Oriented crosshair lines
        hx1, hy1 = cx - arm * ca, cy - arm * sa
        hx2, hy2 = cx + arm * ca, cy + arm * sa
        vx1, vy1 = cx + arm * sa, cy - arm * ca
        vx2, vy2 = cx - arm * sa, cy + arm * ca

        parts: list[str] = [
            f'<line x1="{hx1:.2f}" y1="{hy1:.2f}" x2="{hx2:.2f}" y2="{hy2:.2f}" '
            'class="punch-marker" stroke-width="0.22"/>',
            f'<line x1="{vx1:.2f}" y1="{vy1:.2f}" x2="{vx2:.2f}" y2="{vy2:.2f}" '
            'class="punch-marker" stroke-width="0.22"/>',
        ]

        # Compact tooling glyph centered at (cx, cy)
        rot_attr = f" rotate({-self.angle_deg:.2f})" if abs(self.angle_deg) > 0.01 else ""
        if self.punch_type == PunchType.ROUND:
            parts.append(
                f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="0.90" class="punch-marker" stroke-width="0.22"/>'
            )
        elif self.punch_type == PunchType.OBROUND:
            parts.append(
                f'<g transform="translate({cx:.2f}, {cy:.2f}){rot_attr}">'
                '<rect x="-1.60" y="-0.75" width="3.20" height="1.50" rx="0.75" '
                'class="punch-marker" stroke-width="0.22"/></g>'
            )
        elif self.punch_type in (PunchType.SQUARE, PunchType.RECTANGLE):
            rw = 2.40 if self.punch_type == PunchType.RECTANGLE else 1.80
            parts.append(
                f'<g transform="translate({cx:.2f}, {cy:.2f}){rot_attr}">'
                f'<rect x="{-rw * 0.5:.2f}" y="-0.90" width="{rw:.2f}" height="1.80" '
                'class="punch-marker" stroke-width="0.22"/></g>'
            )
        elif self.punch_type == PunchType.D_HOLE:
            parts.append(
                f'<g transform="translate({cx:.2f}, {cy:.2f}){rot_attr}">'
                '<path d="M -0.4 -0.9 A 0.9 0.9 0 1 1 -0.4 0.9 Z" '
                'class="punch-marker" stroke-width="0.22"/></g>'
            )
        else:
            parts.append(
                f'<g transform="translate({cx:.2f}, {cy:.2f}){rot_attr}">'
                '<polygon points="0,-1.2 1.2,0 0,1.2 -1.2,0" '
                'class="punch-marker" stroke-width="0.22"/></g>'
            )

        if self.show_callout and self.callout:
            dx, dy = self.leader_offset
            ex, ey = cx + dx, cy + dy
            shelf_w = max(12.0, len(self.callout) * 1.5 + 3.0)
            sx = ex + (shelf_w if dx >= 0.0 else -shelf_w)
            tx = 0.5 * (ex + sx)
            parts.append(f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="0.55" class="leader-dot"/>')
            parts.append(
                f'<polyline points="{cx:.2f},{cy:.2f} {ex:.2f},{ey:.2f} {sx:.2f},{ey:.2f}" '
                'class="dim-line" stroke-width="0.25" fill="none"/>'
            )
            parts.append(
                f'<text x="{tx:.2f}" y="{ey - 1.0:.2f}" class="punch-tag-text" '
                f'font-size="2.3" text-anchor="middle">{html.escape(self.callout)}</text>'
            )
        elif self.show_tag and self.tag:
            tx, ty = self._tag_position()
            parts.append(
                f'<text x="{tx:.2f}" y="{ty:.2f}" class="punch-tag-text" '
                f'font-size="2.2" text-anchor="start">{html.escape(self.tag)}</text>'
            )

        return f'<g class="punch-annotation">{"".join(parts)}</g>'


class BendTable(Table):
    """Engineering Bend Schedule table listing bend tags, directions, angles, radii, K, BA, BD."""

    def __init__(
        self,
        source: FlatPattern | Sequence[RecognizedBend],
        position: tuple[float, float] = (0.0, 0.0),
        *,
        title: str | None = None,
        include_k_factor: bool = True,
        include_deduction: bool = True,
        view: SheetView | None = None,
        sheet: DrawingSheet | None = None,
    ) -> None:
        if isinstance(source, FlatPattern):
            bends = list(source.bends)
            resolved_title = (
                title
                if title is not None
                else (
                    f"BEND SCHEDULE (t={_fmt_num(source.thickness, 2)}mm · "
                    f"BLANK {_fmt_num(source.blank_width, 1)}×{_fmt_num(source.blank_height, 1)}mm)"
                )
            )
        else:
            bends = list(source)
            resolved_title = title if title is not None else "BEND SCHEDULE"

        headers = ["TAG", "DIR", "ANGLE", "INNER R"]
        col_widths = [13.0, 14.0, 15.0, 16.0]
        alignments = ["center", "center", "right", "right"]
        if include_k_factor:
            headers.append("K")
            col_widths.append(13.0)
            alignments.append("right")
        headers.append("BA (mm)")
        col_widths.append(18.0)
        alignments.append("right")
        if include_deduction:
            headers.append("BD (mm)")
            col_widths.append(18.0)
            alignments.append("right")

        rows: list[list[Any]] = []
        cell_styles: dict[tuple[int, int], dict[str, Any]] = {}
        for r_idx, b in enumerate(bends):
            row: list[str] = [
                b.tag or f"B{r_idx + 1}",
                b.direction.value,
                f"{_fmt_num(b.angle_deg, 1)}°",
                f"R{_fmt_num(b.inner_radius, 2)}",
            ]
            if include_k_factor:
                row.append(_fmt_num(b.k_factor, 2))
            row.append(_fmt_num(b.bend_allowance, 2))
            if include_deduction:
                row.append(_fmt_num(b.bend_deduction, 2))
            rows.append(row)
            dir_cls = "bend-note-up" if b.direction == BendDirection.UP else "bend-note-down"
            cell_styles[(r_idx, 1)] = {"css_class": dir_cls, "font_weight": "700"}

        if not rows:
            rows = [["—", "NONE", "—", "—"] + ["—"] * (len(headers) - 4)]

        super().__init__(
            headers=headers,
            rows=rows,
            position=position,
            col_widths=col_widths,
            title=resolved_title,
            alignments=alignments,
            row_height=4.8,
            header_height=5.0,
            title_height=5.6,
            font_size=2.3,
            header_font_size=2.0,
            title_font_size=2.5,
            cell_padding=2.0,
            cell_styles=cell_styles,
            word_wrap=False,
            view=view,
            sheet=sheet,
        )


class PunchTable(Table):
    """Engineering Punch / Cutout Tooling Schedule (grouped summary or itemized coordinates)."""

    def __init__(
        self,
        source: FlatPattern | Sequence[RecognizedPunch],
        position: tuple[float, float] = (0.0, 0.0),
        *,
        title: str = "PUNCH TOOLING SCHEDULE",
        grouped: bool = True,
        view: SheetView | None = None,
        sheet: DrawingSheet | None = None,
    ) -> None:
        punches = list(source.punches) if isinstance(source, FlatPattern) else list(source)

        if grouped:
            headers = ["TAG", "TYPE", "SIZE (mm)", "ANGLE", "QTY"]
            col_widths = [18.0, 22.0, 26.0, 14.0, 12.0]
            alignments = ["left", "left", "left", "right", "right"]

            buckets: dict[tuple[str, str, float, str | None], list[RecognizedPunch]] = {}
            for p in punches:
                key = (
                    p.punch_type.value,
                    p.format_size(),
                    round(p.angle_deg, 1),
                    p.tool_id,
                )
                buckets.setdefault(key, []).append(p)

            rows: list[list[Any]] = []
            for p_type_str, size_str, ang_val, _ in buckets:
                group = buckets[(p_type_str, size_str, ang_val, _)]
                tags = ", ".join(p.tag for p in group if p.tag)
                if len(tags) > 10 and len(group) > 1:
                    tags = f"{group[0].tag}–{group[-1].tag}"
                ang_str = f"{_fmt_num(ang_val, 1)}°" if abs(ang_val) > 0.05 else "0°"
                rows.append([tags or "—", p_type_str, size_str, ang_str, str(len(group))])
        else:
            headers = ["TAG", "TYPE", "SIZE (mm)", "X (mm)", "Y (mm)"]
            col_widths = [14.0, 22.0, 26.0, 18.0, 18.0]
            alignments = ["center", "left", "left", "right", "right"]
            rows = [
                [
                    p.tag or f"P{i + 1}",
                    p.punch_type.value,
                    p.format_size(),
                    _fmt_num(p.center_2d[0], 2),
                    _fmt_num(p.center_2d[1], 2),
                ]
                for i, p in enumerate(punches)
            ]

        if not rows:
            rows = [["—", "NONE", "—", "—", "—"]]

        super().__init__(
            headers=headers,
            rows=rows,
            position=position,
            col_widths=col_widths,
            title=title,
            alignments=alignments,
            row_height=4.8,
            header_height=5.0,
            title_height=5.6,
            font_size=2.3,
            header_font_size=2.0,
            title_font_size=2.5,
            cell_padding=2.0,
            word_wrap=False,
            view=view,
            sheet=sheet,
        )
