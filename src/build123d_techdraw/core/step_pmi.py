"""STEP AP242 semantic PMI ingestion via OCCT XCAF (`STEPCAFControl_Reader`).

Extracts semantic dimensions, geometric tolerances (GD&T), and datum features
from STEP AP242 files while returning the ``build123d.Shape`` from the **same**
XCAF document transfer so ``TopoDS`` TShape identity (``IsSame``) is preserved
between PMI references and the model topology.

Graphic presentation metadata (annotation plane, attach point, text point) is
preserved as optional hints only — never trusted blindly as 2D sheet coordinates.
"""

from __future__ import annotations

import io
import json
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal, TypeVar

import build123d as bd
from build123d.topology import Shape
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.collections import IndexedDataMap_TDF_Label_TopoDS_Shape, Sequence_TDF_Label
from OCP.gp import gp_Dir, gp_Pnt
from OCP.IFSelect import IFSelect_ReturnStatus
from OCP.Standard import Standard_Transient
from OCP.StepBasic import (
    StepBasic_ConversionBasedUnitAndLengthUnit,
    StepBasic_ConversionBasedUnitAndPlaneAngleUnit,
    StepBasic_MeasureWithUnit,
    StepBasic_SiPrefix,
    StepBasic_SiUnitAndLengthUnit,
    StepBasic_SiUnitAndPlaneAngleUnit,
)
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.STEPControl import STEPControl_Controller
from OCP.StepRepr import (
    StepRepr_MeasureRepresentationItem,
    StepRepr_ReprItemAndMeasureWithUnit,
    StepRepr_ReprItemAndMeasureWithUnitAndQRI,
)
from OCP.StepShape import (
    StepShape_AngularLocation,
    StepShape_AngularSize,
    StepShape_DimensionalCharacteristicRepresentation,
    StepShape_DimensionalLocation,
    StepShape_DimensionalSize,
    StepShape_MeasureQualification,
    StepShape_MeasureRepresentationItemAndQualifiedRepresentationItem,
    StepShape_QualifiedRepresentationItem,
    StepShape_TypeQualifier,
)
from OCP.TCollection import (
    TCollection_AsciiString,
    TCollection_ExtendedString,
    TCollection_HAsciiString,
)
from OCP.TDF import TDF_Attribute, TDF_AttributeIterator, TDF_Label, TDF_Tool
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_ShapeEnum
from OCP.TopoDS import TopoDS_Shape
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDimTolObjects import (
    XCAFDimTolObjects_DatumObject,
    XCAFDimTolObjects_DimensionFormVariance,
    XCAFDimTolObjects_DimensionGrade,
    XCAFDimTolObjects_DimensionModif,
    XCAFDimTolObjects_DimensionObject,
    XCAFDimTolObjects_DimensionQualifier,
    XCAFDimTolObjects_DimensionType,
    XCAFDimTolObjects_GeomToleranceMatReqModif,
    XCAFDimTolObjects_GeomToleranceModif,
    XCAFDimTolObjects_GeomToleranceObject,
    XCAFDimTolObjects_GeomToleranceType,
    XCAFDimTolObjects_GeomToleranceTypeValue,
    XCAFDimTolObjects_GeomToleranceZoneModif,
)
from OCP.XCAFDoc import (
    XCAFDoc_Datum,
    XCAFDoc_Dimension,
    XCAFDoc_DimTolTool,
    XCAFDoc_DocumentTool,
    XCAFDoc_GeomTolerance,
    XCAFDoc_ShapeTool,
)

from build123d_techdraw.annotations.dimensions import Tolerance, format_dimension_value
from build123d_techdraw.annotations.gdt import GDTCharacteristic
from build123d_techdraw.annotations.pmi_presentation import (
    Polyline3D,
    Triangle3D,
    extract_presentation_geometry,
)

__all__ = [
    "PmiDatum",
    "PmiDatumRef",
    "PmiDimension",
    "PmiDimensionKind",
    "PmiGeomTolerance",
    "PmiGeometryRef",
    "PmiPlaneHint",
    "PmiPresentation",
    "PmiPresentationSource",
    "StepPmiDocument",
    "read_step_pmi",
]

PmiPresentationSource = Literal["dimension", "datum", "geom_tolerance", "standalone"]

PmiDimensionKind = Literal[
    "linear",
    "diameter",
    "spherical_diameter",
    "radius",
    "spherical_radius",
    "angular",
    "thickness",
    "unsupported",
]
PmiShapeKind = Literal["face", "edge", "vertex", "other"]
_Point3D = tuple[float, float, float]
_AttrT = TypeVar("_AttrT", bound=TDF_Attribute)

_DIMENSION_KIND_MAP: dict[XCAFDimTolObjects_DimensionType, PmiDimensionKind] = {
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance: "linear",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance_FromCenterToInner: "linear",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance_FromCenterToOuter: "linear",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance_FromInnerToCenter: "linear",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance_FromInnerToInner: "linear",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance_FromInnerToOuter: "linear",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance_FromOuterToCenter: "linear",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance_FromOuterToInner: "linear",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance_FromOuterToOuter: "linear",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_Oriented: "linear",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_Angular: "angular",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Size_Angular: "angular",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Size_Diameter: "diameter",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Size_SphericalDiameter: "spherical_diameter",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Size_Radius: "radius",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Size_SphericalRadius: "spherical_radius",
    XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Size_Thickness: "thickness",
}

_GDT_CHARACTERISTIC_MAP: dict[XCAFDimTolObjects_GeomToleranceType, GDTCharacteristic] = {
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Angularity: GDTCharacteristic.ANGULARITY,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_CircularRunout: GDTCharacteristic.CIRCULAR_RUNOUT,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_CircularityOrRoundness: GDTCharacteristic.CIRCULARITY,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Coaxiality: GDTCharacteristic.CONCENTRICITY,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Concentricity: GDTCharacteristic.CONCENTRICITY,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Cylindricity: GDTCharacteristic.CYLINDRICITY,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Flatness: GDTCharacteristic.FLATNESS,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Parallelism: GDTCharacteristic.PARALLELISM,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Perpendicularity: GDTCharacteristic.PERPENDICULARITY,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Position: GDTCharacteristic.POSITION,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_ProfileOfLine: GDTCharacteristic.PROFILE_LINE,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_ProfileOfSurface: GDTCharacteristic.PROFILE_SURFACE,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Straightness: GDTCharacteristic.STRAIGHTNESS,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Symmetry: GDTCharacteristic.SYMMETRY,
    XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_TotalRunout: GDTCharacteristic.TOTAL_RUNOUT,
}

