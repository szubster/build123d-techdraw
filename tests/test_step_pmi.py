"""Tests for STEP AP242 semantic PMI ingestion and 2D drawing projection (TD-13)."""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import build123d as bd
import pytest
from build123d.topology import Shape
from ezdxf.filemanagement import readfile as read_dxf
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakeVertex,
)
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.collections import Array1_gp_Pnt, Sequence_TDF_Label
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt, gp_Trsf, gp_Vec
from OCP.Interface import Interface_Static
from OCP.Poly import Poly_Polygon3D
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Controller
from OCP.TCollection import TCollection_ExtendedString, TCollection_HAsciiString
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS, TopoDS_Compound, TopoDS_Edge, TopoDS_Shape
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDimTolObjects import (
    XCAFDimTolObjects_DatumObject,
    XCAFDimTolObjects_DimensionFormVariance,
    XCAFDimTolObjects_DimensionGrade,
    XCAFDimTolObjects_DimensionObject,
    XCAFDimTolObjects_DimensionQualifier,
    XCAFDimTolObjects_DimensionType,
    XCAFDimTolObjects_GeomToleranceMatReqModif,
    XCAFDimTolObjects_GeomToleranceObject,
    XCAFDimTolObjects_GeomToleranceType,
    XCAFDimTolObjects_GeomToleranceTypeValue,
)
from OCP.XCAFDoc import (
    XCAFDoc_Datum,
    XCAFDoc_Dimension,
    XCAFDoc_DocumentTool,
    XCAFDoc_GeomTolerance,
)

from build123d_techdraw import (
    THEME_COLORS,
    AngularDimension,
    BuildDrawing,
    DatumFeatureSymbol,
    DiameterDimension,
    DrawingSheet,
    DXFRenderer,
    FeatureControlFrame,
    GDTCharacteristic,
    GraphicPmi,
    LinearDimension,
    MultiviewOptions,
    PmiDatum,
    PmiDatumRef,
    PmiDimension,
    PmiGeometryRef,
    PmiGeomTolerance,
    PmiPresentation,
    PmiProjectionOptions,
    ProjectPmi,
    SheetSize,
    StandardMultiview,
    StepPmiDocument,
    Theme,
    Tolerance,
    ViewType,
    add_standard_multiview,
    project_pmi,
    read_step_pmi,
    run_sheet_lint,
)
from build123d_techdraw.annotations.pmi_presentation import extract_presentation_geometry
from build123d_techdraw.annotations.resolver import resolve_angle_to_sheet
from build123d_techdraw.cli import _report_pmi_diagnostics
from build123d_techdraw.renderers.pdf import _get_unicode_glyph_charproc, _resolve_css_var


def _make_plate_with_hole() -> Shape[Any]:
    """Create an 80x50x12 machined plate with a centered-Y offset Ø12 through-hole."""
    with bd.BuildPart() as bp:
        bd.Box(80, 50, 12)
        with bd.Locations((15, 0, 0)):
            bd.Cylinder(6, 12, mode=bd.Mode.SUBTRACT)
    assert bp.part is not None
    return bp.part


def _new_plate_xcaf_doc() -> tuple[Shape[Any], TDocStd_Document, Any, dict[str, Any]]:
    """Build an AP242 XCAF document for the test plate with labeled reference faces."""
    STEPControl_Controller.Init_s()
    assert Interface_Static.SetCVal_s("write.step.schema", "AP242DIS")
    plate = _make_plate_with_hole()
    app = XCAFApp_Application.GetApplication_s()
    fmt = TCollection_ExtendedString("MDTV-XCAF")
    doc = TDocStd_Document(fmt)
    app.NewDocument(fmt, doc)
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    dt = XCAFDoc_DocumentTool.DimTolTool_s(doc.Main())
    shape_lbl = st.AddShape(plate.wrapped, False)
    planar = [f for f in plate.faces() if f.geom_type == bd.GeomType.PLANE]
    cyls = [f for f in plate.faces() if f.geom_type == bd.GeomType.CYLINDER]
    assert len(cyls) == 1
    labels = {
        "bot": st.AddSubShape(shape_lbl, min(planar, key=lambda f: f.center().Z).wrapped),
        "top": st.AddSubShape(shape_lbl, max(planar, key=lambda f: f.center().Z).wrapped),
        "left": st.AddSubShape(shape_lbl, min(planar, key=lambda f: f.center().X).wrapped),
        "right": st.AddSubShape(shape_lbl, max(planar, key=lambda f: f.center().X).wrapped),
        "front": st.AddSubShape(shape_lbl, min(planar, key=lambda f: f.center().Y).wrapped),
        "hole": st.AddSubShape(shape_lbl, cyls[0].wrapped),
    }
    return plate, doc, dt, labels


