"""Zero-dependency pure-Python HTML/XHTML to structured Markdown converter.

Uses Python's stdlib ``html.parser`` to transform semantic HTML into clean Markdown:
- Strips boilerplate tags (<script>, <style>, <noscript>, <template>, <iframe>, <head>).
- Preserves headings (h1-h6), paragraphs, blockquotes, code blocks (with language hints),
  nested ordered/unordered lists, definition lists, links, inline emphasis, and strikethrough.
- Reconstructs HTML tables (including colspan/rowspan) into GitHub-Flavored Markdown tables.
- Extracts data:image/... base64 images via ImageCollector (and supports custom image_resolver
  callbacks for EPUB relative paths or EML cid: inline images).
"""

from __future__ import annotations

import base64
import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable
from urllib.parse import unquote

from ..common import (
    ConvertOptions,
    ConvertResult,
    clean_markdown,
    format_markdown_table,
    read_input_bytes,
)
from ..images import ImageCollector

ImageResolver = Callable[[str, str], str | None]

_SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "iframe", "object", "embed", "canvas"})
_VOID_TAGS = frozenset({"area", "base", "br", "col", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})
_HEADING_TAGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_BLOCK_TAGS = frozenset({
    "p", "div", "section", "article", "main", "header", "footer", "aside", "nav",
    "figure", "figcaption", "address", "details", "summary", "dl", "dt", "dd",
})
_CHARSET_RE = re.compile(rb'charset\s*=\s*["\']?([a-zA-Z0-9_\-]+)', re.IGNORECASE)
_DATA_URI_RE = re.compile(r"^data:([^;,]+)?(;base64)?,(.*)$", re.DOTALL | re.IGNORECASE)
_LANG_CLASS_RE = re.compile(r"(?:language|lang)-([a-zA-Z0-9_+#\-]+)")


