"""Pure, non-mutating dimension planner for orthographic drawing views.

Assigns recognized 3D features and overall envelope spans to canonical orthographic
views without mutating a ``DrawingSheet`` or instantiating annotations. The
resulting ``DimensionPlan`` can be inspected and scored across candidate view
subsets (e.g. for automated view selection and pruning) before materialization
by ``layout.auto_dimension``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypeVar, runtime_checkable

import build123d as bd

from build123d_techdraw.annotations.dimensions import format_dimension_value
from build123d_techdraw.core.view import VIEW_VECTORS, ViewType
from build123d_techdraw.recognizers.features import (
    RecognizedBoltCircle,
    RecognizedBoss,
    RecognizedFeatures,
    RecognizedHole,
    RecognizedKeyway,
    RecognizedPocket,
    RecognizedRib,
    RecognizedSlot,
    RecognizedStep,
    recognize_features,
)

__all__ = [
    "ORTHOGRAPHIC_VIEW_TYPES",
    "DimensionPlan",
    "DimensionPlanScore",
    "PlannableView",
    "PlannedBoltCircleSpec",
    "PlannedCenterlineSpec",
    "PlannedHoleCalloutSpec",
    "PlannedHoleCandidate",
    "PlannedLeaderSpec",
    "PlannedLinearSpec",
    "pick_feature_views",
    "pick_view",
    "plan_dimensions",
    "plan_span_on_view",
]

ORTHOGRAPHIC_VIEW_TYPES: frozenset[ViewType] = frozenset(
    {
        ViewType.FRONT,
        ViewType.TOP,
        ViewType.RIGHT,
        ViewType.LEFT,
        ViewType.REAR,
        ViewType.BOTTOM,
    }
)

_AXIS_LITERALS: dict[str, Literal["X", "Y", "Z"]] = {"X": "X", "Y": "Y", "Z": "Z"}
_AXIS_VIEW_PREFS: dict[Literal["X", "Y", "Z"], tuple[ViewType, ...]] = {
    "X": (ViewType.FRONT, ViewType.TOP, ViewType.BOTTOM, ViewType.REAR),
    "Z": (ViewType.FRONT, ViewType.RIGHT, ViewType.LEFT, ViewType.REAR),
    "Y": (ViewType.TOP, ViewType.RIGHT, ViewType.LEFT, ViewType.BOTTOM),
}

_Point3D = tuple[float, float, float]
_Orientation = Literal["horizontal", "vertical"]
_SpanProj = tuple[_Orientation, float, float]
_V = TypeVar("_V", bound="PlannableView")


@runtime_checkable
class PlannableView(Protocol):
    """Minimal read-only projection interface required to plan dimensions for a view.

    Both ``SheetView`` and lightweight candidate view stubs (without HLR or a
    ``DrawingSheet``) satisfy this protocol.
    """

    @property
    def view_type(self) -> ViewType: ...

    @property
    def scale(self) -> float: ...

    @property
    def show_hidden(self) -> bool: ...

    @property
    def min_x(self) -> float: ...

    @property
    def max_x(self) -> float: ...

    @property
    def min_y(self) -> float: ...

    @property
    def max_y(self) -> float: ...

    def to_sheet_3d(self, x: float, y: float, z: float) -> tuple[float, float]: ...


@dataclass(frozen=True)
class PlannedLinearSpec:
    """Pure specification for a linear dimension assigned to a canonical view."""

    view_type: ViewType
    feature_id: str
    feature_kind: str
    orientation: _Orientation
    p1_sheet: float
    p2_sheet: float
    span_mm: float
    prefix: str = ""
    tolerance: str | None = None
    preferred_side: str | None = None


@dataclass(frozen=True)
class PlannedCenterlineSpec:
    """Pure specification for a slot centerline placed on a plan view."""

    view_type: ViewType
    feature_id: str
    start_sheet: tuple[float, float]
    end_sheet: tuple[float, float]
    overhang: float = 3.0


@dataclass(frozen=True)
class PlannedHoleCandidate:
    """Single hole instance candidate for a grouped ``HoleCallout``."""

    view_type: ViewType
    target_sheet: tuple[float, float]
    diameter: float
    depth: float | str = "THRU"
    counterbore_dia: float | None = None
    counterbore_depth: float | None = None
    countersink_dia: float | None = None
    countersink_angle: float = 90.0
    quantity: int = 1
    is_circular_view: bool = True

    def to_callout_kwargs(self) -> dict[str, Any]:
        """Return keyword arguments compatible with ``HoleCallout``."""
        return {
            "diameter": self.diameter,
            "depth": self.depth,
            "counterbore_dia": self.counterbore_dia,
            "counterbore_depth": self.counterbore_depth,
            "countersink_dia": self.countersink_dia,
            "countersink_angle": self.countersink_angle,
            "quantity": self.quantity,
        }


@dataclass(frozen=True)
class PlannedHoleCalloutSpec:
    """Pure specification for a deduplicated hole callout group."""

    feature_id: str
    candidates: tuple[PlannedHoleCandidate, ...]

    @property
    def primary(self) -> PlannedHoleCandidate:
        """Return the default representative hole instance."""
        return self.candidates[0]

    @property
    def view_type(self) -> ViewType:
        """Return the canonical view assigned to the primary instance."""
        return self.candidates[0].view_type


@dataclass(frozen=True)
class PlannedBoltCircleSpec:
    """Pure specification for a bolt pitch circle (PCD) and its hole callout."""

    view_type: ViewType
    feature_id: str
    center_model: tuple[float, float]
    diameter_model: float
    num_holes: int
    callout_target_sheet: tuple[float, float]
    hole_diameter: float
    depth: float | str = "THRU"
    counterbore_dia: float | None = None
    counterbore_depth: float | None = None
    countersink_dia: float | None = None
    countersink_angle: float = 90.0
    is_circular_view: bool = True

    def to_callout_kwargs(self) -> dict[str, Any]:
        """Return keyword arguments compatible with ``HoleCallout``."""
        return {
            "diameter": self.hole_diameter,
            "depth": self.depth,
            "counterbore_dia": self.counterbore_dia,
            "counterbore_depth": self.counterbore_depth,
            "countersink_dia": self.countersink_dia,
            "countersink_angle": self.countersink_angle,
            "quantity": self.num_holes,
        }


@dataclass(frozen=True)
class PlannedLeaderSpec:
    """Pure specification for a non-cylindrical feature ``LeaderNote``."""

    view_type: ViewType
    feature_id: str
    feature_kind: str
    target_sheet: tuple[float, float]
    lines: tuple[str, ...]
    font_size: float = 2.8
    is_fallback: bool = False


@dataclass(frozen=True)
class DimensionPlanScore:
    """Non-mutating quality, coverage, and view-parsimony score for a ``DimensionPlan``."""

    covered_features: int
    true_shape_features: int
    fallback_count: int
    linear_dim_count: int
    callout_count: int
    centerline_count: int
    bolt_circle_count: int
    views_used_count: int
    redundant_view_count: int
    total: float


@dataclass(frozen=True)
class DimensionPlan:
    """Pure, non-mutating dimensioning plan across a set of candidate views."""

    candidate_views: tuple[ViewType, ...]
    linear_dims: tuple[PlannedLinearSpec, ...] = ()
    centerlines: tuple[PlannedCenterlineSpec, ...] = ()
    bolt_circles: tuple[PlannedBoltCircleSpec, ...] = ()
    hole_callouts: tuple[PlannedHoleCalloutSpec, ...] = ()
    leaders: tuple[PlannedLeaderSpec, ...] = ()

    def features_per_view(self) -> dict[ViewType, tuple[str, ...]]:
        """Map each candidate view to the ordered unique feature IDs assigned to it."""
        buckets: dict[ViewType, list[str]] = {vt: [] for vt in self.candidate_views}
        items: Sequence[tuple[ViewType, str]] = [
            *((lin.view_type, lin.feature_id) for lin in self.linear_dims),
            *((cl.view_type, cl.feature_id) for cl in self.centerlines),
            *((bc.view_type, bc.feature_id) for bc in self.bolt_circles),
            *((hc.view_type, hc.feature_id) for hc in self.hole_callouts),
            *((ldr.view_type, ldr.feature_id) for ldr in self.leaders),
        ]
        for vt, feature_id in items:
            bucket = buckets.setdefault(vt, [])
            if feature_id not in bucket:
                bucket.append(feature_id)
        return {vt: tuple(fids) for vt, fids in buckets.items()}

    def views_used(self) -> tuple[ViewType, ...]:
        """Return candidate views that receive at least one planned dimension or annotation."""
        return tuple(vt for vt, fids in self.features_per_view().items() if fids)

    def redundant_views(self, *, orthographic_only: bool = True) -> tuple[ViewType, ...]:
        """Return candidate views that receive zero planned features or dimensions.

        When ``orthographic_only=True`` (default), pictorial views such as
        ``ViewType.ISOMETRIC`` are excluded because they intentionally carry no
        dimensions under ISO 129-1.
        """
        per_view = self.features_per_view()
        return tuple(
            vt
            for vt in self.candidate_views
            if not per_view.get(vt) and (not orthographic_only or vt in ORTHOGRAPHIC_VIEW_TYPES)
        )

    def score(self) -> DimensionPlanScore:
        """Compute coverage, true-shape quality, and view-parsimony metrics without a sheet."""
        covered_ids = (
            {lin.feature_id for lin in self.linear_dims}
            | {bc.feature_id for bc in self.bolt_circles}
            | {hc.feature_id for hc in self.hole_callouts}
            | {ldr.feature_id for ldr in self.leaders}
        )
        covered_features = len(covered_ids)
        true_shape_features = (
            len(self.linear_dims)
            + sum(1 for bc in self.bolt_circles if bc.is_circular_view)
            + sum(1 for hc in self.hole_callouts if hc.primary.is_circular_view)
            + sum(1 for ldr in self.leaders if not ldr.is_fallback)
        )
        fallback_count = (
            sum(1 for ldr in self.leaders if ldr.is_fallback)
            + sum(1 for hc in self.hole_callouts if not hc.primary.is_circular_view)
            + sum(1 for bc in self.bolt_circles if not bc.is_circular_view)
        )
        views_used_count = len(self.views_used())
        redundant_view_count = len(self.redundant_views(orthographic_only=True))
        callout_count = len(self.hole_callouts) + len(self.leaders) + len(self.bolt_circles)

        total = (
            10.0 * covered_features
            + 3.0 * true_shape_features
            - 2.0 * fallback_count
            - 5.0 * redundant_view_count
            - 1.0 * views_used_count
        )
        return DimensionPlanScore(
            covered_features=covered_features,
            true_shape_features=true_shape_features,
            fallback_count=fallback_count,
            linear_dim_count=len(self.linear_dims),
            callout_count=callout_count,
            centerline_count=len(self.centerlines),
            bolt_circle_count=len(self.bolt_circles),
            views_used_count=views_used_count,
            redundant_view_count=redundant_view_count,
            total=total,
        )


def _offset_pt3(origin: _Point3D, direction: _Point3D, dist: float) -> _Point3D:
    return (
        origin[0] + dist * direction[0],
        origin[1] + dist * direction[1],
        origin[2] + dist * direction[2],
    )


def pick_view(views_map: Mapping[ViewType, _V], candidates: Sequence[ViewType]) -> _V | None:
    """Return the first available view matching ``candidates``."""
    for vt in candidates:
        if vt in views_map:
            return views_map[vt]
    return None


def pick_feature_views(
    views_map: Mapping[ViewType, _V],
    axis_dir: _Point3D,
) -> tuple[_V | None, _V | None]:
    """Return ``(plan_view, elev_view)`` for a feature oriented along ``axis_dir``."""
    ax, ay, az = axis_dir
    if abs(az) > 0.8:
        return (
            pick_view(views_map, (ViewType.TOP, ViewType.BOTTOM)),
            pick_view(views_map, (ViewType.FRONT, ViewType.RIGHT, ViewType.LEFT, ViewType.REAR)),
        )
    if abs(ay) > 0.8:
        return (
            pick_view(views_map, (ViewType.FRONT, ViewType.REAR)),
            pick_view(views_map, (ViewType.RIGHT, ViewType.LEFT, ViewType.TOP, ViewType.BOTTOM)),
        )
    if abs(ax) > 0.8:
        return (
            pick_view(views_map, (ViewType.RIGHT, ViewType.LEFT)),
            pick_view(views_map, (ViewType.FRONT, ViewType.TOP, ViewType.REAR, ViewType.BOTTOM)),
        )

    best_plan: _V | None = None
    best_plan_dot = -1.0
    best_elev: _V | None = None
    best_elev_dot = 2.0
    for vt, view in views_map.items():
        if vt not in VIEW_VECTORS:
            continue
        lx, ly, lz = VIEW_VECTORS[vt][0]
        l_norm = math.sqrt(lx * lx + ly * ly + lz * lz) or 1.0
        dot = abs((ax * lx + ay * ly + az * lz) / l_norm)
        if dot > best_plan_dot:
            best_plan_dot = dot
            best_plan = view
        if dot < best_elev_dot:
            best_elev_dot = dot
            best_elev = view
    return best_plan, best_elev


def plan_span_on_view(
    view: PlannableView,
    center_3d: _Point3D,
    dir_3d: _Point3D,
    span_model: float,
) -> _SpanProj | None:
    """Project a centered 3D span onto ``view``; return ``(orientation, p1, p2)`` if axis-aligned."""
    if span_model <= 1e-3:
        return None
    half = 0.5 * span_model
    x1, y1 = view.to_sheet_3d(*_offset_pt3(center_3d, dir_3d, -half))
    x2, y2 = view.to_sheet_3d(*_offset_pt3(center_3d, dir_3d, half))
    adx, ady = abs(x2 - x1), abs(y2 - y1)
    if ady < 0.05 and adx > 1e-3:
        return ("horizontal", x1, x2)
    if adx < 0.05 and ady > 1e-3:
        return ("vertical", y1, y2)
    return None


@dataclass
class _PlanningContext:
    """Mutable accumulator internal to a single ``plan_dimensions`` invocation."""

    views_map: Mapping[ViewType, PlannableView]
    tolerance: str | None
    min_x3: float
    min_y3: float
    min_z3: float
    max_x3: float
    max_y3: float
    max_z3: float
    known_axis_coords: dict[str, list[float]]
    front_v: PlannableView | None
    top_v: PlannableView | None
    seen_features: set[tuple[Any, ...]] = field(default_factory=set)
    linear_dims: list[PlannedLinearSpec] = field(default_factory=list)
    centerlines: list[PlannedCenterlineSpec] = field(default_factory=list)
    bolt_circles: list[PlannedBoltCircleSpec] = field(default_factory=list)
    hole_callouts: list[PlannedHoleCalloutSpec] = field(default_factory=list)
    leaders: list[PlannedLeaderSpec] = field(default_factory=list)

    def add_linear(
        self,
        view: PlannableView,
        feature_id: str,
        feature_kind: str,
        orientation: _Orientation,
        p1: float,
        p2: float,
        *,
        prefix: str = "",
        tolerance: str | None = None,
    ) -> None:
        self.linear_dims.append(
            PlannedLinearSpec(
                view_type=view.view_type,
                feature_id=feature_id,
                feature_kind=feature_kind,
                orientation=orientation,
                p1_sheet=p1,
                p2_sheet=p2,
                span_mm=abs(p2 - p1),
                prefix=prefix,
                tolerance=tolerance,
            )
        )

    def add_span(
        self,
        view: PlannableView,
        feature_id: str,
        feature_kind: str,
        proj: _SpanProj,
        *,
        prefix: str = "",
    ) -> None:
        self.add_linear(view, feature_id, feature_kind, proj[0], proj[1], proj[2], prefix=prefix)

    def add_leader(
        self,
        view: PlannableView,
        feature_id: str,
        feature_kind: str,
        target_3d: _Point3D,
        lines: tuple[str, ...],
        *,
        is_fallback: bool = False,
    ) -> None:
        self.leaders.append(
            PlannedLeaderSpec(
                view_type=view.view_type,
                feature_id=feature_id,
                feature_kind=feature_kind,
                target_sheet=view.to_sheet_3d(*target_3d),
                lines=lines,
                is_fallback=is_fallback,
            )
        )

    def outer_corner_point(
        self, center_3d: _Point3D, l_dir: _Point3D, w_dir: _Point3D, off_l: float, off_w: float
    ) -> _Point3D:
        """Return the corner point furthest from the part's 3D bounding-box center."""
        rel = (
            center_3d[0] - 0.5 * (self.min_x3 + self.max_x3),
            center_3d[1] - 0.5 * (self.min_y3 + self.max_y3),
            center_3d[2] - 0.5 * (self.min_z3 + self.max_z3),
        )
        s_l = -1.0 if (rel[0] * l_dir[0] + rel[1] * l_dir[1] + rel[2] * l_dir[2]) < 0.0 else 1.0
        s_w = -1.0 if (rel[0] * w_dir[0] + rel[1] * w_dir[1] + rel[2] * w_dir[2]) < 0.0 else 1.0
        return _offset_pt3(_offset_pt3(center_3d, l_dir, s_l * off_l), w_dir, s_w * off_w)

    def boss_height_covered_by_steps(
        self, center_3d: _Point3D, axis_dir: _Point3D, height: float
    ) -> bool:
        """Return True if both boss ends along ``axis_dir`` are already constrained by steps/envelope."""
        ax, ay, az = axis_dir
        axis_idx: tuple[str, int] | None = (
            ("Z", 2)
            if abs(az) > 0.9
            else (("Y", 1) if abs(ay) > 0.9 else (("X", 0) if abs(ax) > 0.9 else None))
        )
        if axis_idx is None:
            return False
        ax_name, idx = axis_idx
        coords = self.known_axis_coords[ax_name]
        b_lo, b_hi = center_3d[idx] - 0.5 * height, center_3d[idx] + 0.5 * height
        return any(abs(b_lo - c) < 0.25 for c in coords) and any(
            abs(b_hi - c) < 0.25 for c in coords
        )

    def span_matches_envelope(self, span_model: float, dir_3d: _Point3D) -> bool:
        """Return True if ``span_model`` along ``dir_3d`` equals the overall part envelope."""
        ax, ay, az = (abs(c) for c in dir_3d)
        if ax > 0.9:
            return span_model >= (self.max_x3 - self.min_x3) - 0.2
        if ay > 0.9:
            return span_model >= (self.max_y3 - self.min_y3) - 0.2
        if az > 0.9:
            return span_model >= (self.max_z3 - self.min_z3) - 0.2
        return False

    def add_axis_offset_dim(
        self,
        axis: Literal["X", "Y", "Z"],
        target_coord: float,
        *,
        feature_id: str,
        feature_kind: str,
    ) -> bool:
        """Plan a linear dimension from the part minimum envelope face to ``target_coord``."""
        target_v = pick_view(self.views_map, _AXIS_VIEW_PREFS[axis])
        if target_v is None:
            return False

        origin = (self.min_x3, self.min_y3, self.min_z3)
        if axis == "X":
            p1 = target_v.to_sheet_3d(*origin)[0]
            p2 = target_v.to_sheet_3d(target_coord, self.min_y3, self.min_z3)[0]
            orientation: _Orientation = "horizontal"
        elif axis == "Z":
            p1 = target_v.to_sheet_3d(*origin)[1]
            p2 = target_v.to_sheet_3d(self.min_x3, self.min_y3, target_coord)[1]
            orientation = "vertical"
        elif target_v.view_type in (ViewType.TOP, ViewType.BOTTOM):
            p1 = target_v.to_sheet_3d(*origin)[1]
            p2 = target_v.to_sheet_3d(self.min_x3, target_coord, self.min_z3)[1]
            orientation = "vertical"
        else:
            p1 = target_v.to_sheet_3d(*origin)[0]
            p2 = target_v.to_sheet_3d(self.min_x3, target_coord, self.min_z3)[0]
            orientation = "horizontal"

        self.add_linear(target_v, feature_id, feature_kind, orientation, p1, p2)
        return True


