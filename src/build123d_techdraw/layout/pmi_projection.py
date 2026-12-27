"""Project semantic STEP AP242 PMI onto 2D drawing views with collision checks.

Reuses existing annotation primitives (``FeatureControlFrame``,
``DatumFeatureSymbol``, ``LinearDimension``, ``DiameterDimension``,
``RadialDimension``, ``AngularDimension``), occupancy helpers from
``layout.occupancy``, stacking helpers from ``layout.dim_stacking``, and final
bounds validation via ``layout.linter.run_sheet_lint``.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import build123d as bd
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface

from build123d_techdraw.annotations.base import Annotation, BBox2D
from build123d_techdraw.annotations.dimensions import (
    AngularDimension,
    DiameterDimension,
    DimensionType,
    LinearDimension,
    RadialDimension,
    format_dimension_value,
)
from build123d_techdraw.annotations.gdt import (
    DATUM_DIRECTIONS,
    FORM_CHARACTERISTICS,
    DatumFeatureSymbol,
    FeatureControlFrame,
    GDTCharacteristic,
    outward_sheet_direction,
)
from build123d_techdraw.annotations.pmi_presentation import (
    GraphicPmi,
    project_presentation_bbox_2d,
)
from build123d_techdraw.context import CURRENT_SHEET, CURRENT_VIEW
from build123d_techdraw.core.step_pmi import (
    PmiDatum,
    PmiDimension,
    PmiGeometryRef,
    PmiGeomTolerance,
    PmiPlaneHint,
    PmiPresentation,
    StepPmiDocument,
)
from build123d_techdraw.core.view import VIEW_VECTORS, SheetView, ViewType
from build123d_techdraw.layout.dim_stacking import (
    MAX_STACK_TIERS,
    PlannedLinearDim,
    _shift_movable_view_label,
    dim_tier_candidate,
    extension_hits_labels,
    preferred_sides_for_view,
)
from build123d_techdraw.layout.linter import LintIssue, run_sheet_lint
from build123d_techdraw.layout.occupancy import (
    SheetOccupancy,
    bbox_is_linter_clean,
    radial_leader_directions,
)

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet

__all__ = [
    "PmiProjectionOptions",
    "PmiProjectionReport",
    "project_pmi",
]

_Point3D = tuple[float, float, float]
_ISO_VIEW_TYPES = frozenset({ViewType.ISOMETRIC, ViewType.ISOMETRIC_LEFT, ViewType.ISOMETRIC_REAR})
_DIR_VECTORS: dict[str, tuple[float, float]] = {
    "up": (0.0, -1.0),
    "down": (0.0, 1.0),
    "left": (-1.0, 0.0),
    "right": (1.0, 0.0),
}
_PLAN_PREFERRED_GDT = frozenset(
    {
        GDTCharacteristic.POSITION,
        GDTCharacteristic.CIRCULARITY,
        GDTCharacteristic.CONCENTRICITY,
    }
)


@dataclass(frozen=True)
class PmiProjectionOptions:
    """Configuration options controlling STEP AP242 PMI projection onto 2D views."""

    include_dimensions: bool = True
    include_datums: bool = True
    include_tolerances: bool = True
    include_graphic_fallback: bool = True
    run_lint: bool = True
    prefer_plane_hints: bool = True
    fcf_frame_height: float = 6.0
    datum_stem_length: float = 7.0
    leader_distances: tuple[float, ...] = (14.0, 22.0, 30.0, 38.0)


@dataclass
class PmiProjectionReport:
    """Outcome summary of projecting a ``StepPmiDocument`` onto a sheet or view."""

    projected: list[Annotation] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    lint_issues: list[LintIssue] = field(default_factory=list)

    @property
    def is_lint_clean(self) -> bool:
        """Return True when ``run_sheet_lint`` reported zero issues."""
        return not self.lint_issues

    @property
    def graphic_fallbacks(self) -> tuple[GraphicPmi, ...]:
        """Return projected graphic-only/tessellated PMI fallback annotations."""
        return tuple(a for a in self.projected if isinstance(a, GraphicPmi))


@contextmanager
def _detached_context() -> Iterator[None]:
    """Clear active builder contextvars so probe annotations never auto-register."""
    sheet_token = CURRENT_SHEET.set(None)
    view_token = CURRENT_VIEW.set(None)
    try:
        yield
    finally:
        CURRENT_SHEET.reset(sheet_token)
        CURRENT_VIEW.reset(view_token)


def _normalize(vec: _Point3D) -> _Point3D:
    length = math.sqrt(vec[0] * vec[0] + vec[1] * vec[1] + vec[2] * vec[2])
    if length < 1e-12:
        return (0.0, 0.0, 0.0)
    return (vec[0] / length, vec[1] / length, vec[2] / length)


def _dot(a: _Point3D, b: _Point3D) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _view_look_dir(view: SheetView) -> _Point3D:
    if view.proj_x is not None and view.proj_y is not None:
        cross = view.proj_x.cross(view.proj_y)
        return _normalize((float(cross.X), float(cross.Y), float(cross.Z)))
    look_from, _ = VIEW_VECTORS.get(view.view_type, VIEW_VECTORS[ViewType.FRONT])
    return _normalize(look_from)


def _candidate_views(views: Sequence[SheetView]) -> list[SheetView]:
    ortho = [v for v in views if v.view_type not in _ISO_VIEW_TYPES]
    return ortho if ortho else list(views)


def _best_view(
    vec: _Point3D,
    views: Sequence[SheetView],
    *,
    parallel: bool,
    threshold: float,
) -> SheetView | None:
    """Return the view most aligned with (``parallel=True``) or perpendicular to ``vec``."""
    u = _normalize(vec)
    best: SheetView | None = None
    best_dot = threshold
    for view in views:
        d = abs(_dot(_view_look_dir(view), u))
        if (d > best_dot) if parallel else (d < best_dot):
            best_dot = d
            best = view
    return best


def _pick_view_by_plane(
    plane: PmiPlaneHint | None,
    views: Sequence[SheetView],
) -> SheetView | None:
    return None if plane is None else _best_view(plane.normal, views, parallel=True, threshold=0.9)


def _pick_edge_on_view(vec: _Point3D, views: Sequence[SheetView]) -> SheetView | None:
    return _best_view(vec, views, parallel=False, threshold=0.2)


def _pick_face_on_view(vec: _Point3D, views: Sequence[SheetView]) -> SheetView | None:
    return _best_view(vec, views, parallel=True, threshold=0.85)


def _edge_on_views_for_datum(
    datum: PmiDatum,
    views: Sequence[SheetView],
    options: PmiProjectionOptions,
) -> list[SheetView]:
    """Order candidate views so plane hints and edge-on views come first."""
    ordered: list[SheetView] = []
    if options.prefer_plane_hints:
        plane_view = _pick_view_by_plane(datum.plane, views)
        if plane_view is not None:
            ordered.append(plane_view)
    for ref in datum.refs:
        vec = ref.normal or ref.axis
        if vec is None:
            continue
        u = _normalize(vec)
        edge_on = sorted(
            (v for v in views if abs(_dot(_view_look_dir(v), u)) < 0.2),
            key=lambda v: abs(_dot(_view_look_dir(v), u)),
        )
        for v in edge_on:
            if v not in ordered:
                ordered.append(v)
    for v in views:
        if v not in ordered:
            ordered.append(v)
    return ordered


def _datum_target_candidates(
    base_xy: tuple[float, float],
    entity: object,
    view: SheetView,
    direction: str,
) -> list[tuple[float, float]]:
    """Return center point first, then shifts along a planar face's projected edge."""
    if not isinstance(entity, bd.Face):
        return [base_xy]
    bb = entity.bounding_box()
    xs: list[float] = []
    ys: list[float] = []
    for cx in (bb.min.X, bb.max.X):
        for cy in (bb.min.Y, bb.max.Y):
            for cz in (bb.min.Z, bb.max.Z):
                sx, sy = view.to_sheet_3d(cx, cy, cz)
                xs.append(sx)
                ys.append(sy)
    pad = 6.0
    if direction in ("up", "down"):
        lo, hi = min(xs) + pad, max(xs) - pad
        if hi <= lo:
            return [base_xy]
        cands = [base_xy]
        for x in (lo + 0.2 * (hi - lo), hi - 0.2 * (hi - lo), lo, hi):
            cands.append((x, base_xy[1]))
        return cands
    lo, hi = min(ys) + pad, max(ys) - pad
    if hi <= lo:
        return [base_xy]
    cands = [base_xy]
    for y in (lo + 0.2 * (hi - lo), hi - 0.2 * (hi - lo), lo, hi):
        cands.append((base_xy[0], y))
    return cands


