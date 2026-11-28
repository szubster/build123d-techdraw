"""3D B-Rep feature recognition for turned, cylindrical, and lathe-machined shaft parts."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import build123d as bd
from build123d.topology import Shape

from build123d_techdraw.annotations.undercuts import (
    DIN509Spec,
    match_din509_undercut,
    recommend_din509_undercut,
)
from build123d_techdraw.recognizers.features import _is_internal_cylinder


@dataclass
class RecognizedShaftSegment:
    """A coaxial cylindrical external step or internal bore along the revolution axis."""

    axial_start: float
    axial_end: float
    length: float
    diameter: float
    radius: float
    is_internal: bool
    center_3d: tuple[float, float, float]
    axis_dir: tuple[float, float, float]
    face: bd.Face | None = None


@dataclass
class RecognizedChamfer:
    """A coaxial conical chamfer on a turned shaft or bore."""

    axial_pos: float
    width: float
    angle_deg: float
    outer_diameter: float
    inner_diameter: float
    is_internal: bool
    point_3d: tuple[float, float, float]
    quantity: int = 1
    face: bd.Face | None = None


@dataclass
class RecognizedUndercut:
    """A recessed relief undercut / groove adjacent to a turned shoulder (DIN 509)."""

    axial_pos: float
    diameter: float
    shoulder_diameter: float
    depth: float
    width: float
    is_internal: bool
    point_3d: tuple[float, float, float]
    din509_spec: DIN509Spec | None = None
    quantity: int = 1
    face: bd.Face | None = None


@dataclass
class RecognizedTurnedPart:
    """Complete topological analysis of a lathe-turned or cylindrical shaft component."""

    axis_origin: tuple[float, float, float]
    axis_direction: tuple[float, float, float]
    axial_min: float
    axial_max: float
    total_length: float
    max_outer_diameter: float
    external_steps: list[RecognizedShaftSegment] = field(default_factory=list)
    internal_bores: list[RecognizedShaftSegment] = field(default_factory=list)
    chamfers: list[RecognizedChamfer] = field(default_factory=list)
    undercuts: list[RecognizedUndercut] = field(default_factory=list)
    shoulders: list[float] = field(default_factory=list)
    is_axisymmetric: bool = True

    @property
    def has_internal_features(self) -> bool:
        return bool(self.internal_bores)


def _canonical_unit(vec: bd.Vector) -> bd.Vector:
    """Normalize ``vec`` and orient its dominant component positively."""
    v = vec.normalized() if vec.length > 1e-9 else bd.Vector(1.0, 0.0, 0.0)
    comps = (abs(v.X), abs(v.Y), abs(v.Z))
    max_idx = comps.index(max(comps))
    val = (v.X, v.Y, v.Z)[max_idx]
    if val < 0.0:
        return v * -1.0
    return v


def _radial_basis(ax_dir: bd.Vector) -> tuple[bd.Vector, bd.Vector]:
    """Return two orthonormal vectors perpendicular to ``ax_dir``."""
    ref = bd.Vector(0.0, 0.0, 1.0) if abs(ax_dir.Z) < 0.9 else bd.Vector(0.0, 1.0, 0.0)
    u = ax_dir.cross(ref).normalized()
    v = ax_dir.cross(u).normalized()
    return u, v


def _axes_collinear(
    p1: bd.Vector, d1: bd.Vector, p2: bd.Vector, d2: bd.Vector, tol: float = 0.25
) -> bool:
    if abs(abs(float(d1.dot(d2))) - 1.0) > 1e-2:
        return False
    delta = p2 - p1
    perp = delta - d1 * float(delta.dot(d1))
    return float(perp.length) <= tol


def _face_axial_span(face: bd.Face, ax_pos: bd.Vector, ax_dir: bd.Vector) -> tuple[float, float]:
    """Return ``(t_min, t_max)`` axial coordinates of ``face`` projected onto the revolution axis."""
    ts: list[float] = []
    for v in face.vertices():
        ts.append(float((bd.Vector(v.X, v.Y, v.Z) - ax_pos).dot(ax_dir)))
    if not ts:
        c = face.center()
        t0 = float((c - ax_pos).dot(ax_dir))
        return (t0, t0)
    return (min(ts), max(ts))


def _is_internal_cone(face: bd.Face, ax_pos: bd.Vector, ax_dir: bd.Vector) -> bool:
    """Return True if a conical face's outward normal points radially inward toward the axis."""
    try:
        center = face.center()
        normal = face.normal_at(center)
        radial = center - ax_pos
        radial = radial - ax_dir * float(radial.dot(ax_dir))
        if radial.length < 1e-6:
            return False
        return float(radial.dot(normal)) < 0.0
    except Exception:
        return False