def _write_ap242_fixture(step_path: Path) -> Shape[Any]:
    """Write a real STEP AP242 file containing semantic datums, GD&T, and dimensions."""
    plate, doc, dt, lbls = _new_plate_xcaf_doc()
    lbl_bot, lbl_top = lbls["bot"], lbls["top"]
    lbl_left, lbl_right = lbls["left"], lbls["right"]
    lbl_front, lbl_hole = lbls["front"], lbls["hole"]

    # Datums A (bottom), B (front)
    def _add_datum(face_lbl: object, name: str, pos: int) -> object:
        d_lbl = dt.AddDatum()
        d_obj = XCAFDimTolObjects_DatumObject()
        d_obj.SetName(TCollection_HAsciiString(name))
        d_obj.SetPosition(pos)
        XCAFDoc_Datum.Set_s(d_lbl).SetObject(d_obj)
        seq = Sequence_TDF_Label()
        seq.Append(face_lbl)  # type: ignore[arg-type]
        dt.SetDatum(seq, d_lbl)
        return d_lbl

    dat_a = _add_datum(lbl_bot, "A", 1)
    dat_b = _add_datum(lbl_front, "B", 2)

    # GD&T: Flatness 0.02 on top face (no datum)
    gt_flat = dt.AddGeomTolerance()
    flat_obj = XCAFDimTolObjects_GeomToleranceObject()
    flat_obj.SetType(
        XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Flatness
    )
    flat_obj.SetValue(0.02)
    XCAFDoc_GeomTolerance.Set_s(gt_flat).SetObject(flat_obj)
    dt.SetGeomTolerance(lbl_top, gt_flat)

    # GD&T: Parallelism 0.05 | A on top face
    gt_par = dt.AddGeomTolerance()
    par_obj = XCAFDimTolObjects_GeomToleranceObject()
    par_obj.SetType(
        XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Parallelism
    )
    par_obj.SetValue(0.05)
    XCAFDoc_GeomTolerance.Set_s(gt_par).SetObject(par_obj)
    dt.SetGeomTolerance(lbl_top, gt_par)
    dt.SetDatumToGeomTol(dat_a, gt_par)  # type: ignore[arg-type]

    # GD&T: Position Ø0.1 M | A | B on hole cylinder
    gt_pos = dt.AddGeomTolerance()
    pos_obj = XCAFDimTolObjects_GeomToleranceObject()
    pos_obj.SetType(
        XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Position
    )
    pos_obj.SetValue(0.1)
    pos_obj.SetTypeOfValue(
        XCAFDimTolObjects_GeomToleranceTypeValue.XCAFDimTolObjects_GeomToleranceTypeValue_Diameter
    )
    pos_obj.SetMaterialRequirementModifier(
        XCAFDimTolObjects_GeomToleranceMatReqModif.XCAFDimTolObjects_GeomToleranceMatReqModif_M
    )
    XCAFDoc_GeomTolerance.Set_s(gt_pos).SetObject(pos_obj)
    dt.SetGeomTolerance(lbl_hole, gt_pos)
    dt.SetDatumToGeomTol(dat_a, gt_pos)  # type: ignore[arg-type]
    dt.SetDatumToGeomTol(dat_b, gt_pos)  # type: ignore[arg-type]

    # Linear dimension 80 ±0.2 (symmetric)
    dim_len = dt.AddDimension()
    len_obj = XCAFDimTolObjects_DimensionObject()
    len_obj.SetType(
        XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance
    )
    len_obj.SetValue(80.0)
    len_obj.SetUpperTolValue(0.2)
    len_obj.SetLowerTolValue(-0.2)
    XCAFDoc_Dimension.Set_s(dim_len).SetObject(len_obj)
    dt.SetDimension(lbl_left, lbl_right, dim_len)

    # Linear dimension 12 +0.2 / -0.1 (bilateral)
    dim_thk = dt.AddDimension()
    thk_obj = XCAFDimTolObjects_DimensionObject()
    thk_obj.SetType(
        XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance
    )
    thk_obj.SetValue(12.0)
    thk_obj.SetUpperTolValue(0.2)
    thk_obj.SetLowerTolValue(-0.1)
    XCAFDoc_Dimension.Set_s(dim_thk).SetObject(thk_obj)
    dt.SetDimension(lbl_bot, lbl_top, dim_thk)

    # Diameter dimension Ø12 H7
    dim_dia = dt.AddDimension()
    dia_obj = XCAFDimTolObjects_DimensionObject()
    dia_obj.SetType(XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Size_Diameter)
    dia_obj.SetValue(12.0)
    dia_obj.SetClassOfTolerance(
        True,
        XCAFDimTolObjects_DimensionFormVariance.XCAFDimTolObjects_DimensionFormVariance_H,
        XCAFDimTolObjects_DimensionGrade.XCAFDimTolObjects_DimensionGrade_IT7,
    )
    XCAFDoc_Dimension.Set_s(dim_dia).SetObject(dia_obj)
    dt.SetDimension(lbl_hole, dim_dia)

    # Angular dimension 90° between bottom and front
    dim_ang = dt.AddDimension()
    ang_obj = XCAFDimTolObjects_DimensionObject()
    ang_obj.SetType(
        XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_Angular
    )
    ang_obj.SetValue(math.radians(90.0))
    XCAFDoc_Dimension.Set_s(dim_ang).SetObject(ang_obj)
    dt.SetDimension(lbl_bot, lbl_front, dim_ang)

    writer = STEPCAFControl_Writer()
    writer.SetDimTolMode(True)
    writer.SetNameMode(True)
    assert writer.Transfer(doc, STEPControl_AsIs)
    writer.Write(str(step_path))

    return plate


def test_read_step_pmi_roundtrip_and_tshape_identity(tmp_path: Path) -> None:
    step_file = tmp_path / "plate_ap242.step"
    _write_ap242_fixture(step_file)

    pmi = read_step_pmi(step_file)
    assert pmi.source_path == step_file
    assert pmi.warnings == ()

    # Every referenced face must share TShape identity (IsSame) with pmi.shape.faces().
    shape_faces = list(pmi.shape.faces())
    all_refs = [
        ref
        for group in (pmi.dimensions, pmi.geometric_tolerances, pmi.datums)
        for item in group
        for ref in item.refs
    ]
    assert all_refs
    for ref in all_refs:
        if ref.shape_kind == "face":
            assert any(f.wrapped.IsSame(ref.shape.wrapped) for f in shape_faces)

    # Datums A and B
    datum_labels = {d.label for d in pmi.datums}
    assert {"A", "B"}.issubset(datum_labels)

    # Geometric tolerances and modifiers
    by_char = {gt.characteristic: gt for gt in pmi.geometric_tolerances}
    assert GDTCharacteristic.FLATNESS in by_char
    assert by_char[GDTCharacteristic.FLATNESS].formatted_tolerance() == "0.02"
    assert GDTCharacteristic.PARALLELISM in by_char
    assert [d.label for d in by_char[GDTCharacteristic.PARALLELISM].datum_refs] == ["A"]
    assert GDTCharacteristic.POSITION in by_char
    pos_gt = by_char[GDTCharacteristic.POSITION]
    assert pos_gt.formatted_tolerance() == "⌀0.1 Ⓜ"
    assert [d.label for d in pos_gt.datum_refs] == ["A", "B"]

    # Dimensions (linear symmetric/bilateral, diameter ISO 286 fit, angular degrees)
    linear_by_val = {round(d.value, 2): d for d in pmi.dimensions if d.kind == "linear"}
    assert 80.0 in linear_by_val
    assert linear_by_val[80.0].tolerance == "±0.2"
    assert 12.0 in linear_by_val
    assert linear_by_val[12.0].tolerance == "+0.2 / -0.1"

    dia_dims = [d for d in pmi.dimensions if d.kind == "diameter"]
    assert len(dia_dims) == 1
    assert dia_dims[0].value == pytest.approx(12.0)
    assert dia_dims[0].fit_class is not None
    assert dia_dims[0].fit_class.startswith("H")
    # Cylindrical face center must lie on the hole axis (15, 0, 0), never on the cylinder wall.
    assert dia_dims[0].refs[0].center == pytest.approx((15.0, 0.0, 0.0), abs=1e-4)

    ang_dims = [d for d in pmi.dimensions if d.kind == "angular"]
    assert len(ang_dims) == 1
    assert ang_dims[0].value == pytest.approx(90.0, abs=1e-4)


