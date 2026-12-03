"""Builder Mode context managers and algebraic view classes for build123d-techdraw."""

from __future__ import annotations

import math
import os
import types
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, Unpack

import build123d as bd

from build123d_techdraw.annotations.callouts import BOMBalloon
from build123d_techdraw.context import CURRENT_SHEET, CURRENT_VIEW
from build123d_techdraw.core.directive import SheetDirective
from build123d_techdraw.core.scale import calculate_auto_scale, find_closest_iso_scale
from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.core.template import SheetTemplate
from build123d_techdraw.core.title_block import BOMItem
from build123d_techdraw.core.view import (
    AlignSpec,
    SheetView,
    ViewType,
    _apply_align_to,
    project_aligned_section_to_view,
    project_auxiliary_view,
    project_detail_to_view,
    project_flat_pattern_to_view,
    project_half_section_to_view,
    project_offset_section_to_view,
    project_section_to_view,
    project_shape_to_view,
)
from build123d_techdraw.gpu.hlr import HLRMode
from build123d_techdraw.gpu.shading import PartColors, ShadingKwargs, ViewStyle
from build123d_techdraw.layout.multiview import (
    MultiviewLayout,
    add_assembly_bom_and_balloons,
    add_standard_multiview,
)
from build123d_techdraw.layout.sheet_metal import (
    SheetMetalLayout,
    add_sheet_metal_views,
)
from build123d_techdraw.layout.turned import TurnedLayout, add_turned_part_views


class ViewProjectionKwargs(ShadingKwargs, total=False):
    """Optional GPU shading and HLR keywords accepted by Builder/Algebraic view factories."""

    hlr: HLRMode
    hlr_resolution: int
    hlr_gpu_face_threshold: int


class BuildDrawing(DrawingSheet):
    """``DrawingSheet`` with title-block keyword arguments, for build123d Builder mode (``with``)."""

    def __init__(
        self,
        sheet_size: SheetSize | str | tuple[float, float] | None = None,
        custom_size: tuple[float, float] | None = None,
        title: str | None = None,
        drawing_number: str | None = None,
        drawing_no: str | None = None,
        drawing_title: str | None = None,
        subtitle: str | None = None,
        rev: str | None = None,
        author: str | None = None,
        material: str | None = None,
        finish: str | None = None,
        date: str | None = None,
        fields: dict[str, str] | None = None,
        left_margin: float = 15.0,
        margin: float = 8.0,
        template: SheetTemplate | str | os.PathLike[str] | None = None,
        **kwargs: Any,
    ):
        style = kwargs.pop("style", "iso")
        show_border = kwargs.pop("show_border", True)
        show_title_block = kwargs.pop("show_title_block", True)
        show_grid = kwargs.pop("show_grid", True)
        show_notes = kwargs.pop("show_notes", True)
        borderless = kwargs.pop("borderless", False)
        super().__init__(
            sheet_size=sheet_size,
            custom_size=custom_size,
            left_margin=left_margin,
            margin=margin,
            style=style,
            show_border=show_border,
            show_title_block=show_title_block,
            show_grid=show_grid,
            show_notes=show_notes,
            borderless=borderless,
            template=template,
        )
        effective_title = title or drawing_title
        effective_dwg_no = drawing_number or drawing_no
        if (
            any(
                v is not None
                for v in [
                    effective_title,
                    effective_dwg_no,
                    subtitle,
                    rev,
                    author,
                    material,
                    finish,
                    date,
                    fields,
                ]
            )
            or kwargs
        ):
            self.set_title_block(
                title=effective_title,
                drawing_no=effective_dwg_no,
                subtitle=subtitle,
                rev=rev,
                author=author,
                material=material,
                finish=finish,
                date=date,
                fields=fields,
                **kwargs,
            )


