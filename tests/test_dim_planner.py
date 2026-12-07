"""Unit tests for pure, non-mutating layout.dim_planner and apply_dimension_plan."""

from __future__ import annotations

import math
from dataclasses import dataclass

import build123d as bd

from build123d_techdraw import (
    DrawingSheet,
    MultiviewOptions,
    SheetSize,
    ViewType,
    add_standard_multiview,
    recognize_features,
    run_sheet_lint,
)
from build123d_techdraw.core.view import VIEW_VECTORS
from build123d_techdraw.layout.auto_dimension import (
    apply_dimension_plan,
    auto_dimension_views,
)
from build123d_techdraw.layout.dim_planner import (
    DimensionPlan,
    DimensionPlanScore,
    PlannableView,
    plan_dimensions,
)
from build123d_techdraw.recognizers.features import (
    RecognizedBoss,
    RecognizedFeatures,
    RecognizedKeyway,
    RecognizedPocket,
    RecognizedRib,
    RecognizedSlot,
)


@dataclass(frozen=True)
class _StubPlannableView:
    """Lightweight frozen PlannableView stub without HLR or DrawingSheet."""

    view_type: ViewType
    scale: float
    show_hidden: bool
    min_x: float
    max_x: float
    min_y: float
    max_y: float
    _origin: tuple[float, float, float]
    _proj_x: tuple[float, float, float]
    _proj_y: tuple[float, float, float]

    def to_sheet_3d(self, x: float, y: float, z: float) -> tuple[float, float]:
        dx = x - self._origin[0]
        dy = y - self._origin[1]
        dz = z - self._origin[2]
        x2d = dx * self._proj_x[0] + dy * self._proj_x[1] + dz * self._proj_x[2]
        y2d = dx * self._proj_y[0] + dy * self._proj_y[1] + dz * self._proj_y[2]
        return (x2d * self.scale, -y2d * self.scale)


def _make_stub_views(
    shape: bd.Solid | bd.Compound,
    view_types: tuple[ViewType, ...],
    *,
    scale: float = 1.0,
    show_hidden: bool = True,
) -> dict[ViewType, _StubPlannableView]:
    """Create sheet-free frozen PlannableView stubs from a 3D shape's bounding box."""
    bb = shape.bounding_box()
    origin = (
        0.5 * (float(bb.min.X) + float(bb.max.X)),
        0.5 * (float(bb.min.Y) + float(bb.max.Y)),
        0.5 * (float(bb.min.Z) + float(bb.max.Z)),
    )
    corners = [
        (cx, cy, cz)
        for cx in (float(bb.min.X), float(bb.max.X))
        for cy in (float(bb.min.Y), float(bb.max.Y))
        for cz in (float(bb.min.Z), float(bb.max.Z))
    ]
    stubs: dict[ViewType, _StubPlannableView] = {}
    for vt in view_types:
        look_from, look_up = VIEW_VECTORS[vt]
        p_dir = bd.Vector(look_from).normalized()
        p_x = bd.Vector(look_up).normalized().cross(p_dir)
        p_y = p_dir.cross(p_x)
        px_t = (float(p_x.X), float(p_x.Y), float(p_x.Z))
        py_t = (float(p_y.X), float(p_y.Y), float(p_y.Z))
        xs: list[float] = []
        ys: list[float] = []
        for cx, cy, cz in corners:
            dx, dy, dz = cx - origin[0], cy - origin[1], cz - origin[2]
            xs.append((dx * px_t[0] + dy * px_t[1] + dz * px_t[2]) * scale)
            ys.append(-(dx * py_t[0] + dy * py_t[1] + dz * py_t[2]) * scale)
        stubs[vt] = _StubPlannableView(
            view_type=vt,
            scale=scale,
            show_hidden=show_hidden,
            min_x=min(xs),
            max_x=max(xs),
            min_y=min(ys),
            max_y=max(ys),
            _origin=origin,
            _proj_x=px_t,
            _proj_y=py_t,
        )
    return stubs


def test_plannable_view_protocol_and_non_mutation() -> None:
    """Both frozen stubs and real SheetViews satisfy PlannableView without mutating the sheet."""
    part = bd.Box(80.0, 50.0, 20.0)
    stubs = _make_stub_views(part, (ViewType.FRONT, ViewType.TOP, ViewType.RIGHT))
    assert isinstance(stubs[ViewType.FRONT], PlannableView)

    sheet = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
    mv = add_standard_multiview(
        sheet,
        part,
        MultiviewOptions(
            scale=1.0,
            show_labels=True,
            auto_dimensions=False,
        ),
    )
    assert mv.front is not None
    assert isinstance(mv.front, PlannableView)

    # Snapshot sheet & view state before planning
    orig_sheet_anns = len(sheet.annotations)
    orig_view_anns = [len(v.annotations) for v in sheet.views]
    orig_bottom_y = [v.bottom_annotation_y for v in sheet.views]
    orig_label_pos = [v.view_label_pos for v in sheet.views]

    plan = plan_dimensions(part, mv.views)
    score = plan.score()

    assert isinstance(plan, DimensionPlan)
    assert isinstance(score, DimensionPlanScore)
    assert len(sheet.annotations) == orig_sheet_anns
    assert [len(v.annotations) for v in sheet.views] == orig_view_anns
    assert [v.bottom_annotation_y for v in sheet.views] == orig_bottom_y
    assert [v.view_label_pos for v in sheet.views] == orig_label_pos


