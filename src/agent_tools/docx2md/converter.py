"""Pure-Python OOXML (.docx) to Markdown converter using only stdlib zipfile + ElementTree."""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

from ..images import ImageCollector
from ..common import (
    ConvertOptions,
    ConvertResult,
    clean_markdown,
    format_markdown_table,
    read_input_bytes,
)

_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
_PIC_NS = "http://schemas.openxmlformats.org/drawingml/2006/picture"
_WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
_DC_NS = "http://purl.org/dc/elements/1.1/"
_V_NS = "urn:schemas-microsoft-com:vml"
_M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
_ASVG_NS = "http://schemas.microsoft.com/office/drawing/2016/SVG/main"
_MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"

W = f"{{{_W_NS}}}"
R = f"{{{_R_NS}}}"
A = f"{{{_A_NS}}}"
WP = f"{{{_WP_NS}}}"
DC = f"{{{_DC_NS}}}"
V = f"{{{_V_NS}}}"
M = f"{{{_M_NS}}}"
ASVG = f"{{{_ASVG_NS}}}"
MC = f"{{{_MC_NS}}}"

_MONO_FONTS = frozenset(
    {
        "consolas",
        "courier",
        "courier new",
        "menlo",
        "monaco",
        "fira code",
        "jetbrains mono",
        "source code pro",
        "dejavu sans mono",
        "liberation mono",
        "ubuntu mono",
        "cascadia code",
        "cascadia mono",
    }
)


def _attr(elem: ET.Element | None, name: str) -> str | None:
    if elem is None:
        return None
    return elem.attrib.get(f"{W}{name}") or elem.attrib.get(name)


def _bool_prop(parent: ET.Element | None, tag: str) -> bool:
    if parent is None:
        return False
    el = parent.find(f"{W}{tag}")
    if el is None:
        return False
    val = _attr(el, "val")
    return val not in ("0", "false", "False", "off")


def _omml_to_latex(elem: ET.Element) -> str:
    """Convert an Office Math Markup Language (<m:oMath>) subtree into readable LaTeX."""
    tag = elem.tag
    if tag == f"{M}t":
        return elem.text or ""
    if tag == f"{M}f":  # fraction
        num = elem.find(f"{M}num")
        den = elem.find(f"{M}den")
        n_txt = _omml_to_latex(num).strip() if num is not None else ""
        d_txt = _omml_to_latex(den).strip() if den is not None else ""
        return f"\\frac{{{n_txt}}}{{{d_txt}}}"
    if tag == f"{M}sSup":
        base = elem.find(f"{M}e")
        sup = elem.find(f"{M}sup")
        b_txt = _omml_to_latex(base).strip() if base is not None else ""
        s_txt = _omml_to_latex(sup).strip() if sup is not None else ""
        return f"{b_txt}^{{{s_txt}}}"
    if tag == f"{M}sSub":
        base = elem.find(f"{M}e")
        sub = elem.find(f"{M}sub")
        b_txt = _omml_to_latex(base).strip() if base is not None else ""
        s_txt = _omml_to_latex(sub).strip() if sub is not None else ""
        return f"{b_txt}_{{{s_txt}}}"
    if tag == f"{M}sSubSup":
        base = elem.find(f"{M}e")
        sub = elem.find(f"{M}sub")
        sup = elem.find(f"{M}sup")
        b_txt = _omml_to_latex(base).strip() if base is not None else ""
        sb_txt = _omml_to_latex(sub).strip() if sub is not None else ""
        sp_txt = _omml_to_latex(sup).strip() if sup is not None else ""
        return f"{b_txt}_{{{sb_txt}}}^{{{sp_txt}}}"
    if tag == f"{M}rad":
        deg = elem.find(f"{M}deg")
        base = elem.find(f"{M}e")
        b_txt = _omml_to_latex(base).strip() if base is not None else ""
        d_txt = _omml_to_latex(deg).strip() if deg is not None else ""
        return f"\\sqrt[{d_txt}]{{{b_txt}}}" if d_txt else f"\\sqrt{{{b_txt}}}"
    if tag == f"{M}d":  # delimited expression
        dpr = elem.find(f"{M}dPr")
        beg = "("
        end = ")"
        if dpr is not None:
            bc = dpr.find(f"{M}begChr")
            ec = dpr.find(f"{M}endChr")
            if bc is not None and f"{M}val" in bc.attrib:
                beg = bc.attrib[f"{M}val"]
            if ec is not None and f"{M}val" in ec.attrib:
                end = ec.attrib[f"{M}val"]
        inner = ", ".join(_omml_to_latex(e).strip() for e in elem.findall(f"{M}e"))
        return f"{beg}{inner}{end}"
    if tag == f"{M}nary":
        npr = elem.find(f"{M}naryPr")
        op = "∑"
        if npr is not None:
            chr_el = npr.find(f"{M}chr")
            if chr_el is not None and f"{M}val" in chr_el.attrib:
                op = chr_el.attrib[f"{M}val"]
        sub = elem.find(f"{M}sub")
        sup = elem.find(f"{M}sup")
        e_el = elem.find(f"{M}e")
        res = op
        if sub is not None and _omml_to_latex(sub).strip():
            res += f"_{{{_omml_to_latex(sub).strip()}}}"
        if sup is not None and _omml_to_latex(sup).strip():
            res += f"^{{{_omml_to_latex(sup).strip()}}}"
        if e_el is not None:
            res += f" {_omml_to_latex(e_el).strip()}"
        return res
    if tag == f"{M}m":  # matrix
        rows = []
        for mr in elem.findall(f"{M}mr"):
            cells = [_omml_to_latex(e).strip() for e in mr.findall(f"{M}e")]
            rows.append(" & ".join(cells))
        return "\\begin{matrix}" + " \\\\ ".join(rows) + "\\end{matrix}"
    if tag in (f"{M}rPr", f"{M}fPr", f"{M}dPr", f"{M}naryPr", f"{M}radPr", f"{M}sSupPr", f"{M}sSubPr", f"{M}oMathParaPr"):
        return ""
    return "".join(_omml_to_latex(child) for child in elem)


