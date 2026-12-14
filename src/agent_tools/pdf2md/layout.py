"""Pure-Python PDF content stream interpreter and layout-to-Markdown engine."""

from __future__ import annotations

import math
import re
import statistics
from dataclasses import dataclass
from typing import Any

from ..common import format_markdown_table, is_cjk_char, smart_join_text
from .cmap import FontDecoder
from .lexer import PdfDocument, PdfName, PdfParser, PdfStream

Matrix = tuple[float, float, float, float, float, float]
_IDENTITY: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mat_mul(m1: Matrix, m2: Matrix) -> Matrix:
    """Multiply two 2D affine PDF matrices (row-vector convention: [x y 1] * M)."""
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


def _estimate_text_width(text: str, eff_size: float, horiz_scale: float = 1.0) -> float:
    """Estimate rendered width of a Unicode string in PDF user-space points."""
    w = 0.0
    for ch in text:
        if is_cjk_char(ch):
            w += 0.96
        elif ch in "ilIjtf.,;:'!| ":
            w += 0.28
        elif ch in "mwMW@#%&":
            w += 0.72
        elif ch.isupper():
            w += 0.56
        else:
            w += 0.44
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
class VisualLine:
    y: float
    x: float
    font_size: float
    is_bold: bool
    is_italic: bool
    spans: list[TextSpan]
    text: str


def _parse_content_tokens(stream_bytes: bytes) -> list[Any]:
    """Tokenize a PDF content stream into operands and operator strings."""
    parser = PdfParser(stream_bytes, 0)
    tokens: list[Any] = []
    n = parser.n
    while parser.pos < n:
        parser.skip_ws_and_comments()
        if parser.pos >= n:
            break
        # Handle inline images BI ... ID ... EI gracefully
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


def extract_page_spans(
    doc: PdfDocument,
    page_dict: dict[str, Any],
) -> tuple[list[TextSpan], int]:
    """Extract positioned TextSpans and image count from a single PDF page."""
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
    image_count = 0
    raw_content = b"\n".join(streams)

    def run_stream(data: bytes, res: dict[str, Any], initial_ctm: Matrix, depth: int) -> None:
        nonlocal image_count
        if depth > 6 or not data:
            return
        fonts = _build_font_map(doc, res)
        xobjects = doc.resolve(res.get("XObject"))
        if not isinstance(xobjects, dict):
            xobjects = {}

        tokens = _parse_content_tokens(data)
        ctm: Matrix = initial_ctm
        ctm_stack: list[Matrix] = []

        in_text = False
        tm: Matrix = _IDENTITY
        tlm: Matrix = _IDENTITY
        leading = 0.0
        font_size = 12.0
        horiz_scale = 1.0
        current_font: FontDecoder | None = None

        operands: list[Any] = []

        def emit_decoded(decoded: str, extra_shift: float = 0.0) -> None:
            nonlocal tm
            if not decoded:
                return
            trm = _mat_mul(tm, ctm)
            x, y = trm[4], trm[5]
            scale_x = math.hypot(trm[0], trm[1])
            eff_size = scale_x * abs(font_size)
            if eff_size < 1.0:
                eff_size = abs(font_size) or 12.0
            est_w = _estimate_text_width(decoded, eff_size, horiz_scale) + extra_shift * max(scale_x, 1.0)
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
            adv = max(est_w, 0.0) / max(scale_x, 1e-6)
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
                    emit_decoded(decode_raw(operands[-1]))
            elif op == "'" and in_text and operands:
                tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, 0.0, -leading), tlm)
                tm = tlm
                if isinstance(operands[-1], bytes):
                    emit_decoded(decode_raw(operands[-1]))
            elif op == '"' and in_text and len(operands) >= 3:
                tlm = _mat_mul((1.0, 0.0, 0.0, 1.0, 0.0, -leading), tlm)
                tm = tlm
                if isinstance(operands[-1], bytes):
                    emit_decoded(decode_raw(operands[-1]))
            elif op == "TJ" and in_text and operands:
                arr = operands[-1]
                if isinstance(arr, list):
                    # Combine tight kerning runs into a single span anchored at true PDF x,y;
                    # split into a new span only on large column-like jumps (shift > 1.5 * font_size).
                    buf_parts: list[str] = []
                    extra_shift = 0.0
                    for item in arr:
                        if isinstance(item, bytes):
                            buf_parts.append(decode_raw(item))
                        elif isinstance(item, (int, float)):
                            shift = -float(item) / 1000.0 * abs(font_size) * horiz_scale
                            if shift > abs(font_size) * 1.5:
                                if buf_parts:
                                    emit_decoded("".join(buf_parts), extra_shift)
                                    buf_parts.clear()
                                    extra_shift = 0.0
                                tm = _mat_mul((1.0, 0.0, 0.0, 1.0, shift, 0.0), tm)
                            else:
                                if float(item) < -200 and buf_parts and not buf_parts[-1].endswith(" "):
                                    buf_parts.append(" ")
                                extra_shift += shift
                    if buf_parts:
                        emit_decoded("".join(buf_parts), extra_shift)
            elif op == "Do" and operands:
                xname = operands[-1]
                key = xname.value if isinstance(xname, PdfName) else str(xname)
                xobj = doc.resolve(xobjects.get(key))
                if isinstance(xobj, PdfStream):
                    sub = doc.resolve(xobj.dictionary.get("Subtype"))
                    sub_name = sub.value if isinstance(sub, PdfName) else str(sub or "")
                    if sub_name == "Image":
                        image_count += 1
                    elif sub_name == "Form":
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
    return spans, image_count


