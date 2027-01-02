"""Custom corporate title block and sheet template engine (SVG & DXF)."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import math
import os
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from ezdxf import colors as dxf_colors
from ezdxf import path as dxf_path
from ezdxf.document import Drawing
from ezdxf.entities.attrib import AttDef, Attrib
from ezdxf.entities.circle import Circle
from ezdxf.entities.dxfentity import DXFEntity
from ezdxf.entities.hatch import Hatch
from ezdxf.entities.insert import Insert
from ezdxf.entities.line import Line
from ezdxf.entities.lwpolyline import LWPolyline
from ezdxf.entities.mtext import MText
from ezdxf.entities.polyline import Polyline
from ezdxf.entities.solid import Solid, Trace
from ezdxf.entities.text import Text
from ezdxf.enums import TextEntityAlignment
from ezdxf.filemanagement import readfile as dxf_readfile
from ezdxf.layouts.base import BaseLayout
from ezdxf.math import Matrix44, Vec2, Vec3

from build123d_techdraw.annotations.symbols import projection_symbol_elements
from build123d_techdraw.core.directive import SheetDirective
from build123d_techdraw.core.title_block import _STANDARD_FIELD_MAP, TitleBlockInfo

if TYPE_CHECKING:
    from build123d_techdraw.core.sheet import DrawingSheet

__all__ = ["SheetTemplate", "TemplateMode"]

AnchorMode = Literal["bottom_right", "bottom_left", "top_right", "top_left"]
FitMode = Literal["fit", "stretch", "exact"]
MissingBehavior = Literal["empty", "keep", "error"]
BBox2D = tuple[float, float, float, float]

_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z0-9_.\- ]+?)(?::-(.*?))?\}")
_NUM_RE = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_ANY_URL_RE = re.compile(r"url\(\s*(?:'([^']*)'|\"([^\"]*)\"|([^)]*))\s*\)", re.IGNORECASE)
_CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_IMPORT_RE = re.compile(r"@import\b[^;]*(?:;|$)", re.IGNORECASE)
_CSS_DANGEROUS_PROP_RE = re.compile(r"^(?:behavior|-moz-binding)$", re.IGNORECASE)
_CSS_DANGEROUS_PROP_SEARCH_RE = re.compile(r"\b(?:behavior|-moz-binding)\s*:", re.IGNORECASE)
_CSS_DANGEROUS_VAL_RE = re.compile(r"\bexpression\s*\(|javascript\s*:", re.IGNORECASE)
_SAFE_IMAGE_DATA_URI_RE = re.compile(
    r"^data:image/(?:png|jpeg|jpg|gif|webp);base64,[A-Za-z0-9+/=]+$",
    re.IGNORECASE,
)
_CSS_RULE_RE = re.compile(r"([^{}]+)\{([^{}]*)\}")
_TRANSFORM_RE = re.compile(r"([a-zA-Z]+)\s*\(([^)]*)\)")

_STRIPPED_TAGS: frozenset[str] = frozenset(
    {
        "script",
        "foreignobject",
        "metadata",
        "namedview",
        "rdf",
        "title",
        "desc",
        "a",
        "animate",
        "animatecolor",
        "animatemotion",
        "animatetransform",
        "set",
        "handler",
        "listener",
        "iframe",
        "object",
        "embed",
        "applet",
        "link",
        "meta",
        "base",
    }
)
_STRIPPED_ATTRS: frozenset[str] = frozenset({"srcdoc", "formaction"})
_GEOM_TAGS: frozenset[str] = frozenset(
    {"rect", "line", "circle", "ellipse", "polyline", "polygon", "path"}
)

_UNIT_TO_MM: dict[str, float] = {
    "": 1.0,
    "mm": 1.0,
    "cm": 10.0,
    "in": 25.4,
    "pt": 25.4 / 72.0,
    "pc": 25.4 / 6.0,
    "px": 25.4 / 96.0,
}

_DXF_INSUNITS_TO_MM: dict[int, float] = {
    0: 1.0,
    1: 25.4,
    2: 304.8,
    4: 1.0,
    5: 10.0,
    6: 1000.0,
}

_NAMED_NEUTRAL_RGB: dict[str, tuple[float, float, float]] = {
    "black": (0.0, 0.0, 0.0),
    "white": (1.0, 1.0, 1.0),
    "gray": (0.502, 0.502, 0.502),
    "grey": (0.502, 0.502, 0.502),
    "darkgray": (0.663, 0.663, 0.663),
    "darkgrey": (0.663, 0.663, 0.663),
    "dimgray": (0.412, 0.412, 0.412),
    "dimgrey": (0.412, 0.412, 0.412),
    "lightgray": (0.827, 0.827, 0.827),
    "lightgrey": (0.827, 0.827, 0.827),
    "silver": (0.753, 0.753, 0.753),
}

_NAMED_CHROMATIC_RGB: dict[str, tuple[float, float, float]] = {
    "red": (1.0, 0.0, 0.0),
    "green": (0.0, 0.502, 0.0),
    "blue": (0.0, 0.0, 1.0),
    "cyan": (0.0, 1.0, 1.0),
    "magenta": (1.0, 0.0, 1.0),
    "yellow": (1.0, 1.0, 0.0),
    "orange": (1.0, 0.647, 0.0),
    "navy": (0.0, 0.0, 0.502),
    "teal": (0.0, 0.502, 0.502),
    "purple": (0.502, 0.0, 0.502),
}


def _normalize_key(key: str) -> str:
    """Normalize a placeholder or metadata field name to UPPER_SNAKE_CASE."""
    return re.sub(r"[\s.\-]+", "_", key.strip()).upper().strip("_")


_NORM_STANDARD_FIELD_MAP: dict[str, str] = {
    _normalize_key(k): v for k, v in _STANDARD_FIELD_MAP.items()
}

_TB_FIELD_DEFAULTS: dict[str, Any] = {
    name: f.default
    for name, f in TitleBlockInfo.__dataclass_fields__.items()
    if f.default is not dataclasses.MISSING
}


class TemplateMode(Enum):
    """How a ``SheetTemplate`` integrates with a ``DrawingSheet``."""

    SHEET = "sheet"
    TITLE_BLOCK = "title_block"

    @classmethod
    def coerce(cls, value: TemplateMode | str) -> TemplateMode:
        """Coerce a ``TemplateMode`` or case-insensitive string into a ``TemplateMode``."""
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            norm = _normalize_key(value).lower()
            if norm == "sheet":
                return cls.SHEET
            if norm in ("title_block", "titleblock"):
                return cls.TITLE_BLOCK
            raise ValueError(
                f"Unknown template mode {value!r}; expected 'sheet', 'title_block', or 'auto'."
            )
        raise TypeError(f"Expected TemplateMode or str, got {type(value).__name__}")


def _local_name(tag: str) -> str:
    """Strip XML namespace URI from an element or attribute name."""
    if tag.startswith("{"):
        end = tag.find("}")
        if end >= 0:
            return tag[end + 1 :]
    if ":" in tag and not tag.startswith("data-"):
        return tag.split(":", 1)[1]
    return tag


def _parse_length_mm(raw: str | None) -> float | None:
    """Parse an SVG length attribute into millimeters, returning None for '%' or invalid values."""
    if not raw:
        return None
    m = re.match(r"^\s*([-+]?(?:\d+\.?\d*|\.\d+))\s*([a-zA-Z%]*)\s*$", raw)
    if m is None:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit == "%":
        return None
    factor = _UNIT_TO_MM.get(unit)
    return val * factor if factor is not None else None


def _parse_viewbox(raw: str | None) -> tuple[float, float, float, float] | None:
    """Parse an SVG ``viewBox`` attribute into ``(min_x, min_y, width, height)``."""
    if not raw:
        return None
    nums = [float(v) for v in _NUM_RE.findall(raw)]
    if len(nums) != 4 or nums[2] <= 0.0 or nums[3] <= 0.0:
        return None
    return (nums[0], nums[1], nums[2], nums[3])


def _parse_inline_style(raw: str | None) -> dict[str, str]:
    """Parse an inline CSS ``style="..."`` string into an ordered lowercase dict."""
    if not raw:
        return {}
    out: dict[str, str] = {}
    for decl in raw.split(";"):
        if ":" in decl:
            k, v = decl.split(":", 1)
            key = k.strip().lower()
            val = v.strip()
            if key and val:
                out[key] = val
    return out


def _format_inline_style(decls: Mapping[str, str]) -> str:
    """Serialize a CSS declaration mapping back to an inline ``style`` value."""
    return "; ".join(f"{k}: {v}" for k, v in decls.items())


def _parse_rgb_unit(raw: str) -> tuple[float, float, float] | None:
    """Parse an SVG/CSS color literal to normalized ``(r, g, b)`` in ``[0, 1]``."""
    s = raw.strip().lower()
    if not s or s in ("none", "transparent", "currentcolor") or s.startswith(("var(", "url(")):
        return None
    if s in _NAMED_NEUTRAL_RGB:
        return _NAMED_NEUTRAL_RGB[s]
    if s in _NAMED_CHROMATIC_RGB:
        return _NAMED_CHROMATIC_RGB[s]
    if s.startswith("#"):
        hx = s[1:]
        if len(hx) in (3, 4):
            try:
                return (
                    int(hx[0] * 2, 16) / 255.0,
                    int(hx[1] * 2, 16) / 255.0,
                    int(hx[2] * 2, 16) / 255.0,
                )
            except ValueError:
                return None
        if len(hx) in (6, 8):
            try:
                return (
                    int(hx[0:2], 16) / 255.0,
                    int(hx[2:4], 16) / 255.0,
                    int(hx[4:6], 16) / 255.0,
                )
            except ValueError:
                return None
        return None
    if s.startswith("rgb(") and s.endswith(")"):
        body = s[4:-1]
        is_pct = "%" in body
        nums = [float(v) for v in _NUM_RE.findall(body)]
        if len(nums) >= 3:
            denom = 100.0 if is_pct else 255.0
            return (
                max(0.0, min(1.0, nums[0] / denom)),
                max(0.0, min(1.0, nums[1] / denom)),
                max(0.0, min(1.0, nums[2] / denom)),
            )
    return None


def _color_sat_lum(rgb: tuple[float, float, float]) -> tuple[float, float]:
    """Return ``(saturation, relative_luminance)`` in ``[0, 1]``."""
    r, g, b = rgb
    sat = max(r, g, b) - min(r, g, b)
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return sat, lum


def _adapt_stroke_color(raw: str) -> str:
    """Map monochrome neutral stroke colors to theme CSS vars while preserving brand colors."""
    rgb = _parse_rgb_unit(raw)
    if rgb is None:
        return raw
    sat, lum = _color_sat_lum(rgb)
    if sat > 0.12:
        return raw
    if lum < 0.30:
        return "var(--border-main)"
    return "var(--border-sub)"


def _adapt_text_fill_color(raw: str) -> str:
    """Map monochrome neutral text fills to theme CSS vars while preserving brand colors."""
    rgb = _parse_rgb_unit(raw)
    if rgb is None:
        return raw
    sat, lum = _color_sat_lum(rgb)
    if sat > 0.12:
        return raw
    if lum < 0.30:
        return "var(--text-main)"
    if lum <= 0.75:
        return "var(--text-muted)"
    return "var(--text-main)"


def _adapt_shape_fill_color(
    raw: str,
    *,
    is_full_sheet_rect: bool,
    mode: TemplateMode,
) -> tuple[str, str | None]:
    """Map monochrome neutral shape fills to theme CSS vars and optional helper class."""
    rgb = _parse_rgb_unit(raw)
    if rgb is None:
        return raw, None
    sat, lum = _color_sat_lum(rgb)
    if sat > 0.12:
        return raw, None
    if lum > 0.90:
        if is_full_sheet_rect and mode is TemplateMode.SHEET:
            return "var(--bg-color)", "sheet-bg"
        return "var(--title-bg)", None
    if lum > 0.75:
        return "var(--table-header-bg)", None
    if lum < 0.25:
        return "var(--text-main)", None
    return "var(--text-muted)", None


def _is_safe_svg_href(value: str, *, tag: str) -> bool:
    """Allow only local fragment refs (``#id``) or safe raster data URIs on ``<image>``."""
    stripped = value.strip()
    if not stripped:
        return False
    normalized = re.sub(r"[\x00-\x20]+", "", stripped)
    if normalized.startswith("#"):
        return len(normalized) > 1
    if tag == "image":
        return _SAFE_IMAGE_DATA_URI_RE.match(normalized) is not None
    return False


def _rewrite_url_refs(value: str, id_map: Mapping[str, str]) -> str:
    """Rewrite local ``url(#old)`` refs using ``id_map`` and strip non-fragment ``url(...)``."""
    if "url(" not in value.lower():
        return value

    def _replace_url(match: re.Match[str]) -> str:
        target = (match.group(1) or match.group(2) or match.group(3) or "").strip()
        if target.startswith("#") and len(target) > 1:
            ref = target[1:]
            return f"url(#{id_map.get(ref, ref)})"
        return "none"

    return _ANY_URL_RE.sub(_replace_url, value)


def _sanitize_inline_style(raw: str, id_map: Mapping[str, str]) -> str:
    """Sanitize a CSS declaration list against external ``url(...)`` and scriptable rules."""
    cleaned = _CSS_COMMENT_RE.sub("", raw)
    cleaned = _CSS_IMPORT_RE.sub("", cleaned)
    cleaned = _rewrite_url_refs(cleaned, id_map)
    if _CSS_DANGEROUS_VAL_RE.search(cleaned) or _CSS_DANGEROUS_PROP_SEARCH_RE.search(cleaned):
        decls = _parse_inline_style(cleaned)
        safe_decls = {
            k: v
            for k, v in decls.items()
            if not _CSS_DANGEROUS_PROP_RE.match(k) and not _CSS_DANGEROUS_VAL_RE.search(v)
        }
        return _format_inline_style(safe_decls)
    return cleaned


def _scope_css_text(
    css_text: str,
    scope_class: str,
    id_map: Mapping[str, str],
    theme_adapt: bool,
) -> str:
    """Scope CSS rules inside a template ``<style>`` block and rewrite ``url(#...)`` refs."""
    cleaned = _CSS_COMMENT_RE.sub("", css_text)
    cleaned = _CSS_IMPORT_RE.sub("", cleaned)
    scoped = _rewrite_url_refs(cleaned, id_map)

    def _replace_rule(match: re.Match[str]) -> str:
        sel_raw, body_raw = match.group(1), match.group(2)
        body_sanitized = _sanitize_inline_style(body_raw, id_map)
        if sel_raw.strip().startswith("@"):
            return f"{sel_raw}{{{body_sanitized}}}"
        new_sels: list[str] = []
        for sel in sel_raw.split(","):
            s = sel.strip()
            if not s:
                continue
            if s in (":root", "svg"):
                new_sels.append(f".{scope_class}")
            elif s.startswith(f".{scope_class}"):
                new_sels.append(s)
            else:
                new_sels.append(f".{scope_class} {s}")
        if not new_sels:
            return ""
        body_str = body_sanitized
        if theme_adapt:
            decls = _parse_inline_style(body_sanitized)
            if "stroke" in decls:
                decls["stroke"] = _adapt_stroke_color(decls["stroke"])
            if "fill" in decls:
                decls["fill"], _ = _adapt_shape_fill_color(
                    decls["fill"], is_full_sheet_rect=False, mode=TemplateMode.TITLE_BLOCK
                )
            body_str = _format_inline_style(decls)
        return f"{', '.join(new_sels)} {{ {body_str} }}"

    return _CSS_RULE_RE.sub(_replace_rule, scoped)


def _sanitize_svg_tree(
    src_root: ET.Element,
    *,
    scope_class: str,
    id_prefix: str,
    theme_adapt: bool,
    mode: TemplateMode,
    vb_w: float,
    vb_h: float,
) -> tuple[ET.Element, list[ET.Element]]:
    """Strip unsafe/editor tags & namespaces, scope IDs/styles, and optionally adapt monochrome colors."""
    id_map: dict[str, str] = {}
    for el in src_root.iter():
        raw_id = el.attrib.get("id")
        if raw_id:
            id_map[raw_id] = f"{id_prefix}{raw_id}"

    defs_children: list[ET.Element] = []

    def _clean_node(
        src: ET.Element, *, is_root: bool, in_defs: bool, in_tb: bool
    ) -> ET.Element | None:
        tag = _local_name(src.tag).lower()
        if tag in _STRIPPED_TAGS:
            return None

        if tag == "defs":
            for child in src:
                cleaned_def = _clean_node(child, is_root=False, in_defs=True, in_tb=False)
                if cleaned_def is not None:
                    defs_children.append(cleaned_def)
            return None

        if tag == "style":
            style_el = ET.Element("style", {"type": "text/css"})
            if src.text:
                style_el.text = _scope_css_text(src.text, scope_class, id_map, theme_adapt)
            defs_children.append(style_el)
            return None

        clean_tag = "g" if is_root else _local_name(src.tag)
        attrib: dict[str, str] = {}
        for attr_k, attr_v in src.attrib.items():
            attr_local = _local_name(attr_k).lower()
            if attr_local.startswith("on") or attr_local in _STRIPPED_ATTRS:
                continue
            if is_root and attr_local in (
                "width",
                "height",
                "viewbox",
                "version",
                "xmlns",
                "space",
            ):
                continue
            if attr_k.startswith("{"):
                uri, local = attr_k[1:].split("}", 1)
                if "xlink" in uri and local.lower() == "href":
                    attrib["href"] = attr_v
                elif "freecad" in uri.lower() and local == "editable":
                    attrib["data-freecad-editable"] = attr_v
                continue
            if ":" in attr_k and not attr_k.startswith("data-"):
                prefix, local = attr_k.split(":", 1)
                if prefix.lower() == "xlink" and local.lower() == "href":
                    attrib["href"] = attr_v
                elif prefix.lower() == "freecad" and local == "editable":
                    attrib["data-freecad-editable"] = attr_v
                continue
            if attr_local == "href":
                attrib["href"] = attr_v
                continue
            attrib[attr_k] = attr_v

        if "id" in attrib and attrib["id"] in id_map:
            attrib["id"] = id_map[attrib["id"]]
        if "href" in attrib:
            href_val = attrib["href"]
            if not _is_safe_svg_href(href_val, tag=clean_tag.lower()):
                del attrib["href"]
            elif href_val.strip().startswith("#"):
                ref = href_val.strip()[1:]
                attrib["href"] = f"#{id_map.get(ref, ref)}"

        for k, v in list(attrib.items()):
            if k.lower() == "style":
                cleaned_style = _sanitize_inline_style(v, id_map)
                if cleaned_style:
                    attrib[k] = cleaned_style
                else:
                    del attrib[k]
            elif "url(" in v.lower():
                attrib[k] = _rewrite_url_refs(v, id_map)

        node_is_tb = in_tb
        if not is_root and not in_defs:
            cls_tokens_raw = attrib.get("class", "").lower().split()
            node_id_lower = attrib.get("id", "").lower()
            td_role_lower = attrib.get("data-techdraw", "").lower()
            if (
                mode is TemplateMode.TITLE_BLOCK
                or td_role_lower == "title_block"
                or "title-block" in cls_tokens_raw
                or "title_block" in cls_tokens_raw
                or "template-title-block" in cls_tokens_raw
                or "titleblock" in node_id_lower
                or "title_block" in node_id_lower
                or "title-block" in node_id_lower
            ):
                node_is_tb = True

        if theme_adapt and not is_root:
            style_dict = _parse_inline_style(attrib.get("style"))
            is_text = clean_tag.lower() in ("text", "tspan")
            is_full_rect = False
            if clean_tag.lower() == "rect":
                rw = _parse_length_mm(attrib.get("width"))
                rh = _parse_length_mm(attrib.get("height"))
                if rw is not None and rh is not None and rw >= 0.9 * vb_w and rh >= 0.9 * vb_h:
                    is_full_rect = True

            if "stroke" in attrib:
                attrib["stroke"] = _adapt_stroke_color(attrib["stroke"])
            if "stroke" in style_dict:
                style_dict["stroke"] = _adapt_stroke_color(style_dict["stroke"])

            if is_text:
                if "fill" in attrib:
                    attrib["fill"] = _adapt_text_fill_color(attrib["fill"])
                if "fill" in style_dict:
                    style_dict["fill"] = _adapt_text_fill_color(style_dict["fill"])
                if (
                    clean_tag.lower() == "text"
                    and "fill" not in attrib
                    and "fill" not in style_dict
                    and not in_defs
                ):
                    attrib["fill"] = "var(--text-main)"
            else:
                extra_cls: str | None = None
                if "fill" in attrib:
                    attrib["fill"], cls1 = _adapt_shape_fill_color(
                        attrib["fill"], is_full_sheet_rect=is_full_rect, mode=mode
                    )
                    extra_cls = extra_cls or cls1
                if "fill" in style_dict:
                    style_dict["fill"], cls2 = _adapt_shape_fill_color(
                        style_dict["fill"], is_full_sheet_rect=is_full_rect, mode=mode
                    )
                    extra_cls = extra_cls or cls2
                if extra_cls:
                    existing_cls = attrib.get("class", "").split()
                    if extra_cls not in existing_cls:
                        existing_cls.append(extra_cls)
                    attrib["class"] = " ".join(existing_cls)

            if style_dict:
                attrib["style"] = _format_inline_style(style_dict)

        if not is_root and not in_defs:
            cls_parts = attrib.get("class", "").split()
            if "sheet-bg" not in cls_parts:
                if node_is_tb:
                    if "template-title-block" not in cls_parts:
                        cls_parts.append("template-title-block")
                elif (
                    mode is TemplateMode.SHEET
                    and clean_tag.lower() in (_GEOM_TAGS | {"text", "tspan"})
                    and "template-border" not in cls_parts
                ):
                    cls_parts.append("template-border")
                if cls_parts:
                    attrib["class"] = " ".join(cls_parts)

        node = ET.Element(clean_tag, attrib)
        node.text = src.text
        node.tail = src.tail
        for child in src:
            cleaned = _clean_node(child, is_root=False, in_defs=in_defs, in_tb=node_is_tb)
            if cleaned is not None:
                node.append(cleaned)
        return node

    clean_root = _clean_node(src_root, is_root=True, in_defs=False, in_tb=False)
    assert clean_root is not None
    return clean_root, defs_children


def _scan_placeholders(root: ET.Element) -> tuple[tuple[str, ...], dict[str, str]]:
    """Collect unique normalized placeholder keys and inline defaults in document order."""
    seen: list[str] = []
    inline_defaults: dict[str, str] = {}

    def _add_key(raw_key: str, default_val: str | None = None) -> None:
        norm = _normalize_key(raw_key)
        if not norm or norm == "PROJECTION_SYMBOL":
            return
        if norm not in seen:
            seen.append(norm)
        if default_val is not None and norm not in inline_defaults:
            inline_defaults[norm] = default_val

    for el in root.iter():
        tag = _local_name(el.tag).lower()
        fc_key = el.attrib.get("data-freecad-editable")
        full_text = "".join(el.itertext()) if tag == "text" else (el.text or "")
        if fc_key:
            matches = list(_PLACEHOLDER_RE.finditer(full_text))
            if matches:
                for m in matches:
                    _add_key(m.group(1), m.group(2))
            else:
                sample = full_text.strip()
                _add_key(fc_key, sample if sample else None)
            continue

        if tag == "text":
            for m in _PLACEHOLDER_RE.finditer(full_text):
                _add_key(m.group(1), m.group(2))

    return tuple(seen), inline_defaults


_Affine2D = tuple[float, float, float, float, float, float]


def _mat_mul(m1: _Affine2D, m2: _Affine2D) -> _Affine2D:
    """Multiply two 2D affine matrices ``(a, b, c, d, e, f)``."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _parse_svg_transform(raw: str | None) -> _Affine2D:
    """Parse an SVG ``transform`` attribute into an affine 2D tuple ``(a, b, c, d, e, f)``."""
    mat: _Affine2D = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    if not raw:
        return mat
    for m in _TRANSFORM_RE.finditer(raw):
        fn = m.group(1).lower()
        nums = [float(v) for v in _NUM_RE.findall(m.group(2))]
        cur: _Affine2D = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        if fn == "translate" and len(nums) >= 1:
            cur = (1.0, 0.0, 0.0, 1.0, nums[0], nums[1] if len(nums) >= 2 else 0.0)
        elif fn == "scale" and len(nums) >= 1:
            sx = nums[0]
            sy = nums[1] if len(nums) >= 2 else sx
            cur = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif fn == "rotate" and len(nums) >= 1:
            rad = math.radians(nums[0])
            cs, sn = math.cos(rad), math.sin(rad)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                cur = (
                    cs,
                    sn,
                    -sn,
                    cs,
                    cx - cs * cx + sn * cy,
                    cy - sn * cx - cs * cy,
                )
            else:
                cur = (cs, sn, -sn, cs, 0.0, 0.0)
        elif fn == "matrix" and len(nums) >= 6:
            cur = (nums[0], nums[1], nums[2], nums[3], nums[4], nums[5])
        mat = _mat_mul(mat, cur)
    return mat


def _apply_affine(mat: _Affine2D, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f = mat
    return (a * x + c * y + e, b * x + d * y + f)


def _element_points_for_bbox(el: ET.Element) -> list[tuple[float, float]]:
    """Extract representative 2D user-space points from a primitive or text SVG element."""
    tag = _local_name(el.tag).lower()
    attrib = el.attrib
    if tag == "line":
        return [
            (_parse_length_mm(attrib.get("x1")) or 0.0, _parse_length_mm(attrib.get("y1")) or 0.0),
            (_parse_length_mm(attrib.get("x2")) or 0.0, _parse_length_mm(attrib.get("y2")) or 0.0),
        ]
    if tag == "rect":
        x = _parse_length_mm(attrib.get("x")) or 0.0
        y = _parse_length_mm(attrib.get("y")) or 0.0
        w = _parse_length_mm(attrib.get("width")) or 0.0
        h = _parse_length_mm(attrib.get("height")) or 0.0
        return [(x, y), (x + w, y + h)]
    if tag == "circle":
        cx = _parse_length_mm(attrib.get("cx")) or 0.0
        cy = _parse_length_mm(attrib.get("cy")) or 0.0
        r = _parse_length_mm(attrib.get("r")) or 0.0
        return [(cx - r, cy - r), (cx + r, cy + r)]
    if tag == "ellipse":
        cx = _parse_length_mm(attrib.get("cx")) or 0.0
        cy = _parse_length_mm(attrib.get("cy")) or 0.0
        rx = _parse_length_mm(attrib.get("rx")) or 0.0
        ry = _parse_length_mm(attrib.get("ry")) or 0.0
        return [(cx - rx, cy - ry), (cx + rx, cy + ry)]
    if tag in ("polyline", "polygon"):
        nums = [float(v) for v in _NUM_RE.findall(attrib.get("points", ""))]
        return [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
    if tag == "path":
        d = attrib.get("d", "")
        nums = [float(v) for v in _NUM_RE.findall(d)]
        # Conservative bounding cloud for absolute path coordinates when present
        return [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]
    if tag == "text":
        x = _parse_length_mm(attrib.get("x")) or 0.0
        y = _parse_length_mm(attrib.get("y")) or 0.0
        return [(x, y - 3.0), (x + 12.0, y + 1.0)]
    return []


def _subtree_bbox(
    root: ET.Element,
    parent_mat: _Affine2D = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0),
) -> BBox2D | None:
    """Compute the 2D bounding box of an SVG subtree in ``root``'s parent coordinate space."""
    pts: list[tuple[float, float]] = []

    def _walk(node: ET.Element, mat: _Affine2D) -> None:
        cur_mat = _mat_mul(mat, _parse_svg_transform(node.attrib.get("transform")))
        for px, py in _element_points_for_bbox(node):
            pts.append(_apply_affine(cur_mat, px, py))
        for child in node:
            _walk(child, cur_mat)

    _walk(root, parent_mat)
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def _detect_sheet_tb_bbox_mm(
    root: ET.Element,
    vb_x: float,
    vb_y: float,
    vb_w: float,
    vb_h: float,
    width_mm: float,
    height_mm: float,
) -> BBox2D:
    """Auto-detect the title block exclusion rectangle in template mm for a full-sheet template."""
    sx = width_mm / vb_w
    sy = height_mm / vb_h

    def _vb_to_mm(bb: BBox2D) -> BBox2D:
        return (
            max(0.0, (bb[0] - vb_x) * sx),
            max(0.0, (bb[1] - vb_y) * sy),
            min(width_mm, (bb[2] - vb_x) * sx),
            min(height_mm, (bb[3] - vb_y) * sy),
        )

    # 1. Explicit semantic title block container
    def _find_tb_container(node: ET.Element, mat: _Affine2D) -> BBox2D | None:
        cls_tokens = set(node.attrib.get("class", "").lower().split())
        node_id = node.attrib.get("id", "").lower()
        td_role = node.attrib.get("data-techdraw", "").lower()
        if (
            td_role == "title_block"
            or "title-block" in cls_tokens
            or "title_block" in cls_tokens
            or "template-title-block" in cls_tokens
            or "titleblock" in node_id
            or "title_block" in node_id
            or "title-block" in node_id
        ):
            bb = _subtree_bbox(node, mat)
            if bb is not None and (bb[2] - bb[0]) * sx < 0.9 * width_mm:
                return _vb_to_mm(bb)

        cur_mat = _mat_mul(mat, _parse_svg_transform(node.attrib.get("transform")))
        for child in node:
            found = _find_tb_container(child, cur_mat)
            if found is not None:
                return found
        return None

    explicit_bb = _find_tb_container(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    if explicit_bb is not None:
        return explicit_bb

    # 2. Cluster of placeholder text elements (preferably in bottom half)
    placeholder_pts: list[tuple[float, float]] = []

    def _collect_placeholder_pts(node: ET.Element, mat: _Affine2D) -> None:
        cur_mat = _mat_mul(mat, _parse_svg_transform(node.attrib.get("transform")))
        tag = _local_name(node.tag).lower()
        if tag == "text":
            txt = "".join(node.itertext())
            if _PLACEHOLDER_RE.search(txt) or node.attrib.get("data-freecad-editable"):
                tx = _parse_length_mm(node.attrib.get("x")) or 0.0
                ty = _parse_length_mm(node.attrib.get("y")) or 0.0
                px, py = _apply_affine(cur_mat, tx, ty)
                placeholder_pts.append(((px - vb_x) * sx, (py - vb_y) * sy))
        for child in node:
            _collect_placeholder_pts(child, cur_mat)

    _collect_placeholder_pts(root, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0))
    if placeholder_pts:
        br_pts = [p for p in placeholder_pts if p[0] > width_mm * 0.35 and p[1] > height_mm * 0.50]
        pts = br_pts or placeholder_pts
        return (
            max(0.0, min(p[0] for p in pts) - 10.0),
            max(0.0, min(p[1] for p in pts) - 10.0),
            min(width_mm, max(p[0] for p in pts) + 25.0),
            min(height_mm, max(p[1] for p in pts) + 12.0),
        )

    # 3. Conservative ISO 7200 bottom-right fallback
    return (
        max(0.0, width_mm - 188.0),
        max(0.0, height_mm - 44.0),
        width_mm,
        height_mm,
    )


# ---------------------------------------------------------------------------
# DXF -> SVG Compiler
# ---------------------------------------------------------------------------


def _dxf_entity_color_hex(
    entity: DXFEntity,
    doc: Drawing,
    inherited_color: int,
    inherited_true_color: int | None,
) -> str:
    """Resolve a DXF entity's effective RGB color as ``#RRGGBB`` (ACI 7 -> ``#000000``)."""
    if entity.dxf.hasattr("true_color"):
        tc = int(entity.dxf.true_color)
        return f"#{tc:06X}"

    aci = int(entity.dxf.get("color", 256))
    if aci == 0:  # BYBLOCK
        if inherited_true_color is not None:
            return f"#{inherited_true_color:06X}"
        aci = inherited_color
    elif aci == 256:  # BYLAYER
        layer_name = str(entity.dxf.get("layer", "0"))
        if layer_name in doc.layers:
            layer = doc.layers.get(layer_name)
            if layer.dxf.hasattr("true_color"):
                return f"#{int(layer.dxf.true_color):06X}"
            aci = abs(int(layer.dxf.get("color", 7)))
        else:
            aci = 7

    aci = abs(aci)
    if aci in (0, 7, 256):
        return "#000000"
    rgb = dxf_colors.aci2rgb(aci)
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _dxf_entity_stroke_width_mm(entity: DXFEntity, doc: Drawing, inherited_lw: int) -> float:
    """Resolve DXF lineweight in mm (clamped to ``[0.15, 2.0]``, default ``0.35``)."""
    lw = int(entity.dxf.get("lineweight", -1))
    if lw == -2:  # BYBLOCK
        lw = inherited_lw
    elif lw == -1:  # BYLAYER
        layer_name = str(entity.dxf.get("layer", "0"))
        if layer_name in doc.layers:
            lw = int(doc.layers.get(layer_name).dxf.get("lineweight", -3))
    if lw <= 0:
        return 0.35
    return max(0.15, min(2.0, lw / 100.0))


def _dxf_entity_dasharray(entity: DXFEntity, doc: Drawing) -> str | None:
    """Map standard DXF linetype names to paper-space SVG ``stroke-dasharray`` patterns."""
    lt = str(entity.dxf.get("linetype", "BYLAYER")).upper()
    if lt == "BYLAYER":
        layer_name = str(entity.dxf.get("layer", "0"))
        if layer_name in doc.layers:
            lt = str(doc.layers.get(layer_name).dxf.get("linetype", "CONTINUOUS")).upper()
    if "CENTER" in lt:
        return "8,1.5,1.5,1.5"
    if "DASHDOT" in lt or "PHANTOM" in lt:
        return "6,1.5,1.5,1.5"
    if "DASH" in lt or "HIDDEN" in lt:
        return "2.5,1.5"
    if "DOT" in lt:
        return "0.6,1.2"
    return None


def _dxf_layer_visible(doc: Drawing, layer_name: str) -> bool:
    if layer_name not in doc.layers:
        return True
    layer = doc.layers.get(layer_name)
    return bool(layer.is_on() and not layer.is_frozen())


def _dxf_path_to_svg_d(
    p: dxf_path.Path,
    min_x: float,
    max_y: float,
    unit_scale: float,
) -> tuple[str, list[tuple[float, float]]]:
    """Convert an ``ezdxf.path.Path`` into an SVG ``d`` string and sample points."""
    parts: list[str] = []
    pts: list[tuple[float, float]] = []

    def _pt(v: Vec2 | Vec3) -> tuple[float, float]:
        sx = (float(v.x) - min_x) * unit_scale
        sy = (max_y - float(v.y)) * unit_scale
        pts.append((float(v.x), float(v.y)))
        return sx, sy

    if len(p) > 0:
        sx0, sy0 = _pt(p.start)
        parts.append(f"M {sx0:.3f} {sy0:.3f}")

    for cmd in p:
        if isinstance(cmd, dxf_path.MoveTo):
            sx, sy = _pt(cmd.end)
            parts.append(f"M {sx:.3f} {sy:.3f}")
        elif isinstance(cmd, dxf_path.LineTo):
            sx, sy = _pt(cmd.end)
            parts.append(f"L {sx:.3f} {sy:.3f}")
        elif isinstance(cmd, dxf_path.Curve3To):
            cx, cy = _pt(cmd.ctrl)
            ex, ey = _pt(cmd.end)
            parts.append(f"Q {cx:.3f} {cy:.3f} {ex:.3f} {ey:.3f}")
        elif isinstance(cmd, dxf_path.Curve4To):
            c1x, c1y = _pt(cmd.ctrl1)
            c2x, c2y = _pt(cmd.ctrl2)
            ex, ey = _pt(cmd.end)
            parts.append(f"C {c1x:.3f} {c1y:.3f} {c2x:.3f} {c2y:.3f} {ex:.3f} {ey:.3f}")

    if p.is_closed and parts:
        parts.append("Z")
    return " ".join(parts), pts


def _dxf_text_alignment(align: TextEntityAlignment) -> tuple[str, str]:
    """Map an ``ezdxf`` text placement enum to SVG ``text-anchor`` and vertical align mode."""
    align_name = align.name
    if align is TextEntityAlignment.MIDDLE or "CENTER" in align_name:
        h_anchor = "middle"
    elif "RIGHT" in align_name:
        h_anchor = "end"
    else:
        h_anchor = "start"

    if "TOP" in align_name:
        v_align = "TOP"
    elif "MIDDLE" in align_name:
        v_align = "MIDDLE"
    elif "BOTTOM" in align_name:
        v_align = "BOTTOM"
    else:
        v_align = "BASELINE"
    return h_anchor, v_align


def _dxf_attr_placeholder(
    tag_name: str,
    raw_txt: str,
    bind_dxf_attributes: bool,
) -> str:
    """Synthesize a ``${TAG}`` placeholder from a DXF ``ATTDEF``/``ATTRIB`` when enabled."""
    if bind_dxf_attributes and tag_name and not _PLACEHOLDER_RE.search(raw_txt):
        stripped = raw_txt.strip()
        if stripped and _normalize_key(stripped) != _normalize_key(tag_name):
            return f"${{{tag_name}:-{stripped}}}"
        return f"${{{tag_name}}}"
    return raw_txt


def _is_title_block_context(layer_name: str, block_name: str) -> bool:
    u_layer = layer_name.upper()
    u_block = block_name.upper()
    return any(
        tok in name
        for name in (u_layer, u_block)
        for tok in ("TITLE", "TITLEBLOCK", "TITLE_BLOCK", "TB")
    )


def _dxf_to_svg_element_tree(
    doc: Drawing,
    *,
    layout: str,
    unit_scale: float | None,
    bind_dxf_attributes: bool,
    target_mode: TemplateMode | Literal["auto"],
) -> tuple[ET.Element, float, float]:
    """Compile a DXF document layout into an SVG ``<svg>`` ElementTree in millimeters."""
    if unit_scale is None:
        insunits = int(doc.header.get("$INSUNITS", 4))
        eff_scale = _DXF_INSUNITS_TO_MM.get(insunits, 1.0)
    else:
        eff_scale = float(unit_scale)

    layout_key = layout.strip()
    space: BaseLayout
    if layout_key.lower() == "auto":
        msp = doc.modelspace()
        space = msp
        if len(msp) == 0:
            for lyt in doc.layouts:
                if lyt.name != "Model" and len(lyt) > 0:
                    space = lyt
                    break
    elif layout_key.lower() == "modelspace":
        space = doc.modelspace()
    elif layout_key.lower() == "paperspace":
        space = doc.paperspace()
    else:
        space = doc.layouts.get(layout_key)

    # Collect flattened render records in model DXF units first so we can normalize bounds
    records: list[dict[str, Any]] = []
    all_pts: list[tuple[float, float]] = []

    def _collect_text_record(
        content: str,
        x: float,
        y: float,
        height: float,
        rot_deg: float,
        anchor: str,
        v_align: str,
        color_hex: str,
        cls_name: str,
        tag_attr: str | None = None,
    ) -> None:
        if not content:
            return
        # Approximate baseline offset for non-baseline DXF vertical alignments
        dy_dxf = 0.0
        if v_align == "TOP":
            dy_dxf = -0.82 * height
        elif v_align == "MIDDLE":
            dy_dxf = -0.35 * height
        rad = math.radians(rot_deg)
        # Apply vertical offset perpendicular to text baseline in DXF (Y-up)
        px = x - math.sin(rad) * dy_dxf
        py = y + math.cos(rad) * dy_dxf
        all_pts.append((px, py))
        all_pts.append((px + math.cos(rad) * height, py + math.sin(rad) * height))
        records.append(
            {
                "kind": "text",
                "text": content,
                "x": px,
                "y": py,
                "height": height,
                "rot": rot_deg,
                "anchor": anchor,
                "fill": color_hex,
                "class": cls_name,
                "tag_attr": tag_attr,
            }
        )

    def _walk_entity(
        entity: DXFEntity,
        *,
        block_name: str,
        parent_layer: str,
        parent_color: int,
        parent_true_color: int | None,
        parent_lw: int,
        depth: int,
    ) -> None:
        if depth > 8:
            return
        ent_layer = str(entity.dxf.get("layer", "0"))
        eff_layer = parent_layer if ent_layer == "0" and parent_layer else ent_layer
        if not _dxf_layer_visible(doc, eff_layer):
            return

        color_hex = _dxf_entity_color_hex(entity, doc, parent_color, parent_true_color)
        stroke_w = _dxf_entity_stroke_width_mm(entity, doc, parent_lw)
        dash = _dxf_entity_dasharray(entity, doc)
        in_tb = _is_title_block_context(eff_layer, block_name)
        cls_name = "template-title-block" if in_tb else "template-border"

        if isinstance(entity, Insert):
            ins_color = int(entity.dxf.get("color", 256))
            if ins_color == 256 and eff_layer in doc.layers:
                ins_color = abs(int(doc.layers.get(eff_layer).dxf.get("color", 7)))
            elif ins_color in (0, 256):
                ins_color = parent_color
            ins_tc = (
                int(entity.dxf.true_color)
                if entity.dxf.hasattr("true_color")
                else parent_true_color
            )
            ins_lw = int(entity.dxf.get("lineweight", -1))
            if ins_lw <= 0:
                ins_lw = parent_lw

            attribs = list(entity.attribs)
            if attribs:
                for attrib in attribs:
                    _walk_entity(
                        attrib,
                        block_name=entity.dxf.name,
                        parent_layer=eff_layer,
                        parent_color=ins_color,
                        parent_true_color=ins_tc,
                        parent_lw=ins_lw,
                        depth=depth + 1,
                    )
            else:
                blk = doc.blocks.get(entity.dxf.name)
                if blk is not None:
                    mat: Matrix44 = entity.matrix44()
                    for blk_ent in blk:
                        if isinstance(blk_ent, AttDef):
                            _emit_transformed_attdef(
                                blk_ent,
                                mat,
                                block_name=entity.dxf.name,
                                parent_layer=eff_layer,
                                parent_color=ins_color,
                                parent_true_color=ins_tc,
                            )

            for virt in entity.virtual_entities():
                _walk_entity(
                    virt,
                    block_name=entity.dxf.name,
                    parent_layer=eff_layer,
                    parent_color=ins_color,
                    parent_true_color=ins_tc,
                    parent_lw=ins_lw,
                    depth=depth + 1,
                )
            return

        if isinstance(entity, Line):
            s = entity.dxf.start
            e = entity.dxf.end
            all_pts.extend([(float(s.x), float(s.y)), (float(e.x), float(e.y))])
            records.append(
                {
                    "kind": "line",
                    "x1": float(s.x),
                    "y1": float(s.y),
                    "x2": float(e.x),
                    "y2": float(e.y),
                    "stroke": color_hex,
                    "stroke_width": stroke_w,
                    "dasharray": dash,
                    "class": cls_name,
                }
            )
            return

        if isinstance(entity, Circle):
            c = entity.dxf.center
            r = float(entity.dxf.radius)
            all_pts.extend([(float(c.x) - r, float(c.y) - r), (float(c.x) + r, float(c.y) + r)])
            records.append(
                {
                    "kind": "circle",
                    "cx": float(c.x),
                    "cy": float(c.y),
                    "r": r,
                    "stroke": color_hex,
                    "stroke_width": stroke_w,
                    "dasharray": dash,
                    "class": cls_name,
                }
            )
            return

        if isinstance(entity, (Solid, Trace)):
            v0 = entity.dxf.vtx0
            v1 = entity.dxf.vtx1
            v2 = entity.dxf.vtx2
            v3 = entity.dxf.vtx3
            # DXF SOLID/TRACE stores 4th vertex in Z-order; reorder to perimeter [v0, v1, v3, v2]
            verts = [
                (float(v0.x), float(v0.y)),
                (float(v1.x), float(v1.y)),
            ]
            if (float(v2.x), float(v2.y)) == (float(v3.x), float(v3.y)):
                verts.append((float(v2.x), float(v2.y)))
            else:
                verts.append((float(v3.x), float(v3.y)))
                verts.append((float(v2.x), float(v2.y)))
            all_pts.extend(verts)
            records.append(
                {
                    "kind": "polygon",
                    "verts": verts,
                    "fill": color_hex,
                    "class": cls_name,
                }
            )
            return

        if isinstance(entity, Hatch):
            try:
                paths = list(dxf_path.from_hatch(entity))
            except Exception:
                paths = []
            for p in paths:
                if len(p) == 0:
                    continue
                for v in p.control_vertices():
                    all_pts.append((float(v.x), float(v.y)))
                records.append(
                    {
                        "kind": "hatch_path",
                        "path": p,
                        "fill": color_hex,
                        "class": cls_name,
                    }
                )
            return

        if isinstance(entity, (LWPolyline, Polyline)) or entity.dxftype() in (
            "ARC",
            "ELLIPSE",
            "SPLINE",
        ):
            try:
                p = dxf_path.make_path(entity)
            except Exception:
                return
            if len(p) == 0:
                return
            for v in p.control_vertices():
                all_pts.append((float(v.x), float(v.y)))
            records.append(
                {
                    "kind": "path",
                    "path": p,
                    "stroke": color_hex,
                    "stroke_width": stroke_w,
                    "dasharray": dash,
                    "class": cls_name,
                }
            )
            return

        if isinstance(entity, (Text, AttDef, Attrib)):
            raw_txt = str(entity.dxf.get("text", ""))
            tag_name: str | None = None
            if isinstance(entity, (AttDef, Attrib)):
                tag_name = str(entity.dxf.get("tag", "")).strip()
                raw_txt = _dxf_attr_placeholder(tag_name, raw_txt, bind_dxf_attributes)

            align, p1, p2 = entity.get_placement()
            pt = p2 if p2 is not None else p1
            h_anchor, v_align = _dxf_text_alignment(align)

            _collect_text_record(
                content=raw_txt,
                x=float(pt.x),
                y=float(pt.y),
                height=float(entity.dxf.get("height", 3.0)),
                rot_deg=float(entity.dxf.get("rotation", 0.0)),
                anchor=h_anchor,
                v_align=v_align,
                color_hex=color_hex,
                cls_name=cls_name,
                tag_attr=tag_name,
            )
            return

        if isinstance(entity, MText):
            plain = entity.plain_text()
            lines = plain.splitlines() if isinstance(plain, str) else list(plain)
            if not lines:
                return
            ins = entity.dxf.insert
            char_h = float(entity.dxf.get("char_height", 3.0))
            rot_deg = float(entity.dxf.get("rotation", 0.0))
            if rot_deg == 0.0 and entity.dxf.hasattr("text_direction"):
                td = entity.dxf.text_direction
                rot_deg = math.degrees(math.atan2(float(td.y), float(td.x)))
            ap = int(entity.dxf.get("attachment_point", 1))
            col_idx = (ap - 1) % 3
            row_idx = (ap - 1) // 3
            h_anchor = ("start", "middle", "end")[col_idx]
            line_step = char_h * 1.4
            total_h = char_h + max(0, len(lines) - 1) * line_step
            if row_idx == 0:  # Top
                first_dy = -0.82 * char_h
            elif row_idx == 1:  # Middle
                first_dy = total_h * 0.5 - 0.82 * char_h
            else:  # Bottom
                first_dy = total_h - 0.82 * char_h
            rad = math.radians(rot_deg)
            for idx, ln in enumerate(lines):
                dy_dxf = first_dy - idx * line_step
                lx = float(ins.x) - math.sin(rad) * dy_dxf
                ly = float(ins.y) + math.cos(rad) * dy_dxf
                _collect_text_record(
                    content=ln,
                    x=lx,
                    y=ly,
                    height=char_h,
                    rot_deg=rot_deg,
                    anchor=h_anchor,
                    v_align="BASELINE",
                    color_hex=color_hex,
                    cls_name=cls_name,
                )

    def _emit_transformed_attdef(
        attdef: AttDef,
        mat: Matrix44,
        *,
        block_name: str,
        parent_layer: str,
        parent_color: int,
        parent_true_color: int | None,
    ) -> None:
        ent_layer = str(attdef.dxf.get("layer", "0"))
        eff_layer = parent_layer if ent_layer == "0" and parent_layer else ent_layer
        if not _dxf_layer_visible(doc, eff_layer):
            return
        color_hex = _dxf_entity_color_hex(attdef, doc, parent_color, parent_true_color)
        in_tb = _is_title_block_context(eff_layer, block_name)
        cls_name = "template-title-block" if in_tb else "template-border"

        tag_name = str(attdef.dxf.get("tag", "")).strip()
        raw_txt = _dxf_attr_placeholder(
            tag_name, str(attdef.dxf.get("text", "")), bind_dxf_attributes
        )

        align, p1, p2 = attdef.get_placement()
        pt_local = p2 if p2 is not None else p1
        pt_world = mat.transform(pt_local)
        rot_local = math.radians(float(attdef.dxf.get("rotation", 0.0)))
        dir_world = mat.transform_direction(Vec3(math.cos(rot_local), math.sin(rot_local), 0.0))
        rot_world = math.degrees(math.atan2(float(dir_world.y), float(dir_world.x)))
        scale_y = mat.transform_direction(Vec3(0.0, 1.0, 0.0)).magnitude
        h_world = float(attdef.dxf.get("height", 3.0)) * (scale_y if scale_y > 1e-6 else 1.0)
        h_anchor, v_align = _dxf_text_alignment(align)

        _collect_text_record(
            content=raw_txt,
            x=float(pt_world.x),
            y=float(pt_world.y),
            height=h_world,
            rot_deg=rot_world,
            anchor=h_anchor,
            v_align=v_align,
            color_hex=color_hex,
            cls_name=cls_name,
            tag_attr=tag_name,
        )

    for entity in space:
        _walk_entity(
            entity,
            block_name="",
            parent_layer="0",
            parent_color=7,
            parent_true_color=None,
            parent_lw=35,
            depth=0,
        )

    if not all_pts:
        raise ValueError("DXF template layout contains no visible entities.")

    min_x = min(p[0] for p in all_pts)
    max_x = max(p[0] for p in all_pts)
    min_y = min(p[1] for p in all_pts)
    max_y = max(p[1] for p in all_pts)
    width_mm = max(1.0, (max_x - min_x) * eff_scale)
    height_mm = max(1.0, (max_y - min_y) * eff_scale)

    resolved_mode = (
        target_mode
        if isinstance(target_mode, TemplateMode)
        else (
            TemplateMode.SHEET
            if width_mm >= 200.0 and height_mm >= 180.0
            else TemplateMode.TITLE_BLOCK
        )
    )

    svg_root = ET.Element(
        "svg",
        {
            "xmlns": "http://www.w3.org/2000/svg",
            "viewBox": f"0 0 {width_mm:.3f} {height_mm:.3f}",
            "width": f"{width_mm:.3f}mm",
            "height": f"{height_mm:.3f}mm",
        },
    )

    for rec in records:
        cls_attr = (
            "template-title-block"
            if resolved_mode is TemplateMode.TITLE_BLOCK
            else str(rec["class"])
        )
        kind = rec["kind"]
        if kind == "line":
            x1 = (rec["x1"] - min_x) * eff_scale
            y1 = (max_y - rec["y1"]) * eff_scale
            x2 = (rec["x2"] - min_x) * eff_scale
            y2 = (max_y - rec["y2"]) * eff_scale
            attrib = {
                "x1": f"{x1:.3f}",
                "y1": f"{y1:.3f}",
                "x2": f"{x2:.3f}",
                "y2": f"{y2:.3f}",
                "fill": "none",
                "stroke": str(rec["stroke"]),
                "stroke-width": f"{rec['stroke_width']:.3f}",
                "class": cls_attr,
            }
            if rec["dasharray"]:
                attrib["stroke-dasharray"] = str(rec["dasharray"])
            ET.SubElement(svg_root, "line", attrib)

        elif kind == "circle":
            cx = (rec["cx"] - min_x) * eff_scale
            cy = (max_y - rec["cy"]) * eff_scale
            r = rec["r"] * eff_scale
            attrib = {
                "cx": f"{cx:.3f}",
                "cy": f"{cy:.3f}",
                "r": f"{r:.3f}",
                "fill": "none",
                "stroke": str(rec["stroke"]),
                "stroke-width": f"{rec['stroke_width']:.3f}",
                "class": cls_attr,
            }
            if rec["dasharray"]:
                attrib["stroke-dasharray"] = str(rec["dasharray"])
            ET.SubElement(svg_root, "circle", attrib)

        elif kind == "polygon":
            pts_str = " ".join(
                f"{(vx - min_x) * eff_scale:.3f},{(max_y - vy) * eff_scale:.3f}"
                for vx, vy in rec["verts"]
            )
            ET.SubElement(
                svg_root,
                "polygon",
                {
                    "points": pts_str,
                    "fill": str(rec["fill"]),
                    "stroke": "none",
                    "class": cls_attr,
                },
            )

        elif kind == "hatch_path":
            d_str, _ = _dxf_path_to_svg_d(rec["path"], min_x, max_y, eff_scale)
            if d_str:
                ET.SubElement(
                    svg_root,
                    "path",
                    {
                        "d": d_str,
                        "fill": str(rec["fill"]),
                        "fill-rule": "evenodd",
                        "stroke": "none",
                        "class": cls_attr,
                    },
                )

        elif kind == "path":
            d_str, _ = _dxf_path_to_svg_d(rec["path"], min_x, max_y, eff_scale)
            if d_str:
                attrib = {
                    "d": d_str,
                    "fill": "none",
                    "stroke": str(rec["stroke"]),
                    "stroke-width": f"{rec['stroke_width']:.3f}",
                    "class": cls_attr,
                }
                if rec["dasharray"]:
                    attrib["stroke-dasharray"] = str(rec["dasharray"])
                ET.SubElement(svg_root, "path", attrib)

        elif kind == "text":
            sx = (rec["x"] - min_x) * eff_scale
            sy = (max_y - rec["y"]) * eff_scale
            fs_mm = max(1.0, float(rec["height"]) * eff_scale)
            attrib = {
                "x": f"{sx:.3f}",
                "y": f"{sy:.3f}",
                "font-size": f"{fs_mm:.3f}",
                "text-anchor": str(rec["anchor"]),
                "fill": str(rec["fill"]),
                "class": cls_attr,
            }
            rot = float(rec["rot"])
            if abs(rot) > 1e-3:
                attrib["transform"] = f"rotate({-rot:.3f}, {sx:.3f}, {sy:.3f})"
            if rec.get("tag_attr"):
                attrib["data-dxf-tag"] = str(rec["tag_attr"])
            txt_el = ET.SubElement(svg_root, "text", attrib)
            txt_el.text = str(rec["text"])

    return svg_root, width_mm, height_mm


# ---------------------------------------------------------------------------
# SheetTemplate Class
# ---------------------------------------------------------------------------


class SheetTemplate(SheetDirective):
    """Reusable corporate SVG or DXF drawing sheet / title block template.

    Supports both full-sheet templates (``TemplateMode.SHEET``, replacing the built-in
    ISO 5457 border and ISO 7200 title block) and standalone title-block templates
    (``TemplateMode.TITLE_BLOCK``, anchored inside the sheet's standard border).
    """

    def __init__(
        self,
        *,
        source_format: Literal["svg", "dxf"],
        mode: TemplateMode,
        width_mm: float,
        height_mm: float,
        viewbox: tuple[float, float, float, float],
        root: ET.Element,
        defs_children: list[ET.Element],
        id_prefix: str,
        scope_class: str,
        detected_placeholders: tuple[str, ...],
        inline_defaults: dict[str, str],
        detected_tb_bbox_mm: BBox2D | None,
        anchor: AnchorMode = "bottom_right",
        position: tuple[float, float] | None = None,
        offset: tuple[float, float] = (0.0, 0.0),
        scale: float = 1.0,
        fit_mode: FitMode = "fit",
        theme_adapt: bool = True,
        missing_placeholder: MissingBehavior = "empty",
        defaults: Mapping[str, str] | None = None,
        title_block_bbox_mm: BBox2D | None = None,
        margins: tuple[float, float, float, float] | None = None,
        show_revision_table: bool | None = None,
    ) -> None:
        if width_mm <= 0.0 or height_mm <= 0.0:
            raise ValueError(
                f"Template dimensions must be positive, got ({width_mm}, {height_mm})."
            )
        if scale <= 0.0:
            raise ValueError(f"Template scale must be positive, got {scale}.")
        if anchor not in ("bottom_right", "bottom_left", "top_right", "top_left"):
            raise ValueError(f"Invalid anchor {anchor!r}.")
        if fit_mode not in ("fit", "stretch", "exact"):
            raise ValueError(f"Invalid fit_mode {fit_mode!r}.")
        if missing_placeholder not in ("empty", "keep", "error"):
            raise ValueError(f"Invalid missing_placeholder {missing_placeholder!r}.")

        self.source_format: Literal["svg", "dxf"] = source_format
        self.mode: TemplateMode = mode
        self.width_mm: float = float(width_mm)
        self.height_mm: float = float(height_mm)
        self.viewbox: tuple[float, float, float, float] = viewbox
        self.anchor: AnchorMode = anchor
        self.position: tuple[float, float] | None = (
            (float(position[0]), float(position[1])) if position is not None else None
        )
        self.offset: tuple[float, float] = (float(offset[0]), float(offset[1]))
        self.scale: float = float(scale)
        self.fit_mode: FitMode = fit_mode
        self.theme_adapt: bool = bool(theme_adapt)
        self.missing_placeholder: MissingBehavior = missing_placeholder
        self.defaults: dict[str, str] = {str(k): str(v) for k, v in (defaults or {}).items()}
        self.title_block_bbox_mm: BBox2D | None = title_block_bbox_mm
        self.margins: tuple[float, float, float, float] | None = margins
        self.show_revision_table: bool | None = show_revision_table

        self._root: ET.Element = root
        self._defs_children: list[ET.Element] = defs_children
        self._id_prefix: str = id_prefix
        self._scope_class: str = scope_class
        self._detected_placeholders: tuple[str, ...] = detected_placeholders
        self._inline_defaults: dict[str, str] = inline_defaults
        self._detected_tb_bbox_mm: BBox2D | None = detected_tb_bbox_mm

    @classmethod
    def from_file(
        cls,
        path: str | os.PathLike[str],
        *,
        mode: TemplateMode | str = "auto",
        anchor: AnchorMode = "bottom_right",
        position: tuple[float, float] | None = None,
        offset: tuple[float, float] = (0.0, 0.0),
        scale: float = 1.0,
        fit_mode: FitMode = "fit",
        theme_adapt: bool = True,
        missing_placeholder: MissingBehavior = "empty",
        defaults: Mapping[str, str] | None = None,
        title_block_bbox_mm: BBox2D | None = None,
        margins: tuple[float, float, float, float] | None = None,
        show_revision_table: bool | None = None,
        layout: str = "auto",
        unit_scale: float | None = None,
        bind_dxf_attributes: bool = True,
    ) -> SheetTemplate:
        """Load an SVG or DXF template file based on its file extension."""
        p = Path(path)
        if not p.is_file():
            raise FileNotFoundError(f"Template file not found: {p}")
        suffix = p.suffix.lower()
        if suffix == ".svg":
            return cls.from_svg(
                p,
                mode=mode,
                anchor=anchor,
                position=position,
                offset=offset,
                scale=scale,
                fit_mode=fit_mode,
                theme_adapt=theme_adapt,
                missing_placeholder=missing_placeholder,
                defaults=defaults,
                title_block_bbox_mm=title_block_bbox_mm,
                margins=margins,
                show_revision_table=show_revision_table,
            )
        if suffix == ".dxf":
            return cls.from_dxf(
                p,
                mode=mode,
                layout=layout,
                unit_scale=unit_scale,
                bind_dxf_attributes=bind_dxf_attributes,
                anchor=anchor,
                position=position,
                offset=offset,
                scale=scale,
                fit_mode=fit_mode,
                theme_adapt=theme_adapt,
                missing_placeholder=missing_placeholder,
                defaults=defaults,
                title_block_bbox_mm=title_block_bbox_mm,
                margins=margins,
                show_revision_table=show_revision_table,
            )
        raise ValueError(f"Unsupported template extension {p.suffix!r}; expected '.svg' or '.dxf'.")

    @classmethod
    def from_svg(
        cls,
        source: str | os.PathLike[str],
        *,
        mode: TemplateMode | str = "auto",
        anchor: AnchorMode = "bottom_right",
        position: tuple[float, float] | None = None,
        offset: tuple[float, float] = (0.0, 0.0),
        scale: float = 1.0,
        fit_mode: FitMode = "fit",
        theme_adapt: bool = True,
        missing_placeholder: MissingBehavior = "empty",
        defaults: Mapping[str, str] | None = None,
        title_block_bbox_mm: BBox2D | None = None,
        margins: tuple[float, float, float, float] | None = None,
        show_revision_table: bool | None = None,
    ) -> SheetTemplate:
        """Create a template from an SVG file path or raw SVG XML string."""
        if isinstance(source, os.PathLike):
            p = Path(source)
            if not p.is_file():
                raise FileNotFoundError(f"SVG template file not found: {p}")
            svg_xml = p.read_text(encoding="utf-8")
        else:
            if "<svg" not in source.lower() and not os.path.isfile(source):
                raise FileNotFoundError(f"SVG template file not found: {source}")
            svg_xml = Path(source).read_text(encoding="utf-8") if os.path.isfile(source) else source

        src_root = ET.fromstring(svg_xml)
        return cls._build_from_svg_root(
            src_root,
            source_format="svg",
            hash_seed=svg_xml.encode("utf-8"),
            mode=mode,
            anchor=anchor,
            position=position,
            offset=offset,
            scale=scale,
            fit_mode=fit_mode,
            theme_adapt=theme_adapt,
            missing_placeholder=missing_placeholder,
            defaults=defaults,
            title_block_bbox_mm=title_block_bbox_mm,
            margins=margins,
            show_revision_table=show_revision_table,
        )

    @classmethod
    def from_dxf(
        cls,
        source: str | os.PathLike[str] | Drawing,
        *,
        mode: TemplateMode | str = "auto",
        layout: str = "auto",
        unit_scale: float | None = None,
        bind_dxf_attributes: bool = True,
        anchor: AnchorMode = "bottom_right",
        position: tuple[float, float] | None = None,
        offset: tuple[float, float] = (0.0, 0.0),
        scale: float = 1.0,
        fit_mode: FitMode = "fit",
        theme_adapt: bool = True,
        missing_placeholder: MissingBehavior = "empty",
        defaults: Mapping[str, str] | None = None,
        title_block_bbox_mm: BBox2D | None = None,
        margins: tuple[float, float, float, float] | None = None,
        show_revision_table: bool | None = None,
    ) -> SheetTemplate:
        """Create a template from a DXF file path or an in-memory ``ezdxf`` ``Drawing``."""
        if isinstance(source, Drawing):
            doc = source
        else:
            p = Path(source)
            if not p.is_file():
                raise FileNotFoundError(f"DXF template file not found: {p}")
            doc = dxf_readfile(str(p))

        if isinstance(mode, str) and mode.strip().lower() == "auto":
            target_mode: TemplateMode | Literal["auto"] = "auto"
        else:
            target_mode = TemplateMode.coerce(mode)

        svg_root, _, _ = _dxf_to_svg_element_tree(
            doc,
            layout=layout,
            unit_scale=unit_scale,
            bind_dxf_attributes=bind_dxf_attributes,
            target_mode=target_mode,
        )
        seed = ET.tostring(svg_root, encoding="utf-8")
        return cls._build_from_svg_root(
            svg_root,
            source_format="dxf",
            hash_seed=seed,
            mode=target_mode,
            anchor=anchor,
            position=position,
            offset=offset,
            scale=scale,
            fit_mode=fit_mode,
            theme_adapt=theme_adapt,
            missing_placeholder=missing_placeholder,
            defaults=defaults,
            title_block_bbox_mm=title_block_bbox_mm,
            margins=margins,
            show_revision_table=show_revision_table,
        )

    @classmethod
    def _build_from_svg_root(
        cls,
        src_root: ET.Element,
        *,
        source_format: Literal["svg", "dxf"],
        hash_seed: bytes,
        mode: TemplateMode | str,
        anchor: AnchorMode,
        position: tuple[float, float] | None,
        offset: tuple[float, float],
        scale: float,
        fit_mode: FitMode,
        theme_adapt: bool,
        missing_placeholder: MissingBehavior,
        defaults: Mapping[str, str] | None,
        title_block_bbox_mm: BBox2D | None,
        margins: tuple[float, float, float, float] | None,
        show_revision_table: bool | None,
    ) -> SheetTemplate:
        if _local_name(src_root.tag).lower() != "svg":
            raise ValueError(f"Expected root <svg> element, got <{_local_name(src_root.tag)}>.")

        vb = _parse_viewbox(src_root.attrib.get("viewBox"))
        w_mm = _parse_length_mm(src_root.attrib.get("width"))
        h_mm = _parse_length_mm(src_root.attrib.get("height"))

        if w_mm is not None and h_mm is not None:
            width_mm, height_mm = w_mm, h_mm
            if vb is None:
                vb = (0.0, 0.0, width_mm, height_mm)
        elif vb is not None:
            width_mm, height_mm = vb[2], vb[3]
        else:
            raise ValueError("SVG template must define positive width/height or viewBox.")

        if width_mm <= 0.0 or height_mm <= 0.0:
            raise ValueError(
                f"SVG template dimensions must be positive, got ({width_mm}, {height_mm})."
            )

        if isinstance(mode, str) and mode.strip().lower() == "auto":
            resolved_mode = (
                TemplateMode.SHEET
                if width_mm >= 200.0 and height_mm >= 180.0
                else TemplateMode.TITLE_BLOCK
            )
        else:
            resolved_mode = TemplateMode.coerce(mode)

        digest = hashlib.sha256(hash_seed).hexdigest()[:8]
        id_prefix = f"tpl_{digest}_"
        scope_class = f"tpl-scope-{digest}"

        clean_root, defs_children = _sanitize_svg_tree(
            src_root,
            scope_class=scope_class,
            id_prefix=id_prefix,
            theme_adapt=theme_adapt,
            mode=resolved_mode,
            vb_w=vb[2],
            vb_h=vb[3],
        )
        placeholders, inline_defaults = _scan_placeholders(clean_root)

        detected_tb_bb: BBox2D | None = None
        if resolved_mode is TemplateMode.SHEET:
            detected_tb_bb = _detect_sheet_tb_bbox_mm(
                clean_root, vb[0], vb[1], vb[2], vb[3], width_mm, height_mm
            )

        return cls(
            source_format=source_format,
            mode=resolved_mode,
            width_mm=width_mm,
            height_mm=height_mm,
            viewbox=vb,
            root=clean_root,
            defs_children=defs_children,
            id_prefix=id_prefix,
            scope_class=scope_class,
            detected_placeholders=placeholders,
            inline_defaults=inline_defaults,
            detected_tb_bbox_mm=detected_tb_bb,
            anchor=anchor,
            position=position,
            offset=offset,
            scale=scale,
            fit_mode=fit_mode,
            theme_adapt=theme_adapt,
            missing_placeholder=missing_placeholder,
            defaults=defaults,
            title_block_bbox_mm=title_block_bbox_mm,
            margins=margins,
            show_revision_table=show_revision_table,
        )

    def with_defaults(
        self,
        fields: Mapping[str, str] | None = None,
        **kwargs: str,
    ) -> SheetTemplate:
        """Return a copy of this template with additional/overridden default field values."""
        merged = dict(self.defaults)
        if fields:
            for k, v in fields.items():
                merged[str(k)] = str(v)
        for k, v in kwargs.items():
            merged[str(k)] = str(v)
        return SheetTemplate(
            source_format=self.source_format,
            mode=self.mode,
            width_mm=self.width_mm,
            height_mm=self.height_mm,
            viewbox=self.viewbox,
            root=copy.deepcopy(self._root),
            defs_children=[copy.deepcopy(d) for d in self._defs_children],
            id_prefix=self._id_prefix,
            scope_class=self._scope_class,
            detected_placeholders=self._detected_placeholders,
            inline_defaults=dict(self._inline_defaults),
            detected_tb_bbox_mm=self._detected_tb_bbox_mm,
            anchor=self.anchor,
            position=self.position,
            offset=self.offset,
            scale=self.scale,
            fit_mode=self.fit_mode,
            theme_adapt=self.theme_adapt,
            missing_placeholder=self.missing_placeholder,
            defaults=merged,
            title_block_bbox_mm=self.title_block_bbox_mm,
            margins=self.margins,
            show_revision_table=self.show_revision_table,
        )

    @property
    def placeholders(self) -> tuple[str, ...]:
        """Normalized placeholder names discovered in this template."""
        return self._detected_placeholders

    def _apply_to_sheet(self, sheet: DrawingSheet) -> None:
        sheet.set_template(self)

    def _build_field_lookup(
        self,
        info: TitleBlockInfo,
        *,
        sheet: DrawingSheet | None = None,
        extra_fields: Mapping[str, str] | None = None,
        include_inline_defaults: bool = True,
    ) -> dict[str, str]:
        """Resolve normalized placeholder keys according to template precedence."""
        resolved: dict[str, str] = {}

        # 6. Inline ${KEY:-default} / FreeCAD initial text
        if include_inline_defaults:
            for k, v in self._inline_defaults.items():
                resolved[k] = v

        # Compute sheet display values
        if info.total_sheets and "OF" not in info.sheet_no.upper():
            sheet_display = f"{info.sheet_no} OF {info.total_sheets}"
        else:
            sheet_display = info.sheet_no

        if "OF" in sheet_display.upper():
            parts = [p.strip() for p in re.split(r"\bOF\b", sheet_display, flags=re.IGNORECASE)]
            sheet_num_val = parts[0] if parts else sheet_display
            total_sheets_val = info.total_sheets or (parts[-1] if len(parts) > 1 else "1")
        else:
            sheet_num_val = sheet_display.strip()
            total_sheets_val = info.total_sheets or "1"

        proj_str = "THIRD ANGLE" if info.third_angle else "FIRST ANGLE"
        sheet_size_str = ""
        if sheet is not None:
            ss = sheet.sheet_size
            if abs(sheet.width_mm - ss.width) < 0.5 and abs(sheet.height_mm - ss.height) < 0.5:
                sheet_size_str = ss.name.split("_", 1)[0]
            else:
                sheet_size_str = f"{sheet.width_mm:g}x{sheet.height_mm:g}mm"

        # 5. Built-in defaults from TitleBlockInfo
        builtin_values: dict[str, str] = {
            "PROJECT": info.project,
            "TITLE": info.drawing_title,
            "DRAWING_TITLE": info.drawing_title,
            "SUBTITLE": info.subtitle or "",
            "DRAWING_NO": info.drawing_no,
            "DRAWING_NUMBER": info.drawing_no,
            "DWG_NO": info.drawing_no,
            "REV": info.rev,
            "REVISION": info.rev,
            "MATERIAL": info.material,
            "FINISH": info.finish,
            "SCALE": info.scale,
            "SHEET": sheet_display,
            "SHEET_NO": sheet_num_val,
            "SHEET_NUM": sheet_num_val,
            "SHEET_NUMBER": sheet_num_val,
            "TOTAL_SHEETS": total_sheets_val,
            "SHEET_COUNT": total_sheets_val,
            "NUM_SHEETS": total_sheets_val,
            "DATE": info.date,
            "DRAWN_BY": info.author,
            "AUTHOR": info.author,
            "STATUS": info.status,
            "UNITS": info.units,
            "PROJECTION": proj_str,
            "PROJECTION_METHOD": proj_str,
        }
        if sheet_size_str:
            builtin_values["SHEET_SIZE"] = sheet_size_str

        for k, v in builtin_values.items():
            resolved[k] = v

        def _set_aliased_field(raw_key: str, raw_val: str) -> None:
            norm_k = _normalize_key(raw_key)
            str_v = str(raw_val)
            resolved[norm_k] = str_v
            mapped_attr = _NORM_STANDARD_FIELD_MAP.get(norm_k)
            if mapped_attr is not None:
                for alias_k, alias_attr in _NORM_STANDARD_FIELD_MAP.items():
                    if alias_attr == mapped_attr:
                        resolved[alias_k] = str_v

        # 4. Template corporate defaults (override TitleBlockInfo built-in defaults)
        for k, v in self.defaults.items():
            _set_aliased_field(k, v)

        # 3. Explicit (non-default) TitleBlockInfo attributes
        explicit_attrs: list[tuple[str, str]] = [
            ("drawing_title", info.drawing_title),
            ("drawing_no", info.drawing_no),
        ]
        for attr_name, val in (
            ("project", info.project),
            ("subtitle", info.subtitle),
            ("rev", info.rev),
            ("material", info.material),
            ("finish", info.finish),
            ("scale", info.scale),
            ("date", info.date),
            ("author", info.author),
            ("status", info.status),
            ("units", info.units),
        ):
            if val is not None and val != _TB_FIELD_DEFAULTS.get(attr_name):
                explicit_attrs.append((attr_name, val))

        for attr_name, val in explicit_attrs:
            for alias_k, alias_attr in _NORM_STANDARD_FIELD_MAP.items():
                if alias_attr == attr_name:
                    resolved[alias_k] = val

        if info.sheet_no != _TB_FIELD_DEFAULTS.get("sheet_no") or info.total_sheets is not None:
            resolved["SHEET"] = sheet_display
            resolved["SHEET_NO"] = sheet_num_val
            resolved["SHEET_NUM"] = sheet_num_val
            resolved["SHEET_NUMBER"] = sheet_num_val
            resolved["TOTAL_SHEETS"] = total_sheets_val
            resolved["SHEET_COUNT"] = total_sheets_val
            resolved["NUM_SHEETS"] = total_sheets_val

        if info.third_angle:
            resolved["PROJECTION"] = "THIRD ANGLE"
            resolved["PROJECTION_METHOD"] = "THIRD ANGLE"

        # 2. TitleBlockInfo.fields (case/punctuation-insensitive)
        for k, v in info.fields.items():
            _set_aliased_field(k, v)

        # 1. Explicit per-render overrides
        if extra_fields:
            for k, v in extra_fields.items():
                _set_aliased_field(k, v)

        return resolved

    def resolve_fields(
        self,
        info: TitleBlockInfo,
        *,
        sheet: DrawingSheet | None = None,
        extra_fields: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        """Return resolved placeholder key -> value mapping for all placeholders in the template."""
        lookup = self._build_field_lookup(info, sheet=sheet, extra_fields=extra_fields)
        return {k: lookup[k] for k in self._detected_placeholders if k in lookup}

    def missing_fields(
        self,
        info: TitleBlockInfo,
        *,
        sheet: DrawingSheet | None = None,
        extra_fields: Mapping[str, str] | None = None,
    ) -> list[str]:
        """Return placeholder keys that have no bound value or inline default."""
        lookup = self._build_field_lookup(info, sheet=sheet, extra_fields=extra_fields)
        return [k for k in self._detected_placeholders if k not in lookup]

    def placement_transform(self, sheet: DrawingSheet) -> tuple[float, float, float, float]:
        """Return ``(tx, ty, sx, sy)`` mapping template ``viewBox`` units into sheet mm."""
        vb_x, vb_y, vb_w, vb_h = self.viewbox
        if self.mode is TemplateMode.SHEET:
            if self.fit_mode == "exact":
                sx = self.width_mm / vb_w
                sy = self.height_mm / vb_h
                tx = -vb_x * sx
                ty = -vb_y * sy
            elif self.fit_mode == "stretch":
                sx = sheet.width_mm / vb_w
                sy = sheet.height_mm / vb_h
                tx = -vb_x * sx
                ty = -vb_y * sy
            else:  # "fit"
                fit_s = min(sheet.width_mm / self.width_mm, sheet.height_mm / self.height_mm)
                rw = self.width_mm * fit_s
                rh = self.height_mm * fit_s
                sx = rw / vb_w
                sy = rh / vb_h
                tx = (sheet.width_mm - rw) * 0.5 - vb_x * sx
                ty = (sheet.height_mm - rh) * 0.5 - vb_y * sy
            return (tx, ty, sx, sy)

        # TITLE_BLOCK mode
        rw = self.width_mm * self.scale
        rh = self.height_mm * self.scale
        sx = rw / vb_w
        sy = rh / vb_h
        if self.position is not None:
            bx, by = self.position
        else:
            if "right" in self.anchor:
                bx = sheet.width_mm - sheet.right_margin - rw
            else:
                bx = sheet.left_margin
            if "bottom" in self.anchor:
                by = sheet.height_mm - sheet.bottom_margin - rh
            else:
                by = sheet.top_margin
        bx += self.offset[0]
        by += self.offset[1]
        return (bx - vb_x * sx, by - vb_y * sy, sx, sy)

    def title_block_bbox(self, sheet: DrawingSheet) -> BBox2D:
        """Return the rendered title block bounding box in sheet mm ``(min_x, min_y, max_x, max_y)``."""
        tx, ty, sx, sy = self.placement_transform(sheet)
        vb_x, vb_y, vb_w, vb_h = self.viewbox
        if self.mode is TemplateMode.TITLE_BLOCK:
            x0 = tx + vb_x * sx
            y0 = ty + vb_y * sy
            return (x0, y0, x0 + vb_w * sx, y0 + vb_h * sy)

        local_mm = self.title_block_bbox_mm or self._detected_tb_bbox_mm
        if local_mm is None:
            return (
                max(0.0, sheet.width_mm - sheet.right_margin - 180.0),
                max(0.0, sheet.height_mm - sheet.bottom_margin - 40.0),
                sheet.width_mm - sheet.right_margin,
                sheet.height_mm - sheet.bottom_margin,
            )
        # Convert template mm -> viewBox units -> sheet mm
        u_per_mm_x = vb_w / self.width_mm
        u_per_mm_y = vb_h / self.height_mm
        return (
            tx + (vb_x + local_mm[0] * u_per_mm_x) * sx,
            ty + (vb_y + local_mm[1] * u_per_mm_y) * sy,
            tx + (vb_x + local_mm[2] * u_per_mm_x) * sx,
            ty + (vb_y + local_mm[3] * u_per_mm_y) * sy,
        )

    def _substitute_placeholders_and_slots(
        self,
        root: ET.Element,
        info: TitleBlockInfo,
        lookup: Mapping[str, str],
    ) -> list[str]:
        """Substitute placeholders, FreeCAD editables, and projection symbol slots on cloned tree."""
        missing_keys: list[str] = []

        def _resolve_match(m: re.Match[str]) -> str:
            norm_k = _normalize_key(m.group(1))
            if norm_k in lookup:
                return lookup[norm_k]
            if m.group(2) is not None:
                return m.group(2)
            if norm_k not in missing_keys:
                missing_keys.append(norm_k)
            if self.missing_placeholder == "keep":
                return m.group(0)
            return ""

        def _apply_multiline_text(el: ET.Element, value: str, *, anchor_x: str) -> None:
            lines = value.splitlines()
            if len(lines) <= 1:
                el.text = value
                return
            el.text = lines[0]
            fs_raw = el.attrib.get("font-size") or _parse_inline_style(el.attrib.get("style")).get(
                "font-size"
            )
            fs = _parse_length_mm(fs_raw) or 3.0
            dy = fs * 1.25
            for extra_line in lines[1:]:
                ts = ET.SubElement(el, "tspan", {"x": anchor_x, "dy": f"{dy:.2f}"})
                ts.text = extra_line

        def _replace_projection_slot(parent: ET.Element, idx: int, slot_el: ET.Element) -> None:
            tag = _local_name(slot_el.tag).lower()
            bx = _parse_length_mm(slot_el.attrib.get("x")) or 0.0
            by = _parse_length_mm(slot_el.attrib.get("y")) or 0.0
            bw = _parse_length_mm(slot_el.attrib.get("width"))
            bh = _parse_length_mm(slot_el.attrib.get("height"))

            if tag == "text":
                fs = _parse_length_mm(slot_el.attrib.get("font-size")) or 3.5
                bw = bw or fs * 6.5
                bh = bh or fs * 3.6
                bx = bx - bw * 0.5
                by = by - bh * 0.65
            elif (bw is None or bh is None) and len(slot_el) > 0:
                first = slot_el[0]
                bx = _parse_length_mm(first.attrib.get("x")) or bx
                by = _parse_length_mm(first.attrib.get("y")) or by
                bw = _parse_length_mm(first.attrib.get("width")) or 24.0
                bh = _parse_length_mm(first.attrib.get("height")) or 14.0
            else:
                bw = bw or 24.0
                bh = bh or 14.0

            s = min((bw * 0.85) / 30.0, (bh * 0.85) / 18.0)
            cx = bx + bw * 0.5 + (-3.0 if info.third_angle else 3.0) * s
            cy = by + bh * 0.5
            inner_svg = projection_symbol_elements(
                info.third_angle,
                centerline_dasharray="8,1.5,1.5,1.5",
                centerline_width=0.25,
            )
            group_xml = (
                f'<g class="projection-symbol" transform="translate({cx:.2f}, {cy:.2f}) '
                f'scale({s:.4f})">{inner_svg}</g>'
            )
            parent[idx] = ET.fromstring(group_xml)

        def _walk_replace(parent: ET.Element) -> None:
            for idx, child in enumerate(list(parent)):
                tag = _local_name(child.tag).lower()
                td_role = child.attrib.get("data-techdraw", "").lower()
                fc_key = child.attrib.get("data-freecad-editable")
                full_text = "".join(child.itertext())

                if td_role == "projection_symbol" or (
                    tag == "text"
                    and (
                        full_text.strip().upper() == "${PROJECTION_SYMBOL}"
                        or (fc_key is not None and _normalize_key(fc_key) == "PROJECTION_SYMBOL")
                    )
                ):
                    _replace_projection_slot(parent, idx, child)
                    continue

                if tag == "text":
                    children_tspans = list(child)
                    x_attr = child.attrib.get("x", "0")
                    if fc_key and not _PLACEHOLDER_RE.search(full_text):
                        norm_fc = _normalize_key(fc_key)
                        if norm_fc in lookup:
                            val = lookup[norm_fc]
                        else:
                            if norm_fc not in missing_keys:
                                missing_keys.append(norm_fc)
                            val = full_text if self.missing_placeholder == "keep" else ""
                        if children_tspans:
                            first_ts = children_tspans[0]
                            for extra_ts in children_tspans[1:]:
                                child.remove(extra_ts)
                            _apply_multiline_text(
                                first_ts, val, anchor_x=first_ts.attrib.get("x", x_attr)
                            )
                            child.text = None
                        else:
                            _apply_multiline_text(child, val, anchor_x=x_attr)
                        continue

                    if children_tspans:
                        # Check if a ${...} token was split across multiple <tspan> elements
                        split_match = _PLACEHOLDER_RE.search(full_text) and not any(
                            _PLACEHOLDER_RE.search(ts.text or "") for ts in children_tspans
                        )
                        if split_match:
                            new_full = _PLACEHOLDER_RE.sub(_resolve_match, full_text)
                            first_ts = children_tspans[0]
                            for extra_ts in children_tspans[1:]:
                                extra_ts.text = ""
                                extra_ts.tail = ""
                            child.text = None
                            _apply_multiline_text(
                                first_ts, new_full, anchor_x=first_ts.attrib.get("x", x_attr)
                            )
                        else:
                            if child.text and _PLACEHOLDER_RE.search(child.text):
                                child.text = _PLACEHOLDER_RE.sub(_resolve_match, child.text)
                            for ts in children_tspans:
                                if ts.text and _PLACEHOLDER_RE.search(ts.text):
                                    new_ts = _PLACEHOLDER_RE.sub(_resolve_match, ts.text)
                                    _apply_multiline_text(
                                        ts, new_ts, anchor_x=ts.attrib.get("x", x_attr)
                                    )
                    else:
                        if child.text and _PLACEHOLDER_RE.search(child.text):
                            new_val = _PLACEHOLDER_RE.sub(_resolve_match, child.text)
                            _apply_multiline_text(child, new_val, anchor_x=x_attr)
                    continue

                _walk_replace(child)

        _walk_replace(root)
        return missing_keys

    def render_parts(
        self,
        sheet: DrawingSheet,
        *,
        extra_fields: Mapping[str, str] | None = None,
    ) -> tuple[str, str]:
        """Render scoped ``(defs_svg, body_svg)`` fragments ready to embed in ``sheet.to_svg()``."""
        cloned_root = copy.deepcopy(self._root)
        include_inline = self.missing_placeholder != "error"
        lookup = self._build_field_lookup(
            sheet.title_info,
            sheet=sheet,
            extra_fields=extra_fields,
            include_inline_defaults=include_inline,
        )
        missing_keys = self._substitute_placeholders_and_slots(
            cloned_root, sheet.title_info, lookup
        )
        if self.missing_placeholder == "error" and missing_keys:
            raise KeyError(f"Unbound template placeholders: {', '.join(sorted(set(missing_keys)))}")

        tx, ty, sx, sy = self.placement_transform(sheet)
        role_class = "template-sheet" if self.mode is TemplateMode.SHEET else "template-title-block"
        cloned_root.set("class", f"{role_class} {self._scope_class}".strip())
        if abs(sx - sy) < 1e-6:
            scale_expr = f"scale({sx:.6f})" if abs(sx - 1.0) > 1e-6 else ""
        else:
            scale_expr = f"scale({sx:.6f}, {sy:.6f})"
        tf_parts = [f"translate({tx:.4f}, {ty:.4f})"]
        if scale_expr:
            tf_parts.append(scale_expr)
        cloned_root.set("transform", " ".join(tf_parts))

        defs_svg = "\n    ".join(ET.tostring(d, encoding="unicode") for d in self._defs_children)
        body_svg = ET.tostring(cloned_root, encoding="unicode")
        return defs_svg, body_svg

    def render_svg(
        self,
        sheet: DrawingSheet,
        *,
        extra_fields: Mapping[str, str] | None = None,
    ) -> str:
        """Render a self-contained SVG group containing any scoped defs and the template body."""
        defs_svg, body_svg = self.render_parts(sheet, extra_fields=extra_fields)
        if defs_svg:
            return f"<defs>\n    {defs_svg}\n  </defs>\n  {body_svg}"
        return body_svg
