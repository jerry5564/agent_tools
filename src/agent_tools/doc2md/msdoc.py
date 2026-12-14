"""Pure-Python MS-DOC (Word 97-2003 binary) + RTF + HTML fallback parser."""

from __future__ import annotations

import html
import re
import struct
from html.parser import HTMLParser
from typing import Any

from ..common import format_markdown_table
from .cfb import CompoundFile


def parse_msdoc_binary(raw: bytes) -> tuple[str, dict[str, Any], list[str]]:
    """Parse a Word 97-2003 (.doc) OLE2 binary file into structured Markdown."""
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

    if w_ident != 0xA5EC:
        warnings.append(f"Unexpected Word FIB signature 0x{w_ident:04X}; attempting best-effort parse.")

    f_encrypted = bool(flags & 0x0100)
    f_which_tbl_stm = bool(flags & 0x0200)
    if f_encrypted:
        raise ValueError("Encrypted/password-protected .doc files cannot be decrypted without the password.")

    table_name = "1Table" if f_which_tbl_stm else "0Table"
    if not cfb.has_stream(table_name):
        alt = "0Table" if table_name == "1Table" else "1Table"
        if cfb.has_stream(alt):
            table_name = alt
        else:
            raise ValueError(f"Missing table stream ({table_name}) in .doc file.")

    table_stm = cfb.read_stream(table_name)

    # FibRgLw97 starts at 0x0040; ccpText is at offset 0x004C
    ccp_text = struct.unpack_from("<I", word_doc, 0x004C)[0]
    meta["n_fib"] = n_fib
    meta["table_stream"] = table_name

    # FibRgFcLcb97: fcClx at 0x01A2, lcbClx at 0x01A6
    fc_clx = struct.unpack_from("<I", word_doc, 0x01A2)[0]
    lcb_clx = struct.unpack_from("<I", word_doc, 0x01A6)[0]

    if fc_clx + lcb_clx > len(table_stm) or lcb_clx == 0:
        raise ValueError("Invalid Clx offset/length in Word FIB.")

    clx = table_stm[fc_clx : fc_clx + lcb_clx]
    full_text = _extract_text_from_clx(word_doc, clx)

    # Main document body is the first ccp_text characters
    main_text = full_text[:ccp_text] if ccp_text > 0 else full_text

    # Optional: extract paragraph outline levels from PlcfbtePapx if readable
    papx_heading_cps = _extract_heading_offsets_best_effort(word_doc, table_stm)

    md = _word_text_to_markdown(main_text, papx_heading_cps)
    return md, meta, warnings


def _extract_text_from_clx(word_doc: bytes, clx: bytes) -> str:
    """Decode the MS-DOC Piece Table (PlcPcd inside Clx) into a Unicode string."""
    pos = 0
    n = len(clx)

    # Skip zero or more Prc structures (clxt == 0x01)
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

    # PlcPcd has (k+1) 4-byte CPs followed by k 8-byte PCDs: 4*(k+1) + 8*k = lcb => k = (lcb - 4) // 12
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


def _extract_heading_offsets_best_effort(word_doc: bytes, table_stm: bytes) -> dict[int, int]:
    """Best-effort extraction of built-in Heading 1..6 style IDs (istd 1..6) from Papx FKP pages.

    Returns a mapping of WordDocument byte offset -> heading level (1..6).
    """
    # FibRgFcLcb97: fcPlcfBtePapx at 0x0102, lcbPlcfBtePapx at 0x0106
    if len(word_doc) < 0x010A:
        return {}
    fc_papx = struct.unpack_from("<I", word_doc, 0x0102)[0]
    lcb_papx = struct.unpack_from("<I", word_doc, 0x0106)[0]
    if lcb_papx < 8 or fc_papx + lcb_papx > len(table_stm):
        return {}

    plc = table_stm[fc_papx : fc_papx + lcb_papx]
    # PlcfbtePapx: (n+1) 4-byte FCs + n 4-byte PnBtePapx => 8*n + 4 = lcb
    n = (len(plc) - 4) // 8
    if n <= 0:
        return {}

    headings: dict[int, int] = {}
    pn_base = (n + 1) * 4
    for i in range(n):
        pn = struct.unpack_from("<I", plc, pn_base + i * 4)[0] & 0x003FFFFF
        page_off = pn * 512
        if page_off + 512 > len(word_doc):
            continue
        fkp = word_doc[page_off : page_off + 512]
        crun = fkp[511]
        if crun == 0 or (crun + 1) * 4 + crun * 13 > 511:
            continue
        rgfc = struct.unpack_from(f"<{crun + 1}I", fkp, 0)
        bx_base = (crun + 1) * 4
        for r in range(crun):
            b_offset = fkp[bx_base + r * 13]
            if b_offset == 0:
                continue
            papx_off = b_offset * 2
            if papx_off + 4 >= 512:
                continue
            cb = fkp[papx_off]
            if cb == 0:
                istd = struct.unpack_from("<H", fkp, papx_off + 2)[0]
            else:
                istd = struct.unpack_from("<H", fkp, papx_off + 1)[0]
            # Built-in Word Heading 1..6 always have istd == 1..6
            if 1 <= istd <= 6:
                headings[rgfc[r]] = istd
    return headings