def test_read_step_pmi_iso_signed_tolerance_and_h7_fit(tmp_path: Path) -> None:
    """Verify standard ISO 10303-242 signed TOLERANCE_VALUE and H7 fit decoding."""
    raw_path = tmp_path / "raw_ap242.step"
    _write_ap242_fixture(raw_path)
    text = raw_path.read_text(encoding="utf-8")
    # Patch OCCT writer's LIMITS_AND_FITS grade quirk ('9' -> '7') and write signed bounds.
    text = text.replace(
        "LIMITS_AND_FITS('H','hole','9','')",
        "LIMITS_AND_FITS('H','hole','7','')",
    ).replace(
        "MEASURE_WITH_UNIT(0.1,#",
        "MEASURE_WITH_UNIT(LENGTH_MEASURE(-0.1),#",
    )
    iso_path = tmp_path / "iso_ap242.step"
    iso_path.write_text(text, encoding="utf-8")

    pmi = read_step_pmi(iso_path)
    dia_dims = [d for d in pmi.dimensions if d.kind == "diameter"]
    assert len(dia_dims) == 1
    assert dia_dims[0].fit_class == "H7"
    assert dia_dims[0].tolerance == "H7"

    lin_12 = next(d for d in pmi.dimensions if d.kind == "linear" and math.isclose(d.value, 12.0))
    assert lin_12.tolerance == "+0.2 / -0.1"
    assert lin_12.upper_tol == pytest.approx(0.2)
    assert lin_12.lower_tol == pytest.approx(-0.1)


def test_read_step_pmi_plain_step_and_errors(tmp_path: Path) -> None:
    plain_path = tmp_path / "plain.step"
    bd.export_step(bd.Box(20, 10, 5), str(plain_path))
    pmi = read_step_pmi(plain_path)
    assert pmi.dimensions == ()
    assert pmi.geometric_tolerances == ()
    assert pmi.datums == ()
    assert pmi.warnings == ()

    with pytest.raises(FileNotFoundError):
        read_step_pmi(tmp_path / "missing.step")

    bad_path = tmp_path / "bad.step"
    bad_path.write_text("NOT A VALID STEP FILE", encoding="utf-8")
    with pytest.raises(ValueError, match="Failed to read STEP file"):
        read_step_pmi(bad_path)


def test_resolve_angle_to_sheet_edge_on_planar_faces() -> None:
    """Two perpendicular planar faces seen edge-on resolve to their 90° corner."""
    box = bd.Box(80, 50, 12)
    f_bot = min(box.faces(), key=lambda f: f.center().Z)
    f_front = min(box.faces(), key=lambda f: f.center().Y)

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(sheet, box, options=MultiviewOptions(auto_dimensions=False, scale=1.0))
    right_view = next(v for v in sheet.views if v.view_type == ViewType.RIGHT)

    apex, a1, a2, angle_val = resolve_angle_to_sheet(f_bot, f_front, right_view)
    sweep = (a2 - a1) % 360.0
    assert sweep == pytest.approx(90.0, abs=1e-4)
    assert angle_val == pytest.approx(90.0, abs=1e-4)
    assert apex[0] == pytest.approx(right_view.min_x, abs=0.5)
    assert apex[1] == pytest.approx(right_view.max_y, abs=0.5)


def test_pdf_unicode_gdt_glyphs_avoid_tofu_box(monkeypatch: pytest.MonkeyPatch) -> None:
    """ISO 1101/5459 GD&T, datum-target, and modifier glyphs resolve to real outlines in PDF."""
    import os

    import matplotlib
    from matplotlib import ft2font

    import build123d_techdraw.renderers.pdf as pdf_mod

    tofu_stream = b"600 0 60 0 540 700 d1 60 0 480 700 re 110 50 380 600 re f*"
    glyphs = "⌀⌖⏥—○⌭⌓⌒⟂∥∠◎⌯↗⇗⌰□⊥×−–ⓂⓁⓈⒻⓅⓉⓊⒶⓍⓏⓇⒺⒸ"

    # Also verify with only matplotlib's bundled STIXGeneral fallback (simulates minimal CI hosts).
    stix_path = os.path.join(matplotlib.get_data_path(), "fonts", "ttf", "STIXGeneral.ttf")
    for bundled_only in (False, True):
        if bundled_only:
            monkeypatch.setattr(pdf_mod, "_SYMBOL_FT_CACHE", [ft2font.FT2Font(stix_path)])
            monkeypatch.setattr(pdf_mod, "_GLYPH_OUTLINE_CACHE", {})
        for bold in (False, True):
            for ch in glyphs:
                _, _, stream = _get_unicode_glyph_charproc(ord(ch), bold=bold)
                assert stream != tofu_stream, (
                    f"Glyph {ch!r} (U+{ord(ch):04X}, bold={bold}, bundled_only={bundled_only}) "
                    "fell back to tofu box"
                )


