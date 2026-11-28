"""3D B-Rep sheet metal feature recognition, bend allowance mechanics, and unfolding."""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

import build123d as bd
from build123d.topology import Shape
from OCP.gp import gp_Ax3, gp_Dir, gp_Pnt, gp_Trsf

if TYPE_CHECKING:
    pass

Point2D = tuple[float, float]


class BendDirection(Enum):
    """Bend fold direction relative to the flat pattern base plane (+Z normal)."""

    UP = "UP"
    DOWN = "DOWN"


class PunchType(Enum):
    """Standard sheet metal punch / laser cutout feature types."""

    ROUND = "ROUND"
    OBROUND = "OBROUND"
    SQUARE = "SQUARE"
    RECTANGLE = "RECTANGLE"
    D_HOLE = "D_HOLE"
    LOUVER = "LOUVER"
    EMBOSS = "EMBOSS"
    KNOCKOUT = "KNOCKOUT"
    CUSTOM = "CUSTOM"


K_FACTOR_PRESETS: dict[str, float] = {
    "aluminum_soft": 0.35,
    "aluminum_5052": 0.40,
    "aluminum_6061": 0.42,
    "steel_soft": 0.35,
    "steel_cold_rolled": 0.40,
    "steel_hard": 0.44,
    "stainless_304": 0.45,
    "stainless_316": 0.45,
    "copper": 0.38,
    "brass": 0.36,
}


def _fmt_num(val: float, decimals: int = 2) -> str:
    """Format a floating point number cleanly without trailing decimal zeros."""
    rounded = round(val, decimals)
    if abs(rounded) < 10 ** (-decimals):
        rounded = 0.0
    s = f"{rounded:.{decimals}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def din6935_k_factor(inner_radius: float, thickness: float) -> float:
    """Compute the neutral-axis K-factor per DIN 6935 for ``inner_radius`` and ``thickness``."""
    if thickness <= 0.0:
        raise ValueError(f"Sheet thickness must be positive, got {thickness}.")
    if inner_radius < 0.0:
        raise ValueError(f"Inner bend radius cannot be negative, got {inner_radius}.")
    if inner_radius <= 0.0:
        return 0.25
    ratio = inner_radius / thickness
    if ratio >= 5.0:
        return 0.50
    return max(0.25, min(0.50, 0.325 + 0.25 * math.log10(ratio)))


def resolve_k_factor(k_factor: float | str, inner_radius: float, thickness: float) -> float:
    """Resolve a numeric K-factor, ``'din6935'``/``'auto'``, or material preset name."""
    if isinstance(k_factor, (int, float)) and not isinstance(k_factor, bool):
        k_val = float(k_factor)
        if not (0.0 < k_val <= 1.0):
            raise ValueError(f"K-factor must be in (0, 1], got {k_factor}.")
        return k_val
    if isinstance(k_factor, str):
        key = k_factor.strip().lower().replace("-", "_").replace(" ", "_")
        if key in ("din6935", "din_6935", "auto"):
            return din6935_k_factor(inner_radius, thickness)
        if key in K_FACTOR_PRESETS:
            return K_FACTOR_PRESETS[key]
        raise ValueError(
            f"Unknown K-factor preset '{k_factor}'. Expected float in (0, 1], 'din6935', "
            f"or one of {sorted(K_FACTOR_PRESETS)}."
        )
    raise TypeError(f"Expected float or str for k_factor, got {type(k_factor).__name__}.")


def compute_bend_allowance(
    angle_deg: float, inner_radius: float, thickness: float, k_factor: float
) -> float:
    """Return neutral-axis arc length ``BA = rad(angle) * (R_i + K * t)`` (mm)."""
    return math.radians(abs(angle_deg)) * (inner_radius + k_factor * thickness)


def compute_outside_setback(angle_deg: float, inner_radius: float, thickness: float) -> float:
    """Return outside setback ``OSSB = (R_i + t) * tan(angle / 2)`` (mm)."""
    a = abs(angle_deg)
    if a >= 179.9:
        return inner_radius + thickness
    return (inner_radius + thickness) * math.tan(math.radians(a) / 2.0)


def compute_bend_deduction(
    angle_deg: float, inner_radius: float, thickness: float, k_factor: float
) -> float:
    """Return bend deduction ``BD = 2 * OSSB - BA`` (mm)."""
    ossb = compute_outside_setback(angle_deg, inner_radius, thickness)
    ba = compute_bend_allowance(angle_deg, inner_radius, thickness, k_factor)
    return 2.0 * ossb - ba


@dataclass
class RecognizedBend:
    """A recognized sheet metal bend mapped into 2D flat-pattern coordinates."""

    tag: str
    direction: BendDirection
    angle_deg: float
    inner_radius: float
    thickness: float
    k_factor: float
    bend_allowance: float
    bend_deduction: float
    outside_setback: float
    start_2d: Point2D
    end_2d: Point2D
    tangent1_start_2d: Point2D
    tangent1_end_2d: Point2D
    tangent2_start_2d: Point2D
    tangent2_end_2d: Point2D
    length: float
    parent_flange_id: int = 0
    child_flange_id: int = 0

    @property
    def midpoint_2d(self) -> Point2D:
        """Midpoint of the bend centerline in 2D flat-pattern space."""
        return (
            0.5 * (self.start_2d[0] + self.end_2d[0]),
            0.5 * (self.start_2d[1] + self.end_2d[1]),
        )

    @property
    def angle_line_deg(self) -> float:
        """Orientation angle (degrees) of the bend line in flat-pattern XY space."""
        return math.degrees(
            math.atan2(self.end_2d[1] - self.start_2d[1], self.end_2d[0] - self.start_2d[0])
        )

    def format_callout(self, include_tag: bool = True, include_allowance: bool = False) -> str:
        """Format standard shop-floor bend callout, e.g. ``'B1: UP 90° R2'``."""
        core = (
            f"{self.direction.value} {_fmt_num(self.angle_deg, 1)}° "
            f"R{_fmt_num(self.inner_radius, 2)}"
        )
        if include_allowance:
            core += f" (BA {_fmt_num(self.bend_allowance, 2)})"
        if include_tag and self.tag:
            return f"{self.tag}: {core}"
        return core