def _select_view_for_gdt(
    gt: PmiGeomTolerance,
    characteristic: GDTCharacteristic,
    views: Sequence[SheetView],
    options: PmiProjectionOptions,
) -> SheetView | None:
    if not views:
        return None
    if options.prefer_plane_hints:
        plane_view = _pick_view_by_plane(gt.plane, views)
        if plane_view is not None:
            return plane_view
    for ref in gt.refs:
        if ref.normal is not None:
            v = _pick_edge_on_view(ref.normal, views)
            if v is not None:
                return v
        if ref.axis is not None:
            if characteristic in _PLAN_PREFERRED_GDT:
                v = _pick_face_on_view(ref.axis, views) or _pick_edge_on_view(ref.axis, views)
            else:
                v = _pick_edge_on_view(ref.axis, views) or _pick_face_on_view(ref.axis, views)
            if v is not None:
                return v
    return views[0]


def _anchor_point_3d(
    hint_point: _Point3D | None,
    refs: Sequence[PmiGeometryRef],
) -> _Point3D | None:
    if hint_point is not None:
        return hint_point
    if refs:
        return refs[0].center
    return None


def _place_datum(
    datum: PmiDatum,
    views: Sequence[SheetView],
    occupancy: SheetOccupancy | None,
    options: PmiProjectionOptions,
    seen_keys: set[tuple[str, float, float, float]],
    report: PmiProjectionReport,
) -> None:
    if datum.is_datum_target:
        report.skipped.append(f"Datum target '{datum.label or '?'}' deferred to TD-29.")
        return
    if not datum.label:
        report.skipped.append("Skipped datum feature with empty label.")
        return
    pt3 = _anchor_point_3d(datum.point, datum.refs)
    if pt3 is None:
        report.skipped.append(f"Skipped datum '{datum.label}' with no geometry or point anchor.")
        return
    dedupe_key = (datum.label, round(pt3[0], 1), round(pt3[1], 1), round(pt3[2], 1))
    if dedupe_key in seen_keys:
        return
    seen_keys.add(dedupe_key)

    candidate_views = _edge_on_views_for_datum(datum, views, options)
    if not candidate_views:
        report.skipped.append(f"No view available for datum '{datum.label}'.")
        return

    entity = datum.refs[0].shape if datum.refs else None
    is_planar = bool(datum.refs and datum.refs[0].normal is not None)
    stems = (
        options.datum_stem_length,
        options.datum_stem_length + 6.0,
        options.datum_stem_length + 12.0,
    )

    chosen_view = candidate_views[0]
    chosen_target = chosen_view.to_sheet_3d(*pt3)
    out_dx0, out_dy0 = outward_sheet_direction(entity, chosen_target, chosen_view)
    chosen_dir = max(
        DATUM_DIRECTIONS,
        key=lambda name: _DIR_VECTORS[name][0] * out_dx0 + _DIR_VECTORS[name][1] * out_dy0,
    )
    chosen_stem = stems[0]

    if occupancy is not None:
        found = False
        for view in candidate_views:
            base_xy = view.to_sheet_3d(*pt3)
            out_dx, out_dy = outward_sheet_direction(entity, base_xy, view)
            ordered_dirs = sorted(
                DATUM_DIRECTIONS,
                key=lambda name: _DIR_VECTORS[name][0] * out_dx + _DIR_VECTORS[name][1] * out_dy,
                reverse=True,
            )
            # ISO 5459: never flip a planar-face datum inward into the material.
            allowed_dirs = (ordered_dirs[0],) if is_planar else tuple(ordered_dirs)
            for check_own in (True, False):
                for direction in allowed_dirs:
                    targets = _datum_target_candidates(base_xy, entity, view, direction)
                    for target_cand in targets:
                        for stem in stems:
                            probe = DatumFeatureSymbol(
                                label=datum.label,
                                target=target_cand,
                                stem_length=stem,
                                direction=direction,
                            )
                            bb = probe.bounding_box_2d()
                            if not occupancy.collides(
                                bb, ignore_view=view, check_own_view_geom=check_own
                            ) and bbox_is_linter_clean(bb, occupancy):
                                chosen_view = view
                                chosen_target = target_cand
                                chosen_dir = direction
                                chosen_stem = stem
                                found = True
                                break
                        if found:
                            break
                    if found:
                        break
                if found:
                    break
            if found:
                break

    sym = DatumFeatureSymbol(
        label=datum.label,
        target=chosen_target,
        stem_length=chosen_stem,
        direction=chosen_dir,
        view=chosen_view,
    )
    if occupancy is not None:
        sym_bb = sym.bounding_box_2d()
        occupancy.register(sym)
        if chosen_dir == "down" and id(chosen_view) in occupancy.movable_label_views:
            _shift_movable_view_label(chosen_view, sym_bb)
    report.projected.append(sym)


