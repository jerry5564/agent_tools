"""PDF-to-images renderer with multi-backend cascade (pypdfium2 -> pdftoppm -> embedded stdlib)."""

from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..common import read_input_bytes
from ..images import encode_png, guess_image_ext_and_mime
from ..pdf2md.layout import _extract_pdf_image_bytes
from ..pdf2md.lexer import PdfDocument, PdfName, PdfStream
from .models import (
    RenderOptions,
    RenderedPage,
    RenderResult,
    build_rendered_page,
    select_page_indices,
)


def _has_pypdfium2() -> bool:
    try:
        import pypdfium2  # noqa: F401

        return True
    except Exception:
        return False


def _find_pdftoppm() -> str | None:
    return shutil.which("pdftoppm")


def _encode_pdfium_bitmap(bitmap: object, fmt_key: str, jpeg_quality: int) -> tuple[bytes, str, str]:
    """Encode a pypdfium2 PdfBitmap into PNG or JPEG bytes (supports Pillow or pure-stdlib PNG)."""
    try:
        pil_img = bitmap.to_pil()  # type: ignore[attr-defined]
        buf = io.BytesIO()
        if fmt_key == "jpeg":
            if pil_img.mode not in ("RGB", "L"):
                pil_img = pil_img.convert("RGB")
            pil_img.save(buf, format="JPEG", quality=max(1, min(95, jpeg_quality)))
            return buf.getvalue(), ".jpg", "image/jpeg"
        pil_img.save(buf, format="PNG")
        return buf.getvalue(), ".png", "image/png"
    except Exception:
        # Pure-stdlib PNG fallback from raw BGRA/BGR buffer if Pillow is not installed
        width = int(getattr(bitmap, "width"))
        height = int(getattr(bitmap, "height"))
        n_channels = int(getattr(bitmap, "n_channels", 4))
        raw = bytes(getattr(bitmap, "buffer"))
        if n_channels == 4:
            rgb = bytearray(width * height * 3)
            j = 0
            for i in range(0, min(len(raw), width * height * 4), 4):
                rgb[j] = raw[i + 2]
                rgb[j + 1] = raw[i + 1]
                rgb[j + 2] = raw[i]
                j += 3
            return encode_png(bytes(rgb), width, height, color_type=2), ".png", "image/png"
        if n_channels == 3:
            rgb = bytearray(width * height * 3)
            for i in range(0, min(len(raw), width * height * 3), 3):
                rgb[i] = raw[i + 2]
                rgb[i + 1] = raw[i + 1]
                rgb[i + 2] = raw[i]
            return encode_png(bytes(rgb), width, height, color_type=2), ".png", "image/png"
        return encode_png(raw, width, height, color_type=0), ".png", "image/png"


def _render_via_pypdfium2(
    raw: bytes,
    src_path: str | None,
    options: RenderOptions,
    prefix: str,
) -> RenderResult:
    import pypdfium2 as pdfium  # type: ignore[import-not-found]

    fmt_key, _, _ = options.normalized_format()
    scale = max(36, options.dpi) / 72.0
    pdf_doc = pdfium.PdfDocument(raw)
    try:
        total = len(pdf_doc)
        indices = select_page_indices(total, options)
        pages: list[RenderedPage] = []
        for pno in indices:
            page = pdf_doc[pno - 1]
            try:
                bitmap = page.render(scale=scale)
                try:
                    img_bytes, ext, mime = _encode_pdfium_bitmap(bitmap, fmt_key, options.jpeg_quality)
                finally:
                    bitmap.close()
            finally:
                page.close()
            pages.append(
                build_rendered_page(
                    img_bytes,
                    page_number=pno,
                    ext=ext,
                    mime_type=mime,
                    options=options,
                    prefix=prefix,
                )
            )
    finally:
        pdf_doc.close()

    return RenderResult(
        pages=pages,
        source_format="pdf",
        source_path=src_path,
        page_count=total,
        backend="pypdfium2",
    )


def _render_via_pdftoppm(
    raw: bytes,
    src_path: str | None,
    options: RenderOptions,
    prefix: str,
) -> RenderResult:
    pdftoppm = _find_pdftoppm()
    if not pdftoppm:
        raise RuntimeError("pdftoppm binary not found on PATH.")

    fmt_key, ext, mime = options.normalized_format()
    flag = "-jpeg" if fmt_key == "jpeg" else "-png"

    # Count total pages via pure-Python lexer for accurate page_count & range clamping
    total = 0
    try:
        total = len(PdfDocument(raw).get_pages())
    except Exception:
        total = 0

    with tempfile.TemporaryDirectory(prefix="agent_tools_pdf2img_") as tmp:
        tmp_dir = Path(tmp)
        in_pdf = tmp_dir / "input.pdf"
        in_pdf.write_bytes(raw)
        out_prefix = tmp_dir / "page"

        cmd = [pdftoppm, flag, "-r", str(max(36, options.dpi))]
        if options.page_range is not None:
            cmd.extend(["-f", str(max(1, int(options.page_range[0]))), "-l", str(max(1, int(options.page_range[1])))])
        elif options.max_pages is not None and options.max_pages > 0:
            cmd.extend(["-f", "1", "-l", str(options.max_pages)])
        cmd.extend([str(in_pdf), str(out_prefix)])

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=options.timeout)
        if proc.returncode != 0:
            raise RuntimeError(f"pdftoppm failed (exit {proc.returncode}): {proc.stderr.strip()}")

        produced = sorted(tmp_dir.glob(f"page-*{ext}"))
        if options.max_pages is not None and options.max_pages > 0:
            produced = produced[: options.max_pages]

        start_num = max(1, int(options.page_range[0])) if options.page_range is not None else 1
        pages: list[RenderedPage] = []
        for idx, img_file in enumerate(produced):
            img_bytes = img_file.read_bytes()
            pages.append(
                build_rendered_page(
                    img_bytes,
                    page_number=start_num + idx,
                    ext=ext,
                    mime_type=mime,
                    options=options,
                    prefix=prefix,
                )
            )

    return RenderResult(
        pages=pages,
        source_format="pdf",
        source_path=src_path,
        page_count=total or len(pages),
        backend="pdftoppm",
    )