@dataclass
class RecognizedPunch:
    """A recognized or user-specified punch/cutout feature on a flat pattern."""

    tag: str
    punch_type: PunchType
    center_2d: Point2D
    width: float
    length: float
    angle_deg: float = 0.0
    corner_radius: float | None = None
    flat_distance: float | None = None
    tool_id: str | None = None
    note: str | None = None
    wire: bd.Wire | None = None

    def format_size(self) -> str:
        """Return concise manufacturing dimension summary for tables and callouts."""
        if self.punch_type == PunchType.ROUND:
            return f"⌀{_fmt_num(self.width, 2)}"
        if self.punch_type == PunchType.SQUARE:
            base = f"□{_fmt_num(self.width, 2)}"
            if self.corner_radius and self.corner_radius > 0.05:
                return f"{base} R{_fmt_num(self.corner_radius, 2)}"
            return base
        if self.punch_type == PunchType.D_HOLE:
            flat = self.flat_distance if self.flat_distance is not None else self.length
            return f"⌀{_fmt_num(self.width, 2)} / {_fmt_num(flat, 2)}"
        if self.punch_type in (PunchType.RECTANGLE, PunchType.OBROUND):
            base = f"{_fmt_num(self.length, 2)}×{_fmt_num(self.width, 2)}"
            if (
                self.punch_type == PunchType.RECTANGLE
                and self.corner_radius
                and self.corner_radius > 0.05
            ):
                return f"{base} R{_fmt_num(self.corner_radius, 2)}"
            return base
        if self.width > 0.0 and self.length > 0.0:
            return f"{_fmt_num(self.length, 2)}×{_fmt_num(self.width, 2)}"
        return self.note or self.punch_type.value

    def format_callout(self, include_tag: bool = True) -> str:
        """Format tooling callout string, e.g. ``'P1: OBROUND 16×6'``."""
        size = self.format_size()
        label = (
            size
            if self.punch_type == PunchType.ROUND
            else f"{self.punch_type.value} {size}".strip()
        )
        if self.tool_id:
            label = f"{label} [{self.tool_id}]"
        if include_tag and self.tag:
            return f"{self.tag}: {label}"
        return label


@dataclass
class RecognizedFlange:
    """A planar flange segment unfolded into 2D flat-pattern coordinates."""

    flange_id: int
    is_base: bool
    face_2d: bd.Face
    area: float
    depth: int = 0
    face_3d: bd.Face | None = None


@dataclass
class FlatPattern:
    """Unfolded 2D sheet metal blank with bends, punches, and manufacturing metadata."""

    shape_2d: Shape[Any]
    thickness: float
    k_factor_spec: float | str
    blank_width: float
    blank_height: float
    bends: list[RecognizedBend] = field(default_factory=list)
    punches: list[RecognizedPunch] = field(default_factory=list)
    flanges: list[RecognizedFlange] = field(default_factory=list)
    source_shape: Any | None = None

    def outer_wires(self) -> list[bd.Wire]:
        """Return outer perimeter wires of the unfolded blank."""
        wires: list[bd.Wire] = []
        for f in self.shape_2d.faces():
            ow = f.outer_wire()
            if ow is not None:
                wires.append(ow)
        if not wires:
            for w in self.shape_2d.wires():
                wires.append(w)
        return wires

    def inner_wires(self) -> list[bd.Wire]:
        """Return all internal cutout/hole wires of the unfolded blank."""
        wires: list[bd.Wire] = []
        for f in self.shape_2d.faces():
            wires.extend(f.inner_wires())
        return wires

    def add_bend(
        self,
        start_2d: Point2D,
        end_2d: Point2D,
        direction: BendDirection | str = BendDirection.UP,
        angle_deg: float = 90.0,
        inner_radius: float | None = None,
        *,
        k_factor: float | str | None = None,
        tag: str | None = None,
    ) -> RecognizedBend:
        """Append an explicit bend line in flat-pattern coordinates."""
        b_dir = (
            direction
            if isinstance(direction, BendDirection)
            else BendDirection(str(direction).strip().upper())
        )
        r_i = self.thickness if inner_radius is None else float(inner_radius)
        k_eff = resolve_k_factor(
            self.k_factor_spec if k_factor is None else k_factor, r_i, self.thickness
        )
        ba = compute_bend_allowance(angle_deg, r_i, self.thickness, k_eff)
        ossb = compute_outside_setback(angle_deg, r_i, self.thickness)
        bd_val = compute_bend_deduction(angle_deg, r_i, self.thickness, k_eff)

        sx, sy = float(start_2d[0]), float(start_2d[1])
        ex, ey = float(end_2d[0]), float(end_2d[1])
        length = math.hypot(ex - sx, ey - sy)
        nx, ny = (-(ey - sy) / length, (ex - sx) / length) if length > 1e-9 else (0.0, 1.0)
        half_ba = ba * 0.5
        bend = RecognizedBend(
            tag=tag or f"B{len(self.bends) + 1}",
            direction=b_dir,
            angle_deg=float(angle_deg),
            inner_radius=r_i,
            thickness=self.thickness,
            k_factor=k_eff,
            bend_allowance=ba,
            bend_deduction=bd_val,
            outside_setback=ossb,
            start_2d=(sx, sy),
            end_2d=(ex, ey),
            tangent1_start_2d=(sx - nx * half_ba, sy - ny * half_ba),
            tangent1_end_2d=(ex - nx * half_ba, ey - ny * half_ba),
            tangent2_start_2d=(sx + nx * half_ba, sy + ny * half_ba),
            tangent2_end_2d=(ex + nx * half_ba, ey + ny * half_ba),
            length=length,
        )
        self.bends.append(bend)
        return bend

    def add_punch(
        self,
        center_2d: Point2D,
        punch_type: PunchType | str = PunchType.CUSTOM,
        width: float = 0.0,
        length: float = 0.0,
        *,
        angle_deg: float = 0.0,
        corner_radius: float | None = None,
        flat_distance: float | None = None,
        tool_id: str | None = None,
        note: str | None = None,
        tag: str | None = None,
    ) -> RecognizedPunch:
        """Append a manual punch/forming marker (e.g. louver, emboss, knockout)."""
        p_type = (
            punch_type
            if isinstance(punch_type, PunchType)
            else PunchType(str(punch_type).strip().upper())
        )
        punch = RecognizedPunch(
            tag=tag or f"P{len(self.punches) + 1}",
            punch_type=p_type,
            center_2d=(float(center_2d[0]), float(center_2d[1])),
            width=float(width),
            length=float(length) if length > 0.0 else float(width),
            angle_deg=float(angle_deg),
            corner_radius=corner_radius,
            flat_distance=flat_distance,
            tool_id=tool_id,
            note=note,
        )
        self.punches.append(punch)
        return punch

    @classmethod
    def from_flat_shape(
        cls,
        shape: Shape[Any],
        *,
        thickness: float = 1.0,
        k_factor: float | str = "din6935",
        bends: Sequence[RecognizedBend] | None = None,
        punches: Sequence[RecognizedPunch] | None = None,
        recognize_punches: bool = True,
    ) -> FlatPattern:
        """Wrap an already-flat 2D ``Face`` or ``Compound`` in a ``FlatPattern``."""
        norm_shape, shift_xy = _normalize_shape_to_xy_origin(shape)
        bb = norm_shape.bounding_box()
        blank_w = float(bb.size.X)
        blank_h = float(bb.size.Y)

        bend_list = (
            [_shift_bend(b, shift_xy[0], shift_xy[1]) for b in bends] if bends is not None else []
        )
        if punches is not None:
            punch_list = [_shift_punch(p, shift_xy[0], shift_xy[1]) for p in punches]
        elif recognize_punches:
            punch_list = recognize_flat_punches(norm_shape)
        else:
            punch_list = []

        flanges = [
            RecognizedFlange(flange_id=i, is_base=(i == 0), face_2d=f, area=float(f.area), depth=0)
            for i, f in enumerate(norm_shape.faces())
        ]
        return cls(
            shape_2d=norm_shape,
            thickness=float(thickness),
            k_factor_spec=k_factor,
            blank_width=blank_w,
            blank_height=blank_h,
            bends=bend_list,
            punches=punch_list,
            flanges=flanges,
            source_shape=shape,
        )

    def export_dxf(
        self,
        filepath: str,
        *,
        include_bend_tangents: bool = False,
        include_etch_labels: bool = True,
        layers: dict[str, str] | None = None,
        dxfversion: str = "R2010",
    ) -> None:
        """Export this 1:1 flat pattern to a multi-layer CNC/CAM DXF file."""
        from build123d_techdraw.renderers.dxf import DXFRenderer

        DXFRenderer.export_flat_pattern_to_dxf(
            self,
            filepath,
            include_bend_tangents=include_bend_tangents,
            include_etch_labels=include_etch_labels,
            layers=layers,
            dxfversion=dxfversion,
        )


