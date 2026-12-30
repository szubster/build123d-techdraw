"""Tests for custom corporate SVG/DXF title blocks and sheet templates."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import build123d as bd
import pytest
from ezdxf.filemanagement import new as new_dxf_document
from ezdxf.filemanagement import readfile as read_dxf_file

from build123d_techdraw import (
    BuildDrawing,
    DrawingBooklet,
    DrawingSheet,
    FrontView,
    MultiviewOptions,
    SheetSize,
    SheetTemplate,
    StandardMultiview,
    TemplateMode,
    Theme,
    TitleBlock,
    TitleBlockInfo,
    run_sheet_lint,
)
from build123d_techdraw.core.chrome import title_block_bbox

_SAMPLE_TB_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="160mm" height="40mm" viewBox="0 0 160 40">
  <defs>
    <linearGradient id="brandGrad" x1="0" y1="0" x2="1" y2="0">
      <stop offset="0%" stop-color="#0055A4"/>
      <stop offset="100%" stop-color="#00A3E0"/>
    </linearGradient>
    <style type="text/css">
      .corp-label { font-size: 2.2px; fill: #666666; }
      .corp-accent { fill: #E63946; }
    </style>
  </defs>
  <script>alert('xss')</script>
  <rect x="0" y="0" width="160" height="40" fill="#FFFFFF" stroke="#000000" stroke-width="0.6"/>
  <rect x="2" y="2" width="12" height="10" fill="url(#brandGrad)" stroke="none"/>
  <rect x="14" y="2" width="4" height="10" class="corp-accent"/>
  <line x1="0" y1="14" x2="160" y2="14" stroke="#888888" stroke-width="0.3"/>
  <text x="20" y="7" class="corp-label">COMPANY</text>
  <text x="20" y="12" font-size="3.2" fill="#000000">${COMPANY:-ACME DYNAMICS}</text>
  <text x="5" y="22" font-size="3.4" fill="#000000">${TITLE}</text>
  <text x="5" y="29" font-size="2.6" fill="#000000"><tspan>${</tspan><tspan>DWG_NO</tspan><tspan>}</tspan></text>
  <text x="65" y="29" font-size="2.6">${REV}</text>
  <text x="90" y="29" font-size="2.6">${MATERIAL}</text>
  <text x="5" y="36" font-size="2.4">${SHEET}</text>
  <text x="55" y="36" font-size="2.4">${ERP_CODE}</text>
  <rect x="125" y="16" width="30" height="20" fill="none" stroke="#888888" stroke-width="0.25" data-techdraw="projection_symbol"/>
</svg>
"""


_SAMPLE_SHEET_SVG = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:freecad="http://www.freecad.org/wiki/index.php?title=Svg_Namespace"
     width="420mm" height="297mm" viewBox="0 0 420 297">
  <rect x="0" y="0" width="420" height="297" fill="#FFFFFF" stroke="none"/>
  <rect x="15" y="10" width="395" height="277" fill="none" stroke="#000000" stroke-width="0.7"/>
  <g id="corporate_title_block" transform="translate(240, 247)">
    <rect x="0" y="0" width="170" height="40" fill="#F5F5F5" stroke="#000000" stroke-width="0.5"/>
    <polygon points="4,4 16,4 10,14" fill="#0066CC" stroke="none"/>
    <text x="22" y="10" font-size="3.5" freecad:editable="TITLE"><tspan>Default FreeCAD Title</tspan></text>
    <text x="22" y="18" font-size="2.8">${DRAWING NO.} / ${Drawn-By}</text>
    <text x="22" y="26" font-size="2.6">${SCALE} | ${PROJECTION} | ${SHEET_SIZE}</text>
    <text x="22" y="34" font-size="2.6">${SHEET_NO} / ${TOTAL_SHEETS}</text>
    <rect x="135" y="10" width="28" height="20" fill="none" stroke="#666666" data-techdraw="projection_symbol"/>
  </g>
