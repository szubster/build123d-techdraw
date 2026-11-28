"""build123d-techdraw: 2D technical drawing and blueprint engine for build123d."""

from build123d_techdraw.annotations.anchors import (
    Anchor,
    AnchorDirection,
    Direction,
    SemanticFingerprint,
)
from build123d_techdraw.annotations.base import Annotation
from build123d_techdraw.annotations.callouts import (
    BOMBalloon,
    ChamferCallout,
    HoleCallout,
    LeaderNote,
    SectionCuttingLine,
    StepBadge,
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
    BaselineDimensionGroup,
    ChainDimensionGroup,
    DiameterDimension,
    DimensionType,
    HalfDiameterDimension,
    LinearDimension,
    OrdinateDimension,
    OrdinateDimensionGroup,
    OrdinateDimensionSet,
    RadialDimension,
    Tolerance,
    format_dimension_value,
)
from build123d_techdraw.annotations.gdt import (
    DatumFeature,
    DatumFeatureSymbol,
    FeatureControlFrame,
    GDTCharacteristic,
)
from build123d_techdraw.annotations.surface import (
    MaterialRemoval,
    SurfaceFinish,
    SurfaceFinishSymbol,
)
from build123d_techdraw.annotations.symbols import render_projection_cone_svg
from build123d_techdraw.annotations.tables import Card, RawSVG, Schedule, Table, TextBox
from build123d_techdraw.annotations.threads import (
    CosmeticThread,
    ThreadSpec,
    auto_cosmetic_threads,
    find_threads_by_tap_drill,
    get_clearance_hole,
    get_tap_drill,
    get_thread_spec,
    list_standard_threads,
)
from build123d_techdraw.annotations.undercuts import (
    DIN509Spec,
    get_din509_spec,
    list_din509_undercuts,
    match_din509_undercut,
    recommend_din509_undercut,
)
from build123d_techdraw.builder import (
    AlignedSectionView,
    AssemblyBOM,
    AuxiliaryView,
    BottomView,
    BreakView,
    BuildDrawing,
    BuildView,
    DetailView,
    FrontView,
    GeneralNotes,
    HalfSectionView,
    IsometricView,
    LeftView,
    OffsetSectionView,
    RearView,
    Revision,
    RightView,
    SectionView,
    StandardMultiview,
    TitleBlock,
    TopView,
    TurnedPartLayout,
    View,
)
from build123d_techdraw.core.booklet import DrawingBooklet
from build123d_techdraw.core.directive import SheetDirective
from build123d_techdraw.core.part_info import PartInfo, get_part_info, set_part_info
from build123d_techdraw.core.scale import (
    calculate_auto_scale,
    find_closest_iso_scale,
    format_iso_ratio,
    format_iso_scale,
)
from build123d_techdraw.core.sheet import DrawingSheet, SheetSize
from build123d_techdraw.core.title_block import BOMItem, RevisionEntry, TitleBlockInfo
from build123d_techdraw.core.view import SheetView, ViewType, project_shape_to_svg_fragment
from build123d_techdraw.gpu.hlr import (
    GPUHLRResult,
    GPUHLRStats,
    HLRMode,
    project_shape_gpu_hlr,
)
from build123d_techdraw.gpu.runtime import gpu_info, is_gpu_available, is_gpu_enabled
from build123d_techdraw.gpu.shading import ViewStyle
from build123d_techdraw.layout.linter import LintIssue, run_sheet_lint
from build123d_techdraw.layout.multiview import (
    MultiviewLayout,
    add_assembly_bom_and_balloons,
    add_standard_multiview,
    generate_assembly_bom,
)
from build123d_techdraw.layout.turned import (
    TurnedLayout,
    add_turned_part_views,
    auto_dimension_turned_view,
)
from build123d_techdraw.recognizers.features import (
    RecognizedBoltCircle,
    RecognizedHole,
    recognize_bolt_circles,
    recognize_holes,
)
from build123d_techdraw.recognizers.turned import (
    RecognizedChamfer,
    RecognizedShaftSegment,
    RecognizedTurnedPart,
    RecognizedUndercut,
    recognize_turned_part,
)
from build123d_techdraw.renderers.dxf import DXFRenderer
from build123d_techdraw.renderers.html import (
    HTMLRenderer,
    export_interactive_html,
    render_interactive_html,
)
from build123d_techdraw.renderers.pdf import PDFRenderer
from build123d_techdraw.renderers.svg import SVGRenderer
from build123d_techdraw.renderers.theme import THEME_COLORS, Theme, ThemeColors

