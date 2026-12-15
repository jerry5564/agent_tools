"""Pure-Python PDF content stream interpreter, image extractor, and layout-to-Markdown engine."""

from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass
from typing import Any

from ..common import format_markdown_table, is_cjk_char, smart_join_text
from ..images import ImageCollector, cmyk_to_rgb, encode_png
from .cmap import FontDecoder
from .lexer import PdfDocument, PdfName, PdfParser, PdfStream

Matrix = tuple[float, float, float, float, float, float]
_IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mat_mul(m1: Matrix, m2: Matrix) -> Matrix:
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        e1 * a2 + f1 * c2 + e2,
        e1 * b2 + f1 * d2 + f2,
    )


def _is_diagonal_matrix(m: Matrix) -> bool:
    """Return True when the text baseline vector (a, b) is rotated diagonally (10..80 deg mod 90).

    Horizontal text (0/180 deg) and vertical/90-deg rotated pages (90/270 deg) return False,
    while diagonal legal watermarks (typically 30..60 deg) return True.
    """
    a, b = m[0], m[1]
    if abs(a) < 1e-9 and abs(b) < 1e-9:
        return False
    deg = abs(math.degrees(math.atan2(b, a))) % 90.0
    return 10.0 <= deg <= 80.0


def _is_watermark_marked_content(
    tag: Any,
    props: Any,
    doc: PdfDocument,
    res: dict[str, Any],
) -> bool:
    """Return True if a BMC/BDC marked-content block declares a Watermark or Background artifact."""
    tag_name = tag.value if isinstance(tag, PdfName) else str(tag or "")
    if "watermark" in tag_name.lower():
        return True
    if tag_name == "Artifact" and props is not None:
        resolved_props = props
        if isinstance(props, PdfName):
            prop_dict = doc.resolve(res.get("Properties"))
            if isinstance(prop_dict, dict):
                resolved_props = doc.resolve(prop_dict.get(props.value))
        else:
            resolved_props = doc.resolve(props)
        if isinstance(resolved_props, dict):
            for key in ("Subtype", "Type"):
                val = doc.resolve(resolved_props.get(key))
                val_s = val.value if isinstance(val, PdfName) else str(val or "")
                if val_s.lower() in ("watermark", "background"):
                    return True
    return False


def _estimate_text_width(text: str, eff_size: float, horiz_scale: float = 1.0) -> float:
    w = 0.0
    for ch in text:
        if is_cjk_char(ch):
            w += 1.00
        elif ch in "ilIjtf.,;:'!| ":
            w += 0.28
        elif ch in "mwMW@#%&":
            w += 0.80
        elif ch.isupper():
            w += 0.66
        else:
            w += 0.50
    return w * eff_size * horiz_scale


@dataclass
class TextSpan:
    x: float
    y: float
    end_x: float
    font_size: float
    is_bold: bool
    is_italic: bool
    text: str


@dataclass
class ImageAnchor:
    y: float
    x: float
    markdown: str


@dataclass
class TableAnchor:
    y: float
    x: float
    markdown: str


def _apply_ctm(x: float, y: float, ctm: Matrix) -> tuple[float, float]:
    return (ctm[0] * x + ctm[2] * y + ctm[4], ctm[1] * x + ctm[3] * y + ctm[5])


@dataclass
class VisualLine:
    y: float
    x: float
    font_size: float
    is_bold: bool
    is_italic: bool
    spans: list[TextSpan]
    text: str
    col_id: int = 0


def _parse_content_tokens(stream_bytes: bytes) -> list[Any]:
    parser = PdfParser(stream_bytes, 0)
    tokens: list[Any] = []
    n = parser.n
    while parser.pos < n:
        parser.skip_ws_and_comments()
        if parser.pos >= n:
            break
        if (
            stream_bytes[parser.pos : parser.pos + 2] == b"BI"
            and (parser.pos + 2 >= n or stream_bytes[parser.pos + 2] in b" \t\r\n/")
        ):
            ei_pos = stream_bytes.find(b"EI", parser.pos + 2)
            if ei_pos != -1:
                parser.pos = ei_pos + 2
                continue
        tok = parser.read_object()
        if tok is not None:
            tokens.append(tok)
    return tokens


def _build_font_map(doc: PdfDocument, resources: dict[str, Any]) -> dict[str, FontDecoder]:
    fonts: dict[str, FontDecoder] = {}
    font_dict = doc.resolve(resources.get("Font"))
    if isinstance(font_dict, dict):
        for k, v in font_dict.items():
            resolved = doc.resolve(v)
            if isinstance(resolved, dict):
                fonts[k] = FontDecoder.from_font_dict(doc, resolved)
    return fonts


def _extract_pdf_image_bytes(doc: PdfDocument, xobj: PdfStream) -> tuple[bytes, str, str] | None:
    """Extract a PDF Image XObject as valid JPEG, JP2, or PNG bytes using stdlib only."""
    d = xobj.dictionary
    width = doc.resolve(d.get("Width"))
    height = doc.resolve(d.get("Height"))
    if not isinstance(width, int) or not isinstance(height, int) or width <= 0 or height <= 0:
        return None
    # Skip tiny 1x1 spacer/mask artifacts
    if width <= 2 and height <= 2:
        return None

    flt = doc.resolve(d.get("Filter"))
    if isinstance(flt, PdfName):
        filters = [flt.value]
    elif isinstance(flt, list):
        filters = [f.value if isinstance(f, PdfName) else str(f) for f in flt]
    else:
        filters = []

    if filters and filters[-1] in ("DCTDecode", "DCT"):
        return xobj.raw_data, ".jpg", "image/jpeg"
    if filters and filters[-1] == "JPXDecode":
        return xobj.raw_data, ".jp2", "image/jp2"
    if any(f in ("CCITTFaxDecode", "JBIG2Decode") for f in filters):
        return None

    bpc = int(doc.resolve(d.get("BitsPerComponent")) or 8)
    if bpc != 8:
        return None

    raw = xobj.get_data(doc)
    if not raw:
        return None

    cs = doc.resolve(d.get("ColorSpace"))
    cs_name = ""
    if isinstance(cs, PdfName):
        cs_name = cs.value
    elif isinstance(cs, list) and cs:
        first = doc.resolve(cs[0])
        cs_name = first.value if isinstance(first, PdfName) else str(first)

    # Resolve ICCBased component count
    if cs_name == "ICCBased" and isinstance(cs, list) and len(cs) >= 2:
        icc_stm = doc.resolve(cs[1])
        if isinstance(icc_stm, PdfStream):
            n_comp = int(doc.resolve(icc_stm.dictionary.get("N")) or 3)
            cs_name = {1: "DeviceGray", 3: "DeviceRGB", 4: "DeviceCMYK"}.get(n_comp, "DeviceRGB")

    # Resolve Indexed palette to RGB
    if cs_name == "Indexed" and isinstance(cs, list) and len(cs) >= 4:
        lookup = doc.resolve(cs[3])
        pal = lookup.get_data(doc) if isinstance(lookup, PdfStream) else (lookup if isinstance(lookup, bytes) else b"")
        if pal:
            rgb = bytearray(width * height * 3)
            limit = min(len(raw), width * height)
            for i in range(limit):
                idx = raw[i] * 3
                if idx + 3 <= len(pal):
                    rgb[i * 3 : i * 3 + 3] = pal[idx : idx + 3]
            raw = bytes(rgb)
            cs_name = "DeviceRGB"

    if cs_name == "DeviceCMYK":
        raw = cmyk_to_rgb(raw)
        cs_name = "DeviceRGB"

    color_type = 0 if cs_name == "DeviceGray" else 2

    # Merge optional /SMask (alpha channel) if same dimensions
    smask = doc.resolve(d.get("SMask"))
    if isinstance(smask, PdfStream):
        sw = doc.resolve(smask.dictionary.get("Width"))
        sh = doc.resolve(smask.dictionary.get("Height"))
        if sw == width and sh == height:
            alpha = smask.get_data(doc)
            if len(alpha) >= width * height:
                if color_type == 2 and len(raw) >= width * height * 3:
                    rgba = bytearray(width * height * 4)
                    for i in range(width * height):
                        rgba[i * 4 : i * 4 + 3] = raw[i * 3 : i * 3 + 3]
                        rgba[i * 4 + 3] = alpha[i]
                    raw = bytes(rgba)
                    color_type = 6
                elif color_type == 0 and len(raw) >= width * height:
                    ga = bytearray(width * height * 2)
                    for i in range(width * height):
                        ga[i * 2] = raw[i]
                        ga[i * 2 + 1] = alpha[i]
                    raw = bytes(ga)
                    color_type = 4

    png_bytes = encode_png(raw, width, height, color_type=color_type, bit_depth=8)
    return png_bytes, ".png", "image/png"


