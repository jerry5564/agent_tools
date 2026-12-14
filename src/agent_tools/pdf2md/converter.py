"""Public API for pure-Python PDF-to-Markdown conversion."""

from __future__ import annotations

from pathlib import Path

from ..common import ConvertOptions, ConvertResult, clean_markdown, read_input_bytes
from .layout import extract_page_spans, group_spans_into_lines, render_pages_to_markdown
from .lexer import PdfDocument


def pdf_to_markdown(
    source: str | Path | bytes,
    *,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Convert a PDF file or raw PDF bytes to clean Markdown without third-party dependencies."""
    opts = options or ConvertOptions()
    raw, src_path = read_input_bytes(source)

    if b"%PDF" not in raw[:1024]:
        raise ValueError("Input does not appear to be a valid PDF file (missing %PDF header).")

    doc = PdfDocument(raw)
    warnings: list[str] = []
    if doc.is_encrypted:
        warnings.append(
            "PDF is encrypted; pure-stdlib text extraction cannot decrypt password-protected streams."
        )

    pages = doc.get_pages()
    if opts.max_pages is not None and opts.max_pages > 0:
        pages = pages[: opts.max_pages]

    pages_lines = []
    scanned_pages: list[int] = []
    for idx, page in enumerate(pages, start=1):
        spans, img_count = extract_page_spans(doc, page)
        lines = group_spans_into_lines(spans)
        pages_lines.append(lines)
        if not lines and img_count > 0:
            scanned_pages.append(idx)

    if scanned_pages:
        warnings.append(
            f"Pages {scanned_pages} contain images but no selectable text; OCR or VLM fallback is recommended."
        )

    md = render_pages_to_markdown(
        pages_lines,
        include_page_breaks=opts.include_page_breaks,
        strip_headers_footers=opts.strip_headers_footers,
        preserve_tables=opts.preserve_tables,
    )
    if opts.normalize_whitespace:
        md = clean_markdown(md)

    return ConvertResult(
        markdown=md,
        source_format="pdf",
        source_path=src_path,
        page_count=len(pages),
        metadata=doc.get_metadata(),
        warnings=warnings,
    )