class _DocxContext:
    def __init__(self, zf: zipfile.ZipFile, options: ConvertOptions):
        self.zf = zf
        self.options = options
        self.rels: dict[str, tuple[str, str]] = {}  # rId -> (target, target_mode)
        self.styles: dict[str, dict[str, Any]] = {}  # styleId -> {name, outline_lvl, is_code, is_quote, based_on}
        self.num_to_abstract: dict[str, str] = {}  # numId -> abstractNumId
        self.abstract_levels: dict[str, dict[int, str]] = {}  # abstractNumId -> {ilvl: numFmt}
        self.footnotes: dict[str, str] = {}
        self.endnotes: dict[str, str] = {}
        self.comments: dict[str, str] = {}
        self.list_counters: dict[tuple[str, int], int] = {}
        self.image_collector = ImageCollector(options, prefix='docx_img')
        self.warnings: list[str] = []
        self._load_all()

    def _read_xml(self, name: str) -> ET.Element | None:
        try:
            raw = self.zf.read(name)
        except KeyError:
            return None
        try:
            return ET.fromstring(raw)
        except ET.ParseError:
            return None

    def _load_all(self) -> None:
        self._load_rels()
        self._load_styles()
        self._load_numbering()
        self._load_notes("word/footnotes.xml", self.footnotes, "footnote")
        self._load_notes("word/endnotes.xml", self.endnotes, "endnote")
        self._load_comments()

    def _read_rels_map(self, rels_path: str) -> dict[str, tuple[str, str]]:
        root = self._read_xml(rels_path)
        if root is None:
            return {}
        out: dict[str, tuple[str, str]] = {}
        for rel in root:
            rid = rel.attrib.get("Id")
            target = rel.attrib.get("Target", "")
            mode = rel.attrib.get("TargetMode", "")
            if rid:
                out[rid] = (target, mode)
        return out

    def _load_rels(self) -> None:
        self.rels = self._read_rels_map("word/_rels/document.xml.rels")

    def _load_styles(self) -> None:
        root = self._read_xml("word/styles.xml")
        if root is None:
            return
        for st in root.findall(f"{W}style"):
            sid = _attr(st, "styleId")
            if not sid:
                continue
            name_el = st.find(f"{W}name")
            sname = _attr(name_el, "val") or sid
            based_el = st.find(f"{W}basedOn")
            based_on = _attr(based_el, "val")

            outline_lvl: int | None = None
            ppr = st.find(f"{W}pPr")
            if ppr is not None:
                ol = ppr.find(f"{W}outlineLvl")
                if ol is not None:
                    val = _attr(ol, "val")
                    if val is not None and val.isdigit():
                        outline_lvl = int(val) + 1  # 0-based -> H1..H6

            lower = f"{sid} {sname}".lower()
            is_code = any(k in lower for k in ("code", "verbatim", "preformatted", "listing", "代码", "代碼", "程式碼"))
            is_quote = any(k in lower for k in ("quote", "blockquote", "引用", "引文", "引言"))

            style_num_id: str | None = None
            style_ilvl: int = 0
            if ppr is not None:
                snp = ppr.find(f"{W}numPr")
                if snp is not None:
                    style_num_id = _attr(snp.find(f"{W}numId"), "val")
                    style_ilvl = int(_attr(snp.find(f"{W}ilvl"), "val") or "0")

            self.styles[sid] = {
                "name": sname,
                "outline_lvl": outline_lvl,
                "is_code": is_code,
                "is_quote": is_quote,
                "based_on": based_on,
                "num_id": style_num_id,
                "ilvl": style_ilvl,
            }

    def _load_numbering(self) -> None:
        root = self._read_xml("word/numbering.xml")
        if root is None:
            return
        for ab in root.findall(f"{W}abstractNum"):
            ab_id = _attr(ab, "abstractNumId")
            if not ab_id:
                continue
            levels: dict[int, str] = {}
            for lvl in ab.findall(f"{W}lvl"):
                ilvl_s = _attr(lvl, "ilvl")
                if ilvl_s is None or not ilvl_s.isdigit():
                    continue
                nfmt_el = lvl.find(f"{W}numFmt")
                nfmt = _attr(nfmt_el, "val") or "bullet"
                levels[int(ilvl_s)] = nfmt
            self.abstract_levels[ab_id] = levels

        for num in root.findall(f"{W}num"):
            num_id = _attr(num, "numId")
            ab_ref = num.find(f"{W}abstractNumId")
            ab_id = _attr(ab_ref, "val")
            if num_id and ab_id:
                self.num_to_abstract[num_id] = ab_id

    def _load_notes(self, path: str, target: dict[str, str], tag: str) -> None:
        root = self._read_xml(path)
        if root is None:
            return
        for note in root.findall(f"{W}{tag}"):
            nid = _attr(note, "id")
            ntype = _attr(note, "type")
            if not nid or ntype in ("separator", "continuationSeparator"):
                continue
            parts = []
            for p in note.findall(f"{W}p"):
                txt = self.render_paragraph_inline(p).strip()
                if txt:
                    parts.append(txt)
            if parts:
                target[nid] = " ".join(parts)

    def _load_comments(self) -> None:
        root = self._read_xml("word/comments.xml")
        if root is None:
            return
        for cm in root.findall(f"{W}comment"):
            cid = _attr(cm, "id")
            author = _attr(cm, "author") or ""
            if not cid:
                continue
            parts = [self.render_paragraph_inline(p).strip() for p in cm.findall(f"{W}p")]
            body = " ".join(p for p in parts if p)
            if body:
                self.comments[cid] = f"[{author}] {body}" if author else body

    def get_metadata(self) -> dict[str, str]:
        meta: dict[str, str] = {}
        root = self._read_xml("docProps/core.xml")
        if root is None:
            return meta
        for field_name in ("title", "creator", "subject", "description"):
            el = root.find(f"{DC}{field_name}")
            if el is not None and el.text and el.text.strip():
                key = "author" if field_name == "creator" else field_name
                meta[key] = el.text.strip()
        return meta

    def get_heading_level(self, p: ET.Element, style_id: str | None) -> int:
        # 1. Direct outlineLvl on paragraph
        ppr = p.find(f"{W}pPr")
        if ppr is not None:
            ol = ppr.find(f"{W}outlineLvl")
            if ol is not None:
                val = _attr(ol, "val")
                if val is not None and val.isdigit():
                    lvl = int(val) + 1
                    if 1 <= lvl <= 6:
                        return lvl

        # 2. Style name / inherited outlineLvl
        cur = style_id
        seen: set[str] = set()
        while cur and cur not in seen:
            seen.add(cur)
            st = self.styles.get(cur)
            if st is None:
                m = re.match(r"^(?:heading|标题|標題)\s*(\d)$", cur, re.I)
                if m:
                    return min(6, int(m.group(1)))
                break
            if st["outline_lvl"] is not None and 1 <= st["outline_lvl"] <= 6:
                return st["outline_lvl"]
            sname = st["name"]
            m = re.match(r"^(?:heading|标题|標題)\s*(\d)$", sname, re.I)
            if m:
                return min(6, int(m.group(1)))
            if sname.lower() in ("title", "文档标题", "文件標題"):
                return 1
            if sname.lower() in ("subtitle", "副标题", "副標題"):
                return 2
            cur = st["based_on"]
        return 0

    def is_code_style(self, style_id: str | None) -> bool:
        cur = style_id
        seen: set[str] = set()
        while cur and cur not in seen:
            seen.add(cur)
            st = self.styles.get(cur)
            if not st:
                break
            if st["is_code"]:
                return True
            cur = st["based_on"]
        return False

    def is_quote_style(self, style_id: str | None) -> bool:
        cur = style_id
        seen: set[str] = set()
        while cur and cur not in seen:
            seen.add(cur)
            st = self.styles.get(cur)
            if not st:
                break
            if st["is_quote"]:
                return True
            cur = st["based_on"]
        return False

    def get_list_info(self, p: ET.Element, style_id: str | None = None) -> tuple[str, int, bool] | None:
        """Return (numId, ilvl, is_ordered) if paragraph is a list item."""
        num_id: str | None = None
        ilvl = 0
        ppr = p.find(f"{W}pPr")
        if ppr is not None:
            num_pr = ppr.find(f"{W}numPr")
            if num_pr is not None:
                num_id = _attr(num_pr.find(f"{W}numId"), "val")
                ilvl = int(_attr(num_pr.find(f"{W}ilvl"), "val") or "0")

        if not num_id and style_id:
            cur: str | None = style_id
            seen: set[str] = set()
            while cur and cur not in seen:
                seen.add(cur)
                st = self.styles.get(cur)
                if not st:
                    break
                if st.get("num_id"):
                    num_id = st["num_id"]
                    ilvl = int(st.get("ilvl", 0))
                    break
                sname_l = st["name"].lower()
                if "list bullet" in sname_l:
                    return f"style:{cur}", 0, False
                if "list number" in sname_l:
                    return f"style:{cur}", 0, True
                cur = st["based_on"]

        if not num_id or num_id == "0":
            return None
        ab_id = self.num_to_abstract.get(num_id)
        nfmt = self.abstract_levels.get(ab_id or "", {}).get(ilvl, "bullet")
        is_ordered = nfmt not in ("bullet", "none", "")
        return num_id, ilvl, is_ordered

    def _extract_rel_image(self, rel_id: str | None, alt: str = "") -> str:
        if not rel_id or rel_id not in self.rels:
            return ""
        target, _mode = self.rels[rel_id]
        zip_member = target.lstrip("/")
        if not zip_member.startswith("word/"):
            zip_member = f"word/{zip_member}"
        try:
            img_bytes = self.zf.read(zip_member)
        except KeyError:
            return f"![{alt or Path(zip_member).name}]({zip_member})"
        return self.image_collector.add_image(
            img_bytes,
            alt=alt,
            preferred_name=Path(zip_member).name,
        )

    def _extract_drawing(self, elem: ET.Element) -> str:
        """Extract DrawingML image reference or save image file + optional VLM caption."""
        blip = elem.find(f".//{A}blip")
        if blip is None:
            return ""
        embed_id = blip.attrib.get(f"{R}embed") or blip.attrib.get(f"{R}link")
        if not embed_id:
            svg_blip = blip.find(f".//{ASVG}svgBlip")
            if svg_blip is not None:
                embed_id = svg_blip.attrib.get(f"{R}embed") or svg_blip.attrib.get(f"{R}link")
        doc_pr = elem.find(f".//{WP}docPr")
        alt = ""
        if doc_pr is not None:
            alt = (doc_pr.attrib.get("descr") or doc_pr.attrib.get("name") or "").strip()
        return self._extract_rel_image(embed_id, alt=alt)

    def _extract_pict(self, elem: ET.Element) -> str:
        """Extract legacy VML <w:pict><v:imagedata> images."""
        imagedata = elem.find(f".//{V}imagedata")
        if imagedata is None:
            return ""
        rel_id = imagedata.attrib.get(f"{R}id") or imagedata.attrib.get("id")
        alt = imagedata.attrib.get("{urn:schemas-microsoft-com:office:office}title", "")
        return self._extract_rel_image(rel_id, alt=alt)

    def _render_run(self, r: ET.Element, suppress_format: bool = False) -> str:
        rpr = r.find(f"{W}rPr")
        bold = _bool_prop(rpr, "b") or _bool_prop(rpr, "bCs")
        italic = _bool_prop(rpr, "i") or _bool_prop(rpr, "iCs")
        strike = _bool_prop(rpr, "strike") or _bool_prop(rpr, "dstrike")
        is_mono = False
        if rpr is not None:
            rfonts = rpr.find(f"{W}rFonts")
            if rfonts is not None:
                for attr_k in ("ascii", "hAnsi", "cs"):
                    fname = _attr(rfonts, attr_k)
                    if fname and fname.lower() in _MONO_FONTS:
                        is_mono = True
                        break

        parts: list[str] = []
        for child in r:
            tag = child.tag
            if tag == f"{W}t":
                if child.text:
                    parts.append(child.text)
            elif tag == f"{W}tab":
                parts.append("    ")
            elif tag in (f"{W}br", f"{W}cr"):
                parts.append("\n")
            elif tag == f"{W}drawing":
                img_md = self._extract_drawing(child)
                if img_md:
                    parts.append(img_md)
            elif tag == f"{W}pict":
                img_md = self._extract_pict(child)
                if img_md:
                    parts.append(img_md)
            elif tag == f"{W}footnoteReference":
                fid = _attr(child, "id")
                if fid and fid in self.footnotes:
                    parts.append(f"[^{fid}]")
            elif tag == f"{W}endnoteReference":
                eid = _attr(child, "id")
                if eid and eid in self.endnotes:
                    parts.append(f"[^e{eid}]")
            elif tag == f"{W}commentReference":
                cid = _attr(child, "id")
                if cid and cid in self.comments:
                    parts.append(f"[^c{cid}]")

        text = "".join(parts)
        if not text:
            return ""
        if suppress_format or not text.strip():
            return text

        # Preserve leading/trailing spaces outside Markdown emphasis markers
        lead = text[: len(text) - len(text.lstrip(" "))]
        trail = text[len(text.rstrip(" ")) :]
        core = text.strip(" ")
        if not core:
            return text

        if is_mono and "`" not in core and "\n" not in core:
            core = f"`{core}`"
        else:
            if bold and italic:
                core = f"***{core}***"
            elif bold:
                core = f"**{core}**"
            elif italic:
                core = f"*{core}*"
            if strike:
                core = f"~~{core}~~"
        return f"{lead}{core}{trail}"

    def render_paragraph_inline(self, p: ET.Element, suppress_format: bool = False) -> str:
        parts: list[str] = []
        # Track simple HYPERLINK fields (<w:fldChar begin> ... <w:instrText> ... <w:fldChar separate> ... <w:fldChar end>)
        in_field = False
        field_phase = ""
        field_instr = ""
        field_text: list[str] = []

        for child in p:
            tag = child.tag
            if tag == f"{W}hyperlink":
                rid = child.attrib.get(f"{R}id")
                anchor = _attr(child, "anchor")
                link_text = "".join(self._render_run(r, suppress_format) for r in child.findall(f"{W}r")).strip()
                url = ""
                if rid and rid in self.rels:
                    url = self.rels[rid][0]
                elif anchor:
                    url = f"#{anchor}"
                if link_text and url:
                    parts.append(f"[{link_text}]({url})")
                elif link_text:
                    parts.append(link_text)
            elif tag == f"{W}r":
                fld_char = child.find(f"{W}fldChar")
                instr_el = child.find(f"{W}instrText")
                if fld_char is not None:
                    ftype = _attr(fld_char, "fldCharType")
                    if ftype == "begin":
                        in_field = True
                        field_phase = "instr"
                        field_instr = ""
                        field_text = []
                        continue
                    if ftype == "separate" and in_field:
                        field_phase = "result"
                        continue
                    if ftype == "end" and in_field:
                        m = re.search(r'HYPERLINK\s+"([^"]+)"', field_instr)
                        rendered = "".join(field_text).strip()
                        if m and rendered:
                            parts.append(f"[{rendered}]({m.group(1)})")
                        elif rendered:
                            parts.append(rendered)
                        in_field = False
                        field_phase = ""
                        continue
                if in_field:
                    if field_phase == "instr" and instr_el is not None and instr_el.text:
                        field_instr += instr_el.text
                    elif field_phase == "result":
                        field_text.append(self._render_run(child, suppress_format))
                    continue
                parts.append(self._render_run(child, suppress_format))
            elif tag == f"{M}oMath":
                latex = _omml_to_latex(child).strip()
                if latex:
                    parts.append(f"${latex}$")
            elif tag == f"{M}oMathPara":
                eqs = [_omml_to_latex(om).strip() for om in child.findall(f"{M}oMath")]
                eq_str = " ".join(e for e in eqs if e)
                if eq_str:
                    parts.append(f"$${eq_str}$$")
            elif tag in (f"{W}ins", f"{W}moveTo"):  # Tracked insertion / move destination
                for sub_r in child.findall(f"{W}r"):
                    parts.append(self._render_run(sub_r, suppress_format))
            elif tag == f"{W}ruby":  # CJK phonetic ruby: extract base text only
                rbase = child.find(f"{W}rubyBase")
                if rbase is not None:
                    for sub_r in rbase.findall(f"{W}r"):
                        parts.append(self._render_run(sub_r, suppress_format))

        out = "".join(parts)
        if not suppress_format and ("*" in out or "~" in out):
            out = out.replace("******", "").replace("****", "").replace("~~~~", "")
            out = re.sub(r"(?<!\*)\*\*(?!\*)", "", out) if False else out
        return out

    def _iter_table_children(self, container: ET.Element, target_tag: str):
        for child in container:
            if child.tag == target_tag:
                yield child
            elif child.tag == f"{W}sdt":
                sc = child.find(f"{W}sdtContent")
                if sc is not None:
                    yield from self._iter_table_children(sc, target_tag)
            elif child.tag in (f"{W}ins", f"{W}smartTag", f"{W}customXml"):
                yield from self._iter_table_children(child, target_tag)

    def _flatten_nested_table(self, tbl: ET.Element, depth: int = 0) -> str:
        if depth > 64:
            return ""
        nested_rows: list[str] = []
        for ntr in self._iter_table_children(tbl, f"{W}tr"):
            ntexts: list[str] = []
            for ntc in self._iter_table_children(ntr, f"{W}tc"):
                parts: list[str] = []
                for child in self._iter_block_elements(ntc):
                    if child.tag == f"{W}p":
                        t = self.render_paragraph_inline(child).strip()
                        if t:
                            parts.append(t)
                    elif child.tag == f"{W}tbl":
                        ft = self._flatten_nested_table(child, depth + 1)
                        if ft:
                            parts.append(ft)
                if parts:
                    ntexts.append(" ".join(parts))
            if ntexts:
                nested_rows.append(" / ".join(ntexts))
        return "; ".join(nested_rows)

    def render_table(self, tbl: ET.Element) -> str:
        grid: list[list[str]] = []
        vmerge_values: dict[int, str] = {}

        for tr in self._iter_table_children(tbl, f"{W}tr"):
            row_cells: list[str] = []
            col_idx = 0
            for tc in self._iter_table_children(tr, f"{W}tc"):
                tc_pr = tc.find(f"{W}tcPr")
                span = 1
                vmerge_state: str | None = None
                if tc_pr is not None:
                    gs = tc_pr.find(f"{W}gridSpan")
                    if gs is not None:
                        val = _attr(gs, "val")
                        if val and val.isdigit():
                            span = max(1, int(val))
                    vm = tc_pr.find(f"{W}vMerge")
                    if vm is not None:
                        vmerge_state = _attr(vm, "val") or "continue"

                cell_paras: list[str] = []
                for child in self._iter_block_elements(tc):
                    if child.tag == f"{W}p":
                        txt = self.render_paragraph_inline(child).strip()
                        if txt:
                            cell_paras.append(txt)
                    elif child.tag == f"{W}tbl":
                        ft = self._flatten_nested_table(child, depth=1)
                        if ft:
                            cell_paras.append(ft)

                cell_text = "\n".join(cell_paras)
                if vmerge_state == "restart":
                    vmerge_values[col_idx] = cell_text
                elif vmerge_state == "continue" and not cell_text:
                    cell_text = vmerge_values.get(col_idx, "")

                row_cells.append(cell_text)
                for _ in range(span - 1):
                    row_cells.append("")
                col_idx += span

            if any(c.strip() for c in row_cells):
                grid.append(row_cells)

        return format_markdown_table(grid)

    def _iter_block_elements(self, container: ET.Element):
        """Yield <w:p> and <w:tbl> recursively across <w:sdt>, <w:ins>, <w:smartTag>, <w:customXml>, and textboxes."""
        for child in container:
            tag = child.tag
            if tag in (f"{W}del", f"{W}moveFrom"):
                continue
            if tag in (f"{W}p", f"{W}tbl"):
                yield child
                # Also yield any textboxes (<w:txbxContent>) embedded inside a paragraph (skipping mc:Fallback duplicates)
                if tag == f"{W}p":
                    yield from self._iter_textboxes(child)
            elif tag == f"{W}sdt":
                sdt_content = child.find(f"{W}sdtContent")
                if sdt_content is not None:
                    yield from self._iter_block_elements(sdt_content)
            elif tag in (f"{W}ins", f"{W}smartTag", f"{W}customXml", f"{W}sdtContent"):
                yield from self._iter_block_elements(child)

    def _iter_textboxes(self, elem: ET.Element):
        """Extract <w:p>/<w:tbl> inside <w:txbxContent>, preferring <mc:Choice> over <mc:Fallback>."""
        for child in elem:
            if child.tag == f"{MC}AlternateContent":
                choice = child.find(f"{MC}Choice")
                if choice is not None:
                    yield from self._iter_textboxes(choice)
                else:
                    fb = child.find(f"{MC}Fallback")
                    if fb is not None:
                        yield from self._iter_textboxes(fb)
            elif child.tag == f"{W}drawing" and self.options.strip_watermarks:
                doc_pr = child.find(f".//{WP}docPr")
                if doc_pr is not None:
                    label = f"{doc_pr.attrib.get('name', '')} {doc_pr.attrib.get('descr', '')}".lower()
                    if "watermark" in label or "水印" in label:
                        continue
                yield from self._iter_textboxes(child)
            elif child.tag == f"{W}txbxContent":
                yield from self._iter_block_elements(child)
            elif child.tag not in (f"{W}del", f"{W}moveFrom"):
                yield from self._iter_textboxes(child)

    def _render_container_blocks(self, container: ET.Element) -> list[str]:
        blocks: list[str] = []
        code_buf: list[str] = []
        list_buf: list[str] = []

        def flush_code() -> None:
            if code_buf:
                blocks.append("```\n" + "\n".join(code_buf) + "\n```")
                code_buf.clear()

        def flush_list() -> None:
            if list_buf:
                blocks.append("\n".join(list_buf))
                list_buf.clear()

        for child in self._iter_block_elements(container):
            if child.tag == f"{W}tbl":
                flush_code()
                flush_list()
                if self.options.preserve_tables:
                    tbl_md = self.render_table(child)
                    if tbl_md:
                        blocks.append(tbl_md)
                continue

            if child.tag != f"{W}p":
                continue

            ppr = child.find(f"{W}pPr")
            pstyle = ppr.find(f"{W}pStyle") if ppr is not None else None
            style_id = _attr(pstyle, "val")

            if self.is_code_style(style_id):
                flush_list()
                raw_line = self.render_paragraph_inline(child, suppress_format=True)
                code_buf.append(raw_line)
                continue
            flush_code()

            heading_lvl = self.get_heading_level(child, style_id)
            if heading_lvl > 0:
                flush_list()
                text = self.render_paragraph_inline(child, suppress_format=True).strip()
                if text:
                    blocks.append(f"{'#' * heading_lvl} {text}")
                continue

            list_info = self.get_list_info(child, style_id)
            if list_info is not None:
                num_id, ilvl, is_ordered = list_info
                text = self.render_paragraph_inline(child).strip()
                if text:
                    indent = "  " * ilvl
                    if is_ordered:
                        key = (num_id, ilvl)
                        self.list_counters[key] = self.list_counters.get(key, 0) + 1
                        for k in list(self.list_counters.keys()):
                            if k[0] == num_id and k[1] > ilvl:
                                del self.list_counters[k]
                        marker = f"{self.list_counters[key]}."
                    else:
                        marker = "-"
                    list_buf.append(f"{indent}{marker} {text}")
                continue
            flush_list()

            text = self.render_paragraph_inline(child).strip()
            if not text:
                continue
            if self.is_quote_style(style_id):
                quoted = "\n".join(f"> {ln}" for ln in text.split("\n"))
                blocks.append(quoted)
            else:
                blocks.append(text)

        flush_code()
        flush_list()
        return blocks

    def _collect_headers_footers(self, prefix: str) -> list[str]:
        parts = sorted(
            n for n in self.zf.namelist()
            if n.startswith(f"word/{prefix}") and n.endswith(".xml")
        )
        seen: set[str] = set()
        collected: list[str] = []
        base_rels = self.rels
        for part in parts:
            root = self._read_xml(part)
            if root is None:
                continue
            part_name = Path(part).name
            part_rels = self._read_rels_map(f"word/_rels/{part_name}.rels")
            self.rels = {**base_rels, **part_rels} if part_rels else base_rels
            try:
                blks = self._render_container_blocks(root)
            finally:
                self.rels = base_rels
            for blk in blks:
                clean_b = blk.strip()
                # Skip standalone page number artifacts
                if not clean_b or re.fullmatch(r"(?:page\s*)?\d+(?:\s*(?:/|of)\s*\d+)?", clean_b, re.I):
                    continue
                if clean_b not in seen:
                    seen.add(clean_b)
                    collected.append(clean_b)
        return collected

    def convert(self) -> str:
        doc_root = self._read_xml("word/document.xml")
        if doc_root is None:
            raise ValueError("Invalid DOCX file: missing word/document.xml.")
        body = doc_root.find(f"{W}body")
        if body is None:
            return ""

        body_blocks = self._render_container_blocks(body)
        blocks: list[str] = []

        # Include substantive headers/footers (deduplicated, page numbers stripped)
        header_blocks = self._collect_headers_footers("header")
        footer_blocks = self._collect_headers_footers("footer")
        if header_blocks:
            blocks.extend(header_blocks)
        blocks.extend(body_blocks)
        if footer_blocks:
            blocks.extend(footer_blocks)

        # Append footnotes and endnotes
        notes_section: list[str] = []
        for fid, ftext in self.footnotes.items():
            notes_section.append(f"[^{fid}]: {ftext}")
        for eid, etext in self.endnotes.items():
            notes_section.append(f"[^e{eid}]: {etext}")
        for cid, ctext in self.comments.items():
            notes_section.append(f"[^c{cid}]: {ctext}")
        if notes_section:
            blocks.append("\n".join(notes_section))

        return "\n\n".join(blocks)


def docx_to_markdown(
    source: str | Path | bytes,
    *,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Convert a .docx file or raw bytes to clean Markdown using only Python stdlib."""
    opts = options or ConvertOptions()
    raw, src_path = read_input_bytes(source)

    if not raw.startswith(b"PK\x03\x04"):
        raise ValueError("Input does not appear to be a valid DOCX/ZIP archive.")

    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        ctx = _DocxContext(zf, opts)
        md = ctx.convert()
        if opts.normalize_whitespace:
            md = clean_markdown(md)
        return ConvertResult(
            markdown=md,
            source_format="docx",
            source_path=src_path,
            page_count=0,
            metadata=ctx.get_metadata(),
            warnings=ctx.warnings,
            extracted_images=ctx.image_collector.saved_paths,
            images=ctx.image_collector.image_assets,
        )
