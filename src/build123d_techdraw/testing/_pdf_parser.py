"""Pure-Python PDF 1.4 object, stream, MediaBox, outline, and image XObject parser."""

from __future__ import annotations

import io
import re
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, TypeAlias

from PIL import Image

from build123d_techdraw.renderers.theme import Theme

if TYPE_CHECKING:
    from build123d_techdraw.core.booklet import DrawingBooklet
    from build123d_techdraw.core.sheet import DrawingSheet

PdfInput: TypeAlias = "DrawingSheet | DrawingBooklet | Path | str | bytes"

_PT_TO_MM: float = 25.4 / 72.0

_OBJ_START_RE = re.compile(rb"(\d+)\s+\d+\s+obj\b")
_REF_RE = re.compile(rb"(\d+)\s+\d+\s+R\b")
_ROOT_REF_RE = re.compile(rb"/Root\s+(\d+)\s+\d+\s+R\b")
_LENGTH_DIRECT_RE = re.compile(rb"/Length\s+(\d+)\b(?!\s+\d+\s+R)")
_ENDSTREAM_OBJ_RE = re.compile(rb"(?:\r\n|\n|\r)?endstream\s*endobj\b")
_MEDIABOX_RE = re.compile(
    rb"/MediaBox\s*\[\s*([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s+([-+]?\d*\.?\d+)\s*\]"
)


@dataclass(frozen=True)
class PdfPageInfo:
    """Normalized structural metadata and vector operator stream for a single PDF page."""

    page_index: int
    width_pt: float
    height_pt: float
    width_mm: float
    height_mm: float
    content_stream: str
    fonts: tuple[str, ...]
    image_count: int


@dataclass(frozen=True)
class PdfDocumentInfo:
    """Extracted structural representation of a PDF document."""

    page_count: int
    pages: tuple[PdfPageInfo, ...]
    outlines: tuple[str, ...]
    embedded_images: tuple[Image.Image, ...]


def _load_pdf_bytes(source: PdfInput, *, theme: Theme | str = Theme.DARK_BLUEPRINT) -> bytes:
    """Normalize a ``DrawingSheet``, ``DrawingBooklet``, file path, or raw bytes to PDF bytes."""
    from build123d_techdraw.core.booklet import DrawingBooklet
    from build123d_techdraw.core.sheet import DrawingSheet

    if isinstance(source, bytes):
        return source
    if isinstance(source, DrawingSheet):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "sheet.pdf"
            source.export_pdf(str(out_path), theme=theme)
            return out_path.read_bytes()
    if isinstance(source, DrawingBooklet):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_path = Path(tmpdir) / "booklet.pdf"
            source.export_pdf(str(out_path), theme=theme)
            return out_path.read_bytes()
    if isinstance(source, (Path, str)):
        return Path(source).read_bytes()
    raise TypeError(
        f"Expected DrawingSheet, DrawingBooklet, Path, str, or bytes; got {type(source).__name__}"
    )


def _skip_literal_string(data: bytes, start: int) -> int:
    """Return index immediately after a PDF literal string ``(...)`` starting at ``start``."""
    depth = 0
    i = start
    n = len(data)
    while i < n:
        ch = data[i]
        if ch == 0x5C:  # backslash escape
            i += 2
            continue
        if ch == 0x28:  # '('
            depth += 1
        elif ch == 0x29:  # ')'
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return n


def _scan_dict_end(data: bytes, start: int) -> int:
    """Return index immediately after balanced ``<< ... >>`` starting at ``start``."""
    depth = 0
    i = start
    n = len(data)
    while i < n:
        ch = data[i]
        if ch == 0x28:  # '('
            i = _skip_literal_string(data, i)
            continue
        if data[i : i + 2] == b"<<":
            depth += 1
            i += 2
            continue
        if data[i : i + 2] == b">>":
            depth -= 1
            i += 2
            if depth <= 0:
                return i
            continue
        i += 1
    return n


def _find_endobj(data: bytes, start: int) -> int:
    """Find the index of ``endobj`` outside literal strings starting from ``start``."""
    i = start
    n = len(data)
    while i < n:
        if data[i] == 0x28:
            i = _skip_literal_string(data, i)
            continue
        if data[i : i + 6] == b"endobj":
            prev_ok = i == 0 or data[i - 1] in b" \t\r\n>"
            next_ok = i + 6 >= n or data[i + 6] in b" \t\r\n"
            if prev_ok and next_ok:
                return i
        i += 1
    return n