_GDT_VALUE_PREFIX_MAP: dict[XCAFDimTolObjects_GeomToleranceTypeValue, str] = {
    XCAFDimTolObjects_GeomToleranceTypeValue.XCAFDimTolObjects_GeomToleranceTypeValue_Diameter: "⌀",
    XCAFDimTolObjects_GeomToleranceTypeValue.XCAFDimTolObjects_GeomToleranceTypeValue_SphericalDiameter: "S⌀",
}

_GDT_MAT_MODIF_MAP: dict[XCAFDimTolObjects_GeomToleranceMatReqModif, str] = {
    XCAFDimTolObjects_GeomToleranceMatReqModif.XCAFDimTolObjects_GeomToleranceMatReqModif_M: "Ⓜ",
    XCAFDimTolObjects_GeomToleranceMatReqModif.XCAFDimTolObjects_GeomToleranceMatReqModif_L: "Ⓛ",
}

_GDT_ZONE_MODIF_MAP: dict[XCAFDimTolObjects_GeomToleranceZoneModif, str] = {
    XCAFDimTolObjects_GeomToleranceZoneModif.XCAFDimTolObjects_GeomToleranceZoneModif_Projected: "Ⓟ",
    XCAFDimTolObjects_GeomToleranceZoneModif.XCAFDimTolObjects_GeomToleranceZoneModif_NonUniform: "UZ",
}

_GDT_MODIF_MAP: dict[XCAFDimTolObjects_GeomToleranceModif, str] = {
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Common_Zone: "CZ",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Free_State: "Ⓕ",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Least_Material_Requirement: "Ⓛ",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Maximum_Material_Requirement: "Ⓜ",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Reciprocity_Requirement: "Ⓡ",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Tangent_Plane: "Ⓣ",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Major_Diameter: "MD",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Minor_Diameter: "LD",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Pitch_Diameter: "PD",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Line_Element: "LE",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Not_Convex: "NC",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Any_Cross_Section: "ACS",
    XCAFDimTolObjects_GeomToleranceModif.XCAFDimTolObjects_GeomToleranceModif_Statistical_Tolerance: "ST",
}

_DIM_MODIF_MAP: dict[XCAFDimTolObjects_DimensionModif, str] = {
    XCAFDimTolObjects_DimensionModif.XCAFDimTolObjects_DimensionModif_Square: "□",
    XCAFDimTolObjects_DimensionModif.XCAFDimTolObjects_DimensionModif_ControlledRadius: "CR",
    XCAFDimTolObjects_DimensionModif.XCAFDimTolObjects_DimensionModif_FreeStateCondition: "Ⓕ",
    XCAFDimTolObjects_DimensionModif.XCAFDimTolObjects_DimensionModif_StatisticalTolerance: "ST",
    XCAFDimTolObjects_DimensionModif.XCAFDimTolObjects_DimensionModif_ContinuousFeature: "CF",
    XCAFDimTolObjects_DimensionModif.XCAFDimTolObjects_DimensionModif_CommonTolerance: "CT",
}

_DIM_QUALIFIER_MAP: dict[XCAFDimTolObjects_DimensionQualifier, str] = {
    XCAFDimTolObjects_DimensionQualifier.XCAFDimTolObjects_DimensionQualifier_Min: "MIN",
    XCAFDimTolObjects_DimensionQualifier.XCAFDimTolObjects_DimensionQualifier_Max: "MAX",
    XCAFDimTolObjects_DimensionQualifier.XCAFDimTolObjects_DimensionQualifier_Avg: "AVG",
}

_FORM_VARIANCE_BY_VALUE: dict[int, str] = {
    member.value: member.name.rsplit("_", 1)[-1]
    for member in XCAFDimTolObjects_DimensionFormVariance.__members__.values()
    if member
    != XCAFDimTolObjects_DimensionFormVariance.XCAFDimTolObjects_DimensionFormVariance_None
}

_GRADE_BY_VALUE: dict[int, str] = {
    member.value: member.name.rsplit("_", 1)[-1].removeprefix("IT")
    for member in XCAFDimTolObjects_DimensionGrade.__members__.values()
}


@dataclass(frozen=True)
class PmiGeometryRef:
    """Topology reference linking a PMI entity to a ``build123d`` sub-shape."""

    shape: Shape[Any]
    shape_kind: PmiShapeKind
    center: _Point3D
    normal: _Point3D | None = None
    axis: _Point3D | None = None


@dataclass(frozen=True)
class PmiPlaneHint:
    """Optional AP242 annotation plane used strictly as a view-affinity hint."""

    origin: _Point3D
    normal: _Point3D
    x_dir: _Point3D


@dataclass(frozen=True)
class PmiDatumRef:
    """Single datum reference within a geometric tolerance feature control frame."""

    label: str
    position: int
    modifiers: tuple[str, ...] = ()


@dataclass(frozen=True)
class PmiPresentation:
    """Extracted 3D graphic/tessellated PMI presentation from OCCT ``GetPresentation()``."""

    polylines_3d: tuple[Polyline3D, ...] = ()
    triangles_3d: tuple[Triangle3D, ...] = ()
    name: str = ""
    source_kind: PmiPresentationSource = "standalone"
    plane: PmiPlaneHint | None = None

    @property
    def is_empty(self) -> bool:
        """Return True when no 3D polylines or triangulated faces were extracted."""
        return not self.polylines_3d and not self.triangles_3d


