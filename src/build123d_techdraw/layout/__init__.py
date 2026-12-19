"""Layout module providing automated multi-view generation and BOM callouts."""

from build123d_techdraw.layout.auto_dimension import (
    apply_dimension_plan,
    auto_dimension_sheet,
    auto_dimension_view,
    auto_dimension_views,
    place_balloons_sdf,
    place_leaders_sdf,
)
from build123d_techdraw.layout.dim_planner import (
    ORTHOGRAPHIC_VIEW_TYPES,
    DimensionPlan,
    DimensionPlanScore,
    PlannableView,
    PlannedBoltCircleSpec,
    PlannedCenterlineSpec,
    PlannedHoleCalloutSpec,
    PlannedHoleCandidate,
    PlannedLeaderSpec,
    PlannedLinearSpec,
    plan_dimensions,
)
from build123d_techdraw.layout.dim_stacking import (
    DIM_STACK_STEP_MM,
    FIRST_DIM_OFFSET_MM,
    PlannedLinearDim,
    place_stacked_linear_dims,
)
from build123d_techdraw.layout.multiview import (
    MultiviewLayout,
    MultiviewOptions,
    ShadingOptions,
    add_assembly_bom_and_balloons,
    add_standard_multiview,
    generate_assembly_bom,
)
from build123d_techdraw.layout.occupancy import SheetOccupancy
from build123d_techdraw.layout.pmi_projection import (
    PmiProjectionOptions,
    PmiProjectionReport,
    project_pmi,
)
from build123d_techdraw.layout.sheet_metal import (
    SheetMetalLayout,
    add_sheet_metal_views,
    auto_dimension_flat_pattern_view,
)
from build123d_techdraw.layout.turned import (
    TurnedLayout,
    add_turned_part_views,
    auto_dimension_turned_view,
)

__all__ = [
    "DIM_STACK_STEP_MM",
    "FIRST_DIM_OFFSET_MM",
    "ORTHOGRAPHIC_VIEW_TYPES",
    "DimensionPlan",
    "DimensionPlanScore",
    "MultiviewLayout",
    "MultiviewOptions",
    "PlannableView",
    "PlannedBoltCircleSpec",
    "PlannedCenterlineSpec",
    "PlannedHoleCalloutSpec",
    "PlannedHoleCandidate",
    "PlannedLeaderSpec",
    "PlannedLinearDim",
    "PlannedLinearSpec",
    "PmiProjectionOptions",
    "PmiProjectionReport",
    "ShadingOptions",
    "SheetMetalLayout",
    "SheetOccupancy",
    "TurnedLayout",
    "add_assembly_bom_and_balloons",
    "add_sheet_metal_views",
    "add_standard_multiview",
    "add_turned_part_views",
    "apply_dimension_plan",
    "auto_dimension_flat_pattern_view",
    "auto_dimension_sheet",
    "auto_dimension_turned_view",
    "auto_dimension_view",
    "auto_dimension_views",
    "generate_assembly_bom",
    "place_balloons_sdf",
    "place_leaders_sdf",
    "place_stacked_linear_dims",
    "plan_dimensions",
    "project_pmi",
]