def _render_via_embedded_images(
    raw: bytes,
    src_path: str | None,
    options: RenderOptions,
    prefix: str,
) -> RenderResult:
    """Zero-dependency fallback: extract full-page embedded raster images from scanned PDFs."""
    doc = PdfDocument(raw)
    pdf_pages = doc.get_pages()
    total = len(pdf_pages)
    indices = select_page_indices(total, options)
    pages: list[RenderedPage] = []
    warnings: list[str] = []

    for pno in indices:
        page_dict = pdf_pages[pno - 1]
        resources = page_dict.get("_inherited_resources") or {}
        own_res = doc.resolve(page_dict.get("Resources"))
        if isinstance(own_res, dict):
            resources = {**resources, **own_res}
        xobjects = doc.resolve(resources.get("XObject"))
        best_img: tuple[int, bytes, str, str] | None = None
        if isinstance(xobjects, dict):
            for v in xobjects.values():
                xobj = doc.resolve(v)
                if isinstance(xobj, PdfStream):
                    sub = doc.resolve(xobj.dictionary.get("Subtype"))
                    sub_name = sub.value if isinstance(sub, PdfName) else str(sub or "")
                    if sub_name == "Image":
                        extracted = _extract_pdf_image_bytes(doc, xobj)
                        if extracted is not None:
                            img_bytes, ext, mime = extracted
                            w = int(doc.resolve(xobj.dictionary.get("Width")) or 0)
                            h = int(doc.resolve(xobj.dictionary.get("Height")) or 0)
                            area = w * h
                            if best_img is None or area > best_img[0]:
                                best_img = (area, img_bytes, ext, mime)
        if best_img is not None:
            _, img_bytes, ext, mime = best_img
            det_ext, det_mime = guess_image_ext_and_mime(img_bytes)
            pages.append(
                build_rendered_page(
                    img_bytes,
                    page_number=pno,
                    ext=ext or det_ext,
                    mime_type=mime or det_mime,
                    options=options,
                    prefix=prefix,
                )
            )

    if not pages:
        raise RuntimeError(
            "No PDF rasterization backend available (install optional 'pypdfium2' or system 'pdftoppm') "
            "and this PDF contains no extractable full-page embedded images."
        )
    if len(pages) < len(indices):
        warnings.append(
            f"Extracted embedded images from {len(pages)}/{len(indices)} pages; "
            "install optional 'pypdfium2' or system 'pdftoppm' to render vector/text PDF pages."
        )
    return RenderResult(
        pages=pages,
        source_format="pdf",
        source_path=src_path,
        page_count=total,
        backend="embedded_pdf_images",
        warnings=warnings,
    )


def pdf_to_images(
    source: str | Path | bytes,
    *,
    options: RenderOptions | None = None,
    _prefix: str = "pdf_page",
) -> RenderResult:
    """Render a PDF file or bytes into page images (PNG/JPEG) ready for Vision LLMs."""
    opts = options or RenderOptions()
    raw, src_path = read_input_bytes(source)
    if b"%PDF" not in raw[:1024]:
        raise ValueError("Input does not appear to be a valid PDF file (missing %PDF header).")

    backend = (opts.backend or "auto").strip().lower()
    if backend == "pypdfium2":
        return _render_via_pypdfium2(raw, src_path, opts, _prefix)
    if backend == "pdftoppm":
        return _render_via_pdftoppm(raw, src_path, opts, _prefix)
    if backend == "embedded":
        return _render_via_embedded_images(raw, src_path, opts, _prefix)

    # Auto cascade: pypdfium2 -> pdftoppm -> embedded stdlib
    if _has_pypdfium2():
        try:
            return _render_via_pypdfium2(raw, src_path, opts, _prefix)
        except Exception:
            pass
    if _find_pdftoppm():
        try:
            return _render_via_pdftoppm(raw, src_path, opts, _prefix)
        except Exception:
            pass
    return _render_via_embedded_images(raw, src_path, opts, _prefix)
