"""Zero-dependency pure-Python EPUB (EPUB2 / EPUB3) to Markdown converter.

Reads ``META-INF/container.xml`` and the OPF package document directly via ``zipfile``
and ``xml.etree.ElementTree``, extracts Dublin Core metadata, walks chapters in exact
``<spine>`` reading order, converts each XHTML chapter via ``html2md``, and resolves
embedded book images via ``ImageCollector``.
"""

from __future__ import annotations

import io
import posixpath
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from ..common import ConvertOptions, ConvertResult, clean_markdown, read_input_bytes
from ..html2md import html_fragment_to_markdown
from ..html2md.converter import decode_html_bytes
from ..images import ImageCollector


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _find_opf_path(zf: zipfile.ZipFile) -> str | None:
    if "META-INF/container.xml" in zf.namelist():
        try:
            root = ET.fromstring(zf.read("META-INF/container.xml"))
            for elem in root.iter():
                if _local_name(elem.tag) == "rootfile":
                    fp = elem.attrib.get("full-path")
                    if fp:
                        return fp
        except ET.ParseError:
            pass
    for name in zf.namelist():
        if name.lower().endswith(".opf"):
            return name
    return None


def _resolve_zip_path(base_dir: str, rel_href: str, namemap: dict[str, str]) -> str | None:
    clean_href = unquote(rel_href.split("#", 1)[0].split("?", 1)[0]).strip()
    if not clean_href:
        return None
    joined = posixpath.normpath(posixpath.join(base_dir, clean_href)) if base_dir else posixpath.normpath(clean_href)
    joined = joined.lstrip("/")
    if joined in namemap:
        return namemap[joined]
    if joined.lower() in namemap:
        return namemap[joined.lower()]
    return None


def epub_to_markdown(
    source: str | Path | bytes,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Convert an EPUB2/EPUB3 e-book file or bytes into structured Markdown."""
    opts = options or ConvertOptions()
    raw, src_path = read_input_bytes(source)

    try:
        zf = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ValueError("Invalid EPUB archive (not a valid ZIP file).") from exc

    warnings: list[str] = []
    metadata: dict[str, Any] = {}
    collector = ImageCollector(opts, prefix="epub_img")

    with zf:
        namelist = zf.namelist()
        namemap: dict[str, str] = {}
        for n in namelist:
            namemap[n] = n
            namemap[n.lower()] = n

        opf_path = _find_opf_path(zf)
        spine_files: list[str] = []

        if opf_path and opf_path in zf.namelist():
            opf_dir = posixpath.dirname(opf_path)
            try:
                opf_root = ET.fromstring(zf.read(opf_path))
                manifest: dict[str, tuple[str, str]] = {}  # id -> (href, media_type)

                for elem in opf_root.iter():
                    lname = _local_name(elem.tag)
                    if lname in ("title", "creator", "language", "publisher", "date", "description", "identifier"):
                        val = (elem.text or "").strip()
                        if val and lname not in metadata:
                            metadata[lname] = val
                    elif lname == "item":
                        item_id = elem.attrib.get("id", "")
                        href = elem.attrib.get("href", "")
                        mtype = elem.attrib.get("media-type", "")
                        if item_id and href:
                            manifest[item_id] = (href, mtype)
                    elif lname == "itemref":
                        idref = elem.attrib.get("idref", "")
                        if idref in manifest:
                            href, mtype = manifest[idref]
                            if not mtype or "html" in mtype or "xml" in mtype:
                                resolved = _resolve_zip_path(opf_dir, href, namemap)
                                if resolved:
                                    spine_files.append(resolved)
            except ET.ParseError as exc:
                warnings.append(f"OPF parse error: {exc}")

        if not spine_files:
            # Fallback: collect all xhtml/html files in sorted archive order
            spine_files = sorted(
                n for n in namelist if n.lower().endswith((".xhtml", ".html", ".htm"))
            )
            if not spine_files:
                warnings.append("No readable XHTML/HTML spine items found in EPUB.")

        total_chapters = len(spine_files)
        if opts.max_pages is not None and opts.max_pages > 0:
            spine_files = spine_files[: opts.max_pages]

        sections: list[str] = []
        title = metadata.get("title", "").strip()
        creator = metadata.get("creator", "").strip()
        if title:
            sections.append(f"# {title}")
        if creator:
            sections.append(f"*Author: {creator}*")

        chapter_mds: list[str] = []
        for chap_path in spine_files:
            chap_dir = posixpath.dirname(chap_path)

            def _resolve_epub_img(src: str, alt: str, _base: str = chap_dir) -> str | None:
                if src.startswith(("http://", "https://", "data:")):
                    return None
                target = _resolve_zip_path(_base, src, namemap)
                if not target:
                    return None
                try:
                    img_bytes = zf.read(target)
                except KeyError:
                    return None
                return collector.add_image(
                    img_bytes,
                    alt=alt or Path(target).stem,
                    preferred_name=Path(target).name,
                )

            try:
                chap_bytes = zf.read(chap_path)
            except KeyError:
                continue
            html_text, _ = decode_html_bytes(chap_bytes)
            chap_md, _ = html_fragment_to_markdown(
                html_text,
                options=opts,
                collector=collector,
                image_resolver=_resolve_epub_img,
            )
            if chap_md.strip():
                chapter_mds.append(chap_md.strip())

        separator = "\n\n---\n\n" if opts.include_page_breaks else "\n\n"
        if chapter_mds:
            sections.append(separator.join(chapter_mds))

    metadata["chapter_count"] = total_chapters

    return ConvertResult(
        markdown=clean_markdown("\n\n".join(sections)),
        source_format="epub",
        source_path=src_path,
        page_count=len(spine_files),
        metadata=metadata,
        warnings=warnings,
        extracted_images=collector.saved_paths,
        images=collector.image_assets,
    )
