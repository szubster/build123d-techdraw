"""ISO 5457 drawing sheets, standard sizes, borders, and coordinate grids."""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from enum import Enum
from typing import TYPE_CHECKING, Any, Self

import build123d as bd

from build123d_techdraw.annotations.base import Annotation
from build123d_techdraw.annotations.callouts import (
    BOMBalloon,
    ChamferCallout,
    HoleCallout,
    LeaderNote,
    SectionCuttingLine,
    ThreadCallout,
    UndercutCallout,
    WeldingSymbol,
    WeldType,
)
from build123d_techdraw.annotations.centerlines import (
    BoltCircle,
    Centerline,
    CenterMark,
)
from build123d_techdraw.annotations.dimensions import (
    AngularDimension,
    DiameterDimension,
    DimensionType,
    HalfDiameterDimension,
    LinearDimension,
    OrdinateDimension,
    RadialDimension,
    Tolerance,
)
from build123d_techdraw.annotations.gdt import (
    DatumFeatureSymbol,
    FeatureControlFrame,
    GDTCharacteristic,
)
from build123d_techdraw.annotations.sheet_metal import (
    BendLineAnnotation,
    BendTable,
    PunchMarker,
    PunchTable,
)
from build123d_techdraw.annotations.surface import (
    MaterialRemoval,
    SurfaceFinishSymbol,
)
from build123d_techdraw.annotations.tables import RawSVG, Table
from build123d_techdraw.annotations.threads import CosmeticThread
from build123d_techdraw.context import CURRENT_SHEET
from build123d_techdraw.core.directive import SheetDirective
from build123d_techdraw.core.template import SheetTemplate, TemplateMode
from build123d_techdraw.core.title_block import (
    BOMItem,
    RevisionEntry,
    TitleBlockInfo,
    render_bom_table_svg,
    render_revision_table_svg,
    render_title_block_svg,
)
from build123d_techdraw.core.view import (
    AlignSpec,
    SheetView,
    ViewType,
    _apply_align_to,
    project_aligned_section_to_view,
    project_auxiliary_view,
    project_detail_to_view,
    project_half_section_to_view,
    project_offset_section_to_view,
    project_section_to_view,
    project_shape_to_view,
)
from build123d_techdraw.gpu.hlr import HLRMode
from build123d_techdraw.gpu.shading import PartColors, ViewStyle
from build123d_techdraw.layout.linter import LintIssue, run_sheet_lint
from build123d_techdraw.renderers.theme import Theme, generate_theme_css

if TYPE_CHECKING:
    from build123d_techdraw.layout.sheet_metal import SheetMetalLayout

SheetItem = SheetDirective | SheetView | TitleBlockInfo | Annotation
"""Anything ``DrawingSheet.add`` accepts (besides iterables of these)."""


class SheetSize(Enum):
    """Standard ISO 216 and ANSI/US paper sheet sizes in millimeters (width, height)."""

    A0_LANDSCAPE = (1189.0, 841.0)
    A0_PORTRAIT = (841.0, 1189.0)
    A0 = (1189.0, 841.0)
    A1_LANDSCAPE = (841.0, 594.0)
    A1_PORTRAIT = (594.0, 841.0)
    A1 = (841.0, 594.0)
    A2_LANDSCAPE = (594.0, 420.0)
    A2_PORTRAIT = (420.0, 594.0)
    A2 = (594.0, 420.0)
    A3_LANDSCAPE = (420.0, 297.0)
    A3_PORTRAIT = (297.0, 420.0)
    A3 = (420.0, 297.0)
    A4_LANDSCAPE = (297.0, 210.0)
    A4_PORTRAIT = (210.0, 297.0)
    A4 = (297.0, 210.0)
    LETTER_LANDSCAPE = (279.4, 215.9)
    LETTER_PORTRAIT = (215.9, 279.4)
    LETTER = (279.4, 215.9)
    ANSI_A = (279.4, 215.9)
    LEGAL_LANDSCAPE = (355.6, 215.9)
    LEGAL_PORTRAIT = (215.9, 355.6)
    LEGAL = (355.6, 215.9)
    TABLOID_LANDSCAPE = (431.8, 279.4)
    TABLOID_PORTRAIT = (279.4, 431.8)
    TABLOID = (431.8, 279.4)
    ANSI_B = (431.8, 279.4)
    ANSI_C = (558.8, 431.8)
    ANSI_D = (863.6, 558.8)
    ANSI_E = (1117.6, 863.6)

    @property
    def width(self) -> float:
        return self.value[0]

    @property
    def height(self) -> float:
        return self.value[1]

    @classmethod
    def coerce(cls, value: SheetSize | str) -> SheetSize:
        """Coerce a SheetSize enum or case-insensitive string into a SheetSize."""
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            key = value.strip().upper().replace("-", "_").replace(" ", "_")
            if key.startswith("US_"):
                key = key[3:]
            if key in cls.__members__:
                return cls.__members__[key]
            if f"{key}_LANDSCAPE" in cls.__members__:
                return cls.__members__[f"{key}_LANDSCAPE"]
            raise ValueError(
                f"Unknown sheet_size '{value}'. Expected SheetSize or string like 'A3', 'A4_LANDSCAPE', 'LETTER'."
            )
        raise TypeError(f"Expected SheetSize or str, got {type(value).__name__}")