def _plan_overall_envelope(ctx: _PlanningContext) -> None:
    """Assign overall X, Z, and Y bounding-envelope dimensions once each."""
    v_x = pick_view(ctx.views_map, _AXIS_VIEW_PREFS["X"])
    if v_x is not None:
        ctx.seen_features.add(("overall", "X"))
        ctx.add_linear(
            v_x, "overall:X", "overall", "horizontal", v_x.min_x, v_x.max_x, tolerance=ctx.tolerance
        )

    v_z = pick_view(ctx.views_map, _AXIS_VIEW_PREFS["Z"])
    if v_z is not None:
        ctx.seen_features.add(("overall", "Z"))
        ctx.add_linear(
            v_z, "overall:Z", "overall", "vertical", v_z.min_y, v_z.max_y, tolerance=ctx.tolerance
        )

    v_y = pick_view(ctx.views_map, _AXIS_VIEW_PREFS["Y"])
    if v_y is not None:
        ctx.seen_features.add(("overall", "Y"))
        if v_y.view_type in (ViewType.TOP, ViewType.BOTTOM):
            ctx.add_linear(
                v_y,
                "overall:Y",
                "overall",
                "vertical",
                v_y.min_y,
                v_y.max_y,
                tolerance=ctx.tolerance,
            )
        else:
            ctx.add_linear(
                v_y,
                "overall:Y",
                "overall",
                "horizontal",
                v_y.min_x,
                v_y.max_x,
                tolerance=ctx.tolerance,
            )


