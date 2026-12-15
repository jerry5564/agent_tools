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
                                if float(item) < -220 and buf_parts and not buf_parts[-1].endswith(" "):
                                    last_ch = buf_parts[-1][-1] if buf_parts[-1] else ""
                                    if not is_cjk_char(last_ch):
                                        buf_parts.append(" ")
                                extra_shift += shift
                    if buf_parts:
                        emit_decoded("".join(buf_parts), extra_shift, raw_bytes=bytes(raw_buf))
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
                space_thresh = max(4.2, min_fs * 0.48) if cjk_adj else max(1.8, min_fs * 0.24)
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
    while idx < len(lines):
        if lines[idx].col_id != lines[idx - 1].col_id:
            break
        prev_y = lines[idx - 1].y
        cur_y = lines[idx].y
        if (prev_y - cur_y) > lines[idx - 1].font_size * 3.0:
            break
        cells = _split_line_into_cells(lines[idx])
        if len(cells) < 2:
            break
        table_rows_raw.append(cells)
        idx += 1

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
    for row_idx in range(start_idx, idx):
        ln_r = lines[row_idx]
        refined_cells = _split_line_into_cells(ln_r, min_gap=max(10.0, ln_r.font_size * 0.95))
        cols = [""] * len(anchors)
        for x, txt in refined_cells:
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
    include_page_breaks: bool = False,
    strip_headers_footers: bool = True,
    preserve_tables: bool = True,
) -> str:
    """Convert extracted VisualLines and ImageAnchors across all pages into structured Markdown."""
    all_sizes = [ln.font_size for page in pages_lines for ln in page if len(ln.text) >= 4]
    body_size = statistics.median(all_sizes) if all_sizes else 12.0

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
                if ratio >= 1.65:
                    heading_level = 1
                elif ratio >= 1.35:
                    heading_level = 2
                elif ratio >= 1.22 or (ln.is_bold and ratio >= 1.06 and len(ln.text) <= 70):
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

        # Interleave extracted images without breaking multi-column reading order
        p_imgs = pages_images[p_idx] if pages_images and p_idx < len(pages_images) else []
        has_multi_col = any(ln.col_id in (1, 2) for ln in plines)
        if not has_multi_col:
            for img in p_imgs:
                positioned_blocks.append((img.y, img.markdown))
            positioned_blocks.sort(key=lambda pair: -pair[0])
            blocks = [blk for _, blk in positioned_blocks if blk]
        else:
            blocks = [blk for _, blk in positioned_blocks if blk]
            for img in sorted(p_imgs, key=lambda im: -im.y):
                if img.markdown:
                    blocks.append(img.markdown)
        if blocks:
            page_outputs.append("\n\n".join(blocks))

    sep = "\n\n---\n\n" if include_page_breaks else "\n\n"
    return sep.join(page_outputs)