@dataclass(frozen=True)
class PmiDimension:
    """Normalized semantic AP242 dimensional tolerance entity."""

    kind: PmiDimensionKind
    xcaf_type: str
    value: float
    tolerance: Tolerance | None = None
    upper_tol: float | None = None
    lower_tol: float | None = None
    fit_class: str | None = None
    qualifier: str | None = None
    modifiers: tuple[str, ...] = ()
    basic: bool = False
    reference: bool = False
    skip_reason: str | None = None
    semantic_name: str = ""
    presentation_name: str = ""
    refs: tuple[PmiGeometryRef, ...] = ()
    plane: PmiPlaneHint | None = None
    point: _Point3D | None = None
    point2: _Point3D | None = None
    text_point: _Point3D | None = None
    direction: _Point3D | None = None
    presentation: PmiPresentation | None = None


@dataclass(frozen=True)
class PmiDatum:
    """Normalized semantic AP242 datum feature entity."""

    label: str
    position: int = 0
    semantic_name: str = ""
    presentation_name: str = ""
    is_datum_target: bool = False
    modifiers: tuple[str, ...] = ()
    refs: tuple[PmiGeometryRef, ...] = ()
    plane: PmiPlaneHint | None = None
    point: _Point3D | None = None
    text_point: _Point3D | None = None
    presentation: PmiPresentation | None = None


@dataclass(frozen=True)
class PmiGeomTolerance:
    """Normalized semantic AP242 geometric tolerance (GD&T) entity."""

    characteristic: GDTCharacteristic | None
    xcaf_type: str
    value: float
    value_prefix: str = ""
    material_modifier: str = ""
    zone_modifier: str = ""
    modifiers: tuple[str, ...] = ()
    datum_refs: tuple[PmiDatumRef, ...] = ()
    semantic_name: str = ""
    presentation_name: str = ""
    refs: tuple[PmiGeometryRef, ...] = ()
    plane: PmiPlaneHint | None = None
    point: _Point3D | None = None
    text_point: _Point3D | None = None
    presentation: PmiPresentation | None = None

    def formatted_tolerance(self) -> str:
        """Format tolerance cell text with diameter prefix and ISO modifiers."""
        core = f"{self.value_prefix}{format_dimension_value(self.value, precision=4)}"
        extras: list[str] = []
        for token in (self.material_modifier, self.zone_modifier, *self.modifiers):
            if token and token not in extras:
                extras.append(token)
        return " ".join([core, *extras])


@dataclass(frozen=True)
class StepPmiDocument:
    """Result of reading a STEP AP242 file with preserved XCAF shape identity."""

    shape: Shape[Any]
    dimensions: tuple[PmiDimension, ...] = ()
    geometric_tolerances: tuple[PmiGeomTolerance, ...] = ()
    datums: tuple[PmiDatum, ...] = ()
    presentations: tuple[PmiPresentation, ...] = ()
    warnings: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    source_path: Path | None = None


def _hstring_to_str(value: TCollection_HAsciiString | None) -> str:
    if value is None or value.IsEmpty():
        return ""
    return value.ToCString().strip()


def _pnt_tuple(pnt: gp_Pnt) -> _Point3D:
    return (float(pnt.X()), float(pnt.Y()), float(pnt.Z()))


def _dir_tuple(direction: gp_Dir) -> _Point3D:
    return (float(direction.X()), float(direction.Y()), float(direction.Z()))


def _find_attr(label: TDF_Label, attr_type: type[_AttrT]) -> _AttrT | None:
    """Locate an attribute via ``TDF_AttributeIterator`` (safe on OCCT 8.0)."""
    iterator = TDF_AttributeIterator(label)
    while iterator.More():
        attr = iterator.Value()
        if isinstance(attr, attr_type):
            return attr
        iterator.Next()
    return None


def _extract_plane_hint(
    obj: XCAFDimTolObjects_DimensionObject
    | XCAFDimTolObjects_GeomToleranceObject
    | XCAFDimTolObjects_DatumObject,
) -> PmiPlaneHint | None:
    if not obj.HasPlane():
        return None
    ax2 = obj.GetPlane()
    return PmiPlaneHint(
        origin=_pnt_tuple(ax2.Location()),
        normal=_dir_tuple(ax2.Direction()),
        x_dir=_dir_tuple(ax2.XDirection()),
    )


def _extract_geometry_ref(
    ocp_shape: TopoDS_Shape,
    faces: list[bd.Face],
    edges: list[bd.Edge],
    vertices: list[bd.Vertex],
) -> PmiGeometryRef | None:
    if ocp_shape.IsNull():
        return None
    stype = ocp_shape.ShapeType()
    matched: Shape[Any] | None = None
    shape_kind: PmiShapeKind = "other"

    if stype == TopAbs_ShapeEnum.TopAbs_FACE:
        shape_kind = "face"
        for face in faces:
            if face.wrapped.IsSame(ocp_shape):
                matched = face
                break
    elif stype == TopAbs_ShapeEnum.TopAbs_EDGE:
        shape_kind = "edge"
        for edge in edges:
            if edge.wrapped.IsSame(ocp_shape):
                matched = edge
                break
    elif stype == TopAbs_ShapeEnum.TopAbs_VERTEX:
        shape_kind = "vertex"
        for vertex in vertices:
            if vertex.wrapped.IsSame(ocp_shape):
                matched = vertex
                break

    if matched is None:
        matched = Shape.cast(ocp_shape)

    center_v = matched.bounding_box().center()
    center = (float(center_v.X), float(center_v.Y), float(center_v.Z))
    normal: _Point3D | None = None
    axis: _Point3D | None = None

    if isinstance(matched, bd.Face):
        geom_type = matched.geom_type
        if geom_type == bd.GeomType.PLANE:
            face_center = matched.center()
            center = (float(face_center.X), float(face_center.Y), float(face_center.Z))
            n = matched.normal_at(face_center)
            normal = (float(n.X), float(n.Y), float(n.Z))
        elif geom_type in (bd.GeomType.CYLINDER, bd.GeomType.CONE):
            a = matched.axis_of_rotation
            if a is not None:
                axis_dir = a.direction.normalized()
                axis = (float(axis_dir.X), float(axis_dir.Y), float(axis_dir.Z))
                # Project bbox center onto the rotation axis so cylindrical faces
                # (including partial arcs) yield the true axis midpoint, not a UV wall point.
                delta = center_v - a.position
                proj_c = a.position + axis_dir * float(delta.dot(axis_dir))
                center = (float(proj_c.X), float(proj_c.Y), float(proj_c.Z))
        elif geom_type == bd.GeomType.SPHERE:
            center = _pnt_tuple(BRepAdaptor_Surface(matched.wrapped).Sphere().Location())
        else:
            face_center = matched.center()
            center = (float(face_center.X), float(face_center.Y), float(face_center.Z))
    elif isinstance(matched, bd.Edge):
        if matched.geom_type == bd.GeomType.CIRCLE:
            circle = BRepAdaptor_Curve(matched.wrapped).Circle()
            center = _pnt_tuple(circle.Location())
            axis = _dir_tuple(circle.Axis().Direction())
        else:
            edge_center = matched.center()
            center = (float(edge_center.X), float(edge_center.Y), float(edge_center.Z))
    elif isinstance(matched, bd.Vertex):
        center = (float(matched.X), float(matched.Y), float(matched.Z))

    return PmiGeometryRef(
        shape=matched,
        shape_kind=shape_kind,
        center=center,
        normal=normal,
        axis=axis,
    )


