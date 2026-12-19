"""Tests for STEP AP242 semantic PMI ingestion and 2D drawing projection (TD-13)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import build123d as bd
import pytest
from build123d.topology import Shape
from ezdxf.filemanagement import readfile as read_dxf
from OCP.collections import Sequence_TDF_Label
from OCP.Interface import Interface_Static
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Controller
from OCP.TCollection import TCollection_ExtendedString, TCollection_HAsciiString
from OCP.TDocStd import TDocStd_Document
from OCP.XCAFApp import XCAFApp_Application
from OCP.XCAFDimTolObjects import (
    XCAFDimTolObjects_DatumObject,
    XCAFDimTolObjects_DimensionFormVariance,
    XCAFDimTolObjects_DimensionGrade,
    XCAFDimTolObjects_DimensionObject,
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
    AngularDimension,
    BuildDrawing,
    DatumFeatureSymbol,
    DiameterDimension,
    DrawingSheet,
    FeatureControlFrame,
    GDTCharacteristic,
    LinearDimension,
    MultiviewOptions,
    PmiDatum,
    PmiDatumRef,
    PmiDimension,
    PmiGeometryRef,
    PmiGeomTolerance,
    PmiProjectionOptions,
    ProjectPmi,
    SheetSize,
    StandardMultiview,
    StepPmiDocument,
    ViewType,
    add_standard_multiview,
    project_pmi,
    read_step_pmi,
    run_sheet_lint,
)
from build123d_techdraw.annotations.resolver import resolve_angle_to_sheet
from build123d_techdraw.renderers.pdf import _get_unicode_glyph_charproc


def _make_plate_with_hole() -> Shape[Any]:
    """Create an 80x50x12 machined plate with a centered-Y offset Ø12 through-hole."""
    with bd.BuildPart() as bp:
        bd.Box(80, 50, 12)
        with bd.Locations((15, 0, 0)):
            bd.Cylinder(6, 12, mode=bd.Mode.SUBTRACT)
    assert bp.part is not None
    return bp.part


def _write_ap242_fixture(step_path: Path) -> Shape[Any]:
    """Write a real STEP AP242 file containing semantic datums, GD&T, and dimensions."""
    STEPControl_Controller.Init_s()
    assert Interface_Static.SetCVal_s("write.step.schema", "AP242DIS")

    plate = _make_plate_with_hole()
    app = XCAFApp_Application.GetApplication_s()
    fmt = TCollection_ExtendedString("MDTV-XCAF")
    doc = TDocStd_Document(fmt)
    app.NewDocument(fmt, doc)
    main = doc.Main()
    st = XCAFDoc_DocumentTool.ShapeTool_s(main)
    dt = XCAFDoc_DocumentTool.DimTolTool_s(main)
    shape_lbl = st.AddShape(plate.wrapped, False)

    planar_faces = [f for f in plate.faces() if f.geom_type == bd.GeomType.PLANE]
    cyl_faces = [f for f in plate.faces() if f.geom_type == bd.GeomType.CYLINDER]
    assert len(cyl_faces) == 1

    f_bot = min(planar_faces, key=lambda f: f.center().Z)
    f_top = max(planar_faces, key=lambda f: f.center().Z)
    f_left = min(planar_faces, key=lambda f: f.center().X)
    f_right = max(planar_faces, key=lambda f: f.center().X)
    f_front = min(planar_faces, key=lambda f: f.center().Y)
    f_hole = cyl_faces[0]

    lbl_bot = st.AddSubShape(shape_lbl, f_bot.wrapped)
    lbl_top = st.AddSubShape(shape_lbl, f_top.wrapped)
    lbl_left = st.AddSubShape(shape_lbl, f_left.wrapped)
    lbl_right = st.AddSubShape(shape_lbl, f_right.wrapped)
    lbl_front = st.AddSubShape(shape_lbl, f_front.wrapped)
    lbl_hole = st.AddSubShape(shape_lbl, f_hole.wrapped)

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


def test_pdf_unicode_gdt_glyphs_avoid_tofu_box() -> None:
    """ISO 1101 GD&T and material modifiers resolve to real vector outlines in PDF."""
    tofu_stream = b"600 0 60 0 540 700 d1 60 0 480 700 re 110 50 380 600 re f*"
    for ch in ("⌀", "⌖", "⏥", "⌭", "⌓", "⌒", "⟂", "∥", "◎", "Ⓜ", "Ⓛ", "Ⓟ", "Ⓕ", "Ⓣ", "Ⓡ"):
        _, _, stream = _get_unicode_glyph_charproc(ord(ch), bold=False)
        assert stream != tofu_stream, f"Glyph {ch!r} (U+{ord(ch):04X}) fell back to tofu box"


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