def _resolve_word_fields(text: str) -> str:
    """Resolve Word inline fields: \\x13 <instruction> \\x14 <display> \\x15."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\x13":
            # Find matching \x15 handling nested fields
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
                display = _resolve_word_fields(text[sep_idx + 1 : j]).strip()
                m = re.search(r'HYPERLINK\s+"([^"]+)"', instr, re.I)
                if m and display:
                    out.append(f"[{display}]({m.group(1)})")
                elif display:
                    out.append(display)
            i = j + 1
        elif ch in ("\x14", "\x15", "\x01", "\x08", "\x05"):
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


_BULLET_PREFIX_RE = re.compile(r"^(?:[•●▪■◦‣–—\-*])\s+(.*)$")
_ORDERED_PREFIX_RE = re.compile(r"^(\d+)[.)、]\s+(.*)$")
_CN_HEADING_RE = re.compile(r"^(?:第[一二三四五六七八九十百0-9]+[章节部分篇]|[一二三四五六七八九十]+、)\s*.+$")


def _word_text_to_markdown(raw_text: str, _papx_headings: dict[int, int]) -> str:
    """Convert raw MS-DOC body text with control characters into clean Markdown."""
    cleaned = _resolve_word_fields(raw_text)
    cleaned = cleaned.replace("\x0b", "\n").replace("\x0c", "\n")

    # Split into paragraphs by \r (0x0D), while recognizing table cells/rows marked by \x07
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

    # Process token stream by splitting on \r and \x07 while preserving separators
    tokens = re.split(r"([\r\x07])", cleaned)
    buf = ""
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "\x07":
            cell_txt = buf.strip()
            buf = ""
            if not cell_txt and not current_cell_parts and current_row:
                # Double \x07 marks end of a table row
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
                # Inside a table cell (multi-paragraph cell) or right after a table?
                # Peek ahead: if next separator is \x07, this is a multi-paragraph cell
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

    return "\n\n".join(b for b in blocks if b)


def _format_doc_paragraph(para: str) -> str:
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
# RTF fallback (many enterprise .doc files are actually RTF saved as .doc)
# ---------------------------------------------------------------------------

_RTF_DESTINATIONS_TO_SKIP = frozenset(
    {
        "fonttbl",
        "colortbl",
        "stylesheet",
        "info",
        "pict",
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


def parse_rtf_to_markdown(raw: bytes) -> tuple[str, dict[str, Any], list[str]]:
    """Pure-Python RTF parser for RTF documents saved with a .doc extension."""
    text = raw.decode("latin1", errors="replace")
    out: list[str] = []
    stack: list[tuple[int, bool]] = []  # (uc_skip, ignorable)
    uc_skip = 1
    ignorable = False

    i = 0
    n = len(text)
    hex_buf = bytearray()

    def flush_hex() -> None:
        if hex_buf:
            # Try GB18030 for CJK RTF first if high bytes present, else cp1252
            try:
                out.append(hex_buf.decode("gb18030"))
            except UnicodeDecodeError:
                out.append(hex_buf.decode("cp1252", errors="replace"))
            hex_buf.clear()

    while i < n:
        ch = text[i]
        if ch == "{":
            flush_hex()
            stack.append((uc_skip, ignorable))
            i += 1
        elif ch == "}":
            flush_hex()
            if stack:
                uc_skip, ignorable = stack.pop()
            i += 1
        elif ch == "\\":
            i += 1
            if i >= n:
                break
            nxt = text[i]
            if nxt in ("\\", "{", "}"):
                flush_hex()
                if not ignorable:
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
                        if not ignorable:
                            hex_buf.append(val)
                    except ValueError:
                        pass
                    i += 3
                else:
                    i += 1
            elif nxt in ("\r", "\n"):
                flush_hex()
                if not ignorable:
                    out.append("\n\n")
                i += 1
            elif nxt == "~":
                flush_hex()
                if not ignorable:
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

                if word in _RTF_DESTINATIONS_TO_SKIP:
                    ignorable = True
                elif word == "uc" and param is not None:
                    uc_skip = max(0, param)
                elif word == "u" and param is not None:
                    if not ignorable:
                        codepoint = param if param >= 0 else param + 65536
                        out.append(chr(codepoint))
                    # Skip uc_skip fallback chars
                    skipped = 0
                    while skipped < uc_skip and i < n:
                        if text[i] == "\\" and i + 1 < n and text[i + 1] == "'":
                            i += 4
                        else:
                            i += 1
                        skipped += 1
                elif not ignorable:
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
            flush_hex()
            if not ignorable:
                out.append(ch)
            i += 1

    flush_hex()
    md = "".join(out)
    return md, {"detected_container": "rtf"}, ["Input .doc file is actually RTF format; parsed with built-in RTF engine."]


# ---------------------------------------------------------------------------
# HTML fallback (Word/WPS often exports HTML with a .doc extension)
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
        if t in ("style", "script", "head"):
            self._skip += 1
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


def parse_html_doc_to_markdown(raw: bytes) -> tuple[str, dict[str, Any], list[str]]:
    """Parse HTML-disguised .doc files."""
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
    )
