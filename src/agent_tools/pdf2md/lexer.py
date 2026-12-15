"""Pure-Python PDF lexer, object parser, XRef/XRef-stream and ObjStm reader."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .filters import decode_stream

_WHITESPACE = frozenset(b" \t\r\n\x0c\x00")
_DELIMITERS = frozenset(b"()<>[]{}/%")


@dataclass(frozen=True)
class PdfRef:
    obj_num: int
    gen_num: int = 0


@dataclass(frozen=True)
class PdfName:
    value: str

    def __str__(self) -> str:
        return self.value


@dataclass
class PdfStream:
    dictionary: dict[str, Any]
    raw_data: bytes
    _decoded: bytes | None = None

    def get_data(self, doc: PdfDocument | None = None) -> bytes:
        if self._decoded is not None:
            return self._decoded
        flt = self.dictionary.get("Filter")
        parms = self.dictionary.get("DecodeParms")
        if doc is not None:
            flt = doc.resolve(flt)
            parms = doc.resolve(parms)
            if isinstance(parms, list):
                parms = [doc.resolve(p) for p in parms]
        if isinstance(flt, PdfName):
            filters: list[str] | None = [flt.value]
        elif isinstance(flt, list):
            filters = [f.value if isinstance(f, PdfName) else str(f) for f in flt]
        else:
            filters = None
        self._decoded = decode_stream(self.raw_data, filters, parms)
        return self._decoded


class PdfParser:
    """Recursive-descent parser for PDF objects at a byte buffer offset."""

    def __init__(self, data: bytes, pos: int = 0):
        self.data = data
        self.n = len(data)
        self.pos = pos

    def skip_ws_and_comments(self) -> None:
        data, n, pos = self.data, self.n, self.pos
        while pos < n:
            b = data[pos]
            if b in _WHITESPACE:
                pos += 1
            elif b == 37:  # '%'
                while pos < n and data[pos] not in (10, 13):
                    pos += 1
            else:
                break
        self.pos = pos

    def read_object(self) -> Any:
        self.skip_ws_and_comments()
        if self.pos >= self.n:
            return None
        b = self.data[self.pos]

        if b == 47:  # '/' Name
            return self._read_name()
        if b == 40:  # '(' Literal string
            return self._read_literal_string()
        if b == 60:  # '<' Hex string or '<<' Dict
            if self.pos + 1 < self.n and self.data[self.pos + 1] == 60:
                return self._read_dict_or_stream()
            return self._read_hex_string()
        if b == 91:  # '[' Array
            return self._read_array()
        if b in (93, 62):  # unexpected ']' or '>'
            self.pos += 1
            return None

        tok = self._read_keyword_or_number()
        if tok == "true":
            return True
        if tok == "false":
            return False
        if tok == "null":
            return None

        # Check for indirect reference: "<int> <int> R"
        if isinstance(tok, int):
            saved = self.pos
            self.skip_ws_and_comments()
            if self.pos < self.n and (48 <= self.data[self.pos] <= 57):
                gen = self._read_keyword_or_number()
                if isinstance(gen, int):
                    self.skip_ws_and_comments()
                    if (
                        self.pos < self.n
                        and self.data[self.pos] == 82  # 'R'
                        and (
                            self.pos + 1 >= self.n
                            or self.data[self.pos + 1] in _WHITESPACE
                            or self.data[self.pos + 1] in _DELIMITERS
                        )
                    ):
                        self.pos += 1
                        return PdfRef(tok, gen)
            self.pos = saved
        return tok

    def _read_name(self) -> PdfName:
        self.pos += 1  # skip '/'
        out = bytearray()
        data, n = self.data, self.n
        while self.pos < n:
            b = data[self.pos]
            if b in _WHITESPACE or b in _DELIMITERS:
                break
            if b == 35 and self.pos + 2 < n:  # '#xx'
                hx = data[self.pos + 1 : self.pos + 3]
                try:
                    out.append(int(hx, 16))
                    self.pos += 3
                    continue
                except ValueError:
                    pass
            out.append(b)
            self.pos += 1
        try:
            return PdfName(out.decode("utf-8"))
        except UnicodeDecodeError:
            return PdfName(out.decode("latin1"))

    def _read_literal_string(self) -> bytes:
        self.pos += 1  # skip '('
        out = bytearray()
        depth = 1
        data, n = self.data, self.n
        while self.pos < n and depth > 0:
            b = data[self.pos]
            self.pos += 1
            if b == 92:  # '\'
                if self.pos >= n:
                    break
                nxt = data[self.pos]
                self.pos += 1
                if nxt == 110:  # n
                    out.append(10)
                elif nxt == 114:  # r
                    out.append(13)
                elif nxt == 116:  # t
                    out.append(9)
                elif nxt == 98:  # b
                    out.append(8)
                elif nxt == 102:  # f
                    out.append(12)
                elif nxt in (40, 41, 92):
                    out.append(nxt)
                elif nxt == 13:
                    if self.pos < n and data[self.pos] == 10:
                        self.pos += 1
                elif nxt == 10:
                    pass
                elif 48 <= nxt <= 55:  # octal
                    oct_digits = bytes([nxt])
                    for _ in range(2):
                        if self.pos < n and 48 <= data[self.pos] <= 55:
                            oct_digits += bytes([data[self.pos]])
                            self.pos += 1
                        else:
                            break
                    out.append(int(oct_digits, 8) & 0xFF)
                else:
                    out.append(nxt)
            elif b == 40:  # '('
                depth += 1
                out.append(b)
            elif b == 41:  # ')'
                depth -= 1
                if depth > 0:
                    out.append(b)
            else:
                out.append(b)
        return bytes(out)

    def _read_hex_string(self) -> bytes:
        self.pos += 1  # skip '<'
        buf = bytearray()
        data, n = self.data, self.n
        while self.pos < n:
            b = data[self.pos]
            self.pos += 1
            if b == 62:  # '>'
                break
            if b not in _WHITESPACE:
                buf.append(b)
        if len(buf) % 2 == 1:
            buf.append(48)  # '0'
        try:
            return bytes.fromhex(buf.decode("ascii"))
        except ValueError:
            return b""

    def _read_array(self) -> list[Any]:
        self.pos += 1  # skip '['
        items: list[Any] = []
        while self.pos < self.n:
            self.skip_ws_and_comments()
            if self.pos >= self.n:
                break
            if self.data[self.pos] == 93:  # ']'
                self.pos += 1
                break
            items.append(self.read_object())
        return items

    def _read_dict_or_stream(self) -> dict[str, Any] | PdfStream:
        self.pos += 2  # skip '<<'
        result: dict[str, Any] = {}
        while self.pos < self.n:
            self.skip_ws_and_comments()
            if self.pos + 1 < self.n and self.data[self.pos : self.pos + 2] == b">>":
                self.pos += 2
                break
            key = self.read_object()
            if key is None:
                break
            val = self.read_object()
            key_str = key.value if isinstance(key, PdfName) else str(key)
            result[key_str] = val

        # Check if followed by 'stream'
        saved = self.pos
        self.skip_ws_and_comments()
        if self.data[self.pos : self.pos + 6] == b"stream":
            self.pos += 6
            if self.pos < self.n and self.data[self.pos] == 13:
                self.pos += 1
            if self.pos < self.n and self.data[self.pos] == 10:
                self.pos += 1
            stream_start = self.pos
            length = result.get("Length")
            raw_data = b""
            if isinstance(length, int) and length >= 0 and stream_start + length <= self.n:
                candidate = self.data[stream_start : stream_start + length]
                end_check = self.data[stream_start + length : stream_start + length + 32].lstrip()
                if end_check.startswith(b"endstream"):
                    raw_data = candidate
                    self.pos = stream_start + length
                    idx = self.data.find(b"endstream", self.pos)
                    if idx != -1:
                        self.pos = idx + 9
                    return PdfStream(result, raw_data)

            # Fallback: scan for endstream
            end_idx = self.data.find(b"endstream", stream_start)
            if end_idx != -1:
                raw_data = self.data[stream_start:end_idx]
                if raw_data.endswith(b"\r\n"):
                    raw_data = raw_data[:-2]
                elif raw_data.endswith((b"\n", b"\r")):
                    raw_data = raw_data[:-1]
                self.pos = end_idx + 9
            return PdfStream(result, raw_data)

        self.pos = saved
        return result

    def _read_keyword_or_number(self) -> Any:
        start = self.pos
        data, n = self.data, self.n
        while self.pos < n:
            b = data[self.pos]
            if b in _WHITESPACE or b in _DELIMITERS:
                break
            self.pos += 1
        token = data[start : self.pos].decode("latin1")
        if not token:
            self.pos += 1
            return None
        try:
            return int(token)
        except ValueError:
            try:
                return float(token)
            except ValueError:
                return token


class PdfDocument:
    """Random-access PDF object store supporting classic XRef, XRef streams, and ObjStm."""

    def __init__(self, data: bytes):
        self.data = data
        self.xref: dict[int, tuple[str, int, int]] = {}
        # entry format: ("offset", byte_offset, gen) or ("objstm", stm_obj_num, idx_in_stm)
        self.trailer: dict[str, Any] = {}
        self._obj_cache: dict[int, Any] = {}
        self._objstm_cache: dict[int, dict[int, Any]] = {}
        self.is_encrypted: bool = False
        self._load_xref()

    def _load_xref(self) -> None:
        idx = self.data.rfind(b"startxref")
        visited_offsets: set[int] = set()
        if idx != -1:
            m = re.search(rb"startxref\s+(\d+)", self.data[idx:])
            if m:
                offset = int(m.group(1))
                self._parse_xref_at(offset, visited_offsets)

        if not self.xref or "Root" not in self.trailer:
            self._fallback_scan_objects()

        if "Encrypt" in self.trailer and self.trailer["Encrypt"] is not None:
            self.is_encrypted = True

    def _parse_xref_at(self, offset: int, visited: set[int]) -> None:
        if offset in visited or offset < 0 or offset >= len(self.data):
            return
        visited.add(offset)
        parser = PdfParser(self.data, offset)
        parser.skip_ws_and_comments()

        if self.data[parser.pos : parser.pos + 4] == b"xref":
            parser.pos += 4
            self._parse_classic_xref(parser, visited)
        else:
            # PDF 1.5+ Cross-Reference Stream object: "<num> <gen> obj <<...>> stream..."
            obj_num = parser.read_object()
            gen_num = parser.read_object()
            kw = parser.read_object()
            if isinstance(obj_num, int) and isinstance(gen_num, int) and kw == "obj":
                stm = parser.read_object()
                if isinstance(stm, PdfStream):
                    self._parse_xref_stream(stm, visited)

    def _parse_classic_xref(self, parser: PdfParser, visited: set[int]) -> None:
        while parser.pos < parser.n:
            parser.skip_ws_and_comments()
            if self.data[parser.pos : parser.pos + 7] == b"trailer":
                parser.pos += 7
                tr = parser.read_object()
                if isinstance(tr, dict):
                    for k, v in tr.items():
                        if k not in self.trailer:
                            self.trailer[k] = v
                    prev = tr.get("Prev")
                    if isinstance(prev, int):
                        self._parse_xref_at(prev, visited)
                    xref_stm = tr.get("XRefStm")
                    if isinstance(xref_stm, int):
                        self._parse_xref_at(xref_stm, visited)
                break
            start_obj = parser.read_object()
            count = parser.read_object()
            if not isinstance(start_obj, int) or not isinstance(count, int):
                break
            for i in range(count):
                off = parser.read_object()
                gen = parser.read_object()
                flag = parser.read_object()
                obj_id = start_obj + i
                if flag == "n" and isinstance(off, int) and obj_id not in self.xref:
                    self.xref[obj_id] = ("offset", off, int(gen) if isinstance(gen, int) else 0)

    def _parse_xref_stream(self, stm: PdfStream, visited: set[int]) -> None:
        d = stm.dictionary
        for k in ("Root", "Info", "Encrypt", "Size"):
            if k in d and k not in self.trailer:
                self.trailer[k] = d[k]

        w = d.get("W")
        if not isinstance(w, list) or len(w) != 3:
            return
        w0, w1, w2 = int(w[0]), int(w[1]), int(w[2])
        entry_size = w0 + w1 + w2
        if entry_size <= 0:
            return

        size = int(d.get("Size", 0) or 0)
        index = d.get("Index")
        if isinstance(index, list) and len(index) >= 2:
            ranges = [(int(index[i]), int(index[i + 1])) for i in range(0, len(index) - 1, 2)]
        else:
            ranges = [(0, size)]

        raw = stm.get_data(self)
        pos = 0
        for start_obj, count in ranges:
            for i in range(count):
                if pos + entry_size > len(raw):
                    break
                f0 = int.from_bytes(raw[pos : pos + w0], "big") if w0 > 0 else 1
                f1 = int.from_bytes(raw[pos + w0 : pos + w0 + w1], "big") if w1 > 0 else 0
                f2 = int.from_bytes(raw[pos + w0 + w1 : pos + entry_size], "big") if w2 > 0 else 0
                pos += entry_size

                obj_id = start_obj + i
                if obj_id in self.xref:
                    continue
                if f0 == 1:
                    self.xref[obj_id] = ("offset", f1, f2)
                elif f0 == 2:
                    self.xref[obj_id] = ("objstm", f1, f2)

        prev = d.get("Prev")
        if isinstance(prev, int):
            self._parse_xref_at(prev, visited)

    def _fallback_scan_objects(self) -> None:
        for m in re.finditer(rb"(?:^|[\r\n])(\d+)\s+(\d+)\s+obj\b", self.data):
            obj_num = int(m.group(1))
            gen_num = int(m.group(2))
            if obj_num not in self.xref:
                start = m.start(1)
                self.xref[obj_num] = ("offset", start, gen_num)

        if "Root" not in self.trailer:
            for m in re.finditer(rb"/Type\s*/Catalog\b", self.data):
                # Find enclosing object
                back = self.data.rfind(b"obj", max(0, m.start() - 512), m.start())
                if back != -1:
                    hdr = re.search(rb"(\d+)\s+(\d+)\s+obj\s*$", self.data[max(0, back - 32) : back + 3])
                    if hdr:
                        self.trailer["Root"] = PdfRef(int(hdr.group(1)), int(hdr.group(2)))
                        break

    def get_object(self, obj_num: int) -> Any:
        if obj_num in self._obj_cache:
            return self._obj_cache[obj_num]
        entry = self.xref.get(obj_num)
        if entry is None:
            return None
        kind, a, b = entry
        if kind == "offset":
            parser = PdfParser(self.data, a)
            _n = parser.read_object()
            _g = parser.read_object()
            kw = parser.read_object()
            if kw != "obj":
                return None
            obj = parser.read_object()
            self._obj_cache[obj_num] = obj
            return obj
        if kind == "objstm":
            stm_objs = self._load_objstm(a)
            obj = stm_objs.get(obj_num)
            self._obj_cache[obj_num] = obj
            return obj
        return None

    def _load_objstm(self, stm_obj_num: int) -> dict[int, Any]:
        if stm_obj_num in self._objstm_cache:
            return self._objstm_cache[stm_obj_num]
        stm = self.get_object(stm_obj_num)
        result: dict[int, Any] = {}
        if isinstance(stm, PdfStream):
            n_objs = int(stm.dictionary.get("N", 0) or 0)
            first = int(stm.dictionary.get("First", 0) or 0)
            raw = stm.get_data(self)
            header_parser = PdfParser(raw, 0)
            pairs: list[tuple[int, int]] = []
            for _ in range(n_objs):
                onum = header_parser.read_object()
                off = header_parser.read_object()
                if isinstance(onum, int) and isinstance(off, int):
                    pairs.append((onum, off))
            for onum, off in pairs:
                obj_parser = PdfParser(raw, first + off)
                result[onum] = obj_parser.read_object()
        self._objstm_cache[stm_obj_num] = result
        return result

    def resolve(self, obj: Any, depth: int = 0) -> Any:
        if depth > 12:
            return obj
        if isinstance(obj, PdfRef):
            return self.resolve(self.get_object(obj.obj_num), depth + 1)
        return obj

    def get_pages(self) -> list[dict[str, Any]]:
        """Walk the /Pages tree and return resolved page dictionaries with inherited attributes."""
        root = self.resolve(self.trailer.get("Root"))
        if not isinstance(root, dict):
            return []
        pages_root = self.resolve(root.get("Pages"))
        if not isinstance(pages_root, dict):
            return []

        pages: list[dict[str, Any]] = []
        visited: set[int] = set()

        def walk(node_ref: Any, inherited_resources: dict[str, Any], inherited_mediabox: Any) -> None:
            if isinstance(node_ref, PdfRef):
                if node_ref.obj_num in visited:
                    return
                visited.add(node_ref.obj_num)
            node = self.resolve(node_ref)
            if not isinstance(node, dict):
                return
            res = self.resolve(node.get("Resources"))
            merged_res = dict(inherited_resources)
            if isinstance(res, dict):
                merged_res.update(res)
            mbox = self.resolve(node.get("MediaBox")) or inherited_mediabox

            node_type = node.get("Type")
            type_name = node_type.value if isinstance(node_type, PdfName) else str(node_type or "")
            if type_name == "Page":
                page_copy = dict(node)
                page_copy["_inherited_resources"] = merged_res
                if "MediaBox" not in page_copy and mbox is not None:
                    page_copy["MediaBox"] = mbox
                pages.append(page_copy)
            else:
                kids = self.resolve(node.get("Kids"))
                if isinstance(kids, list):
                    for kid in kids:
                        walk(kid, merged_res, mbox)

        walk(root.get("Pages"), {}, None)
        return pages

    def get_metadata(self) -> dict[str, str]:
        info = self.resolve(self.trailer.get("Info"))
        if not isinstance(info, dict):
            return {}
        out: dict[str, str] = {}
        for key in ("Title", "Author", "Subject", "Creator", "Producer"):
            val = self.resolve(info.get(key))
            if isinstance(val, bytes):
                out[key.lower()] = decode_pdf_text_string(val)
        return out


def decode_pdf_text_string(raw: bytes) -> str:
    """Decode a PDF text string (UTF-16BE with BOM, UTF-8 with BOM, or PDFDocEncoding)."""
    if raw.startswith(b"\xfe\xff"):
        return raw[2:].decode("utf-16-be", errors="replace")
    if raw.startswith(b"\xff\xfe"):
        return raw[2:].decode("utf-16-le", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace")
    return raw.decode("latin1", errors="replace")