def extract_page_elements(
    doc: PdfDocument,
    page_dict: dict[str, Any],
    *,
    page_num: int = 1,
    image_collector: ImageCollector | None = None,
    strip_watermarks: bool = True,
    watermark_counter: list[int] | None = None,
    unmapped_cid_orderings: set[str] | None = None,
    vector_lines_out: tuple[list[tuple[float, float, float]], list[tuple[float, float, float]]] | None = None,
) -> tuple[list[TextSpan], list[ImageAnchor], int]:
    """Extract positioned TextSpans, ImageAnchors, and raw image count from a single PDF page."""
    resources = page_dict.get("_inherited_resources") or {}
    own_res = doc.resolve(page_dict.get("Resources"))
    if isinstance(own_res, dict):
        resources = {**resources, **own_res}

    contents = doc.resolve(page_dict.get("Contents"))
    streams: list[bytes] = []
    if isinstance(contents, PdfStream):
        streams.append(contents.get_data(doc))
    elif isinstance(contents, list):
        for item in contents:
            stm = doc.resolve(item)
            if isinstance(stm, PdfStream):
                streams.append(stm.get_data(doc))

    spans: list[TextSpan] = []
    images: list[ImageAnchor] = []
    image_count = 0
    raw_content = b"\n".join(streams)

    def run_stream(data: bytes, res: dict[str, Any], initial_ctm: Matrix, depth: int) -> None:
        nonlocal image_count
        if depth > 6 or not data:
            return
        fonts = _build_font_map(doc, res)
        if unmapped_cid_orderings is not None:
            for fdec in fonts.values():
                if fdec.unmapped_cid_ordering:
                    unmapped_cid_orderings.add(fdec.unmapped_cid_ordering)
        xobjects = doc.resolve(res.get("XObject"))
        if not isinstance(xobjects, dict):
            xobjects = {}

        tokens = _parse_content_tokens(data)
        ctm: Matrix = initial_ctm
        ctm_stack: list[Matrix] = []
        mc_skip_stack: list[bool] = []
        path_h: list[tuple[float, float, float]] = []  # (y, x0, x1)
        path_v: list[tuple[float, float, float]] = []  # (x, y0, y1)
        fill_h: list[tuple[float, float, float]] = []
        fill_v: list[tuple[float, float, float]] = []
        cur_pt: tuple[float, float] | None = None
        sub_start: tuple[float, float] | None = None
        sub_pts: list[tuple[float, float]] = []

        def _flush_subpoly_for_fill() -> None:
            if len(sub_pts) < 3:
                sub_pts.clear()
                return
            xs_p = [pt[0] for pt in sub_pts]
            ys_p = [pt[1] for pt in sub_pts]
            x0, x1 = min(xs_p), max(xs_p)
            y0, y1 = min(ys_p), max(ys_p)
            dx, dy = x1 - x0, y1 - y0
            if dy <= 4.0 and dx >= 15.0:
                fill_h.append(((y0 + y1) * 0.5, x0, x1))
            elif dx <= 4.0 and dy >= 10.0:
                fill_v.append(((x0 + x1) * 0.5, y0, y1))
            elif dx >= 120.0 and 12.0 <= dy <= 150.0:
                fill_h.append((y0, x0, x1))
                fill_h.append((y1, x0, x1))
            sub_pts.clear()

        def _add_seg(p0: tuple[float, float], p1: tuple[float, float]) -> None:
            if abs(p0[1] - p1[1]) <= 1.5 and abs(p1[0] - p0[0]) >= 15.0:
                y_m = (p0[1] + p1[1]) * 0.5
                path_h.append((y_m, min(p0[0], p1[0]), max(p0[0], p1[0])))
            elif abs(p0[0] - p1[0]) <= 1.5 and abs(p1[1] - p0[1]) >= 10.0:
                x_m = (p0[0] + p1[0]) * 0.5
                path_v.append((x_m, min(p0[1], p1[1]), max(p0[1], p1[1])))

        in_text = False
        tm: Matrix = _IDENTITY
        tlm: Matrix = _IDENTITY
        leading = 0.0
        font_size = 12.0
        horiz_scale = 1.0
        current_font: FontDecoder | None = None
        operands: list[Any] = []

        def emit_decoded(decoded: str, extra_shift: float = 0.0, raw_bytes: bytes | None = None) -> None:
            nonlocal tm
            if not decoded:
                return
            trm = _mat_mul(tm, ctm)
            x, y = trm[4], trm[5]
            scale_x = math.hypot(trm[0], trm[1])
            eff_size = scale_x * abs(font_size)
            if eff_size < 1.0:
                eff_size = abs(font_size) or 12.0
            measured = (
                current_font.measure_raw_width(raw_bytes, eff_size, horiz_scale)
                if (current_font is not None and raw_bytes is not None)
                else None
            )
            base_w = measured if measured is not None else _estimate_text_width(decoded, eff_size, horiz_scale)
            est_w = base_w + extra_shift * max(scale_x, 1.0)
            adv = max(est_w, 0.0) / max(scale_x, 1e-6)

            if strip_watermarks and (any(mc_skip_stack) or _is_diagonal_matrix(trm)):
                if watermark_counter is not None:
                    watermark_counter[0] += 1
                tm = _mat_mul((1.0, 0.0, 0.0, 1.0, adv, 0.0), tm)
                return

            spans.append(
                TextSpan(
                    x=x,
                    y=y,
                    end_x=x + max(est_w, 0.0),
                    font_size=eff_size,
                    is_bold=current_font.is_bold if current_font else False,
                    is_italic=current_font.is_italic if current_font else False,
                    text=decoded,
                )
            )
            tm = _mat_mul((1.0, 0.0, 0.0, 1.0, adv, 0.0), tm)

        def decode_raw(raw_str: bytes) -> str:
            if not raw_str:
                return ""
            return current_font.decode(raw_str) if current_font else raw_str.decode("latin1", errors="replace")

        for tok in tokens:
            if not isinstance(tok, str):
                operands.append(tok)
                continue

            op = tok
            if op == "q":
                ctm_stack.append(ctm)
            elif op == "Q":
                if ctm_stack:
                    ctm = ctm_stack.pop()
            elif op == "BMC" and operands:
                mc_skip_stack.append(_is_watermark_marked_content(operands[-1], None, doc, res))
            elif op == "BDC" and len(operands) >= 2:
                mc_skip_stack.append(_is_watermark_marked_content(operands[-2], operands[-1], doc, res))
            elif op == "EMC":
                if mc_skip_stack:
                    mc_skip_stack.pop()
            elif op == "cm" and len(operands) >= 6:
                nums = [float(v) for v in operands[-6:] if isinstance(v, (int, float))]
                if len(nums) == 6:
                    ctm = _mat_mul((nums[0], nums[1], nums[2], nums[3], nums[4], nums[5]), ctm)
            elif op == "BT":
                in_text = True
                tm = _IDENTITY
                tlm = _IDENTITY
            elif op == "ET":
                in_text = False
            elif op == "Tf" and len(operands) >= 2:
                fname = operands[-2]
                fsize = operands[-1]
                key = fname.value if isinstance(fname, PdfName) else str(fname)
                current_font = fonts.get(key)
                if isinstance(fsize, (int, float)):
                    font_size = float(fsize)
            elif op == "TL" and len(operands) >= 1:
                if isinstance(operands[-1], (int, float)):
                    leading = float(operands[-1])
            elif op == "Tz" and len(operands) >= 1:
                if isinstance(operands[-1], (int, float)):
                    horiz_scale = float(operands[-1]) / 100.0
            elif op == "Tm" and len(operands) >= 6:
                nums = [float(v) for v in operands[-6:] if isinstance(v, (int, float))]
                if len(nums) == 6:
                    tm = (nums[0], nums[1], nums[2], nums[3], nums[4], nums[5])
                    tlm = tm
            elif op in ("Td", "TD") and len(operands) >= 2:
                tx, ty = operands[-2], operands[-1]
                if isinstance(tx, (int, float)) and isinstance(ty, (int, float)):
                    if op == "TD":
                        leading = -float(ty)
                    tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, float(tx), float(ty)), tlm)
                    tm = tlm
            elif op == "T*":
                tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, 0.0, -leading), tlm)
                tm = tlm
            elif op == "Tj" and in_text and operands:
                if isinstance(operands[-1], bytes):
                    emit_decoded(decode_raw(operands[-1]), raw_bytes=operands[-1])
            elif op == "'" and in_text and operands:
                tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, 0.0, -leading), tlm)
                tm = tlm
                if isinstance(operands[-1], bytes):
                    emit_decoded(decode_raw(operands[-1]), raw_bytes=operands[-1])
            elif op == '"' and in_text and len(operands) >= 3:
                tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, 0.0, -leading), tlm)
                tm = tlm
                if isinstance(operands[-1], bytes):
                    emit_decoded(decode_raw(operands[-1]), raw_bytes=operands[-1])
            elif op == "TJ" and in_text and operands:
                arr = operands[-1]
                if isinstance(arr, list):
                    buf_parts: list[str] = []
                    raw_buf = bytearray()
                    extra_shift = 0.0
                    for item in arr:
                        if isinstance(item, bytes):
                            buf_parts.append(decode_raw(item))
                            raw_buf.extend(item)
                        elif isinstance(item, (int, float)):
                            shift = -float(item) / 1000.0 * abs(font_size) * horiz_scale
                            if shift > abs(font_size) * 1.5:
                                if buf_parts:
                                    emit_decoded("".join(buf_parts), extra_shift, raw_bytes=bytes(raw_buf))
                                    buf_parts.clear()
                                    raw_buf.clear()
                                    extra_shift = 0.0
                                tm = _mat_mul((1.0, 0.0, 0.0, 1.0, shift, 0.0), tm)
                            else:
                                if float(item) < -150 and buf_parts and not buf_parts[-1].endswith(" "):
                                    last_ch = buf_parts[-1][-1] if buf_parts[-1] else ""
                                    if not is_cjk_char(last_ch):
                                        buf_parts.append(" ")
                                extra_shift += shift
                    if buf_parts:
                        emit_decoded("".join(buf_parts), extra_shift, raw_bytes=bytes(raw_buf))
            elif op == "m" and len(operands) >= 2 and vector_lines_out is not None:
                if isinstance(operands[-2], (int, float)) and isinstance(operands[-1], (int, float)):
                    _flush_subpoly_for_fill()
                    cur_pt = _apply_ctm(float(operands[-2]), float(operands[-1]), ctm)
                    sub_start = cur_pt
                    sub_pts.append(cur_pt)
            elif op == "l" and len(operands) >= 2 and vector_lines_out is not None:
                if cur_pt is not None and isinstance(operands[-2], (int, float)) and isinstance(operands[-1], (int, float)):
                    nxt_pt = _apply_ctm(float(operands[-2]), float(operands[-1]), ctm)
                    _add_seg(cur_pt, nxt_pt)
                    cur_pt = nxt_pt
                    sub_pts.append(nxt_pt)
            elif op == "h" and vector_lines_out is not None:
                if cur_pt is not None and sub_start is not None:
                    _add_seg(cur_pt, sub_start)
                    cur_pt = sub_start
                    _flush_subpoly_for_fill()
            elif op == "re" and len(operands) >= 4 and vector_lines_out is not None:
                rnums = [float(v) for v in operands[-4:] if isinstance(v, (int, float))]
                if len(rnums) == 4:
                    rx, ry, rw, rh = rnums
                    p00 = _apply_ctm(rx, ry, ctm)
                    p10 = _apply_ctm(rx + rw, ry, ctm)
                    p11 = _apply_ctm(rx + rw, ry + rh, ctm)
                    p01 = _apply_ctm(rx, ry + rh, ctm)
                    xs_r = (p00[0], p10[0], p11[0], p01[0])
                    ys_r = (p00[1], p10[1], p11[1], p01[1])
                    x0, x1 = min(xs_r), max(xs_r)
                    y0, y1 = min(ys_r), max(ys_r)
                    dx, dy = x1 - x0, y1 - y0
                    if dy <= 4.0 and dx >= 15.0:
                        seg = ((y0 + y1) * 0.5, x0, x1)
                        path_h.append(seg)
                        fill_h.append(seg)
                    elif dx <= 4.0 and dy >= 10.0:
                        seg = ((x0 + x1) * 0.5, y0, y1)
                        path_v.append(seg)
                        fill_v.append(seg)
                    elif dx >= 15.0 and dy >= 10.0:
                        path_h.append((y0, x0, x1))
                        path_h.append((y1, x0, x1))
                        path_v.append((x0, y0, y1))
                        path_v.append((x1, y0, y1))
                        if dx >= 120.0 and 12.0 <= dy <= 150.0:
                            fill_h.append((y0, x0, x1))
                            fill_h.append((y1, x0, x1))
            elif op in ("S", "s", "B", "B*", "b", "b*") and vector_lines_out is not None:
                if op in ("s", "b", "b*") and cur_pt is not None and sub_start is not None:
                    _add_seg(cur_pt, sub_start)
                if path_h:
                    vector_lines_out[0].extend(path_h)
                if path_v:
                    vector_lines_out[1].extend(path_v)
                path_h.clear()
                path_v.clear()
                fill_h.clear()
                fill_v.clear()
                cur_pt = None
                sub_start = None
            elif op in ("f", "F", "f*") and vector_lines_out is not None:
                _flush_subpoly_for_fill()
                if fill_h:
                    vector_lines_out[0].extend(fill_h)
                if fill_v:
                    vector_lines_out[1].extend(fill_v)
                path_h.clear()
                path_v.clear()
                fill_h.clear()
                fill_v.clear()
                cur_pt = None
                sub_start = None
            elif op == "n" and vector_lines_out is not None:
                sub_pts.clear()
                path_h.clear()
                path_v.clear()
                fill_h.clear()
                fill_v.clear()
                cur_pt = None
                sub_start = None
            elif op == "Do" and operands:
                xname = operands[-1]
                key = xname.value if isinstance(xname, PdfName) else str(xname)
                xobj = doc.resolve(xobjects.get(key))
                if isinstance(xobj, PdfStream):
                    sub = doc.resolve(xobj.dictionary.get("Subtype"))
                    sub_name = sub.value if isinstance(sub, PdfName) else str(sub or "")
                    if sub_name == "Image":
                        image_count += 1
                        if image_collector is not None:
                            extracted = _extract_pdf_image_bytes(doc, xobj)
                            if extracted is not None:
                                img_bytes, ext, mime = extracted
                                img_md = image_collector.add_image(
                                    img_bytes,
                                    ext=ext,
                                    mime=mime,
                                    alt=f"page_{page_num}_image_{image_count}",
                                    page=page_num,
                                )
                                if img_md:
                                    # Top y of image box in PDF coords is ctm[5] + ctm[3] (or ctm[5] if flipped)
                                    img_y = max(ctm[5], ctm[5] + ctm[3])
                                    images.append(ImageAnchor(y=img_y, x=ctm[4], markdown=img_md))
                    elif sub_name == "Form":
                        if strip_watermarks and (any(mc_skip_stack) or "watermark" in key.lower()):
                            if watermark_counter is not None:
                                watermark_counter[0] += 1
                            operands.clear()
                            continue
                        form_res = doc.resolve(xobj.dictionary.get("Resources"))
                        merged = {**res, **(form_res if isinstance(form_res, dict) else {})}
                        fmat = doc.resolve(xobj.dictionary.get("Matrix"))
                        next_ctm = ctm
                        if isinstance(fmat, list) and len(fmat) == 6:
                            fnums = [float(v) for v in fmat]
                            next_ctm = _mat_mul(
                                (fnums[0], fnums[1], fnums[2], fnums[3], fnums[4], fnums[5]),
                                ctm,
                            )
                        run_stream(xobj.get_data(doc), merged, next_ctm, depth + 1)

            operands.clear()

    run_stream(raw_content, resources, _IDENTITY, 0)
    return spans, images, image_count