</svg>
"""


def test_template_mode_coerce_and_auto_detection(tmp_path: Path) -> None:
    assert TemplateMode.coerce("sheet") is TemplateMode.SHEET
    assert TemplateMode.coerce("title-block") is TemplateMode.TITLE_BLOCK
    assert TemplateMode.coerce("titleblock") is TemplateMode.TITLE_BLOCK
    assert TemplateMode.coerce(TemplateMode.SHEET) is TemplateMode.SHEET
    with pytest.raises(ValueError, match="Unknown template mode"):
        TemplateMode.coerce("invalid")

    tb_tpl = SheetTemplate.from_svg(_SAMPLE_TB_SVG)
    assert tb_tpl.mode is TemplateMode.TITLE_BLOCK
    assert tb_tpl.width_mm == pytest.approx(160.0)
    assert tb_tpl.height_mm == pytest.approx(40.0)

    sheet_path = tmp_path / "corp_a3.svg"
    sheet_path.write_text(_SAMPLE_SHEET_SVG, encoding="utf-8")
    sh_tpl = SheetTemplate.from_file(sheet_path)
    assert sh_tpl.mode is TemplateMode.SHEET
    assert sh_tpl.width_mm == pytest.approx(420.0)
    assert sh_tpl.height_mm == pytest.approx(297.0)

    with pytest.raises(FileNotFoundError):
        SheetTemplate.from_file(tmp_path / "does_not_exist.svg")
    bad_ext = tmp_path / "tpl.txt"
    bad_ext.write_text("hi", encoding="utf-8")
    with pytest.raises(ValueError, match="Unsupported template extension"):
        SheetTemplate.from_file(bad_ext)


def test_svg_units_and_placement_modes() -> None:
    # 4in x 2in -> 101.6mm x 50.8mm
    in_svg = '<svg xmlns="http://www.w3.org/2000/svg" width="4in" height="2in"><rect x="0" y="0" width="4in" height="2in"/><text x="10" y="20">${TITLE}</text></svg>'
    tpl_in = SheetTemplate.from_svg(in_svg, anchor="top_left", offset=(5.0, 4.0))
    assert tpl_in.width_mm == pytest.approx(101.6)
    assert tpl_in.height_mm == pytest.approx(50.8)

    sheet = DrawingSheet(SheetSize.A4_LANDSCAPE, template=tpl_in)
    bb = tpl_in.title_block_bbox(sheet)
    assert bb[0] == pytest.approx(sheet.left_margin + 5.0)
    assert bb[1] == pytest.approx(sheet.top_margin + 4.0)
    assert bb[2] == pytest.approx(sheet.left_margin + 5.0 + 101.6)
    assert bb[3] == pytest.approx(sheet.top_margin + 4.0 + 50.8)

    # Explicit position & scale override
    tpl_pos = SheetTemplate.from_svg(
        _SAMPLE_TB_SVG, position=(20.0, 30.0), scale=0.5, mode=TemplateMode.TITLE_BLOCK
    )
    bb_pos = tpl_pos.title_block_bbox(sheet)
    assert bb_pos == pytest.approx((20.0, 30.0, 100.0, 50.0))

    # SHEET fit_mode="fit" onto smaller A4 sheet preserves aspect ratio and centers
    sh_tpl = SheetTemplate.from_svg(_SAMPLE_SHEET_SVG, fit_mode="fit")
    a4 = DrawingSheet(SheetSize.A4_LANDSCAPE, template=sh_tpl)
    tx, ty, sx, sy = sh_tpl.placement_transform(a4)
    assert sx == pytest.approx(sy)
    assert sx == pytest.approx(210.0 / 297.0)
    assert tx > 0.0
    assert ty == pytest.approx(0.0, abs=1e-3)

    # SHEET fit_mode="stretch" fills A4 non-uniformly
    sh_stretch = SheetTemplate.from_svg(_SAMPLE_SHEET_SVG, fit_mode="stretch")
    _, _, sx_s, sy_s = sh_stretch.placement_transform(a4)
    assert sx_s == pytest.approx(297.0 / 420.0)
    assert sy_s == pytest.approx(210.0 / 297.0)


def test_placeholder_binding_precedence_escaping_and_multiline() -> None:
    tpl = SheetTemplate.from_svg(
        _SAMPLE_TB_SVG,
        defaults={
            "COMPANY": "DEFAULT CORP",
            "MATERIAL": "AL 6061-T6",
            "ERP_CODE": "ERP-999",
        },
    )
    assert "COMPANY" in tpl.placeholders
    assert "DWG_NO" in tpl.placeholders
    assert "ERP_CODE" in tpl.placeholders
    assert "PROJECTION_SYMBOL" not in tpl.placeholders

    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE, template=tpl)
    sheet.set_title_block(
        title="SERVO & MOUNT\n<REV 2>",
        drawing_no="ASM-42",
        rev="C",
        fields={"ERP_CODE": "ERP-1234", "COMPANY": "ZETA ROBOTICS"},
    )
    svg = sheet.to_svg()
    assert "ZETA ROBOTICS" in svg
    assert "SERVO &amp; MOUNT" in svg
    assert "&lt;REV 2&gt;" in svg
    assert "<tspan" in svg  # multiline split into tspan
    assert "ASM-42" in svg
    assert "AL 6061-T6" in svg  # from template.defaults because TitleBlockInfo.material is default
    assert "ERP-1234" in svg
    assert "<script" not in svg
    assert "tpl_" in svg  # scoped gradient ID

    # with_defaults produces an independent copy without mutating original
    tpl2 = tpl.with_defaults(COMPANY="OTHER CORP")
    assert tpl.defaults["COMPANY"] == "DEFAULT CORP"
    assert tpl2.defaults["COMPANY"] == "OTHER CORP"

    # Explicit TitleBlockInfo non-default overrides template.defaults
    sheet2 = DrawingSheet(SheetSize.A3_LANDSCAPE, template=tpl)
    sheet2.set_title_block(title="PART", drawing_no="P-1", material="316L STAINLESS")
    svg2 = sheet2.to_svg()
    assert "316L STAINLESS" in svg2
    assert "AL 6061-T6" not in svg2


def test_missing_placeholder_behaviors_and_linter() -> None:
    raw = '<svg xmlns="http://www.w3.org/2000/svg" width="120mm" height="30mm"><text x="5" y="15">${TITLE} - ${UNBOUND_FIELD}</text></svg>'

    tpl_empty = SheetTemplate.from_svg(raw, missing_placeholder="empty")
    s_empty = DrawingSheet(SheetSize.A4_LANDSCAPE, template=tpl_empty)
    s_empty.set_title_block(title="BRACKET", drawing_no="B-1")
    assert "UNBOUND_FIELD" not in s_empty.to_svg()
    assert tpl_empty.missing_fields(s_empty.title_info, sheet=s_empty) == ["UNBOUND_FIELD"]

    tpl_keep = SheetTemplate.from_svg(raw, missing_placeholder="keep")
    s_keep = DrawingSheet(SheetSize.A4_LANDSCAPE, template=tpl_keep)
    s_keep.set_title_block(title="BRACKET", drawing_no="B-1")
    assert "${UNBOUND_FIELD}" in s_keep.to_svg()
    issues = run_sheet_lint(s_keep)
    assert any(i.code == "UNBOUND_TEMPLATE_PLACEHOLDER" for i in issues)

    tpl_err = SheetTemplate.from_svg(raw, missing_placeholder="error")
    s_err = DrawingSheet(SheetSize.A4_LANDSCAPE, template=tpl_err)
    s_err.set_title_block(title="BRACKET", drawing_no="B-1")
    with pytest.raises(KeyError, match="UNBOUND_FIELD"):
        s_err.to_svg()


def test_freecad_editable_and_projection_symbol_slot() -> None:
    tpl = SheetTemplate.from_svg(_SAMPLE_SHEET_SVG)
    sheet = DrawingSheet.from_template(tpl)
    sheet.set_title_block(
        title="GEAR HOUSING",
        drawing_no="GH-100",
        author="K. NOWAK",
        scale="1:2",
        third_angle=False,
    )
    svg_first = sheet.to_svg()
    assert "GEAR HOUSING" in svg_first
    assert "Default FreeCAD Title" not in svg_first
    assert "GH-100 / K. NOWAK" in svg_first
    assert "1:2 | FIRST ANGLE | A3" in svg_first
    assert 'class="projection-symbol"' in svg_first
    # First-angle places concentric circles at cx=-8 (left of cone [0, 8])
    assert 'cx="-8"' in svg_first

    sheet.set_title_block(third_angle=True)
    svg_third = sheet.to_svg()
    assert "THIRD ANGLE" in svg_third
    assert 'cx="8"' in svg_third


def test_theme_adaptation_preserves_brand_colors() -> None:
    tpl_adapted = SheetTemplate.from_svg(_SAMPLE_TB_SVG, theme_adapt=True)
    sheet = DrawingSheet(SheetSize.A3_LANDSCAPE, template=tpl_adapted)
    svg = sheet.to_svg(theme=Theme.DARK_BLUEPRINT)
    assert "var(--border-main)" in svg
    assert "var(--title-bg)" in svg
    assert "var(--text-main)" in svg
    # Brand gradient and chromatic accent color stay preserved
    assert "#0055A4" in svg
    assert "#00A3E0" in svg
    assert "#E63946" in svg
    # Style selectors are scoped
    assert f".{tpl_adapted._scope_class} .corp-label" in svg

    tpl_raw = SheetTemplate.from_svg(_SAMPLE_TB_SVG, theme_adapt=False)
    sheet_raw = DrawingSheet(SheetSize.A3_LANDSCAPE, template=tpl_raw)
    svg_raw = sheet_raw.to_svg()
    assert 'stroke="#000000"' in svg_raw
    assert 'fill="#FFFFFF"' in svg_raw


def test_builder_and_algebraic_mode_parity() -> None:
    part = bd.Box(40, 25, 15)
    tpl = SheetTemplate.from_svg(_SAMPLE_TB_SVG)

    # Builder mode via BuildDrawing(template=...)
    with BuildDrawing(
        template=tpl,
        sheet_size=SheetSize.A3_LANDSCAPE,
        title="MOUNTING BLOCK",
        drawing_no="BLK-01",
    ) as builder_sheet:
        FrontView(part, center=(140.0, 140.0), scale=1.0)
    assert "MOUNTING BLOCK" in builder_sheet.to_svg()

    # Builder mode via TitleBlock(template=...)
    with BuildDrawing(SheetSize.A3_LANDSCAPE) as builder_tb:
        TitleBlock(template=tpl, title="MOUNTING BLOCK", drawing_no="BLK-01")
        FrontView(part, center=(140.0, 140.0), scale=1.0)
    assert "MOUNTING BLOCK" in builder_tb.to_svg()

    # Algebraic mode via sheet += tpl
    alg_sheet = DrawingSheet(SheetSize.A3_LANDSCAPE)
    alg_sheet += tpl
    alg_sheet += TitleBlockInfo(drawing_title="MOUNTING BLOCK", drawing_no="BLK-01")
    alg_sheet += FrontView(part, center=(140.0, 140.0), scale=1.0)
    assert alg_sheet.to_svg() == builder_tb.to_svg()


def test_dxf_template_entities_blocks_attribs_units_and_paperspace(tmp_path: Path) -> None:
    doc = new_dxf_document("R2010")
    doc.header["$INSUNITS"] = 4  # mm
    doc.layers.add("TITLE_BLOCK", color=7)
    doc.layers.add("BORDER", color=7)
    doc.layers.add("HIDDEN_NOTES", color=8).off()

    blk = doc.blocks.new("CORP_TB")
    blk.add_lwpolyline([(0, 0), (140, 0), (140, 35), (0, 35)], close=True)
    blk.add_line((0, 15), (140, 15))
    blk.add_circle((120, 25), 6)
    blk.add_attdef("TITLE", insert=(5, 22), dxfattribs={"height": 3.5, "text": "DEFAULT"})
    blk.add_attdef("DWG_NO", insert=(5, 6), dxfattribs={"height": 3.0, "text": "DWG-000"})

    msp = doc.modelspace()
    msp.add_lwpolyline(
        [(0, 0), (420, 0), (420, 297), (0, 297)], close=True, dxfattribs={"layer": "BORDER"}
    )
    msp.add_arc((20, 20), 8, 0, 90, dxfattribs={"layer": "BORDER"})
    msp.add_ellipse((40, 20), (8, 0), 0.5, dxfattribs={"layer": "BORDER"})
    msp.add_spline([(60, 15), (70, 25), (80, 15)], dxfattribs={"layer": "BORDER"})
    msp.add_solid(
        [(10, 270), (25, 270), (10, 280), (25, 280)], dxfattribs={"layer": "BORDER", "color": 1}
    )
    hatch = msp.add_hatch(dxfattribs={"layer": "BORDER", "color": 5})
    hatch.paths.add_polyline_path([(30, 270), (45, 270), (45, 280), (30, 280)], is_closed=True)

    ins = msp.add_blockref("CORP_TB", (270, 10), dxfattribs={"layer": "TITLE_BLOCK"})
    ins.add_auto_attribs({"TITLE": "DEFAULT_T", "DWG_NO": "DWG-000"})

    msp.add_mtext(
        "NOTE 1\\PNOTE 2", dxfattribs={"char_height": 2.5, "insert": (20, 40), "layer": "BORDER"}
    )
    msp.add_text(
        "HIDDEN LAYER TEXT", dxfattribs={"height": 3.0, "insert": (20, 60), "layer": "HIDDEN_NOTES"}
    )
    msp.add_text(
        "${MATERIAL}",
        dxfattribs={"height": 2.5, "insert": (340, 16), "rotation": 90.0, "layer": "TITLE_BLOCK"},
    )

    dxf_path = tmp_path / "corp_sheet.dxf"
    doc.saveas(str(dxf_path))

    tpl = SheetTemplate.from_file(dxf_path)
    assert tpl.source_format == "dxf"
    assert tpl.mode is TemplateMode.SHEET
    assert tpl.width_mm == pytest.approx(420.0)
    assert tpl.height_mm == pytest.approx(297.0)
    assert "TITLE" in tpl.placeholders
    assert "DWG_NO" in tpl.placeholders
    assert "MATERIAL" in tpl.placeholders

    sheet = DrawingSheet.from_template(tpl)
    sheet.set_title_block(title="DXF FLANGE", drawing_no="DXF-777", material="C45 STEEL")
    svg = sheet.to_svg()
    assert "DXF FLANGE" in svg
    assert "DXF-777" in svg
    assert "C45 STEEL" in svg
    assert "NOTE 1" in svg
    assert "NOTE 2" in svg
    assert "HIDDEN LAYER TEXT" not in svg
    # Solid red color (ACI 1 -> #FF0000) preserved as brand color
    assert "#FF0000" in svg

    # Verify auto-detected title block bbox covers bottom-right CORP_TB block
    tb_bb = title_block_bbox(sheet)
    assert tb_bb is not None
    assert tb_bb[0] >= 250.0
    assert tb_bb[1] >= 240.0

    # Verify $INSUNITS = 1 (inches) and paperspace layout
    doc_in = new_dxf_document("R2010")
    doc_in.header["$INSUNITS"] = 1
    psp = doc_in.paperspace()
    psp.add_lwpolyline([(0, 0), (5, 0), (5, 2), (0, 2)], close=True)
    psp.add_text("${TITLE}", dxfattribs={"height": 0.12, "insert": (0.5, 0.5)})
    tpl_in = SheetTemplate.from_dxf(doc_in, layout="auto")
    assert tpl_in.mode is TemplateMode.TITLE_BLOCK
    assert tpl_in.width_mm == pytest.approx(5.0 * 25.4)
    assert tpl_in.height_mm == pytest.approx(2.0 * 25.4)


def test_booklet_pagination_and_multiview_lint_and_exports(tmp_path: Path) -> None:
    tpl = SheetTemplate.from_svg(_SAMPLE_SHEET_SVG)
    box = bd.Box(60, 40, 20)

    s1 = DrawingSheet.from_template(tpl)
    s1.set_title_block(title="PART ONE", drawing_no="BK-01", material="AL 6061")
    mv = StandardMultiview(
        box,
        sheet=s1,
        options=MultiviewOptions(auto_dimensions=True, auto_centerlines=True),
    )
    assert mv.front is not None

    s2 = DrawingSheet.from_template(tpl)
    s2.set_title_block(title="PART TWO", drawing_no="BK-02", material="STEEL")
    s2 += FrontView(box, center=(120.0, 120.0), scale=1.0)

    # Default placeholder revision table is suppressed in SHEET mode until explicit add_revision()
    assert "INITIAL ENGINEERING RELEASE" not in s1.to_svg()
    s1.add_revision("B", "UPDATED FILLETS", "2026-11-28", "TS")
    assert "UPDATED FILLETS" in s1.to_svg()

    booklet = DrawingBooklet(title="TEST PACKAGE", sheets=[s1, s2])
    svg1 = s1.to_svg()
    svg2 = s2.to_svg()
    assert "1 / 2" in svg1
    assert "2 / 2" in svg2
    booklet_pdf = tmp_path / "booklet.pdf"
    booklet.export_pdf(str(booklet_pdf))
    assert booklet_pdf.is_file() and booklet_pdf.read_bytes().startswith(b"%PDF-")

    # Linter detects view colliding with custom template title block bbox
    s_bad = DrawingSheet(SheetSize.A3_LANDSCAPE, template=SheetTemplate.from_svg(_SAMPLE_TB_SVG))
    s_bad.add_view(box, center=(360.0, 270.0), scale=1.0)
    bad_issues = run_sheet_lint(s_bad)
    assert any(i.code == "COLLISION_TITLE_BLOCK" for i in bad_issues)

    # inspect_layout reports template title block bounds
    layout_info = s1.inspect_layout()
    assert layout_info["title_block_bounds"][2] > layout_info["title_block_bounds"][0]

    # Full export round-trip: SVG, PDF, DXF, HTML
    svg_out = tmp_path / "sheet.svg"
    pdf_out = tmp_path / "sheet.pdf"
    dxf_out = tmp_path / "sheet.dxf"
    html_out = tmp_path / "sheet.html"
    s1.export_svg(str(svg_out), theme=Theme.ISO_WHITE)
    s1.export_pdf(str(pdf_out), theme=Theme.ISO_WHITE)
    s1.export_dxf(str(dxf_out))
    s1.export_html(html_out, shape=box)

    assert svg_out.is_file() and "PART ONE" in svg_out.read_text(encoding="utf-8")
    assert pdf_out.is_file() and pdf_out.read_bytes().startswith(b"%PDF-")
    assert html_out.is_file() and "<svg" in html_out.read_text(encoding="utf-8")

    # Gradient logo fills fall back to their first stop-color in PDF scene parsing
    from build123d_techdraw.renderers.pdf import _parse_svg_scene, _VectorItem
    from build123d_techdraw.renderers.theme import THEME_COLORS

    tb_sheet = DrawingSheet(SheetSize.A3_LANDSCAPE, template=SheetTemplate.from_svg(_SAMPLE_TB_SVG))
    scene_items = _parse_svg_scene(
        tb_sheet.to_svg(theme=Theme.ISO_WHITE),
        tb_sheet.height_mm,
        THEME_COLORS[Theme.ISO_WHITE],
    )
    assert any(
        isinstance(item, _VectorItem) and (item.fill or "").upper() == "#0055A4"
        for item in scene_items
    )

    # DXF entities from template exist on TITLE_BLOCK / BORDER layers with substituted text
    dxf_doc = read_dxf_file(str(dxf_out))
    msp = dxf_doc.modelspace()
    tb_texts = [
        str(e.dxf.text) for e in msp if e.dxftype() == "TEXT" and e.dxf.layer == "TITLE_BLOCK"
    ]
    assert any("PART ONE" in t for t in tb_texts)
    assert any(e.dxf.layer == "BORDER" for e in msp)

    # Confirm valid XML root on sheet SVG output
    parsed = ET.fromstring(svg1)
    assert parsed.tag.endswith("svg")


def test_dxf_text_alignment_and_explicit_field_precedence() -> None:
    from ezdxf.enums import TextEntityAlignment

    from build123d_techdraw.core.template import _dxf_text_alignment

    assert _dxf_text_alignment(TextEntityAlignment.LEFT) == ("start", "BASELINE")
    assert _dxf_text_alignment(TextEntityAlignment.CENTER) == ("middle", "BASELINE")
    assert _dxf_text_alignment(TextEntityAlignment.RIGHT) == ("end", "BASELINE")
    assert _dxf_text_alignment(TextEntityAlignment.MIDDLE) == ("middle", "MIDDLE")
    assert _dxf_text_alignment(TextEntityAlignment.TOP_CENTER) == ("middle", "TOP")
    assert _dxf_text_alignment(TextEntityAlignment.MIDDLE_LEFT) == ("start", "MIDDLE")
    assert _dxf_text_alignment(TextEntityAlignment.MIDDLE_CENTER) == ("middle", "MIDDLE")
    assert _dxf_text_alignment(TextEntityAlignment.MIDDLE_RIGHT) == ("end", "MIDDLE")
    assert _dxf_text_alignment(TextEntityAlignment.BOTTOM_LEFT) == ("start", "BOTTOM")

    tpl = SheetTemplate.from_svg(
        _SAMPLE_TB_SVG,
        defaults={
            "PROJECT": "CORP PROJ",
            "SUBTITLE": "CORP SUB",
            "FINISH": "ANODIZE",
            "AUTHOR": "CORP ENG",
            "STATUS": "DRAFT",
            "UNITS": "IN",
        },
    )
    # Default TitleBlockInfo keeps template defaults; explicit non-defaults override them.
    info_default = TitleBlockInfo(drawing_title="BASE", drawing_no="D-1")
    lookup_default = tpl._build_field_lookup(info_default)
    assert lookup_default["PROJECT"] == "CORP PROJ"
    assert lookup_default["SUBTITLE"] == "CORP SUB"
    assert lookup_default["FINISH"] == "ANODIZE"
    assert lookup_default["AUTHOR"] == "CORP ENG"

    info_override = TitleBlockInfo(
        drawing_title="BASE",
        drawing_no="D-1",
        project="CUSTOM PROJ",
        subtitle="CUSTOM SUB",
        finish="BEAD BLAST",
        author="JANE",
        status="RELEASED",
        units="MM",
    )
    lookup_override = tpl._build_field_lookup(info_override)
    assert lookup_override["PROJECT"] == "CUSTOM PROJ"
    assert lookup_override["SUBTITLE"] == "CUSTOM SUB"
    assert lookup_override["FINISH"] == "BEAD BLAST"
    assert lookup_override["AUTHOR"] == "JANE"
    assert lookup_override["DRAWN_BY"] == "JANE"
    assert lookup_override["STATUS"] == "RELEASED"
    assert lookup_override["UNITS"] == "MM"