def _segment_intersects_box(
    p0: tuple[float, float],
    p1: tuple[float, float],
    box: BBox2D,
    pad: float = 1.0,
) -> bool:
    """Liang-Barsky test: return True if segment ``p0``->``p1`` intersects padded ``box``."""
    x0, y0 = p0
    dx, dy = p1[0] - x0, p1[1] - y0
    xmin, ymin, xmax, ymax = box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, x0 - xmin),
        (dx, xmax - x0),
        (-dy, y0 - ymin),
        (dy, ymax - y0),
    ):
        if abs(p) < 1e-12:
            if q < 0.0:
                return False
        else:
            t = q / p
            if p < 0.0:
                if t > t1:
                    return False
                t0 = max(t0, t)
            else:
                if t < t0:
                    return False
                t1 = min(t1, t)
    return t0 <= t1


def _segments_cross(
    a0: tuple[float, float],
    a1: tuple[float, float],
    b0: tuple[float, float],
    b1: tuple[float, float],
) -> bool:
    """Return True if two 2D line segments intersect or share an endpoint closely."""

    def _ccw(p: tuple[float, float], q: tuple[float, float], r: tuple[float, float]) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    c1, c2 = _ccw(a0, a1, b0), _ccw(a0, a1, b1)
    c3, c4 = _ccw(b0, b1, a0), _ccw(b0, b1, a1)
    return (c1 * c2 <= 0.0) and (c3 * c4 <= 0.0)


def _linear_dim_text_box(dim: LinearDimension) -> BBox2D:
    """Approximate 2D paper bbox around a ``LinearDimension``'s text value (not its full line)."""
    bb = dim.bounding_box_2d()
    mx, my = 0.5 * (bb[0] + bb[2]), 0.5 * (bb[1] + bb[3])
    txt = f"{dim.prefix}{dim.text or ''}{dim.suffix}"
    if dim.tolerance:
        txt += f" {dim.tolerance}"
    half_len = max(6.0, 0.5 * len(txt) * dim.font_size * 0.65 + 2.0)
    if dim.dim_type == DimensionType.VERTICAL:
        return (bb[0] - 1.0, my - half_len, bb[2] + 1.0, my + half_len)
    return (mx - half_len, bb[1] - 1.0, mx + half_len, bb[3] + 1.0)