def test_empty_views_map_returns_empty_plan() -> None:
    """Planning with an empty views_map yields an empty zero-score DimensionPlan."""
    part = bd.Box(40.0, 30.0, 10.0)
    plan = plan_dimensions(part, {})
    assert plan.candidate_views == ()
    assert plan.views_used() == ()
    assert plan.features_per_view() == {}
    assert plan.redundant_views() == ()
    assert plan.score().total == 0.0
    assert plan.score().covered_features == 0


def test_box_redundant_view_detection_and_subset_scoring() -> None:
    """Simple box flags RIGHT as redundant (excluding ISOMETRIC by default) and scores 2-view highest."""
    part = bd.Box(80.0, 50.0, 20.0)
    feats = recognize_features(part)

    plan_4v = plan_dimensions(
        part,
        _make_stub_views(part, (ViewType.FRONT, ViewType.TOP, ViewType.RIGHT, ViewType.ISOMETRIC)),
        features=feats,
    )
    assert plan_4v.views_used() == (ViewType.FRONT, ViewType.TOP)
    per_view = plan_4v.features_per_view()
    assert per_view[ViewType.FRONT] == ("overall:X", "overall:Z")
    assert per_view[ViewType.TOP] == ("overall:Y",)
    assert per_view[ViewType.RIGHT] == ()
    assert per_view[ViewType.ISOMETRIC] == ()
    assert plan_4v.redundant_views(orthographic_only=True) == (ViewType.RIGHT,)
    assert plan_4v.redundant_views(orthographic_only=False) == (ViewType.RIGHT, ViewType.ISOMETRIC)

    plan_2v = plan_dimensions(
        part,
        _make_stub_views(part, (ViewType.FRONT, ViewType.TOP)),
        features=feats,
    )
    plan_1v = plan_dimensions(
        part,
        _make_stub_views(part, (ViewType.FRONT,)),
        features=feats,
    )
    assert plan_2v.redundant_views() == ()
    assert plan_2v.score().total > plan_4v.score().total > plan_1v.score().total


def test_directional_holes_drive_candidate_view_ranking() -> None:
    """True-shape hole orientation selects the minimal optimal orthographic subset without a sheet."""
    # 1. Z-axis hole only -> {FRONT, TOP} beats {FRONT, TOP, RIGHT} and {FRONT, RIGHT}
    z_part = bd.Box(80.0, 60.0, 16.0) - (bd.Pos(15.0, 10.0, 0.0) * bd.Cylinder(4.0, 30.0))
    assert isinstance(z_part, (bd.Solid, bd.Compound))
    z_feats = recognize_features(z_part)
    z_ft = plan_dimensions(
        z_part, _make_stub_views(z_part, (ViewType.FRONT, ViewType.TOP)), features=z_feats
    )
    z_fr = plan_dimensions(
        z_part, _make_stub_views(z_part, (ViewType.FRONT, ViewType.RIGHT)), features=z_feats
    )
    z_ftr = plan_dimensions(
        z_part,
        _make_stub_views(z_part, (ViewType.FRONT, ViewType.TOP, ViewType.RIGHT)),
        features=z_feats,
    )
    assert z_ftr.redundant_views() == (ViewType.RIGHT,)
    assert z_ft.score().total > z_ftr.score().total
    assert z_ft.score().total > z_fr.score().total
    assert z_fr.score().fallback_count >= 1

    # 2. X-axis hole only -> {FRONT, RIGHT} beats {FRONT, TOP} and {FRONT, TOP, RIGHT}
    x_cyl = bd.Rot(0.0, 90.0, 0.0) * bd.Cylinder(4.0, 90.0)
    x_part = bd.Box(80.0, 60.0, 24.0) - x_cyl
    assert isinstance(x_part, (bd.Solid, bd.Compound))
    x_feats = recognize_features(x_part)
    x_fr = plan_dimensions(
        x_part, _make_stub_views(x_part, (ViewType.FRONT, ViewType.RIGHT)), features=x_feats
    )
    x_ft = plan_dimensions(
        x_part, _make_stub_views(x_part, (ViewType.FRONT, ViewType.TOP)), features=x_feats
    )
    x_ftr = plan_dimensions(
        x_part,
        _make_stub_views(x_part, (ViewType.FRONT, ViewType.TOP, ViewType.RIGHT)),
        features=x_feats,
    )
    assert x_fr.score().total > x_ft.score().total
    assert x_fr.score().total > x_ftr.score().total
    assert x_ftr.redundant_views() == ()

    # 3. Both Z-axis and X-axis holes (different diameters) -> {FRONT, TOP, RIGHT} beats both 2-view sets
    zx_cyl = bd.Rot(0.0, 90.0, 0.0) * bd.Cylinder(3.0, 90.0)
    zx_part = bd.Box(80.0, 60.0, 24.0) - (bd.Pos(15.0, 10.0, 0.0) * bd.Cylinder(5.0, 40.0)) - zx_cyl
    assert isinstance(zx_part, (bd.Solid, bd.Compound))
    zx_feats = recognize_features(zx_part)
    zx_ftr = plan_dimensions(
        zx_part,
        _make_stub_views(zx_part, (ViewType.FRONT, ViewType.TOP, ViewType.RIGHT)),
        features=zx_feats,
    )
    zx_ft = plan_dimensions(
        zx_part, _make_stub_views(zx_part, (ViewType.FRONT, ViewType.TOP)), features=zx_feats
    )
    zx_fr = plan_dimensions(
        zx_part, _make_stub_views(zx_part, (ViewType.FRONT, ViewType.RIGHT)), features=zx_feats
    )
    assert zx_ftr.redundant_views() == ()
    assert zx_ftr.score().total > zx_ft.score().total
    assert zx_ftr.score().total > zx_fr.score().total


