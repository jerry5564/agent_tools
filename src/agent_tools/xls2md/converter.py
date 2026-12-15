"""Zero-dependency pure-Python legacy Excel (.xls, BIFF8/OLE2) to Markdown converter.

Reads OLE2 Compound Binary File ``Workbook`` / ``Book`` streams using ``CompoundFile``,
parses BIFF8 records (SST with CONTINUE boundary handling, BOUNDSHEET, DATEMODE, FORMAT,
XF, LABELSST, LABEL, NUMBER, RK, MULRK, BOOLERR, FORMULA + STRING, MERGEDCELLS), formats
Excel serial dates and percentages, and carves embedded PNG/JPEG images.
"""

from __future__ import annotations

import datetime as dt
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..common import (
    ConvertOptions,
    ConvertResult,
    clean_markdown,
    format_markdown_table,
    read_input_bytes,
)
from ..doc2md.cfb import CompoundFile
from ..images import ImageCollector, carve_images_from_binary

# Built-in Excel date/time and percentage format IDs
_BUILTIN_DATE_FMTS = frozenset({14, 15, 16, 17, 18, 19, 20, 21, 22, 45, 46, 47})
_BUILTIN_PCT_FMTS = frozenset({9, 10})
_ERR_MAP = {
    0x00: "#NULL!",
    0x07: "#DIV/0!",
    0x0F: "#VALUE!",
    0x17: "#REF!",
    0x1D: "#NAME?",
    0x24: "#NUM!",
    0x2A: "#N/A",
}


def _decode_rk(rk_val: int) -> float | int:
    """Decode a 32-bit BIFF8 RK compressed number."""
    is_div100 = bool(rk_val & 0x01)
    is_int = bool(rk_val & 0x02)
    if is_int:
        # Signed 30-bit integer (arithmetic right shift by 2)
        signed = rk_val - 0x100000000 if (rk_val & 0x80000000) else rk_val
        val: float | int = signed >> 2
    else:
        # Top 30 bits of an IEEE 754 64-bit float
        packed = struct.pack("<II", 0, rk_val & 0xFFFFFFFC)
        val = struct.unpack("<d", packed)[0]
    if is_div100:
        val = val / 100.0
    return val


def _is_date_format(fmt_id: int, custom_fmts: dict[int, str]) -> bool:
    if fmt_id in _BUILTIN_DATE_FMTS:
        return True
    fstr = custom_fmts.get(fmt_id, "")
    if not fstr:
        return False
    # Strip quoted literals and bracketed color/locale tokens
    cleaned = ""
    in_quote = False
    in_bracket = False
    for ch in fstr:
        if ch == '"':
            in_quote = not in_quote
        elif not in_quote and ch == "[":
            in_bracket = True
        elif not in_quote and ch == "]":
            in_bracket = False
        elif not in_quote and not in_bracket:
            cleaned += ch.lower()
    return any(tok in cleaned for tok in ("yy", "mm", "dd", "hh", "ss"))


def _is_pct_format(fmt_id: int, custom_fmts: dict[int, str]) -> bool:
    if fmt_id in _BUILTIN_PCT_FMTS:
        return True
    fstr = custom_fmts.get(fmt_id, "")
    return "%" in fstr


def _format_number(
    val: float | int,
    xf_idx: int,
    xf_formats: list[int],
    custom_fmts: dict[int, str],
    date_mode_1904: bool,
) -> str:
    fmt_id = xf_formats[xf_idx] if 0 <= xf_idx < len(xf_formats) else 0
    if _is_date_format(fmt_id, custom_fmts) and -1 < val < 2958466:
        try:
            base = dt.datetime(1904, 1, 1) if date_mode_1904 else dt.datetime(1899, 12, 30)
            days = int(val)
            frac = float(val) - days
            d = base + dt.timedelta(days=days, seconds=round(frac * 86400))
            if abs(frac) < 1e-6:
                return d.strftime("%Y-%m-%d")
            return d.strftime("%Y-%m-%d %H:%M:%S")
        except (OverflowError, ValueError):
            pass

    if _is_pct_format(fmt_id, custom_fmts):
        pct = float(val) * 100.0
        if abs(pct - round(pct)) < 1e-6:
            return f"{int(round(pct))}%"
        return f"{pct:.2f}%"

    if isinstance(val, int):
        return str(val)
    if abs(val - round(val)) < 1e-9 and abs(val) < 1e15:
        return str(int(round(val)))
    return f"{val:.10g}"


