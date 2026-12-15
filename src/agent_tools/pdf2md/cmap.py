"""Pure-Python PDF ToUnicode CMap parser and standard font encoding decoders."""

from __future__ import annotations

import re
from typing import Any

from .lexer import PdfDocument, PdfName, PdfStream

# Compact Adobe Glyph List subset for /Differences arrays
_GLYPH_TO_UNICODE: dict[str, str] = {
    "space": " ",
    "exclam": "!",
    "quotedbl": '"',
    "numbersign": "#",
    "dollar": "$",
    "percent": "%",
    "ampersand": "&",
    "quotesingle": "'",
    "parenleft": "(",
    "parenright": ")",
    "asterisk": "*",
    "plus": "+",
    "comma": ",",
    "hyphen": "-",
    "minus": "-",
    "period": ".",
    "slash": "/",
    "colon": ":",
    "semicolon": ";",
    "less": "<",
    "equal": "=",
    "greater": ">",
    "question": "?",
    "at": "@",
    "bracketleft": "[",
    "backslash": "\\",
    "bracketright": "]",
    "asciicircum": "^",
    "underscore": "_",
    "grave": "`",
    "braceleft": "{",
    "bar": "|",
    "braceright": "}",
    "asciitilde": "~",
    "bullet": "•",
    "endash": "–",
    "emdash": "—",
    "quoteleft": "‘",
    "quoteright": "’",
    "quotedblleft": "“",
    "quotedblright": "”",
    "ellipsis": "…",
    "trademark": "™",
    "copyright": "©",
    "registered": "®",
    "degree": "°",
    "plusminus": "±",
    "multiply": "×",
    "divide": "÷",
    "fi": "fi",
    "fl": "fl",
    "ff": "ff",
    "ffi": "ffi",
    "ffl": "ffl",
    "Euro": "€",
    "sterling": "£",
    "yen": "¥",
    "section": "§",
    "paragraph": "¶",
    "nbspace": " ",
}


def _glyph_name_to_char(name: str) -> str:
    if name in _GLYPH_TO_UNICODE:
        return _GLYPH_TO_UNICODE[name]
    if len(name) == 1:
        return name
    if name.startswith("uni") and len(name) >= 7:
        try:
            hex_part = name[3:]
            chars = []
            for i in range(0, len(hex_part), 4):
                chunk = hex_part[i : i + 4]
                if len(chunk) == 4:
                    chars.append(chr(int(chunk, 16)))
            if chars:
                return "".join(chars)
        except ValueError:
            pass
    if name.startswith("u") and 5 <= len(name) <= 7:
        try:
            return chr(int(name[1:], 16))
        except ValueError:
            pass
    return ""


def _hex_to_unicode(hex_str: str) -> str:
    cleaned = hex_str.strip()
    if not cleaned:
        return ""
    if len(cleaned) % 2 == 1:
        cleaned = "0" + cleaned
    raw = bytes.fromhex(cleaned)
    if len(raw) == 1:
        return chr(raw[0])
    return raw.decode("utf-16-be", errors="replace")


