"""agent_tools: Zero-dependency pure-Python document-to-Markdown converters."""

from __future__ import annotations

from pathlib import Path

from .agent_interface import dispatch_tool_call, get_tool_schemas
from .common import ConvertOptions, ConvertResult
from .doc2md import doc_to_markdown
from .docx2md import docx_to_markdown
from .pdf2md import pdf_to_markdown

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "ConvertOptions",
    "ConvertResult",
    "pdf_to_markdown",
    "docx_to_markdown",
    "doc_to_markdown",
    "convert_to_markdown",
    "get_tool_schemas",
    "dispatch_tool_call",
]


def convert_to_markdown(
    source: str | Path | bytes,
    *,
    file_format: str | None = None,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Auto-detect document format (PDF, DOCX, DOC) and convert to Markdown."""
    fmt = (file_format or "").lower().lstrip(".")
    if not fmt and isinstance(source, (str, Path)):
        fmt = Path(source).suffix.lower().lstrip(".")

    if not fmt and isinstance(source, (bytes, bytearray)):
        header = bytes(source[:8])
        if header.startswith(b"%PDF"):
            fmt = "pdf"
        elif header.startswith(b"PK\x03\x04"):
            fmt = "docx"
        elif header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1") or header.startswith(b"{\\rtf"):
            fmt = "doc"

    if fmt == "pdf":
        return pdf_to_markdown(source, options=options)
    if fmt == "docx":
        return docx_to_markdown(source, options=options)
    if fmt == "doc":
        return doc_to_markdown(source, options=options)
    raise ValueError(f"Unsupported or undetectable document format: {fmt!r}. Expected 'pdf', 'docx', or 'doc'.")
