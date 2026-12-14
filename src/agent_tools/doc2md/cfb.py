"""Pure-Python MS-CFB (OLE2 Compound Binary File) reader for legacy .doc files."""

from __future__ import annotations

import struct
from dataclasses import dataclass

_CFB_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_END_OF_CHAIN = 0xFFFFFFFE
_FREE_SECT = 0xFFFFFFFF
_FAT_SECT = 0xFFFFFFFD
_DIFAT_SECT = 0xFFFFFFFC
_NO_STREAM = 0xFFFFFFFF


@dataclass
class DirectoryEntry:
    name: str
    obj_type: int  # 1=storage, 2=stream, 5=root
    start_sector: int
    size: int


class CompoundFile:
    """Minimal, spec-compliant Microsoft Compound File Binary (OLE2) reader."""

    def __init__(self, data: bytes):
        if len(data) < 512 or data[:8] != _CFB_MAGIC:
            raise ValueError("Not a valid OLE2 Compound Binary File.")
        self.data = data

        # Parse 512-byte CFB header
        major_ver = struct.unpack_from("<H", data, 0x1A)[0]
        sector_shift = struct.unpack_from("<H", data, 0x1E)[0]
        mini_sector_shift = struct.unpack_from("<H", data, 0x20)[0]

        self.major_ver = major_ver
        self.sector_size = 1 << sector_shift  # 512 (v3) or 4096 (v4)
        self.mini_sector_size = 1 << mini_sector_shift  # typically 64

        self.num_fat_sectors = struct.unpack_from("<I", data, 0x2C)[0]
        self.first_dir_sector = struct.unpack_from("<I", data, 0x30)[0]
        self.mini_cutoff = struct.unpack_from("<I", data, 0x38)[0]  # typically 4096
        self.first_minifat_sector = struct.unpack_from("<I", data, 0x3C)[0]
        self.num_minifat_sectors = struct.unpack_from("<I", data, 0x40)[0]
        self.first_difat_sector = struct.unpack_from("<I", data, 0x44)[0]
        self.num_difat_sectors = struct.unpack_from("<I", data, 0x48)[0]

        self.fat: list[int] = self._load_fat()
        self.minifat: list[int] = self._load_minifat()
        self.entries: dict[str, DirectoryEntry] = {}
        self.root_entry: DirectoryEntry | None = None
        self._load_directory()
        self.mini_stream: bytes = (
            self._read_regular_chain(self.root_entry.start_sector, self.root_entry.size)
            if self.root_entry and self.root_entry.start_sector < 0xFFFFFFFA
            else b""
        )

    def _sector_offset(self, sector_id: int) -> int:
        return (sector_id + 1) * self.sector_size

    def _read_sector(self, sector_id: int) -> bytes:
        off = self._sector_offset(sector_id)
        return self.data[off : off + self.sector_size]

    def _load_fat(self) -> list[int]:
        difat: list[int] = list(struct.unpack_from("<109I", self.data, 0x4C))
        next_difat = self.first_difat_sector
        visited: set[int] = set()
        entries_per_sector = self.sector_size // 4

        while (
            next_difat < 0xFFFFFFFA
            and next_difat not in visited
            and len(visited) <= max(self.num_difat_sectors, 1024)
        ):
            visited.add(next_difat)
            sec = self._read_sector(next_difat)
            if len(sec) < self.sector_size:
                break
            vals = struct.unpack_from(f"<{entries_per_sector}I", sec, 0)
            difat.extend(vals[:-1])
            next_difat = vals[-1]

        fat: list[int] = []
        for fat_sec_id in difat:
            if fat_sec_id >= 0xFFFFFFFA:
                continue
            sec = self._read_sector(fat_sec_id)
            if len(sec) < self.sector_size:
                break
            fat.extend(struct.unpack_from(f"<{entries_per_sector}I", sec, 0))
        return fat

    def _read_regular_chain(self, start_sector: int, max_size: int | None = None) -> bytes:
        chunks: list[bytes] = []
        cur = start_sector
        visited: set[int] = set()
        total = 0
        while cur < 0xFFFFFFFA and cur not in visited:
            visited.add(cur)
            sec = self._read_sector(cur)
            if not sec:
                break
            chunks.append(sec)
            total += len(sec)
            if max_size is not None and total >= max_size:
                break
            if cur >= len(self.fat):
                break
            cur = self.fat[cur]
        buf = b"".join(chunks)
        return buf[:max_size] if max_size is not None else buf

    def _load_minifat(self) -> list[int]:
        if self.first_minifat_sector >= 0xFFFFFFFA or self.num_minifat_sectors == 0:
            return []
        raw = self._read_regular_chain(self.first_minifat_sector)
        count = len(raw) // 4
        return list(struct.unpack_from(f"<{count}I", raw, 0))

    def _load_directory(self) -> None:
        raw = self._read_regular_chain(self.first_dir_sector)
        for off in range(0, len(raw) - 127, 128):
            name_len = struct.unpack_from("<H", raw, off + 0x40)[0]
            obj_type = raw[off + 0x42]
            if obj_type == 0 or name_len == 0 or name_len > 64:
                continue
            name_bytes = raw[off : off + max(0, name_len - 2)]
            name = name_bytes.decode("utf-16-le", errors="replace")
            start_sector = struct.unpack_from("<I", raw, off + 0x74)[0]
            if self.major_ver >= 4:
                size = struct.unpack_from("<Q", raw, off + 0x78)[0]
            else:
                size = struct.unpack_from("<I", raw, off + 0x78)[0]
            entry = DirectoryEntry(name=name, obj_type=obj_type, start_sector=start_sector, size=size)
            if obj_type == 5:
                self.root_entry = entry
            elif obj_type == 2:
                self.entries[name] = entry

    def has_stream(self, name: str) -> bool:
        return name in self.entries

    def read_stream(self, name: str) -> bytes:
        entry = self.entries.get(name)
        if entry is None:
            raise KeyError(f"OLE2 stream not found: {name}")
        if entry.size == 0:
            return b""
        if entry.size < self.mini_cutoff and self.mini_stream:
            return self._read_mini_chain(entry.start_sector, entry.size)
        return self._read_regular_chain(entry.start_sector, entry.size)

    def _read_mini_chain(self, start_sector: int, size: int) -> bytes:
        chunks: list[bytes] = []
        cur = start_sector
        visited: set[int] = set()
        total = 0
        msz = self.mini_sector_size
        while cur < 0xFFFFFFFA and cur not in visited and total < size:
            visited.add(cur)
            off = cur * msz
            chunk = self.mini_stream[off : off + msz]
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if cur >= len(self.minifat):
                break
            cur = self.minifat[cur]
        return b"".join(chunks)[:size]