# ---------------------------------------------------------------------------
# Internal geometry & topology helpers
# ---------------------------------------------------------------------------


def _shift_point(pt: Point2D, dx: float, dy: float) -> Point2D:
    return (pt[0] + dx, pt[1] + dy)


def _rotate_point_90(pt: Point2D) -> Point2D:
    return (-pt[1], pt[0])


def _shift_bend(b: RecognizedBend, dx: float, dy: float) -> RecognizedBend:
    return RecognizedBend(
        tag=b.tag,
        direction=b.direction,
        angle_deg=b.angle_deg,
        inner_radius=b.inner_radius,
        thickness=b.thickness,
        k_factor=b.k_factor,
        bend_allowance=b.bend_allowance,
        bend_deduction=b.bend_deduction,
        outside_setback=b.outside_setback,
        start_2d=_shift_point(b.start_2d, dx, dy),
        end_2d=_shift_point(b.end_2d, dx, dy),
        tangent1_start_2d=_shift_point(b.tangent1_start_2d, dx, dy),
        tangent1_end_2d=_shift_point(b.tangent1_end_2d, dx, dy),
        tangent2_start_2d=_shift_point(b.tangent2_start_2d, dx, dy),
        tangent2_end_2d=_shift_point(b.tangent2_end_2d, dx, dy),
        length=b.length,
        parent_flange_id=b.parent_flange_id,
        child_flange_id=b.child_flange_id,
    )


def _rotate_bend_90(b: RecognizedBend) -> RecognizedBend:
    return RecognizedBend(
        tag=b.tag,
        direction=b.direction,
        angle_deg=b.angle_deg,
        inner_radius=b.inner_radius,
        thickness=b.thickness,
        k_factor=b.k_factor,
        bend_allowance=b.bend_allowance,
        bend_deduction=b.bend_deduction,
        outside_setback=b.outside_setback,
        start_2d=_rotate_point_90(b.start_2d),
        end_2d=_rotate_point_90(b.end_2d),
        tangent1_start_2d=_rotate_point_90(b.tangent1_start_2d),
        tangent1_end_2d=_rotate_point_90(b.tangent1_end_2d),
        tangent2_start_2d=_rotate_point_90(b.tangent2_start_2d),
        tangent2_end_2d=_rotate_point_90(b.tangent2_end_2d),
        length=b.length,
        parent_flange_id=b.parent_flange_id,
        child_flange_id=b.child_flange_id,
    )


def _shift_punch(p: RecognizedPunch, dx: float, dy: float) -> RecognizedPunch:
    return RecognizedPunch(
        tag=p.tag,
        punch_type=p.punch_type,
        center_2d=_shift_point(p.center_2d, dx, dy),
        width=p.width,
        length=p.length,
        angle_deg=p.angle_deg,
        corner_radius=p.corner_radius,
        flat_distance=p.flat_distance,
        tool_id=p.tool_id,
        note=p.note,
        wire=p.wire,
    )


def _normalize_shape_to_xy_origin(shape: Shape[Any]) -> tuple[Shape[Any], Point2D]:
    """Flatten a 2D/planar shape onto Z=0 with bottom-left bounding corner at (0, 0)."""
    target: Shape[Any] = shape
    faces = list(shape.faces())
    if faces:
        n = faces[0].normal_at()
        if abs(abs(float(n.Z)) - 1.0) > 1e-3:
            pl = bd.Plane(faces[0])
            local = pl.to_local_coords(shape)
            if isinstance(local, Shape):
                target = local
    bb = target.bounding_box()
    dx = -float(bb.min.X)
    dy = -float(bb.min.Y)
    dz = -float(bb.min.Z)
    if abs(dx) > 1e-9 or abs(dy) > 1e-9 or abs(dz) > 1e-9:
        moved = target.moved(bd.Location((dx, dy, dz)))
        if isinstance(moved, Shape):
            target = moved
    return target, (dx, dy)