def _circle_radius_model(entity: object) -> float | None:
    """Return the 3D radius (model units) of a cylindrical face or circular edge, if applicable."""
    if isinstance(entity, bd.Face) and entity.geom_type == bd.GeomType.CYLINDER:
        return float(BRepAdaptor_Surface(entity.wrapped).Cylinder().Radius())
    if isinstance(entity, bd.Edge) and entity.geom_type == bd.GeomType.CIRCLE:
        return float(BRepAdaptor_Curve(entity.wrapped).Circle().Radius())
    return None


def _fcf_attach_point(
    target_xy: tuple[float, float],
    pos: tuple[float, float],
    frame_w: float,
    frame_h: float,
) -> tuple[float, float]:
    """Return the frame leader attachment point matching ``FeatureControlFrame.to_svg``."""
    x, y = pos
    tx = target_xy[0]
    att_x = x if tx < x else (x + frame_w if tx > x + frame_w else x + frame_w / 2.0)
    return (att_x, y + frame_h / 2.0)


def _fcf_position_for_direction(
    target_xy: tuple[float, float],
    dir_x: float,
    dir_y: float,
    dist: float,
    frame_w: float,
    frame_h: float,
) -> tuple[float, float]:
    """Place frame corner so its edge closest to ``target_xy`` sits at ``dist`` along dir."""
    cx = target_xy[0] + dir_x * dist
    cy = target_xy[1] + dir_y * dist
    pos_x = cx if dir_x >= 0.0 else cx - frame_w
    pos_y = cy - frame_h / 2.0
    return (pos_x, pos_y)