def test_project_pmi_multiview_lint_and_export(tmp_path: Path) -> None:
    step_file = tmp_path / "plate_ap242.step"
    _write_ap242_fixture(step_file)
    pmi = read_step_pmi(step_file)

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        sheet,
        pmi.shape,
        options=MultiviewOptions(auto_dimensions=False, scale=1.0),
    )
    report = sheet.add_pmi(pmi)

    assert report.projected
    assert any(isinstance(a, DatumFeatureSymbol) for a in report.projected)
    assert any(isinstance(a, FeatureControlFrame) for a in report.projected)
    assert any(isinstance(a, LinearDimension) for a in report.projected)
    assert any(isinstance(a, DiameterDimension) for a in report.projected)
    ang_dims = [a for a in report.projected if isinstance(a, AngularDimension)]
    assert len(ang_dims) == 1
    assert (ang_dims[0].end_angle_deg - ang_dims[0].start_angle_deg) % 360.0 == pytest.approx(
        90.0, abs=1e-4
    )
    assert report.lint_issues == run_sheet_lint(sheet)
    assert report.is_lint_clean, report.lint_issues

    # Verify view affinity & ISO 5459 datum placement:
    # - Datum A sits on an edge-on view pointing outward ("down"), never inside material.
    # - Datum B pushes TOP's movable label below its frame.
    # - FLATNESS sits on an edge-on view (FRONT/RIGHT), hole POSITION on TOP.
    for ann in report.projected:
        if isinstance(ann, DatumFeatureSymbol) and ann.view is not None:
            if ann.label == "A":
                assert ann.direction == "down"
                assert ann.view.view_type in (ViewType.FRONT, ViewType.RIGHT)
            elif ann.label == "B" and ann.view.view_type == ViewType.TOP:
                assert ann.direction == "down"
                assert ann.view.view_label_pos is not None
                assert ann.view.view_label_pos[1] > ann.bounding_box_2d()[3]
        elif isinstance(ann, FeatureControlFrame) and ann.view is not None:
            if ann.characteristic == GDTCharacteristic.FLATNESS:
                assert ann.view.view_type in (ViewType.FRONT, ViewType.RIGHT)
            elif ann.characteristic == GDTCharacteristic.POSITION:
                assert ann.view.view_type == ViewType.TOP
                # Frame stays outside the TOP view and attaches to the hole circumference.
                fx1, _fy1, fx2, _fy2 = ann.bounding_box_2d()
                assert fx1 >= ann.view.max_x or fx2 <= ann.view.min_x
                hole_xy = ann.view.to_sheet_3d(15.0, 0.0, 0.0)
                assert ann.leader_target is not None
                assert math.hypot(
                    ann.leader_target[0] - hole_xy[0], ann.leader_target[1] - hole_xy[1]
                ) == pytest.approx(6.0 * ann.view.scale, abs=0.3)

    # Diameter dimension must be centered on the hole axis (15, 0, 0), not its wall.
    dia_ann = next(a for a in report.projected if isinstance(a, DiameterDimension))
    assert dia_ann.view is not None
    expected_hole_xy = dia_ann.view.to_sheet_3d(15.0, 0.0, 0.0)
    assert dia_ann.center == pytest.approx(expected_hole_xy, abs=0.2)

    # Two FCFs on the same top face must spread onto distinct leader targets.
    front_fcfs = [
        a
        for a in report.projected
        if isinstance(a, FeatureControlFrame)
        and a.view is not None
        and a.view.view_type == ViewType.FRONT
    ]
    assert len(front_fcfs) == 2
    t0, t1 = front_fcfs[0].leader_target, front_fcfs[1].leader_target
    assert t0 is not None and t1 is not None
    assert math.hypot(t0[0] - t1[0], t0[1] - t1[1]) >= 5.0

    # Verify SVG & DXF export contain GD&T / datum geometry cleanly.
    svg = sheet.to_svg()
    assert 'class="gdt-fcf"' in svg
    assert 'class="datum-symbol"' in svg
    dxf_path = tmp_path / "plate_pmi.dxf"
    sheet.export_dxf(str(dxf_path))
    doc = read_dxf(str(dxf_path))
    assert "ANNOTATIONS" in doc.layers
    assert "DIMENSIONS" in doc.layers


def test_builder_and_algebraic_project_pmi_parity(tmp_path: Path) -> None:
    step_file = tmp_path / "plate_ap242.step"
    _write_ap242_fixture(step_file)
    pmi = read_step_pmi(step_file)

    with BuildDrawing(SheetSize.A3_LANDSCAPE) as builder_sheet:
        StandardMultiview(pmi.shape, options=MultiviewOptions(auto_dimensions=False, scale=1.0))
        directive = ProjectPmi(pmi)

    alg_sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        alg_sheet,
        pmi.shape,
        options=MultiviewOptions(auto_dimensions=False, scale=1.0),
    )
    alg_directive = ProjectPmi(pmi)
    alg_sheet += alg_directive

    assert directive.report is not None
    assert alg_directive.report is not None
    # Probes inside BuildDrawing must never leak into sheet.annotations.
    assert len(builder_sheet.annotations) == len(alg_sheet.annotations)
    assert len(directive.report.projected) == len(alg_directive.report.projected)
    assert directive.report.is_lint_clean, directive.report.lint_issues
    assert alg_directive.report.is_lint_clean, alg_directive.report.lint_issues


def test_project_pmi_skip_and_warning_edge_cases() -> None:
    box = bd.Box(40, 20, 10)
    top_face = max(box.faces(), key=lambda f: f.center().Z)
    face_ref = PmiGeometryRef(
        shape=top_face,
        shape_kind="face",
        center=(0.0, 0.0, 5.0),
        normal=(0.0, 0.0, 1.0),
    )
    pmi = StepPmiDocument(
        shape=box,
        dimensions=(PmiDimension(kind="unsupported", xcaf_type="Size_CurveLength", value=12.0),),
        datums=(PmiDatum(label="A1", is_datum_target=True, refs=(face_ref,)),),
        geometric_tolerances=(
            PmiGeomTolerance(
                characteristic=GDTCharacteristic.FLATNESS,
                xcaf_type="Flatness",
                value=0.05,
                datum_refs=(PmiDatumRef(label="A", position=1),),
                refs=(face_ref,),
            ),
            PmiGeomTolerance(
                characteristic=GDTCharacteristic.POSITION,
                xcaf_type="Position",
                value=0.1,
                datum_refs=(
                    PmiDatumRef(label="A", position=1),
                    PmiDatumRef(label="B", position=2),
                    PmiDatumRef(label="C", position=3),
                    PmiDatumRef(label="D", position=4),
                ),
                refs=(face_ref,),
            ),
        ),
    )

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(sheet, box, options=MultiviewOptions(auto_dimensions=False, scale=1.0))
    sheet.views[0].rotation_angle_deg = 15.0
    report = project_pmi(sheet, pmi, options=PmiProjectionOptions(run_lint=True))

    assert len(report.projected) == 1
    assert isinstance(report.projected[0], FeatureControlFrame)
    assert any("Datum target" in s for s in report.skipped)
    assert any("Unsupported dimension" in s for s in report.skipped)
    assert any("invalid ISO 1101 form tolerance" in s for s in report.skipped)
    assert any("truncated to 3" in w for w in report.warnings)
    assert any("rotated" in w for w in report.warnings)