def _count_coord_clusters(coords: list[float], gap: float = 60.0) -> int:
    if not coords:
        return 0
    ordered = sorted(coords)
    clusters = 1
    anchor = ordered[0]
    for v in ordered[1:]:
        if v - anchor >= gap:
            clusters += 1
            anchor = v
    return clusters


def filter_watermark_spans(
    pages_spans: list[list[TextSpan]],
) -> tuple[list[list[TextSpan]], int]:
    """Strip horizontal (0-deg) tiled grid watermarks and cross-page giant background stamps.

    Geometric invariants prevent false positives on normal document titles or table columns:
    1. Per-page 2D tiled grid: same non-trivial text repeated >= 4 times across >= 2 distinct
       X columns (>= 60pt apart) AND >= 2 distinct Y rows (>= 60pt apart).
    2. Per-page repeated large watermark banner: >= 2 occurrences across >= 2 Y rows with
       median font size >= max(24pt, 1.8x body size).
    3. Cross-page giant background stamp: oversized text (>= max(36pt, 2.8x body size))
       repeated across >= 50% of pages in a multi-page PDF.
    """
    all_sizes = [
        sp.font_size
        for page in pages_spans
        for sp in page
        if len(sp.text.strip()) >= 4
    ]
    body_size = statistics.median(all_sizes) if all_sizes else 12.0
    giant_thresh = max(36.0, body_size * 2.8)
    banner_thresh = max(24.0, body_size * 1.8)

    # Cross-page giant horizontal watermark detection
    giant_pages: dict[str, set[int]] = {}
    if len(pages_spans) >= 2:
        for p_idx, spans in enumerate(pages_spans):
            for sp in spans:
                if sp.font_size >= giant_thresh:
                    norm = re.sub(r"\s+", " ", sp.text.strip()).lower()
                    if len(norm) >= 4 or any(is_cjk_char(c) for c in norm):
                        giant_pages.setdefault(norm, set()).add(p_idx)
    giant_min_pages = max(2, int(len(pages_spans) * 0.5))
    giant_wm_texts = {txt for txt, pset in giant_pages.items() if len(pset) >= giant_min_pages}

    stripped_total = 0
    filtered_pages: list[list[TextSpan]] = []

    for spans in pages_spans:
        if not spans:
            filtered_pages.append(spans)
            continue

        by_norm: dict[str, list[TextSpan]] = {}
        for sp in spans:
            norm = re.sub(r"\s+", " ", sp.text.strip()).lower()
            if len(norm) >= 6 or (len(norm) >= 3 and any(is_cjk_char(c) for c in norm)):
                by_norm.setdefault(norm, []).append(sp)

        tiled_wm_texts: set[str] = set()
        for norm, grp in by_norm.items():
            if len(grp) < 2:
                continue
            y_clusters = _count_coord_clusters([s.y for s in grp], gap=60.0)
            if y_clusters < 2:
                continue
            x_clusters = _count_coord_clusters([s.x for s in grp], gap=60.0)
            med_fs = statistics.median(s.font_size for s in grp)
            if (len(grp) >= 4 and x_clusters >= 2) or med_fs >= banner_thresh:
                tiled_wm_texts.add(norm)

        if not tiled_wm_texts and not giant_wm_texts:
            filtered_pages.append(spans)
            continue

        kept: list[TextSpan] = []
        for sp in spans:
            norm = re.sub(r"\s+", " ", sp.text.strip()).lower()
            if norm in tiled_wm_texts or (sp.font_size >= giant_thresh and norm in giant_wm_texts):
                stripped_total += 1
                continue
            kept.append(sp)
        filtered_pages.append(kept)

    return filtered_pages, stripped_total