def _parse_pdf_objects(
    pdf_bytes: bytes,
) -> tuple[dict[int, tuple[bytes, bytes | None]], int | None]:
    """Parse indirect PDF objects sequentially without scanning inside binary stream payloads."""
    objects: dict[int, tuple[bytes, bytes | None]] = {}
    pos = 0
    n = len(pdf_bytes)

    while pos < n:
        match = _OBJ_START_RE.search(pdf_bytes, pos)
        if not match:
            break
        obj_id = int(match.group(1))
        cur = match.end()
        while cur < n and pdf_bytes[cur] in b" \t\r\n":
            cur += 1

        if pdf_bytes[cur : cur + 2] == b"<<":
            dict_end = _scan_dict_end(pdf_bytes, cur)
            dict_bytes = pdf_bytes[cur:dict_end]
            after = dict_end
            while after < n and pdf_bytes[after] in b" \t\r\n":
                after += 1

            if pdf_bytes[after : after + 6] == b"stream":
                s_start = after + 6
                if pdf_bytes[s_start : s_start + 2] == b"\r\n":
                    s_start += 2
                elif s_start < n and pdf_bytes[s_start] in (0x0A, 0x0D):
                    s_start += 1

                len_m = _LENGTH_DIRECT_RE.search(dict_bytes)
                if len_m is not None:
                    stream_len = int(len_m.group(1))
                    raw_stream = pdf_bytes[s_start : s_start + stream_len]
                    endobj_idx = _find_endobj(pdf_bytes, s_start + stream_len)
                    pos = endobj_idx + 6
                else:
                    end_m = _ENDSTREAM_OBJ_RE.search(pdf_bytes, s_start)
                    if end_m is not None:
                        raw_stream = pdf_bytes[s_start : end_m.start()]
                        pos = end_m.end()
                    else:
                        endobj_idx = _find_endobj(pdf_bytes, s_start)
                        raw_stream = pdf_bytes[s_start:endobj_idx]
                        pos = endobj_idx + 6

                objects[obj_id] = (dict_bytes, raw_stream)
                continue

        endobj_idx = _find_endobj(pdf_bytes, cur)
        objects[obj_id] = (pdf_bytes[cur:endobj_idx].strip(), None)
        pos = endobj_idx + 6

    root_matches = list(_ROOT_REF_RE.finditer(pdf_bytes))
    root_id = int(root_matches[-1].group(1)) if root_matches else None
    if root_id is None:
        for oid, (body, _) in objects.items():
            if re.search(rb"/Type\s*/Catalog\b", body):
                root_id = oid
                break

    return objects, root_id


def _inflate_stream(dict_bytes: bytes, raw_stream: bytes) -> bytes:
    if b"/FlateDecode" in dict_bytes:
        try:
            return zlib.decompress(raw_stream)
        except zlib.error:
            return raw_stream
    return raw_stream


def extract_pdf_streams(
    pdf: PdfInput,
    *,
    theme: Theme | str = Theme.DARK_BLUEPRINT,
) -> list[bytes]:
    """Extract and inflate all content/object streams from a PDF input."""
    pdf_bytes = _load_pdf_bytes(pdf, theme=theme)
    objects, _ = _parse_pdf_objects(pdf_bytes)
    streams: list[bytes] = []
    for oid in sorted(objects):
        dict_bytes, raw_stream = objects[oid]
        if raw_stream is not None:
            streams.append(_inflate_stream(dict_bytes, raw_stream))
    return streams


def _extract_subdict_bytes(body: bytes, key: bytes) -> bytes | None:
    """Return raw ``<<...>>`` bytes for a subdictionary ``/Key <<...>>`` if present."""
    m = re.search(rb"/" + re.escape(key) + rb"\s*<<", body)
    if not m:
        return None
    dict_start = m.end() - 2
    dict_end = _scan_dict_end(body, dict_start)
    return body[dict_start:dict_end]


def _resolve_dict_or_ref(
    objects: dict[int, tuple[bytes, bytes | None]],
    body: bytes,
    key: bytes,
) -> bytes | None:
    inline = _extract_subdict_bytes(body, key)
    if inline is not None:
        return inline
    ref_m = re.search(rb"/" + re.escape(key) + rb"\s+(\d+)\s+\d+\s+R\b", body)
    if ref_m:
        target = objects.get(int(ref_m.group(1)))
        if target is not None:
            return target[0]
    return None