try:
    from ._version import __version__
except ImportError:  # pragma: no cover
    __version__ = "0.1.0.dev0"

__all__ = [
    "AlignedSectionView",
    "Anchor",
    "AnchorDirection",
    "AngularDimension",
    "Annotation",
    "AssemblyBOM",
    "AuxiliaryView",
    "BOMBalloon",
    "BOMItem",
    "BaselineDimensionGroup",
    "BoltCircle",
    "BottomView",
    "BreakView",
    "BuildDrawing",
    "BuildView",
    "Card",
    "CenterMark",
    "Centerline",
    "ChainDimensionGroup",
    "ChamferCallout",
    "CosmeticThread",
    "DIN509Spec",
    "DXFRenderer",
    "DatumFeature",
    "DatumFeatureSymbol",
    "DetailView",
    "DiameterDimension",
    "DimensionType",
    "Direction",
    "DrawingBooklet",
    "DrawingSheet",
    "FeatureControlFrame",
    "FrontView",
    "GDTCharacteristic",
    "GPUHLRResult",
    "GPUHLRStats",
    "GeneralNotes",
    "HLRMode",
    "HTMLRenderer",
    "HalfDiameterDimension",
    "HalfSectionView",
    "HoleCallout",
    "IsometricView",
    "LeaderNote",
    "LeftView",
    "LinearDimension",
    "LintIssue",
    "MaterialRemoval",
    "MultiviewLayout",
    "OffsetSectionView",
    "OrdinateDimension",
    "OrdinateDimensionGroup",
    "OrdinateDimensionSet",
    "PDFRenderer",
    "PartInfo",
    "RadialDimension",
    "RawSVG",
    "RearView",
    "RecognizedBoltCircle",
    "RecognizedChamfer",
    "RecognizedHole",
    "RecognizedShaftSegment",
    "RecognizedTurnedPart",
    "RecognizedUndercut",
    "Revision",
    "RevisionEntry",
    "RightView",
    "SVGRenderer",
    "Schedule",
    "SectionCuttingLine",
    "SectionView",
    "SemanticFingerprint",
    "SheetDirective",
    "SheetSize",
    "SheetView",
    "StandardMultiview",
    "StepBadge",
    "SurfaceFinish",
    "SurfaceFinishSymbol",
    "THEME_COLORS",
    "Table",
    "TextBox",
    "Theme",
    "ThemeColors",
    "ThreadCallout",
    "ThreadSpec",
    "TitleBlock",
    "TitleBlockInfo",
    "Tolerance",
    "TopView",
    "TurnedLayout",
    "TurnedPartLayout",
    "UndercutCallout",
    "View",
    "ViewStyle",
    "ViewType",
    "WeldType",
    "WeldingSymbol",
    "add_assembly_bom_and_balloons",
    "add_standard_multiview",
    "add_turned_part_views",
    "auto_cosmetic_threads",
    "auto_dimension_turned_view",
    "calculate_auto_scale",
    "export_interactive_html",
    "find_closest_iso_scale",
    "find_threads_by_tap_drill",
    "format_dimension_value",
    "format_iso_ratio",
    "format_iso_scale",
    "generate_assembly_bom",
    "get_clearance_hole",
    "get_din509_spec",
    "get_part_info",
    "get_tap_drill",
    "get_thread_spec",
    "gpu_info",
    "is_gpu_available",
    "is_gpu_enabled",
    "list_din509_undercuts",
    "list_standard_threads",
    "match_din509_undercut",
    "project_shape_gpu_hlr",
    "project_shape_to_svg_fragment",
    "recognize_bolt_circles",
    "recognize_holes",
    "recognize_turned_part",
    "recommend_din509_undercut",
    "render_interactive_html",
    "render_projection_cone_svg",
    "run_sheet_lint",
    "set_part_info",
    "__version__",
]