def _write_ted_ref_ap242_fixture(
    step_path: Path,
    *,
    lin80_descs: tuple[tuple[str, str], ...] = (),
    lin12_descs: tuple[tuple[str, str], ...] = (),
    dia12_descs: tuple[tuple[str, str], ...] = (),
    ang90_descs: tuple[tuple[str, str], ...] = (),
    lin80_qualifier: XCAFDimTolObjects_DimensionQualifier | None = None,
    lin12_qualifier: XCAFDimTolObjects_DimensionQualifier | None = None,
    duplicate_lin12: bool = False,
    lin80_sym_tol: float | None = None,
) -> Shape[Any]:
    """Write a minimal AP242 STEP fixture with configurable TED/reference modifiers."""
    plate, doc, dt, lbls = _new_plate_xcaf_doc()

    def _add_dim(
        dim_type: XCAFDimTolObjects_DimensionType,
        val: float,
        targets: tuple[Any, ...],
        *,
        descs: tuple[tuple[str, str], ...] = (),
        qualifier: XCAFDimTolObjects_DimensionQualifier | None = None,
        sym_tol: float | None = None,
    ) -> None:
        d_lbl = dt.AddDimension()
        obj = XCAFDimTolObjects_DimensionObject()
        obj.SetType(dim_type)
        obj.SetValue(val)
        if sym_tol is not None:
            obj.SetUpperTolValue(sym_tol)
            obj.SetLowerTolValue(-sym_tol)
        if qualifier is not None:
            obj.SetQualifier(qualifier)
        for desc_text, desc_name in descs:
            obj.AddDescription(
                TCollection_HAsciiString(desc_text), TCollection_HAsciiString(desc_name)
            )
        XCAFDoc_Dimension.Set_s(d_lbl).SetObject(obj)
        dt.SetDimension(*targets, d_lbl)

    lin_t = XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance
    _add_dim(
        lin_t,
        80.0,
        (lbls["left"], lbls["right"]),
        descs=lin80_descs,
        qualifier=lin80_qualifier,
        sym_tol=lin80_sym_tol,
    )
    _add_dim(lin_t, 12.0, (lbls["bot"], lbls["top"]), descs=lin12_descs, qualifier=lin12_qualifier)
    if duplicate_lin12:
        _add_dim(lin_t, 12.0, (lbls["bot"], lbls["top"]))
    _add_dim(
        XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Size_Diameter,
        12.0,
        (lbls["hole"],),
        descs=dia12_descs,
    )
    _add_dim(
        XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_Angular,
        math.radians(90.0),
        (lbls["bot"], lbls["front"]),
        descs=ang90_descs,
    )

    writer = STEPCAFControl_Writer()
    writer.SetDimTolMode(True)
    writer.SetNameMode(True)
    assert writer.Transfer(doc, STEPControl_AsIs)
    writer.Write(str(step_path))
    return plate


def test_read_and_project_step_pmi_basic_and_reference_descriptions(tmp_path: Path) -> None:
    """Canonical CAx-IF DESCRIPTIVE_REPRESENTATION_ITEM('dimensional note', 'theoretical'|'auxiliary')."""
    step_file = tmp_path / "ted_ref_desc.step"
    _write_ted_ref_ap242_fixture(
        step_file,
        lin80_descs=(("theoretical", "dimensional note"),),
        lin12_descs=(("auxiliary", "dimensional note"),),
        dia12_descs=(("auxiliary", ""),),
        ang90_descs=(("theoretical", "dimensional note"),),
    )

    pmi = read_step_pmi(step_file)
    assert pmi.skipped == ()
    assert pmi.warnings == ()

    by_key = {(d.kind, round(d.value, 2)): d for d in pmi.dimensions}
    assert by_key[("linear", 80.0)].basic is True
    assert by_key[("linear", 80.0)].reference is False
    assert by_key[("linear", 12.0)].basic is False
    assert by_key[("linear", 12.0)].reference is True
    assert by_key[("diameter", 12.0)].reference is True
    assert by_key[("angular", 90.0)].basic is True

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        sheet, pmi.shape, options=MultiviewOptions(auto_dimensions=False, scale=1.0)
    )
    report = project_pmi(sheet, pmi, options=PmiProjectionOptions(run_lint=True))
    assert report.skipped == []
    assert report.is_lint_clean, report.lint_issues

    proj_linear = [a for a in report.projected if isinstance(a, LinearDimension)]
    proj_dia = [a for a in report.projected if isinstance(a, DiameterDimension)]
    proj_ang = [a for a in report.projected if isinstance(a, AngularDimension)]
    assert any(d.basic and d.nominal == pytest.approx(80.0) for d in proj_linear)
    assert any(d.reference and d.nominal == pytest.approx(12.0) for d in proj_linear)
    assert len(proj_dia) == 1 and proj_dia[0].reference is True
    assert len(proj_ang) == 1 and proj_ang[0].basic is True

    svg = sheet.to_svg()
    assert "(12)" in svg
    assert "(⌀12)" in svg
    assert "<rect " in svg and 'class="dim-line"' in svg


def test_read_step_pmi_ws_type_qualifier_roundtrip(tmp_path: Path) -> None:
    """WS().Model() recovers TYPE_QUALIFIER('theoretical'|'auxiliary') dropped by OCCT XCAF."""
    step_file = tmp_path / "ted_ref_qri.step"
    _write_ted_ref_ap242_fixture(
        step_file,
        lin80_qualifier=XCAFDimTolObjects_DimensionQualifier.XCAFDimTolObjects_DimensionQualifier_Max,
        lin12_qualifier=XCAFDimTolObjects_DimensionQualifier.XCAFDimTolObjects_DimensionQualifier_Min,
    )
    raw = step_file.read_text(encoding="utf-8")
    assert "TYPE_QUALIFIER('maximum')" in raw and "TYPE_QUALIFIER('minimum')" in raw
    patched = raw.replace("TYPE_QUALIFIER('maximum')", "TYPE_QUALIFIER('theoretical')", 1).replace(
        "TYPE_QUALIFIER('minimum')", "TYPE_QUALIFIER('auxiliary')", 1
    )
    step_file.write_text(patched, encoding="utf-8")

    pmi = read_step_pmi(step_file)
    assert pmi.skipped == ()
    by_key = {(d.kind, round(d.value, 2)): d for d in pmi.dimensions}
    assert by_key[("linear", 80.0)].basic is True
    assert by_key[("linear", 80.0)].skip_reason is None
    assert by_key[("linear", 12.0)].reference is True
    assert by_key[("linear", 12.0)].skip_reason is None