def _merge_1d_segments(
    segs: list[tuple[float, float, float]],
    pos_tol: float = 2.5,
    gap_tol: float = 4.0,
) -> list[tuple[float, float, float]]:
    """Cluster collinear segments within pos_tol and merge overlapping/touching intervals."""
    if not segs:
        return []
    ordered = sorted(segs, key=lambda t: t[0])
    groups: list[list[tuple[float, float, float]]] = [[ordered[0]]]
    for s in ordered[1:]:
        if abs(s[0] - groups[-1][0][0]) <= pos_tol:
            groups[-1].append(s)
        else:
            groups.append([s])

    merged: list[tuple[float, float, float]] = []
    for grp in groups:
        pos = sum(t[0] for t in grp) / len(grp)
        ivals = sorted((t[1], t[2]) for t in grp)
        cur_a, cur_b = ivals[0]
        for a, b in ivals[1:]:
            if a <= cur_b + gap_tol:
                cur_b = max(cur_b, b)
            else:
                merged.append((pos, cur_a, cur_b))
                cur_a, cur_b = a, b
        merged.append((pos, cur_a, cur_b))
    return merged


def extract_vector_grid_tables(
    spans: list[TextSpan],
    h_lines: list[tuple[float, float, float]],
    v_lines: list[tuple[float, float, float]],
) -> tuple[list[TextSpan], list[TableAnchor]]:
    """Extract bordered PDF tables directly from vector grid lines before prose layout analysis.

    Returns (remaining_non_table_spans, extracted_table_anchors).
    Handles arbitrary multi-line wrapped CJK/EN cells without ever splitting tables into columns.
    """
    if not spans or len(h_lines) < 3 or len(v_lines) < 3:
        return spans, []

    mh = _merge_1d_segments(h_lines)
    mv = _merge_1d_segments(v_lines)
    if len(mh) < 3 or len(mv) < 3:
        return spans, []

    # Build bipartite intersection graph between merged H-segments and V-segments
    tol = 3.5
    h_adj: list[list[int]] = [[] for _ in range(len(mh))]
    v_adj: list[list[int]] = [[] for _ in range(len(mv))]
    for hi, (hy, hx0, hx1) in enumerate(mh):
        for vi, (vx, vy0, vy1) in enumerate(mv):
            if (hx0 - tol) <= vx <= (hx1 + tol) and (vy0 - tol) <= hy <= (vy1 + tol):
                h_adj[hi].append(vi)
                v_adj[vi].append(hi)

    visited_h = [False] * len(mh)
    visited_v = [False] * len(mv)
    tables: list[TableAnchor] = []
    consumed_span_ids: set[int] = set()

    for start_h in range(len(mh)):
        if visited_h[start_h] or not h_adj[start_h]:
            continue
        comp_h: list[int] = []
        comp_v: list[int] = []
        qh = [start_h]
        visited_h[start_h] = True
        while qh:
            hi = qh.pop()
            comp_h.append(hi)
            for vi in h_adj[hi]:
                if not visited_v[vi]:
                    visited_v[vi] = True
                    comp_v.append(vi)
                    for nhi in v_adj[vi]:
                        if not visited_h[nhi]:
                            visited_h[nhi] = True
                            qh.append(nhi)

        # Deduplicate distinct grid Ys (top-to-bottom) and Xs (left-to-right)
        raw_ys = sorted({round(mh[i][0], 1) for i in comp_h}, reverse=True)
        raw_xs = sorted({round(mv[i][0], 1) for i in comp_v})
        ys: list[float] = []
        for y in raw_ys:
            if not ys or abs(y - ys[-1]) >= 8.0:
                ys.append(y)
        xs: list[float] = []
        for x in raw_xs:
            if not xs or abs(x - xs[-1]) >= 12.0:
                xs.append(x)

        if len(ys) < 3 or len(xs) < 3 or len(xs) > 25:
            continue

        x_min, x_max = xs[0], xs[-1]
        y_bot, y_top = ys[-1], ys[0]
        if (x_max - x_min) < 80.0 or (y_top - y_bot) < 20.0:
            continue

        # Collect spans inside this table's bounding box
        in_table: list[tuple[int, TextSpan]] = []
        for s_idx, sp in enumerate(spans):
            if s_idx in consumed_span_ids or not sp.text.strip():
                continue
            ref_x = sp.x + min(sp.font_size * 0.4, max(0.0, (sp.end_x - sp.x) * 0.25))
            ref_y = sp.y + sp.font_size * 0.25
            if (x_min - 3.0) <= ref_x <= (x_max + 3.0) and (y_bot - 3.0) <= ref_y <= (y_top + 3.0):
                in_table.append((s_idx, sp))

        if len(in_table) < 4:
            continue

        n_rows = len(ys) - 1
        n_cols = len(xs) - 1
        cell_spans: list[list[list[TextSpan]]] = [[[] for _ in range(n_cols)] for _ in range(n_rows)]
        assigned_ids: list[int] = []

        for s_idx, sp in in_table:
            ref_x = sp.x + min(sp.font_size * 0.4, max(0.0, (sp.end_x - sp.x) * 0.25))
            ref_y = sp.y + sp.font_size * 0.25
            r_hit = -1
            for r in range(n_rows):
                if (ys[r + 1] - 2.5) <= ref_y <= (ys[r] + 2.5):
                    r_hit = r
                    break
            c_hit = -1
            for c in range(n_cols):
                if (xs[c] - 2.5) <= ref_x <= (xs[c + 1] + 2.5):
                    c_hit = c
                    break
            if r_hit >= 0 and c_hit >= 0:
                cell_spans[r_hit][c_hit].append(sp)
                assigned_ids.append(s_idx)

        grid: list[list[str]] = []
        non_empty_cells = 0
        for r in range(n_rows):
            row_strs: list[str] = []
            for c in range(n_cols):
                csp = cell_spans[r][c]
                if not csp:
                    row_strs.append("")
                    continue
                vlines = _group_span_subset(csp, col_id=0)
                merged_cell = ""
                for vl in vlines:
                    merged_cell = smart_join_text(merged_cell, vl.text)
                merged_cell = merged_cell.strip()
                if merged_cell:
                    non_empty_cells += 1
                row_strs.append(merged_cell)
            if any(row_strs):
                grid.append(row_strs)

        if len(grid) < 2 or non_empty_cells < 3:
            continue

        # Trim completely empty columns
        used_cols = [c for c in range(n_cols) if any(row[c] for row in grid)]
        if len(used_cols) < 2:
            continue
        trimmed = [[row[c] for c in used_cols] for row in grid]
        tbl_md = format_markdown_table(trimmed)
        if tbl_md:
            tables.append(TableAnchor(y=y_top, x=x_min, markdown=tbl_md))
            consumed_span_ids.update(assigned_ids)

    if not tables:
        return spans, []
    remaining = [sp for idx, sp in enumerate(spans) if idx not in consumed_span_ids]
    return remaining, tables