class DrawingSheet:
    """Represents a single ISO 5457 technical drawing sheet with views and annotations."""

    def __init__(
        self,
        sheet_size: SheetSize | str | tuple[float, float] | None = None,
        custom_size: tuple[float, float] | None = None,
        title_info: TitleBlockInfo | None = None,
        left_margin: float = 15.0,
        margin: float = 8.0,
        style: str = "iso",
        show_border: bool = True,
        show_title_block: bool = True,
        show_grid: bool = True,
        show_notes: bool = True,
        borderless: bool = False,
        template: SheetTemplate | str | os.PathLike[str] | None = None,
    ):
        resolved_template: SheetTemplate | None
        if template is None:
            resolved_template = None
        elif isinstance(template, SheetTemplate):
            resolved_template = template
        else:
            resolved_template = SheetTemplate.from_file(template)

        if sheet_size is None:
            if (
                custom_size is None
                and resolved_template is not None
                and resolved_template.mode is TemplateMode.SHEET
            ):
                custom_size = (resolved_template.width_mm, resolved_template.height_mm)
            resolved_size = SheetSize.A3_LANDSCAPE
        elif (
            custom_size is None
            and isinstance(sheet_size, (tuple, list))
            and not isinstance(sheet_size, SheetSize)
            and len(sheet_size) == 2
        ):
            custom_size = (float(sheet_size[0]), float(sheet_size[1]))
            resolved_size = SheetSize.A3_LANDSCAPE
        else:
            resolved_size = SheetSize.coerce(sheet_size)  # type: ignore[arg-type]

        if custom_size is not None:
            self.width_mm, self.height_mm = float(custom_size[0]), float(custom_size[1])
            self.sheet_size = resolved_size
        else:
            self.width_mm, self.height_mm = resolved_size.value
            self.sheet_size = resolved_size

        self.style = style.lower()
        if borderless or self.style in ("frameless", "manual", "clean"):
            self.show_border = False
            self.show_title_block = False
            self.show_grid = False
            self.show_notes = False
            self.left_margin = margin
        else:
            self.show_border = show_border
            self.show_title_block = show_title_block
            self.show_grid = show_grid
            self.show_notes = show_notes
            self.left_margin = left_margin

        self.right_margin = margin
        self.top_margin = margin
        self.bottom_margin = margin

        self.template: SheetTemplate | None = None
        if resolved_template is not None:
            self.set_template(resolved_template, adopt_size=False)

        self.title_info: TitleBlockInfo = title_info or TitleBlockInfo(
            drawing_title="COMPONENT DRAWING",
            drawing_no="DWG-001",
        )

        self.views: list[SheetView] = []
        self.bom_items: list[BOMItem] = []
        self.bom_position: str = "above_title_block"
        self.revision_rows: list[RevisionEntry] = [
            RevisionEntry(
                rev="A",
                description="INITIAL ENGINEERING RELEASE",
                date=self.title_info.date,
                approved_by="APPROVED",
            )
        ]
        # The seeded row above is a placeholder; the first add_revision() call drops it.
        self._revision_placeholder: bool = True
        self.notes: list[str] = [
            "1. ALL DIMENSIONS IN MILLIMETERS (mm) UNLESS NOTED.",
            "2. GENERAL TOLERANCES ACCORDING TO ISO 2768-mK.",
            "3. DEBURR AND BREAK ALL SHARP EDGES 0.2mm x 45°.",
            "4. 100% CAD MODEL CONFORMANCE; DO NOT SCALE DRAWING.",
        ]

        self.custom_svg_elements: list[str] = []
        self.annotations: list[Annotation] = []
        self._ctx_token: Any = None

    @classmethod
    def from_template(
        cls,
        template: SheetTemplate | str | os.PathLike[str],
        **kwargs: Any,
    ) -> Self:
        """Create a ``DrawingSheet`` initialized with a custom SVG or DXF template."""
        tpl = template if isinstance(template, SheetTemplate) else SheetTemplate.from_file(template)
        return cls(template=tpl, **kwargs)

    def set_template(
        self,
        template: SheetTemplate | str | os.PathLike[str] | None,
        *,
        adopt_size: bool = False,
    ) -> Self:
        """Attach or clear a custom corporate ``SheetTemplate`` on this sheet."""
        if template is None:
            self.template = None
            return self
        tpl = template if isinstance(template, SheetTemplate) else SheetTemplate.from_file(template)
        self.template = tpl
        if tpl.mode is TemplateMode.SHEET:
            if adopt_size:
                self.width_mm = tpl.width_mm
                self.height_mm = tpl.height_mm
            if tpl.margins is not None:
                self.left_margin, self.right_margin, self.top_margin, self.bottom_margin = (
                    tpl.margins
                )
        return self

    def __enter__(self) -> Self:
        self._ctx_token = CURRENT_SHEET.set(self)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: Any,
    ) -> None:
        if self._ctx_token is not None:
            CURRENT_SHEET.reset(self._ctx_token)
            self._ctx_token = None

    def __iadd__(self, item: SheetItem | Iterable[SheetItem]) -> Self:
        return self.add(item)

    def __add__(self, item: SheetItem | Iterable[SheetItem]) -> Self:
        return self.add(item)

    def add(self, item: SheetItem | Iterable[SheetItem]) -> Self:
        """Add a view, layout, annotation, title block, or notes to the drawing sheet."""
        if isinstance(item, SheetDirective):
            item._apply_to_sheet(self)
        elif isinstance(item, SheetView):
            self.add_view(item)
        elif isinstance(item, TitleBlockInfo):
            self.title_info = item
        elif isinstance(item, Annotation):
            if item not in self.annotations:
                self.annotations.append(item)
            item._attach_to_sheet(self)
        elif isinstance(item, Iterable) and not isinstance(item, str):
            for sub_item in item:
                self.add(sub_item)
        else:
            raise TypeError(f"Cannot add {type(item).__name__} to a DrawingSheet.")
        return self

    add_annotation = add

    def set_title_block(
        self,
        title: str | None = None,
        drawing_number: str | None = None,
        drawing_title: str | None = None,
        drawing_no: str | None = None,
        subtitle: str | None = None,
        sheet_no: str | None = None,
        sheet_num: int | None = None,
        num_sheets: int | None = None,
        total_sheets: str | int | None = None,
        scale: str | None = None,
        rev: str | None = None,
        date: str | None = None,
        material: str | None = None,
        finish: str | None = None,
        author: str | None = None,
        project: str | None = None,
        status: str | None = None,
        units: str | None = None,
        third_angle: bool | None = None,
        fields: dict[str, str] | None = None,
    ) -> None:
        """Update metadata fields in the ISO 7200 title block."""
        if title is not None:
            self.title_info.drawing_title = title
        if drawing_title is not None:
            self.title_info.drawing_title = drawing_title
        if subtitle is not None:
            self.title_info.subtitle = subtitle
        if drawing_number is not None:
            self.title_info.drawing_no = drawing_number
        if drawing_no is not None:
            self.title_info.drawing_no = drawing_no
        if total_sheets is not None:
            self.title_info.total_sheets = str(total_sheets)
        if sheet_no is not None:
            self.title_info.sheet_no = sheet_no
        elif sheet_num is not None:
            total = num_sheets if num_sheets is not None else sheet_num
            self.title_info.sheet_no = f"{sheet_num} OF {total}"
        if scale is not None:
            self.title_info.scale = scale
        if rev is not None:
            self.title_info.rev = rev
        if date is not None:
            self.title_info.date = date
        if material is not None:
            self.title_info.material = material
        if finish is not None:
            self.title_info.finish = finish
        if author is not None:
            self.title_info.author = author
        if project is not None:
            self.title_info.project = project
        if status is not None:
            self.title_info.status = status
        if units is not None:
            self.title_info.units = units
        if third_angle is not None:
            self.title_info.third_angle = third_angle
        if fields is not None:
            self.title_info.apply_custom_fields(fields)

    def set_notes(self, notes: list[str]) -> None:
        """Set drawing general notes block."""
        self.notes = list(notes)

    def add_bom_item(
        self, item_no: int, qty: int, part_no: str, description: str, material: str
    ) -> None:
        """Add a row to the Bill of Materials table."""
        self.bom_items.append(
            BOMItem(
                item_no=item_no,
                qty=qty,
                part_no=part_no,
                description=description,
                material=material,
            )
        )

    def add_revision(self, rev: str, description: str, date: str, approved_by: str) -> None:
        """Add a row to the Revision History table.

        A new sheet shows a placeholder row (``A / INITIAL ENGINEERING RELEASE``) so an
        un-revised drawing still has a revision table. That placeholder is removed by the
        first explicit call to this method, whatever its ``rev``. After that, every call
        appends a row, so the table holds exactly the revisions the caller added, in order.
        Rows written straight into ``revision_rows`` do not affect the placeholder.

        Args:
            rev: Revision letter or number, e.g. ``"A"``.
            description: Short description of the change.
            date: Date of the revision as it should be printed.
            approved_by: Approver's name or initials.
        """
        if self._revision_placeholder:
            self.revision_rows.clear()
            self._revision_placeholder = False
        self.revision_rows.append(
            RevisionEntry(
                rev=rev,
                description=description,
                date=date,
                approved_by=approved_by,
            )
        )

    def add_view(
        self,
        shape_or_view: SheetView | bd.Solid | bd.Compound | Any,
        view_type: ViewType = ViewType.FRONT,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float = 1.0,
        show_hidden: bool = True,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        align_to: AlignSpec | None = None,
        style: ViewStyle | str = ViewStyle.WIREFRAME,
        shading_dpi: int = 300,
        color_by_part: bool = False,
        part_colors: PartColors | None = None,
        ssao: bool = True,
        gpu: bool | None = None,
        shading_theme: Theme | str | None = None,
        *,
        hlr: HLRMode = "exact",
        hlr_resolution: int = 2048,
        hlr_gpu_face_threshold: int = 250,
    ) -> SheetView:
        """Add a projected orthographic/isometric view to the sheet."""
        if isinstance(shape_or_view, SheetView):
            view = shape_or_view
        else:
            view = project_shape_to_view(
                shape=shape_or_view,
                view_type=view_type,
                center_x=center[0],
                center_y=center[1],
                scale=scale,
                show_hidden=show_hidden,
                view_label=view_label,
                rotation_angle_deg=rotation_angle_deg,
                view_label_y=view_label_y,
                model_origin=model_origin,
                style=style,
                shading_dpi=shading_dpi,
                color_by_part=color_by_part,
                part_colors=part_colors,
                ssao=ssao,
                gpu=gpu,
                shading_theme=shading_theme,
                hlr=hlr,
                hlr_resolution=hlr_resolution,
                hlr_gpu_face_threshold=hlr_gpu_face_threshold,
            )
        if align_to is not None:
            _apply_align_to(view, align_to)
        view.sheet = self
        if view not in self.views:
            self.views.append(view)
        for ann in view.annotations:
            if ann not in self.annotations:
                self.annotations.append(ann)
        return view

    def _register_view(self, view: SheetView, align_to: AlignSpec | None) -> SheetView:
        if align_to is not None:
            _apply_align_to(view, align_to)
        view.sheet = self
        if view not in self.views:
            self.views.append(view)
        for ann in view.annotations:
            if ann not in self.annotations:
                self.annotations.append(ann)
        return view

    def update_shape(self, new_shape: Any) -> Self:
        """Update the 3D model across all views on the sheet and re-bind anchored annotations.

        Every view is checked before any is changed, so a view that cannot be regenerated
        raises ``ValueError`` without leaving the sheet half-updated. Detail views are
        updated last so they re-cut their already-updated parent view.
        """
        stale = [v for v in self.views if not v.can_regenerate()]
        if stale:
            names = ", ".join(f"{v.view_type.value} {v.view_label or ''!r}" for v in stale)
            raise ValueError(
                f"Cannot update shape: these views have no recorded build parameters: {names}"
            )
        ordered = [v for v in self.views if v.view_type != ViewType.DETAIL] + [
            v for v in self.views if v.view_type == ViewType.DETAIL
        ]
        for view in ordered:
            view.update_shape(new_shape)
        return self

    def add_section_view(
        self,
        shape: bd.Solid | bd.Compound | Any,
        cutting_plane: bd.Plane,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float = 1.0,
        view_label: str = "SECTION A-A",
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        align_to: AlignSpec | None = None,
        show_background: bool = True,
        hatch: str = "steel",
        hatch_pitch: float = 4.0,
        hatch_angle: float = 45.0,
    ) -> SheetView:
        """Add a 2D section slice view with material hatching to the sheet."""
        view = project_section_to_view(
            shape=shape,
            cutting_plane=cutting_plane,
            center_x=center[0],
            center_y=center[1],
            scale=scale,
            view_label=view_label,
            view_label_y=view_label_y,
            model_origin=model_origin,
            show_background=show_background,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
        )
        return self._register_view(view, align_to)

    def add_half_section_view(
        self,
        shape: bd.Solid | bd.Compound | Any,
        cutting_plane: bd.Plane,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float = 1.0,
        section_half: str = "top",
        view_label: str | None = "HALF SECTION",
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        align_to: AlignSpec | None = None,
        show_background: bool = True,
        hatch: str = "steel",
        hatch_pitch: float = 4.0,
        hatch_angle: float = 45.0,
    ) -> SheetView:
        """Add an ISO 128-3 half-section view (one half sectioned, opposite half external)."""
        view = project_half_section_to_view(
            shape=shape,
            cutting_plane=cutting_plane,
            center_x=center[0],
            center_y=center[1],
            scale=scale,
            section_half=section_half,
            view_label=view_label,
            view_label_y=view_label_y,
            model_origin=model_origin,
            show_background=show_background,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
        )
        return self._register_view(view, align_to)

    def add_offset_section_view(
        self,
        shape: bd.Solid | bd.Compound | Any,
        base_plane: bd.Plane,
        points: Sequence[Any],
        center: tuple[float, float] = (150.0, 150.0),
        scale: float = 1.0,
        view_label: str = "SECTION A-A",
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        align_to: AlignSpec | None = None,
        show_background: bool = True,
        show_jog_lines: bool = False,
        hatch: str = "steel",
        hatch_pitch: float = 4.0,
        hatch_angle: float = 45.0,
    ) -> SheetView:
        """Add a stepped/offset section view along a multi-jog cutting path."""
        view = project_offset_section_to_view(
            shape=shape,
            base_plane=base_plane,
            points=points,
            center_x=center[0],
            center_y=center[1],
            scale=scale,
            view_label=view_label,
            view_label_y=view_label_y,
            model_origin=model_origin,
            show_background=show_background,
            show_jog_lines=show_jog_lines,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
        )
        return self._register_view(view, align_to)

    def add_aligned_section_view(
        self,
        shape: bd.Solid | bd.Compound | Any,
        base_plane: bd.Plane,
        points: Sequence[Any],
        center: tuple[float, float] = (150.0, 150.0),
        scale: float = 1.0,
        view_label: str = "SECTION A-A",
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        align_to: AlignSpec | None = None,
        show_background: bool = True,
        show_jog_lines: bool = False,
        hatch: str = "steel",
        hatch_pitch: float = 4.0,
        hatch_angle: float = 45.0,
    ) -> SheetView:
        """Add an aligned/revolved section view unfolding angled legs onto base_plane."""
        view = project_aligned_section_to_view(
            shape=shape,
            base_plane=base_plane,
            points=points,
            center_x=center[0],
            center_y=center[1],
            scale=scale,
            view_label=view_label,
            view_label_y=view_label_y,
            model_origin=model_origin,
            show_background=show_background,
            show_jog_lines=show_jog_lines,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
        )
        return self._register_view(view, align_to)

    def add_detail_view(
        self,
        parent_view: SheetView,
        focus_target: Any = None,
        radius: float = 12.0,
        scale: float = 2.0,
        center: tuple[float, float] = (150.0, 150.0),
        view_label: str | None = None,
        label_letter: str = "A",
        view_label_y: float | None = None,
        align_to: AlignSpec | None = None,
        shape: str = "circle",
        region_center: Any = None,
        label: str | None = None,
    ) -> SheetView:
        """Add a magnified circular or rectangular detail view to the sheet."""
        view = project_detail_to_view(
            parent_view=parent_view,
            focus_target=focus_target,
            radius=radius,
            scale=scale,
            center_x=center[0],
            center_y=center[1],
            view_label=view_label,
            label_letter=label_letter,
            view_label_y=view_label_y,
            shape=shape,
            region_center=region_center,
            label=label,
        )
        if align_to is not None:
            _apply_align_to(view, align_to)
        view.sheet = self
        if view not in self.views:
            self.views.append(view)
        return view

    def add_auxiliary_view(
        self,
        shape: bd.Solid | bd.Compound | Any,
        face: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float = 1.0,
        show_hidden: bool = True,
        view_label: str = "AUXILIARY VIEW",
        view_label_y: float | None = None,
        align_to: AlignSpec | None = None,
    ) -> SheetView:
        """Add an auxiliary view normal to an inclined face."""
        view = project_auxiliary_view(
            shape=shape,
            face=face,
            center_x=center[0],
            center_y=center[1],
            scale=scale,
            show_hidden=show_hidden,
            view_label=view_label,
            view_label_y=view_label_y,
        )
        if align_to is not None:
            _apply_align_to(view, align_to)
        view.sheet = self
        if view not in self.views:
            self.views.append(view)
        return view

    def add_flat_pattern(
        self,
        shape: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float = 1.0,
        *,
        k_factor: float | str = "din6935",
        thickness: float | None = None,
        base_face: bd.Face | None = None,
        recognize_punches: bool = True,
        align_longest_horizontal: bool = True,
        annotate_bends: bool = True,
        annotate_punches: bool = True,
        show_bend_extents: bool = False,
        view_label: str = "FLAT PATTERN",
        view_label_y: float | None = None,
        align_to: AlignSpec | None = None,
    ) -> SheetView:
        """Unfold a 3D sheet metal part (or wrap a ``FlatPattern``) and add its flat pattern view."""
        from build123d_techdraw.core.view import project_flat_pattern_to_view

        view = project_flat_pattern_to_view(
            shape=shape,
            center_x=center[0],
            center_y=center[1],
            scale=scale,
            k_factor=k_factor,
            thickness=thickness,
            base_face=base_face,
            recognize_punches=recognize_punches,
            align_longest_horizontal=align_longest_horizontal,
            view_label=view_label,
            view_label_y=view_label_y,
        )
        self._register_view(view, align_to)
        if annotate_punches:
            view.add_punch_markers()
        if annotate_bends:
            view.add_bend_annotations(show_bend_extents=show_bend_extents)
        return view

    def add_sheet_metal_views(
        self,
        shape: Any,
        **kwargs: Any,
    ) -> SheetMetalLayout:
        """Create a complete sheet metal drawing layout (flat pattern, 3D iso, bend & punch schedules)."""
        from build123d_techdraw.layout.sheet_metal import add_sheet_metal_views

        return add_sheet_metal_views(self, shape, **kwargs)

    def add_dimension(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        offset: float = 8.0,
        dim_type: DimensionType = DimensionType.ALIGNED,
        text: str | None = None,
        tolerance: str | Tolerance | None = None,
        prefix: str = "",
        suffix: str = "",
        nominal: float | None = None,
        view: SheetView | None = None,
    ) -> LinearDimension:
        """Add a linear dimension directly in sheet paper coordinates."""
        dim = LinearDimension(
            start=start,
            end=end,
            offset=offset,
            dim_type=dim_type,
            text=text,
            tolerance=tolerance,
            prefix=prefix,
            suffix=suffix,
            nominal=nominal,
            view=view,
        )
        if dim not in self.annotations:
            self.annotations.append(dim)
        if view is not None and dim not in view.annotations:
            view.annotations.append(dim)
        return dim

    def add_radial_dimension(
        self,
        center: tuple[float, float],
        radius: float,
        angle_deg: float = 45.0,
        text: str | None = None,
        tolerance: str | Tolerance | None = None,
    ) -> RadialDimension:
        """Add a radial dimension in sheet paper coordinates."""
        dim = RadialDimension(
            center=center,
            radius=radius,
            angle_deg=angle_deg,
            text=text,
            tolerance=tolerance,
        )
        if dim not in self.annotations:
            self.annotations.append(dim)
        return dim

    def add_diameter_dimension(
        self,
        center: tuple[float, float],
        diameter: float,
        angle_deg: float = 45.0,
        text: str | None = None,
        tolerance: str | Tolerance | None = None,
    ) -> DiameterDimension:
        """Add a diameter dimension in sheet paper coordinates."""
        dim = DiameterDimension(
            center=center,
            diameter=diameter,
            angle_deg=angle_deg,
            text=text,
            tolerance=tolerance,
        )
        if dim not in self.annotations:
            self.annotations.append(dim)
        return dim

    def add_angular_dimension(
        self,
        target1: Any,
        target2: Any,
        radius: float = 20.0,
        text: str | None = None,
        tolerance: str | None = None,
        prefix: str = "",
        suffix: str = "°",
        apex: tuple[float, float] | None = None,
        view: SheetView | None = None,
    ) -> AngularDimension:
        """Add an angular dimension to the sheet."""
        dim = AngularDimension(
            target1=target1,
            target2=target2,
            radius=radius,
            text=text,
            tolerance=tolerance,
            prefix=prefix,
            suffix=suffix,
            apex=apex,
            view=view,
        )
        if dim not in self.annotations:
            self.annotations.append(dim)
        if view is not None and dim not in view.annotations:
            view.annotations.append(dim)
        return dim

    def add_ordinate(
        self,
        target: Any,
        datum_coord: float = 0.0,
        direction: str = "horizontal",
        jog: float = 0.0,
        extension_length: float = 12.0,
        prefix: str = "",
        suffix: str = "",
        view: SheetView | None = None,
    ) -> OrdinateDimension:
        """Add an ordinate dimension point to the sheet."""
        dim = OrdinateDimension(
            target=target,
            datum_coord=datum_coord,
            direction=direction,
            jog=jog,
            extension_length=extension_length,
            prefix=prefix,
            suffix=suffix,
            view=view,
        )
        if dim not in self.annotations:
            self.annotations.append(dim)
        if view is not None and dim not in view.annotations:
            view.annotations.append(dim)
        return dim

    def add_chamfer_callout(
        self,
        target: Any,
        width: float | None = None,
        angle_deg: float = 45.0,
        style: str = "iso",
        quantity: int | None = None,
        elbow_offset: tuple[float, float] = (15.0, -12.0),
        view: SheetView | None = None,
    ) -> ChamferCallout:
        """Add an ISO/ASME chamfer callout note to the sheet."""
        cc = ChamferCallout(
            target_or_edge=target,
            width=width,
            angle_deg=angle_deg,
            style=style,
            quantity=quantity,
            elbow_offset=elbow_offset,
            view=view,
        )
        if cc not in self.annotations:
            self.annotations.append(cc)
        if view is not None and cc not in view.annotations:
            view.annotations.append(cc)
        return cc

    def add_half_diameter_dimension(
        self,
        feature_point: tuple[float, float],
        centerline_coord: float,
        diameter: float | None = None,
        orientation: str = "vertical",
        offset: float = 0.0,
        past_centerline: float = 5.0,
        text: str | None = None,
        tolerance: str | Tolerance | None = None,
        view: SheetView | None = None,
    ) -> HalfDiameterDimension:
        """Add an ISO 129-1 §5.2.3 diametral centerline half-dimension in sheet space."""
        dim = HalfDiameterDimension(
            feature_point=feature_point,
            centerline_coord=centerline_coord,
            diameter=diameter,
            orientation=orientation,
            offset=offset,
            past_centerline=past_centerline,
            text=text,
            tolerance=tolerance,
            view=view,
        )
        if dim not in self.annotations:
            self.annotations.append(dim)
        if view is not None and dim not in view.annotations:
            view.annotations.append(dim)
        return dim

    def add_undercut_callout(
        self,
        target: Any,
        spec: Any = "E 0.8x0.3",
        roughness: str | None = None,
        quantity: int | None = None,
        include_standard: bool = True,
        elbow_offset: tuple[float, float] = (15.0, -12.0),
        view: SheetView | None = None,
    ) -> UndercutCallout:
        """Add a DIN 509 relief undercut callout note to the sheet."""
        uc = UndercutCallout(
            target=target,
            spec=spec,
            roughness=roughness,
            quantity=quantity,
            include_standard=include_standard,
            elbow_offset=elbow_offset,
            view=view,
        )
        if uc not in self.annotations:
            self.annotations.append(uc)
        if view is not None and uc not in view.annotations:
            view.annotations.append(uc)
        return uc

    def add_welding_symbol(
        self,
        target: Any,
        weld_type: WeldType | str = WeldType.FILLET,
        size: str | float | None = "a5",
        length: str | float | None = None,
        pitch: str | float | None = None,
        all_around: bool = False,
        field_weld: bool = False,
        tail_text: str | None = None,
        arrow_side: bool = True,
        elbow_offset: tuple[float, float] = (16.0, -12.0),
        view: SheetView | None = None,
    ) -> WeldingSymbol:
        """Add an ISO 2553 welding annotation to the sheet."""
        ws = WeldingSymbol(
            target=target,
            weld_type=weld_type,
            size=size,
            length=length,
            pitch=pitch,
            all_around=all_around,
            field_weld=field_weld,
            tail_text=tail_text,
            arrow_side=arrow_side,
            elbow_offset=elbow_offset,
            view=view,
        )
        if ws not in self.annotations:
            self.annotations.append(ws)
        if view is not None and ws not in view.annotations:
            view.annotations.append(ws)
        return ws

    def lint(self) -> list[LintIssue]:
        """Inspect sheet layout, annotations, and margins for drawing defects."""
        return run_sheet_lint(self)

    def inspect_layout(self) -> dict[str, Any]:
        """Return a structured layout dictionary of canvas, views, title blocks, and annotations for AI and CI inspection."""
        drawable = [
            round(self.left_margin, 2),
            round(self.top_margin, 2),
            round(self.width_mm - self.right_margin, 2),
            round(self.height_mm - self.bottom_margin, 2),
        ]
        if self.template is not None:
            tb_bb = self.template.title_block_bbox(self)
            tb_bounds = (
                [round(tb_bb[0], 2), round(tb_bb[1], 2), round(tb_bb[2], 2), round(tb_bb[3], 2)]
                if (self.show_title_block or self.template.mode is TemplateMode.SHEET)
                else [0.0, 0.0, 0.0, 0.0]
            )
        else:
            tb_w = 180.0
            tb_h = 36.0
            tb_bounds = (
                [
                    round(self.width_mm - self.right_margin - tb_w, 2),
                    round(self.height_mm - self.bottom_margin - tb_h, 2),
                    round(self.width_mm - self.right_margin, 2),
                    round(self.height_mm - self.bottom_margin, 2),
                ]
                if self.show_title_block
                else [0.0, 0.0, 0.0, 0.0]
            )

        views_info = []
        for v in self.views:
            v_bounds = [
                round(v.min_x, 2),
                round(v.min_y, 2),
                round(v.max_x, 2),
                round(v.max_y, 2),
            ]
            vis_bounds = [round(x, 2) for x in v.get_visual_bounds()]
            views_info.append(
                {
                    "label": v.view_label or v.view_type.value.upper(),
                    "view_type": v.view_type.value,
                    "bounds": v_bounds,
                    "visual_bounds": vis_bounds,
                    "scale": round(v.scale, 4),
                    "center": (round(v.center_x, 2), round(v.center_y, 2)),
                    "annotations_count": len(v.annotations),
                }
            )

        mid_x = (drawable[0] + drawable[2]) / 2.0
        mid_y = (drawable[1] + drawable[3]) / 2.0
        quadrants = {
            "top-left": (drawable[0], drawable[1], mid_x, mid_y),
            "top-right": (mid_x, drawable[1], drawable[2], mid_y),
            "bottom-left": (drawable[0], mid_y, mid_x, drawable[3]),
            "bottom-right": (mid_x, mid_y, drawable[2], drawable[3]),
        }

        free_quads = []
        for q_name, (qx1, qy1, qx2, qy2) in quadrants.items():
            occupied = False
            if self.show_title_block and not (
                tb_bounds[2] <= qx1
                or tb_bounds[0] >= qx2
                or tb_bounds[3] <= qy1
                or tb_bounds[1] >= qy2
            ):
                occupied = True
            if not occupied:
                for v in self.views:
                    vb = v.get_visual_bounds()
                    if not (vb[2] <= qx1 or vb[0] >= qx2 or vb[3] <= qy1 or vb[1] >= qy2):
                        occupied = True
                        break
            if not occupied:
                free_quads.append(q_name)

        lint_res = self.lint()
        return {
            "sheet_size": (round(self.width_mm, 2), round(self.height_mm, 2)),
            "drawable_bounds": drawable,
            "title_block_bounds": tb_bounds,
            "views": views_info,
            "annotations_count": len(self.annotations),
            "free_quadrants": free_quads,
            "lint_issues_count": len(lint_res),
            "lint_issues": [
                {"code": i.code, "severity": i.severity, "message": i.message} for i in lint_res
            ],
        }

    def add_gdt_frame(
        self,
        position: tuple[float, float],
        characteristic: GDTCharacteristic,
        tolerance_value: str,
        datum_a: str | None = None,
        datum_b: str | None = None,
        datum_c: str | None = None,
    ) -> FeatureControlFrame:
        """Add a GD&T Feature Control Frame in sheet paper coordinates."""
        fcf = FeatureControlFrame(
            position=position,
            characteristic=characteristic,
            tolerance_value=tolerance_value,
            datum_a=datum_a,
            datum_b=datum_b,
            datum_c=datum_c,
        )
        if fcf not in self.annotations:
            self.annotations.append(fcf)
        return fcf

    def add_datum_symbol(
        self,
        target: tuple[float, float],
        label: str = "A",
        direction: str = "up",
    ) -> DatumFeatureSymbol:
        """Add an ISO datum feature identifier symbol."""
        sym = DatumFeatureSymbol(target=target, label=label, direction=direction)
        if sym not in self.annotations:
            self.annotations.append(sym)
        return sym

    def add_surface_finish(
        self,
        position: tuple[float, float],
        ra_value: str = "Ra 3.2",
        material_removal: MaterialRemoval = MaterialRemoval.REQUIRED,
        process: str | None = None,
    ) -> SurfaceFinishSymbol:
        """Add an ISO 1302 surface roughness / finish symbol."""
        sym = SurfaceFinishSymbol(
            position=position,
            ra_value=ra_value,
            material_removal=material_removal,
            process=process,
        )
        if sym not in self.annotations:
            self.annotations.append(sym)
        return sym

    def add_centerline(
        self,
        start: tuple[float, float],
        end: tuple[float, float],
        stroke_width: float = 0.25,
    ) -> Centerline:
        """Add an ISO dash-dot centerline between two sheet points."""
        cl = Centerline(start=start, end=end, stroke_width=stroke_width)
        if cl not in self.annotations:
            self.annotations.append(cl)
        return cl

    def add_centermark(
        self,
        center: tuple[float, float],
        size: float = 6.0,
    ) -> CenterMark:
        """Add an ISO center crosshair."""
        cm = CenterMark(center=center, size=size)
        if cm not in self.annotations:
            self.annotations.append(cm)
        return cm

    def add_bolt_circle(
        self,
        center: tuple[float, float],
        diameter: float,
        num_holes: int = 4,
        start_angle_deg: float = 0.0,
    ) -> BoltCircle:
        """Add a bolt pitch circle diameter (PCD) annotation."""
        bc = BoltCircle(
            center=center,
            diameter=diameter,
            num_holes=num_holes,
            start_angle_deg=start_angle_deg,
        )
        if bc not in self.annotations:
            self.annotations.append(bc)
        return bc

    def add_leader_note(
        self,
        target: tuple[float, float],
        lines: list[str] | str,
        elbow_offset: tuple[float, float] = (15.0, -12.0),
        shelf_length: float = 20.0,
        align_right: bool | None = None,
        terminator: str = "dot",
    ) -> LeaderNote:
        """Add a leader note with pointer dot/arrow, elbow, and horizontal text shelf."""
        line_list = [lines] if isinstance(lines, str) else list(lines)
        note = LeaderNote(
            target=target,
            lines=line_list,
            elbow_offset=elbow_offset,
            shelf_length=shelf_length,
            align_right=align_right,
            terminator=terminator,
        )
        if note not in self.annotations:
            self.annotations.append(note)
        return note

    add_leader = add_leader_note

    def add_hole_callout(
        self,
        center: tuple[float, float],
        diameter: float | None = None,
        depth: float | str | None = None,
        countersink_dia: float | None = None,
        countersink_angle: float = 90.0,
        counterbore_dia: float | None = None,
        counterbore_depth: float | None = None,
        quantity: int | None = None,
        tolerance: str | None = None,
        clearance_for: str | None = None,
        fit: str = "medium",
        elbow_offset: tuple[float, float] = (15.0, -12.0),
    ) -> HoleCallout:
        """Add a standard engineering hole callout in sheet paper coordinates."""
        hc = HoleCallout(
            center=center,
            diameter=diameter,
            depth=depth,
            countersink_dia=countersink_dia,
            countersink_angle=countersink_angle,
            counterbore_dia=counterbore_dia,
            counterbore_depth=counterbore_depth,
            quantity=quantity,
            tolerance=tolerance,
            clearance_for=clearance_for,
            fit=fit,
            elbow_offset=elbow_offset,
        )
        if hc not in self.annotations:
            self.annotations.append(hc)
        return hc

    def add_thread_callout(
        self,
        center: tuple[float, float],
        thread: str = "M5x0.8",
        depth: float | str | None = "THRU",
        class_fit: str | None = None,
        quantity: int | None = None,
        show_tap_drill: bool = False,
        elbow_offset: tuple[float, float] = (15.0, -12.0),
    ) -> ThreadCallout:
        """Add a standard engineering thread callout in sheet paper coordinates."""
        tc = ThreadCallout(
            center=center,
            thread=thread,
            depth=depth,
            class_fit=class_fit,
            quantity=quantity,
            show_tap_drill=show_tap_drill,
            elbow_offset=elbow_offset,
        )
        if tc not in self.annotations:
            self.annotations.append(tc)
        return tc

    def add_cosmetic_thread(
        self,
        center: tuple[float, float] | None = None,
        thread: str | Any | None = None,
        nominal_diameter: float | None = None,
        minor_diameter: float | None = None,
        thread_type: str = "internal",
        depth: float | None = None,
        start: tuple[float, float] | None = None,
        end: tuple[float, float] | None = None,
        view_mode: str | None = None,
    ) -> CosmeticThread:
        """Add an ISO 6410-1 cosmetic thread in sheet paper coordinates."""
        ct = CosmeticThread(
            thread=thread,
            nominal_diameter=nominal_diameter,
            minor_diameter=minor_diameter,
            thread_type=thread_type,
            depth=depth,
            center=center,
            start=start,
            end=end,
            view_mode=view_mode,
        )
        if ct not in self.annotations:
            self.annotations.append(ct)
        return ct

    def add_table(
        self,
        headers: list[str] | None = None,
        rows: list[list[Any]] | None = None,
        position: tuple[float, float] = (0.0, 0.0),
        col_widths: list[float] | None = None,
        title: str | None = None,
        **kwargs: Any,
    ) -> Table:
        """Add a tabular schedule to the sheet."""
        tbl = Table(
            headers=headers,
            rows=rows,
            position=position,
            col_widths=col_widths,
            title=title,
            sheet=self,
            **kwargs,
        )
        if tbl not in self.annotations:
            self.annotations.append(tbl)
        return tbl

    def add_raw_svg(
        self,
        content: str,
        position: tuple[float, float] = (0.0, 0.0),
        **kwargs: Any,
    ) -> RawSVG:
        """Add a raw SVG vector element to the sheet."""
        raw = RawSVG(content=content, position=position, sheet=self, **kwargs)
        if raw not in self.annotations:
            self.annotations.append(raw)
        return raw

    def add_balloon(
        self,
        item_no: int,
        target: tuple[float, float],
        balloon_center: tuple[float, float],
        radius: float = 4.5,
        terminator: str = "dot",
    ) -> BOMBalloon:
        """Add an ISO BOM balloon callout circle connected to component via leader."""
        balloon = BOMBalloon(
            item_no=item_no,
            target=target,
            balloon_center=balloon_center,
            radius=radius,
            terminator=terminator,
        )
        if balloon not in self.annotations:
            self.annotations.append(balloon)
        return balloon

    def add_section_cutting_line(
        self,
        points: Sequence[Any],
        label: str = "A",
        arrow_dir: str | tuple[float, float] = "up",
    ) -> SectionCuttingLine:
        """Add an ISO section cutting plane line."""
        cut = SectionCuttingLine(
            points=points,
            label=label,
            arrow_dir=arrow_dir,
        )
        if cut not in self.annotations:
            self.annotations.append(cut)
        return cut

    add_section_cut = add_section_cutting_line

    def render_border_and_grid(self) -> str:
        """Render ISO 5457 borders, centering marks, and alphanumeric grid zones."""
        if not self.show_border and not self.show_grid:
            return ""
        w = self.width_mm
        h = self.height_mm
        bx = self.left_margin
        by = self.top_margin
        bw = w - self.left_margin - self.right_margin
        bh = h - self.top_margin - self.bottom_margin

        num_cols = 8 if w > 350 else 6
        num_rows = 6 if h > 250 else 4
        col_w = bw / num_cols
        row_h = bh / num_rows

        grid_lines: list[str] = []
        labels: list[str] = []

        # Vertical grid ticks and column numbers
        for i in range(num_cols + 1):
            gx = bx + i * col_w
            grid_lines.append(
                f'<line x1="{gx:.2f}" y1="{by - 3.0:.2f}" x2="{gx:.2f}" y2="{by:.2f}" class="border-sub"/>'
            )
            grid_lines.append(
                f'<line x1="{gx:.2f}" y1="{by + bh:.2f}" x2="{gx:.2f}" y2="{by + bh + 3.0:.2f}" class="border-sub"/>'
            )
            if i < num_cols:
                zone_num = str(num_cols - i)
                labels.append(
                    f'<text x="{gx + col_w / 2:.2f}" y="{by - 1.0:.2f}" class="zone-text">{zone_num}</text>'
                )
                labels.append(
                    f'<text x="{gx + col_w / 2:.2f}" y="{by + bh + 4.5:.2f}" class="zone-text">{zone_num}</text>'
                )

        # Horizontal grid ticks and row letters
        row_letters = ["A", "B", "C", "D", "E", "F", "G", "H"]
        for j in range(num_rows + 1):
            gy = by + j * row_h
            grid_lines.append(
                f'<line x1="{bx - 3.0:.2f}" y1="{gy:.2f}" x2="{bx:.2f}" y2="{gy:.2f}" class="border-sub"/>'
            )
            grid_lines.append(
                f'<line x1="{bx + bw:.2f}" y1="{gy:.2f}" x2="{bx + bw + 3.0:.2f}" y2="{gy:.2f}" class="border-sub"/>'
            )
            if j < num_rows:
                zone_let = row_letters[j % len(row_letters)]
                labels.append(
                    f'<text x="{bx - 1.8:.2f}" y="{gy + row_h / 2 + 1.2:.2f}" class="zone-text">{zone_let}</text>'
                )
                labels.append(
                    f'<text x="{bx + bw + 1.8:.2f}" y="{gy + row_h / 2 + 1.2:.2f}" class="zone-text">{zone_let}</text>'
                )

        # Centering marks (ISO 5457 section 4.3)
        mid_x = bx + bw / 2.0
        mid_y = by + bh / 2.0
        cm_len = 5.0
        centering_marks = f"""
        <line x1="{mid_x:.2f}" y1="0" x2="{mid_x:.2f}" y2="{cm_len}" class="border-main" stroke-width="0.7"/>
        <line x1="{mid_x:.2f}" y1="{h - cm_len:.2f}" x2="{mid_x:.2f}" y2="{h:.2f}" class="border-main" stroke-width="0.7"/>
        <line x1="0" y1="{mid_y:.2f}" x2="{cm_len}" y2="{mid_y:.2f}" class="border-main" stroke-width="0.7"/>
        <line x1="{w - cm_len:.2f}" y1="{mid_y:.2f}" x2="{w:.2f}" y2="{mid_y:.2f}" class="border-main" stroke-width="0.7"/>
        """

        return f"""
        <rect x="0" y="0" width="{w}" height="{h}" class="sheet-bg"/>
        <rect x="0" y="0" width="{w}" height="{h}" class="blueprint-grid" fill="url(#techGrid)"/>
        <rect x="2" y="2" width="{w - 4}" height="{h - 4}" class="border-sub" stroke-width="0.25" fill="none"/>
        <rect x="{bx:.2f}" y="{by:.2f}" width="{bw:.2f}" height="{bh:.2f}" class="border-main" stroke-width="0.7" fill="none"/>
        {centering_marks}
        <g class="grid-ticks">{"".join(grid_lines)}</g>
        <g class="zone-labels">{"".join(labels)}</g>
        """

    def render_notes(self) -> str:
        """Render general notes block in bottom-left."""
        if not self.notes:
            return ""
        bx = self.left_margin + 5.0
        by = self.height_mm - self.bottom_margin - 30.0

        notes_svg: list[str] = [
            '<text x="0" y="0" class="tb-field-label" font-weight="bold">GENERAL NOTES:</text>'
        ]
        for i, note in enumerate(self.notes):
            notes_svg.append(
                f'<text x="0" y="{4.5 + i * 4.2:.2f}" class="notes-text">{note}</text>'
            )

        return f"""
        <g class="sheet-notes" transform="translate({bx:.2f}, {by:.2f})">
            {"".join(notes_svg)}
        </g>
        """

    def render_view_labels(self) -> str:
        """Render view titles and scale notes positioned cleanly below annotations."""
        out: list[str] = []
        for v in self.views:
            if v.view_label and v.scale_label:
                vx = v.center_x
                # Position label dynamically below any bottom annotations with clearance
                vy = max(
                    v.bottom_annotation_y + 8.0,
                    v.view_label_pos[1] if v.view_label_pos else v.max_y + 8.0,
                )
                line_w = max(len(v.view_label) * 2.8, 20.0)
                out.append(f"""
                <text x="{vx:.2f}" y="{vy:.2f}" class="view-title" text-anchor="middle" font-size="4.2" font-weight="bold">{v.view_label}</text>
                <text x="{vx:.2f}" y="{vy + 3.8:.2f}" class="view-scale" text-anchor="middle" font-size="2.8">{v.scale_label}</text>
                <line x1="{vx - line_w / 2:.2f}" y1="{vy + 1.0:.2f}" x2="{vx + line_w / 2:.2f}" y2="{vy + 1.0:.2f}" class="border-sub" stroke-width="0.3"/>
                """)
        return f'<g class="view-labels">{"".join(out)}</g>'

    def render_hatch_defs(self) -> str:
        """Render standard ISO 128 / ANSI hatch patterns in SVG defs."""
        patterns = [
            """<pattern id="sectionHatch" width="4" height="4" patternTransform="rotate(45 0 0)" patternUnits="userSpaceOnUse">
      <line x1="0" y1="0" x2="0" y2="4" stroke="var(--hatch-color)" stroke-width="0.35"/>
    </pattern>""",
            """<pattern id="hatch_steel" width="4" height="4" patternTransform="rotate(45 0 0)" patternUnits="userSpaceOnUse">
      <line x1="0" y1="0" x2="0" y2="4" stroke="var(--hatch-color)" stroke-width="0.35"/>
    </pattern>""",
            """<pattern id="hatch_aluminum" width="4" height="4" patternTransform="rotate(45 0 0)" patternUnits="userSpaceOnUse">
      <line x1="0" y1="0" x2="0" y2="4" stroke="var(--hatch-color)" stroke-width="0.35"/>
      <line x1="1.2" y1="0" x2="1.2" y2="4" stroke="var(--hatch-color)" stroke-width="0.35"/>
    </pattern>""",
            """<pattern id="hatch_brass" width="4" height="4" patternTransform="rotate(45 0 0)" patternUnits="userSpaceOnUse">
      <line x1="0" y1="0" x2="0" y2="4" stroke="var(--hatch-color)" stroke-width="0.35"/>
      <line x1="2" y1="0" x2="2" y2="4" stroke="var(--hatch-color)" stroke-width="0.35" stroke-dasharray="1.5,1.5"/>
    </pattern>""",
            """<pattern id="hatch_plastic" width="4" height="4" patternTransform="rotate(60 0 0)" patternUnits="userSpaceOnUse">
      <line x1="0" y1="0" x2="0" y2="4" stroke="var(--hatch-color)" stroke-width="0.35"/>
      <line x1="0" y1="0" x2="4" y2="0" stroke="var(--hatch-color)" stroke-width="0.35"/>
    </pattern>""",
            """<pattern id="hatch_rubber" width="4" height="4" patternUnits="userSpaceOnUse">
      <circle cx="2" cy="2" r="0.45" fill="var(--hatch-color)"/>
      <circle cx="0" cy="0" r="0.45" fill="var(--hatch-color)"/>
      <circle cx="4" cy="0" r="0.45" fill="var(--hatch-color)"/>
      <circle cx="0" cy="4" r="0.45" fill="var(--hatch-color)"/>
      <circle cx="4" cy="4" r="0.45" fill="var(--hatch-color)"/>
    </pattern>""",
        ]
        for v in self.views:
            h_id = v.hatch_id
            if h_id and not any(f'id="{h_id}"' in p for p in patterns):
                mat = v.hatch or "steel"
                pitch = v.hatch_pitch if v.hatch_pitch is not None else 4.0
                angle = v.hatch_angle if v.hatch_angle is not None else 45.0
                if mat in ("aluminum", "ansi38"):
                    p_svg = f"""<pattern id="{h_id}" width="{pitch:.2f}" height="{pitch:.2f}" patternTransform="rotate({angle:.1f} 0 0)" patternUnits="userSpaceOnUse">
      <line x1="0" y1="0" x2="0" y2="{pitch:.2f}" stroke="var(--hatch-color)" stroke-width="0.35"/>
      <line x1="{pitch * 0.3:.2f}" y1="0" x2="{pitch * 0.3:.2f}" y2="{pitch:.2f}" stroke="var(--hatch-color)" stroke-width="0.35"/>
    </pattern>"""
                elif mat in ("brass", "ansi32"):
                    p_svg = f"""<pattern id="{h_id}" width="{pitch:.2f}" height="{pitch:.2f}" patternTransform="rotate({angle:.1f} 0 0)" patternUnits="userSpaceOnUse">
      <line x1="0" y1="0" x2="0" y2="{pitch:.2f}" stroke="var(--hatch-color)" stroke-width="0.35"/>
      <line x1="{pitch * 0.5:.2f}" y1="0" x2="{pitch * 0.5:.2f}" y2="{pitch:.2f}" stroke="var(--hatch-color)" stroke-width="0.35" stroke-dasharray="1.5,1.5"/>
    </pattern>"""
                elif mat in ("plastic", "rubber"):
                    p_svg = f"""<pattern id="{h_id}" width="{pitch:.2f}" height="{pitch:.2f}" patternTransform="rotate({angle:.1f} 0 0)" patternUnits="userSpaceOnUse">
      <line x1="0" y1="0" x2="0" y2="{pitch:.2f}" stroke="var(--hatch-color)" stroke-width="0.35"/>
      <line x1="0" y1="0" x2="{pitch:.2f}" y2="0" stroke="var(--hatch-color)" stroke-width="0.35"/>
    </pattern>"""
                else:
                    p_svg = f"""<pattern id="{h_id}" width="{pitch:.2f}" height="{pitch:.2f}" patternTransform="rotate({angle:.1f} 0 0)" patternUnits="userSpaceOnUse">
      <line x1="0" y1="0" x2="0" y2="{pitch:.2f}" stroke="var(--hatch-color)" stroke-width="0.35"/>
    </pattern>"""
                patterns.append(p_svg)
        return "\n    ".join(patterns)

    def to_svg(self, theme: Theme | str = Theme.DARK_BLUEPRINT) -> str:
        """Render the complete drawing sheet to an SVG vector string."""
        if isinstance(theme, str):
            theme = (
                Theme.ISO_WHITE
                if theme.lower() in ("print", "white", "iso_white")
                else Theme.DARK_BLUEPRINT
            )
        w, h = self.width_mm, self.height_mm
        theme_class = "theme-iso-white" if theme == Theme.ISO_WHITE else "theme-dark-blueprint"

        view_elements = "".join([v.svg_content for v in self.views])

        # Annotation SVG rendering (dimensions, leaders, GD&T, tables, raw SVG, etc.)
        annotation_svgs = "".join([a.to_svg() for a in self.annotations])

        # Position BOM table (bottom-up above title block or top-right below revisions)
        if self.bom_position == "top_right":
            rev_h = 10.0 if self.revision_rows else 0.0
            bom_top_y = self.top_margin + rev_h + 2.0
        elif self.template is not None:
            tb_y = self.template.title_block_bbox(self)[1]
            bom_h = 5.5 + len(self.bom_items) * 5.2
            bom_top_y = tb_y - bom_h - 1.0
        else:
            extra_fields = self.title_info.extra_fields
            extra_rows = (
                (len(extra_fields) + min(3, len(extra_fields)) - 1) // min(3, len(extra_fields))
                if extra_fields
                else 0
            )
            tb_y = h - self.bottom_margin - 36.0 - extra_rows * 7.0
            bom_h = 5.5 + len(self.bom_items) * 5.2
            bom_top_y = tb_y - bom_h - 1.0

        template_defs = ""
        if self.template is None:
            border_svg = (
                self.render_border_and_grid() if (self.show_border or self.show_grid) else ""
            )
            tb_svg = (
                render_title_block_svg(self.title_info, w, h, self.right_margin, self.bottom_margin)
                if self.show_title_block and self.title_info
                else ""
            )
            rev_svg = (
                render_revision_table_svg(self.revision_rows, w, self.right_margin, self.top_margin)
                if self.show_title_block and self.revision_rows
                else ""
            )
        else:
            should_render_tpl = self.template.mode is TemplateMode.SHEET or self.show_title_block
            template_defs, template_body = (
                self.template.render_parts(self) if should_render_tpl else ("", "")
            )
            if self.template.mode is TemplateMode.SHEET:
                bg_rect = f'<rect x="0" y="0" width="{w}" height="{h}" class="sheet-bg"/>'
                grid_rect = (
                    f'\n        <rect x="0" y="0" width="{w}" height="{h}" class="blueprint-grid" fill="url(#techGrid)"/>'
                    if self.show_grid
                    else ""
                )
                border_svg = f"{bg_rect}{grid_rect}\n        {template_body}"
                tb_svg = ""
                show_rev = self.template.show_revision_table
                include_rev = bool(self.revision_rows) and (
                    (show_rev is True) or (show_rev is None and not self._revision_placeholder)
                )
                rev_svg = (
                    render_revision_table_svg(
                        self.revision_rows, w, self.right_margin, self.top_margin
                    )
                    if include_rev
                    else ""
                )
            else:
                border_svg = (
                    self.render_border_and_grid() if (self.show_border or self.show_grid) else ""
                )
                tb_svg = template_body if self.show_title_block else ""
                rev_svg = (
                    render_revision_table_svg(
                        self.revision_rows, w, self.right_margin, self.top_margin
                    )
                    if self.show_title_block and self.revision_rows
                    else ""
                )
        bom_svg = (
            render_bom_table_svg(self.bom_items, w, self.right_margin, bom_top_y)
            if self.bom_items
            else ""
        )
        notes_svg = self.render_notes() if self.show_notes else ""
        extra_defs = f"\n    {template_defs}" if template_defs else ""

        has_shaded = any(v.style is not ViewStyle.WIREFRAME for v in self.views)
        has_sheet_metal = any(
            v.view_type == ViewType.FLAT_PATTERN or v.flat_pattern is not None for v in self.views
        ) or any(
            isinstance(a, (BendLineAnnotation, PunchMarker, BendTable, PunchTable))
            for a in self.annotations
        )
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg"
     viewBox="0 0 {w} {h}"
     width="{w}mm"
     height="{h}mm"
     class="{theme_class}"
     id="sheet_{self.title_info.drawing_no}">
  <defs>
    <style type="text/css">
      {generate_theme_css(theme, include_shaded=has_shaded, include_sheet_metal=has_sheet_metal)}
    </style>
    <pattern id="techGrid" width="10" height="10" patternUnits="userSpaceOnUse">
      <path d="M 10 0 L 0 0 0 10" fill="none" stroke="var(--grid-color)" stroke-width="0.15"/>
      <circle cx="0" cy="0" r="0.3" fill="var(--grid-color)"/>
    </pattern>
    {self.render_hatch_defs()}{extra_defs}
  </defs>

  {border_svg}
  {tb_svg}
  {rev_svg}
  {bom_svg}
  {notes_svg}

  <g class="drawing-views">
    {view_elements}
  </g>

  {self.render_view_labels()}

  <g class="annotations">
    {annotation_svgs}
  </g>
