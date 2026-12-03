"""Automated 3D B-Rep feature recognition for build123d CAD solids and compounds."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import build123d as bd
from build123d.topology import Shape
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepTools import BRepTools

# ---------------------------------------------------------------------------
# Recognized Feature Data Models
# ---------------------------------------------------------------------------


@dataclass
class RecognizedHole:
    """Represents a recognized drilled, counterbored, countersunk, or threaded hole."""

    center_3d: tuple[float, float, float]
    diameter: float
    depth: float | str = "THRU"
    counterbore_dia: float | None = None
    counterbore_depth: float | None = None
    countersink_dia: float | None = None
    countersink_angle: float = 90.0
    axis_dir: tuple[float, float, float] = (0.0, 0.0, 1.0)
    quantity: int = 1
    thread_spec: str | None = None
    is_threaded: bool = False
    thread_source: str | None = None


@dataclass
class RecognizedBoltCircle:
    """Represents a circular hole pattern (pitch circle diameter)."""

    center_3d: tuple[float, float, float]
    diameter: float
    num_holes: int
    hole_feature: RecognizedHole

    @property
    def pcd(self) -> float:
        return self.diameter

    @property
    def hole_count(self) -> int:
        return self.num_holes

    @property
    def hole_diameter(self) -> float:
        return self.hole_feature.diameter


@dataclass
class RecognizedBoss:
    """Represents an external cylindrical, rectangular, obround, or polygonal boss."""

    center_3d: tuple[float, float, float]
    diameter: float | None = None
    height: float = 0.0
    axis_dir: tuple[float, float, float] = (0.0, 0.0, 1.0)
    shape_kind: str = "cylindrical"  # "cylindrical" | "rectangular" | "obround" | "polygonal"
    width: float | None = None
    length: float | None = None
    corner_radius: float | None = None
    length_dir: tuple[float, float, float] = (1.0, 0.0, 0.0)
    width_dir: tuple[float, float, float] = (0.0, 1.0, 0.0)
    quantity: int = 1
    top_face: bd.Face | None = None
    side_faces: tuple[bd.Face, ...] = ()


@dataclass
class RecognizedStep:
    """Represents an interior planar step or shoulder along a principal axis."""

    axis: str  # "X", "Y", or "Z"
    ref_coord: float
    step_coord: float
    value: float
    face_center_3d: tuple[float, float, float]


@dataclass
class RecognizedPocket:
    """Represents a blind (or optional through) rectangular or polygonal pocket."""

    center_3d: tuple[float, float, float]
    width: float
    length: float
    depth: float | str
    corner_radius: float | None = None
    axis_dir: tuple[float, float, float] = (0.0, 0.0, 1.0)
    length_dir: tuple[float, float, float] = (1.0, 0.0, 0.0)
    width_dir: tuple[float, float, float] = (0.0, 1.0, 0.0)
    shape_kind: str = "rectangular"  # "rectangular" | "polygonal"
    is_through: bool = False
    quantity: int = 1
    floor_face: bd.Face | None = None
    wall_faces: tuple[bd.Face, ...] = ()


@dataclass
class RecognizedSlot:
    """Represents an obround, open channel, half-open, or elongated through slot."""

    center_3d: tuple[float, float, float]
    width: float
    length: float
    depth: float | str
    slot_kind: str = "obround"  # "obround" | "channel" | "half_open" | "rectangular_through"
    end_radius: float | None = None
    axis_dir: tuple[float, float, float] = (0.0, 0.0, 1.0)
    length_dir: tuple[float, float, float] = (1.0, 0.0, 0.0)
    width_dir: tuple[float, float, float] = (0.0, 1.0, 0.0)
    is_through: bool = False
    quantity: int = 1
    floor_face: bd.Face | None = None
    wall_faces: tuple[bd.Face, ...] = ()


@dataclass
class RecognizedKeyway:
    """Represents a shaft keyway, internal hub/bore keyway, or Woodruff keyseat."""

    center_3d: tuple[float, float, float]
    width: float
    length: float
    depth: float
    keyway_kind: str = "shaft"  # "shaft" | "hub" | "woodruff"
    end_type: str = "round"  # "round" | "square" | "open" | "through"
    host_diameter: float = 0.0
    axis_dir: tuple[float, float, float] = (0.0, 0.0, 1.0)
    radial_dir: tuple[float, float, float] = (0.0, 1.0, 0.0)
    quantity: int = 1
    floor_face: bd.Face | None = None
    wall_faces: tuple[bd.Face, ...] = ()


@dataclass
class RecognizedRib:
    """Represents a stiffening gusset rib, rectangular flange rib, or internal web."""

    center_3d: tuple[float, float, float]
    thickness: float
    length: float
    height: float
    rib_kind: str = "gusset"  # "gusset" | "rectangular" | "web"
    thickness_dir: tuple[float, float, float] = (0.0, 1.0, 0.0)
    length_dir: tuple[float, float, float] = (1.0, 0.0, 0.0)
    height_dir: tuple[float, float, float] = (0.0, 0.0, 1.0)
    slope_angle_deg: float | None = None
    quantity: int = 1
    cheek_faces: tuple[bd.Face, bd.Face] | None = None
    crest_faces: tuple[bd.Face, ...] = ()


@dataclass
class RecognizedFeatures:
    """Unified 3D B-Rep feature recognition inventory for a solid or compound."""

    holes: list[RecognizedHole] = field(default_factory=list)
    bolt_circles: list[RecognizedBoltCircle] = field(default_factory=list)
    pockets: list[RecognizedPocket] = field(default_factory=list)
    slots: list[RecognizedSlot] = field(default_factory=list)
    keyways: list[RecognizedKeyway] = field(default_factory=list)
    bosses: list[RecognizedBoss] = field(default_factory=list)
    ribs: list[RecognizedRib] = field(default_factory=list)
    steps: list[RecognizedStep] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Vector & Topology Helpers
# ---------------------------------------------------------------------------


def _vec_tuple(v: bd.Vector) -> tuple[float, float, float]:
    return (float(v.X), float(v.Y), float(v.Z))


def _canonical_unit(vec: bd.Vector) -> bd.Vector:
    """Normalize ``vec`` and orient its dominant component positively."""
    v = vec.normalized() if vec.length > 1e-9 else bd.Vector(1.0, 0.0, 0.0)
    comps = (abs(v.X), abs(v.Y), abs(v.Z))
    max_idx = comps.index(max(comps))
    val = (v.X, v.Y, v.Z)[max_idx]
    return v * -1.0 if val < 0.0 else v


def _orthonormal_basis(
    normal: bd.Vector, preferred_u: bd.Vector | None = None
) -> tuple[bd.Vector, bd.Vector]:
    """Return orthonormal ``(u, v)`` spanning the plane perpendicular to ``normal``."""
    n = normal.normalized()
    if preferred_u is not None:
        proj = preferred_u - n * float(preferred_u.dot(n))
        if proj.length > 1e-6:
            u = _canonical_unit(proj)
            v = _canonical_unit(n.cross(u))
            return (u, v)
    ref = bd.Vector(1.0, 0.0, 0.0) if abs(n.X) < 0.9 else bd.Vector(0.0, 1.0, 0.0)
    u = _canonical_unit(n.cross(ref))
    v = _canonical_unit(n.cross(u))
    return (u, v)


def _point_to_axis_perp_dist(
    pt: bd.Vector, ax_pos: bd.Vector, ax_dir: bd.Vector
) -> tuple[float, bd.Vector]:
    """Return ``(perp_distance, radial_vector)`` from ``pt`` to axis ``(ax_pos, ax_dir)``."""
    delta = pt - ax_pos
    radial = delta - ax_dir * float(delta.dot(ax_dir))
    return (float(radial.length), radial)


def _axes_collinear(
    p1: bd.Vector, d1: bd.Vector, p2: bd.Vector, d2: bd.Vector, tol: float = 0.25
) -> bool:
    if abs(abs(float(d1.dot(d2))) - 1.0) > 1e-2:
        return False
    dist, _ = _point_to_axis_perp_dist(p2, p1, d1)
    return dist <= tol


def _project_vertices_uv(
    faces: Sequence[bd.Face], origin: bd.Vector, u: bd.Vector, v: bd.Vector
) -> tuple[float, float, float, float]:
    """Project all vertices of ``faces`` onto ``(u, v)`` relative to ``origin``."""
    us: list[float] = []
    vs: list[float] = []
    for f in faces:
        for vx in f.vertices():
            rel = bd.Vector(vx.X, vx.Y, vx.Z) - origin
            us.append(float(rel.dot(u)))
            vs.append(float(rel.dot(v)))
    if not us:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(us), max(us), min(vs), max(vs))


def _uv_sweep_deg(face: bd.Face) -> float:
    """Return angular sweep (degrees) of a cylindrical/conical face from UV parameter bounds."""
    if face.wrapped is None:
        return 0.0
    try:
        u0, u1, _, _ = BRepTools.UVBounds_s(face.wrapped)
        return math.degrees(abs(float(u1) - float(u0)))
    except Exception:
        return 360.0


def _is_internal_cylinder(face: bd.Face) -> bool:
    """Return True if a cylindrical face's outward normal points toward its axis (hole)."""
    axis = face.axis_of_rotation
    if axis is None:
        return True
    try:
        center = face.center()
        normal = face.normal_at(center)
        radial = center - axis.position
        radial = radial - axis.direction * radial.dot(axis.direction)
        if radial.length < 1e-6:
            return True
        return float(radial.dot(normal)) < 0.0
    except Exception:
        return True


def _detect_bd_warehouse_threads(shape: Any) -> list[tuple[tuple[float, float, float], str]]:
    """Extract explicit ``bd_warehouse`` ``IsoThread`` or fastener metadata from ``shape``."""
    from build123d_techdraw.annotations.threads import (
        _require_bd_warehouse,
        coerce_thread_designation,
        get_thread_spec,
    )

    fastener_mod, thread_mod = _require_bd_warehouse()
    iso_cls = thread_mod.IsoThread
    fastener_cls = (fastener_mod.Screw, fastener_mod.Nut, fastener_mod.Washer)

    found: list[tuple[tuple[float, float, float], str]] = []
    queue: list[Shape[Any]] = [shape] if isinstance(shape, Shape) else []
    visited: set[int] = set()
    while queue:
        obj = queue.pop(0)
        if id(obj) in visited:
            continue
        visited.add(id(obj))
        if isinstance(obj, (iso_cls, *fastener_cls)):
            loc = obj.location.position if obj.location else bd.Vector(0, 0, 0)
            raw_spec = coerce_thread_designation(obj)
            try:
                spec_str = get_thread_spec(raw_spec).designation
            except ValueError:
                spec_str = raw_spec
            found.append(((float(loc.X), float(loc.Y), float(loc.Z)), spec_str))
        queue.extend(obj.children)
    return found


# ---------------------------------------------------------------------------
# Attributed Adjacency Graph (AAG)
# ---------------------------------------------------------------------------


@dataclass
class _EdgeLink:
    """Directed adjacency link across a shared B-Rep edge from one face to another."""

    edge: bd.Edge
    other_idx: int
    convexity: str  # "concave" | "convex" | "tangent"
    midpoint: bd.Vector
    in_face_dir: bd.Vector
    length: float
    is_outer: bool


@dataclass
class _FaceNode:
    """Cached geometric and topological properties for one B-Rep face in a solid."""

    idx: int
    face: bd.Face
    geom_type: bd.GeomType
    area: float
    center: bd.Vector
    normal: bd.Vector | None
    cyl_axis: bd.Axis | None
    cyl_radius: float | None
    cyl_internal: bool | None
    cyl_sweep_deg: float
    outer_edges: list[bd.Edge]
    inner_wire_edges: list[list[bd.Edge]]
    links: list[_EdgeLink] = field(default_factory=list)