def extract_horizontal_rule_tables(
    spans: list[TextSpan],
    h_lines: list[tuple[float, float, float]],
) -> tuple[list[TextSpan], list[TableAnchor]]:
    """Extract borderless / horizontal-rule-only PDF tables (e.g. HTML/Markdown/Word/booktabs).

    Uses horizontal vector rules or row-shading edges for row bands and X-projection whitespace
    gutters across all spans in the table box for column boundaries. Handles wrapped multi-line
    CJK/EN cells without vertical border lines.
    """
    if not spans or len(h_lines) < 2:
        return spans, []

    mh = [seg for seg in _merge_1d_segments(h_lines) if (seg[2] - seg[1]) >= 120.0]
    if len(mh) < 2:
        return spans, []

    # Cluster horizontal rules with matching X-span (>= 75% overlap)
    clusters: list[list[tuple[float, float, float]]] = []
    for seg in sorted(mh, key=lambda t: -t[0]):
        _, x0, x1 = seg
        placed = False
        for cl in clusters:
            cx0 = min(s[1] for s in cl)
            cx1 = max(s[2] for s in cl)
            ov = min(x1, cx1) - max(x0, cx0)
            max_w = max(x1 - x0, cx1 - cx0, 1.0)
            if ov / max_w >= 0.75:
                cl.append(seg)
                placed = True
                break
        if not placed:
            clusters.append([seg])

    tables: list[TableAnchor] = []
    consumed_span_ids: set[int] = set()
    bullet_markers = {"•", "●", "▪", "■", "◦", "‣", "–", "—", "-", "*", "·", "○", "◆", "◇", "▶"}

    for cl in clusters:
        raw_ys = sorted({round(s[0], 1) for s in cl}, reverse=True)
        ys: list[float] = []
        for y in raw_ys:
            if not ys or abs(y - ys[-1]) >= 8.0:
                ys.append(y)
        if len(ys) < 2:
            continue

        x_min = min(s[1] for s in cl)
        x_max = max(s[2] for s in cl)
        y_top_rule, y_bot_rule = ys[0], ys[-1]

        # Check if there is an unbordered header row immediately above ys[0] (common in HTML/MD tables)
        header_above = [
            (i, sp)
            for i, sp in enumerate(spans)
            if i not in consumed_span_ids
            and sp.text.strip()
            and (x_min - 4.0) <= sp.x <= (x_max + 4.0)
            and (y_top_rule + 1.0) <= (sp.y + sp.font_size * 0.25) <= (y_top_rule + 32.0)
        ]
        # Only include header_above if it looks like a compact multi-column header (at least 2 spans)
        y_top = y_top_rule
        if len(header_above) >= 2:
            max_hy = max(sp.y + sp.font_size for _, sp in header_above)
            ys = [max_hy + 2.0] + ys
            y_top = ys[0]

        if len(ys) < 3 or (y_top - y_bot_rule) < 22.0:
            continue

        in_table: list[tuple[int, TextSpan]] = []
        for s_idx, sp in enumerate(spans):
            if s_idx in consumed_span_ids or not sp.text.strip():
                continue
            ref_x = sp.x + min(sp.font_size * 0.4, max(0.0, (sp.end_x - sp.x) * 0.25))
            ref_y = sp.y + sp.font_size * 0.25
            if (x_min - 4.0) <= ref_x <= (x_max + 4.0) and (y_bot_rule - 4.0) <= ref_y <= (y_top + 4.0):
                in_table.append((s_idx, sp))

        if len(in_table) < 4:
            continue

        med_fs = statistics.median(sp.font_size for _, sp in in_table)
        min_gutter = max(5.5, med_fs * 0.55)

        # X-projection coverage histogram at 1pt resolution to find vertical whitespace gutters
        ix0 = int(math.floor(x_min))
        ix1 = int(math.ceil(x_max))
        width = ix1 - ix0 + 1
        if width < 80 or width > 3000:
            continue
        cov = [0] * width
        for _, sp in in_table:
            a = max(0, int(math.floor(sp.x)) - ix0)
            b = min(width - 1, int(math.ceil(sp.end_x)) - ix0)
            for k in range(a, b + 1):
                cov[k] += 1

        # Trim leading/trailing empty margins
        left_nz = next((i for i, c in enumerate(cov) if c > 0), -1)
        right_nz = next((i for i in range(width - 1, -1, -1) if cov[i] > 0), -1)
        if left_nz == -1 or right_nz <= left_nz:
            continue

        gutters: list[float] = []
        run_start = -1
        for i in range(left_nz, right_nz + 1):
            if cov[i] == 0:
                if run_start == -1:
                    run_start = i
            else:
                if run_start != -1:
                    if (i - run_start) >= min_gutter:
                        gutters.append(ix0 + (run_start + i) * 0.5)
                    run_start = -1

        n_cols = len(gutters) + 1
        if n_cols < 2 or n_cols > 12:
            continue

        col_bounds = [x_min - 10.0] + gutters + [x_max + 10.0]

        def _col_index(sp: TextSpan) -> int:
            cx = sp.x + min(sp.font_size * 0.4, max(0.0, (sp.end_x - sp.x) * 0.25))
            for c in range(n_cols):
                if col_bounds[c] <= cx <= col_bounds[c + 1]:
                    return c
            return n_cols - 1

        # Build rows from horizontal rule bands (sub-splitting tall booktabs body bands if needed)
        grid: list[list[str]] = []
        assigned_ids: list[int] = []
        for r in range(len(ys) - 1):
            band_top, band_bot = ys[r], ys[r + 1]
            band_items = [
                (s_idx, sp)
                for s_idx, sp in in_table
                if (band_bot - 2.5) <= (sp.y + sp.font_size * 0.25) <= (band_top + 2.5)
            ]
            if not band_items:
                continue

            band_h = band_top - band_bot
            # Check if this band is a tall unruled body (e.g. 3-line booktabs table) with multiple logical rows
            col0_lines = _group_span_subset([sp for _, sp in band_items if _col_index(sp) == 0], col_id=0)
            if band_h > med_fs * 6.0 and len(col0_lines) >= 2:
                # Split band into sub-rows anchored by col0 line Ys
                sub_ys = [band_top] + [(col0_lines[k].y + col0_lines[k + 1].y) * 0.5 for k in range(len(col0_lines) - 1)] + [band_bot]
                sub_bands = [(sub_ys[k], sub_ys[k + 1]) for k in range(len(sub_ys) - 1)]
            else:
                sub_bands = [(band_top, band_bot)]

            for sb_top, sb_bot in sub_bands:
                cell_spans: list[list[TextSpan]] = [[] for _ in range(n_cols)]
                for s_idx, sp in band_items:
                    ry = sp.y + sp.font_size * 0.25
                    if (sb_bot - 2.0) <= ry <= (sb_top + 2.0):
                        cell_spans[_col_index(sp)].append(sp)
                        assigned_ids.append(s_idx)
                row_strs: list[str] = []
                for c in range(n_cols):
                    if not cell_spans[c]:
                        row_strs.append("")
                        continue
                    vlines = _group_span_subset(cell_spans[c], col_id=0)
                    merged_cell = ""
                    for vl in vlines:
                        merged_cell = smart_join_text(merged_cell, vl.text)
                    row_strs.append(merged_cell.strip())
                if any(row_strs):
                    grid.append(row_strs)

        if len(grid) < 2:
            continue
        used_cols = [c for c in range(n_cols) if any(row[c] for row in grid)]
        if len(used_cols) < 2:
            continue
        trimmed = [[row[c] for c in used_cols] for row in grid]
        total_cells = len(trimmed) * len(used_cols)
        non_empty = sum(1 for row in trimmed for cell in row if cell)
        if non_empty < 4 or (non_empty / max(total_cells, 1)) < 0.40:
            continue
        if len(used_cols) == 2:
            col0_vals = [row[0] for row in trimmed if row[0]]
            if col0_vals and (sum(1 for v in col0_vals if v in bullet_markers) / len(col0_vals)) >= 0.6:
                continue

        tbl_md = format_markdown_table(trimmed)
        if tbl_md:
            tables.append(TableAnchor(y=y_top, x=x_min, markdown=tbl_md))
            consumed_span_ids.update(assigned_ids)

    if not tables:
        return spans, []
    remaining = [sp for idx, sp in enumerate(spans) if idx not in consumed_span_ids]
    return remaining, tables