def test_read_step_pmi_fail_loud_ambiguous_and_conflicting_modifiers(tmp_path: Path) -> None:
    """Fail-loud policy: non-canonical, conflicting, and ambiguous variants go to report.skipped."""
    # 1. Non-canonical descriptions & conflicting theoretical + auxiliary on same dimension
    bad_desc = tmp_path / "bad_desc.step"
    _write_ted_ref_ap242_fixture(
        bad_desc,
        lin80_descs=(("basic", "dimensional note"),),
        lin12_descs=(("theoretical", "dimensional note"), ("auxiliary", "dimensional note")),
        dia12_descs=(("theoretical", "custom_tag"),),
    )
    pmi_bad = read_step_pmi(bad_desc)
    by_key = {(d.kind, round(d.value, 2)): d for d in pmi_bad.dimensions}
    assert by_key[("linear", 80.0)].skip_reason is not None
    assert by_key[("linear", 80.0)].basic is False
    lin12_skip = by_key[("linear", 12.0)].skip_reason
    assert lin12_skip is not None and "Conflicting" in lin12_skip
    assert by_key[("diameter", 12.0)].skip_reason is not None
    assert by_key[("angular", 90.0)].skip_reason is None

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        sheet, pmi_bad.shape, options=MultiviewOptions(auto_dimensions=False, scale=1.0)
    )
    report = project_pmi(sheet, pmi_bad, options=PmiProjectionOptions(run_lint=False))
    assert len(report.skipped) == 3
    assert len(report.projected) == 1
    assert isinstance(report.projected[0], AngularDimension)

    # 2. Ambiguous TYPE_QUALIFIER('theoretical') when two linear 12.0 dims exist + unsupported 'reference'
    ambig_qri = tmp_path / "ambig_qri.step"
    _write_ted_ref_ap242_fixture(
        ambig_qri,
        lin80_qualifier=XCAFDimTolObjects_DimensionQualifier.XCAFDimTolObjects_DimensionQualifier_Max,
        lin12_qualifier=XCAFDimTolObjects_DimensionQualifier.XCAFDimTolObjects_DimensionQualifier_Min,
        duplicate_lin12=True,
    )
    patched = (
        ambig_qri.read_text(encoding="utf-8")
        .replace("TYPE_QUALIFIER('maximum')", "TYPE_QUALIFIER('reference')", 1)
        .replace("TYPE_QUALIFIER('minimum')", "TYPE_QUALIFIER('theoretical')", 1)
    )
    ambig_qri.write_text(patched, encoding="utf-8")
    pmi_ambig = read_step_pmi(ambig_qri)
    lin80 = next(d for d in pmi_ambig.dimensions if d.kind == "linear" and round(d.value) == 80)
    lin12s = [d for d in pmi_ambig.dimensions if d.kind == "linear" and round(d.value) == 12]
    assert lin80.skip_reason is not None and "TYPE_QUALIFIER" in lin80.skip_reason
    assert len(lin12s) == 2
    assert all(d.skip_reason is not None and "Ambiguous" in d.skip_reason for d in lin12s)

    # 3. ISO 129-1 warning on basic+tolerance (projects) & fail-loud on manual basic+reference
    warn_step = tmp_path / "basic_with_tol.step"
    _write_ted_ref_ap242_fixture(
        warn_step,
        lin80_descs=(("theoretical", "dimensional note"),),
        lin80_sym_tol=0.1,
    )
    pmi_warn = read_step_pmi(warn_step)
    sheet_w = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        sheet_w, pmi_warn.shape, options=MultiviewOptions(auto_dimensions=False, scale=1.0)
    )
    rep_w = project_pmi(sheet_w, pmi_warn, options=PmiProjectionOptions(run_lint=False))
    assert any("ISO 129-1 basic (TED)" in w and "tolerance" in w for w in rep_w.warnings)
    assert any(
        isinstance(a, LinearDimension) and a.basic and a.tolerance == "±0.1"
        for a in rep_w.projected
    )

    # Direct programmatic PmiDimension(basic=True, reference=True) must go to report.skipped
    manual_pmi = StepPmiDocument(
        shape=pmi_warn.shape,
        dimensions=(
            PmiDimension(
                kind="linear",
                xcaf_type="Location_LinearDistance",
                value=80.0,
                tolerance=Tolerance.symmetric(0.1),
                basic=True,
                reference=True,
            ),
        ),
    )
    sheet_m = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        sheet_m, manual_pmi.shape, options=MultiviewOptions(auto_dimensions=False, scale=1.0)
    )
    rep_m = project_pmi(sheet_m, manual_pmi, options=PmiProjectionOptions(run_lint=False))
    assert len(rep_m.projected) == 0
    assert any("Conflicting basic and reference" in s for s in rep_m.skipped)


def _make_presentation_compound(z_plane: float = 6.0) -> TopoDS_Compound:
    """Build a 3D tessellated presentation compound with stroke edges and a meshed face."""
    comp = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(comp)
    # 2D stroke rectangle + diagonal glyph on z = z_plane (in plate XY plane)
    builder.Add(
        comp,
        BRepBuilderAPI_MakeEdge(gp_Pnt(-10.0, -5.0, z_plane), gp_Pnt(10.0, -5.0, z_plane)).Edge(),
    )
    builder.Add(
        comp,
        BRepBuilderAPI_MakeEdge(gp_Pnt(10.0, -5.0, z_plane), gp_Pnt(10.0, 5.0, z_plane)).Edge(),
    )
    # Filled arrow/glyph face meshed with Poly_Triangulation
    face = BRepBuilderAPI_MakeFace(
        gp_Pln(gp_Pnt(0.0, 0.0, z_plane), gp_Dir(0.0, 0.0, 1.0)),
        -4.0,
        4.0,
        -2.0,
        2.0,
    ).Face()
    BRepMesh_IncrementalMesh(face, 0.1)
    builder.Add(comp, face)
    return comp


def _write_graphic_presentation_ap242_fixture(step_path: Path) -> Shape[Any]:
    """Write an AP242 fixture with graphic-only, semantic+presentation, and empty-datum PMI."""
    plate, doc, dt, lbls = _new_plate_xcaf_doc()

    # 1. Graphic-only unsupported dimension (CommonLabel) with GetPresentation() shape
    graphic_lbl = dt.AddDimension()
    graphic_obj = XCAFDimTolObjects_DimensionObject()
    graphic_obj.SetType(XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_CommonLabel)
    graphic_obj.SetPresentation(
        _make_presentation_compound(z_plane=6.0),
        TCollection_HAsciiString("GRAPHIC_NOTE"),
    )
    XCAFDoc_Dimension.Set_s(graphic_lbl).SetObject(graphic_obj)

    # 2. Semantic linear dimension (80 mm) that ALSO carries a presentation shape
    #    -> semantic projection must win without duplicating a GraphicPmi.
    sem_lbl = dt.AddDimension()
    sem_obj = XCAFDimTolObjects_DimensionObject()
    sem_obj.SetType(
        XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance
    )
    sem_obj.SetValue(80.0)
    sem_obj.SetPresentation(
        _make_presentation_compound(z_plane=6.0),
        TCollection_HAsciiString("SEMANTIC_80_PRES"),
    )
    XCAFDoc_Dimension.Set_s(sem_lbl).SetObject(sem_obj)
    dt.SetDimension(lbls["left"], lbls["right"], sem_lbl)

    # 3. Invalid ISO 1101 form tolerance referencing a datum with NO presentation -> stays skipped
    dat_lbl = dt.AddDatum()
    dat_obj = XCAFDimTolObjects_DatumObject()
    dat_obj.SetName(TCollection_HAsciiString("A"))
    dat_obj.SetPosition(1)
    XCAFDoc_Datum.Set_s(dat_lbl).SetObject(dat_obj)
    dat_seq = Sequence_TDF_Label()
    dat_seq.Append(lbls["bot"])
    dt.SetDatum(dat_seq, dat_lbl)

    bad_gt_lbl = dt.AddGeomTolerance()
    bad_gt_obj = XCAFDimTolObjects_GeomToleranceObject()
    bad_gt_obj.SetType(
        XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Flatness
    )
    bad_gt_obj.SetValue(0.05)
    XCAFDoc_GeomTolerance.Set_s(bad_gt_lbl).SetObject(bad_gt_obj)
    dt.SetGeomTolerance(lbls["top"], bad_gt_lbl)
    dt.SetDatumToGeomTol(dat_lbl, bad_gt_lbl)

    writer = STEPCAFControl_Writer()
    writer.SetDimTolMode(True)
    assert writer.Transfer(doc, STEPControl_AsIs)
    assert writer.Write(str(step_path))
    return plate