def _plan_steps(ctx: _PlanningContext, steps: Sequence[RecognizedStep]) -> None:
    """Plan canonical linear dimensions for interior planar steps and shoulders."""
    for step in steps:
        feat_key = ("step", step.axis, round(step.step_coord, 2))
        axis = _AXIS_LITERALS.get(step.axis)
        if axis is None or feat_key in ctx.seen_features:
            continue
        if ctx.add_axis_offset_dim(
            axis,
            step.step_coord,
            feature_id=f"step:{axis}:{round(step.step_coord, 2)}",
            feature_kind="step",
        ):
            ctx.seen_features.add(feat_key)


def _plan_cylindrical_boss(
    ctx: _PlanningContext,
    idx: int,
    boss: RecognizedBoss,
    elev_v: PlannableView | None,
    qty_prefix: str,
) -> None:
    """Plan diameter and optional height dimensions for a cylindrical boss."""
    assert boss.diameter is not None
    boss_key = (
        "boss",
        "cylindrical",
        tuple(round(abs(c), 2) for c in boss.axis_dir),
        round(boss.diameter, 2),
        round(boss.height, 2),
    )
    if boss_key in ctx.seen_features or elev_v is None:
        return

    for cand_dir in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
        dot = (
            cand_dir[0] * boss.axis_dir[0]
            + cand_dir[1] * boss.axis_dir[1]
            + cand_dir[2] * boss.axis_dir[2]
        )
        if abs(dot) > 0.2:
            continue
        dia_proj = plan_span_on_view(elev_v, boss.center_3d, cand_dir, boss.diameter)
        if dia_proj is None:
            continue
        ctx.seen_features.add(boss_key)
        ctx.add_span(elev_v, f"boss:{idx}:dia", "boss", dia_proj, prefix=f"{qty_prefix}Ø")
        h_proj = plan_span_on_view(elev_v, boss.center_3d, boss.axis_dir, boss.height)
        if (
            h_proj is not None
            and not ctx.span_matches_envelope(boss.height, boss.axis_dir)
            and not ctx.boss_height_covered_by_steps(boss.center_3d, boss.axis_dir, boss.height)
        ):
            ctx.add_span(elev_v, f"boss:{idx}:height", "boss", h_proj)
        break