class ToUnicodeCMap:
    """Decodes PDF character codes to Unicode using a parsed ToUnicode CMap stream."""

    def __init__(self) -> None:
        self.code_lengths: list[int] = []  # descending order of byte lengths to try
        self.char_map: dict[tuple[int, int], str] = {}  # (byte_len, code_int) -> str
        self.ranges: list[tuple[int, int, int, int | list[str]]] = []
        # (byte_len, start, end, dest_int_or_list)

    @classmethod
    def parse(cls, cmap_bytes: bytes) -> ToUnicodeCMap:
        cmap = cls()
        text = cmap_bytes.decode("latin1", errors="ignore")
        lengths: set[int] = set()

        # Parse codespacerange to know valid byte lengths (1, 2, 4)
        for block in re.findall(r"begincodespacerange(.*?)endcodespacerange", text, re.S):
            for lo, _hi in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
                lengths.add(max(1, (len(lo) + 1) // 2))

        # Parse beginbfchar
        for block in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
            for src_hex, dst_hex in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
                blen = max(1, (len(src_hex) + 1) // 2)
                lengths.add(blen)
                cmap.char_map[(blen, int(src_hex, 16))] = _hex_to_unicode(dst_hex)

        # Parse beginbfrange
        for block in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
            # Form 1: <start> <end> <dst_start>
            # Form 2: <start> <end> [<dst1> <dst2> ...]
            pattern = re.compile(
                r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(?:<([0-9A-Fa-f]+)>|\[([^\]]*)\])"
            )
            for m in pattern.finditer(block):
                src_lo, src_hi, dst_hex, dst_arr = m.groups()
                blen = max(1, (len(src_lo) + 1) // 2)
                lengths.add(blen)
                lo_i = int(src_lo, 16)
                hi_i = int(src_hi, 16)
                if dst_hex is not None:
                    if lo_i == hi_i:
                        cmap.char_map[(blen, lo_i)] = _hex_to_unicode(dst_hex)
                    else:
                        cmap.ranges.append((blen, lo_i, hi_i, int(dst_hex, 16)))
                elif dst_arr is not None:
                    vals = [_hex_to_unicode(h) for h in re.findall(r"<([0-9A-Fa-f]+)>", dst_arr)]
                    cmap.ranges.append((blen, lo_i, hi_i, vals))

        cmap.code_lengths = sorted(lengths, reverse=True) if lengths else [2, 1]
        return cmap

    def decode_bytes(self, raw: bytes) -> str:
        out: list[str] = []
        i = 0
        n = len(raw)
        while i < n:
            matched = False
            for blen in self.code_lengths:
                if i + blen > n:
                    continue
                code = int.from_bytes(raw[i : i + blen], "big")
                hit = self.char_map.get((blen, code))
                if hit is not None:
                    out.append(hit)
                    i += blen
                    matched = True
                    break
                for rlen, lo, hi, dst in reversed(self.ranges):
                    if rlen == blen and lo <= code <= hi:
                        offset = code - lo
                        if isinstance(dst, list):
                            if offset < len(dst):
                                out.append(dst[offset])
                        else:
                            cp = dst + offset
                            try:
                                out.append(chr(cp))
                            except ValueError:
                                pass
                        i += blen
                        matched = True
                        break
                if matched:
                    break
            if not matched:
                b = raw[i]
                if 32 <= b <= 126:
                    out.append(chr(b))
                i += 1
        return "".join(out)


class FontDecoder:
    """Resolves a PDF /Font dictionary into a Unicode string decoder + style flags."""

    def __init__(
        self,
        name: str,
        is_bold: bool = False,
        is_italic: bool = False,
        cmap: ToUnicodeCMap | None = None,
        base_encoding: str = "cp1252",
        differences: dict[int, str] | None = None,
        is_cid: bool = False,
        first_char: int = 0,
        widths: list[float] | None = None,
        cid_widths: dict[int, float] | None = None,
        cid_default_width: float = 1000.0,
        unmapped_cid_ordering: str | None = None,
    ):
        self.name = name
        self.is_bold = is_bold
        self.is_italic = is_italic
        self.cmap = cmap
        self.base_encoding = base_encoding
        self.differences = differences or {}
        self.is_cid = is_cid
        self.first_char = first_char
        self.widths = widths
        self.cid_widths = cid_widths
        self.cid_default_width = cid_default_width
        self.unmapped_cid_ordering = unmapped_cid_ordering

    @classmethod
    def from_font_dict(cls, doc: PdfDocument, font_dict: dict[str, Any]) -> FontDecoder:
        base_font = doc.resolve(font_dict.get("BaseFont"))
        fname = base_font.value if isinstance(base_font, PdfName) else str(base_font or "")
        lower = fname.lower()
        is_bold = any(k in lower for k in ("bold", "black", "heavy", "demi", "medi", "semibold"))
        is_italic = any(k in lower for k in ("italic", "oblique", "slant"))

        subtype = doc.resolve(font_dict.get("Subtype"))
        subtype_name = subtype.value if isinstance(subtype, PdfName) else str(subtype or "")
        is_cid = subtype_name == "Type0"

        # Parse /ToUnicode CMap if present
        cmap: ToUnicodeCMap | None = None
        to_uni = doc.resolve(font_dict.get("ToUnicode"))
        if isinstance(to_uni, PdfStream):
            cmap = ToUnicodeCMap.parse(to_uni.get_data(doc))

        # Parse /Encoding
        base_encoding = "cp1252"
        differences: dict[int, str] = {}
        enc = doc.resolve(font_dict.get("Encoding"))
        if isinstance(enc, PdfName):
            base_encoding = _map_encoding_name(enc.value)
        elif isinstance(enc, dict):
            be = doc.resolve(enc.get("BaseEncoding"))
            if isinstance(be, PdfName):
                base_encoding = _map_encoding_name(be.value)
            diffs = doc.resolve(enc.get("Differences"))
            if isinstance(diffs, list):
                cur_code = 0
                for item in diffs:
                    if isinstance(item, int):
                        cur_code = item
                    elif isinstance(item, PdfName):
                        ch = _glyph_name_to_char(item.value)
                        if ch:
                            differences[cur_code] = ch
                        cur_code += 1

        # TeX Computer Modern OT1 fonts (CMR/CMBX/CMTI/CMSS/CMSL/CMCSC) encode ligatures at 0x0B-0x0F
        if cmap is None and not differences:
            short_font = fname.split("+")[-1].upper()
            if re.match(r"^CM(?:R|BX|TI|SS|SL|CSC|MI|SY)\d*", short_font):
                differences = {
                    0x0B: "ff",
                    0x0C: "fi",
                    0x0D: "fl",
                    0x0E: "ffi",
                    0x0F: "ffl",
                    0x7B: "–",
                    0x7C: "—",
                }

        # Map Wingdings / Symbol bullet codes when ToUnicode is absent
        if cmap is None and not differences:
            if "wingdings" in lower:
                differences = {0x6C: "•", 0x6E: "•", 0x75: "•", 0x76: "•", 0xA7: "•", 0xFC: "•"}
            elif lower == "symbol" or lower.endswith("+symbol"):
                differences = {0xB7: "•"}

        # Parse exact glyph widths (/Widths for simple fonts, /DW & /W for CID Type0)
        first_char = 0
        widths: list[float] | None = None
        cid_widths: dict[int, float] | None = None
        cid_default_width = 1000.0

        if not is_cid:
            fc_val = doc.resolve(font_dict.get("FirstChar"))
            w_arr = doc.resolve(font_dict.get("Widths"))
            if isinstance(fc_val, int) and isinstance(w_arr, list) and w_arr:
                first_char = fc_val
                widths = [float(v) if isinstance(v, (int, float)) else 500.0 for v in w_arr]
        unmapped_cid_ordering: str | None = None
        if not is_cid:
            pass
        else:
            desc = doc.resolve(font_dict.get("DescendantFonts"))
            if isinstance(desc, list) and desc:
                cid_font = doc.resolve(desc[0])
                if isinstance(cid_font, dict):
                    if cmap is None and base_encoding in ("cp1252", "mac_roman"):
                        csi = doc.resolve(cid_font.get("CIDSystemInfo"))
                        if isinstance(csi, dict):
                            ord_v = doc.resolve(csi.get("Ordering"))
                            ord_s = ord_v.decode("latin1", errors="ignore") if isinstance(ord_v, bytes) else str(ord_v or "")
                            if ord_s in ("CNS1", "GB1", "Japan1", "Korea1"):
                                unmapped_cid_ordering = f"Adobe-{ord_s}"
                    dw = doc.resolve(cid_font.get("DW"))
                    if isinstance(dw, (int, float)) and dw > 0:
                        cid_default_width = float(dw)
                    w_arr = doc.resolve(cid_font.get("W"))
                    if isinstance(w_arr, list) and w_arr:
                        parsed_cw: dict[int, float] = {}
                        wi = 0
                        wn = len(w_arr)
                        while wi < wn:
                            c_start = doc.resolve(w_arr[wi])
                            if not isinstance(c_start, int):
                                wi += 1
                                continue
                            if wi + 1 >= wn:
                                break
                            nxt = doc.resolve(w_arr[wi + 1])
                            if isinstance(nxt, list):
                                for offset, wv in enumerate(nxt):
                                    if isinstance(wv, (int, float)):
                                        parsed_cw[c_start + offset] = float(wv)
                                wi += 2
                            elif isinstance(nxt, int) and wi + 2 < wn:
                                wv = doc.resolve(w_arr[wi + 2])
                                if isinstance(wv, (int, float)) and nxt >= c_start and (nxt - c_start) <= 65535:
                                    wf = float(wv)
                                    for cid in range(c_start, nxt + 1):
                                        parsed_cw[cid] = wf
                                wi += 3
                            else:
                                wi += 1
                        if parsed_cw:
                            cid_widths = parsed_cw

        return cls(
            name=fname,
            is_bold=is_bold,
            is_italic=is_italic,
            cmap=cmap,
            base_encoding=base_encoding,
            differences=differences,
            is_cid=is_cid,
            first_char=first_char,
            widths=widths,
            cid_widths=cid_widths,
            cid_default_width=cid_default_width,
            unmapped_cid_ordering=unmapped_cid_ordering,
        )

    def measure_raw_width(self, raw: bytes, eff_size: float, horiz_scale: float = 1.0) -> float | None:
        """Compute exact PDF glyph advance width in user-space units using /Widths or CID /W."""
        if not raw:
            return 0.0
        if self.widths is not None:
            total = 0.0
            fc = self.first_char
            wlen = len(self.widths)
            for b in raw:
                idx = b - fc
                if 0 <= idx < wlen:
                    total += self.widths[idx]
                else:
                    total += 500.0
            return (total / 1000.0) * eff_size * horiz_scale
        if self.is_cid and self.cid_widths is not None and len(raw) >= 2 and len(raw) % 2 == 0:
            total = 0.0
            dw = self.cid_default_width
            cw = self.cid_widths
            for i in range(0, len(raw), 2):
                cid = (raw[i] << 8) | raw[i + 1]
                total += cw.get(cid, dw)
            return (total / 1000.0) * eff_size * horiz_scale
        return None

    def decode(self, raw: bytes) -> str:
        if self.cmap is not None:
            return _normalize_ligatures(self.cmap.decode_bytes(raw))
        if self.base_encoding not in ("cp1252", "mac_roman"):
            # Predefined CJK CMap encoding (e.g. GBK-EUC-H, 90ms-RKSJ-H, UniJIS-UTF16-H)
            return _normalize_ligatures(raw.decode(self.base_encoding, errors="replace"))
        if self.is_cid and len(raw) >= 2 and len(raw) % 2 == 0:
            # Identity-H without ToUnicode: best-effort UTF-16BE
            return _normalize_ligatures(raw.decode("utf-16-be", errors="replace"))
        if self.differences:
            out: list[str] = []
            for b in raw:
                if b in self.differences:
                    out.append(self.differences[b])
                else:
                    out.append(bytes([b]).decode(self.base_encoding, errors="replace"))
            return _normalize_ligatures("".join(out))
        return _normalize_ligatures(raw.decode(self.base_encoding, errors="replace"))


_LIGATURE_TABLE = str.maketrans({
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "ﬅ": "st",
    "ﬆ": "st",
})


def _normalize_ligatures(text: str) -> str:
    return text.translate(_LIGATURE_TABLE)


_CJK_ENCODING_MAP: dict[str, str] = {
    # Simplified Chinese
    "GBK-EUC-H": "gb18030",
    "GBK-EUC-V": "gb18030",
    "GBpc-EUC-H": "gb18030",
    "GBpc-EUC-V": "gb18030",
    "GB-EUC-H": "gb18030",
    "GB-EUC-V": "gb18030",
    "GBK2K-H": "gb18030",
    "GBK2K-V": "gb18030",
    "UniGB-UTF16-H": "utf-16-be",
    "UniGB-UTF16-V": "utf-16-be",
    "UniGB-UCS2-H": "utf-16-be",
    "UniGB-UCS2-V": "utf-16-be",
    # Traditional Chinese
    "B5pc-H": "big5hkscs",
    "B5pc-V": "big5hkscs",
    "ETen-B5-H": "big5hkscs",
    "ETen-B5-V": "big5hkscs",
    "HKscs-B5-H": "big5hkscs",
    "HKscs-B5-V": "big5hkscs",
    "UniCNS-UTF16-H": "utf-16-be",
    "UniCNS-UTF16-V": "utf-16-be",
    "UniCNS-UCS2-H": "utf-16-be",
    "UniCNS-UCS2-V": "utf-16-be",
    # Japanese
    "90ms-RKSJ-H": "cp932",
    "90ms-RKSJ-V": "cp932",
    "90msp-RKSJ-H": "cp932",
    "90msp-RKSJ-V": "cp932",
    "83pv-RKSJ-H": "cp932",
    "RKSJ-H": "cp932",
    "RKSJ-V": "cp932",
    "EUC-H": "euc_jp",
    "EUC-V": "euc_jp",
    "UniJIS-UTF16-H": "utf-16-be",
    "UniJIS-UTF16-V": "utf-16-be",
    "UniJIS-UCS2-H": "utf-16-be",
    "UniJIS-UCS2-V": "utf-16-be",
    # Korean
    "KSCms-UHC-H": "cp949",
    "KSCms-UHC-V": "cp949",
    "KSC-EUC-H": "cp949",
    "KSC-EUC-V": "cp949",
    "UniKS-UTF16-H": "utf-16-be",
    "UniKS-UTF16-V": "utf-16-be",
    "UniKS-UCS2-H": "utf-16-be",
    "UniKS-UCS2-V": "utf-16-be",
}


def _map_encoding_name(name: str) -> str:
    if name in _CJK_ENCODING_MAP:
        return _CJK_ENCODING_MAP[name]
    if name == "MacRomanEncoding":
        return "mac_roman"
    if name in ("WinAnsiEncoding", "PDFDocEncoding", "StandardEncoding"):
        return "cp1252"
    return "cp1252"