def _place_geom_tolerance(
    gt: PmiGeomTolerance,
    views: Sequence[SheetView],
    occupancy: SheetOccupancy | None,
    options: PmiProjectionOptions,
    used_targets: list[tuple[float, float]],
    placed_leaders: list[tuple[tuple[float, float], tuple[float, float]]],
    report: PmiProjectionReport,
) -> None:
    if gt.characteristic is None:
        report.skipped.append(f"Unsupported geometric tolerance '{gt.xcaf_type}'.")
        return
    if gt.characteristic in FORM_CHARACTERISTICS and gt.datum_refs:
        report.skipped.append(
            f"Skipped invalid ISO 1101 form tolerance '{gt.characteristic.name}' referencing datums."
        )
        return

    pt3 = _anchor_point_3d(gt.point, gt.refs)
    if pt3 is None:
        report.skipped.append(
            f"Skipped '{gt.characteristic.name}' tolerance with no geometry or point anchor."
        )
        return

    view = _select_view_for_gdt(gt, gt.characteristic, views, options)
    if view is None:
        report.skipped.append(f"No view available for '{gt.characteristic.name}' tolerance.")
        return

    if len(gt.datum_refs) > 3:
        report.warnings.append(
            f"'{gt.characteristic.name}' references {len(gt.datum_refs)} datums; truncated to 3."
        )
    datum_labels = [d.label for d in gt.datum_refs[:3]]
    tol_text = gt.formatted_tolerance()
    base_xy = view.to_sheet_3d(*pt3)

    # Probe actual frame width using the single source of truth on FeatureControlFrame.
    probe = FeatureControlFrame(
        characteristic=gt.characteristic,
        tolerance_value=tol_text,
        datum_refs=datum_labels or None,
        position=base_xy,
        frame_height=options.fcf_frame_height,
    )
    frame_w = probe.frame_layout().total_w
    frame_h = probe.frame_height

    ref = gt.refs[0] if gt.refs else None
    entity = ref.shape if ref is not None else None
    circ_r_sheet: float | None = None
    if (
        ref is not None
        and ref.axis is not None
        and abs(_dot(_view_look_dir(view), _normalize(ref.axis))) > 0.85
    ):
        r_model = _circle_radius_model(entity)
        if r_model is not None and r_model > 1e-6:
            circ_r_sheet = r_model * view.scale

    if ref is not None and ref.normal is not None and isinstance(entity, bd.Face):
        out_dx, out_dy = outward_sheet_direction(entity, base_xy, view)
        out_dir = max(
            DATUM_DIRECTIONS,
            key=lambda name: _DIR_VECTORS[name][0] * out_dx + _DIR_VECTORS[name][1] * out_dy,
        )
        raw_targets = _datum_target_candidates(base_xy, entity, view, out_dir)
        # Prefer points clear of already-used FCF targets on the same face.
        target_candidates = sorted(
            raw_targets,
            key=lambda pt: (
                any(math.hypot(pt[0] - u[0], pt[1] - u[1]) < 6.0 for u in used_targets),
                pt == base_xy and bool(used_targets),
            ),
        )
    else:
        target_candidates = [base_xy]

    # Collect leader-obstacle boxes: non-linear annotations + linear dim text zones.
    leader_blockers: list[BBox2D] = []
    if occupancy is not None:
        leader_blockers.extend(occupancy.label_bboxes)
        for ann in occupancy.sheet.annotations:
            if isinstance(ann, LinearDimension):
                leader_blockers.append(_linear_dim_text_box(ann))
            elif isinstance(ann, (DiameterDimension, RadialDimension)):
                # Only block the text shelf / outer half of circular dims so an FCF
                # targeting the same circle can still attach cleanly to its rim.
                if math.hypot(ann.center[0] - base_xy[0], ann.center[1] - base_xy[1]) > 2.0:
                    circ_bb = ann.bounding_box_2d()
                    if circ_bb is not None:
                        leader_blockers.append(circ_bb)
            else:
                other_bb = ann.bounding_box_2d()
                if other_bb is not None:
                    leader_blockers.append(other_bb)

    base_dirs = radial_leader_directions(base_xy, view)
    chosen_target = target_candidates[0]
    best_pos = _fcf_position_for_direction(
        chosen_target,
        base_dirs[0][0],
        base_dirs[0][1],
        options.leader_distances[0],
        frame_w,
        frame_h,
    )
    if circ_r_sheet is not None:
        d_len = math.hypot(base_dirs[0][0], base_dirs[0][1]) or 1.0
        chosen_target = (
            base_xy[0] + circ_r_sheet * (base_dirs[0][0] / d_len),
            base_xy[1] + circ_r_sheet * (base_dirs[0][1] / d_len),
        )

    if occupancy is not None:
        found = False
        for check_own in (True, False):
            for check_leader_clean in (True, False):
                for dist in options.leader_distances:
                    for cand_base in target_candidates:
                        dirs = radial_leader_directions(cand_base, view)
                        for dx_u, dy_u in dirs:
                            if circ_r_sheet is not None:
                                u_len = math.hypot(dx_u, dy_u) or 1.0
                                cand_target = (
                                    cand_base[0] + circ_r_sheet * (dx_u / u_len),
                                    cand_base[1] + circ_r_sheet * (dy_u / u_len),
                                )
                            else:
                                cand_target = cand_base
                            cand_pos = _fcf_position_for_direction(
                                cand_target, dx_u, dy_u, dist, frame_w, frame_h
                            )
                            cand_bb: BBox2D = (
                                cand_pos[0],
                                cand_pos[1],
                                cand_pos[0] + frame_w,
                                cand_pos[1] + frame_h,
                            )
                            if occupancy.collides(
                                cand_bb, ignore_view=view, check_own_view_geom=check_own
                            ) or not bbox_is_linter_clean(cand_bb, occupancy):
                                continue
                            if check_leader_clean:
                                att_pt = _fcf_attach_point(cand_target, cand_pos, frame_w, frame_h)
                                if any(
                                    _segment_intersects_box(cand_target, att_pt, blk, pad=1.0)
                                    for blk in leader_blockers
                                ):
                                    continue
                                if any(
                                    _segments_cross(cand_target, att_pt, l0, l1)
                                    for l0, l1 in placed_leaders
                                ):
                                    continue
                            chosen_target = cand_target
                            best_pos = cand_pos
                            found = True
                            break
                        if found:
                            break
                    if found:
                        break
                if found:
                    break
            if found:
                break

    fcf = FeatureControlFrame(
        characteristic=gt.characteristic,
        tolerance_value=tol_text,
        datum_refs=datum_labels or None,
        position=best_pos,
        leader_target=chosen_target,
        frame_height=options.fcf_frame_height,
        view=view,
    )
    used_targets.append(chosen_target)
    placed_leaders.append(
        (chosen_target, _fcf_attach_point(chosen_target, best_pos, frame_w, frame_h))
    )
    if occupancy is not None:
        occupancy.register(fcf)
    report.projected.append(fcf)


def _linear_endpoints_3d(dim: PmiDimension) -> tuple[_Point3D, _Point3D] | None:
    if dim.point is not None and dim.point2 is not None:
        return dim.point, dim.point2
    if len(dim.refs) >= 2:
        p1, p2 = dim.refs[0].center, dim.refs[1].center
        # For two parallel planar faces, project onto the common normal so
        # laterally offset face centres still span the true perpendicular gap.
        n1 = dim.refs[0].normal
        if n1 is not None:
            un = _normalize(n1)
            dist = _dot((p2[0] - p1[0], p2[1] - p1[1], p2[2] - p1[2]), un)
            if abs(dist) > 1e-6:
                return p1, (p1[0] + un[0] * dist, p1[1] + un[1] * dist, p1[2] + un[2] * dist)
        return p1, p2
    return None


