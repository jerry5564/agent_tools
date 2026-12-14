"""Pure-Python PDF stream decompression filters (stdlib only)."""

from __future__ import annotations

import base64
import zlib
from typing import Any


def decode_stream(
    raw: bytes,
    filters: list[str] | str | None,
    decode_parms: list[dict[str, Any] | None] | dict[str, Any] | None = None,
) -> bytes:
    """Apply one or more PDF stream filters in sequence."""
    if not filters:
        return raw
    if isinstance(filters, str):
        filter_list = [filters]
    else:
        filter_list = list(filters)

    if isinstance(decode_parms, dict):
        parms_list: list[dict[str, Any] | None] = [decode_parms]
    elif isinstance(decode_parms, list):
        parms_list = decode_parms
    else:
        parms_list = [None] * len(filter_list)

    data = raw
    for idx, flt in enumerate(filter_list):
        name = flt.lstrip("/")
        parms = parms_list[idx] if idx < len(parms_list) else None
        if name in ("FlateDecode", "Fl"):
            data = _flate_decode(data, parms)
        elif name in ("ASCIIHexDecode", "AHx"):
            data = _ascii_hex_decode(data)
        elif name in ("ASCII85Decode", "A85"):
            data = _ascii85_decode(data)
        elif name in ("LZWDecode", "LZW"):
            data = _lzw_decode(data, parms)
        elif name in ("RunLengthDecode", "RL"):
            data = _run_length_decode(data)
        # Image-only filters (DCTDecode, JPXDecode, JBIG2Decode, CCITTFaxDecode)
        # are left untouched since text extraction does not decode raster images.
    return data


def _flate_decode(data: bytes, parms: dict[str, Any] | None) -> bytes:
    raw_stripped = data.strip()
    if not raw_stripped:
        return b""
    try:
        out = zlib.decompress(data)
    except zlib.error:
        # Fallback: raw deflate or truncated stream
        try:
            out = zlib.decompress(raw_stripped)
        except zlib.error:
            try:
                out = zlib.decompress(data, -zlib.MAX_WBITS)
            except zlib.error:
                # Partial decompression fallback
                dobj = zlib.decompressobj()
                try:
                    out = dobj.decompress(data) + dobj.flush()
                except zlib.error:
                    return data

    if isinstance(parms, dict):
        predictor = int(parms.get("Predictor", 1) or 1)
        if predictor > 1:
            columns = int(parms.get("Columns", 1) or 1)
            colors = int(parms.get("Colors", 1) or 1)
            bpc = int(parms.get("BitsPerComponent", 8) or 8)
            out = _apply_predictor(out, predictor, columns, colors, bpc)
    return out


