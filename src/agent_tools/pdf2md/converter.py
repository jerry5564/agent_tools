"""Public API for pure-Python PDF-to-Markdown conversion."""

from __future__ import annotations

from pathlib import Path

from ..common import ConvertOptions, ConvertResult, clean_markdown, read_input_bytes
from ..images import ImageCollector
from .layout import (
    ImageAnchor,
    TableAnchor,
    TextSpan,
    extract_page_elements,
    extract_vector_grid_tables,
    filter_watermark_spans,
    group_spans_into_lines,
    render_pages_to_markdown,
)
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

    collector = ImageCollector(opts, prefix="pdf_img")
    pages_spans: list[list[TextSpan]] = []
    pages_images: list[list[ImageAnchor]] = []
    pages_img_counts: list[int] = []
    pages_vec_lines: list[tuple[list[tuple[float, float, float]], list[tuple[float, float, float]]]] = []
    watermark_counter = [0]
    unmapped_cids: set[str] = set()

    for idx, page in enumerate(pages, start=1):
        vec_lines: tuple[list[tuple[float, float, float]], list[tuple[float, float, float]]] = ([], [])
        spans, imgs, img_count = extract_page_elements(
            doc,
            page,
            page_num=idx,
            image_collector=collector,
            strip_watermarks=opts.strip_watermarks,
            watermark_counter=watermark_counter,
            unmapped_cid_orderings=unmapped_cids,
            vector_lines_out=vec_lines if opts.preserve_tables else None,
        )
        pages_spans.append(spans)
        pages_images.append(imgs)
        pages_img_counts.append(img_count)
        pages_vec_lines.append(vec_lines)

    if opts.strip_watermarks and pages_spans:
        pages_spans, extra_wm = filter_watermark_spans(pages_spans)
        watermark_counter[0] += extra_wm

    pages_lines = []
    pages_tables: list[list[TableAnchor]] = []
    scanned_pages: list[int] = []
    for idx, (spans, img_count, (h_lines, v_lines)) in enumerate(
        zip(pages_spans, pages_img_counts, pages_vec_lines), start=1
    ):
        if opts.preserve_tables and h_lines and v_lines:
            rem_spans, vec_tables = extract_vector_grid_tables(spans, h_lines, v_lines)
        else:
            rem_spans, vec_tables = spans, []
        lines = group_spans_into_lines(rem_spans)
        pages_lines.append(lines)
        pages_tables.append(vec_tables)
        if not lines and not vec_tables and img_count > 0:
            scanned_pages.append(idx)

    if scanned_pages:
        warnings.append(
            f"Pages {scanned_pages} contain images but no selectable text; OCR or VLM fallback is recommended."
        )
    if unmapped_cids:
        ords = ", ".join(sorted(unmapped_cids))
        warnings.append(
            f"PDF uses CID-keyed CJK font(s) ({ords}) without a ToUnicode CMap; OCR or VLM fallback is recommended."
        )

    md = render_pages_to_markdown(
        pages_lines,
        pages_images=pages_images,
        pages_tables=pages_tables,
        include_page_breaks=opts.include_page_breaks,
        strip_headers_footers=opts.strip_headers_footers,
        preserve_tables=opts.preserve_tables,
    )
    if opts.normalize_whitespace:
        md = clean_markdown(md)

    metadata = doc.get_metadata()
    if watermark_counter[0] > 0:
        metadata["watermarks_stripped"] = watermark_counter[0]

    return ConvertResult(
        markdown=md,
        source_format="pdf",
        source_path=src_path,
        page_count=len(pages),
        metadata=metadata,
        warnings=warnings,
        extracted_images=collector.saved_paths,
    )