def _decode_pdf_text_token(body: bytes) -> str | None:
    """Decode a PDF ``/Title`` value from literal ``(...)`` or UTF-16BE hex ``<...>``."""
    m = re.search(rb"/Title\s*([(<])", body)
    if not m:
        return None
    start = m.start(1)
    if body[start] == 0x28:  # '('
        end = _skip_literal_string(body, start)
        inner = body[start + 1 : end - 1]
        out = bytearray()
        i = 0
        while i < len(inner):
            b = inner[i]
            if b == 0x5C and i + 1 < len(inner):
                nxt = inner[i + 1]
                if nxt == ord("n"):
                    out.append(0x0A)
                    i += 2
                elif nxt == ord("r"):
                    out.append(0x0D)
                    i += 2
                elif nxt == ord("t"):
                    out.append(0x09)
                    i += 2
                elif nxt in (0x28, 0x29, 0x5C):
                    out.append(nxt)
                    i += 2
                elif 0x30 <= nxt <= 0x37:
                    oct_digits = inner[i + 1 : i + 4]
                    oct_m = re.match(rb"[0-7]{1,3}", oct_digits)
                    if oct_m:
                        out.append(int(oct_m.group(0), 8) & 0xFF)
                        i += 1 + len(oct_m.group(0))
                    else:
                        out.append(nxt)
                        i += 2
                else:
                    out.append(nxt)
                    i += 2
            else:
                out.append(b)
                i += 1
        return bytes(out).decode("latin1")

    end_hex = body.find(b">", start + 1)
    if end_hex < 0:
        return None
    hex_str = re.sub(rb"\s+", b"", body[start + 1 : end_hex]).decode("ascii", errors="ignore")
    if len(hex_str) % 2 == 1:
        hex_str += "0"
    raw = bytes.fromhex(hex_str)
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    return raw.decode("latin1", errors="replace")


def _extract_outlines(
    objects: dict[int, tuple[bytes, bytes | None]],
    root_body: bytes,
) -> tuple[str, ...]:
    outlines_m = re.search(rb"/Outlines\s+(\d+)\s+\d+\s+R\b", root_body)
    if not outlines_m:
        return ()
    outlines_id = int(outlines_m.group(1))
    outlines_obj = objects.get(outlines_id)
    if outlines_obj is None:
        return ()

    titles: list[str] = []
    visited: set[int] = set()

    def _walk(node_id: int) -> None:
        cur: int | None = node_id
        while cur is not None and cur not in visited:
            visited.add(cur)
            entry = objects.get(cur)
            if entry is None:
                break
            body, _ = entry
            title = _decode_pdf_text_token(body)
            if title is not None:
                titles.append(title)
            first_m = re.search(rb"/First\s+(\d+)\s+\d+\s+R\b", body)
            if first_m:
                _walk(int(first_m.group(1)))
            next_m = re.search(rb"/Next\s+(\d+)\s+\d+\s+R\b", body)
            cur = int(next_m.group(1)) if next_m else None

    top_first = re.search(rb"/First\s+(\d+)\s+\d+\s+R\b", outlines_obj[0])
    if top_first:
        _walk(int(top_first.group(1)))
    return tuple(titles)


def _extract_embedded_images(
    objects: dict[int, tuple[bytes, bytes | None]],
) -> tuple[Image.Image, ...]:
    smask_ids: set[int] = set()
    for dict_bytes, _ in objects.values():
        for sm_m in re.finditer(rb"/SMask\s+(\d+)\s+\d+\s+R\b", dict_bytes):
            smask_ids.add(int(sm_m.group(1)))

    images: list[Image.Image] = []
    for oid in sorted(objects):
        if oid in smask_ids:
            continue
        dict_bytes, raw_stream = objects[oid]
        if raw_stream is None or not re.search(rb"/Subtype\s*/Image\b", dict_bytes):
            continue
        w_m = re.search(rb"/Width\s+(\d+)\b", dict_bytes)
        h_m = re.search(rb"/Height\s+(\d+)\b", dict_bytes)
        if not w_m or not h_m:
            continue
        px_w, px_h = int(w_m.group(1)), int(h_m.group(1))
        if b"/DCTDecode" in dict_bytes or b"/JPXDecode" in dict_bytes:
            try:
                with Image.open(io.BytesIO(raw_stream)) as encoded_img:
                    base_img = encoded_img.convert("RGBA")
            except Exception:
                continue
        else:
            raw_pixels = _inflate_stream(dict_bytes, raw_stream)
            is_gray = bool(re.search(rb"/ColorSpace\s*/DeviceGray\b", dict_bytes))
            mode = "L" if is_gray else "RGB"
            expected_len = px_w * px_h * (1 if is_gray else 3)
            if len(raw_pixels) < expected_len:
                continue
            base_img = Image.frombytes(mode, (px_w, px_h), raw_pixels[:expected_len])

        smask_m = re.search(rb"/SMask\s+(\d+)\s+\d+\s+R\b", dict_bytes)
        if smask_m:
            sm_entry = objects.get(int(smask_m.group(1)))
            if sm_entry is not None and sm_entry[1] is not None:
                alpha_raw = _inflate_stream(sm_entry[0], sm_entry[1])
                if len(alpha_raw) >= px_w * px_h:
                    alpha_img = Image.frombytes("L", (px_w, px_h), alpha_raw[: px_w * px_h])
                    rgba = base_img.convert("RGBA")
                    rgba.putalpha(alpha_img)
                    images.append(rgba)
                    continue
        images.append(base_img.convert("RGBA"))
    return tuple(images)