def _read_ref_shapes(
    label: TDF_Label,
    dim_tol_tool: XCAFDoc_DimTolTool,
    shape_tool: XCAFDoc_ShapeTool,
    faces: list[bd.Face],
    edges: list[bd.Edge],
    vertices: list[bd.Vertex],
) -> tuple[PmiGeometryRef, ...]:
    seq_first = Sequence_TDF_Label()
    seq_second = Sequence_TDF_Label()
    dim_tol_tool.GetRefShapeLabel_s(label, seq_first, seq_second)
    refs: list[PmiGeometryRef] = []
    for seq in (seq_first, seq_second):
        for idx in range(1, seq.Length() + 1):
            sub_lbl = seq.Value(idx)
            ocp_shape = shape_tool.GetShape_s(sub_lbl)
            ref = _extract_geometry_ref(ocp_shape, faces, edges, vertices)
            if ref is not None:
                refs.append(ref)
    return tuple(refs)


def _decode_fit_class(obj: XCAFDimTolObjects_DimensionObject) -> str | None:
    """Decode ISO 286 fit class via OCCT ``DumpJson`` (workaround for out-param binding)."""
    if not obj.IsDimWithClassOfTolerance():
        return None
    buf = io.BytesIO()
    obj.DumpJson(buf)
    try:
        payload = json.loads("{" + buf.getvalue().decode("utf-8") + "}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    fv_val = payload.get("FormVariance")
    gr_val = payload.get("Grade")
    is_hole = bool(payload.get("IsHole", 1))
    if not isinstance(fv_val, int) or not isinstance(gr_val, int):
        return None
    letter = _FORM_VARIANCE_BY_VALUE.get(fv_val)
    grade = _GRADE_BY_VALUE.get(gr_val)
    if letter is None or grade is None:
        return None
    return f"{letter.upper() if is_hole else letter.lower()}{grade}"


def _build_dimension_tolerance(
    obj: XCAFDimTolObjects_DimensionObject,
    fit_class: str | None,
) -> tuple[Tolerance | None, float | None, float | None]:
    if fit_class is not None:
        return Tolerance.fit(fit_class), None, None
    if obj.IsDimWithPlusMinusTolerance():
        upper = float(obj.GetUpperTolValue())
        # OCCT XCAF stores lower plus-minus tolerance as a positive magnitude
        # subtracted from nominal (even when STEP TOLERANCE_VALUE.lower_bound < 0).
        raw_lower = float(obj.GetLowerTolValue())
        lower = -raw_lower if raw_lower > 0.0 else raw_lower
        if math.isclose(upper, -lower, abs_tol=1e-9):
            return Tolerance.symmetric(abs(upper), precision=4), upper, lower
        return Tolerance.bilateral(upper, lower, precision=4), upper, lower
    if obj.IsDimWithRange():
        upper_b = float(obj.GetUpperBound())
        lower_b = float(obj.GetLowerBound())
        return Tolerance.limits(upper_b, lower_b, precision=4), upper_b, lower_b
    return None, None, None


# CAx-IF Recommended Practices for Representation & Presentation of PMI (AP242):
# Type 1 dimension modifiers in DESCRIPTIVE_REPRESENTATION_ITEM and TYPE_QUALIFIER.
_CAXIF_DESC_VALID_NAMES = frozenset({"", "dimensional note"})
_CAXIF_VALUE_QUALIFIERS = frozenset({"minimum", "maximum", "average"})
_CAXIF_BASIC_TOKENS = frozenset({"theoretical"})
_CAXIF_REFERENCE_TOKENS = frozenset({"auxiliary"})

_SI_LENGTH_TO_MM: dict[StepBasic_SiPrefix, float] = {
    StepBasic_SiPrefix.StepBasic_spMilli: 1.0,
    StepBasic_SiPrefix.StepBasic_spCenti: 10.0,
    StepBasic_SiPrefix.StepBasic_spDeci: 100.0,
    StepBasic_SiPrefix.StepBasic_spMicro: 1e-3,
    StepBasic_SiPrefix.StepBasic_spKilo: 1e6,
}


@dataclass(frozen=True)
class _WsDimQualifierRecord:
    """Non-min/max/avg STEP ``TYPE_QUALIFIER`` entries found on a raw AP242 dimension."""

    entity_num: int
    is_angular: bool
    is_size: bool
    semantic_name: str
    nominal_value: float | None
    qualifiers: tuple[str, ...]


def _parse_dimension_descriptions(
    obj: XCAFDimTolObjects_DimensionObject, xcaf_name: str, value: float
) -> tuple[bool, bool, str | None]:
    """Decode CAx-IF AP242 Type 1 dimension modifiers from XCAF descriptions (fail-loud)."""
    basic = reference = False
    unsupported: list[str] = []
    for i in range(int(obj.NbDescriptions())):
        desc_name = _hstring_to_str(obj.GetDescriptionName(i))
        desc_text = _hstring_to_str(obj.GetDescription(i))
        norm_name, norm_text = desc_name.lower(), desc_text.lower()
        if not norm_name and not norm_text:
            continue
        if norm_name in _CAXIF_DESC_VALID_NAMES and norm_text in _CAXIF_BASIC_TOKENS:
            basic = True
        elif norm_name in _CAXIF_DESC_VALID_NAMES and norm_text in _CAXIF_REFERENCE_TOKENS:
            reference = True
        else:
            unsupported.append(f"description({desc_name!r}, {desc_text!r})")

    if unsupported:
        return (
            False,
            False,
            f"Unsupported/ambiguous AP242 dimension modifier {', '.join(unsupported)} on '{xcaf_name}' ({value:g}).",
        )
    if basic and reference:
        return (
            False,
            False,
            f"Conflicting AP242 basic ('theoretical') and reference ('auxiliary') modifiers on '{xcaf_name}' ({value:g}).",
        )
    return basic, reference, None


def _extract_type_qualifiers(
    holder: StepShape_QualifiedRepresentationItem
    | StepShape_MeasureRepresentationItemAndQualifiedRepresentationItem
    | StepShape_MeasureQualification,
) -> list[str]:
    out: list[str] = []
    for k in range(1, int(holder.NbQualifiers()) + 1):
        val = holder.QualifiersValue(k).Value()
        if isinstance(val, StepShape_TypeQualifier) and (name := _hstring_to_str(val.Name())):
            out.append(name)
    return out


def _decode_ws_measure_value(mwu: StepBasic_MeasureWithUnit) -> tuple[float | None, bool]:
    """Convert a STEP ``MEASURE_WITH_UNIT`` to ``(value_in_mm_or_deg, is_angular)``."""
    raw = float(mwu.ValueComponent())
    unit_ent = mwu.UnitComponent().Value()
    if isinstance(unit_ent, StepBasic_SiUnitAndPlaneAngleUnit):
        return math.degrees(raw), True
    if isinstance(unit_ent, StepBasic_ConversionBasedUnitAndPlaneAngleUnit):
        return (raw if _hstring_to_str(unit_ent.Name()).upper() == "DEGREE" else None), True
    if isinstance(unit_ent, StepBasic_SiUnitAndLengthUnit):
        scale = _SI_LENGTH_TO_MM.get(unit_ent.Prefix()) if unit_ent.HasPrefix() else 1000.0
        return (raw * scale if scale is not None else None), False
    if isinstance(unit_ent, StepBasic_ConversionBasedUnitAndLengthUnit):
        return (raw * 25.4 if _hstring_to_str(unit_ent.Name()).upper() == "INCH" else None), False
    return None, False


def _extract_ws_type_qualifiers(reader: STEPCAFControl_Reader) -> list[_WsDimQualifierRecord]:
    """Scan raw STEP WorkSession for ``TYPE_QUALIFIER`` entities dropped by OCCT XCAF."""
    ws = reader.Reader().WS()
    model = ws.Model() if ws is not None else None
    if model is None:
        return []

    measure_quals: dict[int, list[str]] = {}
    nb_entities = int(model.NbEntities())
    for ent_idx in range(1, nb_entities + 1):
        ent = model.Value(ent_idx)
        if (
            isinstance(ent, StepShape_MeasureQualification)
            and (q_measure := ent.QualifiedMeasure()) is not None
            and (q_names := _extract_type_qualifiers(ent))
        ):
            measure_quals.setdefault(int(model.Number(q_measure)), []).extend(q_names)

    records: list[_WsDimQualifierRecord] = []
    for ent_idx in range(1, nb_entities + 1):
        ent = model.Value(ent_idx)
        if not isinstance(ent, StepShape_DimensionalCharacteristicRepresentation):
            continue
        dim_ent, rep = ent.Dimension().Value(), ent.Representation()
        if dim_ent is None or rep is None:
            continue

        is_angular = isinstance(dim_ent, (StepShape_AngularLocation, StepShape_AngularSize))
        is_size = isinstance(dim_ent, StepShape_DimensionalSize)
        semantic_name = (
            _hstring_to_str(dim_ent.Name())
            if isinstance(dim_ent, (StepShape_DimensionalLocation, StepShape_DimensionalSize))
            else ""
        )

        rep_items: list[Standard_Transient] = [
            it for j in range(1, int(rep.NbItems()) + 1) if (it := rep.ItemsValue(j)) is not None
        ]
        if not rep_items and (ap242 := rep.ItemsAP242()) is not None:
            rep_items = [
                v
                for j in range(1, int(ap242.Length()) + 1)
                if (v := ap242.Value(j).Value()) is not None
            ]

        nominal_value: float | None = None
        found_quals: list[str] = []
        for item in rep_items:
            mwu: StepBasic_MeasureWithUnit | None = None
            item_name = ""
            if isinstance(item, StepRepr_ReprItemAndMeasureWithUnitAndQRI):
                mwu, item_name = item.GetMeasureWithUnit(), _hstring_to_str(item.Name()).lower()
                if (qri := item.GetQualifiedRepresentationItem()) is not None:
                    found_quals.extend(_extract_type_qualifiers(qri))
            elif isinstance(
                item, StepShape_MeasureRepresentationItemAndQualifiedRepresentationItem
            ):
                mwu, item_name = item.Measure(), _hstring_to_str(item.Name()).lower()
                found_quals.extend(_extract_type_qualifiers(item))
            elif isinstance(item, StepShape_QualifiedRepresentationItem):
                found_quals.extend(_extract_type_qualifiers(item))
            elif isinstance(item, StepRepr_ReprItemAndMeasureWithUnit):
                mwu, item_name = item.GetMeasureWithUnit(), _hstring_to_str(item.Name()).lower()
            elif isinstance(item, StepRepr_MeasureRepresentationItem):
                mwu, item_name = item.Measure(), _hstring_to_str(item.Name()).lower()

            found_quals.extend(measure_quals.get(int(model.Number(item)), ()))
            if mwu is not None:
                found_quals.extend(measure_quals.get(int(model.Number(mwu)), ()))
                val_conv, mwu_angular = _decode_ws_measure_value(mwu)
                is_angular = is_angular or mwu_angular
                if val_conv is not None and (
                    nominal_value is None or item_name in ("", "nominal value")
                ):
                    nominal_value = val_conv

        relevant = tuple(q for q in found_quals if q.lower() not in _CAXIF_VALUE_QUALIFIERS)
        if relevant:
            records.append(
                _WsDimQualifierRecord(
                    entity_num=int(model.Number(ent)),
                    is_angular=is_angular,
                    is_size=is_size,
                    semantic_name=semantic_name,
                    nominal_value=nominal_value,
                    qualifiers=relevant,
                )
            )
    return records


def _apply_ws_type_qualifiers(
    dimensions: list[PmiDimension],
    ws_records: list[_WsDimQualifierRecord],
    skipped: list[str],
) -> None:
    """Attach raw STEP ``TYPE_QUALIFIER`` flags only on unambiguous 1:1 matches (fail-loud)."""
    for rec in ws_records:
        rec_basic = any(q.lower() in _CAXIF_BASIC_TOKENS for q in rec.qualifiers)
        rec_ref = any(q.lower() in _CAXIF_REFERENCE_TOKENS for q in rec.qualifiers)
        unsupported = [
            q
            for q in rec.qualifiers
            if q.lower() not in _CAXIF_BASIC_TOKENS and q.lower() not in _CAXIF_REFERENCE_TOKENS
        ]
        matches = [
            idx
            for idx, dim in enumerate(dimensions)
            if (dim.kind == "angular") == rec.is_angular
            and not (dim.xcaf_type.startswith("Size_") and not rec.is_size)
            and not (dim.xcaf_type.startswith("Location_") and rec.is_size)
            and not (
                rec.semantic_name
                and dim.semantic_name
                and dim.semantic_name.lower() != rec.semantic_name.lower()
            )
            and (
                rec.nominal_value is None
                or math.isclose(dim.value, rec.nominal_value, rel_tol=1e-5, abs_tol=1e-4)
            )
        ]

        qual_list = ", ".join(repr(q) for q in rec.qualifiers)
        if not matches:
            val_desc = f"{rec.nominal_value:g}" if rec.nominal_value is not None else "?"
            skipped.append(
                f"Unmatched AP242 TYPE_QUALIFIER ({qual_list}) on STEP entity #{rec.entity_num} (value={val_desc})."
            )
            continue
        if len(matches) > 1:
            reason = (
                f"Ambiguous AP242 TYPE_QUALIFIER ({qual_list}) on STEP entity #{rec.entity_num} "
                f"matched {len(matches)} dimensions; skipped to avoid silent misattribution."
            )
            for idx in matches:
                if dimensions[idx].skip_reason is None:
                    dimensions[idx] = replace(
                        dimensions[idx], basic=False, reference=False, skip_reason=reason
                    )
            continue

        idx = matches[0]
        dim = dimensions[idx]
        if dim.skip_reason is not None:
            continue
        if unsupported:
            bad = ", ".join(repr(q) for q in unsupported)
            dimensions[idx] = replace(
                dim,
                basic=False,
                reference=False,
                skip_reason=f"Unsupported/ambiguous AP242 TYPE_QUALIFIER ({bad}) on STEP entity #{rec.entity_num} for '{dim.xcaf_type}' ({dim.value:g}).",
            )
        elif (dim.basic or rec_basic) and (dim.reference or rec_ref):
            dimensions[idx] = replace(
                dim,
                basic=False,
                reference=False,
                skip_reason=f"Conflicting AP242 basic ('theoretical') and reference ('auxiliary') modifiers on '{dim.xcaf_type}' ({dim.value:g}).",
            )
        else:
            dimensions[idx] = replace(
                dim, basic=dim.basic or rec_basic, reference=dim.reference or rec_ref
            )


def _label_entry(label: TDF_Label) -> str:
    entry = TCollection_AsciiString()
    TDF_Tool.Entry_s(label, entry)
    return entry.ToCString()


def _extract_presentation_from_shape(
    shape: TopoDS_Shape | None,
    *,
    name: str,
    source_kind: PmiPresentationSource,
    plane: PmiPlaneHint | None,
    warnings: list[str],
) -> PmiPresentation | None:
    if shape is None or shape.IsNull():
        return None
    polylines, triangles = extract_presentation_geometry(shape)
    if not polylines and not triangles:
        label = name or source_kind
        warnings.append(
            f"Graphic PMI presentation '{label}' contained no extractable edges or faces; skipped."
        )
        return None
    return PmiPresentation(
        polylines_3d=polylines,
        triangles_3d=triangles,
        name=name,
        source_kind=source_kind,
        plane=plane,
    )


def _parse_dimension(
    label: TDF_Label,
    obj: XCAFDimTolObjects_DimensionObject,
    dim_tol_tool: XCAFDoc_DimTolTool,
    shape_tool: XCAFDoc_ShapeTool,
    faces: list[bd.Face],
    edges: list[bd.Edge],
    vertices: list[bd.Vertex],
    warnings: list[str],
) -> PmiDimension:
    xcaf_type = obj.GetType()
    kind = _DIMENSION_KIND_MAP.get(xcaf_type, "unsupported")
    xcaf_name = (xcaf_type.name or "").removeprefix("XCAFDimTolObjects_DimensionType_")
    if kind == "unsupported":
        warnings.append(f"Unsupported AP242 dimension type '{xcaf_name}'.")

    value = float(obj.GetValue())
    fit_class = _decode_fit_class(obj)
    tolerance, upper_tol, lower_tol = _build_dimension_tolerance(obj, fit_class)
    basic, reference, skip_reason = _parse_dimension_descriptions(obj, xcaf_name, value)

    qualifier: str | None = None
    if obj.HasQualifier():
        qualifier = _DIM_QUALIFIER_MAP.get(obj.GetQualifier())

    mod_seq = obj.GetModifiers()
    modifiers = tuple(
        _DIM_MODIF_MAP[mod_seq.Value(i)]
        for i in range(1, mod_seq.Length() + 1)
        if mod_seq.Value(i) in _DIM_MODIF_MAP
    )

    direction: _Point3D | None = None
    dir_buf = gp_Dir(1.0, 0.0, 0.0)
    if obj.GetDirection(dir_buf):
        direction = _dir_tuple(dir_buf)

    semantic_name = _hstring_to_str(obj.GetSemanticName())
    presentation_name = _hstring_to_str(obj.GetPresentationName())
    plane = _extract_plane_hint(obj)
    presentation = _extract_presentation_from_shape(
        obj.GetPresentation(),
        name=presentation_name or semantic_name or xcaf_name,
        source_kind="dimension",
        plane=plane,
        warnings=warnings,
    )

    return PmiDimension(
        kind=kind,
        xcaf_type=xcaf_name,
        value=value,
        tolerance=tolerance,
        upper_tol=upper_tol,
        lower_tol=lower_tol,
        fit_class=fit_class,
        qualifier=qualifier,
        modifiers=modifiers,
        basic=basic,
        reference=reference,
        skip_reason=skip_reason,
        semantic_name=semantic_name,
        presentation_name=presentation_name,
        refs=_read_ref_shapes(label, dim_tol_tool, shape_tool, faces, edges, vertices),
        plane=plane,
        point=_pnt_tuple(obj.GetPoint()) if obj.HasPoint() else None,
        point2=_pnt_tuple(obj.GetPoint2()) if obj.HasPoint2() else None,
        # Note: DimensionObject uses HasTextPoint() (vs HasPointText() on GT/Datum).
        text_point=_pnt_tuple(obj.GetPointTextAttach()) if obj.HasTextPoint() else None,
        direction=direction,
        presentation=presentation,
    )


def _parse_datum(
    label: TDF_Label,
    obj: XCAFDimTolObjects_DatumObject,
    dim_tol_tool: XCAFDoc_DimTolTool,
    shape_tool: XCAFDoc_ShapeTool,
    faces: list[bd.Face],
    edges: list[bd.Edge],
    vertices: list[bd.Vertex],
    warnings: list[str],
) -> PmiDatum:
    name = _hstring_to_str(obj.GetName())
    is_target = bool(obj.IsDatumTarget())
    if is_target:
        warnings.append(f"Datum target '{name or '?'}' is not yet projected (see TD-29).")
    mod_seq = obj.GetModifiers()
    modifiers = tuple(
        (mod_seq.Value(i).name or "").rsplit("_", 1)[-1] for i in range(1, mod_seq.Length() + 1)
    )
    semantic_name = _hstring_to_str(obj.GetSemanticName())
    presentation_name = _hstring_to_str(obj.GetPresentationName())
    plane = _extract_plane_hint(obj)
    presentation = _extract_presentation_from_shape(
        obj.GetPresentation(),
        name=presentation_name or name or semantic_name,
        source_kind="datum",
        plane=plane,
        warnings=warnings,
    )
    return PmiDatum(
        label=name,
        position=int(obj.GetPosition()),
        semantic_name=semantic_name,
        presentation_name=presentation_name,
        is_datum_target=is_target,
        modifiers=modifiers,
        refs=_read_ref_shapes(label, dim_tol_tool, shape_tool, faces, edges, vertices),
        plane=plane,
        point=_pnt_tuple(obj.GetPoint()) if obj.HasPoint() else None,
        text_point=_pnt_tuple(obj.GetPointTextAttach()) if obj.HasPointText() else None,
        presentation=presentation,
    )


def _parse_geom_tolerance(
    label: TDF_Label,
    obj: XCAFDimTolObjects_GeomToleranceObject,
    dim_tol_tool: XCAFDoc_DimTolTool,
    shape_tool: XCAFDoc_ShapeTool,
    faces: list[bd.Face],
    edges: list[bd.Edge],
    vertices: list[bd.Vertex],
    warnings: list[str],
) -> PmiGeomTolerance:
    xcaf_type = obj.GetType()
    characteristic = _GDT_CHARACTERISTIC_MAP.get(xcaf_type)
    xcaf_name = (xcaf_type.name or "").removeprefix("XCAFDimTolObjects_GeomToleranceType_")
    if characteristic is None:
        warnings.append(f"Unsupported AP242 geometric tolerance type '{xcaf_name}'.")

    mat_mod = _GDT_MAT_MODIF_MAP.get(obj.GetMaterialRequirementModifier(), "")
    zone_mod = _GDT_ZONE_MODIF_MAP.get(obj.GetZoneModifier(), "")
    mod_seq = obj.GetModifiers()
    modifiers: list[str] = []
    for i in range(1, mod_seq.Length() + 1):
        token = _GDT_MODIF_MAP.get(mod_seq.Value(i))
        if token and token != mat_mod and token not in modifiers:
            modifiers.append(token)

    datum_seq = Sequence_TDF_Label()
    dim_tol_tool.GetDatumWithObjectOfTolerLabels_s(label, datum_seq)
    if datum_seq.Length() == 0:
        dim_tol_tool.GetDatumOfTolerLabels_s(label, datum_seq)

    datum_refs: list[PmiDatumRef] = []
    for idx in range(1, datum_seq.Length() + 1):
        dat_attr = _find_attr(datum_seq.Value(idx), XCAFDoc_Datum)
        if dat_attr is None:
            continue
        dat_obj = dat_attr.GetObject()
        dat_label = _hstring_to_str(dat_obj.GetName())
        if not dat_label:
            continue
        dat_mods_seq = dat_obj.GetModifiers()
        dat_mods = tuple(
            (dat_mods_seq.Value(j).name or "").rsplit("_", 1)[-1]
            for j in range(1, dat_mods_seq.Length() + 1)
        )
        datum_refs.append(
            PmiDatumRef(label=dat_label, position=int(dat_obj.GetPosition()), modifiers=dat_mods)
        )
    datum_refs.sort(key=lambda d: d.position if d.position > 0 else 999)

    semantic_name = _hstring_to_str(obj.GetSemanticName())
    presentation_name = _hstring_to_str(obj.GetPresentationName())
    plane = _extract_plane_hint(obj)
    presentation = _extract_presentation_from_shape(
        obj.GetPresentation(),
        name=presentation_name or semantic_name or xcaf_name,
        source_kind="geom_tolerance",
        plane=plane,
        warnings=warnings,
    )

    return PmiGeomTolerance(
        characteristic=characteristic,
        xcaf_type=xcaf_name,
        value=float(obj.GetValue()),
        value_prefix=_GDT_VALUE_PREFIX_MAP.get(obj.GetTypeOfValue(), ""),
        material_modifier=mat_mod,
        zone_modifier=zone_mod,
        modifiers=tuple(modifiers),
        datum_refs=tuple(datum_refs),
        semantic_name=semantic_name,
        presentation_name=presentation_name,
        refs=_read_ref_shapes(label, dim_tol_tool, shape_tool, faces, edges, vertices),
        plane=plane,
        point=_pnt_tuple(obj.GetPoint()) if obj.HasPoint() else None,
        text_point=_pnt_tuple(obj.GetPointTextAttach()) if obj.HasPointText() else None,
        presentation=presentation,
    )


def read_step_pmi(path: str | Path) -> StepPmiDocument:
    """Read geometry and semantic PMI from a STEP AP242 file via OCCT XCAF.

    The returned ``StepPmiDocument.shape`` comes from the exact same XCAF transfer
    as the PMI references, so sub-shapes in ``refs`` share TShape identity
    (``IsSame``) with ``shape.faces()`` / ``shape.edges()`` / ``shape.vertices()``.
    """
    step_path = Path(path)
    if not step_path.is_file():
        raise FileNotFoundError(f"STEP file not found: {step_path}")

    STEPControl_Controller.Init_s()
    reader = STEPCAFControl_Reader()
    reader.SetGDTMode(True)
    reader.SetNameMode(True)
    reader.SetSHUOMode(True)

    status = reader.ReadFile(str(step_path))
    if status != IFSelect_ReturnStatus.IFSelect_RetDone:
        raise ValueError(f"Failed to read STEP file '{step_path}' (status={status.name}).")

    app = XCAFApp_Application.GetApplication_s()
    fmt = TCollection_ExtendedString("MDTV-XCAF")
    doc = TDocStd_Document(fmt)
    app.NewDocument(fmt, doc)
    if not reader.Transfer(doc):
        raise ValueError(f"Failed to transfer XCAF document from '{step_path}'.")

    main_label = doc.Main()
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(main_label)
    dim_tol_tool = XCAFDoc_DocumentTool.DimTolTool_s(main_label)

    one_shape = shape_tool.GetOneShape()
    if one_shape.IsNull():
        raise ValueError(f"STEP file '{step_path}' contains no solid or shell geometry.")

    bd_shape = Shape.cast(one_shape)
    faces = list(bd_shape.faces())
    edges = list(bd_shape.edges())
    vertices = list(bd_shape.vertices())
    warnings: list[str] = []
    skipped: list[str] = []

    known_entries: set[str] = set()

    dim_labels = Sequence_TDF_Label()
    dim_tol_tool.GetDimensionLabels(dim_labels)
    dimensions: list[PmiDimension] = []
    for idx in range(1, dim_labels.Length() + 1):
        lbl = dim_labels.Value(idx)
        dim_attr = _find_attr(lbl, XCAFDoc_Dimension)
        if dim_attr is None:
            continue
        known_entries.add(_label_entry(lbl))
        dimensions.append(
            _parse_dimension(
                lbl,
                dim_attr.GetObject(),
                dim_tol_tool,
                shape_tool,
                faces,
                edges,
                vertices,
                warnings,
            )
        )

    ws_records = _extract_ws_type_qualifiers(reader)
    if ws_records:
        _apply_ws_type_qualifiers(dimensions, ws_records, skipped)

    dat_labels = Sequence_TDF_Label()
    dim_tol_tool.GetDatumLabels(dat_labels)
    datums: list[PmiDatum] = []
    for idx in range(1, dat_labels.Length() + 1):
        lbl = dat_labels.Value(idx)
        dat_attr = _find_attr(lbl, XCAFDoc_Datum)
        if dat_attr is None:
            continue
        known_entries.add(_label_entry(lbl))
        datums.append(
            _parse_datum(
                lbl,
                dat_attr.GetObject(),
                dim_tol_tool,
                shape_tool,
                faces,
                edges,
                vertices,
                warnings,
            )
        )

    gt_labels = Sequence_TDF_Label()
    dim_tol_tool.GetGeomToleranceLabels(gt_labels)
    geom_tols: list[PmiGeomTolerance] = []
    for idx in range(1, gt_labels.Length() + 1):
        lbl = gt_labels.Value(idx)
        gt_attr = _find_attr(lbl, XCAFDoc_GeomTolerance)
        if gt_attr is None:
            continue
        known_entries.add(_label_entry(lbl))
        geom_tols.append(
            _parse_geom_tolerance(
                lbl, gt_attr.GetObject(), dim_tol_tool, shape_tool, faces, edges, vertices, warnings
            )
        )

    pres_map = IndexedDataMap_TDF_Label_TopoDS_Shape()
    dim_tol_tool.GetGDTPresentations(pres_map)
    standalone_presentations: list[PmiPresentation] = []
    for idx in range(1, pres_map.Extent() + 1):
        entry = _label_entry(pres_map.FindKey(idx))
        if entry in known_entries:
            continue
        pres = _extract_presentation_from_shape(
            pres_map.FindFromIndex(idx),
            name=entry,
            source_kind="standalone",
            plane=None,
            warnings=warnings,
        )
        if pres is not None:
            standalone_presentations.append(pres)

    return StepPmiDocument(
        shape=bd_shape,
        dimensions=tuple(dimensions),
        geometric_tolerances=tuple(geom_tols),
        datums=tuple(datums),
        presentations=tuple(standalone_presentations),
        warnings=tuple(warnings),
        skipped=tuple(skipped),
        source_path=step_path,
    )