def _read_biff8_string(data: bytes, offset: int, len_bytes: int = 2) -> tuple[str, int]:
    """Read a standalone BIFF8 XLUnicodeString (1-byte or 2-byte character count)."""
    if offset + len_bytes + 1 > len(data):
        return "", len(data)
    if len_bytes == 1:
        cch = data[offset]
        pos = offset + 1
    else:
        cch = struct.unpack_from("<H", data, offset)[0]
        pos = offset + 2
    flags = data[pos]
    pos += 1
    is_utf16 = bool(flags & 0x01)
    has_ext = bool(flags & 0x04)
    has_rich = bool(flags & 0x08)

    rt_runs = 0
    if has_rich and pos + 2 <= len(data):
        rt_runs = struct.unpack_from("<H", data, pos)[0]
        pos += 2
    ext_len = 0
    if has_ext and pos + 4 <= len(data):
        ext_len = struct.unpack_from("<I", data, pos)[0]
        pos += 4

    byte_len = cch * 2 if is_utf16 else cch
    chunk = data[pos : pos + byte_len]
    pos += byte_len
    if is_utf16:
        text = chunk.decode("utf-16-le", errors="replace")
    else:
        text = chunk.decode("latin-1", errors="replace")
    pos += rt_runs * 4 + ext_len
    return text, pos