def extract_page_spans(
    doc: PdfDocument,
    page_dict: dict[str, Any],
) -> tuple[list[TextSpan], int]:
    """Backward-compatible wrapper returning only (spans, image_count)."""
    spans, _imgs, count = extract_page_elements(doc, page_dict)
    return spans, count


def _group_span_subset(spans: list[TextSpan], col_id: int = 0) -> list[VisualLine]:
    clean_spans = [s for s in spans if s.text]
    if not clean_spans:
        return []

    clean_spans.sort(key=lambda s: (-round(s.y, 1), s.x))

    rows: list[list[TextSpan]] = []
    for sp in clean_spans:
        placed = False
        for row in rows:
            ref_y = row[0].y
            tol = max(2.5, min(row[0].font_size, sp.font_size) * 0.42)
            if abs(sp.y - ref_y) <= tol:
                row.append(sp)
                placed = True
                break
        if not placed:
            rows.append([sp])

    rows.sort(key=lambda r: -sum(s.y for s in r) / len(r))

    visual_lines: list[VisualLine] = []
    for row in rows:
        row.sort(key=lambda s: s.x)
        deduped_row: list[TextSpan] = []
        for sp in row:
            if deduped_row:
                last = deduped_row[-1]
                tol_fb = max(1.5, sp.font_size * 0.15)
                if sp.text == last.text and abs(sp.x - last.x) <= tol_fb and abs(sp.y - last.y) <= tol_fb:
                    last.is_bold = True
                    continue
            deduped_row.append(sp)
        row = deduped_row

        merged_text = ""
        prev: TextSpan | None = None
        for sp in row:
            if prev is not None:
                gap = sp.x - prev.end_x
                min_fs = min(prev.font_size, sp.font_size)
                cjk_adj = bool(merged_text and sp.text and is_cjk_char(merged_text[-1]) and is_cjk_char(sp.text[0]))
                space_thresh = max(4.2, min_fs * 0.48) if cjk_adj else max(1.2, min_fs * 0.16)
                if gap > space_thresh and not merged_text.endswith(" ") and not sp.text.startswith(" "):
                    merged_text += " "
            merged_text += sp.text
            prev = sp

        merged_text = re.sub(r"[ \t]+", " ", merged_text).strip()
        if not merged_text:
            continue
        avg_y = sum(s.y for s in row) / len(row)
        dom_size = statistics.median(s.font_size for s in row)
        bold_chars = sum(len(s.text.strip()) for s in row if s.is_bold)
        total_chars = max(1, sum(len(s.text.strip()) for s in row))
        italic_chars = sum(len(s.text.strip()) for s in row if s.is_italic)

        visual_lines.append(
            VisualLine(
                y=avg_y,
                x=row[0].x,
                font_size=dom_size,
                is_bold=(bold_chars / total_chars) >= 0.7,
                is_italic=(italic_chars / total_chars) >= 0.7,
                spans=row,
                text=merged_text,
                col_id=col_id,
            )
        )
    return visual_lines