@dataclass
class _SolidAAG:
    """Attributed face-edge adjacency graph for a single solid."""

    solid: Shape[Any]
    bbox: bd.BoundBox
    nodes: list[_FaceNode]
    edge_buckets: dict[int, list[tuple[bd.Edge, list[int]]]]


def _edge_in_list(edge: bd.Edge, wire_edges: Sequence[bd.Edge]) -> bd.Edge | None:
    """Return the matching oriented edge instance in ``wire_edges`` by OCCT ``IsSame``."""
    if edge.wrapped is None:
        return None
    for we in wire_edges:
        if we.wrapped is not None and edge.wrapped.IsSame(we.wrapped):
            return we
    return None


def _in_face_direction(face: bd.Face, edge_in_wire: bd.Edge, midpoint: bd.Vector) -> bd.Vector:
    """Compute unit tangent vector pointing from ``midpoint`` into the interior of ``face``."""
    try:
        n = face.normal_at(midpoint).normalized()
        t = edge_in_wire.tangent_at(0.5).normalized()
        b = n.cross(t)
        if b.length < 1e-6:
            return bd.Vector(0.0, 0.0, 0.0)
        b = b.normalized()
        if face.geom_type == bd.GeomType.PLANE:
            step = min(0.05, max(1e-4, 0.1 * float(edge_in_wire.length)))
            if not face.is_inside(midpoint + b * step) and face.is_inside(midpoint - b * step):
                b = b * -1.0
        return b
    except Exception:
        return bd.Vector(0.0, 0.0, 0.0)


def _classify_edge_convexity(n_i: bd.Vector, b_i: bd.Vector, n_j: bd.Vector, b_j: bd.Vector) -> str:
    """Classify shared edge dihedral angle as ``concave``, ``convex``, or ``tangent``."""
    if float(n_i.dot(n_j)) > 0.998:
        return "tangent"
    score = float(n_i.dot(b_j)) + float(n_j.dot(b_i))
    if score > 1e-3:
        return "concave"
    if score < -1e-3:
        return "convex"
    return "tangent"


def _build_solid_aag(solid: Shape[Any]) -> _SolidAAG | None:
    """Construct the Attributed Adjacency Graph for ``solid``."""
    try:
        faces = list(solid.faces())
        bbox = solid.bounding_box()
    except Exception:
        return None
    if not faces:
        return None

    nodes: list[_FaceNode] = []
    edge_buckets: dict[int, list[tuple[bd.Edge, list[int]]]] = {}

    for fi, face in enumerate(faces):
        gtype = face.geom_type
        area = float(face.area)
        try:
            center = face.center()
        except Exception:
            f_bb = face.bounding_box()
            center = (f_bb.min + f_bb.max) * 0.5

        normal: bd.Vector | None = None
        if gtype == bd.GeomType.PLANE:
            try:
                normal = face.normal_at(center).normalized()
            except Exception:
                normal = None

        cyl_axis: bd.Axis | None = None
        cyl_radius: float | None = None
        cyl_internal: bool | None = None
        cyl_sweep = 0.0
        if gtype == bd.GeomType.CYLINDER:
            cyl_axis = face.axis_of_rotation
            r = face.radius
            if r is None and face.wrapped is not None:
                try:
                    r = float(BRepAdaptor_Surface(face.wrapped).Cylinder().Radius())
                except Exception:
                    r = None
            cyl_radius = float(r) if r is not None else None
            cyl_internal = _is_internal_cylinder(face)
            cyl_sweep = _uv_sweep_deg(face)

        ow = face.outer_wire()
        outer_edges = list(ow.edges()) if ow is not None else []
        inner_wire_edges = [list(iw.edges()) for iw in face.inner_wires()]

        nodes.append(
            _FaceNode(
                idx=fi,
                face=face,
                geom_type=gtype,
                area=area,
                center=center,
                normal=normal,
                cyl_axis=cyl_axis,
                cyl_radius=cyl_radius,
                cyl_internal=cyl_internal,
                cyl_sweep_deg=cyl_sweep,
                outer_edges=outer_edges,
                inner_wire_edges=inner_wire_edges,
            )
        )

        for edge in face.edges():
            if edge.wrapped is None:
                continue
            h = hash(edge)
            bucket = edge_buckets.setdefault(h, [])
            for key_edge, face_indices in bucket:
                if key_edge.wrapped is not None and edge.wrapped.IsSame(key_edge.wrapped):
                    if fi not in face_indices:
                        face_indices.append(fi)
                    break
            else:
                bucket.append((edge, [fi]))

    for bucket in edge_buckets.values():
        for edge, face_indices in bucket:
            if len(face_indices) != 2:
                continue
            fi, fj = face_indices[0], face_indices[1]
            if fi == fj:
                continue
            node_i, node_j = nodes[fi], nodes[fj]
            try:
                mid = edge.position_at(0.5)
                n_i = node_i.face.normal_at(mid).normalized()
                n_j = node_j.face.normal_at(mid).normalized()
            except Exception:
                continue

            ew_i = _edge_in_list(edge, node_i.outer_edges)
            is_outer_i = ew_i is not None
            if ew_i is None:
                for iw in node_i.inner_wire_edges:
                    ew_i = _edge_in_list(edge, iw)
                    if ew_i is not None:
                        break
            ew_j = _edge_in_list(edge, node_j.outer_edges)
            is_outer_j = ew_j is not None
            if ew_j is None:
                for iw in node_j.inner_wire_edges:
                    ew_j = _edge_in_list(edge, iw)
                    if ew_j is not None:
                        break

            b_i = _in_face_direction(node_i.face, ew_i or edge, mid)
            b_j = _in_face_direction(node_j.face, ew_j or edge, mid)
            conv = _classify_edge_convexity(n_i, b_i, n_j, b_j)
            elen = float(edge.length)

            node_i.links.append(
                _EdgeLink(
                    edge=edge,
                    other_idx=fj,
                    convexity=conv,
                    midpoint=mid,
                    in_face_dir=b_i,
                    length=elen,
                    is_outer=is_outer_i,
                )
            )
            node_j.links.append(
                _EdgeLink(
                    edge=edge,
                    other_idx=fi,
                    convexity=conv,
                    midpoint=mid,
                    in_face_dir=b_j,
                    length=elen,
                    is_outer=is_outer_j,
                )
            )

    return _SolidAAG(solid=solid, bbox=bbox, nodes=nodes, edge_buckets=edge_buckets)


def _bd_warehouse_fastener_types() -> tuple[type[Any], ...]:
    """Return optional ``bd_warehouse`` fastener and thread classes if installed."""
    try:
        from build123d_techdraw.annotations.threads import _require_bd_warehouse

        fastener_mod, thread_mod = _require_bd_warehouse()
        return (thread_mod.IsoThread, fastener_mod.Screw, fastener_mod.Nut, fastener_mod.Washer)
    except Exception:
        return ()


def _iter_solid_aags(shape: Any) -> list[_SolidAAG]:
    """Build AAGs for every structural solid in ``shape`` (skipping fastener hardware)."""
    if not isinstance(shape, Shape):
        return []

    targets: list[Shape[Any]] = []
    if shape.children:
        fastener_types = _bd_warehouse_fastener_types()
        queue: list[Shape[Any]] = list(shape.children)
        while queue:
            child = queue.pop(0)
            if fastener_types and isinstance(child, fastener_types):
                continue
            if child.children:
                queue.extend(child.children)
            else:
                try:
                    c_solids = list(child.solids())
                except Exception:
                    c_solids = []
                targets.extend(c_solids if c_solids else [child])
    else:
        try:
            solids = list(shape.solids())
        except Exception:
            solids = []
        targets = list(solids) if solids else [shape]

    aags: list[_SolidAAG] = []
    for s in targets:
        aag = _build_solid_aag(s)
        if aag is not None:
            aags.append(aag)
    return aags


# ---------------------------------------------------------------------------
# Shared Geometric Analysis Helpers for Wall Loops
# ---------------------------------------------------------------------------


def _plane_normal_dot(node: _FaceNode, vec: bd.Vector) -> float | None:
    """Return ``node.normal.dot(vec)`` when ``node`` is a plane with a known normal."""
    if node.geom_type != bd.GeomType.PLANE or node.normal is None:
        return None
    return float(node.normal.dot(vec))


def _cyl_axis_dot(node: _FaceNode, vec: bd.Vector, *, internal: bool | None = None) -> float | None:
    """Return ``node.cyl_axis.direction.dot(vec)`` when ``node`` matches cylinder criteria."""
    if node.geom_type != bd.GeomType.CYLINDER or node.cyl_axis is None:
        return None
    if internal is not None and node.cyl_internal is not internal:
        return None
    return float(node.cyl_axis.direction.dot(vec))


def _links_for_wire(node: _FaceNode, wire_edges: Sequence[bd.Edge]) -> list[_EdgeLink]:
    """Return ``node.links`` whose edge belongs to ``wire_edges``."""
    matched: list[_EdgeLink] = []
    for lnk in node.links:
        if _edge_in_list(lnk.edge, wire_edges) is not None:
            matched.append(lnk)
    return matched


def _expand_tangent_wall_group(
    aag: _SolidAAG, seed_indices: Sequence[int], *, normal_axis: bd.Vector
) -> list[int]:
    """Expand seed wall faces across tangent edges belonging to the same wall surface."""
    group: list[int] = list(dict.fromkeys(seed_indices))
    queue: list[int] = list(group)
    seen = set(group)
    while queue:
        idx = queue.pop(0)
        nd = aag.nodes[idx]
        for lnk in nd.links:
            if lnk.convexity != "tangent" or lnk.other_idx in seen:
                continue
            ond = aag.nodes[lnk.other_idx]
            if nd.geom_type == bd.GeomType.PLANE and ond.geom_type == bd.GeomType.PLANE:
                if (
                    nd.normal is not None
                    and ond.normal is not None
                    and float(nd.normal.dot(ond.normal)) > 0.995
                    and abs(float(ond.normal.dot(normal_axis))) < 0.05
                ):
                    seen.add(lnk.other_idx)
                    group.append(lnk.other_idx)
                    queue.append(lnk.other_idx)
            elif (
                nd.geom_type == bd.GeomType.CYLINDER
                and ond.geom_type == bd.GeomType.CYLINDER
                and nd.cyl_axis is not None
                and ond.cyl_axis is not None
                and nd.cyl_radius is not None
                and ond.cyl_radius is not None
                and nd.cyl_internal == ond.cyl_internal
                and abs(nd.cyl_radius - ond.cyl_radius) < 0.05
                and _axes_collinear(
                    nd.cyl_axis.position,
                    nd.cyl_axis.direction,
                    ond.cyl_axis.position,
                    ond.cyl_axis.direction,
                    tol=0.1,
                )
            ):
                seen.add(lnk.other_idx)
                group.append(lnk.other_idx)
                queue.append(lnk.other_idx)
    return group


def _merge_planar_wall_groups(
    aag: _SolidAAG, plane_indices: Sequence[int]
) -> list[tuple[bd.Vector, list[int]]]:
    """Group coplanar wall faces sharing normal and plane offset into logical walls."""
    groups: list[tuple[bd.Vector, bd.Vector, list[int]]] = []
    for idx in plane_indices:
        nd = aag.nodes[idx]
        if nd.normal is None:
            continue
        matched = False
        for gn, gc, g_list in groups:
            if float(gn.dot(nd.normal)) > 0.995 and abs(float((nd.center - gc).dot(gn))) < 0.05:
                g_list.append(idx)
                matched = True
                break
        if not matched:
            groups.append((nd.normal, nd.center, [idx]))
    return [(gn, g_list) for gn, _, g_list in groups]