def _build_edge_adjacency(
    faces: Sequence[bd.Face],
) -> dict[int, list[tuple[bd.Edge, list[int]]]]:
    """Build an edge->face-index lookup using OCP ``IsSame`` with coincident-line fallback."""
    buckets: dict[int, list[tuple[bd.Edge, list[int]]]] = {}
    for fi, face in enumerate(faces):
        for edge in face.edges():
            if edge.wrapped is None:
                continue
            h = hash(edge)
            bucket = buckets.setdefault(h, [])
            for key_edge, face_indices in bucket:
                if key_edge.wrapped is not None and edge.wrapped.IsSame(key_edge.wrapped):
                    if fi not in face_indices:
                        face_indices.append(fi)
                    break
            else:
                bucket.append((edge, [fi]))

    # Merge coincident straight edges from unsewn shells whose faces don't share TopoDS_Edge objects
    geom_groups: dict[
        tuple[tuple[float, float, float], tuple[float, float, float]], list[list[int]]
    ] = {}
    for bucket in buckets.values():
        for edge, face_indices in bucket:
            if len(face_indices) == 1 and edge.geom_type == bd.GeomType.LINE:
                p0 = edge.start_point()
                p1 = edge.end_point()
                k0 = (round(float(p0.X), 3), round(float(p0.Y), 3), round(float(p0.Z), 3))
                k1 = (round(float(p1.X), 3), round(float(p1.Y), 3), round(float(p1.Z), 3))
                sig = (k0, k1) if k0 <= k1 else (k1, k0)
                geom_groups.setdefault(sig, []).append(face_indices)

    for lists in geom_groups.values():
        if len(lists) > 1:
            merged: list[int] = []
            for lst in lists:
                for fi in lst:
                    if fi not in merged:
                        merged.append(fi)
            for lst in lists:
                lst[:] = merged

    return buckets


def _faces_sharing_edge(
    edge: bd.Edge,
    buckets: dict[int, list[tuple[bd.Edge, list[int]]]],
) -> list[int]:
    """Return indices of all faces adjacent to ``edge``."""
    if edge.wrapped is None:
        return []
    for key_edge, face_indices in buckets.get(hash(edge), []):
        if key_edge.wrapped is not None and edge.wrapped.IsSame(key_edge.wrapped):
            return face_indices
    return []


def _face_uv_bbox(
    face: bd.Face,
    origin: bd.Vector,
    u_dir: bd.Vector,
    v_dir: bd.Vector,
) -> tuple[float, float, float, float]:
    """Project a face's vertices onto plane basis ``(u_dir, v_dir)`` relative to ``origin``."""
    us: list[float] = []
    vs: list[float] = []
    for vx in face.vertices():
        rel = bd.Vector(vx.X, vx.Y, vx.Z) - origin
        us.append(float(rel.dot(u_dir)))
        vs.append(float(rel.dot(v_dir)))
    if not us:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(us), max(us), min(vs), max(vs))


def _analyze_planar_pairs(
    faces: Sequence[bd.Face],
) -> tuple[float, dict[int, int]]:
    """Infer uniform sheet thickness and pair every wall face with its opposite wall face."""
    planar_info: list[tuple[int, bd.Face, bd.Vector, bd.Vector, float, bd.Vector, bd.Vector]] = []
    for idx, face in enumerate(faces):
        if face.geom_type != bd.GeomType.PLANE:
            continue
        try:
            normal = face.normal_at().normalized()
            center = face.center()
            pl = bd.Plane(origin=center, z_dir=normal)
            planar_info.append((idx, face, normal, center, float(face.area), pl.x_dir, pl.y_dir))
        except Exception:
            continue

    if len(planar_info) < 2:
        raise ValueError("Cannot detect sheet metal thickness: fewer than 2 planar faces found.")

    best_partner: dict[int, tuple[int, float, float]] = {}
    for pos_a, (ia, fa, na, ca, area_a, ua, va) in enumerate(planar_info):
        a_u0, a_u1, a_v0, a_v1 = _face_uv_bbox(fa, ca, ua, va)
        for pos_b, (ib, fb, nb, cb, area_b, _, _) in enumerate(planar_info):
            if pos_a == pos_b:
                continue
            if float(na.dot(nb)) > -0.995:
                continue
            dist = float((ca - cb).dot(na))
            if dist <= 1e-3:
                continue
            b_u0, b_u1, b_v0, b_v1 = _face_uv_bbox(fb, ca, ua, va)
            ov_u = max(0.0, min(a_u1, b_u1) - max(a_u0, b_u0))
            ov_v = max(0.0, min(a_v1, b_v1) - max(a_v0, b_v0))
            ov_area = ov_u * ov_v
            if ov_area <= 0.25 * min(area_a, area_b):
                continue
            prev = best_partner.get(ia)
            if prev is None or dist < prev[1]:
                best_partner[ia] = (ib, dist, min(area_a, area_b))

    if not best_partner:
        raise ValueError(
            "Cannot detect sheet metal thickness: no overlapping parallel opposing wall pairs found."
        )

    # Cluster distances within 0.02 mm weighted by overlapping wall area.
    clusters: list[tuple[float, float, float]] = []  # (weighted_sum, total_weight, mean_dist)
    for _, dist, weight in best_partner.values():
        matched_idx = -1
        for ci, (_, _, mean_d) in enumerate(clusters):
            if abs(dist - mean_d) <= 0.02:
                matched_idx = ci
                break
        if matched_idx >= 0:
            ws, tw, _ = clusters[matched_idx]
            ws += dist * weight
            tw += weight
            clusters[matched_idx] = (ws, tw, ws / tw)
        else:
            clusters.append((dist * weight, weight, dist))

    _, _, thickness = max(clusters, key=lambda c: c[1])
    tol = max(0.05, 0.05 * thickness)

    opposite_wall: dict[int, int] = {}
    for ia, (ib, dist, _) in best_partner.items():
        if abs(dist - thickness) > tol:
            continue
        partner_b = best_partner.get(ib)
        if partner_b is not None and partner_b[0] == ia:
            opposite_wall[ia] = ib
            opposite_wall[ib] = ia

    # Fallback pass for slightly trimmed opposing walls that weren't mutual best matches.
    for ia, (ib, dist, _) in best_partner.items():
        if ia not in opposite_wall and ib not in opposite_wall and abs(dist - thickness) <= tol:
            opposite_wall[ia] = ib
            opposite_wall[ib] = ia

    return float(thickness), opposite_wall


def detect_sheet_thickness(shape: Shape[Any]) -> float:
    """Detect uniform sheet thickness (mm) from parallel overlapping opposite faces."""
    faces = list(shape.faces())
    thickness, _ = _analyze_planar_pairs(faces)
    return thickness