def test_bolt_circle_and_precomputed_features_parity() -> None:
    """Bolt circle planning is pure and reusing precomputed features yields an identical plan."""
    flange = bd.Cylinder(radius=45.0, height=12.0)
    for i in range(4):
        ang = i * (math.pi / 2.0)
        flange = flange - (
            bd.Pos(28.0 * math.cos(ang), 28.0 * math.sin(ang), 0.0) * bd.Cylinder(3.0, 20.0)
        )
    assert isinstance(flange, (bd.Solid, bd.Compound))

    stubs = _make_stub_views(flange, (ViewType.FRONT, ViewType.TOP, ViewType.RIGHT))
    plan_direct = plan_dimensions(flange, stubs)
    plan_reused = plan_dimensions(flange, stubs, features=recognize_features(flange))
    assert plan_direct == plan_reused
    assert len(plan_direct.bolt_circles) == 1
    bc = plan_direct.bolt_circles[0]
    assert bc.view_type == ViewType.TOP
    assert bc.num_holes == 4
    assert bc.is_circular_view is True
    assert plan_direct.score().bolt_circle_count == 1
    assert plan_direct.redundant_views() == (ViewType.RIGHT,)


def test_per_feature_planners_and_show_hidden_depth_behavior() -> None:
    """Verify pocket depth linearization with show_hidden, bosses, slots, keyways, and ribs."""
    part = bd.Box(120.0, 80.0, 30.0)
    feats = RecognizedFeatures(
        bosses=[
            RecognizedBoss(
                center_3d=(-20.0, 0.0, 10.0),
                diameter=20.0,
                height=12.0,
                axis_dir=(0.0, 0.0, 1.0),
                shape_kind="cylindrical",
            ),
            RecognizedBoss(
                center_3d=(25.0, 0.0, 10.0),
                width=18.0,
                length=24.0,
                height=10.0,
                corner_radius=2.0,
                axis_dir=(0.0, 0.0, 1.0),
                shape_kind="rectangular",
            ),
            RecognizedBoss(
                center_3d=(0.0, 20.0, 10.0),
                height=8.0,
                axis_dir=(0.0, 0.0, 1.0),
                shape_kind="polygonal",
            ),
        ],
        pockets=[
            RecognizedPocket(
                center_3d=(-30.0, -15.0, 10.0),
                width=20.0,
                length=30.0,
                depth=8.0,
                corner_radius=3.0,
                axis_dir=(0.0, 0.0, 1.0),
                shape_kind="rectangular",
            ),
            RecognizedPocket(
                center_3d=(30.0, -15.0, 10.0),
                width=16.0,
                length=22.0,
                depth=6.0,
                axis_dir=(0.0, 0.0, 1.0),
                length_dir=(math.sqrt(0.5), math.sqrt(0.5), 0.0),
                width_dir=(-math.sqrt(0.5), math.sqrt(0.5), 0.0),
                shape_kind="rectangular",
            ),
        ],
        slots=[
            RecognizedSlot(
                center_3d=(0.0, -25.0, 10.0),
                width=8.0,
                length=26.0,
                depth="THRU",
                slot_kind="obround",
                is_through=True,
                axis_dir=(0.0, 0.0, 1.0),
            ),
            RecognizedSlot(
                center_3d=(45.0, 0.0, 12.0),
                width=10.0,
                length=80.0,
                depth=6.0,
                slot_kind="channel",
                is_through=False,
                axis_dir=(0.0, 0.0, 1.0),
                length_dir=(0.0, 1.0, 0.0),
                width_dir=(1.0, 0.0, 0.0),
            ),
        ],
        keyways=[
            RecognizedKeyway(
                center_3d=(0.0, 0.0, 0.0),
                width=6.0,
                length=20.0,
                depth=2.8,
                keyway_kind="hub",
                axis_dir=(0.0, 0.0, 1.0),
            ),
            RecognizedKeyway(
                center_3d=(10.0, 0.0, 0.0),
                width=5.0,
                length=18.0,
                depth=2.3,
                keyway_kind="woodruff",
                axis_dir=(1.0, 0.0, 0.0),
                radial_dir=(0.0, 0.0, 1.0),
            ),
        ],
        ribs=[
            RecognizedRib(
                center_3d=(0.0, 12.0, 5.0),
                thickness=6.0,
                length=24.0,
                height=14.0,
                thickness_dir=(0.0, 1.0, 0.0),
            ),
        ],
    )

    plan_hidden = plan_dimensions(
        part,
        _make_stub_views(part, (ViewType.FRONT, ViewType.TOP), show_hidden=True),
        features=feats,
    )
    plan_no_hidden = plan_dimensions(
        part,
        _make_stub_views(part, (ViewType.FRONT, ViewType.TOP), show_hidden=False),
        features=feats,
    )

    # With show_hidden=True, rectangular pocket depth becomes a FRONT linear dim and callout is "4x R3"
    assert any(
        d.feature_id == "pocket:0:depth" and d.view_type == ViewType.FRONT
        for d in plan_hidden.linear_dims
    )
    assert any(ldr.lines == ("4x R3",) for ldr in plan_hidden.leaders)
    # With show_hidden=False, rectangular pocket depth stays in the TOP pocket callout
    assert not any(d.feature_id == "pocket:0:depth" for d in plan_no_hidden.linear_dims)
    assert any("POCKET ↧8" in ldr.lines[0] for ldr in plan_no_hidden.leaders)
    # Rotated pocket falls back to a leader callout (flagged as is_fallback=True)
    assert any(
        ldr.feature_id == "pocket:1:callout" and ldr.is_fallback for ldr in plan_hidden.leaders
    )
    # Slots emit centerlines, channel depth is exposed on FRONT, keyways & rib produce leaders
    assert len(plan_hidden.centerlines) == 2
    assert any(d.feature_id == "slot:1:depth" for d in plan_hidden.linear_dims)
    assert any("KEYWAY" in ldr.lines[0] for ldr in plan_hidden.leaders)
    assert any("WOODRUFF" in ldr.lines[0] for ldr in plan_hidden.leaders)
    assert any("RIB 6 THK" in ldr.lines[0] for ldr in plan_hidden.leaders)
    assert any(d.prefix == "Ø" for d in plan_hidden.linear_dims)