def _place_linear_dimension(
    dim: PmiDimension,
    views: Sequence[SheetView],
    all_views: Sequence[SheetView],
    occupancy: SheetOccupancy | None,
    options: PmiProjectionOptions,
    report: PmiProjectionReport,
) -> None:
    endpoints = _linear_endpoints_3d(dim)
    if endpoints is None:
        report.skipped.append(f"Skipped '{dim.xcaf_type}' with fewer than 2 anchor points/refs.")
        return
    p1_3d, p2_3d = endpoints
    span_vec = _normalize((p2_3d[0] - p1_3d[0], p2_3d[1] - p1_3d[1], p2_3d[2] - p1_3d[2]))

    candidate_views = list(views)
    if options.prefer_plane_hints:
        plane_view = _pick_view_by_plane(dim.plane, views)
        if plane_view is not None:
            candidate_views = [plane_view, *[v for v in views if v is not plane_view]]

    selected: tuple[SheetView, str, float, float] | None = None
    for view in candidate_views:
        if abs(_dot(_view_look_dir(view), span_vec)) > 0.2:
            continue
        x1, y1 = view.to_sheet_3d(*p1_3d)
        x2, y2 = view.to_sheet_3d(*p2_3d)
        adx, ady = abs(x2 - x1), abs(y2 - y1)
        if ady < 0.1 and adx > 1e-3:
            selected = (view, "horizontal", x1, x2)
            break
        if adx < 0.1 and ady > 1e-3:
            selected = (view, "vertical", y1, y2)
            break

    if selected is None:
        report.skipped.append(f"No axis-aligned view found for linear PMI ({dim.value:g}).")
        return

    view, orientation, c1, c2 = selected
    prefix = "□" if "□" in dim.modifiers else ""
    planned = PlannedLinearDim(
        view=view,
        orientation=orientation,
        p1_sheet=c1,
        p2_sheet=c2,
        span_mm=abs(c2 - c1),
        prefix=prefix,
        tolerance=dim.tolerance,
    )
    sides = preferred_sides_for_view(view, all_views)[orientation]
    chosen_start, chosen_end, chosen_offset, _ = dim_tier_candidate(
        view, planned, orientation, sides[0], 0
    )

    dim_type = DimensionType.HORIZONTAL if orientation == "horizontal" else DimensionType.VERTICAL
    if occupancy is not None:
        found = False
        for strict in (True, False):
            for side in sides:
                for tier in range(MAX_STACK_TIERS):
                    s, e, off, bb = dim_tier_candidate(view, planned, orientation, side, tier)
                    if dim.basic or dim.reference:
                        bb = LinearDimension(
                            start=s,
                            end=e,
                            offset=off,
                            dim_type=dim_type,
                            prefix=prefix,
                            tolerance=dim.tolerance,
                            nominal=dim.value,
                            basic=dim.basic,
                            reference=dim.reference,
                        ).bounding_box_2d()
                    if occupancy.collides(bb, ignore_view=view):
                        continue
                    if strict and extension_hits_labels(
                        planned,
                        side,
                        tier,
                        orientation=orientation,
                        view=view,
                        label_bboxes=occupancy.label_bboxes,
                    ):
                        continue
                    if not bbox_is_linter_clean(bb, occupancy):
                        continue
                    chosen_start, chosen_end, chosen_offset = s, e, off
                    found = True
                    break
                if found:
                    break
            if found:
                break

    lin = LinearDimension(
        start=chosen_start,
        end=chosen_end,
        offset=chosen_offset,
        dim_type=dim_type,
        prefix=prefix,
        tolerance=dim.tolerance,
        nominal=dim.value,
        view=view,
        basic=dim.basic,
        reference=dim.reference,
    )
    if occupancy is not None:
        lin_bb = lin.bounding_box_2d()
        occupancy.register(lin)
        if (
            orientation == "horizontal"
            and chosen_offset > 0.0
            and id(view) in occupancy.movable_label_views
        ):
            _shift_movable_view_label(view, lin_bb)
    report.projected.append(lin)


def _place_circular_dimension(
    dim: PmiDimension,
    views: Sequence[SheetView],
    occupancy: SheetOccupancy | None,
    options: PmiProjectionOptions,
    report: PmiProjectionReport,
) -> None:
    is_diam = dim.kind in ("diameter", "spherical_diameter")
    pt3 = _anchor_point_3d(dim.point, dim.refs)
    if pt3 is None:
        report.skipped.append(f"Skipped {dim.kind} PMI ({dim.value:g}) with no anchor.")
        return
    axis = next((r.axis for r in dim.refs if r.axis is not None), None)

    view: SheetView | None = None
    if options.prefer_plane_hints:
        view = _pick_view_by_plane(dim.plane, views)
    if view is None and axis is not None:
        view = _pick_face_on_view(axis, views)
    if view is None:
        view = views[0] if views else None
    if view is None:
        report.skipped.append(f"No view available for {dim.kind} PMI ({dim.value:g}).")
        return

    center_xy = view.to_sheet_3d(*pt3)
    paper_len = dim.value * view.scale
    if is_diam:
        prefix = "S⌀" if dim.kind == "spherical_diameter" else "⌀"
    else:
        prefix = "SR" if dim.kind == "spherical_radius" else "R"
    explicit_text = f"{prefix}{format_dimension_value(dim.value, precision=4)}"
    angles = (45.0, 135.0, 315.0, 225.0, 30.0, 150.0, 330.0, 210.0)
    chosen_angle = angles[0]

    if occupancy is not None:
        for check_own in (True, False):
            found = False
            for ang in angles:
                probe: Annotation = (
                    DiameterDimension(
                        center=center_xy,
                        diameter=paper_len,
                        angle_deg=ang,
                        text=explicit_text,
                        tolerance=dim.tolerance,
                        basic=dim.basic,
                        reference=dim.reference,
                    )
                    if is_diam
                    else RadialDimension(
                        center=center_xy,
                        radius=paper_len,
                        angle_deg=ang,
                        text=explicit_text,
                        tolerance=dim.tolerance,
                        basic=dim.basic,
                        reference=dim.reference,
                    )
                )
                bb = probe.bounding_box_2d()
                if (
                    bb is not None
                    and not occupancy.collides(bb, ignore_view=view, check_own_view_geom=check_own)
                    and bbox_is_linter_clean(bb, occupancy)
                ):
                    chosen_angle = ang
                    found = True
                    break
            if found:
                break

    ann: Annotation
    if is_diam:
        ann = DiameterDimension(
            center=center_xy,
            diameter=paper_len,
            angle_deg=chosen_angle,
            text=explicit_text,
            tolerance=dim.tolerance,
            view=view,
            basic=dim.basic,
            reference=dim.reference,
        )
    else:
        ann = RadialDimension(
            center=center_xy,
            radius=paper_len,
            angle_deg=chosen_angle,
            text=explicit_text,
            tolerance=dim.tolerance,
            view=view,
            basic=dim.basic,
            reference=dim.reference,
        )
    if occupancy is not None:
        occupancy.register(ann)
    report.projected.append(ann)