def _vec_to_gp_pnt(v: bd.Vector) -> gp_Pnt:
    return gp_Pnt(float(v.X), float(v.Y), float(v.Z))


def _vec_to_gp_dir(v: bd.Vector) -> gp_Dir:
    vn = v.normalized()
    return gp_Dir(float(vn.X), float(vn.Y), float(vn.Z))


def _transform_point(pt: bd.Vector, trsf: gp_Trsf) -> Point2D:
    gp_p = gp_Pnt(float(pt.X), float(pt.Y), float(pt.Z))
    gp_p.Transform(trsf)
    return (float(gp_p.X()), float(gp_p.Y()))


def _pick_base_face_index(
    faces: Sequence[bd.Face],
    wall_indices: Sequence[int],
    base_face: bd.Face | None,
) -> int:
    """Select the root stationary flange face index for unfolding."""
    if base_face is not None:
        if base_face.wrapped is not None:
            for idx in wall_indices:
                fw = faces[idx].wrapped
                if fw is not None and fw.IsSame(base_face.wrapped):
                    return idx
            for idx, f in enumerate(faces):
                if (
                    f.geom_type == bd.GeomType.PLANE
                    and f.wrapped is not None
                    and f.wrapped.IsSame(base_face.wrapped)
                ):
                    return idx
        bc = base_face.center()
        bn = base_face.normal_at().normalized()
        best_idx = max(
            wall_indices,
            key=lambda idx: (
                float(faces[idx].normal_at().normalized().dot(bn)),
                -float((faces[idx].center() - bc).length),
            ),
        )
        return best_idx

    max_area = max(float(faces[idx].area) for idx in wall_indices)
    candidates = [idx for idx in wall_indices if float(faces[idx].area) >= max_area * 0.99]

    def _orientation_score(idx: int) -> tuple[float, float, float, float]:
        n = faces[idx].normal_at().normalized()
        return (float(faces[idx].area), float(n.Z), -float(n.Y), float(n.X))

    return max(candidates, key=_orientation_score)


def _pick_root_x_dir(
    base_face: bd.Face,
    base_idx: int,
    base_normal: bd.Vector,
    faces: Sequence[bd.Face],
    edge_buckets: dict[int, list[tuple[bd.Edge, list[int]]]],
) -> bd.Vector:
    """Choose a clean in-plane X-axis for the unfolded root frame."""
    best_dir: bd.Vector | None = None
    best_score = (-1, -1.0)
    for edge in base_face.edges():
        if edge.geom_type != bd.GeomType.LINE:
            continue
        p0 = edge.start_point()
        p1 = edge.end_point()
        d = p1 - p0
        if d.length < 1e-6:
            continue
        d_norm = d.normalized()
        # Project out normal noise
        d_in = d_norm - base_normal * float(d_norm.dot(base_normal))
        if d_in.length < 1e-6:
            continue
        d_in = d_in.normalized()
        adj = _faces_sharing_edge(edge, edge_buckets)
        has_cyl = any(fi != base_idx and faces[fi].geom_type == bd.GeomType.CYLINDER for fi in adj)
        score = (1 if has_cyl else 0, float(edge.length))
        if score > best_score:
            best_score = score
            best_dir = d_in

    if best_dir is not None:
        # If the longest bend edge is nearly horizontal/vertical in world, align cleanly
        cand = best_dir
        if abs(cand.X) < abs(cand.Y):
            cand = base_normal.cross(cand).normalized()
        if cand.X < 0.0:
            cand = cand * -1.0
        return cand

    fallback_ref = bd.Vector(1.0, 0.0, 0.0)
    if abs(float(base_normal.dot(fallback_ref))) > 0.9:
        fallback_ref = bd.Vector(0.0, 1.0, 0.0)
    x_dir = fallback_ref - base_normal * float(fallback_ref.dot(base_normal))
    return x_dir.normalized()