def _apply_predictor(
    data: bytes,
    predictor: int,
    columns: int,
    colors: int = 1,
    bits_per_component: int = 8,
) -> bytes:
    """Undo TIFF (predictor=2) or PNG (predictor=10..15) row predictors."""
    bpp = max(1, (colors * bits_per_component + 7) // 8)
    row_bytes = max(1, (columns * colors * bits_per_component + 7) // 8)

    if predictor == 2:
        # TIFF Predictor 2 (horizontal differencing)
        out = bytearray()
        for offset in range(0, len(data), row_bytes):
            row = bytearray(data[offset : offset + row_bytes])
            for i in range(bpp, len(row)):
                row[i] = (row[i] + row[i - bpp]) & 0xFF
            out.extend(row)
        return bytes(out)

    if 10 <= predictor <= 15:
        stride = row_bytes + 1
        out = bytearray()
        prev_row = bytearray(row_bytes)
        for offset in range(0, len(data), stride):
            chunk = data[offset : offset + stride]
            if len(chunk) < 2:
                break
            filter_type = chunk[0]
            row = bytearray(chunk[1:])
            if len(row) < row_bytes:
                row.extend(b"\x00" * (row_bytes - len(row)))
            if filter_type == 0:  # None
                pass
            elif filter_type == 1:  # Sub
                for i in range(bpp, row_bytes):
                    row[i] = (row[i] + row[i - bpp]) & 0xFF
            elif filter_type == 2:  # Up
                for i in range(row_bytes):
                    row[i] = (row[i] + prev_row[i]) & 0xFF
            elif filter_type == 3:  # Average
                for i in range(row_bytes):
                    left = row[i - bpp] if i >= bpp else 0
                    up = prev_row[i]
                    row[i] = (row[i] + ((left + up) >> 1)) & 0xFF
            elif filter_type == 4:  # Paeth
                for i in range(row_bytes):
                    a = row[i - bpp] if i >= bpp else 0
                    b = prev_row[i]
                    c = prev_row[i - bpp] if i >= bpp else 0
                    p = a + b - c
                    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                    pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                    row[i] = (row[i] + pr) & 0xFF
            out.extend(row)
            prev_row = row
        return bytes(out)

    return data


def _ascii_hex_decode(data: bytes) -> bytes:
    cleaned = bytearray()
    for b in data:
        if b == ord(">"):
            break
        if b not in b" \t\r\n\x0c\x00":
            cleaned.append(b)
    if len(cleaned) % 2 == 1:
        cleaned.append(ord("0"))
    return bytes.fromhex(cleaned.decode("ascii"))


def _ascii85_decode(data: bytes) -> bytes:
    cleaned = data.strip()
    if cleaned.endswith(b"~>"):
        cleaned = cleaned[:-2]
    try:
        return base64.a85decode(cleaned, adobe=False, ignorechars=b" \t\r\n\x0c\x00")
    except Exception:
        return data


def _run_length_decode(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        length = data[i]
        i += 1
        if length == 128:
            break
        if length < 128:
            count = length + 1
            out.extend(data[i : i + count])
            i += count
        else:
            count = 257 - length
            if i < n:
                out.extend(bytes([data[i]]) * count)
                i += 1
    return bytes(out)


def _lzw_decode(data: bytes, parms: dict[str, Any] | None) -> bytes:
    """Pure-Python PDF LZW decoder (MSB-first, EarlyChange default=1)."""
    early_change = int((parms or {}).get("EarlyChange", 1))
    clear_code = 256
    eod_code = 257

    bit_pos = 0
    total_bits = len(data) * 8

    def read_bits(width: int) -> int | None:
        nonlocal bit_pos
        if bit_pos + width > total_bits:
            return None
        val = 0
        for _ in range(width):
            byte_idx = bit_pos >> 3
            bit_idx = 7 - (bit_pos & 7)
            val = (val << 1) | ((data[byte_idx] >> bit_idx) & 1)
            bit_pos += 1
        return val

    table: list[bytes] = [bytes([i]) for i in range(256)] + [b"", b""]
    code_size = 9
    out = bytearray()
    prev_entry: bytes | None = None

    while True:
        code = read_bits(code_size)
        if code is None or code == eod_code:
            break
        if code == clear_code:
            table = [bytes([i]) for i in range(256)] + [b"", b""]
            code_size = 9
            prev_entry = None
            continue

        if code < len(table):
            entry = table[code]
        elif code == len(table) and prev_entry is not None:
            entry = prev_entry + prev_entry[:1]
        else:
            break

        out.extend(entry)
        if prev_entry is not None and len(table) < 4096:
            table.append(prev_entry + entry[:1])
            next_len = len(table) + early_change
            if next_len == 512:
                code_size = 10
            elif next_len == 1024:
                code_size = 11
            elif next_len == 2048:
                code_size = 12
        prev_entry = entry

    result = bytes(out)
    if isinstance(parms, dict):
        predictor = int(parms.get("Predictor", 1) or 1)
        if predictor > 1:
            result = _apply_predictor(
                result,
                predictor,
                int(parms.get("Columns", 1) or 1),
                int(parms.get("Colors", 1) or 1),
                int(parms.get("BitsPerComponent", 8) or 8),
            )
    return result