def _place_angular_dimension(
    dim: PmiDimension,
    views: Sequence[SheetView],
    occupancy: SheetOccupancy | None,
    options: PmiProjectionOptions,
    report: PmiProjectionReport,
) -> None:
    if len(dim.refs) < 2:
        report.skipped.append(f"Skipped angular PMI ({dim.value:g}°) with fewer than 2 refs.")
        return
    f1, f2 = dim.refs[0].shape, dim.refs[1].shape
    v1 = dim.refs[0].normal or dim.refs[0].axis
    v2 = dim.refs[1].normal or dim.refs[1].axis
    if v1 is None or v2 is None:
        report.skipped.append(f"Skipped angular PMI ({dim.value:g}°) without planar/axial refs.")
        return

    chosen_view: SheetView | None = None
    if options.prefer_plane_hints:
        plane_v = _pick_view_by_plane(dim.plane, views)
        if (
            plane_v is not None
            and abs(_dot(_view_look_dir(plane_v), _normalize(v1))) < 0.2
            and abs(_dot(_view_look_dir(plane_v), _normalize(v2))) < 0.2
        ):
            chosen_view = plane_v
    if chosen_view is None:
        for view in views:
            look = _view_look_dir(view)
            if abs(_dot(look, _normalize(v1))) < 0.2 and abs(_dot(look, _normalize(v2))) < 0.2:
                chosen_view = view
                break
    if chosen_view is None:
        report.skipped.append(f"No edge-on view found for angular PMI ({dim.value:g}°).")
        return
    if not isinstance(f1, (bd.Face, bd.Edge)) or not isinstance(f2, (bd.Face, bd.Edge)):
        report.skipped.append(f"Skipped angular PMI ({dim.value:g}°) with unsupported ref shapes.")
        return

    ang = AngularDimension(
        target1=f1,
        target2=f2,
        nominal=dim.value,
        tolerance=dim.tolerance,
        view=chosen_view,
        basic=dim.basic,
        reference=dim.reference,
    )
    if occupancy is not None:
        occupancy.register(ang)
    report.projected.append(ang)


def _select_view_for_presentation(
    pres: PmiPresentation,
    views: Sequence[SheetView],
    options: PmiProjectionOptions,
) -> SheetView | None:
    if not views:
        return None
    if options.prefer_plane_hints and pres.plane is not None:
        plane_view = _pick_view_by_plane(pres.plane, views)
        if plane_view is not None:
            bb = project_presentation_bbox_2d(pres.polylines_3d, pres.triangles_3d, plane_view)
            if bb is not None and (bb[2] - bb[0] > 1e-4 or bb[3] - bb[1] > 1e-4):
                return plane_view

    best_view: SheetView | None = None
    best_score: tuple[float, float] = (-1.0, -1.0)
    for view in views:
        bb = project_presentation_bbox_2d(pres.polylines_3d, pres.triangles_3d, view)
        if bb is None:
            continue
        dx = bb[2] - bb[0]
        dy = bb[3] - bb[1]
        if dx < 1e-4 and dy < 1e-4:
            continue
        score = (dx * dy, math.hypot(dx, dy))
        if score[0] > best_score[0] + 1e-6 or (
            abs(score[0] - best_score[0]) <= 1e-6 and score[1] > best_score[1] + 1e-6
        ):
            best_score = score
            best_view = view
    return best_view


def _place_graphic_presentation(
    pres: PmiPresentation,
    views: Sequence[SheetView],
    occupancy: SheetOccupancy | None,
    options: PmiProjectionOptions,
    report: PmiProjectionReport,
    *,
    fallback_reason: str | None = None,
) -> bool:
    if pres.is_empty:
        return False
    chosen_view = _select_view_for_presentation(pres, views, options)
    if chosen_view is None:
        label = pres.name or pres.source_kind
        report.skipped.append(
            f"Graphic PMI presentation '{label}' collapsed to a degenerate point in all views."
        )
        return False

    ann = GraphicPmi(
        pres.polylines_3d,
        pres.triangles_3d,
        view=chosen_view,
        name=pres.name,
    )
    if occupancy is not None:
        occupancy.register(ann)
    report.projected.append(ann)
    if fallback_reason is not None:
        label = pres.name or pres.source_kind
        report.warnings.append(f"Projected graphic PMI fallback '{label}' ({fallback_reason}).")
    return True