def _merge_cylindrical_wall_groups(
    aag: _SolidAAG, cyl_indices: Sequence[int]
) -> list[tuple[bd.Axis, float, float, list[int]]]:
    """Group coaxial cylindrical wall faces and sum their angular sweeps."""
    groups: list[list[int]] = []
    for idx in cyl_indices:
        nd = aag.nodes[idx]
        if nd.cyl_axis is None or nd.cyl_radius is None:
            continue
        matched = False
        for grp in groups:
            rep = aag.nodes[grp[0]]
            if (
                rep.cyl_axis is not None
                and rep.cyl_radius is not None
                and abs(rep.cyl_radius - nd.cyl_radius) < 0.05
                and _axes_collinear(
                    rep.cyl_axis.position,
                    rep.cyl_axis.direction,
                    nd.cyl_axis.position,
                    nd.cyl_axis.direction,
                    tol=0.1,
                )
            ):
                grp.append(idx)
                matched = True
                break
        if not matched:
            groups.append([idx])

    result: list[tuple[bd.Axis, float, float, list[int]]] = []
    for grp in groups:
        rep = aag.nodes[grp[0]]
        assert rep.cyl_axis is not None and rep.cyl_radius is not None
        sweep_sum = sum(aag.nodes[i].cyl_sweep_deg for i in grp)
        result.append((rep.cyl_axis, rep.cyl_radius, sweep_sum, grp))
    return result


def _measure_wall_height(
    aag: _SolidAAG,
    wall_indices: Sequence[int],
    floor_center: bd.Vector,
    n_floor: bd.Vector,
) -> float:
    """Measure feature depth along ``n_floor`` from ``floor_center`` to convex top rim."""
    rim_heights: list[float] = []
    all_heights: list[float] = []
    wall_set = set(wall_indices)
    for wi in wall_indices:
        wnd = aag.nodes[wi]
        for vx in wnd.face.vertices():
            h = float((bd.Vector(vx.X, vx.Y, vx.Z) - floor_center).dot(n_floor))
            if h > 1e-3:
                all_heights.append(h)
        for lnk in wnd.links:
            if lnk.convexity == "convex" and lnk.other_idx not in wall_set:
                ond = aag.nodes[lnk.other_idx]
                if ond.normal is not None and float(ond.normal.dot(n_floor)) > 0.9:
                    h_rim = float((lnk.midpoint - floor_center).dot(n_floor))
                    if h_rim > 1e-3:
                        rim_heights.append(h_rim)
    if rim_heights:
        return round(min(rim_heights), 2)
    return round(max(all_heights), 2) if all_heights else 0.0


def _check_planar_pairs_parallel(
    wall_groups: Sequence[tuple[bd.Vector, list[int]]],
) -> list[tuple[tuple[bd.Vector, list[int]], tuple[bd.Vector, list[int]]]]:
    """Pair opposing parallel planar wall groups (``n1 · n2 < -0.99``)."""
    pairs: list[tuple[tuple[bd.Vector, list[int]], tuple[bd.Vector, list[int]]]] = []
    used: set[int] = set()
    for i in range(len(wall_groups)):
        if i in used:
            continue
        n1 = wall_groups[i][0]
        for j in range(i + 1, len(wall_groups)):
            if j in used:
                continue
            n2 = wall_groups[j][0]
            if float(n1.dot(n2)) < -0.99:
                used.add(i)
                used.add(j)
                pairs.append((wall_groups[i], wall_groups[j]))
                break
    return pairs


def _wall_pair_separation(
    aag: _SolidAAG, g1: tuple[bd.Vector, list[int]], g2: tuple[bd.Vector, list[int]]
) -> float:
    """Perpendicular distance between two opposing parallel planar wall groups."""
    n1, list1 = g1
    _, list2 = g2
    c1 = aag.nodes[list1[0]].center
    c2 = aag.nodes[list2[0]].center
    return abs(float((c1 - c2).dot(n1)))


def _collect_internal_through_loops(
    aag: _SolidAAG, claimed: set[int]
) -> list[tuple[_FaceNode, _FaceNode, list[int], float]]:
    """Find unclaimed through-hole/cutout wall rings between opposing parallel host faces."""
    found: list[tuple[_FaceNode, _FaceNode, list[int], float]] = []
    visited_walls: set[int] = set()

    for top_nd in aag.nodes:
        if top_nd.idx in claimed or top_nd.geom_type != bd.GeomType.PLANE:
            continue
        if top_nd.normal is None or not top_nd.inner_wire_edges:
            continue
        n_top = top_nd.normal

        for iw_edges in top_nd.inner_wire_edges:
            iw_links = _links_for_wire(top_nd, iw_edges)
            if not iw_links or not all(lnk.convexity == "convex" for lnk in iw_links):
                continue

            seed_walls = [lnk.other_idx for lnk in iw_links]
            if any(w in claimed or w in visited_walls for w in seed_walls):
                continue

            # Walk wall-to-wall excluding host top/bottom faces
            ring: list[int] = []
            queue: list[int] = list(dict.fromkeys(seed_walls))
            seen_ring = set(queue)
            valid_ring = True
            exit_hosts: list[int] = []

            while queue:
                wi = queue.pop(0)
                if wi in claimed:
                    valid_ring = False
                    break
                wnd = aag.nodes[wi]
                # Every wall in a straight through-cutout must be perpendicular to n_top
                if wnd.geom_type == bd.GeomType.PLANE and wnd.normal is not None:
                    if abs(float(wnd.normal.dot(n_top))) > 0.05:
                        valid_ring = False
                        break
                elif wnd.geom_type == bd.GeomType.CYLINDER and wnd.cyl_axis is not None:
                    if (
                        abs(abs(float(wnd.cyl_axis.direction.dot(n_top))) - 1.0) > 0.05
                        or not wnd.cyl_internal
                    ):
                        valid_ring = False
                        break
                else:
                    valid_ring = False
                    break

                ring.append(wi)
                for lnk in wnd.links:
                    oi = lnk.other_idx
                    if oi == top_nd.idx:
                        continue
                    ond = aag.nodes[oi]
                    if (
                        ond.geom_type == bd.GeomType.PLANE
                        and ond.normal is not None
                        and float(ond.normal.dot(n_top)) < -0.99
                        and lnk.convexity == "convex"
                    ):
                        exit_hosts.append(oi)
                        continue
                    if oi not in seen_ring and lnk.convexity in ("concave", "tangent"):
                        seen_ring.add(oi)
                        queue.append(oi)

            if not valid_ring or not ring or not exit_hosts:
                continue
            if len(set(exit_hosts)) != 1:
                continue
            bot_nd = aag.nodes[exit_hosts[0]]
            # Confirm every wall in the ring bridges top_nd and bot_nd (no intermediate floor)
            touches_top = sum(
                1 for wi in ring if any(lnk.other_idx == top_nd.idx for lnk in aag.nodes[wi].links)
            )
            touches_bot = sum(
                1 for wi in ring if any(lnk.other_idx == bot_nd.idx for lnk in aag.nodes[wi].links)
            )
            if touches_top == 0 or touches_bot == 0:
                continue

            visited_walls.update(ring)
            height = abs(float((top_nd.center - bot_nd.center).dot(n_top)))
            found.append((top_nd, bot_nd, ring, height))

    return found


# ---------------------------------------------------------------------------
# 1. Keyway Detector
# ---------------------------------------------------------------------------