</svg>
"""

    def export_svg(self, path: str, theme: Theme | str = Theme.DARK_BLUEPRINT) -> None:
        """Export sheet to an SVG file."""
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        svg = self.to_svg(theme=theme)
        with open(path, "w", encoding="utf-8") as f:
            f.write(svg)

    def export_pdf(self, path: str, theme: Theme | str = Theme.DARK_BLUEPRINT) -> None:
        """Export sheet to a vector PDF file."""
        from build123d_techdraw.renderers.pdf import PDFRenderer

        resolved_theme = (
            Theme.ISO_WHITE
            if (isinstance(theme, str) and theme.lower() in ("print", "white", "iso_white"))
            or theme == Theme.ISO_WHITE
            else Theme.DARK_BLUEPRINT
        )
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        PDFRenderer.render_sheets_to_pdf(
            [(self.width_mm, self.height_mm, self.to_svg(resolved_theme))], path, resolved_theme
        )

    def export_dxf(self, path: str, flat_pattern: bool = False, dxfversion: str = "R2010") -> None:
        """Export sheet to a multi-layer DXF CAD drawing. If flat_pattern=True, exports 1:1 unannotated CNC geometry."""
        from build123d_techdraw.renderers.dxf import DXFRenderer

        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        if flat_pattern:
            for v in self.views:
                if v.flat_pattern is not None:
                    DXFRenderer.export_flat_pattern_to_dxf(
                        v.flat_pattern, path, dxfversion=dxfversion
                    )
                    return

            unique_shapes: list[Any] = []
            for v in self.views:
                if v.shape is not None and v.shape not in unique_shapes:
                    unique_shapes.append(v.shape)

            if unique_shapes:
                shape_to_export = (
                    unique_shapes[0]
                    if len(unique_shapes) == 1
                    else bd.Compound(children=unique_shapes)
                )
                DXFRenderer.export_shape_to_dxf(shape_to_export, path, dxfversion=dxfversion)
            else:
                from ezdxf.filemanagement import new as ezdxf_new

                doc = ezdxf_new(dxfversion=dxfversion)
                doc.saveas(path)
        else:
            DXFRenderer.export_sheet_to_dxf(self, path, dxfversion=dxfversion)

    def export_html(
        self,
        filepath: str | os.PathLike[str],
        theme: Theme | str = Theme.DARK_BLUEPRINT,
        *,
        shape: Any | None = None,
        linear_deflection: float = 0.08,
        angular_deflection: float = 0.25,
        crease_angle_deg: float = 20.0,
        title: str | None = None,
        initial_layout: str = "split",
    ) -> None:
        """Export sheet to a self-contained interactive 3D-in-2D HTML5 blueprint."""
        from build123d_techdraw.renderers.html import export_interactive_html

        export_interactive_html(
            self,
            filepath,
            theme=theme,
            shape=shape,
            linear_deflection=linear_deflection,
            angular_deflection=angular_deflection,
            crease_angle_deg=crease_angle_deg,
            title=title,
            initial_layout=initial_layout,
        )