def _plan_rect_boss_spans(
    ctx: _PlanningContext,
    idx: int,
    boss: RecognizedBoss,
    plan_v: PlannableView,
    elev_v: PlannableView | None,
    qty_prefix: str,
    boss_cr: float,
) -> None:
    """Plan axis-aligned rectangular/obround boss spans or skewed leader fallback."""
    assert boss.width is not None and boss.length is not None
    boss_w, boss_l = float(boss.width), float(boss.length)
    l_proj = plan_span_on_view(plan_v, boss.center_3d, boss.length_dir, boss_l)
    w_proj = plan_span_on_view(plan_v, boss.center_3d, boss.width_dir, boss_w)
    if l_proj is None or w_proj is None:
        ctx.add_leader(
            plan_v,
            f"boss:{idx}:callout",
            "boss",
            boss.center_3d,
            (
                f"{qty_prefix}{boss.shape_kind.upper()} BOSS",
                (
                    f"{format_dimension_value(boss_w)} × "
                    f"{format_dimension_value(boss_l)} × "
                    f"H{format_dimension_value(boss.height)}"
                ),
            ),
            is_fallback=True,
        )
        return

    if not ctx.span_matches_envelope(boss_l, boss.length_dir):
        ctx.add_span(plan_v, f"boss:{idx}:length", "boss", l_proj)
    if not ctx.span_matches_envelope(boss_w, boss.width_dir):
        ctx.add_span(plan_v, f"boss:{idx}:width", "boss", w_proj)
    if (
        elev_v is not None
        and not ctx.span_matches_envelope(boss.height, boss.axis_dir)
        and not ctx.boss_height_covered_by_steps(boss.center_3d, boss.axis_dir, boss.height)
    ):
        h_proj = plan_span_on_view(elev_v, boss.center_3d, boss.axis_dir, boss.height)
        if h_proj is not None:
            ctx.add_span(elev_v, f"boss:{idx}:height", "boss", h_proj)
    if boss_cr > 0.05 and boss.shape_kind == "rectangular":
        pt3 = ctx.outer_corner_point(
            boss.center_3d,
            boss.length_dir,
            boss.width_dir,
            0.5 * boss_l - 0.293 * boss_cr,
            0.5 * boss_w - 0.293 * boss_cr,
        )
        ctx.add_leader(
            plan_v,
            f"boss:{idx}:fillet",
            "boss",
            pt3,
            (f"{qty_prefix}BOSS R{format_dimension_value(boss_cr)}",),
        )