def _detect_two_column_split(spans: list[TextSpan]) -> tuple[float, float, float] | None:
    """Detect a clean two-column vertical gutter: returns (split_x, y_bot, y_top) or None.

    Enforces two strict invariants so single-column mixed-font CJK/EN documents and
    multi-column tables are never falsely split:
    1. Right-column line starts must align tightly (>= 65% within +/-16pt of the column margin).
    2. Left and right columns must be separated by a real horizontal gutter (median gap >= 8pt,
       not a 1-4pt font-switch boundary).
    """
    if len(spans) < 24:
        return None
    min_x = min(s.x for s in spans)
    max_x = max(s.end_x for s in spans)
    page_w = max_x - min_x
    if page_w < 300.0:
        return None

    best: tuple[float, float, float, float] | None = None
    start_gx = min_x + page_w * 0.42
    end_gx = min_x + page_w * 0.58
    gx = start_gx
    med_fs = statistics.median(s.font_size for s in spans)
    min_gutter = max(11.0, med_fs * 1.05)

    while gx <= end_gx:
        left_s = [s for s in spans if s.x < gx and s.end_x <= gx + 8.0]
        right_s = [s for s in spans if s.x >= gx]
        if len(left_s) >= 10 and len(right_s) >= 10:
            left_by_y: dict[int, list[TextSpan]] = {}
            right_by_y: dict[int, list[TextSpan]] = {}
            for s in left_s:
                left_by_y.setdefault(round(s.y / 6.0), []).append(s)
            for s in right_s:
                right_by_y.setdefault(round(s.y / 6.0), []).append(s)

            overlap_ys = sorted(set(left_by_y.keys()) & set(right_by_y.keys()))
            if len(overlap_ys) >= 8:
                y_bot = overlap_ys[0] * 6.0 - 6.0
                y_top = overlap_ys[-1] * 6.0 + 6.0
                band = [s for s in spans if y_bot <= s.y <= y_top]
                b_cross = [s for s in band if s.x < gx - 2.0 and s.end_x > gx + 2.0]
                if band and (len(b_cross) / len(band)) < 0.04:
                    # Invariant 1: Right-column left margin alignment across overlapping rows
                    r_starts = [min(s.x for s in right_by_y[yk]) for yk in overlap_ys]
                    r_med = statistics.median(r_starts)
                    aligned_r = sum(1 for rx in r_starts if abs(rx - r_med) <= 16.0)
                    if aligned_r / len(r_starts) >= 0.65:
                        # Invariant 2: Left-column starts also align and both columns have prose width + real gutter
                        l_starts = [min(s.x for s in left_by_y[yk]) for yk in overlap_ys]
                        l_med = statistics.median(l_starts)
                        aligned_l = sum(1 for lx in l_starts if abs(lx - l_med) <= 20.0)
                        l_ends = [max(s.end_x for s in left_by_y[yk]) for yk in overlap_ys]
                        r_ends = [max(s.end_x for s in right_by_y[yk]) for yk in overlap_ys]
                        l_width = statistics.median(l_ends) - l_med
                        r_width = statistics.median(r_ends) - r_med
                        gaps = [r_starts[i] - l_ends[i] for i in range(len(overlap_ys))]
                        med_gap = statistics.median(gaps)
                        if (
                            aligned_l / len(l_starts) >= 0.60
                            and l_width >= 110.0
                            and r_width >= 110.0
                            and med_gap >= min_gutter
                        ):
                            score = len(overlap_ys) * 10.0 + med_gap - len(b_cross) * 25.0
                            if best is None or score > best[0]:
                                best = (score, gx, y_bot, y_top)
        gx += 4.0

    if best is None:
        return None
    return (best[1], best[2], best[3])


def group_spans_into_lines(spans: list[TextSpan]) -> list[VisualLine]:
    clean_spans = [s for s in spans if s.text]
    if not clean_spans:
        return []

    split = _detect_two_column_split(clean_spans)
    if split is None:
        return _group_span_subset(clean_spans, col_id=0)

    gx, y_bot, y_top = split
    top_spans = [s for s in clean_spans if s.y > y_top]
    bot_spans = [s for s in clean_spans if s.y < y_bot]
    mid_spans = [s for s in clean_spans if y_bot <= s.y <= y_top]
    left_spans = [s for s in mid_spans if s.x < gx and s.end_x <= gx + 8.0]
    right_spans = [s for s in mid_spans if s.x >= gx]
    cross_spans = [s for s in mid_spans if s.x < gx and s.end_x > gx + 8.0]

    # Emit Top -> Left Column -> Right Column -> Bottom (any rare crossing spans attach to nearest zone)
    lines: list[VisualLine] = []
    lines.extend(_group_span_subset(top_spans, col_id=0))
    lines.extend(_group_span_subset(left_spans, col_id=1))
    lines.extend(_group_span_subset(right_spans, col_id=2))
    if cross_spans:
        lines.extend(_group_span_subset(cross_spans, col_id=3))
    lines.extend(_group_span_subset(bot_spans, col_id=4))
    return lines


def _split_line_into_cells(line: VisualLine, min_gap: float | None = None) -> list[tuple[float, str]]:
    if len(line.spans) < 2:
        return [(line.x, line.text)]
    cells: list[tuple[float, str]] = []
    cur_x = line.spans[0].x
    cur_text = line.spans[0].text
    prev = line.spans[0]
    for sp in line.spans[1:]:
        gap = sp.x - prev.end_x
        col_gap = min_gap if min_gap is not None else max(18.0, line.font_size * 1.8)
        if gap >= col_gap:
            if cur_text.strip():
                cells.append((cur_x, re.sub(r"\s+", " ", cur_text).strip()))
            cur_x = sp.x
            cur_text = sp.text
        else:
            if gap > max(1.8, line.font_size * 0.22) and not cur_text.endswith(" ") and not sp.text.startswith(" "):
                cur_text += " "
            cur_text += sp.text
        prev = sp
    if cur_text.strip():
        cells.append((cur_x, re.sub(r"\s+", " ", cur_text).strip()))
    return cells


def _detect_table_block(lines: list[VisualLine], start_idx: int) -> tuple[str | None, int]:
    first_cells = _split_line_into_cells(lines[start_idx])
    if len(first_cells) < 2:
        return None, start_idx

    table_rows_raw: list[list[tuple[float, str]]] = [first_cells]
    idx = start_idx + 1
    known_xs: list[float] = [x for x, _ in first_cells]
    while idx < len(lines):
        if lines[idx].col_id != lines[idx - 1].col_id:
            break
        prev_y = lines[idx - 1].y
        cur_y = lines[idx].y
        if (prev_y - cur_y) > lines[idx - 1].font_size * 3.0:
            break
        cells = _split_line_into_cells(lines[idx])
        if len(cells) >= 2:
            table_rows_raw.append(cells)
            for cx, _ in cells:
                if not any(abs(cx - kx) <= 22.0 for kx in known_xs):
                    known_xs.append(cx)
            idx += 1
        elif (
            len(cells) == 1
            and (prev_y - cur_y) <= lines[idx - 1].font_size * 1.9
            and any(abs(cells[0][0] - kx) <= 22.0 for kx in known_xs)
            and len(cells[0][1]) <= 60
        ):
            table_rows_raw[-1].append(cells[0])
            idx += 1
        else:
            break

    if len(table_rows_raw) < 2:
        return None, start_idx

    all_xs = sorted(x for row in table_rows_raw for x, _ in row)
    anchors: list[float] = []
    for x in all_xs:
        if not anchors or abs(x - anchors[-1]) > 22.0:
            anchors.append(x)

    if len(anchors) < 2 or len(anchors) > 12:
        return None, start_idx

    grid: list[list[str]] = []
    for raw_cells in table_rows_raw:
        cols = [""] * len(anchors)
        for x, txt in raw_cells:
            best_col = min(range(len(anchors)), key=lambda c: abs(anchors[c] - x))
            cols[best_col] = smart_join_text(cols[best_col], txt) if cols[best_col] else txt
        grid.append(cols)

    # Reject fragmented non-table layouts (e.g. academic author grids with superscript asterisks)
    if len(anchors) >= 8:
        total_cells = len(grid) * len(anchors)
        non_empty = sum(1 for row in grid for c in row if c.strip())
        if total_cells > 0 and (non_empty / total_cells) < 0.35:
            return None, start_idx

    # Reject bulleted lists falsely detected as 2-column tables (col 0 purely bullet markers)
    if len(anchors) == 2:
        col0_vals = [row[0].strip() for row in grid if row[0].strip()]
        bullet_markers = {"•", "●", "▪", "■", "◦", "‣", "–", "—", "-", "*", "·", "○", "◆", "◇", "▶"}
        if col0_vals and (sum(1 for v in col0_vals if v in bullet_markers) / len(col0_vals)) >= 0.6:
            return None, start_idx

    # Reject false prose-split tables where adjacent cells break a single ASCII word mid-word
    for row in grid:
        for ci in range(len(row) - 1):
            a_c, b_c = row[ci].strip(), row[ci + 1].strip()
            if a_c and b_c and a_c[-1].isascii() and a_c[-1].isalpha() and b_c[0].isascii() and b_c[0].islower():
                return None, start_idx

    return format_markdown_table(grid), idx


