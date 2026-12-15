"""Data models and pure-stdlib image helpers for file2img."""

from __future__ import annotations

import base64
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class RenderOptions:
    """Configuration for rendering documents (PDF, DOCX, DOC) into page images for Vision LLMs."""

    dpi: int = 150
    image_format: str = "png"  # "png" or "jpeg"
    jpeg_quality: int = 85
    max_pages: int | None = None
    page_range: tuple[int, int] | None = None  # 1-indexed inclusive (start, end)
    output_dir: str | Path | None = None
    include_data_uri: bool = True
    include_bytes: bool = False
    backend: str = "auto"  # "auto", "pypdfium2", "pdftoppm", "embedded", "libreoffice", "pillow"
    timeout: int = 60

    def normalized_format(self) -> tuple[str, str, str]:
        """Return (fmt_key, file_ext, mime_type)."""
        fmt = (self.image_format or "png").strip().lower()
        if fmt in ("jpg", "jpeg"):
            return "jpeg", ".jpg", "image/jpeg"
        return "png", ".png", "image/png"


@dataclass
class RenderedPage:
    """A single rendered document page ready for Vision LLM ingestion."""

    page_number: int
    filename: str
    mime_type: str
    width: int = 0
    height: int = 0
    data_uri: str | None = None
    path: str | None = None
    data: bytes | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "page_number": self.page_number,
            "filename": self.filename,
            "mime_type": self.mime_type,
            "width": self.width,
            "height": self.height,
        }
        if self.data_uri is not None:
            out["data_uri"] = self.data_uri
        if self.path is not None:
            out["path"] = self.path
        return out

    def to_vision_message_part(self) -> dict[str, Any]:
        """Return an OpenAI-compatible Vision API image_url content block."""
        if not self.data_uri:
            raise ValueError(
                f"Page {self.page_number} has no data_uri; set RenderOptions(include_data_uri=True)."
            )
        return {
            "type": "image_url",
            "image_url": {"url": self.data_uri},
        }


@dataclass
class RenderResult:
    """Standardized output returned by file_to_images / pdf_to_images / docx_to_images / doc_to_images."""

    pages: list[RenderedPage]
    source_format: str
    source_path: str | None = None
    page_count: int = 0
    backend: str = ""
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_format": self.source_format,
            "source_path": self.source_path,
            "page_count": self.page_count,
            "backend": self.backend,
            "warnings": self.warnings,
            "pages": [p.to_dict() for p in self.pages],
        }

    def to_vision_content_parts(self) -> list[dict[str, Any]]:
        """Return a list of OpenAI-compatible Vision API image_url blocks for all rendered pages."""
        return [p.to_vision_message_part() for p in self.pages if p.data_uri]


def read_image_dimensions(img_bytes: bytes) -> tuple[int, int]:
    """Read (width, height) from PNG or JPEG bytes using pure stdlib."""
    if len(img_bytes) >= 24 and img_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        w, h = struct.unpack(">II", img_bytes[16:24])
        return int(w), int(h)
    if len(img_bytes) >= 4 and img_bytes.startswith(b"\xff\xd8"):
        pos = 2
        n = len(img_bytes)
        while pos + 4 <= n:
            if img_bytes[pos] != 0xFF:
                break
            while pos < n and img_bytes[pos] == 0xFF:
                pos += 1
            if pos >= n:
                break
            marker = img_bytes[pos]
            pos += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if pos + 2 > n:
                break
            seg_len = struct.unpack(">H", img_bytes[pos : pos + 2])[0]
            if seg_len < 2 or pos + seg_len > n:
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if pos + 7 <= n:
                    h, w = struct.unpack(">HH", img_bytes[pos + 3 : pos + 7])
                    return int(w), int(h)
            pos += seg_len
    return 0, 0


def build_rendered_page(
    img_bytes: bytes,
    *,
    page_number: int,
    ext: str,
    mime_type: str,
    options: RenderOptions,
    prefix: str = "page",
) -> RenderedPage:
    """Package raw image bytes into a RenderedPage, optionally saving to disk and encoding data URI."""
    w, h = read_image_dimensions(img_bytes)
    fname = f"{prefix}_{page_number:03d}{ext}"
    saved_path: str | None = None
    if options.output_dir is not None:
        out_dir = Path(options.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        fp = out_dir / fname
        fp.write_bytes(img_bytes)
        saved_path = str(fp)

    data_uri: str | None = None
    if options.include_data_uri:
        b64 = base64.b64encode(img_bytes).decode("ascii")
        data_uri = f"data:{mime_type};base64,{b64}"

    return RenderedPage(
        page_number=page_number,
        filename=fname,
        mime_type=mime_type,
        width=w,
        height=h,
        data_uri=data_uri,
        path=saved_path,
        data=img_bytes if options.include_bytes else None,
    )


def select_page_indices(total_pages: int, options: RenderOptions) -> list[int]:
    """Return 1-indexed page numbers to render respecting page_range and max_pages."""
    if total_pages <= 0:
        return []
    start, end = 1, total_pages
    if options.page_range is not None:
        r_start, r_end = options.page_range
        start = max(1, int(r_start))
        end = min(total_pages, int(r_end))
        if start > end:
            return []
    indices = list(range(start, end + 1))
    if options.max_pages is not None and options.max_pages > 0:
        indices = indices[: options.max_pages]
    return indices