class _SstCursor:
    """Cursor across an SST record and its following CONTINUE records."""

    def __init__(self, chunks: list[bytes]) -> None:
        self.chunks = chunks
        self.ci = 0
        self.pos = 0

    def _advance_chunk(self) -> bool:
        while self.ci < len(self.chunks) and self.pos >= len(self.chunks[self.ci]):
            self.ci += 1
            self.pos = 0
        return self.ci < len(self.chunks)

    def read_bytes(self, n: int) -> bytes:
        out = bytearray()
        rem = n
        while rem > 0 and self._advance_chunk():
            cur = self.chunks[self.ci]
            avail = len(cur) - self.pos
            take = min(rem, avail)
            out.extend(cur[self.pos : self.pos + take])
            self.pos += take
            rem -= take
        return bytes(out)

    def skip_bytes(self, n: int) -> None:
        rem = n
        while rem > 0 and self._advance_chunk():
            cur = self.chunks[self.ci]
            avail = len(cur) - self.pos
            take = min(rem, avail)
            self.pos += take
            rem -= take

    def read_sst_string(self) -> str:
        hdr = self.read_bytes(3)
        if len(hdr) < 3:
            return ""
        cch, flags = struct.unpack("<HB", hdr)
        is_utf16 = bool(flags & 0x01)
        has_ext = bool(flags & 0x04)
        has_rich = bool(flags & 0x08)

        rt_runs = struct.unpack("<H", self.read_bytes(2))[0] if has_rich else 0
        ext_len = struct.unpack("<I", self.read_bytes(4))[0] if has_ext else 0

        parts: list[str] = []
        rem_chars = cch
        while rem_chars > 0:
            if not self._advance_chunk():
                break
            cur = self.chunks[self.ci]
            avail = len(cur) - self.pos
            bpc = 2 if is_utf16 else 1
            chars_here = min(rem_chars, avail // bpc)
            if chars_here > 0:
                byte_cnt = chars_here * bpc
                raw = cur[self.pos : self.pos + byte_cnt]
                self.pos += byte_cnt
                parts.append(raw.decode("utf-16-le" if is_utf16 else "latin-1", errors="replace"))
                rem_chars -= chars_here
            if rem_chars > 0:
                # Crossed into a CONTINUE record: first byte is the new compression flag
                self.ci += 1
                self.pos = 0
                if self.ci >= len(self.chunks) or not self.chunks[self.ci]:
                    break
                cont_flag = self.chunks[self.ci][0]
                self.pos = 1
                is_utf16 = bool(cont_flag & 0x01)

        if rt_runs:
            self.skip_bytes(rt_runs * 4)
        if ext_len:
            self.skip_bytes(ext_len)
        return "".join(parts)


def _iter_biff_records(stream: bytes, start_offset: int = 0) -> list[tuple[int, int, bytes]]:
    """Parse BIFF records starting at start_offset, returning [(offset, rec_id, payload)]."""
    records: list[tuple[int, int, bytes]] = []
    pos = start_offset
    n = len(stream)
    while pos + 4 <= n:
        rec_id, rec_len = struct.unpack_from("<HH", stream, pos)
        payload = stream[pos + 4 : pos + 4 + rec_len]
        records.append((pos, rec_id, payload))
        pos += 4 + rec_len
        if rec_id == 0x000A:  # EOF
            break
    return records


@dataclass
class _SheetData:
    name: str
    cells: dict[tuple[int, int], str] = field(default_factory=dict)
    merged: list[tuple[int, int, int, int]] = field(default_factory=list)


def _render_sheet(sheet: _SheetData, preserve_tables: bool) -> str:
    if not sheet.cells:
        return ""
    min_r = min(r for r, _ in sheet.cells)
    max_r = max(r for r, _ in sheet.cells)
    min_c = min(c for _, c in sheet.cells)
    max_c = max(c for _, c in sheet.cells)

    # Identify full-width top merged title banner if present
    banner_rows: set[int] = set()
    banners: list[str] = []
    width = max_c - min_c + 1
    if width >= 2:
        for r1, r2, c1, c2 in sheet.merged:
            if r1 == min_r and r1 == r2 and c1 == min_c and c2 == max_c:
                txt = sheet.cells.get((r1, c1), "").strip()
                if txt:
                    banners.append(f"**{txt}**")
                    banner_rows.add(r1)

    used_rows = sorted({r for r, _ in sheet.cells if r not in banner_rows})
    used_cols = sorted({c for _, c in sheet.cells})
    # Keep contiguous columns if span is reasonable (<= 256), else sparse columns
    cols_to_emit = list(range(min_c, max_c + 1)) if (max_c - min_c + 1) <= 256 else used_cols
    grid: list[list[str]] = []
    for r in used_rows:
        row_vals = [sheet.cells.get((r, c), "").strip() for c in cols_to_emit]
        if any(row_vals):
            grid.append(row_vals)

    parts: list[str] = list(banners)
    if grid:
        if preserve_tables:
            parts.append(format_markdown_table(grid))
        else:
            parts.append("\n".join(" | ".join(row) for row in grid))
    return "\n\n".join(parts)


def xls_to_markdown(
    source: str | Path | bytes,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Convert a legacy Excel (.xls, BIFF8/OLE2) workbook into multi-sheet Markdown."""
    opts = options or ConvertOptions()
    raw, src_path = read_input_bytes(source)

    # Graceful fallbacks for misnamed files (.xlsx or HTML saved with .xls extension)
    if raw[:4] == b"PK\x03\x04":
        from ..xlsx2md import xlsx_to_markdown

        return xlsx_to_markdown(source, options=opts)
    head_l = raw[:256].lstrip().lower()
    if head_l.startswith((b"<html", b"<!doctype", b"<table", b"<?xml")):
        from ..html2md import html_to_markdown

        res = html_to_markdown(source, options=opts)
        res.warnings.append("File has .xls extension but contains HTML/XML markup; parsed via html2md.")
        return res

    cfb = CompoundFile(raw)
    wb_stream: bytes | None = None
    for candidate in ("Workbook", "WORKBOOK", "Book", "BOOK"):
        if cfb.has_stream(candidate):
            wb_stream = cfb.read_stream(candidate)
            break
    if wb_stream is None:
        raise ValueError("OLE2 container does not contain an Excel Workbook/Book stream.")

    warnings: list[str] = []
    collector = ImageCollector(opts, prefix="xls_img")

    # 1. Parse Workbook Globals substream
    global_recs = _iter_biff_records(wb_stream, 0)
    biff_ver = 8
    is_encrypted = False
    date_mode_1904 = False
    codepage = "cp1252"
    custom_fmts: dict[int, str] = {}
    xf_formats: list[int] = []
    bound_sheets: list[tuple[int, str, int]] = []  # (offset, name, sheet_type)
    sst: list[str] = []

    idx = 0
    while idx < len(global_recs):
        _, rec_id, payload = global_recs[idx]
        if rec_id == 0x002F:  # FILEPASS (encrypted workbook)
            is_encrypted = True
        elif rec_id == 0x0809 and len(payload) >= 2:  # BOF
            ver = struct.unpack_from("<H", payload, 0)[0]
            if ver == 0x0500:
                biff_ver = 5
            elif ver == 0x0600:
                biff_ver = 8
        elif rec_id == 0x0022 and len(payload) >= 2:  # DATEMODE
            date_mode_1904 = struct.unpack_from("<H", payload, 0)[0] == 1
        elif rec_id == 0x0042 and len(payload) >= 2:  # CODEPAGE
            cp_num = struct.unpack_from("<H", payload, 0)[0]
            cp_map = {1200: "utf-16-le", 1252: "cp1252", 936: "gb18030", 950: "big5", 932: "cp932", 65001: "utf-8"}
            codepage = cp_map.get(cp_num, "cp1252")
        elif rec_id == 0x041E and len(payload) >= 5:  # FORMAT
            fmt_id = struct.unpack_from("<H", payload, 0)[0]
            if biff_ver >= 8:
                fstr, _ = _read_biff8_string(payload, 2, len_bytes=2)
            else:
                flen = payload[2]
                fstr = payload[3 : 3 + flen].decode(codepage, errors="replace")
            custom_fmts[fmt_id] = fstr
        elif rec_id == 0x00E0 and len(payload) >= 4:  # XF
            _, fmt_id = struct.unpack_from("<HH", payload, 0)
            xf_formats.append(fmt_id)
        elif rec_id == 0x0085 and len(payload) >= 8:  # BOUNDSHEET
            sheet_off, _vis, sheet_type = struct.unpack_from("<IBB", payload, 0)
            if biff_ver >= 8:
                sname, _ = _read_biff8_string(payload, 6, len_bytes=1)
            else:
                slen = payload[6]
                sname = payload[7 : 7 + slen].decode(codepage, errors="replace")
            bound_sheets.append((sheet_off, sname or f"Sheet{len(bound_sheets) + 1}", sheet_type))
        elif rec_id == 0x00FC and len(payload) >= 8:  # SST
            cst_unique = struct.unpack_from("<I", payload, 4)[0]
            chunks = [payload[8:]]
            while idx + 1 < len(global_recs) and global_recs[idx + 1][1] == 0x003C:
                idx += 1
                chunks.append(global_recs[idx][2])
            if not is_encrypted:
                cursor = _SstCursor(chunks)
                for _ in range(cst_unique):
                    if not cursor._advance_chunk():
                        break
                    sst.append(cursor.read_sst_string())
        idx += 1

    if is_encrypted:
        warnings.append(
            "Workbook is password-protected / encrypted (BIFF8 FILEPASS record); "
            "encrypted contents cannot be read without the password."
        )
        return ConvertResult(
            markdown="",
            source_format="xls",
            source_path=src_path,
            page_count=len(bound_sheets),
            metadata={"encrypted": True, "biff_version": biff_ver},
            warnings=warnings,
            extracted_images=[],
        )

    # Filter to worksheet tabs (sheet_type == 0)
    worksheets = [(off, name) for off, name, stype in bound_sheets if stype == 0]
    if not worksheets and bound_sheets:
        worksheets = [(off, name) for off, name, _ in bound_sheets]

    total_sheets = len(worksheets)
    if opts.max_pages is not None and opts.max_pages > 0:
        worksheets = worksheets[: opts.max_pages]

    sections: list[str] = []
    sheet_names: list[str] = []

    for sheet_off, sname in worksheets:
        sheet_names.append(sname)
        sheet = _SheetData(name=sname)
        srecs = _iter_biff_records(wb_stream, sheet_off)
        pending_formula_cell: tuple[int, int] | None = None

        for _, rec_id, payload in srecs:
            if rec_id == 0x0207 and pending_formula_cell is not None:  # STRING (cached formula result)
                if biff_ver >= 8:
                    text, _ = _read_biff8_string(payload, 0, len_bytes=2)
                else:
                    slen = struct.unpack_from("<H", payload, 0)[0] if len(payload) >= 2 else 0
                    text = payload[2 : 2 + slen].decode(codepage, errors="replace")
                sheet.cells[pending_formula_cell] = text
                pending_formula_cell = None
                continue
            pending_formula_cell = None

            if rec_id == 0x00FD and len(payload) >= 10:  # LABELSST
                r, c, _xf, sst_idx = struct.unpack_from("<HHHI", payload, 0)
                if 0 <= sst_idx < len(sst):
                    sheet.cells[(r, c)] = sst[sst_idx]
            elif rec_id in (0x0204, 0x00D6) and len(payload) >= 8:  # LABEL / RSTRING
                r, c, _xf = struct.unpack_from("<HHH", payload, 0)
                if biff_ver >= 8:
                    text, _ = _read_biff8_string(payload, 6, len_bytes=2)
                else:
                    slen = struct.unpack_from("<H", payload, 6)[0]
                    text = payload[8 : 8 + slen].decode(codepage, errors="replace")
                sheet.cells[(r, c)] = text
            elif rec_id == 0x0203 and len(payload) >= 14:  # NUMBER
                r, c, xf, num = struct.unpack_from("<HHHd", payload, 0)
                sheet.cells[(r, c)] = _format_number(num, xf, xf_formats, custom_fmts, date_mode_1904)
            elif rec_id == 0x027E and len(payload) >= 10:  # RK
                r, c, xf, rk_raw = struct.unpack_from("<HHHI", payload, 0)
                num = _decode_rk(rk_raw)
                sheet.cells[(r, c)] = _format_number(num, xf, xf_formats, custom_fmts, date_mode_1904)
            elif rec_id == 0x00BD and len(payload) >= 12:  # MULRK
                r, first_col = struct.unpack_from("<HH", payload, 0)
                pos = 4
                c = first_col
                while pos + 6 <= len(payload) - 2:
                    xf, rk_raw = struct.unpack_from("<HI", payload, pos)
                    num = _decode_rk(rk_raw)
                    sheet.cells[(r, c)] = _format_number(num, xf, xf_formats, custom_fmts, date_mode_1904)
                    pos += 6
                    c += 1
            elif rec_id == 0x0205 and len(payload) >= 8:  # BOOLERR
                r, c, _xf, bval, is_err = struct.unpack_from("<HHHBB", payload, 0)
                if is_err:
                    sheet.cells[(r, c)] = _ERR_MAP.get(bval, "#ERR!")
                else:
                    sheet.cells[(r, c)] = "TRUE" if bval else "FALSE"
            elif rec_id == 0x0006 and len(payload) >= 14:  # FORMULA
                r, c, xf = struct.unpack_from("<HHH", payload, 0)
                res_bytes = payload[6:14]
                if res_bytes[6:8] == b"\xff\xff":
                    ftype = res_bytes[0]
                    if ftype == 0:
                        pending_formula_cell = (r, c)
                    elif ftype == 1:
                        sheet.cells[(r, c)] = "TRUE" if res_bytes[2] else "FALSE"
                    elif ftype == 2:
                        sheet.cells[(r, c)] = _ERR_MAP.get(res_bytes[2], "#ERR!")
                    elif ftype == 3:
                        sheet.cells[(r, c)] = ""
                else:
                    num = struct.unpack("<d", res_bytes)[0]
                    sheet.cells[(r, c)] = _format_number(num, xf, xf_formats, custom_fmts, date_mode_1904)
            elif rec_id == 0x00E5 and len(payload) >= 2:  # MERGEDCELLS
                cnt = struct.unpack_from("<H", payload, 0)[0]
                pos = 2
                for _ in range(cnt):
                    if pos + 8 > len(payload):
                        break
                    r1, r2, c1, c2 = struct.unpack_from("<HHHH", payload, pos)
                    sheet.merged.append((r1, r2, c1, c2))
                    pos += 8

        body = _render_sheet(sheet, opts.preserve_tables)
        if body:
            sections.append(f"## {sname}\n\n{body}")
        else:
            sections.append(f"## {sname}\n\n*(Empty sheet)*")

    # Carve embedded PNG/JPEG images from the workbook binary stream
    carved = carve_images_from_binary(wb_stream)
    if carved:
        img_mds: list[str] = []
        for img_bytes, ext, mime in carved:
            md_img = collector.add_image(img_bytes, ext=ext, mime=mime)
            if md_img:
                img_mds.append(md_img)
        if img_mds:
            sections.append("## Embedded Images\n\n" + "\n\n".join(img_mds))

    separator = "\n\n---\n\n" if opts.include_page_breaks else "\n\n"
    return ConvertResult(
        markdown=clean_markdown(separator.join(sections)),
        source_format="xls",
        source_path=src_path,
        page_count=len(worksheets),
        metadata={
            "sheet_count": total_sheets,
            "sheet_names": sheet_names,
            "biff_version": biff_ver,
        },
        warnings=warnings,
        extracted_images=collector.saved_paths,
        images=collector.image_assets,
    )
