"""Pure-Python OOXML (.xlsx) to Markdown converter using only stdlib zipfile + ElementTree."""

from __future__ import annotations

import datetime as dt
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from ..common import (
    ConvertOptions,
    ConvertResult,
    clean_markdown,
    format_markdown_table,
    read_input_bytes,
)
from ..images import ImageCollector

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_XDR_NS = "http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing"
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_DC_NS = "http://purl.org/dc/elements/1.1/"

S = f"{{{_MAIN_NS}}}"
R = f"{{{_REL_NS}}}"
XDR = f"{{{_XDR_NS}}}"
A = f"{{{_A_NS}}}"
DC = f"{{{_DC_NS}}}"

# Built-in Excel date/time number format IDs
_BUILTIN_DATE_IDS = frozenset({14, 15, 16, 17, 22, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 45, 46, 47, 50, 51, 52, 53, 54, 55, 56, 57, 58})
_BUILTIN_TIME_IDS = frozenset({18, 19, 20, 21, 45, 46, 47})
_BUILTIN_PCT_IDS = frozenset({9, 10})

_CELL_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")
_RANGE_REF_RE = re.compile(r"^([A-Z]+)(\d+):([A-Z]+)(\d+)$")


def _col_to_index(col_str: str) -> int:
    idx = 0
    for ch in col_str:
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _parse_cell_ref(ref: str) -> tuple[int, int] | None:
    m = _CELL_REF_RE.match(ref.upper())
    if not m:
        return None
    return int(m.group(2)) - 1, _col_to_index(m.group(1))


def _excel_serial_to_str(serial: float, is_1904: bool, has_time: bool) -> str:
    if is_1904:
        base = dt.datetime(1904, 1, 1)
        delta_days = serial
    else:
        base = dt.datetime(1899, 12, 31)
        # Excel 1900 leap year bug: serial >= 60 is shifted by 1 day
        delta_days = serial - 1 if serial >= 60 else serial
    try:
        target = base + dt.timedelta(days=delta_days)
    except OverflowError:
        return str(serial)
    frac = abs(serial - int(serial))
    if has_time or frac > 1e-6:
        return target.strftime("%Y-%m-%d %H:%M:%S")
    return target.strftime("%Y-%m-%d")