def _detect_keyways_in_aag(aag: _SolidAAG, claimed: set[int]) -> list[RecognizedKeyway]:
    """Detect shaft keyways (Form A/B/C), Woodruff keyseats, and hub/bore keyways."""
    results: list[RecognizedKeyway] = []
    ext_cyls = [
        nd
        for nd in aag.nodes
        if nd.geom_type == bd.GeomType.CYLINDER
        and nd.cyl_internal is False
        and nd.cyl_axis is not None
        and nd.cyl_radius is not None
    ]
    int_bores = [
        nd
        for nd in aag.nodes
        if nd.geom_type == bd.GeomType.CYLINDER
        and nd.cyl_internal is True
        and nd.cyl_axis is not None
        and nd.cyl_radius is not None
        and nd.cyl_sweep_deg > 180.0
    ]

    # --- A. External Shaft Keyways (planar floor + 2 parallel side walls) ---
    for f_nd in aag.nodes:
        if f_nd.idx in claimed or f_nd.geom_type != bd.GeomType.PLANE or f_nd.normal is None:
            continue
        n_floor = f_nd.normal
        ow_links = _links_for_wire(f_nd, f_nd.outer_edges)
        concave_links = [lnk for lnk in ow_links if lnk.convexity == "concave"]
        if len(concave_links) < 2:
            continue

        wall_indices = list(dict.fromkeys(lnk.other_idx for lnk in concave_links))
        plane_walls = [
            wi
            for wi in wall_indices
            if (dot_w := _plane_normal_dot(aag.nodes[wi], n_floor)) is not None
            and abs(dot_w) < 0.05
        ]
        cyl_ends = [
            wi
            for wi in wall_indices
            if (dot_c := _cyl_axis_dot(aag.nodes[wi], n_floor, internal=True)) is not None
            and abs(abs(dot_c) - 1.0) < 0.05
        ]

        plane_groups = _merge_planar_wall_groups(aag, plane_walls)
        opposing_pairs = _check_planar_pairs_parallel(plane_groups)
        if not opposing_pairs:
            continue

        # Identify the side wall pair whose direction aligns with an external shaft cylinder
        for g1, g2 in opposing_pairs:
            width_dir = _canonical_unit(g1[0])
            l_dir = _canonical_unit(n_floor.cross(width_dir))
            wall_sep = _wall_pair_separation(aag, g1, g2)
            if wall_sep < 0.5:
                continue

            # Midpoint between the two side walls
            c1 = aag.nodes[g1[1][0]].center
            c2 = aag.nodes[g2[1][0]].center
            side_mid = (c1 + c2) * 0.5
            side_indices = set(g1[1] + g2[1])

            matched_shaft: _FaceNode | None = None
            for sh in ext_cyls:
                assert sh.cyl_axis is not None and sh.cyl_radius is not None
                sh_ax = sh.cyl_axis
                if abs(float(sh_ax.direction.dot(l_dir))) < 0.98:
                    continue
                # Floor normal must point radially outward from shaft axis
                radial_floor = (f_nd.center - sh_ax.position) - sh_ax.direction * float(
                    (f_nd.center - sh_ax.position).dot(sh_ax.direction)
                )
                r_floor = float(radial_floor.length)
                if r_floor < 1e-3 or r_floor >= sh.cyl_radius - 0.1:
                    continue
                if float(radial_floor.normalized().dot(n_floor)) < 0.95:
                    continue
                # Side walls must be symmetric about the shaft axis
                perp_mid, _ = _point_to_axis_perp_dist(side_mid, sh_ax.position, sh_ax.direction)
                # perp_mid along width_dir must be small
                sym_err = abs(float((side_mid - sh_ax.position).dot(width_dir)))
                if sym_err > 0.35 or perp_mid > sh.cyl_radius:
                    continue
                # Walls or floor must touch the shaft cylinder (or share an edge with it)
                all_kw_faces = {f_nd.idx} | side_indices | set(cyl_ends)
                touches_shaft = any(
                    lnk.other_idx == sh.idx for fi in all_kw_faces for lnk in aag.nodes[fi].links
                )
                if not touches_shaft:
                    continue
                matched_shaft = sh
                break

            if matched_shaft is None:
                continue

            assert matched_shaft.cyl_axis is not None and matched_shaft.cyl_radius is not None
            r_shaft = matched_shaft.cyl_radius
            radial_floor = (f_nd.center - matched_shaft.cyl_axis.position) - (
                matched_shaft.cyl_axis.direction
                * float(
                    (f_nd.center - matched_shaft.cyl_axis.position).dot(
                        matched_shaft.cyl_axis.direction
                    )
                )
            )
            r_floor = float(radial_floor.length)
            kw_depth = round(r_shaft - r_floor, 2)

            # Determine end type and claim all keyway faces
            other_planes = [pg for pg in plane_groups if pg is not g1 and pg is not g2]
            end_plane_faces = [wi for _, lst in other_planes for wi in lst]
            kw_faces = [f_nd.idx, *g1[1], *g2[1], *cyl_ends, *end_plane_faces]
            cyl_end_groups = _merge_cylindrical_wall_groups(aag, cyl_ends)

            if len(cyl_end_groups) >= 2:
                end_type = "round"
                ax0, r0, _, _ = cyl_end_groups[0]
                ax1, r1, _, _ = cyl_end_groups[1]
                c_dist = abs(float((ax1.position - ax0.position).dot(l_dir)))
                kw_len = round(c_dist + r0 + r1, 2)
            else:
                u_min, u_max, _, _ = _project_vertices_uv(
                    [f_nd.face, *(aag.nodes[i].face for i in cyl_ends)],
                    f_nd.center,
                    l_dir,
                    width_dir,
                )
                kw_len = round(u_max - u_min, 2)
                if len(cyl_end_groups) == 1:
                    kw_len = round(kw_len + cyl_end_groups[0][1], 2)
                end_type = "square" if len(other_planes) >= 2 else "open"

            kw_nodes = [aag.nodes[i].face for i in kw_faces]
            ax_dir_unit = _canonical_unit(matched_shaft.cyl_axis.direction)
            rad_dir_unit = n_floor.normalized()

            results.append(
                RecognizedKeyway(
                    center_3d=_vec_tuple(f_nd.center),
                    width=round(wall_sep, 2),
                    length=kw_len,
                    depth=kw_depth,
                    keyway_kind="shaft",
                    end_type=end_type,
                    host_diameter=round(2.0 * r_shaft, 2),
                    axis_dir=_vec_tuple(ax_dir_unit),
                    radial_dir=_vec_tuple(rad_dir_unit),
                    floor_face=f_nd.face,
                    wall_faces=tuple(kw_nodes[1:]),
                )
            )
            claimed.update(kw_faces)
            break

    # --- B. Woodruff Keyseats (internal cylinder perpendicular to external shaft) ---
    for seat_nd in aag.nodes:
        if (
            seat_nd.idx in claimed
            or seat_nd.geom_type != bd.GeomType.CYLINDER
            or not seat_nd.cyl_internal
            or seat_nd.cyl_axis is None
            or seat_nd.cyl_radius is None
        ):
            continue
        s_ax = seat_nd.cyl_axis
        s_rad = seat_nd.cyl_radius

        for sh in ext_cyls:
            if sh.idx == seat_nd.idx or sh.cyl_axis is None or sh.cyl_radius is None:
                continue
            if abs(float(s_ax.direction.dot(sh.cyl_axis.direction))) > 0.05:
                continue
            if not any(lnk.other_idx == sh.idx for lnk in seat_nd.links):
                continue

            # Check two parallel planar side walls perpendicular to s_ax.direction
            side_planes = [
                lnk.other_idx
                for lnk in seat_nd.links
                if lnk.convexity == "concave"
                and (dot_s := _plane_normal_dot(aag.nodes[lnk.other_idx], s_ax.direction))
                is not None
                and abs(abs(dot_s) - 1.0) < 0.05
            ]
            if len(side_planes) < 2:
                continue
            p_groups = _merge_planar_wall_groups(aag, side_planes)
            pairs = _check_planar_pairs_parallel(p_groups)
            if not pairs:
                continue
            g1, g2 = pairs[0]
            w_sep = _wall_pair_separation(aag, g1, g2)

            # Closest distance from seat cylinder surface to shaft axis
            c_dist, c_rad = _point_to_axis_perp_dist(
                s_ax.position, sh.cyl_axis.position, sh.cyl_axis.direction
            )
            r_bottom = c_dist - s_rad
            kw_depth = round(sh.cyl_radius - r_bottom, 2)
            if kw_depth <= 0.1:
                continue

            ax_u = _canonical_unit(sh.cyl_axis.direction)
            _, _, v_min, v_max = _project_vertices_uv(
                [seat_nd.face], seat_nd.center, s_ax.direction, ax_u
            )
            kw_len = round(v_max - v_min, 2)
            rad_dir = (
                c_rad.normalized()
                if c_rad.length > 1e-6
                else _canonical_unit(s_ax.direction.cross(ax_u))
            )

            kw_faces = [seat_nd.idx, *g1[1], *g2[1]]
            results.append(
                RecognizedKeyway(
                    center_3d=_vec_tuple(seat_nd.center),
                    width=round(w_sep, 2),
                    length=kw_len,
                    depth=kw_depth,
                    keyway_kind="woodruff",
                    end_type="round",
                    host_diameter=round(2.0 * sh.cyl_radius, 2),
                    axis_dir=_vec_tuple(ax_u),
                    radial_dir=_vec_tuple(rad_dir),
                    floor_face=seat_nd.face,
                    wall_faces=tuple(aag.nodes[i].face for i in g1[1] + g2[1]),
                )
            )
            claimed.update(kw_faces)
            break

    # --- C. Internal Hub / Bore Keyways ---
    for bore in int_bores:
        if bore.idx in claimed or bore.cyl_axis is None or bore.cyl_radius is None:
            continue
        b_ax = bore.cyl_axis
        b_rad = bore.cyl_radius

        # Side walls meet bore along straight longitudinal convex edges
        cand_sides = [
            lnk.other_idx
            for lnk in bore.links
            if lnk.convexity == "convex"
            and lnk.other_idx not in claimed
            and lnk.edge.geom_type == bd.GeomType.LINE
            and (dot_b := _plane_normal_dot(aag.nodes[lnk.other_idx], b_ax.direction)) is not None
            and abs(dot_b) < 0.05
        ]
        if len(cand_sides) < 2:
            continue
        side_groups = _merge_planar_wall_groups(aag, cand_sides)
        for g1, g2 in _check_planar_pairs_parallel(side_groups):
            w_sep = _wall_pair_separation(aag, g1, g2)
            if w_sep >= 2.0 * b_rad or w_sep < 0.5:
                continue
            w_dir = _canonical_unit(g1[0])
            s1_idx, s2_idx = g1[1][0], g2[1][0]
            mid_side = (aag.nodes[s1_idx].center + aag.nodes[s2_idx].center) * 0.5
            if abs(float((mid_side - b_ax.position).dot(w_dir))) > 0.35:
                continue

            # Find back wall connecting both side walls along concave edges
            back_cands_1 = {
                lnk.other_idx
                for si in g1[1]
                for lnk in aag.nodes[si].links
                if lnk.convexity == "concave" and lnk.other_idx not in claimed
            }
            back_cands_2 = {
                lnk.other_idx
                for si in g2[1]
                for lnk in aag.nodes[si].links
                if lnk.convexity == "concave" and lnk.other_idx not in claimed
            }
            common_back = [
                bi
                for bi in (back_cands_1 & back_cands_2)
                if (dot_ax := _plane_normal_dot(aag.nodes[bi], b_ax.direction)) is not None
                and (dot_w := _plane_normal_dot(aag.nodes[bi], w_dir)) is not None
                and abs(dot_ax) < 0.05
                and abs(dot_w) < 0.05
            ]
            if not common_back:
                continue

            back_nd = aag.nodes[common_back[0]]
            assert back_nd.normal is not None
            r_back, radial_vec = _point_to_axis_perp_dist(
                back_nd.center, b_ax.position, b_ax.direction
            )
            # Back wall must lie between the side walls and face radially inward toward bore axis
            kw_depth = round(r_back - b_rad, 2)
            if (
                r_back <= b_rad + 0.1
                or kw_depth > b_rad * 1.2
                or abs(float((back_nd.center - mid_side).dot(w_dir))) > 0.5
                or float(radial_vec.normalized().dot(back_nd.normal)) > -0.95
            ):
                continue
            ax_u = _canonical_unit(b_ax.direction)
            u_min, u_max, _, _ = _project_vertices_uv([back_nd.face], back_nd.center, ax_u, w_dir)
            kw_len = round(u_max - u_min, 2)
            concave_ends = [
                lnk
                for lnk in back_nd.links
                if lnk.convexity == "concave" and lnk.other_idx not in set(g1[1] + g2[1])
            ]
            end_type = (
                "through" if not concave_ends else ("open" if len(concave_ends) == 1 else "square")
            )

            kw_faces = [back_nd.idx, *g1[1], *g2[1]]
            results.append(
                RecognizedKeyway(
                    center_3d=_vec_tuple(back_nd.center),
                    width=round(w_sep, 2),
                    length=kw_len,
                    depth=kw_depth,
                    keyway_kind="hub",
                    end_type=end_type,
                    host_diameter=round(2.0 * b_rad, 2),
                    axis_dir=_vec_tuple(ax_u),
                    radial_dir=_vec_tuple(radial_vec.normalized()),
                    floor_face=back_nd.face,
                    wall_faces=tuple(aag.nodes[i].face for i in g1[1] + g2[1]),
                )
            )
            claimed.update(kw_faces)

    return results


# ---------------------------------------------------------------------------
# 2. Slot Detector
# ---------------------------------------------------------------------------


def _partition_vertical_walls(
    aag: _SolidAAG,
    indices: Sequence[int],
    axis_normal: bd.Vector,
    *,
    expect_internal_cyl: bool,
) -> tuple[list[int], list[int]] | None:
    """Partition ``indices`` into planar and cylindrical vertical walls, or None if invalid."""
    planes: list[int] = []
    cyls: list[int] = []
    for wi in indices:
        wnd = aag.nodes[wi]
        if wnd.geom_type == bd.GeomType.PLANE and wnd.normal is not None:
            if abs(float(wnd.normal.dot(axis_normal))) > 0.05:
                return None
            planes.append(wi)
        elif wnd.geom_type == bd.GeomType.CYLINDER and wnd.cyl_axis is not None:
            if (
                abs(abs(float(wnd.cyl_axis.direction.dot(axis_normal))) - 1.0) > 0.05
                or wnd.cyl_internal is not expect_internal_cyl
            ):
                return None
            cyls.append(wi)
        else:
            return None
    return (planes, cyls)


@dataclass
class _WallRingGeometry:
    """Classified 2D footprint of a closed vertical wall ring perpendicular to ``axis_normal``."""

    shape_kind: str  # "obround" | "rectangular" | "polygonal"
    width: float
    length: float
    radius: float | None
    length_dir: bd.Vector
    width_dir: bd.Vector