def _plan_bosses(ctx: _PlanningContext, bosses: Sequence[RecognizedBoss]) -> None:
    """Plan dimensions and callouts for external cylindrical and prismatic bosses."""
    for idx, boss in enumerate(bosses):
        plan_v, elev_v = pick_feature_views(ctx.views_map, boss.axis_dir)
        qty_prefix = f"{boss.quantity}x " if boss.quantity > 1 else ""
        if boss.shape_kind == "cylindrical" and boss.diameter is not None:
            _plan_cylindrical_boss(ctx, idx, boss, elev_v, qty_prefix)
            continue

        boss_cr = float(boss.corner_radius) if boss.corner_radius is not None else 0.0
        poly_key = (
            "boss",
            boss.shape_kind,
            round(boss.width or 0.0, 2),
            round(boss.length or 0.0, 2),
            round(boss.height, 2),
            round(boss_cr, 2),
        )
        if poly_key in ctx.seen_features:
            continue
        ctx.seen_features.add(poly_key)

        if (
            plan_v is not None
            and boss.shape_kind in ("rectangular", "obround")
            and boss.width is not None
            and boss.length is not None
        ):
            _plan_rect_boss_spans(ctx, idx, boss, plan_v, elev_v, qty_prefix, boss_cr)
            continue

        target_v = plan_v or elev_v
        if target_v is not None:
            ctx.add_leader(
                target_v,
                f"boss:{idx}:callout",
                "boss",
                boss.center_3d,
                (
                    f"{qty_prefix}{boss.shape_kind.upper()} BOSS",
                    f"H {format_dimension_value(boss.height)}",
                ),
                is_fallback=plan_v is None,
            )


def _plan_rect_pocket(
    ctx: _PlanningContext,
    idx: int,
    p: RecognizedPocket,
    plan_v: PlannableView,
    elev_v: PlannableView | None,
    *,
    p_depth: float | None,
    p_cr: float,
    qty_prefix: str,
    depth_str: str,
    r_suffix: str,
) -> None:
    """Plan linear dimensions (and optional depth/fillet callout) for a rectangular pocket."""
    l_proj = plan_span_on_view(plan_v, p.center_3d, p.length_dir, p.length)
    w_proj = plan_span_on_view(plan_v, p.center_3d, p.width_dir, p.width)
    wall_pt3 = _offset_pt3(p.center_3d, p.width_dir, 0.5 * p.width)
    if l_proj is None or w_proj is None:
        ctx.add_leader(
            plan_v,
            f"pocket:{idx}:callout",
            "pocket",
            wall_pt3,
            (
                f"{qty_prefix}POCKET {format_dimension_value(p.width)} × {format_dimension_value(p.length)}",
                f"{depth_str}{r_suffix}",
            ),
            is_fallback=True,
        )
        return

    if not ctx.span_matches_envelope(p.length, p.length_dir):
        ctx.add_span(plan_v, f"pocket:{idx}:length", "pocket", l_proj)
    if not ctx.span_matches_envelope(p.width, p.width_dir):
        ctx.add_span(plan_v, f"pocket:{idx}:width", "pocket", w_proj)

    depth_exposed = False
    if elev_v is not None and elev_v.show_hidden and p_depth is not None:
        d_proj = plan_span_on_view(elev_v, p.center_3d, p.axis_dir, p_depth)
        if d_proj is not None:
            ctx.add_span(elev_v, f"pocket:{idx}:depth", "pocket", d_proj)
            depth_exposed = True

    if not depth_exposed or p_cr > 0.05 or p.quantity > 1:
        pt3 = (
            ctx.outer_corner_point(
                p.center_3d,
                p.length_dir,
                p.width_dir,
                0.5 * p.length - 0.293 * p_cr,
                0.5 * p.width - 0.293 * p_cr,
            )
            if p_cr > 0.05
            else wall_pt3
        )
        note_line = (
            f"{qty_prefix}4x R{format_dimension_value(p_cr)}"
            if (depth_exposed and p_cr > 0.05)
            else f"{qty_prefix}POCKET {depth_str}{r_suffix}"
        )
        ctx.add_leader(plan_v, f"pocket:{idx}:callout", "pocket", pt3, (note_line,))


