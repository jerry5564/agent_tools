"""DOCX and DOC to page images renderer (LibreOffice headless -> Pillow CJK fallback)."""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..common import ConvertOptions, read_input_bytes
from ..doc2md import doc_to_markdown
from ..docx2md import docx_to_markdown
from .models import (
    RenderOptions,
    RenderedPage,
    RenderResult,
    build_rendered_page,
    select_page_indices,
)
from .pdf_renderer import pdf_to_images


def _find_libreoffice() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def _has_pillow() -> bool:
    try:
        import PIL  # noqa: F401

        return True
    except Exception:
        return False


def _find_cjk_font_path() -> str | None:
    """Locate a CJK-capable TrueType/OpenType font across Linux, macOS, and Windows."""
    candidates = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simsun.ttc",
        "C:/Windows/Fonts/simhei.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def _convert_office_to_pdf_via_libreoffice(
    raw: bytes,
    ext: str,
    timeout: int = 60,
) -> bytes:
    """Convert .docx or .doc bytes to PDF using headless LibreOffice with an isolated user profile."""
    soffice = _find_libreoffice()
    if not soffice:
        raise RuntimeError("LibreOffice (soffice/libreoffice) binary not found on PATH.")

    with tempfile.TemporaryDirectory(prefix="agent_tools_office2pdf_") as tmp:
        tmp_dir = Path(tmp)
        profile_dir = tmp_dir / "lo_profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        in_file = tmp_dir / f"input{ext}"
        in_file.write_bytes(raw)

        cmd = [
            soffice,
            f"-env:UserInstallation=file://{profile_dir}",
            "--headless",
            "--norestore",
            "--nolockcheck",
            "--convert-to",
            "pdf",
            "--outdir",
            str(tmp_dir),
            str(in_file),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        out_pdf = tmp_dir / "input.pdf"
        if proc.returncode != 0 or not out_pdf.exists():
            raise RuntimeError(
                f"LibreOffice conversion failed (exit {proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
            )
        return out_pdf.read_bytes()


def _render_markdown_via_pillow(
    markdown_text: str,
    *,
    source_format: str,
    src_path: str | None,
    options: RenderOptions,
    prefix: str,
) -> RenderResult:
    """Lightweight fallback: paginate extracted Markdown onto crisp A4 PNG/JPEG pages via Pillow."""
    from PIL import Image, ImageDraw, ImageFont  # type: ignore[import-not-found]

    fmt_key, ext, mime = options.normalized_format()
    scale = max(72, options.dpi) / 72.0
    page_w = int(round(595 * scale))
    page_h = int(round(842 * scale))
    margin_x = int(round(48 * scale))
    margin_y = int(round(48 * scale))
    max_text_w = page_w - 2 * margin_x

    font_path = _find_cjk_font_path()
    body_px = max(12, int(round(10.5 * scale)))
    h1_px = max(16, int(round(16.0 * scale)))
    h2_px = max(14, int(round(13.5 * scale)))
    h3_px = max(13, int(round(11.8 * scale)))

    def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        if font_path:
            try:
                return ImageFont.truetype(font_path, size=size)
            except Exception:
                pass
        return ImageFont.load_default()

    f_body = _load_font(body_px)
    f_h1 = _load_font(h1_px)
    f_h2 = _load_font(h2_px)
    f_h3 = _load_font(h3_px)

    measure_img = Image.new("RGB", (10, 10), "white")
    measure_draw = ImageDraw.Draw(measure_img)

    def _text_w(text: str, font: object) -> float:
        bbox = measure_draw.textbbox((0, 0), text, font=font)  # type: ignore[arg-type]
        return float(bbox[2] - bbox[0])

    def _wrap_line(text: str, font: object, max_w: int) -> list[str]:
        if not text:
            return [""]
        out: list[str] = []
        cur = ""
        for ch in text:
            cand = cur + ch
            if cur and _text_w(cand, font) > max_w:
                out.append(cur)
                cur = ch
            else:
                cur = cand
        if cur:
            out.append(cur)
        return out

    # Prepare styled layout items: (text, font, color, line_height, extra_top)
    items: list[tuple[str, object, tuple[int, int, int], int, int]] = []
    for raw_line in markdown_text.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            items.append(("", f_body, (30, 41, 59), int(body_px * 0.7), 0))
            continue
        clean = re.sub(r"\*\*(.+?)\*\*", r"\1", line)
        clean = re.sub(r"`(.+?)`", r"\1", clean)
        if clean.startswith("### "):
            font, col, lh, top = f_h3, (15, 23, 42), int(h3_px * 1.45), int(body_px * 0.5)
            txt = clean[4:].strip()
        elif clean.startswith("## "):
            font, col, lh, top = f_h2, (15, 23, 42), int(h2_px * 1.45), int(body_px * 0.7)
            txt = clean[3:].strip()
        elif clean.startswith("# "):
            font, col, lh, top = f_h1, (15, 23, 42), int(h1_px * 1.45), int(body_px * 0.8)
            txt = clean[2:].strip()
        else:
            font, col, lh, top = f_body, (30, 41, 59), int(body_px * 1.5), 0
            txt = clean
        wrapped = _wrap_line(txt, font, max_text_w)
        for idx_w, wline in enumerate(wrapped):
            items.append((wline, font, col, lh, top if idx_w == 0 else 0))

    if not items:
        items.append(("(Empty document)", f_body, (100, 116, 139), int(body_px * 1.5), 0))

    # Paginate into page buckets
    page_buckets: list[list[tuple[int, str, object, tuple[int, int, int]]]] = []
    cur_bucket: list[tuple[int, str, object, tuple[int, int, int]]] = []
    y = margin_y
    max_y = page_h - margin_y
    for txt, font, col, lh, top in items:
        if y + top + lh > max_y and cur_bucket:
            page_buckets.append(cur_bucket)
            cur_bucket = []
            y = margin_y
        y += top
        if txt:
            cur_bucket.append((y, txt, font, col))
        y += lh
    if cur_bucket:
        page_buckets.append(cur_bucket)

    total = len(page_buckets)
    indices = select_page_indices(total, options)
    pages: list[RenderedPage] = []

    for pno in indices:
        img = Image.new("RGB", (page_w, page_h), (255, 255, 255))
        draw = ImageDraw.Draw(img)
        for py, txt, font, col in page_buckets[pno - 1]:
            draw.text((margin_x, py), txt, fill=col, font=font)  # type: ignore[arg-type]
        buf = io.BytesIO()
        if fmt_key == "jpeg":
            img.save(buf, format="JPEG", quality=max(1, min(95, options.jpeg_quality)))
        else:
            img.save(buf, format="PNG")
        pages.append(
            build_rendered_page(
                buf.getvalue(),
                page_number=pno,
                ext=ext,
                mime_type=mime,
                options=options,
                prefix=prefix,
            )
        )

    return RenderResult(
        pages=pages,
        source_format=source_format,
        source_path=src_path,
        page_count=total,
        backend="pillow_fallback",
        warnings=[
            "Rendered via lightweight Pillow text-layout fallback because LibreOffice was not used; "
            "install LibreOffice for pixel-exact Word pagination and styling."
        ],
    )


def _office_to_images(
    source: str | Path | bytes,
    *,
    fmt: str,
    options: RenderOptions | None = None,
) -> RenderResult:
    opts = options or RenderOptions()
    raw, src_path = read_input_bytes(source)
    ext = f".{fmt}"
    prefix = f"{fmt}_page"
    backend = (opts.backend or "auto").strip().lower()

    if backend == "pillow":
        md = (
            docx_to_markdown(raw, options=ConvertOptions()).markdown
            if fmt == "docx"
            else doc_to_markdown(raw, options=ConvertOptions()).markdown
        )
        return _render_markdown_via_pillow(md, source_format=fmt, src_path=src_path, options=opts, prefix=prefix)

    # Primary path: LibreOffice headless -> PDF -> pdf_to_images
    if backend in ("auto", "libreoffice") and _find_libreoffice():
        try:
            pdf_bytes = _convert_office_to_pdf_via_libreoffice(raw, ext=ext, timeout=opts.timeout)
            pdf_opts = RenderOptions(
                dpi=opts.dpi,
                image_format=opts.image_format,
                jpeg_quality=opts.jpeg_quality,
                max_pages=opts.max_pages,
                page_range=opts.page_range,
                output_dir=opts.output_dir,
                include_data_uri=opts.include_data_uri,
                include_bytes=opts.include_bytes,
                backend="auto",
                timeout=opts.timeout,
            )
            pdf_res = pdf_to_images(pdf_bytes, options=pdf_opts, _prefix=prefix)
            return RenderResult(
                pages=pdf_res.pages,
                source_format=fmt,
                source_path=src_path,
                page_count=pdf_res.page_count,
                backend=f"libreoffice+{pdf_res.backend}",
                warnings=pdf_res.warnings,
            )
        except Exception:
            if backend == "libreoffice":
                raise

    # Lightweight fallback: pure-Python docx2md/doc2md -> Pillow paginated A4 images
    if _has_pillow():
        md = (
            docx_to_markdown(raw, options=ConvertOptions()).markdown
            if fmt == "docx"
            else doc_to_markdown(raw, options=ConvertOptions()).markdown
        )
        return _render_markdown_via_pillow(md, source_format=fmt, src_path=src_path, options=opts, prefix=prefix)

    raise RuntimeError(
        f"Cannot render .{fmt} to images: install LibreOffice ('soffice') + 'pypdfium2'/'pdftoppm', "
        "or install optional 'Pillow' for lightweight fallback rendering."
    )


def docx_to_images(
    source: str | Path | bytes,
    *,
    options: RenderOptions | None = None,
) -> RenderResult:
    """Render a Microsoft Word (.docx) file or bytes into page images for Vision LLMs."""
    return _office_to_images(source, fmt="docx", options=options)


def doc_to_images(
    source: str | Path | bytes,
    *,
    options: RenderOptions | None = None,
) -> RenderResult:
    """Render a legacy Microsoft Word (.doc) file or bytes into page images for Vision LLMs."""
    return _office_to_images(source, fmt="doc", options=options)