def inspect_pdf(
    pdf: PdfInput,
    *,
    theme: Theme | str = Theme.DARK_BLUEPRINT,
) -> PdfDocumentInfo:
    """Parse structural pages, MediaBoxes, vector streams, outlines, and images from a PDF."""
    pdf_bytes = _load_pdf_bytes(pdf, theme=theme)
    objects, root_id = _parse_pdf_objects(pdf_bytes)
    if root_id is None or root_id not in objects:
        raise ValueError("Could not locate PDF /Catalog root object.")

    root_body = objects[root_id][0]
    pages_m = re.search(rb"/Pages\s+(\d+)\s+\d+\s+R\b", root_body)
    if not pages_m:
        raise ValueError("Could not locate PDF /Pages tree in catalog.")

    default_box = (0.0, 0.0, 841.89, 595.28)
    page_records: list[PdfPageInfo] = []
    visited_nodes: set[int] = set()

    def _walk_pages(node_id: int, inherited_box: tuple[float, float, float, float]) -> None:
        if node_id in visited_nodes:
            return
        visited_nodes.add(node_id)
        entry = objects.get(node_id)
        if entry is None:
            return
        body, _ = entry

        mb_m = _MEDIABOX_RE.search(body)
        active_box = (
            (
                float(mb_m.group(1)),
                float(mb_m.group(2)),
                float(mb_m.group(3)),
                float(mb_m.group(4)),
            )
            if mb_m
            else inherited_box
        )

        kids_m = re.search(rb"/Kids\s*\[([^\]]*)\]", body)
        if kids_m is not None:
            for ref_m in _REF_RE.finditer(kids_m.group(1)):
                _walk_pages(int(ref_m.group(1)), active_box)
            return

        content_refs: list[int] = []
        arr_m = re.search(rb"/Contents\s*\[([^\]]*)\]", body)
        if arr_m is not None:
            content_refs = [int(r.group(1)) for r in _REF_RE.finditer(arr_m.group(1))]
        else:
            single_m = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R\b", body)
            if single_m is not None:
                content_refs = [int(single_m.group(1))]

        stream_parts: list[str] = []
        for cid in content_refs:
            c_entry = objects.get(cid)
            if c_entry is not None and c_entry[1] is not None:
                inflated = _inflate_stream(c_entry[0], c_entry[1])
                stream_parts.append(inflated.decode("latin1").replace("\r\n", "\n"))

        res_dict = _resolve_dict_or_ref(objects, body, b"Resources")
        fonts: list[str] = []
        image_count = 0
        if res_dict is not None:
            font_dict = _resolve_dict_or_ref(objects, res_dict, b"Font")
            if font_dict is not None:
                fonts = sorted(
                    m.group(1).decode("latin1")
                    for m in re.finditer(rb"/([A-Za-z0-9_+.-]+)\s+\d+\s+\d+\s+R\b", font_dict)
                )
            xobj_dict = _resolve_dict_or_ref(objects, res_dict, b"XObject")
            if xobj_dict is not None:
                image_count = len(list(_REF_RE.finditer(xobj_dict)))

        w_pt = abs(active_box[2] - active_box[0])
        h_pt = abs(active_box[3] - active_box[1])
        page_records.append(
            PdfPageInfo(
                page_index=len(page_records),
                width_pt=w_pt,
                height_pt=h_pt,
                width_mm=w_pt * _PT_TO_MM,
                height_mm=h_pt * _PT_TO_MM,
                content_stream="\n".join(stream_parts),
                fonts=tuple(fonts),
                image_count=image_count,
            )
        )

    _walk_pages(int(pages_m.group(1)), default_box)
    outlines = _extract_outlines(objects, root_body)
    embedded_images = _extract_embedded_images(objects)

    return PdfDocumentInfo(
        page_count=len(page_records),
        pages=tuple(page_records),
        outlines=outlines,
        embedded_images=embedded_images,
    )