def _unfold_shape_core(
    faces: Sequence[bd.Face],
    wall_faces: set[int],
    opposite_wall: dict[int, int],
    thickness: float,
    is_shell: bool,
    k_factor_spec: float | str,
    base_face: bd.Face | None,
) -> tuple[Shape[Any], list[RecognizedFlange], list[RecognizedBend]]:
    """Core BFS unfolder returning ``(merged_shape_2d, flanges, bends)``."""
    edge_buckets = _build_edge_adjacency(faces)
    wall_list = sorted(wall_faces)
    base_idx = _pick_base_face_index(faces, wall_list, base_face)

    f0 = faces[base_idx]
    n0 = f0.normal_at().normalized()
    c0 = f0.center()
    x0 = _pick_root_x_dir(f0, base_idx, n0, faces, edge_buckets)

    t0 = gp_Trsf()
    t0.SetDisplacement(
        gp_Ax3(_vec_to_gp_pnt(c0), _vec_to_gp_dir(n0), _vec_to_gp_dir(x0)),
        gp_Ax3(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0), gp_Dir(1.0, 0.0, 0.0)),
    )

    visited_walls: set[int] = {base_idx}
    if base_idx in opposite_wall:
        visited_walls.add(opposite_wall[base_idx])
    visited_cyls: set[int] = set()

    transforms: dict[int, gp_Trsf] = {base_idx: t0}
    flange_id_by_face: dict[int, int] = {base_idx: 0}
    f0_moved = f0.moved(bd.Location(t0))
    flanges: list[RecognizedFlange] = [
        RecognizedFlange(
            flange_id=0,
            is_base=True,
            face_2d=f0_moved,
            area=float(f0.area),
            depth=0,
            face_3d=f0,
        )
    ]
    bend_strips: list[bd.Face] = []
    bends: list[RecognizedBend] = []

    queue: deque[tuple[int, int]] = deque([(base_idx, 0)])

    while queue:
        fi, depth = queue.popleft()
        face_i = faces[fi]
        n_i = face_i.normal_at().normalized()
        t_i = transforms[fi]
        parent_fid = flange_id_by_face[fi]

        for e1 in face_i.edges():
            if e1.geom_type != bd.GeomType.LINE:
                continue
            p1_start = e1.start_point()
            p1_end = e1.end_point()
            e1_vec = p1_end - p1_start
            if e1_vec.length < 1e-4:
                continue
            e1_dir = e1_vec.normalized()

            adj_e1 = _faces_sharing_edge(e1, edge_buckets)
            cyl_candidates = [
                ci for ci in adj_e1 if ci != fi and faces[ci].geom_type == bd.GeomType.CYLINDER
            ]
            for ci in cyl_candidates:
                if ci in visited_cyls:
                    continue
                cyl_face = faces[ci]
                axis = cyl_face.axis_of_rotation
                if axis is None:
                    continue
                u_cyl = bd.Vector(axis.direction).normalized()
                if abs(float(u_cyl.dot(e1_dir))) <= 0.99:
                    continue

                mid_e1 = e1.center()
                try:
                    n_cyl_1 = cyl_face.normal_at(mid_e1).normalized()
                except Exception:
                    continue
                if float(n_cyl_1.dot(n_i)) <= 0.95:
                    continue

                best_e2: tuple[bd.Edge, int, bd.Vector, bd.Vector] | None = None
                for e2 in cyl_face.edges():
                    if e2.geom_type != bd.GeomType.LINE:
                        continue
                    if (
                        e1.wrapped is not None
                        and e2.wrapped is not None
                        and e2.wrapped.IsSame(e1.wrapped)
                    ):
                        continue
                    e2_vec = e2.end_point() - e2.start_point()
                    if e2_vec.length < 1e-4:
                        continue
                    if abs(float(u_cyl.dot(e2_vec.normalized()))) <= 0.99:
                        continue
                    adj_e2 = _faces_sharing_edge(e2, edge_buckets)
                    for fj in adj_e2:
                        if fj in (ci, fi) or fj == opposite_wall.get(fi):
                            continue
                        if fj not in wall_faces:
                            continue
                        n_j = faces[fj].normal_at().normalized()
                        mid_e2 = e2.center()
                        try:
                            n_cyl_2 = cyl_face.normal_at(mid_e2).normalized()
                        except Exception:
                            continue
                        if float(n_cyl_2.dot(n_j)) > 0.95:
                            best_e2 = (e2, fj, n_j, mid_e2)
                            break
                    if best_e2 is not None:
                        break

                if best_e2 is None:
                    continue
                e2, fj, n_j, mid_e2 = best_e2

                ax_pos = bd.Vector(axis.position)
                foot_1 = ax_pos + u_cyl * float((mid_e1 - ax_pos).dot(u_cyl))
                r_vec = foot_1 - mid_e1
                raw_radius = cyl_face.radius
                if raw_radius is None:
                    continue
                cyl_radius = float(raw_radius)
                if float(r_vec.dot(n_i)) > 0.0:
                    direction = BendDirection.UP
                    inner_radius = cyl_radius
                else:
                    direction = BendDirection.DOWN
                    if not is_shell and cyl_radius < thickness - 0.05:
                        continue
                    inner_radius = max(0.0, cyl_radius - thickness)

                dot_nn = max(-1.0, min(1.0, float(n_i.dot(n_j))))
                angle_deg = math.degrees(math.acos(dot_nn))
                if angle_deg < 1.0:
                    continue

                k_val = resolve_k_factor(k_factor_spec, inner_radius, thickness)
                ba = compute_bend_allowance(angle_deg, inner_radius, thickness, k_val)
                ossb = compute_outside_setback(angle_deg, inner_radius, thickness)
                bd_val = compute_bend_deduction(angle_deg, inner_radius, thickness, k_val)

                u = u_cyl
                v_i = n_i.cross(u)
                if v_i.length < 1e-6:
                    continue
                v_i = v_i.normalized()
                if float((cyl_face.center() - mid_e1).dot(v_i)) < 0.0:
                    u = u * -1.0
                    v_i = n_i.cross(u).normalized()

                p_tan_i = mid_e1
                p_tan_j = mid_e2 + u * float((mid_e1 - mid_e2).dot(u))
                p_dest = p_tan_i + v_i * ba

                step_trsf = gp_Trsf()
                step_trsf.SetDisplacement(
                    gp_Ax3(_vec_to_gp_pnt(p_tan_j), _vec_to_gp_dir(n_j), _vec_to_gp_dir(u)),
                    gp_Ax3(_vec_to_gp_pnt(p_dest), _vec_to_gp_dir(n_i), _vec_to_gp_dir(u)),
                )
                t_j = t_i.Multiplied(step_trsf)

                e1_pts = sorted([p1_start, p1_end], key=lambda p: float(p.dot(u)))
                e2_pts = sorted([e2.start_point(), e2.end_point()], key=lambda p: float(p.dot(u)))
                p1a = _transform_point(e1_pts[0], t_i)
                p1b = _transform_point(e1_pts[1], t_i)
                p2a = _transform_point(e2_pts[0], t_j)
                p2b = _transform_point(e2_pts[1], t_j)

                try:
                    strip_wire = bd.Wire.make_polygon(
                        [
                            (p1a[0], p1a[1], 0.0),
                            (p1b[0], p1b[1], 0.0),
                            (p2b[0], p2b[1], 0.0),
                            (p2a[0], p2a[1], 0.0),
                        ]
                    )
                    bend_strips.append(bd.Face(strip_wire))
                except Exception:
                    pass

                if fj not in visited_walls:
                    visited_walls.add(fj)
                    if fj in opposite_wall:
                        visited_walls.add(opposite_wall[fj])
                    child_fid = len(flanges)
                    flange_id_by_face[fj] = child_fid
                    transforms[fj] = t_j
                    fj_moved = faces[fj].moved(bd.Location(t_j))
                    flanges.append(
                        RecognizedFlange(
                            flange_id=child_fid,
                            is_base=False,
                            face_2d=fj_moved,
                            area=float(faces[fj].area),
                            depth=depth + 1,
                            face_3d=faces[fj],
                        )
                    )
                    queue.append((fj, depth + 1))
                else:
                    child_fid = flange_id_by_face.get(fj, parent_fid)

                visited_cyls.add(ci)
                c_start = (0.5 * (p1a[0] + p2a[0]), 0.5 * (p1a[1] + p2a[1]))
                c_end = (0.5 * (p1b[0] + p2b[0]), 0.5 * (p1b[1] + p2b[1]))
                bends.append(
                    RecognizedBend(
                        tag="",
                        direction=direction,
                        angle_deg=angle_deg,
                        inner_radius=inner_radius,
                        thickness=thickness,
                        k_factor=k_val,
                        bend_allowance=ba,
                        bend_deduction=bd_val,
                        outside_setback=ossb,
                        start_2d=c_start,
                        end_2d=c_end,
                        tangent1_start_2d=p1a,
                        tangent1_end_2d=p1b,
                        tangent2_start_2d=p2a,
                        tangent2_end_2d=p2b,
                        length=math.hypot(c_end[0] - c_start[0], c_end[1] - c_start[1]),
                        parent_flange_id=parent_fid,
                        child_flange_id=child_fid,
                    )
                )

    all_faces_2d = [fl.face_2d for fl in flanges] + bend_strips
    if len(all_faces_2d) == 1:
        merged: Shape[Any] = all_faces_2d[0]
    else:
        try:
            fused = all_faces_2d[0].fuse(*all_faces_2d[1:]).clean()
            merged = (
                fused
                if isinstance(fused, Shape) and len(fused.faces()) >= 1
                else bd.Compound(all_faces_2d)
            )
        except Exception:
            merged = bd.Compound(all_faces_2d)

    return merged, flanges, bends


