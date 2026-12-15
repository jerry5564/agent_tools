"""agent_tools: Zero-dependency pure-Python document-to-Markdown converters."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from .agent_interface import dispatch_tool_call, get_tool_schemas
from .common import ConvertOptions, ConvertResult, ImageCaptioner
from .doc2md import doc_to_markdown
from .docx2md import docx_to_markdown
from .pdf2md import pdf_to_markdown
from .pptx2md import pptx_to_markdown
from .xlsx2md import xlsx_to_markdown

__version__ = "0.2.1"

__all__ = [
    "__version__",
    "ConvertOptions",
    "ConvertResult",
    "ImageCaptioner",
    "pdf_to_markdown",
    "docx_to_markdown",
    "doc_to_markdown",
    "xlsx_to_markdown",
    "pptx_to_markdown",
    "convert_to_markdown",
    "get_tool_schemas",
    "dispatch_tool_call",
]


def _sniff_ooxml_format(raw: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as zf:
            names = set(zf.namelist())
            if "word/document.xml" in names:
                return "docx"
            if "xl/workbook.xml" in names:
                return "xlsx"
            if "ppt/presentation.xml" in names:
                return "pptx"
    except zipfile.BadZipFile:
        pass
    return ""


def convert_to_markdown(
    source: str | Path | bytes,
    *,
    file_format: str | None = None,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Auto-detect document format (PDF, DOCX, DOC, XLSX, PPTX) and convert to Markdown."""
    fmt = (file_format or "").lower().lstrip(".")
    if not fmt and isinstance(source, (str, Path)):
        fmt = Path(source).suffix.lower().lstrip(".")

    if not fmt and isinstance(source, (bytes, bytearray)):
        raw = bytes(source)
        if raw[:8].startswith(b"%PDF"):
            fmt = "pdf"
        elif raw[:4] == b"PK\x03\x04":
            fmt = _sniff_ooxml_format(raw)
        elif raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" or raw[:16].lstrip().startswith(b"{\\rtf"):
            fmt = "doc"

    if fmt == "pdf":
        return pdf_to_markdown(source, options=options)
    if fmt == "docx":
        return docx_to_markdown(source, options=options)
    if fmt == "doc":
        return doc_to_markdown(source, options=options)
    if fmt == "xlsx":
        return xlsx_to_markdown(source, options=options)
    if fmt == "pptx":
        return pptx_to_markdown(source, options=options)
    raise ValueError(
        f"Unsupported or undetectable document format: {fmt!r}. Expected 'pdf', 'docx', 'doc', 'xlsx', or 'pptx'."
    )