def _merge_segments(raw: list[RecognizedShaftSegment]) -> list[RecognizedShaftSegment]:
    """Merge split/duplicate cylindrical faces sharing diameter and overlapping axial span."""
    if not raw:
        return []
    ordered = sorted(raw, key=lambda s: (round(s.diameter, 2), s.axial_start, s.axial_end))
    merged: list[RecognizedShaftSegment] = []
    for seg in ordered:
        if (
            merged
            and abs(merged[-1].diameter - seg.diameter) < 0.05
            and merged[-1].is_internal == seg.is_internal
            and seg.axial_start <= merged[-1].axial_end + 0.05
        ):
            prev = merged[-1]
            new_start = min(prev.axial_start, seg.axial_start)
            new_end = max(prev.axial_end, seg.axial_end)
            new_len = round(new_end - new_start, 3)
            # Keep the face with the larger span for topological anchoring
            keep_face = seg.face if seg.length > prev.length else prev.face
            ax_d = bd.Vector(*prev.axis_dir)
            mid_shift = 0.5 * (new_start + new_end) - 0.5 * (prev.axial_start + prev.axial_end)
            prev_c = bd.Vector(*prev.center_3d) + ax_d * mid_shift
            merged[-1] = RecognizedShaftSegment(
                axial_start=round(new_start, 3),
                axial_end=round(new_end, 3),
                length=new_len,
                diameter=prev.diameter,
                radius=prev.radius,
                is_internal=prev.is_internal,
                center_3d=(float(prev_c.X), float(prev_c.Y), float(prev_c.Z)),
                axis_dir=prev.axis_dir,
                face=keep_face,
            )
        else:
            merged.append(seg)
    merged.sort(key=lambda s: (s.axial_start, s.axial_end))
    return merged