def _classify_inner_wire(wire: bd.Wire) -> RecognizedPunch:
    """Classify an internal closed 2D wire into a standard sheet metal punch/cutout."""
    edges = list(wire.edges())
    bb = wire.bounding_box()
    cx = 0.5 * (float(bb.min.X) + float(bb.max.X))
    cy = 0.5 * (float(bb.min.Y) + float(bb.max.Y))
    bb_w = float(bb.size.X)
    bb_h = float(bb.size.Y)

    # 1. Single full circle
    if len(edges) == 1 and edges[0].geom_type == bd.GeomType.CIRCLE:
        e = edges[0]
        c = e.arc_center
        dia = 2.0 * float(e.radius)
        return RecognizedPunch(
            tag="",
            punch_type=PunchType.ROUND,
            center_2d=(float(c.X), float(c.Y)),
            width=dia,
            length=dia,
            angle_deg=0.0,
            wire=wire,
        )

    line_edges = [e for e in edges if e.geom_type == bd.GeomType.LINE]
    arc_edges = [e for e in edges if e.geom_type == bd.GeomType.CIRCLE]

    # 2. Obround / stadium slot: 2 parallel equal lines + 2 ~180 deg arcs of equal radius
    if len(line_edges) == 2 and len(arc_edges) == 2 and len(edges) == 4:
        r0 = float(arc_edges[0].radius)
        r1 = float(arc_edges[1].radius)
        l0 = float(line_edges[0].length)
        l1 = float(line_edges[1].length)
        if abs(r0 - r1) <= 0.05 and abs(l0 - l1) <= 0.1 and r0 > 1e-4:
            d0 = (line_edges[0].end_point() - line_edges[0].start_point()).normalized()
            d1 = (line_edges[1].end_point() - line_edges[1].start_point()).normalized()
            if abs(float(d0.dot(d1))) > 0.99:
                c0 = arc_edges[0].arc_center
                c1 = arc_edges[1].arc_center
                c_dist = math.hypot(float(c1.X - c0.X), float(c1.Y - c0.Y))
                slot_w = 2.0 * r0
                slot_l = c_dist + slot_w
                ang = math.degrees(math.atan2(float(d0.Y), float(d0.X)))
                while ang <= -90.0:
                    ang += 180.0
                while ang > 90.0:
                    ang -= 180.0
                return RecognizedPunch(
                    tag="",
                    punch_type=PunchType.OBROUND,
                    center_2d=(0.5 * float(c0.X + c1.X), 0.5 * float(c0.Y + c1.Y)),
                    width=slot_w,
                    length=slot_l,
                    angle_deg=ang,
                    corner_radius=r0,
                    wire=wire,
                )

    # 3. D-hole: 1 arc + 1 chord line, or 1-2 arcs + 1-2 parallel chords on same circle
    if len(edges) in (2, 4) and len(arc_edges) in (1, 2) and len(line_edges) == len(arc_edges):
        radii = [float(a.radius) for a in arc_edges]
        centers = [a.arc_center for a in arc_edges]
        if max(radii) - min(radii) <= 0.05 and all(
            math.hypot(float(c.X - centers[0].X), float(c.Y - centers[0].Y)) <= 0.05
            for c in centers
        ):
            r = radii[0]
            c_pt = centers[0]
            d_line = (line_edges[0].end_point() - line_edges[0].start_point()).normalized()
            n_line = bd.Vector(-float(d_line.Y), float(d_line.X), 0.0)
            mid_line = line_edges[0].center()
            chord_off = abs(float((mid_line - c_pt).dot(n_line)))
            flat_dist = 2.0 * chord_off if len(line_edges) == 2 else r + chord_off
            ang = math.degrees(math.atan2(float(d_line.Y), float(d_line.X)))
            while ang <= -90.0:
                ang += 180.0
            while ang > 90.0:
                ang -= 180.0
            return RecognizedPunch(
                tag="",
                punch_type=PunchType.D_HOLE,
                center_2d=(float(c_pt.X), float(c_pt.Y)),
                width=2.0 * r,
                length=flat_dist,
                angle_deg=ang,
                flat_distance=flat_dist,
                wire=wire,
            )

    # 4. Sharp or corner-filleted square / rectangle (4 straight sides, optionally 4 equal corner arcs)
    if len(line_edges) == 4 and len(arc_edges) in (0, 4) and len(edges) == 4 + len(arc_edges):
        dirs = [(e.end_point() - e.start_point()).normalized() for e in line_edges]
        # Pair opposite sides (parallel) and adjacent sides (perpendicular)
        pair0 = [i for i in range(4) if abs(float(dirs[0].dot(dirs[i]))) > 0.99]
        pair1 = [i for i in range(4) if abs(float(dirs[0].dot(dirs[i]))) < 0.05]
        if len(pair0) == 2 and len(pair1) == 2:
            d0 = dirs[pair0[0]]
            d1 = dirs[pair1[0]]
            if abs(float(d0.dot(d1))) < 0.05:
                # True span along d0 and d1
                pts = [bd.Vector(v.X, v.Y, 0.0) for v in wire.vertices()]
                if not pts:
                    pts = [e.start_point() for e in line_edges]
                u_vals = [float(p.dot(d0)) for p in pts]
                v_vals = [float(p.dot(d1)) for p in pts]
                span0 = max(u_vals) - min(u_vals)
                span1 = max(v_vals) - min(v_vals)
                corner_r: float | None = None
                if arc_edges:
                    ar_vals = [float(a.radius) for a in arc_edges if a.radius is not None]
                    corner_r = (
                        ar_vals[0] if ar_vals and max(ar_vals) - min(ar_vals) <= 0.05 else None
                    )
                if not arc_edges or corner_r is not None:
                    if span0 >= span1:
                        rect_l, rect_w, major_d = span0, span1, d0
                    else:
                        rect_l, rect_w, major_d = span1, span0, d1
                    ang = math.degrees(math.atan2(float(major_d.Y), float(major_d.X)))
                    while ang <= -90.0:
                        ang += 180.0
                    while ang > 90.0:
                        ang -= 180.0
                    p_type = (
                        PunchType.SQUARE if abs(rect_l - rect_w) <= 0.05 else PunchType.RECTANGLE
                    )
                    return RecognizedPunch(
                        tag="",
                        punch_type=p_type,
                        center_2d=(cx, cy),
                        width=rect_w,
                        length=rect_l,
                        angle_deg=ang,
                        corner_radius=corner_r,
                        wire=wire,
                    )

    # 5. Fallback custom profile
    return RecognizedPunch(
        tag="",
        punch_type=PunchType.CUSTOM,
        center_2d=(cx, cy),
        width=min(bb_w, bb_h),
        length=max(bb_w, bb_h),
        angle_deg=0.0,
        wire=wire,
    )