def _resolve_view_scale(
    shape: Any,
    view_type: ViewType,
    scale: float | str,
    sheet: DrawingSheet | None,
    enforce_iso_scale: bool = True,
) -> float:
    """Resolve view scale factor, snapping automatic scales to ISO 5455 ratios when requested."""
    if isinstance(scale, str) and scale.lower() == "auto":
        target_sheet = sheet or CURRENT_SHEET.get()
        if target_sheet is not None:
            avail_w = target_sheet.width_mm - target_sheet.left_margin - target_sheet.right_margin
            avail_h = (
                target_sheet.height_mm - target_sheet.top_margin - target_sheet.bottom_margin - 36.0
            )
        else:
            avail_w, avail_h = 397.0, 245.0

        try:
            bbox = shape.bounding_box()
            sx, sy, sz = float(bbox.size.X), float(bbox.size.Y), float(bbox.size.Z)
            if view_type in (ViewType.FRONT, ViewType.REAR):
                m_size = (sx, sz)
            elif view_type in (ViewType.TOP, ViewType.BOTTOM):
                m_size = (sx, sy)
            elif view_type in (ViewType.RIGHT, ViewType.LEFT):
                m_size = (sy, sz)
            else:
                iso_d = math.sqrt(sx * sx + sy * sy + sz * sz) * 0.75
                m_size = (iso_d, iso_d)
        except Exception:
            m_size = (100.0, 100.0)

        return calculate_auto_scale(
            m_size,
            (avail_w, avail_h),
            enforce_iso_scale=enforce_iso_scale,
        )

    raw_val = float(scale)
    return find_closest_iso_scale(raw_val) if enforce_iso_scale else raw_val


class View(SheetView):
    """General view class for orthographic, isometric, or section views."""

    @classmethod
    def _get_context(cls) -> SheetView | None:
        return CURRENT_VIEW.get()

    def __new__(
        cls,
        shape: Any,
        view_type: ViewType = ViewType.FRONT,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        show_hidden: bool = True,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
        **options: Unpack[ViewProjectionKwargs],
    ) -> View:
        calc_scale = _resolve_view_scale(
            shape=shape,
            view_type=view_type,
            scale=scale,
            sheet=sheet,
            enforce_iso_scale=enforce_iso_scale,
        )
        view = project_shape_to_view(
            shape=shape,
            view_type=view_type,
            center_x=center[0],
            center_y=center[1],
            scale=calc_scale,
            show_hidden=show_hidden,
            view_label=view_label,
            rotation_angle_deg=rotation_angle_deg,
            view_label_y=view_label_y,
            model_origin=model_origin,
            **options,
        )
        view.__class__ = cls
        view.shape = shape
        view.rotation_angle_deg = rotation_angle_deg
        view.enforce_iso_scale = enforce_iso_scale

        if align_to is not None:
            _apply_align_to(view, align_to)

        target_sheet = sheet or CURRENT_SHEET.get()
        if target_sheet is not None:
            target_sheet.add_view(view)

        return view  # type: ignore[return-value]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # Initialized via __new__
        pass