def test_apply_dimension_plan_matches_auto_dimension_views_exact_svg() -> None:
    """plan_dimensions + apply_dimension_plan yields byte-identical SVG to auto_dimension_views."""
    base = bd.Box(90.0, 60.0, 14.0)
    step = bd.Pos(-22.0, 0.0, 11.0) * bd.Box(46.0, 60.0, 8.0)
    h1 = bd.Pos(-25.0, 14.0, 0.0) * bd.Cylinder(radius=3.5, height=40.0)
    h2 = bd.Pos(22.0, -14.0, 0.0) * bd.Cylinder(radius=5.0, height=40.0)
    part = base + step - h1 - h2

    opts = MultiviewOptions(scale=1.0, show_hidden=True, auto_dimensions=False)
    for use_sdf in (False, True):
        s_direct = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
        mv_direct = add_standard_multiview(s_direct, part, opts)
        anns_direct = auto_dimension_views(
            s_direct, part, mv_direct.views, use_sdf=use_sdf, gpu=False
        )

        s_planned = DrawingSheet(sheet_size=SheetSize.A3_LANDSCAPE)
        mv_planned = add_standard_multiview(s_planned, part, opts)
        plan = plan_dimensions(part, mv_planned.views)
        anns_planned = apply_dimension_plan(
            s_planned, plan, mv_planned.views, use_sdf=use_sdf, gpu=False
        )

        assert len(anns_direct) == len(anns_planned)
        assert s_direct.to_svg() == s_planned.to_svg()
        assert not [
            i
            for i in run_sheet_lint(s_planned)
            if i.code in ("OVERLAP_ANNOTATION", "COLLISION_TITLE_BLOCK", "COLLISION_MARGIN")
        ]
