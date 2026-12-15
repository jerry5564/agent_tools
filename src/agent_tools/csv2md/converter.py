"""Zero-dependency pure-Python CSV/TSV to Markdown table converter."""

from __future__ import annotations

import csv
import io
from pathlib import Path

from ..common import (
    ConvertOptions,
    ConvertResult,
    clean_markdown,
    format_markdown_table,
    read_input_bytes,
)


def _decode_csv_bytes(raw: bytes) -> tuple[str, str]:
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", errors="replace"), "utf-8-sig"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="replace"), "utf-16"
    for enc in ("utf-8", "gb18030", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def _detect_delimiter(text: str, source_path: str | None) -> str:
    if source_path and Path(source_path).suffix.lower() == ".tsv":
        return "\t"
    sample = "\n".join(text.splitlines()[:25])
    if sample.strip():
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
            if dialect.delimiter:
                return dialect.delimiter
        except csv.Error:
            pass
    # Fallback frequency heuristic on first non-empty line
    for line in text.splitlines():
        if line.strip():
            counts = {d: line.count(d) for d in ("\t", ",", ";", "|")}
            best = max(counts, key=counts.get)  # type: ignore[arg-type]
            if counts[best] > 0:
                return best
            break
    return ","


def csv_to_markdown(
    source: str | Path | bytes,
    options: ConvertOptions | None = None,
) -> ConvertResult:
    """Convert a CSV or TSV file into a clean GitHub-Flavored Markdown table."""
    opts = options or ConvertOptions()
    raw, src_path = read_input_bytes(source)
    text, encoding = _decode_csv_bytes(raw)
    delimiter = _detect_delimiter(text, src_path)

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    rows: list[list[str]] = []
    warnings: list[str] = []
    for row in reader:
        if any(cell.strip() for cell in row):
            rows.append([cell.strip() for cell in row])

    total_rows = len(rows)
    max_cols = max((len(r) for r in rows), default=0)

    # Support optional max_pages as a soft row cap (e.g., max_pages * 100 rows) only if explicitly set?
    # Better: keep full rows unless empty; warn if huge (> 5000 rows).
    if total_rows > 5000:
        warnings.append(f"Large CSV ({total_rows} rows); consider filtering or chunking for LLM context windows.")

    md = format_markdown_table(rows) if (opts.preserve_tables and rows) else "\n".join(
        " | ".join(r) for r in rows
    )

    return ConvertResult(
        markdown=clean_markdown(md),
        source_format="tsv" if delimiter == "\t" else "csv",
        source_path=src_path,
        page_count=1,
        metadata={
            "encoding": encoding,
            "delimiter": delimiter,
            "row_count": total_rows,
            "col_count": max_cols,
        },
        warnings=warnings,
    )
