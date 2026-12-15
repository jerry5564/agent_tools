"""Shared data models and Markdown formatting utilities for agent_tools."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

ImageCaptioner = Callable[[bytes, str], str]
PageRenderer = Callable[[bytes, int], bytes]


@dataclass
class ConvertOptions:
    """Configuration options shared across document converters."""

    extract_images: bool = False
    image_output_dir: str | Path | None = None
    image_captioner: ImageCaptioner | None = None
    include_page_breaks: bool = False
    strip_headers_footers: bool = True
    strip_watermarks: bool = True
    max_pages: int | None = None
    preserve_tables: bool = True
    normalize_whitespace: bool = True
    auto_image_fallback: bool = True
    page_renderer: PageRenderer | None = None


@dataclass
class ConvertResult:
    """Standardized output returned by every converter for AI Agent consumption."""

    markdown: str
    source_format: str
    source_path: str | None = None
    page_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    extracted_images: list[str] = field(default_factory=list)
    images: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "markdown": self.markdown,
            "source_format": self.source_format,
            "source_path": self.source_path,
            "page_count": self.page_count,
            "metadata": self.metadata,
            "warnings": self.warnings,
            "extracted_images": self.extracted_images,
            "images": self.images,
        }

    def to_multimodal_content(self) -> list[dict[str, Any]]:
        """Return an OpenAI-compatible multimodal content array (Markdown text + extracted image_url blocks)."""
        parts: list[dict[str, Any]] = []
        if self.markdown and self.markdown.strip():
            parts.append({"type": "text", "text": self.markdown})
        for img in self.images:
            uri = img.get("data_uri")
            if uri:
                parts.append({"type": "image_url", "image_url": {"url": uri}})
        return parts


_CJK_RANGE = (
    r"\u4e00-\u9fff"
    r"\u3400-\u4dbf"
    r"\u3000-\u303f"
    r"\uff00-\uffef"
    r"\u3040-\u30ff"
    r"\uac00-\ud7af"
)
_CJK_CHAR_RE = re.compile(f"[{_CJK_RANGE}]")


def is_cjk_char(ch: str) -> bool:
    """Return True if a single character is CJK or full-width punctuation."""
    return bool(ch and _CJK_CHAR_RE.match(ch))


def smart_join_text(left: str, right: str) -> str:
    """Join two adjacent text fragments without injecting spurious spaces in CJK."""
    if not left:
        return right
    if not right:
        return left
    if left[-1].isspace() or right[0].isspace():
        return left + right
    if left.endswith("-") and len(left) >= 2 and left[-2].isalpha() and right[0].isalpha():
        return left[:-1] + right
    if is_cjk_char(left[-1]) or is_cjk_char(right[0]):
        return left + right
    if right[0] in ",.;:!?)]}%\"'":
        return left + right
    if left[-1] in "([{":
        return left + right
    return f"{left} {right}"


def escape_md_table_cell(text: str) -> str:
    """Escape pipe characters and normalize line breaks inside a Markdown table cell."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    lines = [line for line in lines if line]
    joined = "<br>".join(lines)
    return joined.replace("|", r"\|")


def format_markdown_table(rows: list[list[str]]) -> str:
    """Render a 2D list of strings as a clean GitHub-Flavored Markdown table."""
    if not rows:
        return ""
    col_count = max(len(r) for r in rows)
    if col_count == 0:
        return ""

    normalized: list[list[str]] = []
    for row in rows:
        padded = [escape_md_table_cell(str(cell)) for cell in row]
        while len(padded) < col_count:
            padded.append("")
        normalized.append(padded)

    header = normalized[0]
    separator = ["---"] * col_count
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(separator) + " |",
    ]
    for row in normalized[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


def clean_markdown(text: str) -> str:
    """Normalize line endings, trailing spaces, and excessive blank lines."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    lines = [line.rstrip() for line in text.split("\n")]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip() + ("\n" if cleaned.strip() else "")


def read_input_bytes(source: str | Path | bytes) -> tuple[bytes, str | None]:
    """Read raw bytes from a file path or pass through bytes directly."""
    if isinstance(source, (bytes, bytearray)):
        return bytes(source), None
    path = Path(source)
    return path.read_bytes(), str(path)