def test_step_ap242_graphic_presentation_fallback_roundtrip(tmp_path: Path) -> None:
    """Graphic-only GetPresentation() falls back cleanly via SheetView without duplicating semantic PMI."""
    step_path = tmp_path / "graphic_pmi.step"
    _write_graphic_presentation_ap242_fixture(step_path)

    pmi = read_step_pmi(step_path)
    assert len(pmi.dimensions) == 2
    assert len(pmi.geometric_tolerances) == 1

    graphic_dim = next(d for d in pmi.dimensions if d.kind == "unsupported")
    semantic_dim = next(d for d in pmi.dimensions if d.kind == "linear" and round(d.value) == 80)
    assert graphic_dim.presentation is not None
    assert not graphic_dim.presentation.is_empty
    assert graphic_dim.presentation.name == "GRAPHIC_NOTE"
    assert len(graphic_dim.presentation.polylines_3d) >= 2
    assert len(graphic_dim.presentation.triangles_3d) >= 2
    assert semantic_dim.presentation is not None
    assert pmi.geometric_tolerances[0].presentation is None

    # Project onto a multiview sheet at scale=1.0
    sheet_1x = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        sheet_1x, pmi.shape, options=MultiviewOptions(auto_dimensions=False, scale=1.0)
    )
    report_1x = project_pmi(sheet_1x, pmi, options=PmiProjectionOptions(run_lint=True))

    # Semantic 80 mm projected once; graphic-only CommonLabel fell back once (no duplication)
    assert sum(isinstance(a, LinearDimension) for a in report_1x.projected) == 1
    assert len(report_1x.graphic_fallbacks) == 1
    gpmi = report_1x.graphic_fallbacks[0]
    assert gpmi.name == "GRAPHIC_NOTE"
    assert gpmi.view is not None
    # XY-plane presentation must pick TOP view (true shape) rather than edge-on FRONT
    assert gpmi.view.view_type == ViewType.TOP
    assert any("GRAPHIC_NOTE" in w and "fallback" in w.lower() for w in report_1x.warnings)
    # Invalid flatness-with-datum without presentation stays skipped; CommonLabel moved out of skipped
    assert any("FLATNESS" in s for s in report_1x.skipped)
    assert not any("CommonLabel" in s for s in report_1x.skipped)

    # Verify projection passes through SheetView.to_sheet_3d (not raw 3D coords) and scales 2x
    bb_1x = gpmi.bounding_box_2d()
    assert bb_1x is not None
    p_lo = gpmi.view.to_sheet_3d(-10.0, -5.0, 6.0)
    p_hi = gpmi.view.to_sheet_3d(10.0, 5.0, 6.0)
    assert math.isclose(bb_1x[2] - bb_1x[0], abs(p_hi[0] - p_lo[0]) + 0.25, abs_tol=1e-2)
    assert math.isclose(bb_1x[3] - bb_1x[1], abs(p_hi[1] - p_lo[1]) + 0.25, abs_tol=1e-2)
    assert bb_1x[0] > 15.0  # placed in sheet coordinates, not raw (-10, -5) model coords

    sheet_2x = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        sheet_2x, pmi.shape, options=MultiviewOptions(auto_dimensions=False, scale=2.0)
    )
    report_2x = project_pmi(sheet_2x, pmi, options=PmiProjectionOptions(run_lint=False))
    assert len(report_2x.graphic_fallbacks) == 1
    bb_2x = report_2x.graphic_fallbacks[0].bounding_box_2d()
    assert bb_2x is not None
    assert math.isclose(
        (bb_2x[2] - bb_2x[0]) - 0.25, 2.0 * ((bb_1x[2] - bb_1x[0]) - 0.25), rel_tol=1e-2
    )

    # Rebinding to a different view updates projected bounds
    front_view = next(v for v in sheet_1x.views if v.view_type == ViewType.FRONT)
    gpmi._rebind_to_view(front_view)
    bb_front = gpmi.bounding_box_2d()
    assert bb_front is not None
    assert (bb_front[3] - bb_front[1]) < 1.0  # XY plane viewed edge-on in FRONT

    # Opt-out disables graphic fallback cleanly
    sheet_no_fb = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        sheet_no_fb, pmi.shape, options=MultiviewOptions(auto_dimensions=False, scale=1.0)
    )
    rep_no_fb = project_pmi(
        sheet_no_fb,
        pmi,
        options=PmiProjectionOptions(include_graphic_fallback=False, run_lint=False),
    )
    assert len(rep_no_fb.graphic_fallbacks) == 0
    assert any("CommonLabel" in s for s in rep_no_fb.skipped)