def _classify_wall_ring(
    aag: _SolidAAG,
    planes: Sequence[int],
    cyls: Sequence[int],
    axis_normal: bd.Vector,
    cap_faces: Sequence[bd.Face],
    center_ref: bd.Vector,
) -> _WallRingGeometry:
    """Classify a closed wall ring into ``obround``, ``rectangular``, or ``polygonal``."""
    p_groups = _merge_planar_wall_groups(aag, planes)
    c_groups = _merge_cylindrical_wall_groups(aag, cyls)
    pairs = _check_planar_pairs_parallel(p_groups)

    if len(p_groups) == 2 and len(pairs) == 1 and len(c_groups) == 2:
        (_, r0, sw0, _), (_, r1, sw1, _) = c_groups[0], c_groups[1]
        if abs(r0 - r1) <= 0.1 and 150.0 <= sw0 <= 210.0 and 150.0 <= sw1 <= 210.0:
            ax0, ax1 = c_groups[0][0], c_groups[1][0]
            delta = ax1.position - ax0.position
            c_dist = float((delta - axis_normal * float(delta.dot(axis_normal))).length)
            if c_dist > 0.1:
                w_dir = _canonical_unit(p_groups[0][0])
                l_dir = _canonical_unit(axis_normal.cross(w_dir))
                slot_w = round(2.0 * r0, 2)
                return _WallRingGeometry(
                    shape_kind="obround",
                    width=slot_w,
                    length=round(c_dist + slot_w, 2),
                    radius=round(r0, 2),
                    length_dir=l_dir,
                    width_dir=w_dir,
                )

    if len(p_groups) == 4 and len(pairs) == 2 and len(c_groups) in (0, 4):
        g_a1, g_a2 = pairs[0]
        g_b1, g_b2 = pairs[1]
        if abs(float(g_a1[0].dot(g_b1[0]))) < 0.05:
            span_a = _wall_pair_separation(aag, g_a1, g_a2)
            span_b = _wall_pair_separation(aag, g_b1, g_b2)
            if span_a >= span_b:
                rect_l, rect_w = span_a, span_b
                l_dir, w_dir = _canonical_unit(g_a1[0]), _canonical_unit(g_b1[0])
            else:
                rect_l, rect_w = span_b, span_a
                l_dir, w_dir = _canonical_unit(g_b1[0]), _canonical_unit(g_a1[0])
            radii = [cg[1] for cg in c_groups]
            corner_r = (
                round(sum(radii) / len(radii), 2)
                if radii and max(radii) - min(radii) <= 0.1
                else None
            )
            if not c_groups or corner_r is not None:
                return _WallRingGeometry(
                    shape_kind="rectangular",
                    width=round(rect_w, 2),
                    length=round(rect_l, 2),
                    radius=corner_r,
                    length_dir=l_dir,
                    width_dir=w_dir,
                )

    l_dir, w_dir = _orthonormal_basis(axis_normal)
    proj_faces = list(cap_faces) if cap_faces else [aag.nodes[i].face for i in (*planes, *cyls)]
    u0, u1, v0, v1 = _project_vertices_uv(proj_faces, center_ref, l_dir, w_dir)
    su, sv = u1 - u0, v1 - v0
    if sv > su:
        l_dir, w_dir = w_dir, l_dir
        su, sv = sv, su
    radii = [cg[1] for cg in c_groups]
    corner_r = (
        round(sum(radii) / len(radii), 2) if radii and max(radii) - min(radii) <= 0.1 else None
    )
    return _WallRingGeometry(
        shape_kind="polygonal",
        width=round(sv, 2),
        length=round(su, 2),
        radius=corner_r,
        length_dir=l_dir,
        width_dir=w_dir,
    )


def _detect_slots_in_aag(
    aag: _SolidAAG,
    claimed: set[int],
    *,
    through_loops: list[tuple[_FaceNode, _FaceNode, list[int], float]],
) -> tuple[list[RecognizedSlot], list[tuple[_FaceNode, _FaceNode, list[int], float]]]:
    """Detect obround (blind & through), channel, half-open, and elongated through slots."""
    results: list[RecognizedSlot] = []
    remaining_loops: list[tuple[_FaceNode, _FaceNode, list[int], float]] = []

    # --- A. Through internal loops (obround & elongated rectangular) ---
    for top_nd, bot_nd, ring, height in through_loops:
        if any(wi in claimed for wi in ring):
            continue
        assert top_nd.normal is not None
        n_top = top_nd.normal
        planes = [wi for wi in ring if aag.nodes[wi].geom_type == bd.GeomType.PLANE]
        cyls = [wi for wi in ring if aag.nodes[wi].geom_type == bd.GeomType.CYLINDER]
        c_mid = sum((aag.nodes[i].center for i in ring), bd.Vector(0, 0, 0)) * (1.0 / len(ring))
        geom = _classify_wall_ring(aag, planes, cyls, n_top, (), c_mid)

        if geom.shape_kind == "obround":
            results.append(
                RecognizedSlot(
                    center_3d=_vec_tuple(c_mid),
                    width=geom.width,
                    length=geom.length,
                    depth="THRU",
                    slot_kind="obround",
                    end_radius=geom.radius,
                    axis_dir=_vec_tuple(_canonical_unit(n_top)),
                    length_dir=_vec_tuple(geom.length_dir),
                    width_dir=_vec_tuple(geom.width_dir),
                    is_through=True,
                    wall_faces=tuple(aag.nodes[i].face for i in ring),
                )
            )
            claimed.update(ring)
            continue

        if (
            geom.shape_kind == "rectangular"
            and geom.width > 0.2
            and geom.length / geom.width >= 1.5
        ):
            results.append(
                RecognizedSlot(
                    center_3d=_vec_tuple(c_mid),
                    width=geom.width,
                    length=geom.length,
                    depth="THRU",
                    slot_kind="rectangular_through",
                    end_radius=geom.radius,
                    axis_dir=_vec_tuple(_canonical_unit(n_top)),
                    length_dir=_vec_tuple(geom.length_dir),
                    width_dir=_vec_tuple(geom.width_dir),
                    is_through=True,
                    wall_faces=tuple(aag.nodes[i].face for i in ring),
                )
            )
            claimed.update(ring)
            continue

        remaining_loops.append((top_nd, bot_nd, ring, height))

    # --- B. Blind Obround, Open Channel, and Half-Open Slots (with planar floor) ---
    # Sort candidate floors by area descending so long slot floors are claimed before small end walls.
    planar_slot_floors = sorted(
        (
            nd
            for nd in aag.nodes
            if nd.idx not in claimed and nd.geom_type == bd.GeomType.PLANE and nd.normal is not None
        ),
        key=lambda nd: -nd.area,
    )
    for f_nd in planar_slot_floors:
        if f_nd.idx in claimed:
            continue
        assert f_nd.normal is not None
        n_floor = f_nd.normal
        ow_links = _links_for_wire(f_nd, f_nd.outer_edges)
        if not ow_links:
            continue

        concave_links = [lnk for lnk in ow_links if lnk.convexity == "concave"]
        convex_links = [lnk for lnk in ow_links if lnk.convexity == "convex"]
        if len(concave_links) < 2:
            continue

        wall_indices = list(dict.fromkeys(lnk.other_idx for lnk in concave_links))
        if any(wi in claimed for wi in wall_indices):
            continue

        # Expand across tangent wall splits perpendicular to floor
        expanded: list[int] = _expand_tangent_wall_group(aag, wall_indices, normal_axis=n_floor)
        if any(wi in claimed for wi in expanded):
            continue

        part = _partition_vertical_walls(aag, expanded, n_floor, expect_internal_cyl=True)
        if part is None:
            continue
        planes, cyls = part

        p_groups = _merge_planar_wall_groups(aag, planes)
        c_groups = _merge_cylindrical_wall_groups(aag, cyls)
        pairs = _check_planar_pairs_parallel(p_groups)
        if not pairs:
            continue

        # B1. Blind Obround Slot: all outer edges concave, 2 parallel planes + 2 ~180 deg ends
        if not convex_links and len(p_groups) == 2 and len(pairs) == 1 and len(c_groups) == 2:
            (_, r0, sw0, _), (_, r1, sw1, _) = c_groups[0], c_groups[1]
            if abs(r0 - r1) <= 0.1 and 150.0 <= sw0 <= 210.0 and 150.0 <= sw1 <= 210.0:
                ax0, ax1 = c_groups[0][0], c_groups[1][0]
                c_dist = float(
                    (
                        (ax1.position - ax0.position)
                        - n_floor * float((ax1.position - ax0.position).dot(n_floor))
                    ).length
                )
                if c_dist > 0.1:
                    w_dir = _canonical_unit(p_groups[0][0])
                    l_dir = _canonical_unit(n_floor.cross(w_dir))
                    slot_w = round(2.0 * r0, 2)
                    slot_l = round(c_dist + slot_w, 2)
                    depth = _measure_wall_height(aag, expanded, f_nd.center, n_floor)
                    if depth > 0.05:
                        results.append(
                            RecognizedSlot(
                                center_3d=_vec_tuple(f_nd.center),
                                width=slot_w,
                                length=slot_l,
                                depth=depth,
                                slot_kind="obround",
                                end_radius=round(r0, 2),
                                axis_dir=_vec_tuple(n_floor),
                                length_dir=_vec_tuple(l_dir),
                                width_dir=_vec_tuple(w_dir),
                                is_through=False,
                                floor_face=f_nd.face,
                                wall_faces=tuple(aag.nodes[i].face for i in expanded),
                            )
                        )
                        claimed.add(f_nd.idx)
                        claimed.update(expanded)
                        continue

        # B2. Open Channel (2 parallel concave walls + 2 convex open ends)
        # B3. Half-Open Slot (2 parallel concave walls + 1 concave end + 1 convex open end)
        if convex_links and len(pairs) == 1 and len(p_groups) in (2, 3):
            g1, g2 = pairs[0]
            w_dir = _canonical_unit(g1[0])
            l_dir = _canonical_unit(n_floor.cross(w_dir))
            slot_w = _wall_pair_separation(aag, g1, g2)
            # Confirm every convex link is an end exit (in-face direction along l_dir)
            end_ok = all(
                abs(float(lnk.in_face_dir.dot(l_dir))) > 0.85
                or abs(float(lnk.in_face_dir.dot(w_dir))) < 0.25
                for lnk in convex_links
            )
            # Confirm side walls actually rise above floor and terminate on convex top edges
            has_top_rim = all(
                any(
                    lnk.convexity == "convex"
                    and (dot_t := _plane_normal_dot(aag.nodes[lnk.other_idx], n_floor)) is not None
                    and dot_t > 0.9
                    for lnk in aag.nodes[wi].links
                )
                for wi in g1[1] + g2[1]
            )
            if not end_ok or not has_top_rim:
                continue

            other_planes = [pg for pg in p_groups if pg is not g1 and pg is not g2]
            if len(other_planes) == 0 and len(c_groups) == 0 and len(convex_links) >= 2:
                slot_kind = "channel"
                end_r: float | None = None
            elif (len(other_planes) == 1 and len(c_groups) == 0) or (
                len(other_planes) == 0 and len(c_groups) == 1 and 150.0 <= c_groups[0][2] <= 210.0
            ):
                slot_kind = "half_open"
                end_r = round(c_groups[0][1], 2) if c_groups else None
            else:
                continue

            u_min, u_max, _, _ = _project_vertices_uv([f_nd.face], f_nd.center, l_dir, w_dir)
            slot_l = round(u_max - u_min, 2)
            depth = _measure_wall_height(aag, expanded, f_nd.center, n_floor)
            if depth > 0.05 and slot_w > 0.1 and slot_l > 0.1:
                results.append(
                    RecognizedSlot(
                        center_3d=_vec_tuple(f_nd.center),
                        width=round(slot_w, 2),
                        length=slot_l,
                        depth=depth,
                        slot_kind=slot_kind,
                        end_radius=end_r,
                        axis_dir=_vec_tuple(n_floor),
                        length_dir=_vec_tuple(l_dir),
                        width_dir=_vec_tuple(w_dir),
                        is_through=False,
                        floor_face=f_nd.face,
                        wall_faces=tuple(aag.nodes[i].face for i in expanded),
                    )
                )
                claimed.add(f_nd.idx)
                claimed.update(expanded)

    return results, remaining_loops


# ---------------------------------------------------------------------------
# 3. Pocket Detector
# ---------------------------------------------------------------------------