def decode_html_bytes(raw: bytes) -> tuple[str, str]:
    """Decode raw HTML bytes honoring BOM, <meta charset>, UTF-8, GB18030, and Latin-1."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace"), "utf-16"

    head = raw[:4096]
    m = _CHARSET_RE.search(head)
    if m:
        enc = m.group(1).decode("ascii", errors="ignore").strip().lower()
        if enc:
            try:
                return raw.decode(enc), enc
            except (LookupError, UnicodeDecodeError):
                pass

    for enc in ("utf-8", "gb18030", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


@dataclass
class _TableCell:
    text: str = ""
    colspan: int = 1
    rowspan: int = 1
    is_header: bool = False


@dataclass
class _TableState:
    rows: list[list[_TableCell]] = field(default_factory=list)
    current_row: list[_TableCell] | None = None
    current_cell: _TableCell | None = None
    cell_buf: list[str] = field(default_factory=list)

    def render(self) -> str:
        if not self.rows:
            return ""
        # Expand colspan and rowspan into a rectangular 2D grid
        grid: list[list[str | None]] = []
        for r_idx, row in enumerate(self.rows):
            while len(grid) <= r_idx:
                grid.append([])
            c_idx = 0
            for cell in row:
                while c_idx < len(grid[r_idx]) and grid[r_idx][c_idx] is not None:
                    c_idx += 1
                cs = max(1, min(cell.colspan, 50))
                rs = max(1, min(cell.rowspan, 50))
                val = re.sub(r"\s+", " ", cell.text).strip()
                for dr in range(rs):
                    rr = r_idx + dr
                    while len(grid) <= rr:
                        grid.append([])
                    while len(grid[rr]) < c_idx + cs:
                        grid[rr].append(None)
                    for dc in range(cs):
                        if grid[rr][c_idx + dc] is None:
                            grid[rr][c_idx + dc] = val if (dr == 0 and dc == 0) else ""
                c_idx += cs

        final_rows: list[list[str]] = []
        for r in grid:
            str_row = [cell or "" for cell in r]
            if any(c.strip() for c in str_row):
                final_rows.append(str_row)
        if not final_rows:
            return ""
        # Single-column layout tables (common in HTML emails / old pages) -> plain paragraphs
        max_cols = max(len(r) for r in final_rows)
        if max_cols == 1:
            return "\n\n".join(r[0] for r in final_rows if r[0].strip())
        return format_markdown_table(final_rows)


class _MarkdownHTMLParser(HTMLParser):
    def __init__(
        self,
        *,
        options: ConvertOptions,
        collector: ImageCollector,
        image_resolver: ImageResolver | None = None,
    ) -> None:
        super().__init__(convert_charrefs=True)
        self.options = options
        self.collector = collector
        self.image_resolver = image_resolver

        self.out: list[str] = []
        self.metadata: dict[str, str] = {}
        self._skip_depth = 0
        self._in_title = False
        self._title_buf: list[str] = []
        self._in_pre = False
        self._pre_lang = ""
        self._pre_buf: list[str] = []
        self._in_code = False
        self._heading_level = 0
        self._heading_buf: list[str] = []
        self._blockquote_depth = 0
        self._bq_buffers: list[list[str]] = []
        self._list_stack: list[tuple[str, int]] = []  # ("ul"|"ol", counter)
        self._link_stack: list[tuple[str, list[str]]] = []  # (href, text_buf)
        self._table_stack: list[_TableState] = []
        self._in_svg = False

    def _target_out(self) -> list[str]:
        return self._bq_buffers[-1] if self._bq_buffers else self.out

    def _emit(self, text: str) -> None:
        if not text:
            return
        if self._in_pre:
            self._pre_buf.append(text)
            return
        if self._link_stack:
            self._link_stack[-1][1].append(text)
            return
        if self._table_stack and self._table_stack[-1].current_cell is not None:
            self._table_stack[-1].cell_buf.append(text)
            return
        if self._heading_level:
            self._heading_buf.append(text)
            return
        target = self._target_out()
        if text.startswith(("[", "![")) and target:
            prev = target[-1]
            if prev and (prev[-1] == ")" or prev[-1].isalnum()):
                target.append(" ")
        target.append(text)

    def _emit_block_break(self) -> None:
        if self._table_stack and self._table_stack[-1].current_cell is not None:
            self._table_stack[-1].cell_buf.append(" ")
            return
        if self._heading_level or self._link_stack:
            return
        target = self._target_out()
        if target and not target[-1].endswith("\n\n"):
            if target[-1].endswith("\n"):
                target.append("\n")
            else:
                target.append("\n\n")

    def _bq_prefix(self) -> str:
        return "> " * self._blockquote_depth if self._blockquote_depth > 0 else ""

    def _handle_img(self, attrs_map: dict[str, str]) -> None:
        src = (attrs_map.get("src") or attrs_map.get("data-src") or "").strip()
        alt = (attrs_map.get("alt") or attrs_map.get("title") or "").strip()
        if not src:
            return

        # 1. Custom resolver (e.g., EPUB ZIP relative path or EML cid: inline image)
        if self.image_resolver is not None:
            resolved = self.image_resolver(src, alt)
            if resolved is not None:
                if resolved:
                    self._emit(resolved)
                return

        # 2. Inline data:image/... URI
        m = _DATA_URI_RE.match(src)
        if m:
            mime = (m.group(1) or "image/png").strip().lower()
            is_b64 = bool(m.group(2))
            payload = m.group(3)
            if mime.startswith("image/"):
                try:
                    img_bytes = base64.b64decode(payload) if is_b64 else unquote(payload).encode("utf-8")
                    if img_bytes:
                        md = self.collector.add_image(img_bytes, mime=mime, alt=alt)
                        if md:
                            self._emit(md)
                            return
                except Exception:
                    return
            return

        # 3. Regular external or relative URL
        clean_alt = alt.replace("[", r"\[").replace("]", r"\]")
        self._emit(f"![{clean_alt}]({src})")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        attrs_map = {k.lower(): (v or "") for k, v in attrs}

        if tag == "meta":
            name = (attrs_map.get("name") or attrs_map.get("property") or "").lower()
            content = attrs_map.get("content", "").strip()
            if name in ("description", "author", "keywords", "og:title", "og:description") and content:
                self.metadata.setdefault(name, content)
            return

        if tag == "title":
            self._in_title = True
            self._title_buf = []
            return

        if tag in _SKIP_TAGS:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return

        if tag == "svg":
            self._in_svg = True
            aria = (attrs_map.get("aria-label") or "").strip()
            if aria:
                self._emit(f"[{aria}]")
            return
        if self._in_svg:
            return

        # Headings
        if tag in _HEADING_TAGS and not self._table_stack:
            self._emit_block_break()
            self._heading_level = _HEADING_TAGS[tag]
            self._heading_buf = []
            return

        # Preformatted code blocks
        if tag == "pre":
            self._emit_block_break()
            self._in_pre = True
            self._pre_lang = ""
            self._pre_buf = []
            cls = attrs_map.get("class", "")
            m = _LANG_CLASS_RE.search(cls)
            if m:
                self._pre_lang = m.group(1)
            return

        if tag == "code":
            if self._in_pre:
                cls = attrs_map.get("class", "")
                m = _LANG_CLASS_RE.search(cls)
                if m and not self._pre_lang:
                    self._pre_lang = m.group(1)
            else:
                self._in_code = True
                self._emit("`")
            return

        # Tables
        if tag == "table" and self.options.preserve_tables:
            self._emit_block_break()
            self._table_stack.append(_TableState())
            return

        if self._table_stack:
            ts = self._table_stack[-1]
            if tag == "tr":
                ts.current_row = []
                return
            if tag in ("td", "th"):
                if ts.current_row is None:
                    ts.current_row = []
                try:
                    cs = int(attrs_map.get("colspan") or "1")
                except ValueError:
                    cs = 1
                try:
                    rs = int(attrs_map.get("rowspan") or "1")
                except ValueError:
                    rs = 1
                ts.current_cell = _TableCell(colspan=cs, rowspan=rs, is_header=(tag == "th"))
                ts.cell_buf = []
                return

        # Lists
        if tag == "ul":
            if not self._list_stack:
                self._emit_block_break()
            self._list_stack.append(("ul", 0))
            return
        if tag == "ol":
            if not self._list_stack:
                self._emit_block_break()
            try:
                start = int(attrs_map.get("start") or "1") - 1
            except ValueError:
                start = 0
            self._list_stack.append(("ol", start))
            return
        if tag == "li":
            if self._list_stack:
                ltype, count = self._list_stack[-1]
                count += 1
                self._list_stack[-1] = (ltype, count)
                indent = "  " * (len(self._list_stack) - 1)
                bullet = f"{count}. " if ltype == "ol" else "- "
                if self.out and not self.out[-1].endswith("\n"):
                    self.out.append("\n")
                self.out.append(f"{self._bq_prefix()}{indent}{bullet}")
            return

        # Blockquotes
        if tag == "blockquote":
            self._emit_block_break()
            self._blockquote_depth += 1
            self._bq_buffers.append([])
            return

        # Links
        if tag == "a":
            href = (attrs_map.get("href") or "").strip()
            self._link_stack.append((href, []))
            return

        # Images
        if tag == "img":
            self._handle_img(attrs_map)
            return

        # Inline formatting
        if tag in ("strong", "b"):
            self._emit("**")
            return
        if tag in ("em", "i"):
            self._emit("*")
            return
        if tag in ("del", "s", "strike"):
            self._emit("~~")
            return
        if tag == "br":
            if self._table_stack and self._table_stack[-1].current_cell is not None:
                self._table_stack[-1].cell_buf.append("\n")
            elif self._in_pre:
                self._pre_buf.append("\n")
            else:
                self._emit("  \n" + self._bq_prefix())
            return
        if tag == "hr":
            self._emit_block_break()
            self._emit("---\n\n")
            return

        # Definition lists & generic block containers
        if tag == "dt":
            self._emit_block_break()
            self._emit("**")
            return
        if tag == "dd":
            self._emit("\n: ")
            return
        if tag in _BLOCK_TAGS:
            if not self._list_stack:
                self._emit_block_break()

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()

        if tag == "title":
            self._in_title = False
            title = re.sub(r"\s+", " ", "".join(self._title_buf)).strip()
            if title:
                self.metadata["title"] = title
            return

        if tag in _SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return

        if tag == "svg":
            self._in_svg = False
            return
        if self._in_svg:
            return

        if tag in _HEADING_TAGS and self._heading_level:
            text = re.sub(r"\s+", " ", "".join(self._heading_buf)).strip()
            level = self._heading_level
            self._heading_level = 0
            self._heading_buf = []
            if text:
                self._target_out().append(f"{'#' * level} {text}\n\n")
            return

        if tag == "pre" and self._in_pre:
            code_body = "".join(self._pre_buf).strip("\n")
            lang = self._pre_lang
            self._in_pre = False
            self._pre_lang = ""
            self._pre_buf = []
            if code_body:
                self._target_out().append(f"```{lang}\n{code_body}\n```\n\n")
            return

        if tag == "code":
            if not self._in_pre and self._in_code:
                self._in_code = False
                self._emit("`")
            return

        if tag == "a" and self._link_stack:
            href, buf = self._link_stack.pop()
            label = re.sub(r"\s+", " ", "".join(buf)).strip()
            if not label:
                return
            if href and not href.lower().startswith(("javascript:", "#")):
                if label == href:
                    self._emit(href)
                else:
                    self._emit(f"[{label}]({href})")
            else:
                self._emit(label)
            return

        if self._table_stack:
            ts = self._table_stack[-1]
            if tag in ("td", "th") and ts.current_cell is not None:
                ts.current_cell.text = "".join(ts.cell_buf).strip()
                if ts.current_row is not None:
                    ts.current_row.append(ts.current_cell)
                ts.current_cell = None
                ts.cell_buf = []
                return
            if tag == "tr" and ts.current_row is not None:
                if ts.current_row:
                    ts.rows.append(ts.current_row)
                ts.current_row = None
                return
            if tag == "table":
                finished = self._table_stack.pop()
                rendered = finished.render()
                if rendered:
                    if self._table_stack and self._table_stack[-1].current_cell is not None:
                        self._table_stack[-1].cell_buf.append(rendered)
                    else:
                        self._emit_block_break()
                        self._target_out().append(rendered + "\n\n")
                return

        if tag in ("ul", "ol") and self._list_stack:
            self._list_stack.pop()
            if not self._list_stack:
                self._emit_block_break()
            return

        if tag == "blockquote":
            self._blockquote_depth = max(0, self._blockquote_depth - 1)
            if self._bq_buffers:
                inner = clean_markdown("".join(self._bq_buffers.pop())).strip()
                if inner:
                    quoted = "\n".join(
                        ("> " + ln if ln.strip() else ">") for ln in inner.splitlines()
                    )
                    self._target_out().append(quoted + "\n\n")
            return

        if tag in ("strong", "b"):
            self._emit("**")
            return
        if tag in ("em", "i"):
            self._emit("*")
            return
        if tag in ("del", "s", "strike"):
            self._emit("~~")
            return
        if tag == "dt":
            self._emit("**")
            return
        if tag in _BLOCK_TAGS:
            if not self._list_stack:
                self._emit_block_break()

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_buf.append(data)
            return
        if self._skip_depth > 0 or self._in_svg:
            return
        if self._in_pre:
            self._pre_buf.append(data)
            return
        # Collapse HTML whitespace runs cleanly
        collapsed = re.sub(r"[ \t\r\n\u00a0]+", " ", data)
        if collapsed == " " and not self._link_stack and not self._heading_level:
            if not self.out or self.out[-1].endswith(("\n", " ")):
                return
        self._emit(collapsed)

    def handle_entityref(self, name: str) -> None:
        self.handle_data(html.unescape(f"&{name};"))

    def handle_charref(self, name: str) -> None:
        self.handle_data(html.unescape(f"&#{name};"))


def html_fragment_to_markdown(
    html_text: str,
    *,
    options: ConvertOptions | None = None,
    collector: ImageCollector | None = None,
    image_resolver: ImageResolver | None = None,
) -> tuple[str, dict[str, str]]:
    """Convert an HTML string to cleaned Markdown and extracted metadata."""
    opts = options or ConvertOptions()
    img_collector = collector or ImageCollector(opts, prefix="html_img")
    parser = _MarkdownHTMLParser(
        options=opts,
        collector=img_collector,
        image_resolver=image_resolver,
    )
    parser.feed(html_text)
    parser.close()

    # Post-clean empty formatting markers like **** or ** **
    raw_md = "".join(parser.out)
    raw_md = re.sub(r"\*\*\s*\*\*", "", raw_md)
    raw_md = re.sub(r"(?<!\*)\*\s*\*(?!\*)", "", raw_md)
    raw_md = re.sub(r"~~\s*~~", "", raw_md)
    return clean_markdown(raw_md), parser.metadata


def html_to_markdown(
    source: str | Path | bytes,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Convert an HTML/XHTML file or bytes into structured Markdown."""
    opts = options or ConvertOptions()
    raw, src_path = read_input_bytes(source)
    html_text, encoding = decode_html_bytes(raw)

    collector = ImageCollector(opts, prefix="html_img")
    md, metadata = html_fragment_to_markdown(html_text, options=opts, collector=collector)
    metadata["encoding"] = encoding

    # Prepend <title> as H1 if document doesn't already start with an H1
    title = metadata.get("title", "").strip()
    if title and not md.lstrip().startswith("# "):
        md = f"# {title}\n\n{md}" if md else f"# {title}\n"

    return ConvertResult(
        markdown=clean_markdown(md),
        source_format="html",
        source_path=src_path,
        page_count=1,
        metadata=metadata,
        warnings=[],
        extracted_images=collector.saved_paths,
        images=collector.image_assets,
    )