class BuildView(View):
    """Context manager and view builder for constructing a view in Builder mode."""

    def __new__(
        cls,
        shape: Any,
        view_type: ViewType = ViewType.FRONT,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = "auto",
        show_hidden: bool = True,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
        **options: Unpack[ViewProjectionKwargs],
    ) -> BuildView:
        return super().__new__(  # type: ignore[return-value]
            cls,
            shape=shape,
            view_type=view_type,
            center=center,
            scale=scale,
            show_hidden=show_hidden,
            view_label=view_label,
            rotation_angle_deg=rotation_angle_deg,
            view_label_y=view_label_y,
            model_origin=model_origin,
            sheet=sheet,
            align_to=align_to,
            enforce_iso_scale=enforce_iso_scale,
            **options,
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class FrontView(View):
    """Front orthographic projection view."""

    def __new__(
        cls,
        shape: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        show_hidden: bool = True,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
        **options: Unpack[ViewProjectionKwargs],
    ) -> FrontView:
        return super().__new__(  # type: ignore[return-value]
            cls,
            shape=shape,
            view_type=ViewType.FRONT,
            center=center,
            scale=scale,
            show_hidden=show_hidden,
            view_label=view_label,
            rotation_angle_deg=rotation_angle_deg,
            view_label_y=view_label_y,
            model_origin=model_origin,
            sheet=sheet,
            align_to=align_to,
            enforce_iso_scale=enforce_iso_scale,
            **options,
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class TopView(View):
    """Top orthographic projection view."""

    def __new__(
        cls,
        shape: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        show_hidden: bool = True,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
        **options: Unpack[ViewProjectionKwargs],
    ) -> TopView:
        return super().__new__(  # type: ignore[return-value]
            cls,
            shape=shape,
            view_type=ViewType.TOP,
            center=center,
            scale=scale,
            show_hidden=show_hidden,
            view_label=view_label,
            rotation_angle_deg=rotation_angle_deg,
            view_label_y=view_label_y,
            model_origin=model_origin,
            sheet=sheet,
            align_to=align_to,
            enforce_iso_scale=enforce_iso_scale,
            **options,
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class RightView(View):
    """Right orthographic projection view."""

    def __new__(
        cls,
        shape: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        show_hidden: bool = True,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
        **options: Unpack[ViewProjectionKwargs],
    ) -> RightView:
        return super().__new__(  # type: ignore[return-value]
            cls,
            shape=shape,
            view_type=ViewType.RIGHT,
            center=center,
            scale=scale,
            show_hidden=show_hidden,
            view_label=view_label,
            rotation_angle_deg=rotation_angle_deg,
            view_label_y=view_label_y,
            model_origin=model_origin,
            sheet=sheet,
            align_to=align_to,
            enforce_iso_scale=enforce_iso_scale,
            **options,
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class LeftView(View):
    """Left orthographic projection view."""

    def __new__(
        cls,
        shape: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        show_hidden: bool = True,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
        **options: Unpack[ViewProjectionKwargs],
    ) -> LeftView:
        return super().__new__(  # type: ignore[return-value]
            cls,
            shape=shape,
            view_type=ViewType.LEFT,
            center=center,
            scale=scale,
            show_hidden=show_hidden,
            view_label=view_label,
            rotation_angle_deg=rotation_angle_deg,
            view_label_y=view_label_y,
            model_origin=model_origin,
            sheet=sheet,
            align_to=align_to,
            enforce_iso_scale=enforce_iso_scale,
            **options,
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class BottomView(View):
    """Bottom orthographic projection view."""

    def __new__(
        cls,
        shape: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        show_hidden: bool = True,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
        **options: Unpack[ViewProjectionKwargs],
    ) -> BottomView:
        return super().__new__(  # type: ignore[return-value]
            cls,
            shape=shape,
            view_type=ViewType.BOTTOM,
            center=center,
            scale=scale,
            show_hidden=show_hidden,
            view_label=view_label,
            rotation_angle_deg=rotation_angle_deg,
            view_label_y=view_label_y,
            model_origin=model_origin,
            sheet=sheet,
            align_to=align_to,
            enforce_iso_scale=enforce_iso_scale,
            **options,
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class RearView(View):
    """Rear orthographic projection view."""

    def __new__(
        cls,
        shape: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        show_hidden: bool = True,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
        **options: Unpack[ViewProjectionKwargs],
    ) -> RearView:
        return super().__new__(  # type: ignore[return-value]
            cls,
            shape=shape,
            view_type=ViewType.REAR,
            center=center,
            scale=scale,
            show_hidden=show_hidden,
            view_label=view_label,
            rotation_angle_deg=rotation_angle_deg,
            view_label_y=view_label_y,
            model_origin=model_origin,
            sheet=sheet,
            align_to=align_to,
            enforce_iso_scale=enforce_iso_scale,
            **options,
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class IsometricView(View):
    """3D isometric axonometric projection view."""

    def __new__(
        cls,
        shape: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        show_hidden: bool = False,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
        **options: Unpack[ViewProjectionKwargs],
    ) -> IsometricView:
        return super().__new__(  # type: ignore[return-value]
            cls,
            shape=shape,
            view_type=ViewType.ISOMETRIC,
            center=center,
            scale=scale,
            show_hidden=show_hidden,
            view_label=view_label,
            rotation_angle_deg=rotation_angle_deg,
            view_label_y=view_label_y,
            model_origin=model_origin,
            sheet=sheet,
            align_to=align_to,
            enforce_iso_scale=enforce_iso_scale,
            **options,
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


def _finalize_section_view(
    cls: type[View],
    view: SheetView,
    shape: Any,
    enforce_iso_scale: bool,
    align_to: Any,
    sheet: DrawingSheet | None,
) -> Any:
    view.__class__ = cls
    view.shape = shape
    view.enforce_iso_scale = enforce_iso_scale
    if align_to is not None:
        _apply_align_to(view, align_to)
    target_sheet = sheet or CURRENT_SHEET.get()
    if target_sheet is not None:
        target_sheet.add_view(view)
    return view


class SectionView(View):
    """2D planar section cut slice with engineering hatching."""

    def __new__(
        cls,
        shape: Any,
        cutting_plane: bd.Plane,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        view_label: str = "SECTION A-A",
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        show_background: bool = True,
        enforce_iso_scale: bool = True,
        hatch: str = "steel",
        hatch_pitch: float = 4.0,
        hatch_angle: float = 45.0,
    ) -> SectionView:
        calc_scale = _resolve_view_scale(
            shape=shape,
            view_type=ViewType.SECTION,
            scale=scale,
            sheet=sheet,
            enforce_iso_scale=enforce_iso_scale,
        )
        view = project_section_to_view(
            shape=shape,
            cutting_plane=cutting_plane,
            center_x=center[0],
            center_y=center[1],
            scale=calc_scale,
            view_label=view_label,
            view_label_y=view_label_y,
            model_origin=model_origin,
            show_background=show_background,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
        )
        return _finalize_section_view(  # type: ignore[no-any-return]
            cls, view, shape, enforce_iso_scale, align_to, sheet
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class HalfSectionView(View):
    """ISO 128-3 half-section view (one half sectioned & hatched, opposite half external)."""

    def __new__(
        cls,
        shape: Any,
        cutting_plane: bd.Plane,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        section_half: str = "top",
        view_label: str | None = "HALF SECTION",
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        show_background: bool = True,
        enforce_iso_scale: bool = True,
        hatch: str = "steel",
        hatch_pitch: float = 4.0,
        hatch_angle: float = 45.0,
    ) -> HalfSectionView:
        calc_scale = _resolve_view_scale(
            shape=shape,
            view_type=ViewType.SECTION,
            scale=scale,
            sheet=sheet,
            enforce_iso_scale=enforce_iso_scale,
        )
        view = project_half_section_to_view(
            shape=shape,
            cutting_plane=cutting_plane,
            center_x=center[0],
            center_y=center[1],
            scale=calc_scale,
            section_half=section_half,
            view_label=view_label,
            view_label_y=view_label_y,
            model_origin=model_origin,
            show_background=show_background,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
        )
        return _finalize_section_view(  # type: ignore[no-any-return]
            cls, view, shape, enforce_iso_scale, align_to, sheet
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class OffsetSectionView(View):
    """2D stepped/offset section cut along a multi-jog cutting path."""

    def __new__(
        cls,
        shape: Any,
        base_plane: bd.Plane,
        points: Sequence[Any],
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        view_label: str = "SECTION A-A",
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        show_background: bool = True,
        show_jog_lines: bool = False,
        enforce_iso_scale: bool = True,
        hatch: str = "steel",
        hatch_pitch: float = 4.0,
        hatch_angle: float = 45.0,
    ) -> OffsetSectionView:
        calc_scale = _resolve_view_scale(
            shape=shape,
            view_type=ViewType.SECTION,
            scale=scale,
            sheet=sheet,
            enforce_iso_scale=enforce_iso_scale,
        )
        view = project_offset_section_to_view(
            shape=shape,
            base_plane=base_plane,
            points=points,
            center_x=center[0],
            center_y=center[1],
            scale=calc_scale,
            view_label=view_label,
            view_label_y=view_label_y,
            model_origin=model_origin,
            show_background=show_background,
            show_jog_lines=show_jog_lines,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
        )
        return _finalize_section_view(  # type: ignore[no-any-return]
            cls, view, shape, enforce_iso_scale, align_to, sheet
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class AlignedSectionView(View):
    """2D aligned/revolved section cut unfolding angled legs onto a flat plane."""

    def __new__(
        cls,
        shape: Any,
        base_plane: bd.Plane,
        points: Sequence[Any],
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        view_label: str = "SECTION A-A",
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        show_background: bool = True,
        show_jog_lines: bool = False,
        enforce_iso_scale: bool = True,
        hatch: str = "steel",
        hatch_pitch: float = 4.0,
        hatch_angle: float = 45.0,
    ) -> AlignedSectionView:
        calc_scale = _resolve_view_scale(
            shape=shape,
            view_type=ViewType.SECTION,
            scale=scale,
            sheet=sheet,
            enforce_iso_scale=enforce_iso_scale,
        )
        view = project_aligned_section_to_view(
            shape=shape,
            base_plane=base_plane,
            points=points,
            center_x=center[0],
            center_y=center[1],
            scale=calc_scale,
            view_label=view_label,
            view_label_y=view_label_y,
            model_origin=model_origin,
            show_background=show_background,
            show_jog_lines=show_jog_lines,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
        )
        return _finalize_section_view(  # type: ignore[no-any-return]
            cls, view, shape, enforce_iso_scale, align_to, sheet
        )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class DetailView(View):
    """Magnified circular or rectangular detail view."""

    def __new__(
        cls,
        parent_view: SheetView,
        region_center: Any = None,
        focus_target: Any = None,
        radius: float = 12.0,
        scale: float | str = 2.0,
        label: str | None = None,
        center: tuple[float, float] = (150.0, 150.0),
        shape: str = "circle",
        view_label: str | None = None,
        label_letter: str = "A",
        view_label_y: float | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
    ) -> DetailView:
        target = region_center if region_center is not None else focus_target
        eff_letter = label if label is not None else label_letter
        eff_label = view_label if view_label is not None else f"DETAIL {eff_letter}"
        raw_scale = 2.0 if scale == "auto" else float(scale)
        calc_scale = find_closest_iso_scale(raw_scale) if enforce_iso_scale else raw_scale
        view = project_detail_to_view(
            parent_view=parent_view,
            focus_target=target,
            radius=radius,
            scale=calc_scale,
            center_x=center[0],
            center_y=center[1],
            view_label=eff_label,
            label_letter=eff_letter,
            view_label_y=view_label_y,
            shape=shape,
            region_center=region_center,
            label=label,
        )
        view.__class__ = cls
        view.enforce_iso_scale = enforce_iso_scale
        if align_to is not None:
            _apply_align_to(view, align_to)

        target_sheet = sheet or parent_view.sheet or CURRENT_SHEET.get()
        if target_sheet is not None and view not in target_sheet.views:
            target_sheet.add_view(view)

        return view  # type: ignore[return-value]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class BreakView(View):
    """Orthographic projection view with one or more broken spans."""

    def __new__(
        cls,
        shape: Any,
        interval: tuple[float, float],
        axis: str = "X",
        style: str = "zigzag",
        gap: float = 10.0,
        view_type: ViewType = ViewType.FRONT,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        show_hidden: bool = True,
        view_label: str | None = None,
        rotation_angle_deg: float = 0.0,
        view_label_y: float | None = None,
        model_origin: tuple[float, float] | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
        *,
        hlr: HLRMode = "exact",
        hlr_resolution: int = 2048,
        hlr_gpu_face_threshold: int = 250,
        gpu: bool | None = None,
    ) -> BreakView:
        view = super().__new__(
            cls,
            shape=shape,
            view_type=view_type,
            center=center,
            scale=scale,
            show_hidden=show_hidden,
            view_label=view_label,
            rotation_angle_deg=rotation_angle_deg,
            view_label_y=view_label_y,
            model_origin=model_origin,
            sheet=sheet,
            align_to=align_to,
            enforce_iso_scale=enforce_iso_scale,
            hlr=hlr,
            hlr_resolution=hlr_resolution,
            hlr_gpu_face_threshold=hlr_gpu_face_threshold,
            gpu=gpu,
        )
        view.add_break(interval=interval, axis=axis, style=style, gap=gap)
        return view  # type: ignore[return-value]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class AuxiliaryView(View):
    """Auxiliary projection view normal to an inclined face."""

    def __new__(
        cls,
        shape: Any,
        face: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        show_hidden: bool = True,
        view_label: str = "AUXILIARY VIEW",
        view_label_y: float | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
    ) -> AuxiliaryView:
        calc_scale = _resolve_view_scale(
            shape=shape,
            view_type=ViewType.AUXILIARY,
            scale=scale,
            sheet=sheet,
            enforce_iso_scale=enforce_iso_scale,
        )
        view = project_auxiliary_view(
            shape=shape,
            face=face,
            center_x=center[0],
            center_y=center[1],
            scale=calc_scale,
            show_hidden=show_hidden,
            view_label=view_label,
            view_label_y=view_label_y,
        )
        view.__class__ = cls
        view.enforce_iso_scale = enforce_iso_scale
        if align_to is not None:
            _apply_align_to(view, align_to)

        target_sheet = sheet or CURRENT_SHEET.get()
        if target_sheet is not None and view not in target_sheet.views:
            target_sheet.add_view(view)

        return view  # type: ignore[return-value]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class StandardMultiview(MultiviewLayout):
    """Generates standard multiview layout; supports both Builder and Algebraic modes."""

    def __new__(
        cls,
        shape: bd.Solid | bd.Compound | Any,
        sheet: DrawingSheet | None = None,
        views: list[ViewType] | None = None,
        layout: str = "first_angle",
        scale: float | str = "auto",
        spacing: float = 25.0,
        center: tuple[float, float] | None = None,
        show_hidden: bool = False,
        show_labels: bool = True,
        show_scale_label: bool = False,
        auto_dimensions: bool | str = False,
        infer_threads: bool = False,
        auto_centerlines: bool = False,
        enforce_iso_scale: bool = True,
        parallel: bool | Literal["auto"] = "auto",
        max_workers: int | None = None,
        iso_style: ViewStyle | str = ViewStyle.WIREFRAME,
        shading_dpi: int = 300,
        color_by_part: bool = False,
        part_colors: PartColors | None = None,
        ssao: bool = True,
        gpu: bool | None = None,
    ) -> StandardMultiview:
        target_sheet = sheet or CURRENT_SHEET.get()
        created_detached = False
        if target_sheet is None:
            target_sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
            created_detached = True

        mv = add_standard_multiview(
            sheet=target_sheet,
            shape=shape,
            views=views,
            layout=layout,
            scale=scale,
            spacing=spacing,
            center=center,
            show_hidden=show_hidden,
            show_labels=show_labels,
            show_scale_label=show_scale_label,
            auto_dimensions=auto_dimensions,
            infer_threads=infer_threads,
            auto_centerlines=auto_centerlines,
            enforce_iso_scale=enforce_iso_scale,
            parallel=parallel,
            max_workers=max_workers,
            iso_style=iso_style,
            shading_dpi=shading_dpi,
            color_by_part=color_by_part,
            part_colors=part_colors,
            ssao=ssao,
            gpu=gpu,
        )
        mv.__class__ = cls
        if created_detached:
            for v in mv.views.values():
                v.sheet = None
            mv.sheet = None  # type: ignore[assignment]
        return mv  # type: ignore[return-value]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    def __enter__(self) -> StandardMultiview:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: types.TracebackType | None,
    ) -> None:
        pass


class TurnedPartLayout(TurnedLayout):
    """Generates ISO turned/shaft drafting layout; supports both Builder and Algebraic modes."""

    def __new__(
        cls,
        shape: bd.Solid | bd.Compound | Any,
        sheet: DrawingSheet | None = None,
        section_mode: str = "auto",
        section_half: str = "top",
        include_end_view: bool | str = "auto",
        scale: float | str = "auto",
        spacing: float = 42.0,
        center: tuple[float, float] | None = None,
        show_labels: bool = True,
        show_hidden: bool = False,
        auto_dimensions: bool = True,
        half_diameters: bool = True,
        tolerance: str | None = None,
        hatch: str = "steel",
        hatch_pitch: float = 4.0,
        hatch_angle: float = 45.0,
        enforce_iso_scale: bool = True,
    ) -> TurnedPartLayout:
        target_sheet = sheet or CURRENT_SHEET.get()
        created_detached = False
        if target_sheet is None:
            target_sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
            created_detached = True

        tl = add_turned_part_views(
            sheet=target_sheet,
            shape=shape,
            section_mode=section_mode,
            section_half=section_half,
            include_end_view=include_end_view,
            scale=scale,
            spacing=spacing,
            center=center,
            show_labels=show_labels,
            show_hidden=show_hidden,
            auto_dimensions=auto_dimensions,
            half_diameters=half_diameters,
            tolerance=tolerance,
            hatch=hatch,
            hatch_pitch=hatch_pitch,
            hatch_angle=hatch_angle,
            enforce_iso_scale=enforce_iso_scale,
        )
        tl.__class__ = cls
        if created_detached:
            for v in tl.views.values():
                v.sheet = None
            tl.sheet = None  # type: ignore[assignment]
        return tl  # type: ignore[return-value]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    def __enter__(self) -> TurnedPartLayout:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: types.TracebackType | None,
    ) -> None:
        pass


@dataclass
class TitleBlock(SheetDirective):
    """Configures title block metadata in Builder or Algebraic mode."""

    title: str | None = None
    drawing_number: str | None = None
    drawing_no: str | None = None
    drawing_title: str | None = None
    subtitle: str | None = None
    sheet_no: str | None = None
    sheet_num: int | None = None
    num_sheets: int | None = None
    total_sheets: str | int | None = None
    scale: str | None = None
    rev: str | None = None
    date: str | None = None
    material: str | None = None
    finish: str | None = None
    author: str | None = None
    project: str | None = None
    status: str | None = None
    units: str | None = None
    third_angle: bool | None = None
    fields: dict[str, str] | None = None
    template: SheetTemplate | str | os.PathLike[str] | None = None

    def __post_init__(self) -> None:
        ctx = CURRENT_SHEET.get()
        if ctx is not None:
            self._apply_to_sheet(ctx)

    def _apply_to_sheet(self, sheet: DrawingSheet) -> None:
        if self.template is not None:
            sheet.set_template(self.template)
        sheet.set_title_block(
            title=self.title,
            drawing_number=self.drawing_number,
            drawing_title=self.drawing_title,
            drawing_no=self.drawing_no,
            subtitle=self.subtitle,
            sheet_no=self.sheet_no,
            sheet_num=self.sheet_num,
            num_sheets=self.num_sheets,
            total_sheets=self.total_sheets,
            scale=self.scale,
            rev=self.rev,
            date=self.date,
            material=self.material,
            finish=self.finish,
            author=self.author,
            project=self.project,
            status=self.status,
            units=self.units,
            third_angle=self.third_angle,
            fields=self.fields,
        )


@dataclass
class GeneralNotes(SheetDirective):
    """Configures general drawing notes in Builder or Algebraic mode."""

    notes: list[str]

    def __post_init__(self) -> None:
        ctx = CURRENT_SHEET.get()
        if ctx is not None:
            self._apply_to_sheet(ctx)

    def _apply_to_sheet(self, sheet: DrawingSheet) -> None:
        sheet.set_notes(self.notes)


@dataclass
class Revision(SheetDirective):
    """Appends a revision history row in Builder or Algebraic mode."""

    rev: str
    description: str
    date: str | None = None
    approved_by: str = "APPROVED"

    def __post_init__(self) -> None:
        ctx = CURRENT_SHEET.get()
        if ctx is not None:
            self._apply_to_sheet(ctx)

    def _apply_to_sheet(self, sheet: DrawingSheet) -> None:
        sheet.add_revision(
            rev=self.rev,
            description=self.description,
            date=self.date or sheet.title_info.date,
            approved_by=self.approved_by,
        )


class AssemblyBOM(SheetDirective):
    """Generates BOM table and leader balloons in Builder or Algebraic mode."""

    def __init__(
        self,
        assembly: bd.Compound | Any,
        target_view: SheetView | None = None,
        balloon_distance: float = 30.0,
        sheet: DrawingSheet | None = None,
    ):
        self.assembly = assembly
        self.target_view = target_view
        self.balloon_distance = balloon_distance
        self.bom_items: list[BOMItem] = []
        self.balloons: list[BOMBalloon] = []

        target_sheet = sheet or CURRENT_SHEET.get()
        if target_sheet is not None and target_view is not None:
            self._apply_to_sheet(target_sheet)

    def _apply_to_sheet(self, sheet: DrawingSheet) -> None:
        if self.target_view is not None:
            items, balloons = add_assembly_bom_and_balloons(
                sheet=sheet,
                assembly=self.assembly,
                target_view=self.target_view,
                balloon_distance=self.balloon_distance,
            )
            self.bom_items = items
            self.balloons = balloons


class FlatPatternView(View):
    """Unfolded 2D sheet metal flat pattern view; supports Builder and Algebraic modes."""

    def __new__(
        cls,
        shape: Any,
        center: tuple[float, float] = (150.0, 150.0),
        scale: float | str = 1.0,
        *,
        k_factor: float | str = "din6935",
        thickness: float | None = None,
        base_face: bd.Face | None = None,
        recognize_punches: bool = True,
        align_longest_horizontal: bool = True,
        annotate_bends: bool = True,
        annotate_punches: bool = True,
        show_bend_extents: bool = False,
        label_mode: Literal["auto", "inline", "leader"] = "auto",
        view_label: str = "FLAT PATTERN",
        view_label_y: float | None = None,
        sheet: DrawingSheet | None = None,
        align_to: AlignSpec | None = None,
        enforce_iso_scale: bool = True,
    ) -> FlatPatternView:
        is_auto = isinstance(scale, str) and scale.lower() == "auto"
        init_scale = (
            1.0
            if is_auto
            else (find_closest_iso_scale(float(scale)) if enforce_iso_scale else float(scale))
        )
        view = project_flat_pattern_to_view(
            shape=shape,
            center_x=center[0],
            center_y=center[1],
            scale=init_scale,
            k_factor=k_factor,
            thickness=thickness,
            base_face=base_face,
            recognize_punches=recognize_punches,
            align_longest_horizontal=align_longest_horizontal,
            view_label=view_label,
            view_label_y=view_label_y,
        )
        if is_auto:
            target_for_scale = sheet or CURRENT_SHEET.get()
            if target_for_scale is not None:
                avail_w = (
                    target_for_scale.width_mm
                    - target_for_scale.left_margin
                    - target_for_scale.right_margin
                )
                avail_h = (
                    target_for_scale.height_mm
                    - target_for_scale.top_margin
                    - target_for_scale.bottom_margin
                    - 36.0
                )
            else:
                avail_w, avail_h = 397.0, 245.0
            fp = view.flat_pattern
            bw = fp.blank_width if fp is not None else view.width
            bh = fp.blank_height if fp is not None else view.height
            auto_sc = calculate_auto_scale(
                (max(bw, 1.0), max(bh, 1.0)),
                (avail_w, avail_h),
                enforce_iso_scale=enforce_iso_scale,
            )
            view.scale_to(auto_sc)

        view.__class__ = cls
        view.enforce_iso_scale = enforce_iso_scale
        if align_to is not None:
            _apply_align_to(view, align_to)

        target_sheet = sheet or CURRENT_SHEET.get()
        if target_sheet is not None and view not in target_sheet.views:
            target_sheet.add_view(view)

        if annotate_punches:
            view.add_punch_markers()
        if annotate_bends:
            view.add_bend_annotations(show_bend_extents=show_bend_extents, label_mode=label_mode)

        return view  # type: ignore[return-value]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass


class FlatPatternLayout(SheetMetalLayout):
    """Turnkey sheet metal layout (flat pattern, 3D iso, bend & punch schedules); Builder & Algebraic."""

    def __new__(
        cls,
        shape: Any,
        sheet: DrawingSheet | None = None,
        *,
        k_factor: float | str = "din6935",
        thickness: float | None = None,
        base_face: bd.Face | None = None,
        scale: float | str = "auto",
        enforce_iso_scale: bool = True,
        include_formed_iso: bool = True,
        include_bend_annotations: bool = True,
        include_bend_extents: bool = False,
        include_bend_table: bool = True,
        include_punch_markers: bool = True,
        include_punch_table: bool = True,
        punch_table_grouped: bool = True,
        auto_dimensions: bool = True,
        label_mode: Literal["auto", "inline", "leader"] = "auto",
        flat_view_label: str = "FLAT PATTERN",
        iso_view_label: str = "FORMED ISOMETRIC",
        tolerance: str | None = None,
    ) -> FlatPatternLayout:
        target_sheet = sheet or CURRENT_SHEET.get()
        created_detached = False
        if target_sheet is None:
            target_sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
            created_detached = True

        sm = add_sheet_metal_views(
            sheet=target_sheet,
            shape=shape,
            k_factor=k_factor,
            thickness=thickness,
            base_face=base_face,
            scale=scale,
            enforce_iso_scale=enforce_iso_scale,
            include_formed_iso=include_formed_iso,
            include_bend_annotations=include_bend_annotations,
            include_bend_extents=include_bend_extents,
            include_bend_table=include_bend_table,
            include_punch_markers=include_punch_markers,
            include_punch_table=include_punch_table,
            punch_table_grouped=punch_table_grouped,
            auto_dimensions=auto_dimensions,
            label_mode=label_mode,
            flat_view_label=flat_view_label,
            iso_view_label=iso_view_label,
            tolerance=tolerance,
        )
        sm.__class__ = cls
        if created_detached:
            for v in sm.views.values():
                v.sheet = None
            if sm.bend_table is not None:
                sm.bend_table.sheet = None
            if sm.punch_table is not None:
                sm.punch_table.sheet = None
            sm.sheet = None  # type: ignore[assignment]
        return sm  # type: ignore[return-value]

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        pass

    def __enter__(self) -> FlatPatternLayout:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: types.TracebackType | None,
    ) -> None:
        pass