def _detect_pockets_in_aag(
    aag: _SolidAAG,
    claimed: set[int],
    *,
    remaining_through_loops: Sequence[tuple[_FaceNode, _FaceNode, list[int], float]],
    include_through: bool,
) -> list[RecognizedPocket]:
    """Detect blind rectangular/polygonal pockets (and optional through pockets)."""
    results: list[RecognizedPocket] = []

    for f_nd in aag.nodes:
        if f_nd.idx in claimed or f_nd.geom_type != bd.GeomType.PLANE or f_nd.normal is None:
            continue
        n_floor = f_nd.normal
        ow_links = _links_for_wire(f_nd, f_nd.outer_edges)
        if not ow_links:
            continue
        # Blind pocket outer boundary must be closed by concave edges
        if not all(lnk.convexity == "concave" for lnk in ow_links):
            continue

        seed_walls = list(dict.fromkeys(lnk.other_idx for lnk in ow_links))
        if any(wi in claimed for wi in seed_walls):
            continue
        expanded = _expand_tangent_wall_group(aag, seed_walls, normal_axis=n_floor)
        if any(wi in claimed for wi in expanded):
            continue

        part = _partition_vertical_walls(aag, expanded, n_floor, expect_internal_cyl=True)
        if part is None:
            continue
        planes, cyls = part
        if len(planes) < 3:
            continue

        # Ensure walls actually close upward onto top face(s) via convex edges
        has_top_convex = any(
            lnk.convexity == "convex"
            and (dot_t := _plane_normal_dot(aag.nodes[lnk.other_idx], n_floor)) is not None
            and dot_t > 0.85
            for wi in expanded
            for lnk in aag.nodes[wi].links
        )
        if not has_top_convex:
            continue

        depth = _measure_wall_height(aag, expanded, f_nd.center, n_floor)
        if depth <= 0.05:
            continue

        geom = _classify_wall_ring(aag, planes, cyls, n_floor, [f_nd.face], f_nd.center)
        if geom.shape_kind == "obround":
            continue
        results.append(
            RecognizedPocket(
                center_3d=_vec_tuple(f_nd.center),
                width=geom.width,
                length=geom.length,
                depth=depth,
                corner_radius=geom.radius,
                axis_dir=_vec_tuple(n_floor),
                length_dir=_vec_tuple(geom.length_dir),
                width_dir=_vec_tuple(geom.width_dir),
                shape_kind=geom.shape_kind,
                is_through=False,
                floor_face=f_nd.face,
                wall_faces=tuple(aag.nodes[i].face for i in expanded),
            )
        )
        claimed.add(f_nd.idx)
        claimed.update(expanded)

    if include_through:
        for top_nd, _, ring, _ in remaining_through_loops:
            if any(wi in claimed for wi in ring):
                continue
            assert top_nd.normal is not None
            n_top = top_nd.normal
            planes = [wi for wi in ring if aag.nodes[wi].geom_type == bd.GeomType.PLANE]
            cyls = [wi for wi in ring if aag.nodes[wi].geom_type == bd.GeomType.CYLINDER]
            c_mid = sum((aag.nodes[i].center for i in ring), bd.Vector(0, 0, 0)) * (1.0 / len(ring))
            geom = _classify_wall_ring(aag, planes, cyls, n_top, (), c_mid)
            if geom.shape_kind == "rectangular":
                results.append(
                    RecognizedPocket(
                        center_3d=_vec_tuple(c_mid),
                        width=geom.width,
                        length=geom.length,
                        depth="THRU",
                        corner_radius=geom.radius,
                        axis_dir=_vec_tuple(_canonical_unit(n_top)),
                        length_dir=_vec_tuple(geom.length_dir),
                        width_dir=_vec_tuple(geom.width_dir),
                        shape_kind="rectangular",
                        is_through=True,
                        wall_faces=tuple(aag.nodes[i].face for i in ring),
                    )
                )
                claimed.update(ring)

    return results


# ---------------------------------------------------------------------------
# 4. Rib & Gusset Detector
# ---------------------------------------------------------------------------


def _uv_bbox_single(
    face: bd.Face, origin: bd.Vector, u: bd.Vector, v: bd.Vector
) -> tuple[float, float, float, float]:
    return _project_vertices_uv([face], origin, u, v)


def _detect_ribs_in_aag(aag: _SolidAAG, claimed: set[int]) -> list[RecognizedRib]:
    """Detect stiffening gusset ribs, rectangular bracing ribs, and cavity webs."""
    results: list[RecognizedRib] = []
    planar_indices = [
        nd.idx
        for nd in aag.nodes
        if nd.idx not in claimed and nd.geom_type == bd.GeomType.PLANE and nd.normal is not None
    ]

    # Candidate pairs of parallel opposing planar faces whose normals point away from each other
    candidates: list[tuple[float, int, int, float, float]] = []
    for pos_a, ia in enumerate(planar_indices):
        na_nd = aag.nodes[ia]
        assert na_nd.normal is not None
        na = na_nd.normal
        u, v = _orthonormal_basis(na)
        au0, au1, av0, av1 = _uv_bbox_single(na_nd.face, na_nd.center, u, v)

        for ib in planar_indices[pos_a + 1 :]:
            nb_nd = aag.nodes[ib]
            assert nb_nd.normal is not None
            nb = nb_nd.normal
            if float(na.dot(nb)) > -0.995:
                continue
            # Outward normals point away from each other => solid rib (c_a - c_b) . n_a > 0
            thickness = float((na_nd.center - nb_nd.center).dot(na))
            if thickness < 0.5:
                continue
            bu0, bu1, bv0, bv1 = _uv_bbox_single(nb_nd.face, na_nd.center, u, v)
            ov_u = max(0.0, min(au1, bu1) - max(au0, bu0))
            ov_v = max(0.0, min(av1, bv1) - max(av0, bv0))
            ov_area = ov_u * ov_v
            min_area = min(na_nd.area, nb_nd.area)
            if min_area <= 1e-4 or ov_area < 0.5 * min_area:
                continue
            span_u = max(au1, bu1) - min(au0, bu0)
            span_v = max(av1, bv1) - min(av0, bv0)
            max_span = max(span_u, span_v)
            min_span = min(span_u, span_v)
            if thickness > 0.55 * max_span or thickness >= 0.95 * min_span:
                continue
            candidates.append((thickness, ia, ib, span_u, span_v))

    # Process thinnest / smallest-area pairs first so nested ribs pair accurately
    candidates.sort(key=lambda item: (round(item[0], 2), aag.nodes[item[1]].area))

    for thickness, ia, ib, _, _ in candidates:
        if ia in claimed or ib in claimed:
            continue
        na_nd, nb_nd = aag.nodes[ia], aag.nodes[ib]
        assert na_nd.normal is not None
        n_thick = _canonical_unit(na_nd.normal)

        # Find convex bridging crest/end faces connecting BOTH cheek faces
        adj_a = {lnk.other_idx: lnk for lnk in na_nd.links if lnk.convexity == "convex"}
        adj_b = {lnk.other_idx: lnk for lnk in nb_nd.links if lnk.convexity == "convex"}
        crest_indices = [
            ci
            for ci in (set(adj_a) & set(adj_b))
            if ci not in claimed
            and (dot_cr := _plane_normal_dot(aag.nodes[ci], n_thick)) is not None
            and abs(dot_cr) < 0.25
        ]
        if not crest_indices:
            continue

        # Collect outer concave attachment directions present on BOTH cheeks (shared host boundary)
        crest_set = set(crest_indices)

        def _cheek_concave_dirs(
            cheek_nd: _FaceNode,
            *,
            _crest: set[int] = crest_set,
            _ia: int = ia,
            _ib: int = ib,
        ) -> list[bd.Vector]:
            dirs: list[bd.Vector] = []
            for lnk in cheek_nd.links:
                if (
                    lnk.is_outer
                    and lnk.convexity == "concave"
                    and lnk.other_idx not in _crest
                    and lnk.other_idx != _ia
                    and lnk.other_idx != _ib
                ):
                    att_dir = lnk.in_face_dir * -1.0
                    if att_dir.length > 1e-6:
                        dirs.append(att_dir.normalized())
            return dirs

        dirs_a = _cheek_concave_dirs(na_nd)
        dirs_b = _cheek_concave_dirs(nb_nd)
        if not dirs_a or not dirs_b:
            continue

        # Require each attachment direction to be matched on BOTH opposite cheeks
        shared_dirs = [da for da in dirs_a if any(float(da.dot(db)) > 0.90 for db in dirs_b)]
        if not shared_dirs:
            continue

        # Cluster shared attachment directions within ~25 deg (cos > 0.90)
        dir_clusters: list[bd.Vector] = []
        for ad in shared_dirs:
            if not any(float(ad.dot(dc)) > 0.90 for dc in dir_clusters):
                dir_clusters.append(ad)

        # Check for sloped crest faces relative to attachment directions
        slope_angle: float | None = None
        for ci in crest_indices:
            cn = aag.nodes[ci].normal
            if cn is None:
                continue
            for dc in dir_clusters:
                # Angle between crest normal and attachment direction (0 or 90 => orthogonal/flat; 5..85 => sloped)
                ang = math.degrees(math.acos(max(-1.0, min(1.0, abs(float(cn.dot(dc)))))))
                if 5.0 <= ang <= 85.0:
                    slope_angle = round(90.0 - ang, 1)
                    break
            if slope_angle is not None:
                break

        if len(dir_clusters) < 2 and slope_angle is None:
            continue

        if slope_angle is not None:
            rib_kind = "gusset"
        elif any(
            float(d1.dot(d2)) < -0.90
            for idx1, d1 in enumerate(dir_clusters)
            for d2 in dir_clusters[idx1 + 1 :]
        ):
            rib_kind = "web"
        else:
            rib_kind = "rectangular"

        # Local orthonormal basis aligned with primary attachment direction
        h_pref = dir_clusters[0]
        proj_h = h_pref - n_thick * float(h_pref.dot(n_thick))
        if proj_h.length > 1e-6:
            h_dir = _canonical_unit(proj_h)
            l_dir = _canonical_unit(n_thick.cross(h_dir))
        else:
            l_dir, h_dir = _orthonormal_basis(n_thick)

        c_mid = (na_nd.center + nb_nd.center) * 0.5
        u0, u1, v0, v1 = _project_vertices_uv([na_nd.face, nb_nd.face], c_mid, l_dir, h_dir)
        rib_len = round(u1 - u0, 2)
        rib_h = round(v1 - v0, 2)
        if rib_len < rib_h and rib_kind in ("rectangular", "web"):
            rib_len, rib_h = rib_h, rib_len
            l_dir, h_dir = h_dir, l_dir

        results.append(
            RecognizedRib(
                center_3d=_vec_tuple(c_mid),
                thickness=round(thickness, 2),
                length=rib_len,
                height=rib_h,
                rib_kind=rib_kind,
                thickness_dir=_vec_tuple(n_thick),
                length_dir=_vec_tuple(l_dir),
                height_dir=_vec_tuple(h_dir),
                slope_angle_deg=slope_angle,
                cheek_faces=(na_nd.face, nb_nd.face),
                crest_faces=tuple(aag.nodes[ci].face for ci in crest_indices),
            )
        )
        claimed.add(ia)
        claimed.add(ib)
        claimed.update(crest_indices)

    return results


# ---------------------------------------------------------------------------
# 5. External Boss Detector (Cylindrical + Non-Cylindrical)
# ---------------------------------------------------------------------------


