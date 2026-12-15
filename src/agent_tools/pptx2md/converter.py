"""Pure-Python OOXML (.pptx) to Markdown converter with tables, charts, speaker notes, and images."""

from __future__ import annotations

import io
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

_P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_DC_NS = "http://purl.org/dc/elements/1.1/"

P = f"{{{_P_NS}}}"
A = f"{{{_A_NS}}}"
R = f"{{{_R_NS}}}"
C = f"{{{_C_NS}}}"
DC = f"{{{_DC_NS}}}"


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


class _PptxContext:
    def __init__(self, zf: zipfile.ZipFile, options: ConvertOptions):
        self.zf = zf
        self.options = options
        self.image_collector = ImageCollector(options, prefix="pptx_img")
        self.warnings: list[str] = []

    def _read_xml(self, path: str) -> ET.Element | None:
        try:
            return ET.fromstring(self.zf.read(path))
        except (KeyError, ET.ParseError):
            return None

    def _load_rels(self, part_path: str) -> dict[str, tuple[str, str]]:
        """Return rId -> (resolved_target_or_url, rel_type)."""
        p = Path(part_path)
        rels_path = f"{p.parent.as_posix()}/_rels/{p.name}.rels"
        root = self._read_xml(rels_path)
        out: dict[str, tuple[str, str]] = {}
        if root is None:
            return out
        for rel in root:
            rid = rel.attrib.get("Id")
            tgt = rel.attrib.get("Target", "")
            rtype = rel.attrib.get("Type", "")
            mode = rel.attrib.get("TargetMode", "")
            if rid:
                resolved = tgt if mode == "External" else _resolve_zip_path(p.parent.as_posix(), tgt)
                out[rid] = (resolved, rtype)
        return out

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

    def _render_text_body(
        self,
        tx_body: ET.Element,
        rels: dict[str, tuple[str, str]],
        is_title: bool = False,
    ) -> list[str]:
        lines: list[str] = []
        for p_el in tx_body.findall(f"{A}p"):
            ppr = p_el.find(f"{A}pPr")
            lvl = int(ppr.attrib.get("lvl", "0")) if (ppr is not None and ppr.attrib.get("lvl", "").isdigit()) else 0
            has_bu_none = ppr is not None and ppr.find(f"{A}buNone") is not None
            has_bu_auto = ppr is not None and ppr.find(f"{A}buAutoNum") is not None
            has_bu_char = ppr is not None and ppr.find(f"{A}buChar") is not None

            runs: list[str] = []
            for child in p_el:
                if child.tag == f"{A}r":
                    t_el = child.find(f"{A}t")
                    txt = t_el.text if (t_el is not None and t_el.text) else ""
                    if not txt:
                        continue
                    rpr = child.find(f"{A}rPr")
                    if not is_title and rpr is not None and txt.strip():
                        bold = rpr.attrib.get("b") in ("1", "true")
                        italic = rpr.attrib.get("i") in ("1", "true")
                        hlink = rpr.find(f"{A}hlinkClick")
                        lead = txt[: len(txt) - len(txt.lstrip(" "))]
                        trail = txt[len(txt.rstrip(" ")) :]
                        core = txt.strip(" ")
                        if bold and italic:
                            core = f"***{core}***"
                        elif bold:
                            core = f"**{core}**"
                        elif italic:
                            core = f"*{core}*"
                        if hlink is not None:
                            rid = hlink.attrib.get(f"{R}id")
                            if rid and rid in rels:
                                core = f"[{core}]({rels[rid][0]})"
                        txt = f"{lead}{core}{trail}"
                    runs.append(txt)
                elif child.tag == f"{A}br":
                    runs.append("\n")

            text = "".join(runs).strip()
            if not text:
                continue

            if is_title:
                lines.append(text)
            elif has_bu_auto:
                lines.append(f"{'  ' * lvl}1. {text}")
            elif has_bu_char or (lvl > 0 and not has_bu_none):
                lines.append(f"{'  ' * lvl}- {text}")
            else:
                lines.append(text)
        return lines

    def _render_table(self, tbl: ET.Element, rels: dict[str, tuple[str, str]]) -> str:
        grid: list[list[str]] = []
        vmerge_vals: dict[int, str] = {}
        for tr in tbl.findall(f"{A}tr"):
            row_cells: list[str] = []
            col_idx = 0
            for tc in tr.findall(f"{A}tc"):
                if tc.attrib.get("hMerge") in ("1", "true"):
                    row_cells.append("")
                    col_idx += 1
                    continue
                is_vmerge = tc.attrib.get("vMerge") in ("1", "true")
                tx_body = tc.find(f"{A}txBody")
                cell_text = ""
                if tx_body is not None:
                    cell_text = "\n".join(self._render_text_body(tx_body, rels, is_title=True))
                if is_vmerge and not cell_text:
                    cell_text = vmerge_vals.get(col_idx, "")
                elif cell_text:
                    vmerge_vals[col_idx] = cell_text

                row_cells.append(cell_text)
                col_idx += 1
            if any(c.strip() for c in row_cells):
                grid.append(row_cells)
        return format_markdown_table(grid)

    def _render_chart(self, chart_path: str) -> str:
        """Extract chart title, categories, and series data from ppt/charts/chartN.xml as a Markdown table."""
        root = self._read_xml(chart_path)
        if root is None:
            return ""

        title_parts = [t.text.strip() for t in root.findall(f".//{C}title//{A}t") if t.text and t.text.strip()]
        chart_title = " ".join(title_parts)

        series_list: list[tuple[str, list[str], list[str]]] = []
        for idx, ser in enumerate(root.findall(f".//{C}ser"), start=1):
            # Series name
            sname_parts = [v.text.strip() for v in ser.findall(f"{C}tx//{C}v") if v.text and v.text.strip()]
            sname = " ".join(sname_parts) or f"Series {idx}"

            # Categories (x-axis)
            cats: list[str] = []
            cat_el = ser.find(f"{C}cat")
            if cat_el is None:
                cat_el = ser.find(f"{C}xVal")
            if cat_el is not None:
                pts = sorted(
                    cat_el.findall(f".//{C}pt"),
                    key=lambda pt: int(pt.attrib.get("idx", "0")) if pt.attrib.get("idx", "").isdigit() else 0,
                )
                for pt in pts:
                    v = pt.find(f"{C}v")
                    cats.append(v.text.strip() if (v is not None and v.text) else "")

            # Values (y-axis)
            vals: list[str] = []
            val_el = ser.find(f"{C}val")
            if val_el is None:
                val_el = ser.find(f"{C}yVal")
            if val_el is not None:
                pts = sorted(
                    val_el.findall(f".//{C}pt"),
                    key=lambda pt: int(pt.attrib.get("idx", "0")) if pt.attrib.get("idx", "").isdigit() else 0,
                )
                for pt in pts:
                    v = pt.find(f"{C}v")
                    vals.append(v.text.strip() if (v is not None and v.text) else "")

            if vals:
                series_list.append((sname, cats, vals))

        if not series_list:
            return f"### Chart: {chart_title}" if chart_title else ""

        # Build unified table: Category | Series 1 | Series 2 ...
        max_len = max(len(vals) for _, _, vals in series_list)
        base_cats = next((cats for _, cats, _ in series_list if len(cats) == max_len), [str(i + 1) for i in range(max_len)])
        header = ["Category"] + [sname for sname, _, _ in series_list]
        rows = [header]
        for i in range(max_len):
            cat_label = base_cats[i] if i < len(base_cats) else str(i + 1)
            row = [cat_label] + [vals[i] if i < len(vals) else "" for _, _, vals in series_list]
            rows.append(row)

        heading = f"### Chart: {chart_title}" if chart_title else "### Chart Data"
        return f"{heading}\n\n{format_markdown_table(rows)}"

    def _shape_position(self, elem: ET.Element) -> tuple[int, int]:
        """Return (y, x) EMU offset for top-to-bottom, left-to-right reading order."""
        off = elem.find(f".//{A}xfrm/{A}off")
        if off is not None:
            x = int(off.attrib.get("x", "0")) if off.attrib.get("x", "").lstrip("-").isdigit() else 0
            y = int(off.attrib.get("y", "0")) if off.attrib.get("y", "").lstrip("-").isdigit() else 0
            return (y, x)
        return (0, 0)

    def _extract_speaker_notes(self, slide_rels: dict[str, tuple[str, str]]) -> str:
        for target, rtype in slide_rels.values():
            if not rtype.endswith("/notesSlide"):
                continue
            notes_root = self._read_xml(target)
            if notes_root is None:
                continue
            notes_lines: list[str] = []
            for sp in notes_root.findall(f".//{P}sp"):
                ph = sp.find(f".//{P}ph")
                if ph is not None and ph.attrib.get("type") in ("sldNum", "hdr", "ftr", "dt"):
                    continue
                tx = sp.find(f"{P}txBody")
                if tx is not None:
                    notes_lines.extend(self._render_text_body(tx, {}, is_title=True))
            return "\n".join(ln for ln in notes_lines if ln.strip())
        return ""

    def _render_slide(self, slide_num: int, slide_path: str) -> str:
        root = self._read_xml(slide_path)
        if root is None:
            return ""
        rels = self._load_rels(slide_path)

        sp_tree = root.find(f".//{P}cSld/{P}spTree")
        if sp_tree is None:
            return ""

        slide_title = ""
        positioned_blocks: list[tuple[int, int, str]] = []

        def process_container(container: ET.Element) -> None:
            nonlocal slide_title
            for child in container:
                tag = child.tag
                if tag == f"{P}grpSp":
                    process_container(child)
                elif tag == f"{P}sp":
                    ph = child.find(f".//{P}nvSpPr/{P}nvPr/{P}ph")
                    ph_type = ph.attrib.get("type", "") if ph is not None else ""
                    if ph_type in ("sldNum", "ftr", "dt", "hdr"):
                        continue
                    tx = child.find(f"{P}txBody")
                    if tx is None:
                        continue
                    y, x = self._shape_position(child)
                    if ph_type in ("title", "ctrTitle") and not slide_title:
                        title_lines = self._render_text_body(tx, rels, is_title=True)
                        slide_title = " ".join(title_lines).strip()
                    else:
                        body_lines = self._render_text_body(tx, rels, is_title=False)
                        if body_lines:
                            positioned_blocks.append((y, x, "\n".join(body_lines)))
                elif tag == f"{P}pic":
                    blip = child.find(f".//{A}blip")
                    if blip is not None:
                        rid = blip.attrib.get(f"{R}embed") or blip.attrib.get(f"{R}link")
                        if not rid:
                            svg_blip = blip.find(".//{http://schemas.microsoft.com/office/drawing/2016/SVG/main}svgBlip")
                            if svg_blip is not None:
                                rid = svg_blip.attrib.get(f"{R}embed") or svg_blip.attrib.get(f"{R}link")
                        if rid and rid in rels:
                            img_path = rels[rid][0]
                            cnv = child.find(f".//{P}cNvPr")
                            alt = ""
                            if cnv is not None:
                                alt = (cnv.attrib.get("descr") or cnv.attrib.get("name") or "").strip()
                            try:
                                img_bytes = self.zf.read(img_path)
                                md_ref = self.image_collector.add_image(
                                    img_bytes,
                                    alt=alt,
                                    preferred_name=Path(img_path).name,
                                )
                                if md_ref:
                                    y, x = self._shape_position(child)
                                    positioned_blocks.append((y, x, md_ref))
                            except KeyError:
                                pass
                elif tag == f"{P}graphicFrame":
                    y, x = self._shape_position(child)
                    tbl = child.find(f".//{A}tbl")
                    if tbl is not None and self.options.preserve_tables:
                        tbl_md = self._render_table(tbl, rels)
                        if tbl_md:
                            positioned_blocks.append((y, x, tbl_md))
                    chart_ref = child.find(f".//{C}chart")
                    if chart_ref is not None:
                        rid = chart_ref.attrib.get(f"{R}id")
                        if rid and rid in rels:
                            chart_md = self._render_chart(rels[rid][0])
                            if chart_md:
                                positioned_blocks.append((y, x, chart_md))

        process_container(sp_tree)
        positioned_blocks.sort(key=lambda item: (item[0], item[1]))

        heading = f"## Slide {slide_num}: {slide_title}" if slide_title else f"## Slide {slide_num}"
        parts: list[str] = [heading]
        parts.extend(blk for _, _, blk in positioned_blocks if blk)

        notes = self._extract_speaker_notes(rels)
        if notes:
            quoted = "\n".join(f"> {ln}" for ln in notes.split("\n"))
            parts.append(f"> **Speaker Notes:**\n{quoted}")

        return "\n\n".join(parts)

    def convert(self) -> tuple[str, int]:
        pres_root = self._read_xml("ppt/presentation.xml")
        if pres_root is None:
            raise ValueError("Invalid PPTX file: missing ppt/presentation.xml.")

        rels = self._load_rels("ppt/presentation.xml")
        sld_id_lst = pres_root.find(f"{P}sldIdLst")
        if sld_id_lst is None:
            return "", 0

        slides_md: list[str] = []
        slide_num = 0
        for sld_id in sld_id_lst.findall(f"{P}sldId"):
            rid = sld_id.attrib.get(f"{R}id")
            if not rid or rid not in rels:
                continue
            slide_num += 1
            if self.options.max_pages is not None and slide_num > self.options.max_pages:
                break
            md = self._render_slide(slide_num, rels[rid][0])
            if md:
                slides_md.append(md)

        sep = "\n\n---\n\n" if self.options.include_page_breaks else "\n\n"
        return sep.join(slides_md), slide_num


def pptx_to_markdown(
    source: str | Path | bytes,
    *,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Convert a PowerPoint (.pptx) deck to structured Markdown (text, tables, charts, notes, images)."""
    opts = options or ConvertOptions()
    raw, src_path = read_input_bytes(source)

    if not raw.startswith(b"PK\x03\x04"):
        raise ValueError("Input does not appear to be a valid PPTX/ZIP archive.")

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        ctx = _PptxContext(zf, opts)
        md, slide_count = ctx.convert()
        if opts.normalize_whitespace:
            md = clean_markdown(md)
        return ConvertResult(
            markdown=md,
            source_format="pptx",
            source_path=src_path,
            page_count=slide_count,
            metadata=ctx.get_metadata(),
            warnings=ctx.warnings,
            extracted_images=ctx.image_collector.saved_paths,
            images=ctx.image_collector.image_assets,
        )
