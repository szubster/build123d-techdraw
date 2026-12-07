# Core API

::: build123d_techdraw.core.sheet
    options:
      members:
        - DrawingSheet
        - SheetSize

::: build123d_techdraw.core.view
    options:
      members:
        - SheetView
        - ViewType

::: build123d_techdraw.core.title_block
    options:
      members:
        - TitleBlockInfo
        - BOMItem
        - RevisionEntry

::: build123d_techdraw.core.chrome
    options:
      members:
        - title_block_bbox
        - revision_table_bbox
        - bom_table_bbox
        - notes_bbox
        - chrome_bboxes

::: build123d_techdraw.core.template
    options:
      members:
        - SheetTemplate
        - TemplateMode

::: build123d_techdraw.core.part_info
    options:
      members:
        - PartInfo
        - set_part_info
        - get_part_info

::: build123d_techdraw.core.directive
    options:
      members:
        - SheetDirective

::: build123d_techdraw.core.booklet
    options:
      members:
        - DrawingBooklet

::: build123d_techdraw.core.scale
    options:
      members:
        - format_iso_scale
        - find_closest_iso_scale
        - calculate_auto_scale

::: build123d_techdraw.core.mesh
    options:
      members:
        - TessellatedMesh
        - SampledEdge
        - SampledEdgeSet
        - extract_leaf_shapes
        - tessellate_shape
        - extract_sharp_crease_edges
        - sample_shape_edges

::: build123d_techdraw.core.projection_pool
    options:
      members:
        - ProjectionOptions
        - project_views_payloads
        - shutdown_projection_pool