def group_spans_into_lines(spans: list[TextSpan]) -> list[VisualLine]:
    """Group positioned text spans into top-to-bottom visual lines."""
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
        merged_text = ""
        prev: TextSpan | None = None
        for sp in row:
            if prev is not None:
                gap = sp.x - prev.end_x
                space_thresh = max(1.8, min(prev.font_size, sp.font_size) * 0.22)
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
            )
        )
    return visual_lines


def _split_line_into_cells(line: VisualLine) -> list[tuple[float, str]]:
    """Split a VisualLine into column cells when spans have wide horizontal gaps."""
    if len(line.spans) < 2:
        return [(line.x, line.text)]
    cells: list[tuple[float, str]] = []
    cur_x = line.spans[0].x
    cur_text = line.spans[0].text
    prev = line.spans[0]
    for sp in line.spans[1:]:
        gap = sp.x - prev.end_x
        col_gap = max(18.0, line.font_size * 1.8)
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
    """Detect consecutive multi-column aligned lines and convert them into a Markdown table."""
    first_cells = _split_line_into_cells(lines[start_idx])
    if len(first_cells) < 2:
        return None, start_idx

    table_rows_raw: list[list[tuple[float, str]]] = [first_cells]
    idx = start_idx + 1
    while idx < len(lines):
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
    for row in table_rows_raw:
        cols = [""] * len(anchors)
        for x, txt in row:
            best_col = min(range(len(anchors)), key=lambda c: abs(anchors[c] - x))
            cols[best_col] = smart_join_text(cols[best_col], txt) if cols[best_col] else txt
        grid.append(cols)

    return format_markdown_table(grid), idx


_BULLET_RE = re.compile(r"^(?:[•●▪■◦‣–—\-*\uf0b7\uf0a7\uf076\uf0d8\uf0fc])\s+(.*)$")
_ORDERED_RE = re.compile(r"^(\d+)[.)、]\s+(.*)$")


def render_pages_to_markdown(
    pages_lines: list[list[VisualLine]],
    *,
    include_page_breaks: bool = False,
    strip_headers_footers: bool = True,
    preserve_tables: bool = True,
) -> str:
    """Convert extracted VisualLines across all pages into structured Markdown."""
    all_sizes = [ln.font_size for page in pages_lines for ln in page if len(ln.text) >= 4]
    body_size = statistics.median(all_sizes) if all_sizes else 12.0

    repeated_hf: set[str] = set()
    if strip_headers_footers and len(pages_lines) >= 3:
        top_counts: dict[str, int] = {}
        bot_counts: dict[str, int] = {}
        for plines in pages_lines:
            if not plines:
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
    for plines in pages_lines:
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

        blocks: list[str] = []
        para_buf: list[str] = []
        prev_line: VisualLine | None = None

        def flush_para() -> None:
            if para_buf:
                merged = ""
                for piece in para_buf:
                    merged = smart_join_text(merged, piece)
                blocks.append(merged)
                para_buf.clear()

        i = 0
        while i < len(plines):
            ln = plines[i]

            # 1. Try table detection
            if preserve_tables:
                table_md, next_i = _detect_table_block(plines, i)
                if table_md is not None:
                    flush_para()
                    blocks.append(table_md)
                    prev_line = None
                    i = next_i
                    continue

            # 2. Detect headings via relative font size
            ratio = ln.font_size / max(body_size, 1.0)
            is_short = len(ln.text) <= 120
            heading_level = 0
            if is_short and not _BULLET_RE.match(ln.text):
                if ratio >= 1.65:
                    heading_level = 1
                elif ratio >= 1.35:
                    heading_level = 2
                elif ratio >= 1.16 or (ln.is_bold and ratio >= 1.06 and len(ln.text) <= 70):
                    heading_level = 3

            if heading_level > 0:
                flush_para()
                blocks.append(f"{'#' * heading_level} {ln.text}")
                prev_line = None
                i += 1
                continue

            # 3. Detect bullet / numbered lists
            bm = _BULLET_RE.match(ln.text)
            if bm:
                flush_para()
                blocks.append(f"- {bm.group(1).strip()}")
                prev_line = ln
                i += 1
                continue

            om = _ORDERED_RE.match(ln.text)
            if om:
                flush_para()
                blocks.append(f"{om.group(1)}. {om.group(2).strip()}")
                prev_line = ln
                i += 1
                continue

            # 4. Paragraph continuation vs new paragraph
            if prev_line is not None:
                vgap = prev_line.y - ln.y
                if vgap > prev_line.font_size * 1.75:
                    flush_para()
            para_buf.append(ln.text)
            prev_line = ln
            i += 1

        flush_para()
        if blocks:
            page_outputs.append("\n\n".join(blocks))

    sep = "\n\n---\n\n" if include_page_breaks else "\n\n"
    return sep.join(page_outputs)