def _plan_pockets(ctx: _PlanningContext, pockets: Sequence[RecognizedPocket]) -> None:
    """Plan linear dimensions and callouts for rectangular and polygonal pockets."""
    for idx, p in enumerate(pockets):
        p_depth = float(p.depth) if isinstance(p.depth, (int, float)) and not p.is_through else None
        p_cr = float(p.corner_radius) if p.corner_radius is not None else 0.0
        p_key = (
            "pocket",
            p.shape_kind,
            round(p.width, 2),
            round(p.length, 2),
            None if p_depth is None else round(p_depth, 2),
            round(p_cr, 2),
            p.is_through,
            tuple(round(abs(c), 2) for c in p.axis_dir),
        )
        if p_key in ctx.seen_features:
            continue
        ctx.seen_features.add(p_key)

        plan_v, elev_v = pick_feature_views(ctx.views_map, p.axis_dir)
        qty_prefix = f"{p.quantity}x " if p.quantity > 1 else ""
        depth_str = "THRU" if p_depth is None else f"↧{format_dimension_value(p_depth)}"
        r_suffix = f"  R{format_dimension_value(p_cr)}" if p_cr > 0.05 else ""

        if plan_v is not None and p.shape_kind == "rectangular":
            _plan_rect_pocket(
                ctx,
                idx,
                p,
                plan_v,
                elev_v,
                p_depth=p_depth,
                p_cr=p_cr,
                qty_prefix=qty_prefix,
                depth_str=depth_str,
                r_suffix=r_suffix,
            )
            continue

        target_v = plan_v or elev_v
        if target_v is not None:
            ctx.add_leader(
                target_v,
                f"pocket:{idx}:callout",
                "pocket",
                p.center_3d,
                (
                    (
                        f"{qty_prefix}{p.shape_kind.upper()} POCKET "
                        f"{format_dimension_value(p.width)} × "
                        f"{format_dimension_value(p.length)}"
                    ),
                    f"{depth_str}{r_suffix}",
                ),
                is_fallback=plan_v is None,
            )


def _plan_slot_centerline(
    ctx: _PlanningContext, idx: int, slot: RecognizedSlot, plan_v: PlannableView
) -> None:
    """Plan a slot centerline on ``plan_v`` when its projected span exceeds 2 mm."""
    half_l = 0.5 * slot.length
    sp1 = plan_v.to_sheet_3d(*_offset_pt3(slot.center_3d, slot.length_dir, -half_l))
    sp2 = plan_v.to_sheet_3d(*_offset_pt3(slot.center_3d, slot.length_dir, half_l))
    cdx, cdy = sp2[0] - sp1[0], sp2[1] - sp1[1]
    cd_len = math.hypot(cdx, cdy)
    if cd_len <= 2.0:
        return
    ux, uy = cdx / cd_len, cdy / cd_len
    ctx.centerlines.append(
        PlannedCenterlineSpec(
            view_type=plan_v.view_type,
            feature_id=f"slot:{idx}:centerline",
            start_sheet=(sp1[0] - 3.0 * ux, sp1[1] - 3.0 * uy),
            end_sheet=(sp2[0] + 3.0 * ux, sp2[1] + 3.0 * uy),
            overhang=3.0,
        )
    )


def _plan_rect_slot(
    ctx: _PlanningContext,
    idx: int,
    s: RecognizedSlot,
    plan_v: PlannableView,
    elev_v: PlannableView | None,
    *,
    s_depth: float | None,
    qty_prefix: str,
    depth_str: str,
    wall_pt3: _Point3D,
    summary_lines: tuple[str, str],
) -> None:
    """Plan linear spans and optional depth callout for non-obround slots."""
    w_proj = plan_span_on_view(plan_v, s.center_3d, s.width_dir, s.width)
    l_proj = plan_span_on_view(plan_v, s.center_3d, s.length_dir, s.length)
    if w_proj is None:
        ctx.add_leader(
            plan_v, f"slot:{idx}:callout", "slot", wall_pt3, summary_lines, is_fallback=True
        )
        return

    if not ctx.span_matches_envelope(s.width, s.width_dir):
        ctx.add_span(plan_v, f"slot:{idx}:width", "slot", w_proj)
    if l_proj is not None and not ctx.span_matches_envelope(s.length, s.length_dir):
        ctx.add_span(plan_v, f"slot:{idx}:length", "slot", l_proj)

    depth_exposed = False
    if (
        s_depth is not None
        and elev_v is not None
        and (elev_v.show_hidden or s.slot_kind in ("channel", "half_open"))
    ):
        d_proj = plan_span_on_view(elev_v, s.center_3d, s.axis_dir, s_depth)
        if d_proj is not None:
            ctx.add_span(elev_v, f"slot:{idx}:depth", "slot", d_proj)
            depth_exposed = True
    if s_depth is not None and not depth_exposed:
        ctx.add_leader(
            plan_v, f"slot:{idx}:callout", "slot", wall_pt3, (f"{qty_prefix}SLOT {depth_str}",)
        )


def _plan_slots(ctx: _PlanningContext, slots: Sequence[RecognizedSlot]) -> None:
    """Plan centerlines, linear spans, and callouts for obround/channel/through slots."""
    for idx, s in enumerate(slots):
        s_depth = float(s.depth) if isinstance(s.depth, (int, float)) and not s.is_through else None
        s_key = (
            "slot",
            s.slot_kind,
            round(s.width, 2),
            round(s.length, 2),
            None if s_depth is None else round(s_depth, 2),
            s.is_through,
        )
        if s_key in ctx.seen_features:
            continue
        ctx.seen_features.add(s_key)

        plan_v, elev_v = pick_feature_views(ctx.views_map, s.axis_dir)
        qty_prefix = f"{s.quantity}x " if s.quantity > 1 else ""
        depth_str = "THRU" if s_depth is None else f"↧{format_dimension_value(s_depth)}"
        summary_lines = (
            f"{qty_prefix}SLOT {format_dimension_value(s.width)} × {format_dimension_value(s.length)}",
            depth_str,
        )

        if plan_v is None:
            if elev_v is not None:
                ctx.add_leader(
                    elev_v,
                    f"slot:{idx}:callout",
                    "slot",
                    s.center_3d,
                    summary_lines,
                    is_fallback=True,
                )
            continue

        _plan_slot_centerline(ctx, idx, s, plan_v)
        wall_pt3 = _offset_pt3(s.center_3d, s.width_dir, 0.5 * s.width)
        if s.slot_kind == "obround":
            ctx.add_leader(plan_v, f"slot:{idx}:callout", "slot", wall_pt3, summary_lines)
        else:
            _plan_rect_slot(
                ctx,
                idx,
                s,
                plan_v,
                elev_v,
                s_depth=s_depth,
                qty_prefix=qty_prefix,
                depth_str=depth_str,
                wall_pt3=wall_pt3,
                summary_lines=summary_lines,
            )