def recognize_flat_punches(shape_2d: Shape[Any]) -> list[RecognizedPunch]:
    """Recognize and tag all internal cutout/punch features in a 2D flat pattern."""
    raw: list[RecognizedPunch] = []
    for face in shape_2d.faces():
        for iw in face.inner_wires():
            raw.append(_classify_inner_wire(iw))
    raw.sort(key=lambda p: (round(p.center_2d[0], 1), round(p.center_2d[1], 1)))
    for idx, p in enumerate(raw, start=1):
        p.tag = f"P{idx}"
    return raw


def unfold_sheet_metal(
    shape: Shape[Any],
    *,
    k_factor: float | str = "din6935",
    thickness: float | None = None,
    base_face: bd.Face | None = None,
    recognize_punches: bool = True,
    align_longest_horizontal: bool = True,
) -> FlatPattern:
    """Unfold a 3D sheet metal solid or shell into a 2D ``FlatPattern`` with bend & punch data.

    Args:
        shape: 3D sheet metal ``Part``/``Solid``/``Shell`` or flat 2D ``Face``/``Compound``.
        k_factor: Numeric K-factor in ``(0, 1]``, ``'din6935'`` (default), or a preset in
            ``K_FACTOR_PRESETS``.
        thickness: Explicit sheet thickness in mm; inferred automatically for 3D solids if omitted.
        base_face: Optional planar face to keep stationary as the unfolding root.
        recognize_punches: Whether to classify internal cutouts into ``RecognizedPunch`` records.
        align_longest_horizontal: Rotate 90° in XY when the unfolded blank is taller than wide.
    """
    if not isinstance(shape, Shape):
        raise TypeError(f"Expected a build123d Shape, got {type(shape).__name__}.")

    solids = list(shape.solids())
    faces = list(shape.faces())
    cyl_faces = [f for f in faces if f.geom_type == bd.GeomType.CYLINDER]

    # Case 1: Flat 2D face/compound or flat plate with no bends
    if not solids and (len(faces) <= 1 or not cyl_faces):
        t_val = float(thickness) if thickness is not None else 1.0
        return FlatPattern.from_flat_shape(
            shape,
            thickness=t_val,
            k_factor=k_factor,
            recognize_punches=recognize_punches,
        )

    is_shell = not solids
    if is_shell:
        if thickness is None or thickness <= 0.0:
            raise ValueError(
                "Zero-thickness shell unfolding requires an explicit positive 'thickness' in mm."
            )
        t_val = float(thickness)
        wall_faces = {i for i, f in enumerate(faces) if f.geom_type == bd.GeomType.PLANE}
        opposite_wall: dict[int, int] = {}
    else:
        detected_t, opposite_wall = _analyze_planar_pairs(faces)
        t_val = float(thickness) if thickness is not None else detected_t
        if t_val <= 0.0:
            raise ValueError(f"Sheet thickness must be positive, got {t_val}.")
        wall_faces = set(opposite_wall.keys())
        if not wall_faces:
            raise ValueError("No valid constant-thickness planar flange pairs found.")

    merged, flanges, bends = _unfold_shape_core(
        faces=faces,
        wall_faces=wall_faces,
        opposite_wall=opposite_wall,
        thickness=t_val,
        is_shell=is_shell,
        k_factor_spec=k_factor,
        base_face=base_face,
    )

    bb = merged.bounding_box()
    if align_longest_horizontal and float(bb.size.Y) > float(bb.size.X) * 1.05:
        rot = bd.Location((0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 90.0)
        rot_merged = merged.moved(rot)
        if isinstance(rot_merged, Shape):
            merged = rot_merged
        for fl in flanges:
            fl_rot = fl.face_2d.moved(rot)
            if isinstance(fl_rot, bd.Face):
                fl.face_2d = fl_rot
        bends = [_rotate_bend_90(b) for b in bends]
        bb = merged.bounding_box()

    dx = -float(bb.min.X)
    dy = -float(bb.min.Y)
    dz = -float(bb.min.Z)
    if abs(dx) > 1e-9 or abs(dy) > 1e-9 or abs(dz) > 1e-9:
        shift_loc = bd.Location((dx, dy, dz))
        shifted = merged.moved(shift_loc)
        if isinstance(shifted, Shape):
            merged = shifted
        for fl in flanges:
            fl_shift = fl.face_2d.moved(shift_loc)
            if isinstance(fl_shift, bd.Face):
                fl.face_2d = fl_shift
        bends = [_shift_bend(b, dx, dy) for b in bends]

    bb_final = merged.bounding_box()
    blank_w = float(bb_final.size.X)
    blank_h = float(bb_final.size.Y)

    # Deterministic spatial bend sorting and tagging
    bends.sort(key=lambda b: (round(b.midpoint_2d[0], 1), round(b.midpoint_2d[1], 1)))
    for idx, b in enumerate(bends, start=1):
        b.tag = f"B{idx}"

    punches = recognize_flat_punches(merged) if recognize_punches else []

    return FlatPattern(
        shape_2d=merged,
        thickness=t_val,
        k_factor_spec=k_factor,
        blank_width=blank_w,
        blank_height=blank_h,
        bends=bends,
        punches=punches,
        flanges=flanges,
        source_shape=shape,
    )