def project_pmi(
    target: DrawingSheet | SheetView,
    pmi: StepPmiDocument,
    *,
    options: PmiProjectionOptions | None = None,
) -> PmiProjectionReport:
    """Project semantic PMI from ``pmi`` onto a ``DrawingSheet`` or ``SheetView``.

    Reuses existing annotation classes, occupancy collision avoidance, and runs
    ``run_sheet_lint(sheet)`` when ``options.run_lint`` is True and a sheet is attached.
    """
    opts = options or PmiProjectionOptions()
    report = PmiProjectionReport(skipped=list(pmi.skipped), warnings=list(pmi.warnings))

    if isinstance(target, SheetView):
        sheet: DrawingSheet | None = target.sheet
        all_views: list[SheetView] = list(sheet.views) if sheet is not None else [target]
        cand_views = [target]
    else:
        sheet = target
        all_views = list(target.views)
        cand_views = _candidate_views(all_views)

    if not cand_views:
        report.warnings.append("No views available on target sheet for PMI projection.")
        return report

    for view in cand_views:
        if abs(view.rotation_angle_deg) > 1e-6:
            report.warnings.append(
                f"View '{view.view_type.value}' is rotated ({view.rotation_angle_deg:.1f}°); "
                "3D PMI point projection ignores view rotation."
            )

    occupancy: SheetOccupancy | None = SheetOccupancy(sheet) if sheet is not None else None
    if sheet is None and opts.run_lint:
        report.warnings.append("Detached SheetView has no parent DrawingSheet; lint check skipped.")

    def _maybe_fallback(
        pres: PmiPresentation | None,
        before_proj: int,
        before_skip: int,
    ) -> None:
        if (
            not opts.include_graphic_fallback
            or pres is None
            or pres.is_empty
            or len(report.projected) > before_proj
            or len(report.skipped) <= before_skip
        ):
            return
        reason = report.skipped[before_skip]
        if _place_graphic_presentation(
            pres,
            cand_views,
            occupancy,
            opts,
            report,
            fallback_reason=reason,
        ):
            report.skipped.pop(before_skip)

    with _detached_context():
        if opts.include_datums:
            seen_datums: set[tuple[str, float, float, float]] = set()
            for datum in pmi.datums:
                before_proj = len(report.projected)
                before_skip = len(report.skipped)
                _place_datum(datum, cand_views, occupancy, opts, seen_datums, report)
                _maybe_fallback(datum.presentation, before_proj, before_skip)

        if opts.include_dimensions:
            for dim in pmi.dimensions:
                before_proj = len(report.projected)
                before_skip = len(report.skipped)
                if dim.skip_reason is not None:
                    report.skipped.append(dim.skip_reason)
                elif dim.basic and dim.reference:
                    report.skipped.append(
                        f"Conflicting basic and reference flags on {dim.kind} PMI ({dim.value:g})."
                    )
                else:
                    if (dim.basic or dim.reference) and dim.tolerance is not None:
                        tag = "basic (TED)" if dim.basic else "reference (auxiliary)"
                        report.warnings.append(
                            f"ISO 129-1 {tag} {dim.kind} PMI ({dim.value:g}) carries an individual "
                            f"tolerance '{dim.tolerance}'; projecting as written."
                        )
                    if dim.kind in ("linear", "thickness"):
                        _place_linear_dimension(dim, cand_views, all_views, occupancy, opts, report)
                    elif dim.kind in (
                        "diameter",
                        "spherical_diameter",
                        "radius",
                        "spherical_radius",
                    ):
                        _place_circular_dimension(dim, cand_views, occupancy, opts, report)
                    elif dim.kind == "angular":
                        _place_angular_dimension(dim, cand_views, occupancy, opts, report)
                    else:
                        report.skipped.append(f"Unsupported dimension '{dim.xcaf_type}'.")
                _maybe_fallback(dim.presentation, before_proj, before_skip)

        if opts.include_tolerances:
            used_fcf_targets: list[tuple[float, float]] = []
            placed_fcf_leaders: list[tuple[tuple[float, float], tuple[float, float]]] = []
            for gt in pmi.geometric_tolerances:
                before_proj = len(report.projected)
                before_skip = len(report.skipped)
                _place_geom_tolerance(
                    gt,
                    cand_views,
                    occupancy,
                    opts,
                    used_fcf_targets,
                    placed_fcf_leaders,
                    report,
                )
                _maybe_fallback(gt.presentation, before_proj, before_skip)

        if opts.include_graphic_fallback:
            for pres in pmi.presentations:
                _place_graphic_presentation(pres, cand_views, occupancy, opts, report)

    if sheet is not None and opts.run_lint:
        report.lint_issues = run_sheet_lint(sheet)

    return report