def _plan_keyways(ctx: _PlanningContext, keyways: Sequence[RecognizedKeyway]) -> None:
    """Plan leader callouts for shaft, hub/bore, and Woodruff keyways."""
    for idx, kw in enumerate(keyways):
        kw_key = (
            "keyway",
            kw.keyway_kind,
            round(kw.width, 2),
            round(kw.length, 2),
            round(kw.depth, 2),
            kw.end_type,
        )
        if kw_key in ctx.seen_features:
            continue
        ctx.seen_features.add(kw_key)

        qty_prefix = f"{kw.quantity}x " if kw.quantity > 1 else ""
        if kw.keyway_kind == "hub":
            axis_plan, axis_elev = pick_feature_views(ctx.views_map, kw.axis_dir)
            target_v = axis_plan or axis_elev
            if target_v is not None:
                ctx.add_leader(
                    target_v,
                    f"keyway:{idx}",
                    "keyway",
                    kw.center_3d,
                    (
                        f"{qty_prefix}KEYWAY {format_dimension_value(kw.width)} × {format_dimension_value(kw.depth)}",
                        f"L {format_dimension_value(kw.length)}",
                    ),
                    is_fallback=axis_plan is None,
                )
        else:
            rad_plan, _ = pick_feature_views(ctx.views_map, kw.radial_dir)
            _, axis_elev = pick_feature_views(ctx.views_map, kw.axis_dir)
            target_v = rad_plan or axis_elev
            if target_v is not None:
                kw_label = "WOODRUFF" if kw.keyway_kind == "woodruff" else "KEYWAY"
                ctx.add_leader(
                    target_v,
                    f"keyway:{idx}",
                    "keyway",
                    kw.center_3d,
                    (
                        f"{qty_prefix}{kw_label} {format_dimension_value(kw.width)} × {format_dimension_value(kw.length)}",
                        f"DEPTH {format_dimension_value(kw.depth)}",
                    ),
                    is_fallback=rad_plan is None,
                )


def _plan_ribs(ctx: _PlanningContext, ribs: Sequence[RecognizedRib]) -> None:
    """Plan datum offset dimensions and thickness callouts for ribs and gussets."""
    for idx, rib in enumerate(ribs):
        rib_key = (
            "rib",
            rib.rib_kind,
            round(rib.thickness, 2),
            round(rib.length, 2),
            round(rib.height, 2),
        )
        if rib_key in ctx.seen_features:
            continue
        ctx.seen_features.add(rib_key)

        qty_prefix = f"{rib.quantity}x " if rib.quantity > 1 else ""
        tx, ty, tz = rib.thickness_dir
        if abs(ty) > 0.9:
            near_y = rib.center_3d[1] - 0.5 * rib.thickness
            if near_y - ctx.min_y3 > 1.0:
                ctx.add_axis_offset_dim(
                    "Y", near_y, feature_id=f"rib:{idx}:offset", feature_kind="rib"
                )
        elif abs(tx) > 0.9:
            near_x = rib.center_3d[0] - 0.5 * rib.thickness
            if near_x - ctx.min_x3 > 1.0:
                ctx.add_axis_offset_dim(
                    "X", near_x, feature_id=f"rib:{idx}:offset", feature_kind="rib"
                )
        elif abs(tz) > 0.9:
            near_z = rib.center_3d[2] - 0.5 * rib.thickness
            if near_z - ctx.min_z3 > 1.0:
                ctx.add_axis_offset_dim(
                    "Z", near_z, feature_id=f"rib:{idx}:offset", feature_kind="rib"
                )

        face_v = (
            pick_feature_views(ctx.views_map, rib.thickness_dir)[0]
            or pick_feature_views(ctx.views_map, rib.height_dir)[0]
        )
        if face_v is not None:
            ctx.add_leader(
                face_v,
                f"rib:{idx}:callout",
                "rib",
                rib.center_3d,
                (f"{qty_prefix}RIB {format_dimension_value(rib.thickness)} THK",),
            )


def _plan_hole_positions(ctx: _PlanningContext, holes: Sequence[RecognizedHole]) -> None:
    """Plan datum X/Y coordinates for Z-axis holes on the canonical plan view."""
    v_choice = ctx.top_v or ctx.front_v
    if v_choice is None or v_choice.view_type not in (ViewType.TOP, ViewType.BOTTOM):
        return

    origin_sheet = v_choice.to_sheet_3d(ctx.min_x3, ctx.min_y3, ctx.min_z3)
    for h in holes:
        if abs(h.axis_dir[2]) <= 0.8:
            continue
        h_sheet = v_choice.to_sheet_3d(*h.center_3d)
        hx_round = round(h.center_3d[0], 2)
        if ("hole_pos_x", hx_round) not in ctx.seen_features and abs(
            h.center_3d[0] - ctx.min_x3
        ) > 1.0:
            ctx.seen_features.add(("hole_pos_x", hx_round))
            ctx.add_linear(
                v_choice,
                f"hole_pos:X:{hx_round}",
                "hole_pos",
                "horizontal",
                origin_sheet[0],
                h_sheet[0],
            )
        hy_round = round(h.center_3d[1], 2)
        if ("hole_pos_y", hy_round) not in ctx.seen_features and abs(
            h.center_3d[1] - ctx.min_y3
        ) > 1.0:
            ctx.seen_features.add(("hole_pos_y", hy_round))
            ctx.add_linear(
                v_choice,
                f"hole_pos:Y:{hy_round}",
                "hole_pos",
                "vertical",
                origin_sheet[1],
                h_sheet[1],
            )


