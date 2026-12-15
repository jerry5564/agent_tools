"""Public API for pure-Python PDF-to-Markdown conversion."""

from __future__ import annotations

import io
from pathlib import Path

from ..common import ConvertOptions, ConvertResult, PageRenderer, clean_markdown, read_input_bytes
from ..images import ImageCollector
from .layout import (
    ImageAnchor,
    TableAnchor,
    TextSpan,
    extract_horizontal_rule_tables,
    extract_page_elements,
    extract_vector_grid_tables,
    filter_watermark_spans,
    group_spans_into_lines,
    render_pages_to_markdown,
)
from .lexer import PdfDocument


def _try_render_page_png(raw_pdf: bytes, page_num: int, custom_renderer: PageRenderer | None) -> bytes | None:
    """Optionally render a hard-to-parse PDF page to PNG bytes via user hook or optional pypdfium2."""
    if custom_renderer is not None:
        try:
            rendered = custom_renderer(raw_pdf, page_num)
            if rendered:
                return rendered
        except Exception:
            return None
    try:
        import pypdfium2 as pdfium  # type: ignore[import-not-found]
    except Exception:
        return None
    try:
        pdf_doc = pdfium.PdfDocument(raw_pdf)
        page = pdf_doc[page_num - 1]
        pil_img = page.render(scale=2.0).to_pil()
        buf = io.BytesIO()
        pil_img.save(buf, format="PNG")
        page.close()
        pdf_doc.close()
        return buf.getvalue()
    except Exception:
        return None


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
    image_only_pages: list[int] = []
    rendered_fallback_pages: list[int] = []
    unextracted_scan_pages: list[int] = []

    for idx, (spans, img_count, (h_lines, v_lines)) in enumerate(
        zip(pages_spans, pages_img_counts, pages_vec_lines), start=1
    ):
        rem_spans = spans
        vec_tables: list[TableAnchor] = []
        if opts.preserve_tables:
            if h_lines and v_lines:
                rem_spans, grid_tables = extract_vector_grid_tables(rem_spans, h_lines, v_lines)
                vec_tables.extend(grid_tables)
            if h_lines and rem_spans:
                rem_spans, hrule_tables = extract_horizontal_rule_tables(rem_spans, h_lines)
                vec_tables.extend(hrule_tables)
        lines = group_spans_into_lines(rem_spans)
        pages_lines.append(lines)
        pages_tables.append(vec_tables)

        if not lines and not vec_tables and img_count > 0:
            if pages_images[idx - 1]:
                image_only_pages.append(idx)
            elif opts.auto_image_fallback:
                png_bytes = _try_render_page_png(raw, idx, opts.page_renderer)
                if png_bytes:
                    img_md = collector.add_image(
                        png_bytes,
                        ext=".png",
                        mime="image/png",
                        alt=f"page_{idx}",
                        preferred_name=f"pdf_page_{idx:03d}.png",
                        page=idx,
                        always_capture=True,
                    )
                    if img_md:
                        pages_images[idx - 1].append(ImageAnchor(y=800.0, x=0.0, markdown=img_md))
                        rendered_fallback_pages.append(idx)
                        image_only_pages.append(idx)
                        continue
                unextracted_scan_pages.append(idx)

    # If unmapped CID fonts were detected and a page renderer is available, render affected pages as images
    if unmapped_cids and opts.auto_image_fallback:
        rendered_any = False
        for idx in range(1, len(pages) + 1):
            if idx in rendered_fallback_pages:
                continue
            png_bytes = _try_render_page_png(raw, idx, opts.page_renderer)
            if png_bytes:
                img_md = collector.add_image(
                    png_bytes,
                    ext=".png",
                    mime="image/png",
                    alt=f"page_{idx}",
                    preferred_name=f"pdf_page_{idx:03d}.png",
                    page=idx,
                    always_capture=True,
                )
                if img_md:
                    pages_lines[idx - 1] = []
                    pages_tables[idx - 1] = []
                    pages_images[idx - 1] = [ImageAnchor(y=800.0, x=0.0, markdown=img_md)]
                    rendered_fallback_pages.append(idx)
                    rendered_any = True
        if not rendered_any:
            ords = ", ".join(sorted(unmapped_cids))
            warnings.append(
                f"PDF uses CID-keyed CJK font(s) ({ords}) without a ToUnicode CMap; "
                "provide page_renderer or install optional pypdfium2 to render pages as images."
            )
    elif unmapped_cids:
        ords = ", ".join(sorted(unmapped_cids))
        warnings.append(
            f"PDF uses CID-keyed CJK font(s) ({ords}) without a ToUnicode CMap."
        )

    if opts.auto_image_fallback and image_only_pages:
        collector.promote_page_images(image_only_pages)

    if unextracted_scan_pages:
        warnings.append(
            f"Pages {unextracted_scan_pages} use compressed raster streams (e.g. CCITT/JBIG2) that require "
            "page_renderer or optional pypdfium2 to render as PNG images."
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
    if image_only_pages:
        metadata["image_only_pages"] = image_only_pages
    if rendered_fallback_pages:
        metadata["rendered_fallback_pages"] = rendered_fallback_pages

    return ConvertResult(
        markdown=md,
        source_format="pdf",
        source_path=src_path,
        page_count=len(pages),
        metadata=metadata,
        warnings=warnings,
        extracted_images=collector.saved_paths,
        images=collector.image_assets,
    )