class _XlsxContext:
    def __init__(self, zf: zipfile.ZipFile, options: ConvertOptions):
        self.zf = zf
        self.options = options
        self.shared_strings: list[str] = []
        self.xf_num_fmts: list[int] = []
        self.custom_num_fmts: dict[int, str] = {}
        self.is_1904: bool = False
        self.image_collector = ImageCollector(options, prefix="xlsx_img")
        self.warnings: list[str] = []
        self._load_shared_strings()
        self._load_styles()

    def _read_xml(self, path: str) -> ET.Element | None:
        try:
            return ET.fromstring(self.zf.read(path))
        except (KeyError, ET.ParseError):
            return None

    def _load_shared_strings(self) -> None:
        root = self._read_xml("xl/sharedStrings.xml")
        if root is None:
            return
        for si in root.findall(f"{S}si"):
            t_direct = si.find(f"{S}t")
            if t_direct is not None:
                self.shared_strings.append(t_direct.text or "")
            else:
                parts = [t.text or "" for t in si.findall(f".//{S}t")]
                self.shared_strings.append("".join(parts))

    def _load_styles(self) -> None:
        root = self._read_xml("xl/styles.xml")
        if root is None:
            return
        num_fmts = root.find(f"{S}numFmts")
        if num_fmts is not None:
            for nf in num_fmts.findall(f"{S}numFmt"):
                fid = nf.attrib.get("numFmtId")
                code = nf.attrib.get("formatCode", "")
                if fid and fid.isdigit():
                    self.custom_num_fmts[int(fid)] = code

        cell_xfs = root.find(f"{S}cellXfs")
        if cell_xfs is not None:
            for xf in cell_xfs.findall(f"{S}xf"):
                fid = xf.attrib.get("numFmtId", "0")
                self.xf_num_fmts.append(int(fid) if fid.isdigit() else 0)

    def _classify_style(self, style_idx: int) -> tuple[bool, bool, bool]:
        """Return (is_date, has_time, is_percent) for a cell style index."""
        if style_idx < 0 or style_idx >= len(self.xf_num_fmts):
            return False, False, False
        fid = self.xf_num_fmts[style_idx]
        if fid in _BUILTIN_PCT_IDS:
            return False, False, True
        if fid in _BUILTIN_DATE_IDS:
            return True, fid in _BUILTIN_TIME_IDS or fid == 22, False
        if fid in _BUILTIN_TIME_IDS:
            return True, True, False
        code = self.custom_num_fmts.get(fid, "")
        if not code:
            return False, False, False
        # Strip bracketed color/locale tokens and quoted literals
        cleaned = re.sub(r"\[[^\]]*\]|\"[^\"]*\"", "", code).lower()
        if "%" in cleaned:
            return False, False, True
        if any(tok in cleaned for tok in ("yy", "mm", "dd")):
            has_time = any(tok in cleaned for tok in ("hh", "ss"))
            return True, has_time, False
        return False, False, False

    def _format_cell_value(self, cell: ET.Element) -> str:
        ctype = cell.attrib.get("t", "")
        style_s = cell.attrib.get("s", "")
        style_idx = int(style_s) if style_s.isdigit() else -1

        if ctype == "inlineStr":
            return "".join(t.text or "" for t in cell.findall(f".//{S}t")).strip()

        v_el = cell.find(f"{S}v")
        if v_el is None or v_el.text is None:
            return ""
        raw_val = v_el.text.strip()

        if ctype == "s":
            if raw_val.isdigit():
                idx = int(raw_val)
                if 0 <= idx < len(self.shared_strings):
                    return self.shared_strings[idx].strip()
            return raw_val
        if ctype == "b":
            return "TRUE" if raw_val == "1" else "FALSE"
        if ctype in ("str", "e"):
            return raw_val

        # Numeric value (apply date/percent formatting if styled)
        try:
            num = float(raw_val)
        except ValueError:
            return raw_val

        is_date, has_time, is_pct = self._classify_style(style_idx)
        if is_date and num >= 0:
            return _excel_serial_to_str(num, self.is_1904, has_time)
        if is_pct:
            pct = num * 100.0
            return f"{pct:.2f}".rstrip("0").rstrip(".") + "%"
        if num.is_integer() and abs(num) < 1e15:
            return str(int(num))
        return f"{num:.6f}".rstrip("0").rstrip(".")

    def _extract_sheet_images(self, sheet_path: str) -> list[str]:
        """Extract embedded images referenced by a worksheet's drawing XML."""
        sheet_p = Path(sheet_path)
        rels_path = f"{sheet_p.parent.as_posix()}/_rels/{sheet_p.name}.rels"
        rels_root = self._read_xml(rels_path)
        if rels_root is None:
            return []

        image_mds: list[str] = []
        for rel in rels_root:
            rtype = rel.attrib.get("Type", "")
            if not rtype.endswith("/drawing"):
                continue
            target = rel.attrib.get("Target", "")
            drawing_path = _resolve_zip_path(sheet_p.parent.as_posix(), target)
            drawing_root = self._read_xml(drawing_path)
            if drawing_root is None:
                continue

            dp = Path(drawing_path)
            drels_path = f"{dp.parent.as_posix()}/_rels/{dp.name}.rels"
            drels_root = self._read_xml(drels_path)
            drels: dict[str, str] = {}
            if drels_root is not None:
                for dr in drels_root:
                    rid = dr.attrib.get("Id")
                    tgt = dr.attrib.get("Target", "")
                    if rid and tgt:
                        drels[rid] = _resolve_zip_path(dp.parent.as_posix(), tgt)

            for blip in drawing_root.findall(f".//{A}blip"):
                rid = blip.attrib.get(f"{R}embed") or blip.attrib.get(f"{R}link")
                if not rid or rid not in drels:
                    continue
                img_zip_path = drels[rid]
                try:
                    img_bytes = self.zf.read(img_zip_path)
                except KeyError:
                    continue
                md_ref = self.image_collector.add_image(
                    img_bytes,
                    preferred_name=Path(img_zip_path).name,
                )
                if md_ref:
                    image_mds.append(md_ref)
        return image_mds

    def get_metadata(self) -> dict[str, str]:
        meta: dict[str, str] = {}
        root = self._read_xml("docProps/core.xml")
        if root is None:
            return meta
        for field_name in ("title", "creator", "subject", "description"):
            el = root.find(f"{DC}{field_name}")
            if el is not None and el.text and el.text.strip():
                meta["author" if field_name == "creator" else field_name] = el.text.strip()
        return meta

    def convert(self) -> tuple[str, int]:
        wb_root = self._read_xml("xl/workbook.xml")
        if wb_root is None:
            raise ValueError("Invalid XLSX file: missing xl/workbook.xml.")

        wb_pr = wb_root.find(f"{S}workbookPr")
        if wb_pr is not None and wb_pr.attrib.get("date1904") in ("1", "true", "True"):
            self.is_1904 = True

        rels_root = self._read_xml("xl/_rels/workbook.xml.rels")
        rels: dict[str, str] = {}
        if rels_root is not None:
            for rel in rels_root:
                rid = rel.attrib.get("Id")
                tgt = rel.attrib.get("Target", "")
                if rid and tgt:
                    rels[rid] = _resolve_zip_path("xl", tgt)

        sheets_el = wb_root.find(f"{S}sheets")
        if sheets_el is None:
            return "", 0

        sections: list[str] = []
        sheet_count = 0
        for sh in sheets_el.findall(f"{S}sheet"):
            name = sh.attrib.get("name", f"Sheet{sheet_count + 1}")
            rid = sh.attrib.get(f"{R}id")
            if not rid or rid not in rels:
                continue
            sheet_count += 1
            if self.options.max_pages is not None and sheet_count > self.options.max_pages:
                break

            sheet_path = rels[rid]
            sheet_md = self._render_sheet(name, sheet_path)
            if sheet_md:
                sections.append(sheet_md)

        return "\n\n".join(sections), sheet_count

    def _render_sheet(self, name: str, sheet_path: str) -> str:
        root = self._read_xml(sheet_path)
        if root is None:
            return ""

        cells: dict[tuple[int, int], str] = {}
        max_r = -1
        max_c = -1

        sheet_data = root.find(f"{S}sheetData")
        if sheet_data is not None:
            for row_el in sheet_data.findall(f"{S}row"):
                row_num_s = row_el.attrib.get("r", "")
                fallback_r = int(row_num_s) - 1 if row_num_s.isdigit() else max_r + 1
                fallback_c = 0
                for c_el in row_el.findall(f"{S}c"):
                    ref = c_el.attrib.get("r", "")
                    pos = _parse_cell_ref(ref) if ref else (fallback_r, fallback_c)
                    if pos is None:
                        pos = (fallback_r, fallback_c)
                    r_idx, c_idx = pos
                    fallback_c = c_idx + 1
                    val = self._format_cell_value(c_el)
                    if val != "":
                        cells[(r_idx, c_idx)] = val
                        if r_idx > max_r:
                            max_r = r_idx
                        if c_idx > max_c:
                            max_c = c_idx

        # Propagate merged cell values so AI sees aligned headers and grouped rows
        merge_cells = root.find(f"{S}mergeCells")
        if merge_cells is not None:
            for mc in merge_cells.findall(f"{S}mergeCell"):
                ref = mc.attrib.get("ref", "")
                m = _RANGE_REF_RE.match(ref.upper())
                if not m:
                    continue
                c1, r1 = _col_to_index(m.group(1)), int(m.group(2)) - 1
                c2, r2 = _col_to_index(m.group(3)), int(m.group(4)) - 1
                top_val = cells.get((r1, c1), "")
                if top_val:
                    for rr in range(r1, r2 + 1):
                        for cc in range(c1, c2 + 1):
                            if (rr, cc) not in cells:
                                cells[(rr, cc)] = top_val
                                max_r = max(max_r, rr)
                                max_c = max(max_c, cc)

        parts: list[str] = [f"## Sheet: {name}"]

        if max_r >= 0 and max_c >= 0:
            # Find bounding box (skip completely empty leading rows/cols)
            min_r = min(r for r, _ in cells)
            min_c = min(c for _, c in cells)
            grid: list[list[str]] = []
            for rr in range(min_r, max_r + 1):
                row_vals = [cells.get((rr, cc), "") for cc in range(min_c, max_c + 1)]
                if any(v != "" for v in row_vals):
                    grid.append(row_vals)

            if grid:
                # If first row has only 1 non-empty cell and table has >=2 cols, treat row 0 as sheet title banner
                if len(grid) >= 2 and len(grid[0]) >= 2:
                    non_empty_first = [v for v in grid[0] if v != ""]
                    if non_empty_first and len(set(non_empty_first)) == 1:
                        parts.append(f"### {non_empty_first[0]}")
                        grid = grid[1:]
                parts.append(format_markdown_table(grid))

        img_mds = self._extract_sheet_images(sheet_path)
        parts.extend(img_mds)
        return "\n\n".join(parts)


def _resolve_zip_path(base_dir: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    parts = [p for p in base_dir.split("/") if p] + [p for p in target.split("/") if p]
    resolved: list[str] = []
    for part in parts:
        if part == "..":
            if resolved:
                resolved.pop()
        elif part != ".":
            resolved.append(part)
    return "/".join(resolved)


def xlsx_to_markdown(
    source: str | Path | bytes,
    *,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Convert an Excel (.xlsx) workbook to multi-sheet Markdown using only Python stdlib."""
    opts = options or ConvertOptions()
    raw, src_path = read_input_bytes(source)

    if not raw.startswith(b"PK\x03\x04"):
        raise ValueError("Input does not appear to be a valid XLSX/ZIP archive.")

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        ctx = _XlsxContext(zf, opts)
        md, sheet_count = ctx.convert()
        if opts.normalize_whitespace:
            md = clean_markdown(md)
        return ConvertResult(
            markdown=md,
            source_format="xlsx",
            source_path=src_path,
            page_count=sheet_count,
            metadata=ctx.get_metadata(),
            warnings=ctx.warnings,
            extracted_images=ctx.image_collector.saved_paths,
            images=ctx.image_collector.image_assets,
        )