def _plan_bolt_circles(ctx: _PlanningContext, bolt_circles: Sequence[RecognizedBoltCircle]) -> None:
    """Plan PCD bolt circle rings and their grouped hole callouts."""
    for idx, bc in enumerate(bolt_circles):
        bc_key = (
            "bolt_circle",
            round(bc.diameter, 2),
            bc.num_holes,
            round(bc.hole_feature.diameter, 2),
        )
        if bc_key in ctx.seen_features:
            continue
        ctx.seen_features.add(bc_key)
        target_view = ctx.top_v or ctx.front_v
        if target_view is None:
            continue
        t_sheet = target_view.to_sheet_3d(
            bc.center_3d[0] + bc.diameter / 2.0, bc.center_3d[1], bc.center_3d[2]
        )
        ctx.bolt_circles.append(
            PlannedBoltCircleSpec(
                view_type=target_view.view_type,
                feature_id=f"bolt_circle:{idx}",
                center_model=(bc.center_3d[0], bc.center_3d[1]),
                diameter_model=bc.diameter,
                num_holes=bc.num_holes,
                callout_target_sheet=t_sheet,
                hole_diameter=bc.hole_feature.diameter,
                depth=bc.hole_feature.depth,
                counterbore_dia=bc.hole_feature.counterbore_dia,
                counterbore_depth=bc.hole_feature.counterbore_depth,
                countersink_dia=bc.hole_feature.countersink_dia,
                countersink_angle=bc.hole_feature.countersink_angle,
                is_circular_view=target_view.view_type in (ViewType.TOP, ViewType.BOTTOM),
            )
        )


def _plan_hole_callouts(ctx: _PlanningContext, holes: Sequence[RecognizedHole]) -> None:
    """Group identical holes into canonical ``PlannedHoleCalloutSpec`` candidate lists."""
    hole_groups: dict[tuple[Any, ...], list[PlannedHoleCandidate]] = {}
    hole_sig_order: list[tuple[Any, ...]] = []
    for h in holes:
        sig = ("hole_callout", h.diameter, str(h.depth), h.counterbore_dia, h.countersink_dia)
        _, dy, dz = h.axis_dir
        if abs(dz) > 0.8:
            cands = (ViewType.TOP, ViewType.BOTTOM, ViewType.FRONT, ViewType.RIGHT)
            circular_types = (ViewType.TOP, ViewType.BOTTOM)
        elif abs(dy) > 0.8:
            cands = (ViewType.FRONT, ViewType.REAR, ViewType.TOP, ViewType.RIGHT)
            circular_types = (ViewType.FRONT, ViewType.REAR)
        else:
            cands = (ViewType.RIGHT, ViewType.LEFT, ViewType.FRONT, ViewType.TOP)
            circular_types = (ViewType.RIGHT, ViewType.LEFT)

        v_choice = pick_view(ctx.views_map, cands)
        if v_choice is None:
            continue
        candidate = PlannedHoleCandidate(
            view_type=v_choice.view_type,
            target_sheet=v_choice.to_sheet_3d(*h.center_3d),
            diameter=h.diameter,
            depth=h.depth,
            counterbore_dia=h.counterbore_dia,
            counterbore_depth=h.counterbore_depth,
            countersink_dia=h.countersink_dia,
            countersink_angle=h.countersink_angle,
            quantity=h.quantity,
            is_circular_view=v_choice.view_type in circular_types,
        )
        if sig not in ctx.seen_features:
            ctx.seen_features.add(sig)
            hole_sig_order.append(sig)
        hole_groups.setdefault(sig, []).append(candidate)

    for idx, sig in enumerate(hole_sig_order):
        ctx.hole_callouts.append(
            PlannedHoleCalloutSpec(feature_id=f"hole:{idx}", candidates=tuple(hole_groups[sig]))
        )


def plan_dimensions(
    shape: bd.Solid | bd.Compound | Any,
    views_map: Mapping[ViewType, PlannableView],
    *,
    features: RecognizedFeatures | None = None,
    tolerance: str | None = None,
    infer_threads: bool = False,
) -> DimensionPlan:
    """Build a pure, non-mutating ``DimensionPlan`` for ``shape`` across ``views_map``.

    Pass precomputed ``features`` (from ``recognize_features(shape)``) when
    evaluating multiple candidate view subsets against the same 3D model so B-Rep
    feature recognition runs only once.
    """
    candidate_views = tuple(views_map.keys())
    if not views_map:
        return DimensionPlan(candidate_views=())

    bbox = shape.bounding_box()
    min_x3, min_y3, min_z3 = float(bbox.min.X), float(bbox.min.Y), float(bbox.min.Z)
    max_x3, max_y3, max_z3 = float(bbox.max.X), float(bbox.max.Y), float(bbox.max.Z)

    feats = (
        features if features is not None else recognize_features(shape, infer_threads=infer_threads)
    )
    known_axis_coords: dict[str, list[float]] = {
        "X": [min_x3, max_x3] + [s.step_coord for s in feats.steps if s.axis == "X"],
        "Y": [min_y3, max_y3] + [s.step_coord for s in feats.steps if s.axis == "Y"],
        "Z": [min_z3, max_z3] + [s.step_coord for s in feats.steps if s.axis == "Z"],
    }

    ctx = _PlanningContext(
        views_map=views_map,
        tolerance=tolerance,
        min_x3=min_x3,
        min_y3=min_y3,
        min_z3=min_z3,
        max_x3=max_x3,
        max_y3=max_y3,
        max_z3=max_z3,
        known_axis_coords=known_axis_coords,
        front_v=pick_view(views_map, (ViewType.FRONT, ViewType.REAR)),
        top_v=pick_view(views_map, (ViewType.TOP, ViewType.BOTTOM)),
    )

    _plan_overall_envelope(ctx)
    _plan_steps(ctx, feats.steps)
    _plan_bosses(ctx, feats.bosses)
    _plan_pockets(ctx, feats.pockets)
    _plan_slots(ctx, feats.slots)
    _plan_keyways(ctx, feats.keyways)
    _plan_ribs(ctx, feats.ribs)
    if feats.bolt_circles:
        _plan_bolt_circles(ctx, feats.bolt_circles)
    else:
        _plan_hole_positions(ctx, feats.holes)
        _plan_hole_callouts(ctx, feats.holes)

    return DimensionPlan(
        candidate_views=candidate_views,
        linear_dims=tuple(ctx.linear_dims),
        centerlines=tuple(ctx.centerlines),
        bolt_circles=tuple(ctx.bolt_circles),
        hole_callouts=tuple(ctx.hole_callouts),
        leaders=tuple(ctx.leaders),
    )
