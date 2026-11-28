# Annotations API

::: build123d_techdraw.annotations.base
    options:
      members:
        - Annotation

::: build123d_techdraw.annotations.dimensions
    options:
      members:
        - DimensionType
        - LinearDimension
        - RadialDimension
        - DiameterDimension
        - format_dimension_value

::: build123d_techdraw.annotations.gdt
    options:
      members:
        - GDTCharacteristic
        - FeatureControlFrame
        - DatumFeatureSymbol

::: build123d_techdraw.annotations.surface
    options:
      members:
        - MaterialRemoval
        - SurfaceFinishSymbol

::: build123d_techdraw.annotations.centerlines
    options:
      members:
        - Centerline
        - CenterMark
        - BoltCircle

::: build123d_techdraw.annotations.callouts
    options:
      members:
        - LeaderNote
        - BOMBalloon
        - SectionCuttingLine

::: build123d_techdraw.annotations.sheet_metal
    options:
      members:
        - BendLineAnnotation
        - PunchMarker
        - BendTable
        - PunchTable
