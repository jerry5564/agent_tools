"""agent_tools: Zero-dependency pure-Python document-to-Markdown converters."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from .agent_interface import dispatch_tool_call, get_tool_schemas
from .common import ConvertOptions, ConvertResult, ImageCaptioner
from .csv2md import csv_to_markdown
from .doc2md import doc_to_markdown
from .doc2md.cfb import CompoundFile
from .docx2md import docx_to_markdown
from .eml2md import eml_to_markdown
from .epub2md import epub_to_markdown
from .file2img import (
    RenderedPage,
    RenderOptions,
    RenderResult,
    doc_to_images,
    docx_to_images,
    file_to_images,
    list_available_backends,
    pdf_to_images,
)
from .html2md import html_to_markdown
from .icons import (
    get_icon_data_uri,
    get_icon_metadata,
    get_icon_path,
    get_icon_svg,
    list_supported_icons,
)
from .pdf2md import pdf_to_markdown
from .pptx2md import pptx_to_markdown
from .xls2md import xls_to_markdown
from .vision import make_openai_vision_captioner
from .xlsx2md import xlsx_to_markdown

__version__ = "0.4.2"

__all__ = [
    "__version__",
    "ConvertOptions",
    "ConvertResult",
    "ImageCaptioner",
    "pdf_to_markdown",
    "docx_to_markdown",
    "doc_to_markdown",
    "xlsx_to_markdown",
    "xls_to_markdown",
    "pptx_to_markdown",
    "html_to_markdown",
    "eml_to_markdown",
    "epub_to_markdown",
    "csv_to_markdown",
    "convert_to_markdown",
    "RenderOptions",
    "RenderedPage",
    "RenderResult",
    "file_to_images",
    "pdf_to_images",
    "docx_to_images",
    "doc_to_images",
    "list_available_backends",
    "make_openai_vision_captioner",
    "get_tool_schemas",
    "dispatch_tool_call",
    "get_icon_path",
    "get_icon_svg",
    "get_icon_data_uri",
    "get_icon_metadata",
    "list_supported_icons",
]


def _sniff_zip_format(raw: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = set(zf.namelist())
            if "word/document.xml" in names:
                return "docx"
            if "xl/workbook.xml" in names:
                return "xlsx"
            if "ppt/presentation.xml" in names:
                return "pptx"
            if "META-INF/container.xml" in names or (
                "mimetype" in names and b"epub" in zf.read("mimetype").lower()
            ):
                return "epub"
    except zipfile.BadZipFile:
        pass
    return ""


def _sniff_ole2_format(raw: bytes) -> str:
    try:
        cfb = CompoundFile(raw)
        if any(cfb.has_stream(s) for s in ("Workbook", "WORKBOOK", "Book", "BOOK")):
            return "xls"
        if cfb.has_stream("WordDocument"):
            return "doc"
    except Exception:
        pass
    return "doc"


def convert_to_markdown(
    source: str | Path | bytes,
    *,
    file_format: str | None = None,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Auto-detect document format (PDF, DOCX, DOC, XLSX, XLS, PPTX, HTML, EML, EPUB, CSV/TSV) and convert to Markdown."""
    fmt = (file_format or "").lower().lstrip(".")
    if not fmt and isinstance(source, (str, Path)):
        fmt = Path(source).suffix.lower().lstrip(".")

    if not fmt and isinstance(source, (bytes, bytearray)):
        raw = bytes(source)
        head = raw[:512].lstrip()
        head_l = head.lower()
        if raw[:8].startswith(b"%PDF"):
            fmt = "pdf"
        elif raw[:4] == b"PK\x03\x04":
            fmt = _sniff_zip_format(raw)
        elif raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
            fmt = _sniff_ole2_format(raw)
        elif head_l.startswith(b"{\\rtf"):
            fmt = "doc"
        elif head_l.startswith((b"<!doctype html", b"<html", b"<head", b"<body")):
            fmt = "html"
        elif any(
            head_l.startswith(p)
            for p in (b"from:", b"return-path:", b"received:", b"mime-version:", b"delivered-to:", b"subject:")
        ):
            fmt = "eml"

    if fmt == "pdf":
        return pdf_to_markdown(source, options=options)
    if fmt == "docx":
        return docx_to_markdown(source, options=options)
    if fmt in ("doc", "rtf"):
        return doc_to_markdown(source, options=options)
    if fmt == "xlsx":
        return xlsx_to_markdown(source, options=options)
    if fmt == "xls":
        return xls_to_markdown(source, options=options)
    if fmt == "pptx":
        return pptx_to_markdown(source, options=options)
    if fmt in ("html", "htm", "xhtml"):
        return html_to_markdown(source, options=options)
    if fmt == "eml":
        return eml_to_markdown(source, options=options)
    if fmt == "epub":
        return epub_to_markdown(source, options=options)
    if fmt in ("csv", "tsv"):
        return csv_to_markdown(source, options=options)
    raise ValueError(
        f"Unsupported or undetectable document format: {fmt!r}. "
        "Expected one of: pdf, docx, doc, rtf, xlsx, xls, pptx, html, eml, epub, csv, tsv."
    )
