"""Public API for pure-Python legacy .doc to Markdown conversion."""

from __future__ import annotations

from pathlib import Path

from ..common import ConvertOptions, ConvertResult, clean_markdown, read_input_bytes
from ..docx2md import docx_to_markdown
from .msdoc import parse_html_doc_to_markdown, parse_msdoc_binary, parse_rtf_to_markdown


def doc_to_markdown(
    source: str | Path | bytes,
    *,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Convert a legacy .doc file (OLE2 binary, RTF, HTML, or misnamed DOCX) to Markdown."""
    opts = options or ConvertOptions()
    raw, src_path = read_input_bytes(source)
    head = raw[:512].lstrip()

    if raw.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        md, meta, warnings, saved_paths, image_assets = parse_msdoc_binary(raw, options=opts)
        if opts.normalize_whitespace:
            md = clean_markdown(md)
        return ConvertResult(
            markdown=md,
            source_format="doc",
            source_path=src_path,
            page_count=0,
            metadata=meta,
            warnings=warnings,
            extracted_images=saved_paths,
            images=image_assets,
        )

    if raw.startswith(b"PK\x03\x04"):
        res = docx_to_markdown(raw, options=opts)
        res.source_path = src_path
        res.warnings.append("Input .doc file is actually a DOCX (OOXML) archive; routed to docx_to_markdown.")
        return res

    if head.startswith(b"{\\rtf"):
        md, meta, warnings, saved_paths, image_assets = parse_rtf_to_markdown(raw, options=opts)
        if opts.normalize_whitespace:
            md = clean_markdown(md)
        return ConvertResult(
            markdown=md,
            source_format="doc",
            source_path=src_path,
            page_count=0,
            metadata=meta,
            warnings=warnings,
            extracted_images=saved_paths,
            images=image_assets,
        )

    lower_head = head[:256].lower()
    if b"<html" in lower_head or b"<!doctype html" in lower_head or b"<body" in lower_head:
        md, meta, warnings, saved_paths, image_assets = parse_html_doc_to_markdown(raw, options=opts)
        if opts.normalize_whitespace:
            md = clean_markdown(md)
        return ConvertResult(
            markdown=md,
            source_format="doc",
            source_path=src_path,
            page_count=0,
            metadata=meta,
            warnings=warnings,
            extracted_images=saved_paths,
            images=image_assets,
        )

    raise ValueError("Unrecognized .doc format: expected OLE2 binary, RTF, HTML, or DOCX header.")
