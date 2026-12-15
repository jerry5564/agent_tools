"""Unified file-to-images entrypoint (PDF, DOCX, DOC) and backend diagnostics."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from .models import RenderOptions, RenderResult
from .office_renderer import _find_libreoffice, _has_pillow, doc_to_images, docx_to_images
from .pdf_renderer import _find_pdftoppm, _has_pypdfium2, pdf_to_images


def list_available_backends() -> dict[str, bool]:
    """Inspect which optional rendering backends are available in the current runtime."""
    return {
        "pypdfium2": _has_pypdfium2(),
        "pdftoppm": bool(_find_pdftoppm()),
        "libreoffice": bool(_find_libreoffice()),
        "pillow": _has_pillow(),
        "embedded_pdf_images": True,
    }


def _sniff_format(source: str | Path | bytes, file_format: str | None) -> str:
    fmt = (file_format or "").strip().lower().lstrip(".")
    if not fmt and isinstance(source, (str, Path)):
        fmt = Path(source).suffix.lower().lstrip(".")
    if fmt:
        return fmt

    raw = bytes(source) if isinstance(source, (bytes, bytearray)) else Path(source).read_bytes()
    head = raw[:512].lstrip()
    if raw[:8].startswith(b"%PDF"):
        return "pdf"
    if raw[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                if "word/document.xml" in set(zf.namelist()):
                    return "docx"
        except zipfile.BadZipFile:
            pass
    if raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" or head.lower().startswith(b"{\\rtf"):
        return "doc"
    return ""


def file_to_images(
    source: str | Path | bytes,
    *,
    file_format: str | None = None,
    options: RenderOptions | None = None,
) -> RenderResult:
    """Auto-detect document format (PDF, DOCX, DOC) and render pages to images for Vision LLMs."""
    fmt = _sniff_format(source, file_format)
    if fmt == "pdf":
        return pdf_to_images(source, options=options)
    if fmt == "docx":
        return docx_to_images(source, options=options)
    if fmt in ("doc", "rtf"):
        return doc_to_images(source, options=options)
    raise ValueError(
        f"Unsupported or undetectable format for file_to_images: {fmt!r}. "
        "Currently supported formats: pdf, docx, doc."
    )
