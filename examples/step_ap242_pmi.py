"""STEP AP242 semantic PMI ingestion and 2D blueprint translation example.

Demonstrates the end-to-end AP242 MBD-to-2D workflow:

- Writes a self-contained STEP AP242 (``AP242DIS``) CAD file containing a
  machined locating plate with a ``Ø12 H7`` bore, datums ``A`` and ``B``,
  GD&T feature control frames (flatness ``0.02``, parallelism ``0.05 | A``,
  position ``⌀0.1 Ⓜ | A | B``), linear tolerances (``80 ±0.2``, ``12 +0.2 / -0.1``),
  ISO 129-1 boxed TED (basic) dimensions (``[25]`` hole location from datum ``B``
  and ``[90°]`` datum angle), an ISO 129-1 reference plate width ``(50)``, and a
  graphic-only tessellated inspection flag note (``CommonLabel`` with
  ``GetPresentation()`` strokes and filled arrowhead).
- Ingests geometry and semantic/graphic PMI in a single XCAF transfer via
  ``read_step_pmi()`` preserving ``TopoDS`` TShape identity.
- Projects semantic PMI and graphic-only presentation fallback onto ISO
  first-angle orthographic views in Builder Mode via ``ProjectPmi`` with
  collision-free placement and ``run_sheet_lint()`` == 0.
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

import build123d as bd
from OCP.BRep import BRep_Builder
from OCP.BRepBuilderAPI import (
    BRepBuilderAPI_MakeEdge,
    BRepBuilderAPI_MakeFace,
    BRepBuilderAPI_MakePolygon,
)
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.collections import Sequence_TDF_Label
from OCP.gp import gp_Pnt
from OCP.Interface import Interface_Static
from OCP.STEPCAFControl import STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs, STEPControl_Controller
from OCP.TCollection import TCollection_ExtendedString, TCollection_HAsciiString
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopoDS import TopoDS_Compound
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

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from build123d_techdraw import (
    BuildDrawing,
    GeneralNotes,
    MultiviewOptions,
    ProjectPmi,
    SheetSize,
    StandardMultiview,
    Theme,
    TitleBlock,
    read_step_pmi,
)


def _build_flag_note_presentation(z_plane: float = 6.0) -> TopoDS_Compound:
    """Build a 3D tessellated inspection flag-note callout for graphic-only PMI fallback."""
    comp = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(comp)

    def _add_polyline(pts: list[tuple[float, float]]) -> None:
        for (x0, y0), (x1, y1) in zip(pts, pts[1:], strict=False):
            edge = BRepBuilderAPI_MakeEdge(gp_Pnt(x0, y0, z_plane), gp_Pnt(x1, y1, z_plane)).Edge()
            builder.Add(comp, edge)

    # Filled ISO-style triangular arrowhead pointing onto left plate edge at (-40, -14)
    arrow_poly = BRepBuilderAPI_MakePolygon(
        gp_Pnt(-40.0, -14.0, z_plane),
        gp_Pnt(-42.8, -15.8, z_plane),
        gp_Pnt(-41.8, -16.8, z_plane),
        True,
    )
    arrow_face = BRepBuilderAPI_MakeFace(arrow_poly.Wire(), True).Face()
    BRepMesh_IncrementalMesh(arrow_face, 0.05)
    builder.Add(comp, arrow_face)

    # Leader line from arrow tip down-left to horizontal shoulder
    _add_polyline([(-40.0, -14.0), (-49.0, -23.0), (-55.0, -23.0)])
    # Pentagonal inspection flag outline pointing right into shoulder
    _add_polyline(
        [
            (-55.0, -23.0),
            (-58.0, -20.0),
            (-65.0, -20.0),
            (-65.0, -26.0),
            (-58.0, -26.0),
            (-55.0, -23.0),
        ]
    )
    # Vector-stroked numeral "1" centered inside the flag
    _add_polyline([(-61.8, -21.8), (-60.8, -21.2), (-60.8, -24.8)])
    _add_polyline([(-61.8, -24.8), (-59.8, -24.8)])
    return comp


def _write_sample_ap242(step_path: Path) -> None:
    """Create a deterministic STEP AP242 file with datums, GD&T, and dimensions."""
    STEPControl_Controller.Init_s()
    Interface_Static.SetCVal_s("write.step.schema", "AP242DIS")

    with bd.BuildPart() as bp:
        bd.Box(80.0, 50.0, 12.0)
        with bd.Locations((15.0, 0.0, 0.0)):
            bd.Cylinder(6.0, 12.0, mode=bd.Mode.SUBTRACT)
    assert bp.part is not None
    plate = bp.part

    app = XCAFApp_Application.GetApplication_s()
    fmt = TCollection_ExtendedString("MDTV-XCAF")
    doc = TDocStd_Document(fmt)
    app.NewDocument(fmt, doc)
    main = doc.Main()
    st = XCAFDoc_DocumentTool.ShapeTool_s(main)
    dt = XCAFDoc_DocumentTool.DimTolTool_s(main)
    shape_lbl = st.AddShape(plate.wrapped, False)

    planar = [f for f in plate.faces() if f.geom_type == bd.GeomType.PLANE]
    cyls = [f for f in plate.faces() if f.geom_type == bd.GeomType.CYLINDER]
    f_bot = min(planar, key=lambda f: f.center().Z)
    f_top = max(planar, key=lambda f: f.center().Z)
    f_left = min(planar, key=lambda f: f.center().X)
    f_right = max(planar, key=lambda f: f.center().X)
    f_front = min(planar, key=lambda f: f.center().Y)
    f_back = max(planar, key=lambda f: f.center().Y)
    f_hole = cyls[0]

    lbl_bot = st.AddSubShape(shape_lbl, f_bot.wrapped)
    lbl_top = st.AddSubShape(shape_lbl, f_top.wrapped)
    lbl_left = st.AddSubShape(shape_lbl, f_left.wrapped)
    lbl_right = st.AddSubShape(shape_lbl, f_right.wrapped)
    lbl_front = st.AddSubShape(shape_lbl, f_front.wrapped)
    lbl_back = st.AddSubShape(shape_lbl, f_back.wrapped)
    lbl_hole = st.AddSubShape(shape_lbl, f_hole.wrapped)

    def _add_datum(face_lbl: TDF_Label, name: str, pos: int) -> TDF_Label:
        d_lbl = dt.AddDatum()
        d_obj = XCAFDimTolObjects_DatumObject()
        d_obj.SetName(TCollection_HAsciiString(name))
        d_obj.SetPosition(pos)
        XCAFDoc_Datum.Set_s(d_lbl).SetObject(d_obj)
        seq = Sequence_TDF_Label()
        seq.Append(face_lbl)
        dt.SetDatum(seq, d_lbl)
        return d_lbl

    dat_a = _add_datum(lbl_bot, "A", 1)
    dat_b = _add_datum(lbl_front, "B", 2)

    gt_flat = dt.AddGeomTolerance()
    flat_obj = XCAFDimTolObjects_GeomToleranceObject()
    flat_obj.SetType(
        XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Flatness
    )
    flat_obj.SetValue(0.02)
    XCAFDoc_GeomTolerance.Set_s(gt_flat).SetObject(flat_obj)
    dt.SetGeomTolerance(lbl_top, gt_flat)

    gt_par = dt.AddGeomTolerance()
    par_obj = XCAFDimTolObjects_GeomToleranceObject()
    par_obj.SetType(
        XCAFDimTolObjects_GeomToleranceType.XCAFDimTolObjects_GeomToleranceType_Parallelism
    )
    par_obj.SetValue(0.05)
    XCAFDoc_GeomTolerance.Set_s(gt_par).SetObject(par_obj)
    dt.SetGeomTolerance(lbl_top, gt_par)
    dt.SetDatumToGeomTol(dat_a, gt_par)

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
    dt.SetDatumToGeomTol(dat_a, gt_pos)
    dt.SetDatumToGeomTol(dat_b, gt_pos)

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

    dim_ang = dt.AddDimension()
    ang_obj = XCAFDimTolObjects_DimensionObject()
    ang_obj.SetType(
        XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_Angular
    )
    ang_obj.SetValue(math.radians(90.0))
    ang_obj.AddDescription(
        TCollection_HAsciiString("theoretical"), TCollection_HAsciiString("dimensional note")
    )
    XCAFDoc_Dimension.Set_s(dim_ang).SetObject(ang_obj)
    dt.SetDimension(lbl_bot, lbl_front, dim_ang)

    # ISO 129-1 boxed TED (basic) hole-locating Y dimension [25] & reference width (50) on TOP view
    dim_hole_y = dt.AddDimension()
    hy_obj = XCAFDimTolObjects_DimensionObject()
    hy_obj.SetType(
        XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance
    )
    hy_obj.SetValue(25.0)
    hy_obj.AddDescription(
        TCollection_HAsciiString("theoretical"), TCollection_HAsciiString("dimensional note")
    )
    XCAFDoc_Dimension.Set_s(dim_hole_y).SetObject(hy_obj)
    dt.SetDimension(lbl_front, lbl_hole, dim_hole_y)

    dim_width = dt.AddDimension()
    wid_obj = XCAFDimTolObjects_DimensionObject()
    wid_obj.SetType(
        XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_Location_LinearDistance
    )
    wid_obj.SetValue(50.0)
    wid_obj.AddDescription(
        TCollection_HAsciiString("auxiliary"), TCollection_HAsciiString("dimensional note")
    )
    XCAFDoc_Dimension.Set_s(dim_width).SetObject(wid_obj)
    dt.SetDimension(lbl_front, lbl_back, dim_width)

    # Graphic-only AP242 callout (CommonLabel + tessellated GetPresentation() flag note)
    dim_flag = dt.AddDimension()
    flag_obj = XCAFDimTolObjects_DimensionObject()
    flag_obj.SetType(XCAFDimTolObjects_DimensionType.XCAFDimTolObjects_DimensionType_CommonLabel)
    flag_obj.SetPresentation(
        _build_flag_note_presentation(z_plane=6.0),
        TCollection_HAsciiString("FLAG_NOTE_1"),
    )
    XCAFDoc_Dimension.Set_s(dim_flag).SetObject(flag_obj)

    writer = STEPCAFControl_Writer()
    writer.SetDimTolMode(True)
    writer.SetNameMode(True)
    if not writer.Transfer(doc, STEPControl_AsIs):
        raise RuntimeError("Failed to transfer XCAF document to STEP AP242 writer")
    writer.Write(str(step_path))

    # Normalize OCCT writer's LIMITS_AND_FITS grade index quirk so the file carries ISO H7.
    text = step_path.read_text(encoding="utf-8").replace(
        "LIMITS_AND_FITS('H','hole','9','')",
        "LIMITS_AND_FITS('H','hole','7','')",
    )
    step_path.write_text(text, encoding="utf-8")


def generate_step_ap242_pmi(output_dir: Path) -> None:
    """Ingest a STEP AP242 PMI file and export lint-clean 2D blueprint drawings."""
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp_dir:
        step_path = Path(tmp_dir) / "locating_plate_ap242.step"
        _write_sample_ap242(step_path)
        pmi = read_step_pmi(step_path)

    with BuildDrawing(SheetSize.A3_LANDSCAPE) as sheet:
        TitleBlock(
            title="STEP AP242 PMI LOCATING PLATE",
            subtitle="SEMANTIC XCAF PMI INGESTION & 2D BLUEPRINT TRANSLATION",
            drawing_number="PMI-242",
            rev="REV A",
            date="2026-12-19",
            author="TECHDRAW AP242",
            material="AL 7075-T6",
            finish="HARD ANODIZE",
        )
        StandardMultiview(
            shape=pmi.shape,
            options=MultiviewOptions(
                scale=1.0,
                show_hidden=True,
                auto_dimensions=False,
            ),
        )
        pmi_directive = ProjectPmi(pmi)
        GeneralNotes(
            [
                "1. ALL DIMENSIONS, DATUMS, AND GD&T IMPORTED FROM STEP AP242 PMI.",
                "2. GENERAL TOLERANCES PER ISO 2768-mK UNLESS SPECIFIED.",
                "3. REMOVE ALL BURRS AND BREAK SHARP EDGES 0.2 x 45°.",
                "4. FLAG [1] IMPORTED VIA GRAPHIC-ONLY AP242 PRESENTATION FALLBACK.",
            ]
        )

    assert pmi_directive.report is not None
    if not pmi_directive.report.graphic_fallbacks:
        raise RuntimeError("Expected graphic-only PMI fallback annotation in step_ap242_pmi.")
    if not pmi_directive.report.is_lint_clean:
        details = "; ".join(f"{i.code}: {i.message}" for i in pmi_directive.report.lint_issues)
        raise RuntimeError(f"Expected 0 lint issues on STEP AP242 PMI drawing, got: {details}")

    sheet.export_svg(str(output_dir / "step_ap242_pmi.svg"), theme=Theme.DARK_BLUEPRINT)
    sheet.export_svg(str(output_dir / "step_ap242_pmi_white.svg"), theme=Theme.ISO_WHITE)
    sheet.export_pdf(str(output_dir / "step_ap242_pmi.pdf"))
    sheet.export_dxf(str(output_dir / "step_ap242_pmi.dxf"))
    print(
        f"Generated step_ap242_pmi outputs "
        f"(projected={len(pmi_directive.report.projected)}, lint_issues=0)."
    )


if __name__ == "__main__":
    generate_step_ap242_pmi(Path(__file__).parent / "output")