def _detect_bosses_in_aag(aag: _SolidAAG, claimed: set[int]) -> list[RecognizedBoss]:
    """Detect cylindrical and prismatic/obround/polygonal external bosses."""
    results: list[RecognizedBoss] = []

    # --- A. Cylindrical External Bosses (merge coaxial split faces; require > 200 deg) ---
    ext_cyl_indices = [
        nd.idx
        for nd in aag.nodes
        if nd.idx not in claimed
        and nd.geom_type == bd.GeomType.CYLINDER
        and nd.cyl_internal is False
        and nd.cyl_axis is not None
        and nd.cyl_radius is not None
    ]
    for ax, r, sweep_deg, grp in _merge_cylindrical_wall_groups(aag, ext_cyl_indices):
        if sweep_deg < 200.0 or r <= 0.0:
            continue
        ax_d = _canonical_unit(ax.direction)
        ts = [
            float((bd.Vector(vx.X, vx.Y, vx.Z) - ax.position).dot(ax_d))
            for i in grp
            for vx in aag.nodes[i].face.vertices()
        ]
        if not ts:
            continue
        t_min, t_max = min(ts), max(ts)
        f_len = round(t_max - t_min, 2)
        if f_len <= 0.05:
            continue
        mid_pt = ax.position + ax_d * (0.5 * (t_min + t_max))
        dia = round(2.0 * r, 2)
        u_dir, v_dir = _orthonormal_basis(ax_d)
        results.append(
            RecognizedBoss(
                center_3d=_vec_tuple(mid_pt),
                diameter=dia,
                height=f_len,
                axis_dir=_vec_tuple(ax_d),
                shape_kind="cylindrical",
                width=dia,
                length=dia,
                length_dir=_vec_tuple(u_dir),
                width_dir=_vec_tuple(v_dir),
                side_faces=tuple(aag.nodes[i].face for i in grp),
            )
        )
        claimed.update(grp)

    # --- B. Non-Cylindrical External Bosses (convex top outer wire + concave base seating) ---
    for f_top in aag.nodes:
        if f_top.idx in claimed or f_top.geom_type != bd.GeomType.PLANE or f_top.normal is None:
            continue
        n_top = f_top.normal
        ow_links = _links_for_wire(f_top, f_top.outer_edges)
        if len(ow_links) < 3 or not all(lnk.convexity == "convex" for lnk in ow_links):
            continue

        seed_sides = list(dict.fromkeys(lnk.other_idx for lnk in ow_links))
        if any(si in claimed for si in seed_sides):
            continue
        expanded = _expand_tangent_wall_group(aag, seed_sides, normal_axis=n_top)
        if any(si in claimed for si in expanded):
            continue

        part = _partition_vertical_walls(aag, expanded, n_top, expect_internal_cyl=False)
        if part is None:
            continue
        planes, cyls = part
        if len(planes) < 2:
            continue

        # Must sit freely on a base (no concave vertical side junctions to taller walls)
        # and at least 75% of base perimeter must meet base face(s) along concave edges.
        expanded_set = set(expanded)
        concave_base_len = 0.0
        total_base_len = 0.0
        has_side_concave = False
        base_heights: list[float] = []

        for wi in expanded:
            wnd = aag.nodes[wi]
            for lnk in wnd.links:
                if lnk.other_idx == f_top.idx or lnk.other_idx in expanded_set:
                    continue
                ond = aag.nodes[lnk.other_idx]
                if lnk.convexity == "concave" and ond.normal is not None:
                    if float(ond.normal.dot(n_top)) > 0.85:
                        concave_base_len += lnk.length
                        total_base_len += lnk.length
                        h_val = float((f_top.center - lnk.midpoint).dot(n_top))
                        if h_val > 1e-3:
                            base_heights.append(h_val)
                    elif lnk.other_idx in claimed:
                        continue
                    else:
                        has_side_concave = True
                        break
                elif (
                    lnk.convexity == "convex"
                    and ond.normal is not None
                    and float(ond.normal.dot(n_top)) < -0.85
                ):
                    total_base_len += lnk.length
            if has_side_concave:
                break

        if has_side_concave or total_base_len <= 1e-4 or concave_base_len / total_base_len < 0.75:
            continue
        if not base_heights:
            continue

        boss_h = round(max(base_heights), 2)
        geom = _classify_wall_ring(aag, planes, cyls, n_top, [f_top.face], f_top.center)
        center_3d = f_top.center - n_top * (boss_h * 0.5)
        results.append(
            RecognizedBoss(
                center_3d=_vec_tuple(center_3d),
                diameter=None,
                height=boss_h,
                axis_dir=_vec_tuple(n_top),
                shape_kind=geom.shape_kind,
                width=geom.width,
                length=geom.length,
                corner_radius=geom.radius,
                length_dir=_vec_tuple(geom.length_dir),
                width_dir=_vec_tuple(geom.width_dir),
                top_face=f_top.face,
                side_faces=tuple(aag.nodes[i].face for i in expanded),
            )
        )
        claimed.add(f_top.idx)
        claimed.update(expanded)

    return results


# ---------------------------------------------------------------------------
# 6. Holes, Bolt Circles, Steps & Quantity Grouping
# ---------------------------------------------------------------------------


def _detect_holes_in_aag(
    aag: _SolidAAG,
    claimed: set[int],
    *,
    explicit_threads: list[tuple[tuple[float, float, float], str]],
    infer_threads: bool,
    threaded_diameters: dict[float, str] | None,
    thread_tolerance: float,
) -> list[RecognizedHole]:
    """Detect cylindrical holes, counterbores, countersinks, and threads in ``aag``."""
    cyl_nodes = [
        nd
        for nd in aag.nodes
        if nd.idx not in claimed
        and nd.geom_type == bd.GeomType.CYLINDER
        and nd.cyl_internal is True
        and nd.cyl_axis is not None
        and nd.cyl_radius is not None
        and nd.cyl_radius > 0.0
    ]
    if not cyl_nodes:
        return []

    cone_faces = [nd.face for nd in aag.nodes if nd.geom_type == bd.GeomType.CONE]
    bb_solid = aag.bbox

    # Merge split coaxial cylindrical faces of equal radius so seam-split holes keep > 200 deg
    same_cyl_groups: list[list[_FaceNode]] = []
    for nd in cyl_nodes:
        assert nd.cyl_axis is not None and nd.cyl_radius is not None
        matched = False
        for grp in same_cyl_groups:
            rep = grp[0]
            assert rep.cyl_axis is not None and rep.cyl_radius is not None
            if abs(rep.cyl_radius - nd.cyl_radius) < 0.05 and _axes_collinear(
                rep.cyl_axis.position,
                rep.cyl_axis.direction,
                nd.cyl_axis.position,
                nd.cyl_axis.direction,
                tol=0.1,
            ):
                grp.append(nd)
                matched = True
                break
        if not matched:
            same_cyl_groups.append([nd])

    raw_holes: list[dict[str, Any]] = []
    for grp in same_cyl_groups:
        sweep_total = sum(nd.cyl_sweep_deg for nd in grp)
        # Filter out 90 deg pocket fillets and 180 deg slot ends
        if sweep_total < 200.0:
            continue
        rep = grp[0]
        assert rep.cyl_axis is not None and rep.cyl_radius is not None
        axis = rep.cyl_axis
        dia = 2.0 * rep.cyl_radius

        ts = [
            float((bd.Vector(vx.X, vx.Y, vx.Z) - axis.position).dot(axis.direction))
            for nd in grp
            for vx in nd.face.vertices()
        ]
        f_len = (max(ts) - min(ts)) if ts else 0.0
        if f_len <= 1e-4:
            bb = rep.face.bounding_box()
            f_len = float(
                bb.size.Z
                if abs(axis.direction.Z) > 0.8
                else (bb.size.Y if abs(axis.direction.Y) > 0.8 else bb.size.X)
            )
        t_mid = (
            0.5 * (min(ts) + max(ts))
            if ts
            else float((rep.center - axis.position).dot(axis.direction))
        )
        pos = axis.position + axis.direction * t_mid

        grp_set = {node.idx for node in grp}
        has_floor = False
        min_open_exit = False
        max_open_exit = False
        t_lo = min(ts) if ts else 0.0
        t_hi = max(ts) if ts else 0.0
        for node in grp:
            for lnk in node.links:
                if lnk.other_idx in grp_set:
                    continue
                ond = aag.nodes[lnk.other_idx]
                t_lnk = float((lnk.midpoint - axis.position).dot(axis.direction))
                if lnk.convexity == "concave":
                    if ond.geom_type == bd.GeomType.PLANE and ond.normal is not None:
                        if abs(float(ond.normal.dot(axis.direction))) > 0.9:
                            has_floor = True
                    elif ond.geom_type == bd.GeomType.CONE:
                        c_bb = ond.face.bounding_box()
                        max_span = max(float(c_bb.size.X), float(c_bb.size.Y), float(c_bb.size.Z))
                        if max_span <= dia + 0.25:
                            has_floor = True
                        elif ts:
                            if abs(t_lnk - t_lo) <= abs(t_lnk - t_hi):
                                min_open_exit = True
                            else:
                                max_open_exit = True
                elif (
                    lnk.convexity in ("convex", "tangent")
                    and ts
                    and (abs(t_lnk - t_lo) < 0.25 or abs(t_lnk - t_hi) < 0.25)
                ):
                    # Only axial (circular) end seams count as open hole exits, not lateral keyway walls
                    if abs(t_lnk - t_lo) <= abs(t_lnk - t_hi):
                        min_open_exit = True
                    else:
                        max_open_exit = True

        solid_dim = float(
            bb_solid.size.Z
            if abs(axis.direction.Z) > 0.8
            else (bb_solid.size.Y if abs(axis.direction.Y) > 0.8 else bb_solid.size.X)
        )
        is_thru = (not has_floor and min_open_exit and max_open_exit) or (
            abs(f_len - solid_dim) < 1.0 or f_len >= solid_dim - 0.5
        )
        depth_val: float | str = "THRU" if is_thru else round(f_len, 2)

        raw_holes.append(
            {
                "axis_pos": (float(pos.X), float(pos.Y), float(pos.Z)),
                "axis_dir": (
                    float(axis.direction.X),
                    float(axis.direction.Y),
                    float(axis.direction.Z),
                ),
                "diameter": round(dia, 2),
                "depth": depth_val,
                "f_len": f_len,
                "face": rep.face,
            }
        )

    coaxial_groups: list[list[dict[str, Any]]] = []
    for h in raw_holes:
        matched = False
        for coaxial_grp in coaxial_groups:
            rep_h = coaxial_grp[0]
            p1, p2 = rep_h["axis_pos"], h["axis_pos"]
            d1, d2 = rep_h["axis_dir"], h["axis_dir"]
            if abs(abs(d1[0] * d2[0] + d1[1] * d2[1] + d1[2] * d2[2]) - 1.0) < 1e-2:
                dx, dy, dz = p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]
                cx = dy * d1[2] - dz * d1[1]
                cy = dz * d1[0] - dx * d1[2]
                cz = dx * d1[1] - dy * d1[0]
                if math.sqrt(cx**2 + cy**2 + cz**2) < 0.5:
                    coaxial_grp.append(h)
                    matched = True
                    break
        if not matched:
            coaxial_groups.append([h])

    recognized: list[RecognizedHole] = []
    for coaxial_grp in coaxial_groups:
        if len(coaxial_grp) == 1:
            h = coaxial_grp[0]
            csink_dia = None
            csink_ang = 90.0
            for cf in cone_faces:
                c_axis = cf.axis_of_rotation
                if c_axis:
                    c_dot = c_axis.direction.dot(bd.Vector(h["axis_dir"]))
                    if abs(abs(c_dot) - 1.0) < 1e-2:
                        perp_c, _ = _point_to_axis_perp_dist(
                            c_axis.position, bd.Vector(*h["axis_pos"]), bd.Vector(*h["axis_dir"])
                        )
                        if perp_c < 0.5:
                            c_bb = cf.bounding_box()
                            csink_dia = round(float(max(c_bb.size.X, c_bb.size.Y)), 2)
                            break
            recognized.append(
                RecognizedHole(
                    center_3d=h["axis_pos"],
                    diameter=h["diameter"],
                    depth=h["depth"],
                    countersink_dia=csink_dia,
                    countersink_angle=csink_ang,
                    axis_dir=h["axis_dir"],
                )
            )
        else:
            coaxial_grp.sort(key=lambda item: item["diameter"])
            main_h, cbore_h = coaxial_grp[0], coaxial_grp[1]
            recognized.append(
                RecognizedHole(
                    center_3d=main_h["axis_pos"],
                    diameter=main_h["diameter"],
                    depth=main_h["depth"],
                    counterbore_dia=cbore_h["diameter"],
                    counterbore_depth=round(cbore_h["f_len"], 2),
                    axis_dir=main_h["axis_dir"],
                )
            )

    for r_hole in recognized:
        for t_pos, t_spec in explicit_threads:
            if math.dist((r_hole.center_3d[0], r_hole.center_3d[1]), (t_pos[0], t_pos[1])) < 0.5:
                r_hole.is_threaded = True
                r_hole.thread_spec = t_spec
                r_hole.thread_source = "bd_warehouse"
                break

    if threaded_diameters:
        from build123d_techdraw.annotations.threads import get_thread_spec

        for r_hole in recognized:
            if r_hole.is_threaded:
                continue
            for tap_dia, designation in threaded_diameters.items():
                if abs(r_hole.diameter - float(tap_dia)) <= thread_tolerance:
                    r_hole.is_threaded = True
                    r_hole.thread_spec = get_thread_spec(designation).designation
                    r_hole.thread_source = "explicit"
                    break

    if infer_threads:
        from build123d_techdraw.annotations.threads import find_threads_by_tap_drill

        for r_hole in recognized:
            if r_hole.is_threaded:
                continue
            matches = find_threads_by_tap_drill(r_hole.diameter)
            if matches:
                r_hole.is_threaded = True
                r_hole.thread_spec = matches[0].designation
                r_hole.thread_source = "inferred"

    return recognized


