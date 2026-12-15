"""Pure-Python image encoding (PNG), binary image carving (OLE2/RTF), and saving utilities."""

from __future__ import annotations

import base64
import hashlib
import struct
import zlib
from pathlib import Path
from typing import Any

from .common import ConvertOptions


def encode_png(
    raw_pixels: bytes,
    width: int,
    height: int,
    color_type: int = 2,  # 0=Gray, 2=RGB, 4=Gray+Alpha, 6=RGBA
    bit_depth: int = 8,
) -> bytes:
    """Encode raw scanline pixel bytes into a spec-compliant PNG using only stdlib zlib+struct."""
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type, 3)
    row_bytes = (width * channels * bit_depth + 7) // 8
    expected = row_bytes * height
    if len(raw_pixels) < expected:
        raw_pixels = raw_pixels + b"\x00" * (expected - len(raw_pixels))

    # Prepend filter byte 0 (None) to each scanline
    filtered = bytearray()
    for y in range(height):
        filtered.append(0)
        start = y * row_bytes
        filtered.extend(raw_pixels[start : start + row_bytes])

    def chunk(chunk_type: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, bit_depth, color_type, 0, 0, 0)
    idat = zlib.compress(bytes(filtered), level=6)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def cmyk_to_rgb(raw_cmyk: bytes) -> bytes:
    """Convert 8-bit CMYK bytes to 8-bit RGB bytes."""
    out = bytearray((len(raw_cmyk) // 4) * 3)
    j = 0
    for i in range(0, len(raw_cmyk) - 3, 4):
        c, m, y, k = raw_cmyk[i], raw_cmyk[i + 1], raw_cmyk[i + 2], raw_cmyk[i + 3]
        inv_k = 255 - k
        out[j] = ((255 - c) * inv_k) // 255
        out[j + 1] = ((255 - m) * inv_k) // 255
        out[j + 2] = ((255 - y) * inv_k) // 255
        j += 3
    return bytes(out)


def guess_image_ext_and_mime(data: bytes) -> tuple[str, str]:
    """Detect image file extension and MIME type from magic bytes."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png", "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg", "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ".gif", "image/gif"
    if data.startswith(b"BM"):
        return ".bmp", "image/bmp"
    if data.startswith(b"\x00\x00\x00\x0cjP  \r\n"):
        return ".jp2", "image/jp2"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return ".webp", "image/webp"
    head_l = data[:256].lstrip().lower()
    if head_l.startswith(b"<svg") or (head_l.startswith(b"<?xml") and b"<svg" in data[:1024].lower()):
        return ".svg", "image/svg+xml"
    return ".bin", "application/octet-stream"


def carve_images_from_binary(data: bytes) -> list[tuple[bytes, str, str]]:
    """Extract embedded PNG, JPEG, and GIF images from a binary stream (e.g. OLE2 .doc Data stream).

    Returns list of (image_bytes, extension, mime_type) in stream order, deduplicated by SHA-256.
    """
    found: list[tuple[int, bytes, str, str]] = []
    seen_hashes: set[str] = set()
    n = len(data)

    # 1. Carve PNGs (exact chunk walker: 8-byte header + length/type/data/crc chunks until IEND)
    pos = 0
    while pos < n:
        idx = data.find(b"\x89PNG\r\n\x1a\n", pos)
        if idx == -1:
            break
        cur = idx + 8
        valid = False
        while cur + 12 <= n:
            clen = struct.unpack_from(">I", data, cur)[0]
            ctype = data[cur + 4 : cur + 8]
            nxt = cur + 12 + clen
            if nxt > n or clen > 50_000_000:
                break
            cur = nxt
            if ctype == b"IEND":
                valid = True
                break
        if valid and cur - idx >= 67:
            img = data[idx:cur]
            h = hashlib.sha256(img).hexdigest()
            if h not in seen_hashes:
                seen_hashes.add(h)
                found.append((idx, img, ".png", "image/png"))
            pos = cur
        else:
            pos = idx + 8

    # 2. Carve JPEGs (segment walker handling SOS entropy data until EOI \xff\xd9)
    pos = 0
    while pos < n - 3:
        idx = data.find(b"\xff\xd8\xff", pos)
        if idx == -1:
            break
        marker_after = data[idx + 3]
        # Valid JPEG second marker: APP0-APP15 (E0-EF), DQT (DB), SOF0/2 (C0/C2), COM (FE)
        if marker_after not in (0xE0, 0xE1, 0xE2, 0xDB, 0xC0, 0xC2, 0xFE, 0xC4):
            pos = idx + 3
            continue
        cur = idx + 2
        end_pos = -1
        while cur + 2 <= n:
            if data[cur] != 0xFF:
                break
            while cur < n and data[cur] == 0xFF:
                cur += 1
            if cur >= n:
                break
            marker = data[cur]
            cur += 1
            if marker == 0xD9:  # EOI
                end_pos = cur
                break
            if marker == 0xD8 or (0xD0 <= marker <= 0xD7) or marker == 0x01:
                continue
            if cur + 2 > n:
                break
            seg_len = struct.unpack_from(">H", data, cur)[0]
            if seg_len < 2 or cur + seg_len > n:
                break
            cur += seg_len
            if marker == 0xDA:  # Start of Scan -> scan for unescaped \xff\xd9
                while cur < n - 1:
                    ff = data.find(b"\xff", cur)
                    if ff == -1 or ff + 1 >= n:
                        cur = n
                        break
                    nxt_b = data[ff + 1]
                    if nxt_b == 0x00 or (0xD0 <= nxt_b <= 0xD7) or nxt_b == 0xFF:
                        cur = ff + 2
                        continue
                    if nxt_b == 0xD9:
                        end_pos = ff + 2
                        cur = end_pos
                        break
                    cur = ff
                    break
                if end_pos != -1:
                    break
        if end_pos != -1 and end_pos - idx >= 128:
            img = data[idx:end_pos]
            h = hashlib.sha256(img).hexdigest()
            if h not in seen_hashes:
                seen_hashes.add(h)
                found.append((idx, img, ".jpg", "image/jpeg"))
            pos = end_pos
        else:
            pos = idx + 3

    found.sort(key=lambda item: item[0])
    return [(img, ext, mime) for _, img, ext, mime in found]


class ImageCollector:
    """Handles saving extracted images to disk, Vision-ready data URIs, deduplication, and captioning."""

    def __init__(self, options: ConvertOptions, prefix: str = "img"):
        self.options = options
        self.prefix = prefix
        self.saved_paths: list[str] = []
        self.image_assets: list[dict[str, Any]] = []
        self._page_assets: dict[int, list[dict[str, Any]]] = {}
        self._hash_to_md: dict[str, str] = {}
        self._counter = 0

    def add_image(
        self,
        img_bytes: bytes,
        *,
        ext: str | None = None,
        mime: str | None = None,
        alt: str = "",
        preferred_name: str | None = None,
        page: int | None = None,
        always_capture: bool = False,
    ) -> str:
        """Register an image, optionally write to disk / capture data URI / caption it, and return Markdown."""
        if not img_bytes:
            return ""
        det_ext, det_mime = guess_image_ext_and_mime(img_bytes)
        ext = ext or det_ext
        mime = mime or det_mime

        digest = hashlib.sha256(img_bytes).hexdigest()
        if digest in self._hash_to_md:
            return self._hash_to_md[digest]

        self._counter += 1
        fname = preferred_name or f"{self.prefix}_{self._counter:03d}{ext}"
        if not Path(fname).suffix:
            fname += ext

        caption = alt.strip()
        if self.options.image_captioner is not None:
            try:
                generated = self.options.image_captioner(img_bytes, mime)
                if generated and generated.strip():
                    caption = generated.strip().replace("\n", " ")
            except Exception:
                pass

        link_target = fname
        saved_path: str | None = None
        if self.options.extract_images and self.options.image_output_dir:
            out_dir = Path(self.options.image_output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / fname
            out_path.write_bytes(img_bytes)
            saved_path = str(out_path)
            self.saved_paths.append(saved_path)
            link_target = out_path.name

        if self.options.extract_images or always_capture or page is not None:
            b64 = base64.b64encode(img_bytes).decode("ascii")
            asset: dict[str, Any] = {
                "filename": fname,
                "mime_type": mime,
                "data_uri": f"data:{mime};base64,{b64}",
            }
            if page is not None:
                asset["page"] = page
            if saved_path is not None:
                asset["path"] = saved_path
            if self.options.extract_images or always_capture:
                self.image_assets.append(asset)
            if page is not None:
                self._page_assets.setdefault(page, []).append(asset)

        label = caption or Path(fname).stem
        md = f"![{label}]({link_target})"
        self._hash_to_md[digest] = md
        return md

    def promote_page_images(self, pages: list[int]) -> None:
        """Include already-extracted images from specific pages (e.g. image-only PDF pages) in image_assets."""
        seen = {a["filename"] for a in self.image_assets}
        for p in pages:
            for asset in self._page_assets.get(p, []):
                if asset["filename"] not in seen:
                    self.image_assets.append(asset)
                    seen.add(asset["filename"])
