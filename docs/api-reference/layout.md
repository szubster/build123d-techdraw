# Layout API

::: build123d_techdraw.layout.multiview
    options:
      members:
        - MultiviewOptions
        - ShadingOptions
        - MultiviewLayout
        - add_standard_multiview
        - generate_assembly_bom
        - add_assembly_bom_and_balloons

::: build123d_techdraw.layout.auto_dimension
    options:
      members:
        - apply_dimension_plan
        - auto_dimension_sheet
        - auto_dimension_view
        - auto_dimension_views
        - place_balloons_sdf
        - place_leaders_sdf

::: build123d_techdraw.layout.dim_planner
    options:
      members:
        - PlannableView
        - DimensionPlan
        - DimensionPlanScore
        - PlannedLinearSpec
        - PlannedCenterlineSpec
        - PlannedBoltCircleSpec
        - PlannedHoleCandidate
        - PlannedHoleCalloutSpec
        - PlannedLeaderSpec
        - plan_dimensions

::: build123d_techdraw.layout.occupancy
    options:
      members:
        - SheetOccupancy

::: build123d_techdraw.layout.dim_stacking
    options:
      members:
        - PlannedLinearDim
        - place_stacked_linear_dims

::: build123d_techdraw.layout.sheet_metal
    options:
      members:
        - SheetMetalLayout
        - add_sheet_metal_views
        - auto_dimension_flat_pattern_view