def recognize_turned_part(
    shape: bd.Solid | bd.Compound | Any,
    *,
    undercut_form: str = "E",
) -> RecognizedTurnedPart | None:
    """Analyze a 3D build123d shape as a lathe-turned / cylindrical shaft component.

    Detects the primary revolution axis, external stepped diameters, internal coaxial
    bores, conical chamfers, recessed DIN 509 relief undercuts, and axial shoulder
    positions. Returns ``None`` if ``shape`` has no external rotational body.
    """
    if not isinstance(shape, Shape):
        return None

    try:
        faces = list(shape.faces())
    except Exception:
        return None

    if not faces:
        return None

    # 1. Cluster coaxial rotational faces (cylinders, cones, tori) by axis
    rot_faces: list[tuple[bd.Face, bd.Vector, bd.Vector, float]] = []
    for f in faces:
        if f.geom_type in (bd.GeomType.CYLINDER, bd.GeomType.CONE, bd.GeomType.TORUS):
            ax = f.axis_of_rotation
            if ax is not None:
                rot_faces.append((f, ax.position, _canonical_unit(ax.direction), float(f.area)))

    if not rot_faces:
        return None

    axis_clusters: list[dict[str, Any]] = []
    for f, pos, d_vec, area in rot_faces:
        matched = False
        for cl in axis_clusters:
            if _axes_collinear(cl["pos"], cl["dir"], pos, d_vec):
                cl["faces"].append(f)
                cl["area"] += area
                if f.geom_type == bd.GeomType.CYLINDER and not _is_internal_cylinder(f):
                    cl["has_ext_cyl"] = True
                matched = True
                break
        if not matched:
            axis_clusters.append(
                {
                    "pos": pos,
                    "dir": d_vec,
                    "faces": [f],
                    "area": area,
                    "has_ext_cyl": f.geom_type == bd.GeomType.CYLINDER
                    and not _is_internal_cylinder(f),
                }
            )

    ext_clusters = [c for c in axis_clusters if c["has_ext_cyl"]]
    if not ext_clusters:
        return None

    best_cluster = max(ext_clusters, key=lambda c: float(c["area"]))
    ax_pos: bd.Vector = best_cluster["pos"]
    ax_dir: bd.Vector = best_cluster["dir"]
    coaxial_faces: list[bd.Face] = best_cluster["faces"]
    coaxial_ids = {id(f) for f in coaxial_faces}

    # Check whether part is predominantly axisymmetric (rotational + perpendicular planes)
    total_area = sum(float(f.area) for f in faces)
    axisym_area = float(best_cluster["area"])
    non_axisym_faces = 0
    for f in faces:
        if id(f) in coaxial_ids:
            continue
        if f.geom_type == bd.GeomType.PLANE:
            try:
                n = f.normal_at(f.center())
                if abs(float(n.dot(ax_dir))) > 0.98:
                    axisym_area += float(f.area)
                    continue
            except Exception:
                pass
        non_axisym_faces += 1

    if total_area > 0.0 and axisym_area / total_area < 0.45:
        return None

    is_axisymmetric = non_axisym_faces == 0

    # Overall axial span along the revolution axis
    all_t: list[float] = []
    for v in shape.vertices():
        all_t.append(float((bd.Vector(v.X, v.Y, v.Z) - ax_pos).dot(ax_dir)))
    if not all_t:
        return None
    axial_min = min(all_t)
    axial_max = max(all_t)
    total_length = axial_max - axial_min
    if total_length <= 1e-4:
        return None

    # Canonical origin on axis at axial midpoint
    mid_origin = ax_pos + ax_dir * (0.5 * (axial_min + axial_max))
    rad_u, _ = _radial_basis(ax_dir)

    # 2. Extract coaxial cylindrical segments (external steps vs internal bores)
    ext_raw: list[RecognizedShaftSegment] = []
    int_raw: list[RecognizedShaftSegment] = []

    for f in coaxial_faces:
        if f.geom_type != bd.GeomType.CYLINDER:
            continue
        r_val = f.radius
        if r_val is None or float(r_val) <= 0.0:
            continue
        radius = float(r_val)
        dia = round(2.0 * radius, 2)
        t0, t1 = _face_axial_span(f, ax_pos, ax_dir)
        seg_len = round(t1 - t0, 3)
        if seg_len <= 1e-4:
            continue
        is_int = _is_internal_cylinder(f)
        c3d = ax_pos + ax_dir * (0.5 * (t0 + t1))
        seg = RecognizedShaftSegment(
            axial_start=round(t0, 3),
            axial_end=round(t1, 3),
            length=seg_len,
            diameter=dia,
            radius=round(radius, 3),
            is_internal=is_int,
            center_3d=(float(c3d.X), float(c3d.Y), float(c3d.Z)),
            axis_dir=(float(ax_dir.X), float(ax_dir.Y), float(ax_dir.Z)),
            face=f,
        )
        if is_int:
            int_raw.append(seg)
        else:
            ext_raw.append(seg)

    ext_merged = _merge_segments(ext_raw)
    int_merged = _merge_segments(int_raw)

    if not ext_merged:
        return None

    max_od = max(s.diameter for s in ext_merged)

    # 3. Classify relief undercuts (short recessed cylindrical grooves next to shoulders)
    undercuts: list[RecognizedUndercut] = []
    undercut_ranges: list[tuple[float, float]] = []

    def _detect_undercuts_in(
        segments: list[RecognizedShaftSegment], *, is_internal: bool
    ) -> list[RecognizedShaftSegment]:
        if len(segments) < 2:
            return segments
        kept: list[RecognizedShaftSegment] = []
        n = len(segments)
        for idx, seg in enumerate(segments):
            left = segments[idx - 1] if idx > 0 else None
            right = segments[idx + 1] if idx + 1 < n else None
            is_narrow = seg.length <= min(8.0, total_length * 0.22)
            if not is_narrow or left is None or right is None:
                kept.append(seg)
                continue

            if not is_internal:
                # Recessed external groove: smaller than both adjacent steps
                if left.diameter > seg.diameter + 0.08 and right.diameter > seg.diameter + 0.08:
                    shaft_d = min(left.diameter, right.diameter)
                    shoulder_d = max(left.diameter, right.diameter)
                    depth = round((shaft_d - seg.diameter) / 2.0, 3)
                    if 0.05 <= depth <= 3.5:
                        # Include tiny axial gap if a chamfer/cone flanks the groove
                        full_w = round(right.axial_start - left.axial_end, 3)
                        eff_w = full_w if 0.5 <= full_w <= 10.0 else seg.length
                        spec = match_din509_undercut(
                            depth,
                            width=eff_w,
                            shaft_diameter=shaft_d,
                            form=undercut_form,
                        )
                        if spec is None and abs(shoulder_d - shaft_d) > 0.2:
                            spec = recommend_din509_undercut(shaft_d, form=undercut_form)
                        ax_mid = 0.5 * (seg.axial_start + seg.axial_end)
                        pt3 = ax_pos + ax_dir * ax_mid + rad_u * seg.radius
                        undercuts.append(
                            RecognizedUndercut(
                                axial_pos=round(ax_mid, 3),
                                diameter=seg.diameter,
                                shoulder_diameter=shoulder_d,
                                depth=depth,
                                width=round(eff_w, 2),
                                is_internal=False,
                                point_3d=(float(pt3.X), float(pt3.Y), float(pt3.Z)),
                                din509_spec=spec,
                                face=seg.face,
                            )
                        )
                        undercut_ranges.append((left.axial_end - 0.5, right.axial_start + 0.5))
                        continue
            else:
                # Recessed internal bore groove: larger diameter than both adjacent bores
                if left.diameter + 0.08 < seg.diameter and right.diameter + 0.08 < seg.diameter:
                    bore_d = max(left.diameter, right.diameter)
                    shoulder_d = min(left.diameter, right.diameter)
                    depth = round((seg.diameter - bore_d) / 2.0, 3)
                    if 0.05 <= depth <= 3.5:
                        full_w = round(right.axial_start - left.axial_end, 3)
                        eff_w = full_w if 0.5 <= full_w <= 10.0 else seg.length
                        spec = match_din509_undercut(
                            depth,
                            width=eff_w,
                            shaft_diameter=bore_d,
                            form=undercut_form,
                        )
                        ax_mid = 0.5 * (seg.axial_start + seg.axial_end)
                        pt3 = ax_pos + ax_dir * ax_mid + rad_u * seg.radius
                        undercuts.append(
                            RecognizedUndercut(
                                axial_pos=round(ax_mid, 3),
                                diameter=seg.diameter,
                                shoulder_diameter=shoulder_d,
                                depth=depth,
                                width=round(eff_w, 2),
                                is_internal=True,
                                point_3d=(float(pt3.X), float(pt3.Y), float(pt3.Z)),
                                din509_spec=spec,
                                face=seg.face,
                            )
                        )
                        undercut_ranges.append((left.axial_end - 0.5, right.axial_start + 0.5))
                        continue
            kept.append(seg)
        return kept

    ext_steps = _detect_undercuts_in(ext_merged, is_internal=False)
    int_bores = _detect_undercuts_in(int_merged, is_internal=True)

    # Group identical undercuts to set quantity
    uc_groups: dict[tuple[Any, ...], list[RecognizedUndercut]] = {}
    for uc in undercuts:
        key = (
            uc.din509_spec.short_code if uc.din509_spec else None,
            round(uc.depth, 2),
            round(uc.width, 2),
            uc.is_internal,
        )
        uc_groups.setdefault(key, []).append(uc)
    for grp in uc_groups.values():
        for uc in grp:
            uc.quantity = len(grp)

    # 4. Extract coaxial conical chamfers (excluding undercut plunge cones)
    chamfers: list[RecognizedChamfer] = []
    seen_chamfers: set[tuple[float, float, float, bool]] = set()
    for f in coaxial_faces:
        if f.geom_type != bd.GeomType.CONE:
            continue
        t_vals: list[float] = []
        r_vals: list[float] = []
        for edge in f.edges():
            if edge.geom_type == bd.GeomType.CIRCLE:
                r_vals.append(float(edge.radius))
                t_vals.append(float((edge.arc_center - ax_pos).dot(ax_dir)))
        if len(r_vals) < 2 or len(t_vals) < 2:
            for v in f.vertices():
                dv = bd.Vector(v.X, v.Y, v.Z) - ax_pos
                t_c = float(dv.dot(ax_dir))
                r_c = float((dv - ax_dir * t_c).length)
                t_vals.append(t_c)
                r_vals.append(r_c)
        if not r_vals or not t_vals:
            continue

        r_min, r_max = min(r_vals), max(r_vals)
        t_min, t_max = min(t_vals), max(t_vals)
        width = t_max - t_min
        dr = r_max - r_min
        if width < 0.1 or dr < 0.1 or width > min(15.0, total_length * 0.3):
            continue

        t_mid = 0.5 * (t_min + t_max)
        # Skip plunge bevels belonging to an already-recognized undercut groove
        if any(lo <= t_mid <= hi for lo, hi in undercut_ranges):
            continue

        angle_deg = round(math.degrees(math.atan2(dr, width)), 1)
        is_int = _is_internal_cone(f, ax_pos, ax_dir)
        dedup_key = (round(t_mid, 2), round(width, 2), round(r_max, 2), is_int)
        if dedup_key in seen_chamfers:
            continue
        seen_chamfers.add(dedup_key)

        r_mid = 0.5 * (r_min + r_max)
        pt3 = ax_pos + ax_dir * t_mid + rad_u * r_mid
        chamfers.append(
            RecognizedChamfer(
                axial_pos=round(t_mid, 3),
                width=round(width, 2),
                angle_deg=angle_deg,
                outer_diameter=round(2.0 * r_max, 2),
                inner_diameter=round(2.0 * r_min, 2),
                is_internal=is_int,
                point_3d=(float(pt3.X), float(pt3.Y), float(pt3.Z)),
                face=f,
            )
        )

    chamfers.sort(key=lambda c: c.axial_pos)
    ch_groups: dict[tuple[float, float, bool], list[RecognizedChamfer]] = {}
    for ch in chamfers:
        ch_groups.setdefault(
            (round(ch.width, 2), round(ch.angle_deg, 1), ch.is_internal), []
        ).append(ch)
    for ch_grp in ch_groups.values():
        for ch_item in ch_grp:
            ch_item.quantity = len(ch_grp)

    # 5. Collect axial shoulder positions (perpendicular planar faces along revolution axis)
    # Exclude recessed undercut groove walls that are not main step shoulders
    undercut_minor_walls: list[float] = []
    for uc in undercuts:
        half_w = uc.width * 0.5
        # Keep the main shoulder face (where adjacent larger step starts); exclude the
        # small radial plunge wall on the smaller-shaft side of the groove.
        for seg in ext_steps + int_bores:
            if (
                abs(seg.axial_end - (uc.axial_pos - half_w)) < 0.35
                and seg.diameter < uc.shoulder_diameter
            ):
                undercut_minor_walls.append(seg.axial_end)
            elif (
                abs(seg.axial_start - (uc.axial_pos + half_w)) < 0.35
                and seg.diameter < uc.shoulder_diameter
            ):
                undercut_minor_walls.append(seg.axial_start)

    shoulder_coords: list[float] = []
    for f in faces:
        if f.geom_type != bd.GeomType.PLANE:
            continue
        try:
            c = f.center()
            n = f.normal_at(c)
        except Exception:
            continue
        if abs(float(n.dot(ax_dir))) < 0.98:
            continue
        t_c = float((c - ax_pos).dot(ax_dir))
        if any(abs(t_c - uw) < 0.25 for uw in undercut_minor_walls):
            continue
        if axial_min + 0.25 < t_c < axial_max - 0.25 and not any(
            abs(t_c - ex) < 0.25 for ex in shoulder_coords
        ):
            shoulder_coords.append(round(t_c, 3))
    shoulder_coords.sort()

    return RecognizedTurnedPart(
        axis_origin=(float(mid_origin.X), float(mid_origin.Y), float(mid_origin.Z)),
        axis_direction=(float(ax_dir.X), float(ax_dir.Y), float(ax_dir.Z)),
        axial_min=round(axial_min, 3),
        axial_max=round(axial_max, 3),
        total_length=round(total_length, 3),
        max_outer_diameter=round(max_od, 2),
        external_steps=ext_steps,
        internal_bores=int_bores,
        chamfers=chamfers,
        undercuts=undercuts,
        shoulders=shoulder_coords,
        is_axisymmetric=is_axisymmetric,
    )
