"""Pure-Python MS-DOC (Word 97-2003 binary) + RTF + HTML fallback parser with image extraction."""

from __future__ import annotations

import html
import re
import struct
from html.parser import HTMLParser
from typing import Any

from ..common import ConvertOptions, format_markdown_table
from ..images import ImageCollector, carve_images_from_binary
from .cfb import CompoundFile


def parse_msdoc_binary(
    raw: bytes,
    options: ConvertOptions | None = None,
) -> tuple[str, dict[str, Any], list[str], list[str]]:
    """Parse a Word 97-2003 (.doc) OLE2 binary file into structured Markdown + extracted images."""
    opts = options or ConvertOptions()
    warnings: list[str] = []
    meta: dict[str, Any] = {}

    cfb = CompoundFile(raw)
    if not cfb.has_stream("WordDocument"):
        raise ValueError("OLE2 file does not contain a 'WordDocument' stream.")

    word_doc = cfb.read_stream("WordDocument")
    if len(word_doc) < 0x1AA:
        raise ValueError("WordDocument stream is too short to contain a valid FIB.")

    w_ident = struct.unpack_from("<H", word_doc, 0x00)[0]
    n_fib = struct.unpack_from("<H", word_doc, 0x02)[0]
    flags = struct.unpack_from("<H", word_doc, 0x0A)[0]

    f_encrypted = bool(flags & 0x0100)
    f_which_tbl_stm = bool(flags & 0x0200)
    f_complex = bool(flags & 0x0004)
    if f_encrypted:
        raise ValueError("Encrypted/password-protected .doc files cannot be decrypted without the password.")

    meta["n_fib"] = n_fib
    main_text = ""

    # Word 6.0 / Word 95 (nFib < 0x00C1 or wIdent == 0xA5DC): no 0Table/1Table stream
    if w_ident == 0xA5DC or n_fib < 0x00C1:
        meta["word_version"] = "Word6/95"
        fc_min = struct.unpack_from("<I", word_doc, 0x0018)[0]
        fc_mac = struct.unpack_from("<I", word_doc, 0x001C)[0]
        ccp_text = struct.unpack_from("<I", word_doc, 0x0034)[0]
        if f_complex and len(word_doc) >= 0x0168:
            fc_clx = struct.unpack_from("<I", word_doc, 0x0160)[0]
            lcb_clx = struct.unpack_from("<I", word_doc, 0x0164)[0]
            if lcb_clx > 0 and fc_clx + lcb_clx <= len(word_doc):
                try:
                    full_text = _extract_text_from_clx(word_doc, word_doc[fc_clx : fc_clx + lcb_clx], word6=True)
                    main_text = full_text[:ccp_text] if ccp_text > 0 else full_text
                except ValueError:
                    main_text = ""
        if not main_text and 0 < fc_min < fc_mac <= len(word_doc):
            raw_txt = word_doc[fc_min:fc_mac]
            main_text = raw_txt.decode("cp1252", errors="replace")
            if ccp_text > 0 and len(main_text) > ccp_text:
                main_text = main_text[:ccp_text]
    else:
        if w_ident != 0xA5EC:
            warnings.append(f"Unexpected Word FIB signature 0x{w_ident:04X}; attempting best-effort parse.")

        table_name = "1Table" if f_which_tbl_stm else "0Table"
        if not cfb.has_stream(table_name):
            alt = "0Table" if table_name == "1Table" else "1Table"
            if cfb.has_stream(alt):
                table_name = alt
            else:
                table_name = ""

        ccp_text = struct.unpack_from("<I", word_doc, 0x004C)[0]
        meta["table_stream"] = table_name

        if table_name:
            table_stm = cfb.read_stream(table_name)
            fc_clx = struct.unpack_from("<I", word_doc, 0x01A2)[0]
            lcb_clx = struct.unpack_from("<I", word_doc, 0x01A6)[0]
            if lcb_clx > 0 and fc_clx + lcb_clx <= len(table_stm):
                clx = table_stm[fc_clx : fc_clx + lcb_clx]
                try:
                    full_text = _extract_text_from_clx(word_doc, clx, word6=False)
                    main_text = full_text[:ccp_text] if ccp_text > 0 else full_text
                except ValueError:
                    main_text = ""

        # Fallback: direct fcMin..fcMac slice from WordDocument if Clx was absent or non-standard
        if not main_text:
            fc_min = struct.unpack_from("<I", word_doc, 0x0018)[0]
            fc_mac = struct.unpack_from("<I", word_doc, 0x001C)[0]
            if 0 < fc_min < fc_mac <= len(word_doc):
                raw_slice = word_doc[fc_min:fc_mac]
                # Heuristic: UTF-16LE has many zero high-bytes for ASCII text
                null_ratio = raw_slice[1::2].count(0) / max(1, len(raw_slice) // 2)
                if len(raw_slice) >= 4 and null_ratio > 0.35:
                    main_text = raw_slice.decode("utf-16-le", errors="replace")
                else:
                    main_text = raw_slice.decode("cp1252", errors="replace")
                if ccp_text > 0 and len(main_text) > ccp_text:
                    main_text = main_text[:ccp_text]
                warnings.append("Used direct WordDocument fcMin..fcMac fallback (non-standard Clx).")

    # Extract embedded PNG/JPEG images from Data / WordDocument / Pictures streams
    collector = ImageCollector(opts, prefix="doc_img")
    carved: list[tuple[bytes, str, str]] = []
    for stm_name in ("Data", "Pictures", "WordDocument"):
        if cfb.has_stream(stm_name):
            stm_bytes = cfb.read_stream(stm_name)
            carved.extend(carve_images_from_binary(stm_bytes))

    image_mds: list[str] = []
    for img_bytes, ext, mime in carved:
        md_ref = collector.add_image(img_bytes, ext=ext, mime=mime)
        if md_ref and md_ref not in image_mds:
            image_mds.append(md_ref)

    md = _word_text_to_markdown(main_text, image_mds)
    return md, meta, warnings, collector.saved_paths, collector.image_assets


def _extract_text_from_clx(word_doc: bytes, clx: bytes, *, word6: bool = False) -> str:
    pos = 0
    n = len(clx)

    while pos < n and clx[pos] == 0x01:
        if pos + 3 > n:
            break
        cb_grpprl = struct.unpack_from("<H", clx, pos + 1)[0]
        pos += 3 + cb_grpprl

    if pos >= n or clx[pos] != 0x02:
        raise ValueError("Piece table marker (Pcdt, 0x02) not found in Clx.")

    lcb = struct.unpack_from("<I", clx, pos + 1)[0]
    plc_pcd = clx[pos + 5 : pos + 5 + lcb]
    if len(plc_pcd) < 16:
        return ""

    num_pieces = (len(plc_pcd) - 4) // 12
    if num_pieces <= 0:
        return ""

    cps = struct.unpack_from(f"<{num_pieces + 1}I", plc_pcd, 0)
    pcd_base = (num_pieces + 1) * 4

    pieces: list[str] = []
    for i in range(num_pieces):
        char_count = cps[i + 1] - cps[i]
        if char_count <= 0:
            continue
        pcd_off = pcd_base + i * 8
        fc_compressed = struct.unpack_from("<I", plc_pcd, pcd_off + 2)[0]
        if word6:
            raw_slice = word_doc[fc_compressed : fc_compressed + char_count]
            pieces.append(raw_slice.decode("cp1252", errors="replace"))
        else:
            is_compressed = bool(fc_compressed & 0x40000000)
            fc = fc_compressed & 0x3FFFFFFF
            if is_compressed:
                byte_off = fc // 2
                raw_slice = word_doc[byte_off : byte_off + char_count]
                pieces.append(raw_slice.decode("cp1252", errors="replace"))
            else:
                byte_off = fc
                raw_slice = word_doc[byte_off : byte_off + char_count * 2]
                pieces.append(raw_slice.decode("utf-16-le", errors="replace"))

    return "".join(pieces)


def _resolve_word_fields(text: str, image_queue: list[str]) -> str:
    """Resolve Word inline fields and substitute inline image anchors (\\x01 / \\x08)."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\x13":
            depth = 1
            sep_idx = -1
            j = i + 1
            while j < n and depth > 0:
                if text[j] == "\x13":
                    depth += 1
                elif text[j] == "\x15":
                    depth -= 1
                    if depth == 0:
                        break
                elif text[j] == "\x14" and depth == 1 and sep_idx == -1:
                    sep_idx = j
                j += 1
            if sep_idx != -1 and j < n:
                instr = text[i + 1 : sep_idx].strip()
                display = _resolve_word_fields(text[sep_idx + 1 : j], image_queue).strip()
                m = re.search(r'HYPERLINK\s+"([^"]+)"', instr, re.I)
                if m and display:
                    out.append(f"[{display}]({m.group(1)})")
                elif display:
                    out.append(display)
            i = j + 1
        elif ch in ("\x01", "\x08"):
            if image_queue:
                out.append(f"\r{image_queue.pop(0)}\r")
            i += 1
        elif ch in ("\x14", "\x15", "\x05"):
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


_BULLET_PREFIX_RE = re.compile(r"^(?:[•●▪■◦‣–—\-*])\s+(.*)$")
_ORDERED_PREFIX_RE = re.compile(r"^(\d+)[.)、]\s+(.*)$")
_CN_HEADING_RE = re.compile(r"^(?:第[一二三四五六七八九十百0-9]+[章节節部分篇]|[一二三四五六七八九十]+、)\s*.+$")


def _word_text_to_markdown(raw_text: str, image_mds: list[str]) -> str:
    remaining_images = list(image_mds)
    cleaned = _resolve_word_fields(raw_text, remaining_images)
    cleaned = cleaned.replace("\x0b", "\n").replace("\x0c", "\n")

    blocks: list[str] = []
    table_rows: list[list[str]] = []
    current_row: list[str] = []
    current_cell_parts: list[str] = []

    def flush_table() -> None:
        nonlocal table_rows, current_row, current_cell_parts
        if current_cell_parts:
            current_row.append("\n".join(current_cell_parts))
            current_cell_parts = []
        if current_row:
            table_rows.append(current_row)
            current_row = []
        if table_rows:
            tbl_md = format_markdown_table(table_rows)
            if tbl_md:
                blocks.append(tbl_md)
            table_rows = []

    tokens = re.split(r"([\r\x07])", cleaned)
    buf = ""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "\x07":
            cell_txt = buf.strip()
            buf = ""
            nxt_text = tokens[i + 1].strip() if i + 1 < len(tokens) else ""
            nxt_sep = tokens[i + 2] if i + 2 < len(tokens) else ""
            if not cell_txt and not current_cell_parts and current_row:
                if nxt_sep == "\x07" and not nxt_text:
                    # Empty table cell followed by another \x07 (row-end or another empty cell)
                    current_row.append("")
                else:
                    table_rows.append(current_row)
                    current_row = []
            else:
                if cell_txt:
                    current_cell_parts.append(cell_txt)
                current_row.append("\n".join(current_cell_parts))
                current_cell_parts = []
        elif tok == "\r":
            para = buf.strip()
            buf = ""
            if current_row or table_rows or current_cell_parts:
                nxt_sep = tokens[i + 2] if i + 2 < len(tokens) else ""
                if nxt_sep == "\x07":
                    if para:
                        current_cell_parts.append(para)
                else:
                    flush_table()
                    if para:
                        blocks.append(_format_doc_paragraph(para))
            else:
                if para:
                    blocks.append(_format_doc_paragraph(para))
        else:
            buf += tok
        i += 1

    if buf.strip():
        flush_table()
        blocks.append(_format_doc_paragraph(buf.strip()))
    else:
        flush_table()

    # Append any floating/unanchored images that were not matched to \x01/\x08 markers
    for img_md in remaining_images:
        blocks.append(img_md)

    return "\n\n".join(b for b in blocks if b)


def _format_doc_paragraph(para: str) -> str:
    if para.startswith("![") and "](" in para:
        return para
    bm = _BULLET_PREFIX_RE.match(para)
    if bm:
        return f"- {bm.group(1).strip()}"
    om = _ORDERED_PREFIX_RE.match(para)
    if om:
        return f"{om.group(1)}. {om.group(2).strip()}"
    if len(para) <= 60 and _CN_HEADING_RE.match(para):
        return f"## {para}"
    return para


# ---------------------------------------------------------------------------
# RTF fallback (with \pict embedded PNG/JPEG extraction)
# ---------------------------------------------------------------------------

_RTF_DESTINATIONS_TO_SKIP = frozenset(
    {
        "fonttbl",
        "colortbl",
        "stylesheet",
        "info",
        "object",
        "header",
        "footer",
        "headerl",
        "headerr",
        "headerf",
        "footerl",
        "footerr",
        "footerf",
        "listtable",
        "listoverridetable",
        "rsidtbl",
        "generator",
        "themedata",
        "colorschememapping",
        "latentstyles",
        "datastore",
    }
)


def parse_rtf_to_markdown(
    raw: bytes,
    options: ConvertOptions | None = None,
) -> tuple[str, dict[str, Any], list[str], list[str]]:
    """Pure-Python RTF parser with embedded \\pict PNG/JPEG extraction."""
    opts = options or ConvertOptions()
    collector = ImageCollector(opts, prefix="rtf_img")
    text = raw.decode("latin1", errors="replace")
    out: list[str] = []
    stack: list[tuple[int, bool, bool, str | None]] = []
    uc_skip = 1
    ignorable = False
    in_pict = False
    pict_fmt: str | None = None
    pict_hex: list[str] = []

    i = 0
    n = len(text)
    hex_buf = bytearray()

    def flush_hex() -> None:
        if hex_buf:
            try:
                out.append(hex_buf.decode("gb18030"))
            except UnicodeDecodeError:
                out.append(hex_buf.decode("cp1252", errors="replace"))
            hex_buf.clear()

    while i < n:
        ch = text[i]
        if ch == "{":
            flush_hex()
            stack.append((uc_skip, ignorable, in_pict, pict_fmt))
            i += 1
        elif ch == "}":
            flush_hex()
            if in_pict and pict_hex:
                hstr = "".join(pict_hex)
                if len(hstr) >= 16:
                    if len(hstr) % 2 == 1:
                        hstr = hstr[:-1]
                    try:
                        img_bytes = bytes.fromhex(hstr)
                        md_ref = collector.add_image(img_bytes)
                        if md_ref:
                            out.append(f"\n\n{md_ref}\n\n")
                    except ValueError:
                        pass
                pict_hex.clear()
            if stack:
                uc_skip, ignorable, in_pict, pict_fmt = stack.pop()
            i += 1
        elif ch == "\\":
            i += 1
            if i >= n:
                break
            nxt = text[i]
            if nxt in ("\\", "{", "}"):
                flush_hex()
                if not ignorable and not in_pict:
                    out.append(nxt)
                i += 1
            elif nxt == "*":
                ignorable = True
                i += 1
            elif nxt == "'":
                if i + 2 < n:
                    hx = text[i + 1 : i + 3]
                    try:
                        val = int(hx, 16)
                        if not ignorable and not in_pict:
                            hex_buf.append(val)
                    except ValueError:
                        pass
                    i += 3
                else:
                    i += 1
            elif nxt in ("\r", "\n"):
                flush_hex()
                if not ignorable and not in_pict:
                    out.append("\n\n")
                i += 1
            elif nxt == "~":
                flush_hex()
                if not ignorable and not in_pict:
                    out.append(" ")
                i += 1
            elif nxt.isalpha():
                flush_hex()
                start = i
                while i < n and text[i].isalpha():
                    i += 1
                word = text[start:i]
                param_start = i
                if i < n and text[i] == "-":
                    i += 1
                while i < n and text[i].isdigit():
                    i += 1
                param_str = text[param_start:i]
                param = int(param_str) if param_str and param_str != "-" else None
                if i < n and text[i] == " ":
                    i += 1

                if word == "pict":
                    in_pict = True
                    ignorable = False
                    pict_fmt = None
                    pict_hex.clear()
                elif in_pict and word in ("pngblip", "jpegblip"):
                    pict_fmt = word
                elif word in _RTF_DESTINATIONS_TO_SKIP:
                    ignorable = True
                elif word == "uc" and param is not None:
                    uc_skip = max(0, param)
                elif word == "u" and param is not None:
                    if not ignorable and not in_pict:
                        codepoint = param if param >= 0 else param + 65536
                        out.append(chr(codepoint))
                    skipped = 0
                    while skipped < uc_skip and i < n:
                        if text[i] == "\\" and i + 1 < n and text[i + 1] == "'":
                            i += 4
                        else:
                            i += 1
                        skipped += 1
                elif not ignorable and not in_pict:
                    if word in ("par", "line"):
                        out.append("\n\n" if word == "par" else "\n")
                    elif word == "tab":
                        out.append("\t")
                    elif word == "cell":
                        out.append(" | ")
                    elif word == "row":
                        out.append("\n")
            else:
                i += 1
        elif ch in ("\r", "\n"):
            i += 1
        else:
            if in_pict:
                if pict_fmt in ("pngblip", "jpegblip") and ch in "0123456789abcdefABCDEF":
                    pict_hex.append(ch)
            else:
                flush_hex()
                if not ignorable:
                    out.append(ch)
            i += 1

    flush_hex()
    md = "".join(out)
    return (
        md,
        {"detected_container": "rtf"},
        ["Input .doc file is actually RTF format; parsed with built-in RTF engine."],
        collector.saved_paths,
        collector.image_assets,
    )


# ---------------------------------------------------------------------------
# HTML fallback
# ---------------------------------------------------------------------------

class _SimpleHtmlToMd(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.blocks: list[str] = []
        self._buf: list[str] = []
        self._skip = 0
        self._in_table = False
        self._table: list[list[str]] = []
        self._row: list[str] = []
        self._cell: list[str] = []

    def _flush_buf(self, prefix: str = "") -> None:
        txt = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._buf.clear()
        if txt:
            self.blocks.append(f"{prefix}{txt}")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attr_map = dict(attrs)
        if t in ("style", "script", "head"):
            self._skip += 1
        elif t == "img":
            src = (attr_map.get("src") or "").strip()
            alt = (attr_map.get("alt") or "image").strip()
            if src:
                self._buf.append(f"![{alt}]({src})")
        elif t == "table":
            self._flush_buf()
            self._in_table = True
            self._table = []
        elif t == "tr" and self._in_table:
            self._row = []
        elif t in ("td", "th") and self._in_table:
            self._cell = []
        elif t == "br":
            (self._cell if self._in_table else self._buf).append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in ("style", "script", "head"):
            self._skip = max(0, self._skip - 1)
        elif t in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._flush_buf("#" * int(t[1]) + " ")
        elif t == "li":
            self._flush_buf("- ")
        elif t in ("p", "div"):
            if not self._in_table:
                self._flush_buf()
        elif t in ("td", "th") and self._in_table:
            self._row.append(re.sub(r"\s+", " ", "".join(self._cell)).strip())
            self._cell = []
        elif t == "tr" and self._in_table:
            if any(self._row):
                self._table.append(self._row)
            self._row = []
        elif t == "table" and self._in_table:
            self._in_table = False
            if self._table:
                self.blocks.append(format_markdown_table(self._table))

    def handle_data(self, data: str) -> None:
        if self._skip > 0:
            return
        if self._in_table:
            self._cell.append(html.unescape(data))
        else:
            self._buf.append(html.unescape(data))


def parse_html_doc_to_markdown(raw: bytes, options: ConvertOptions | None = None) -> tuple[str, dict[str, Any], list[str], list[str]]:
    for enc in ("utf-8", "gb18030", "latin1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("utf-8", errors="replace")

    parser = _SimpleHtmlToMd()
    parser.feed(text)
    parser._flush_buf()
    return (
        "\n\n".join(parser.blocks),
        {"detected_container": "html"},
        ["Input .doc file is actually HTML format; parsed with built-in HTML fallback."],
        [],
        [],
    )