_BULLET_RE = re.compile(r"^(?:[•●▪■◦‣–—\-*\uf0b7\uf0a7\uf076\uf0d8\uf0fc])\s+(.*)$")
_ORDERED_RE = re.compile(r"^(\d+)[.)、]\s+(.*)$")


def render_pages_to_markdown(
    pages_lines: list[list[VisualLine]],
    *,
    pages_images: list[list[ImageAnchor]] | None = None,
    pages_tables: list[list[TableAnchor]] | None = None,
    include_page_breaks: bool = False,
    strip_headers_footers: bool = True,
    preserve_tables: bool = True,
) -> str:
    """Convert extracted VisualLines and ImageAnchors across all pages into structured Markdown."""
    size_char_weights: dict[float, int] = {}
    for page in pages_lines:
        for ln in page:
            if len(ln.text) >= 4:
                bucket = round(ln.font_size * 2.0) / 2.0
                size_char_weights[bucket] = size_char_weights.get(bucket, 0) + len(ln.text)
    body_size = max(size_char_weights.items(), key=lambda kv: (kv[1], -kv[0]))[0] if size_char_weights else 12.0
    cand_sizes = sorted(
        {
            round(ln.font_size, 1)
            for page in pages_lines
            for ln in page
            if len(ln.text) <= 120 and ln.font_size >= body_size * 1.15
        },
        reverse=True,
    )
    heading_tiers: list[float] = []
    for sz in cand_sizes:
        if not heading_tiers or abs(sz - heading_tiers[-1]) >= 1.2:
            heading_tiers.append(sz)

    repeated_hf: set[str] = set()
    if strip_headers_footers and len(pages_lines) >= 3:
        top_counts: dict[str, int] = {}
        bot_counts: dict[str, int] = {}
        for plines in pages_lines:
            if len(plines) < 3:
                continue
            top_norm = re.sub(r"\d+", "#", plines[0].text)
            bot_norm = re.sub(r"\d+", "#", plines[-1].text)
            top_counts[top_norm] = top_counts.get(top_norm, 0) + 1
            bot_counts[bot_norm] = bot_counts.get(bot_norm, 0) + 1
        thresh = max(2, int(len(pages_lines) * 0.6))
        for k, v in top_counts.items():
            if v >= thresh and len(k) <= 80:
                repeated_hf.add(k)
        for k, v in bot_counts.items():
            if v >= thresh and len(k) <= 80:
                repeated_hf.add(k)

    page_outputs: list[str] = []
    for p_idx, plines in enumerate(pages_lines):
        if repeated_hf and plines:
            filtered = []
            for i, ln in enumerate(plines):
                norm = re.sub(r"\d+", "#", ln.text)
                if (i == 0 or i == len(plines) - 1) and norm in repeated_hf:
                    continue
                if i == len(plines) - 1 and re.fullmatch(r"[-–—]?\s*\d+\s*[-–—]?", ln.text):
                    continue
                filtered.append(ln)
            plines = filtered

        # Collect (y_pos, markdown_block) tuples so images interleave in reading order
        positioned_blocks: list[tuple[float, str]] = []
        para_buf: list[str] = []
        para_y: float = 0.0
        prev_line: VisualLine | None = None

        def flush_para() -> None:
            if para_buf:
                merged = ""
                for piece in para_buf:
                    merged = smart_join_text(merged, piece)
                positioned_blocks.append((para_y, merged))
                para_buf.clear()

        i = 0
        while i < len(plines):
            ln = plines[i]

            if preserve_tables:
                table_md, next_i = _detect_table_block(plines, i)
                if table_md is not None:
                    flush_para()
                    positioned_blocks.append((ln.y, table_md))
                    prev_line = None
                    i = next_i
                    continue

            ratio = ln.font_size / max(body_size, 1.0)
            is_short = len(ln.text) <= 120
            heading_level = 0
            if is_short and not _BULLET_RE.match(ln.text):
                if ratio >= 1.55 or (len(heading_tiers) >= 2 and abs(ln.font_size - heading_tiers[0]) <= 0.8 and ratio >= 1.35):
                    heading_level = 1
                elif ratio >= 1.28 or (len(heading_tiers) >= 2 and abs(ln.font_size - heading_tiers[1]) <= 0.8 and ratio >= 1.18):
                    heading_level = 2
                elif ratio >= 1.15 or (ln.is_bold and ratio >= 1.06 and len(ln.text) <= 70):
                    # Avoid promoting mid-sentence wrapped lines to H3
                    if not re.search(r"(?:,|;|\b(?:to|or|and|of|in|the|for|with|that|as))$", ln.text, re.I):
                        heading_level = 3

            if heading_level > 0:
                flush_para()
                positioned_blocks.append((ln.y, f"{'#' * heading_level} {ln.text}"))
                prev_line = None
                i += 1
                continue

            bm = _BULLET_RE.match(ln.text)
            if bm:
                flush_para()
                positioned_blocks.append((ln.y, f"- {bm.group(1).strip()}"))
                prev_line = ln
                i += 1
                continue

            om = _ORDERED_RE.match(ln.text)
            if om:
                flush_para()
                positioned_blocks.append((ln.y, f"{om.group(1)}. {om.group(2).strip()}"))
                prev_line = ln
                i += 1
                continue

            if prev_line is not None:
                vgap = prev_line.y - ln.y
                if ln.col_id != prev_line.col_id or vgap > prev_line.font_size * 1.75 or vgap < -prev_line.font_size * 1.5:
                    flush_para()
            if not para_buf:
                para_y = ln.y
            para_buf.append(ln.text)
            prev_line = ln
            i += 1

        flush_para()

        # Interleave extracted vector tables and images without breaking multi-column reading order
        p_imgs = pages_images[p_idx] if pages_images and p_idx < len(pages_images) else []
        p_tbls = pages_tables[p_idx] if pages_tables and p_idx < len(pages_tables) else []
        has_multi_col = any(ln.col_id in (1, 2) for ln in plines)
        if not has_multi_col:
            for tbl in p_tbls:
                positioned_blocks.append((tbl.y, tbl.markdown))
            for img in p_imgs:
                positioned_blocks.append((img.y, img.markdown))
            positioned_blocks.sort(key=lambda pair: -pair[0])
            blocks = [blk for _, blk in positioned_blocks if blk]
        else:
            blocks = [blk for _, blk in positioned_blocks if blk]
            for tbl in sorted(p_tbls, key=lambda tb: -tb.y):
                if tbl.markdown:
                    blocks.append(tbl.markdown)
            for img in sorted(p_imgs, key=lambda im: -im.y):
                if img.markdown:
                    blocks.append(img.markdown)
        if blocks:
            page_outputs.append("\n\n".join(blocks))

    sep = "\n\n---\n\n" if include_page_breaks else "\n\n"
    return sep.join(page_outputs)