def test_extract_presentation_geometry_polygon3d_location_and_empty_guards() -> None:
    """Poly_Polygon3D edges, unmeshed faces, TopLoc transforms, and null/vertex shapes."""
    # Pure Poly_Polygon3D edge (no analytic curve) moved by translation (10, 20, 30)
    arr = Array1_gp_Pnt(1, 3)
    arr.SetValue(1, gp_Pnt(0.0, 0.0, 0.0))
    arr.SetValue(2, gp_Pnt(5.0, 0.0, 0.0))
    arr.SetValue(3, gp_Pnt(5.0, 4.0, 0.0))
    poly_edge = TopoDS_Edge()
    builder = BRep_Builder()
    builder.MakeEdge(poly_edge, Poly_Polygon3D(arr))
    trsf_e = gp_Trsf()
    trsf_e.SetTranslation(gp_Vec(10.0, 20.0, 30.0))
    moved_edge = TopoDS.Edge(poly_edge.Moved(TopLoc_Location(trsf_e)))

    # Unmeshed planar face moved by (5, 0, 0)
    raw_face = BRepBuilderAPI_MakeFace(
        gp_Pln(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), 0.0, 2.0, 0.0, 2.0
    ).Face()
    trsf_f = gp_Trsf()
    trsf_f.SetTranslation(gp_Vec(5.0, 0.0, 0.0))
    moved_face = TopoDS.Face(raw_face.Moved(TopLoc_Location(trsf_f)))

    comp = TopoDS_Compound()
    builder.MakeCompound(comp)
    builder.Add(comp, moved_edge)
    builder.Add(comp, moved_face)

    polylines, triangles = extract_presentation_geometry(comp)
    assert len(polylines) == 1
    assert polylines[0][0] == pytest.approx((10.0, 20.0, 30.0))
    assert polylines[0][-1] == pytest.approx((15.0, 24.0, 30.0))
    assert len(triangles) >= 2
    tri_xs = [pt[0] for tri in triangles for pt in tri]
    assert min(tri_xs) == pytest.approx(5.0, abs=1e-4)
    assert max(tri_xs) == pytest.approx(7.0, abs=1e-4)

    # Null and vertex-only shapes return empty geometry and GraphicPmi.from_shape fails loudly
    assert extract_presentation_geometry(TopoDS_Shape()) == ((), ())
    vtx = BRepBuilderAPI_MakeVertex(gp_Pnt(1.0, 2.0, 3.0)).Shape()
    assert extract_presentation_geometry(vtx) == ((), ())
    with pytest.raises(ValueError, match="at least one"):
        GraphicPmi.from_shape(TopoDS_Shape())


def test_graphic_pmi_svg_theme_dxf_pdf_linter_and_cli_diagnostics(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify SVG theme tokens (zero hex), CSS gating, DXF layer, PDF export, linter, and CLI."""
    plate = _make_plate_with_hole()

    # Sheet without GraphicPmi must NOT inject --pmi-presentation CSS (zero golden SVG churn)
    plain_sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        plain_sheet, plate, options=MultiviewOptions(auto_dimensions=False, scale=1.0)
    )
    plain_svg = plain_sheet.to_svg()
    assert "--pmi-presentation" not in plain_svg
    assert ".pmi-presentation" not in plain_svg

    # Standalone graphic-only StepPmiDocument (zero semantic entities)
    pres = PmiPresentation(
        polylines_3d=(((0.0, 0.0, 6.0), (20.0, 0.0, 6.0), (20.0, 10.0, 6.0)),),
        triangles_3d=(((0.0, 0.0, 6.0), (4.0, 0.0, 6.0), (2.0, 3.0, 6.0)),),
        name="STANDALONE_CALLOUT",
        source_kind="standalone",
    )
    doc = StepPmiDocument(shape=plate, presentations=(pres,), source_path=tmp_path / "g.step")
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(sheet, plate, options=MultiviewOptions(auto_dimensions=False, scale=1.0))
    report = project_pmi(sheet, doc, options=PmiProjectionOptions(run_lint=True))
    assert len(report.graphic_fallbacks) == 1
    assert report.is_lint_clean

    # CLI diagnostics emit INFO (not misleading WARNING) when graphic presentations exist
    _report_pmi_diagnostics(doc, report)
    err = capsys.readouterr().err
    assert "[PMI INFO]" in err
    assert "1 graphic presentation(s)" in err

    # SVG output in both DARK_BLUEPRINT and ISO_WHITE: theme tokens used, zero hard-coded hex in fragment
    for theme in (Theme.DARK_BLUEPRINT, Theme.ISO_WHITE):
        svg = sheet.to_svg(theme=theme)
        assert "--pmi-presentation:" in svg
        assert "var(--pmi-presentation)" in svg
        assert 'class="pmi-presentation-group"' in svg
        assert 'class="pmi-presentation"' in svg
        assert 'class="pmi-presentation-fill"' in svg
        group_match = re.search(
            r'<g class="pmi-presentation-group"[^>]*>.*?</g>', svg, flags=re.DOTALL
        )
        assert group_match is not None
        assert not re.search(r"#[0-9a-fA-F]{3,8}", group_match.group(0))

    # DXF export routes GraphicPmi paths onto dedicated PMI_PRESENTATION layer
    dxf_path = tmp_path / "graphic_pmi.dxf"
    DXFRenderer.export_sheet_to_dxf(sheet, str(dxf_path))
    dxf_doc = read_dxf(str(dxf_path))
    assert "PMI_PRESENTATION" in dxf_doc.layers
    pmi_entities = [e for e in dxf_doc.modelspace() if e.dxf.layer == "PMI_PRESENTATION"]
    assert len(pmi_entities) >= 2

    # PDF export & CSS variable resolver support both themes
    assert (
        _resolve_css_var("var(--pmi-presentation)", THEME_COLORS[Theme.DARK_BLUEPRINT])
        == THEME_COLORS[Theme.DARK_BLUEPRINT].pmi_presentation
    )
    assert (
        _resolve_css_var("var(--pmi-presentation)", THEME_COLORS[Theme.ISO_WHITE])
        == THEME_COLORS[Theme.ISO_WHITE].pmi_presentation
    )
    for theme in (Theme.DARK_BLUEPRINT, Theme.ISO_WHITE):
        pdf_path = tmp_path / f"graphic_pmi_{theme.value}.pdf"
        sheet.export_pdf(str(pdf_path), theme=theme)
        assert pdf_path.is_file() and pdf_path.stat().st_size > 500

    # Sheet linter detects out-of-bounds GraphicPmi via bounding_box_2d()
    oob_sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    add_standard_multiview(
        oob_sheet, plate, options=MultiviewOptions(auto_dimensions=False, scale=1.0)
    )
    top_view = next(v for v in oob_sheet.views if v.view_type == ViewType.TOP)
    GraphicPmi(
        polylines_3d=(((0.0, 0.0, 6.0), (500.0, 0.0, 6.0)),),
        view=top_view,
        name="OOB_CALLOUT",
    )
    issues = run_sheet_lint(oob_sheet)
    assert any(issue.code == "COLLISION_MARGIN" for issue in issues)
