"""Security regression tests for SVG/HTML sanitization, escaping, and booklet path handling."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import build123d as bd

from build123d_techdraw import (
    DrawingBooklet,
    DrawingSheet,
    SheetSize,
    SheetTemplate,
    TemplateMode,
    TitleBlockInfo,
    ViewType,
)
from build123d_techdraw.renderers.html import HTMLRenderer


def test_template_sanitizer_strips_xss_vectors_and_preserves_safe_refs() -> None:
    """Malicious SVG template payloads are neutralized while safe local refs and raster logos stay."""
    malicious_svg = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"
     width="297mm" height="210mm" viewBox="0 0 297 210" onload="alert('root')">
  <defs>
    <linearGradient id="grad1"><stop offset="0%" stop-color="#0284C7"/></linearGradient>
    <g id="logoShape"><circle cx="5" cy="5" r="3" fill="#0284C7"/></g>
    <style type="text/css">
      @import url("https://evil.example/a.css");
      @import "https://evil.example/b.css";
      /* split comment */
      .box {
        fill: url(#grad1);
        background: url("https://evil.example/bg.png");
        behavior: url(evil.htc);
        width: expression(alert(1));
      }
    </style>
  </defs>
  <script>alert('script')</script>
  <foreignObject width="10" height="10"><body xmlns="http://www.w3.org/1999/xhtml"/></foreignObject>
  <a href="javascript:alert('link')"><text x="10" y="10">bad-link</text></a>
  <animate attributeName="href" to="javascript:alert('anim')"/>
  <set attributeName="onload" to="alert('set')"/>
  <rect x="5" y="5" width="287" height="200" fill="none" stroke="#000000"
        onclick="alert('click')" ONERROR="alert('err')"
        style="fill: ur/**/l(javascript:alert(1)); behavior: url(x.htc); stroke: #0284C7"/>
  <use href="#logoShape" x="10" y="10"/>
  <use href="javascript:alert('use')"/>
  <use xlink:href="https://evil.example/ext.svg#x"/>
  <image x="20" y="20" width="10" height="10" href="data:image/png;base64,iVBORw0KGgo="/>
  <image x="35" y="20" width="10" height="10" href="data:image/svg+xml;base64,PHN2Zy8+"/>
  <image x="50" y="20" width="10" height="10" href="/etc/passwd"/>
  <g id="title_block" data-techdraw="title_block" transform="translate(150, 170)">
    <rect x="0" y="0" width="140" height="35" fill="#FFFFFF" stroke="#000000"/>
    <text x="5" y="10" font-size="3">${TITLE}</text>
  </g>
</svg>"""

    tpl = SheetTemplate.from_svg(malicious_svg, mode=TemplateMode.SHEET)
    sheet = DrawingSheet(
        sheet_size=SheetSize.A4_LANDSCAPE,
        title_info=TitleBlockInfo(drawing_title="SAFE TITLE", drawing_no="SEC-001"),
        template=tpl,
    )
    svg = sheet.to_svg()
    html_comp = HTMLRenderer.render_component(sheet, include_script=False)

    for payload in (
        "alert(",
        "javascript:",
        "onload=",
        "onclick=",
        "onerror=",
        "ONERROR=",
        "@import",
        "evil.example",
        "behavior:",
        "expression(",
        "foreignObject",
        "bad-link",
        "data:image/svg+xml",
        "/etc/passwd",
        "<animate",
        "<set ",
    ):
        assert payload not in svg, f"Unsanitized payload leaked into SVG: {payload!r}"
        assert payload not in html_comp, f"Unsanitized payload leaked into HTML: {payload!r}"

    # Safe local references and raster data URI logo must survive sanitization
    assert "data:image/png;base64,iVBORw0KGgo=" in svg
    assert re.search(r'href="#tpl_[0-9a-f]+_logoShape"', svg)
    assert re.search(r"url\(#tpl_[0-9a-f]+_grad1\)", svg)

    # Resulting SVG remains well-formed XML
    ET.fromstring(svg)


def test_svg_and_html_json_interpolations_are_escaped() -> None:
    """User strings with XML/HTML metacharacters cannot break attributes, SVG XML, or JSON tags."""
    box = bd.Box(20, 15, 10)
    sheet = DrawingSheet(
        sheet_size=SheetSize.A4_LANDSCAPE,
        title_info=TitleBlockInfo(
            drawing_no='DWG" onload="alert(1)',
            drawing_title="</script><!-- <img src=x onerror=alert(1)> -->",
        ),
    )
    v = sheet.add_view(
        box,
        view_type=ViewType.FRONT,
        center=(100.0, 100.0),
        scale=1.0,
    )
    v.view_label = "FRONT <script>alert(1)</script>"
    v.scale_label = "SCALE 1:1 & <unsafe>"
    sheet.add_section_view(
        box,
        cutting_plane=bd.Plane.XZ,
        center=(200.0, 100.0),
        scale=1.0,
        hatch='steel" onload="alert(2)',
    )
    sheet.add_bom_item(item_no=1, qty=2, part_no="P<1>", description="A & B", material="Steel")

    svg = sheet.to_svg()
    root = ET.fromstring(svg)
    assert root.attrib["id"] == 'sheet_DWG" onload="alert(1)'
    assert "onload" not in root.attrib
    assert "<script>" not in svg

    html_comp = HTMLRenderer.render_component(sheet, include_script=False)
    m = re.search(
        r'<script type="application/json" slot="scene">(.*?)</script>',
        html_comp,
        re.DOTALL,
    )
    assert m is not None
    raw_scene_json = m.group(1)
    assert "<" not in raw_scene_json
    assert ">" not in raw_scene_json
    parsed = json.loads(raw_scene_json)
    assert parsed["title"] == "</script><!-- <img src=x onerror=alert(1)> -->"


def test_booklet_export_svgs_prevents_path_traversal(tmp_path: Path) -> None:
    """DrawingBooklet.export_svgs confines output filenames strictly within output_dir."""
    out_dir = tmp_path / "booklet_out"
    sheets = [
        DrawingSheet(
            sheet_size=SheetSize.A4_LANDSCAPE,
            title_info=TitleBlockInfo(drawing_title="SEC SHEET", drawing_no=dwg_no),
        )
        for dwg_no in ("../../escape", "/etc/passwd", r"..\..\win", "---", "DWG-001")
    ]
    booklet = DrawingBooklet(title="SECURITY TEST", sheets=sheets)
    exported = booklet.export_svgs(str(out_dir))

    assert len(exported) == len(sheets)
    out_root = out_dir.resolve()
    for p_str in exported:
        p = Path(p_str).resolve()
        assert p.exists()
        assert p.parent == out_root

    assert Path(exported[3]).name == "04_sheet_4.svg"
    assert Path(exported[4]).name == "05_dwg_001.svg"
    assert list(tmp_path.iterdir()) == [out_dir]