def _detect_steps_in_aag(aag: _SolidAAG, claimed: set[int]) -> list[RecognizedStep]:
    """Detect unclaimed interior planar steps/shoulders aligned with X, Y, or Z."""
    bb = aag.bbox
    tol = 0.25
    bounds = {
        "X": (float(bb.min.X), float(bb.max.X)),
        "Y": (float(bb.min.Y), float(bb.max.Y)),
        "Z": (float(bb.min.Z), float(bb.max.Z)),
    }
    seen: set[tuple[str, float]] = set()
    steps: list[RecognizedStep] = []

    for nd in aag.nodes:
        if nd.idx in claimed or nd.geom_type != bd.GeomType.PLANE or nd.normal is None:
            continue
        n = nd.normal
        c = nd.center
        axis_name: str | None = None
        coord = 0.0
        if abs(n.X) > 0.99:
            axis_name = "X"
            coord = float(c.X)
        elif abs(n.Y) > 0.99:
            axis_name = "Y"
            coord = float(c.Y)
        elif abs(n.Z) > 0.99:
            axis_name = "Z"
            coord = float(c.Z)
        if axis_name is None:
            continue

        ax_min, ax_max = bounds[axis_name]
        if coord <= ax_min + tol or coord >= ax_max - tol:
            continue
        key = (axis_name, round(coord, 2))
        if key in seen:
            continue
        seen.add(key)
        steps.append(
            RecognizedStep(
                axis=axis_name,
                ref_coord=ax_min,
                step_coord=coord,
                value=round(coord - ax_min, 2),
                face_center_3d=_vec_tuple(c),
            )
        )
    steps.sort(key=lambda s: (s.axis, s.value))
    return steps


def _detect_bolt_circles_from_holes(holes: Sequence[RecognizedHole]) -> list[RecognizedBoltCircle]:
    """Cluster holes sharing parallel axis and identical diameter into PCD bolt circles."""
    if len(holes) < 3:
        return []
    axis_groups: dict[tuple[tuple[int, int, int], float], list[RecognizedHole]] = {}
    for h in holes:
        dx, dy, dz = h.axis_dir
        if (
            dz < -1e-4
            or (abs(dz) <= 1e-4 and dy < -1e-4)
            or (abs(dz) <= 1e-4 and abs(dy) <= 1e-4 and dx < 0)
        ):
            dx, dy, dz = -dx, -dy, -dz
        sig = ((int(round(dx)), int(round(dy)), int(round(dz))), round(h.diameter, 2))
        axis_groups.setdefault(sig, []).append(h)

    bolt_circles: list[RecognizedBoltCircle] = []
    for _, h_list in axis_groups.items():
        if len(h_list) < 3:
            continue
        avg_x = sum(h.center_3d[0] for h in h_list) / len(h_list)
        avg_y = sum(h.center_3d[1] for h in h_list) / len(h_list)
        avg_z = sum(h.center_3d[2] for h in h_list) / len(h_list)

        dx, dy, dz = h_list[0].axis_dir
        ax_d = bd.Vector(dx, dy, dz).normalized()
        avg_c = bd.Vector(avg_x, avg_y, avg_z)
        dists = [_point_to_axis_perp_dist(bd.Vector(*h.center_3d), avg_c, ax_d)[0] for h in h_list]
        avg_r = sum(dists) / len(dists)
        if avg_r > 5.0 and all(abs(d - avg_r) < 0.5 for d in dists):
            bolt_circles.append(
                RecognizedBoltCircle(
                    center_3d=(avg_x, avg_y, avg_z),
                    diameter=round(avg_r * 2.0, 2),
                    num_holes=len(h_list),
                    hole_feature=h_list[0],
                )
            )
    return bolt_circles


def _assign_quantities(features: RecognizedFeatures) -> None:
    """Group identical recognized features in each category to populate ``quantity``."""

    def _apply_qty(items: Sequence[Any], key_fn: Any) -> None:
        buckets: dict[tuple[Any, ...], list[Any]] = {}
        for item in items:
            buckets.setdefault(key_fn(item), []).append(item)
        for grp in buckets.values():
            q = len(grp)
            for item in grp:
                item.quantity = q

    _apply_qty(
        features.holes,
        lambda h: (
            h.diameter,
            str(h.depth),
            h.counterbore_dia,
            h.countersink_dia,
            h.thread_spec,
        ),
    )
    _apply_qty(
        features.pockets,
        lambda p: (
            round(p.width, 1),
            round(p.length, 1),
            str(p.depth),
            p.corner_radius,
            p.shape_kind,
        ),
    )
    _apply_qty(
        features.slots,
        lambda s: (round(s.width, 1), round(s.length, 1), str(s.depth), s.slot_kind, s.end_radius),
    )
    _apply_qty(
        features.keyways,
        lambda k: (
            round(k.width, 1),
            round(k.length, 1),
            round(k.depth, 1),
            k.keyway_kind,
            k.end_type,
        ),
    )
    _apply_qty(
        features.bosses,
        lambda b: (
            b.shape_kind,
            round(b.diameter, 1) if b.diameter is not None else None,
            round(b.width, 1) if b.width is not None else None,
            round(b.length, 1) if b.length is not None else None,
            round(b.height, 1),
            b.corner_radius,
        ),
    )
    _apply_qty(
        features.ribs,
        lambda r: (
            r.rib_kind,
            round(r.thickness, 1),
            round(r.length, 1),
            round(r.height, 1),
            r.slope_angle_deg,
        ),
    )


# ---------------------------------------------------------------------------
# Public Recognition Entry Points
# ---------------------------------------------------------------------------


def recognize_features(
    shape: bd.Solid | bd.Compound | Any,
    *,
    include_through_pockets: bool = False,
    infer_threads: bool = False,
    threaded_diameters: dict[float, str] | None = None,
    thread_tolerance: float = 0.08,
    exclude_feature_steps: bool = True,
) -> RecognizedFeatures:
    """Run unified single-pass AAG B-Rep recognition for all cylindrical & non-cylindrical features."""
    aags = _iter_solid_aags(shape)
    bundle = RecognizedFeatures()
    if not aags:
        return bundle

    explicit_threads = _detect_bd_warehouse_threads(shape)

    for aag in aags:
        claimed: set[int] = set()
        bundle.keyways.extend(_detect_keyways_in_aag(aag, claimed))
        bundle.ribs.extend(_detect_ribs_in_aag(aag, claimed))

        through_loops = _collect_internal_through_loops(aag, claimed)
        slots, rem_loops = _detect_slots_in_aag(aag, claimed, through_loops=through_loops)
        bundle.slots.extend(slots)

        bundle.pockets.extend(
            _detect_pockets_in_aag(
                aag,
                claimed,
                remaining_through_loops=rem_loops,
                include_through=include_through_pockets,
            )
        )
        bundle.bosses.extend(_detect_bosses_in_aag(aag, claimed))
        bundle.holes.extend(
            _detect_holes_in_aag(
                aag,
                claimed,
                explicit_threads=explicit_threads,
                infer_threads=infer_threads,
                threaded_diameters=threaded_diameters,
                thread_tolerance=thread_tolerance,
            )
        )
        step_claimed = claimed if exclude_feature_steps else set()
        bundle.steps.extend(_detect_steps_in_aag(aag, step_claimed))

    bundle.bolt_circles = _detect_bolt_circles_from_holes(bundle.holes)
    _assign_quantities(bundle)
    return bundle


def recognize_holes(
    shape: bd.Solid | bd.Compound | Any,
    *,
    infer_threads: bool = False,
    threaded_diameters: dict[float, str] | None = None,
    thread_tolerance: float = 0.08,
) -> list[RecognizedHole]:
    """Inspect build123d topological faces to detect hole features, counterbores, and countersinks."""
    return recognize_features(
        shape,
        infer_threads=infer_threads,
        threaded_diameters=threaded_diameters,
        thread_tolerance=thread_tolerance,
    ).holes


def recognize_bolt_circles(shape: bd.Solid | bd.Compound | Any) -> list[RecognizedBoltCircle]:
    """Detect circular hole patterns (PCD bolt circles) from CAD geometry."""
    return recognize_features(shape).bolt_circles


def recognize_pockets(
    shape: bd.Solid | bd.Compound | Any,
    *,
    include_through: bool = False,
) -> list[RecognizedPocket]:
    """Detect blind rectangular and polygonal pockets (and optional through pockets)."""
    return recognize_features(shape, include_through_pockets=include_through).pockets


def recognize_slots(shape: bd.Solid | bd.Compound | Any) -> list[RecognizedSlot]:
    """Detect obround, channel, half-open, and elongated through rectangular slots."""
    return recognize_features(shape).slots


def recognize_keyways(shape: bd.Solid | bd.Compound | Any) -> list[RecognizedKeyway]:
    """Detect external shaft keyways, hub/bore keyways, and Woodruff keyseats."""
    return recognize_features(shape).keyways


def recognize_bosses(shape: bd.Solid | bd.Compound | Any) -> list[RecognizedBoss]:
    """Detect external cylindrical, rectangular, obround, and polygonal bosses."""
    return recognize_features(shape).bosses


def recognize_ribs(shape: bd.Solid | bd.Compound | Any) -> list[RecognizedRib]:
    """Detect stiffening gusset ribs, rectangular bracing ribs, and internal webs."""
    return recognize_features(shape).ribs


def recognize_steps(
    shape: bd.Solid | bd.Compound | Any,
    *,
    exclude_features: bool = True,
) -> list[RecognizedStep]:
    """Detect interior planar steps/shoulders aligned with principal axes (X, Y, Z)."""
    return recognize_features(shape, exclude_feature_steps=exclude_features).steps
