"""Developer-ready vector SVG file icon helpers for agent_tools.

Provides zero-dependency access to the bundled MIT-licensed SVG file icons
matching every document format supported by ``agent_tools`` (plus Markdown and
a generic fallback icon), making it easy for backend/frontend teams to display
consistent file badges in upload queues, knowledge bases, and chat UIs.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

_ICONS_DIR = Path(__file__).resolve().parent / "assets" / "icons"
_MANIFEST_CACHE: dict[str, Any] | None = None


def _load_manifest() -> dict[str, Any]:
    global _MANIFEST_CACHE
    if _MANIFEST_CACHE is None:
        manifest_path = _ICONS_DIR / "manifest.json"
        _MANIFEST_CACHE = json.loads(manifest_path.read_text(encoding="utf-8"))
    return _MANIFEST_CACHE


def _normalize_icon_id(fmt_or_filename: str | Path) -> str:
    raw = str(fmt_or_filename).strip().lower()
    if not raw:
        return "unknown"
    # Extract extension if a path or filename was passed
    if "." in raw:
        ext = Path(raw).suffix.lower()
    else:
        ext = f".{raw.lstrip('.')}"

    manifest = _load_manifest()
    ext_map: dict[str, str] = manifest.get("extension_map", {})
    if ext in ext_map:
        return Path(ext_map[ext]).stem

    # Direct icon id lookup (e.g. "markdown", "unknown", "pdf")
    clean_id = raw.lstrip(".")
    for item in manifest.get("icons", []):
        if item["id"] == clean_id:
            return clean_id
    return "unknown"


def get_icon_path(fmt_or_filename: str | Path) -> Path:
    """Return the local filesystem Path to the SVG icon for a format or filename.

    Examples:
        >>> get_icon_path("report.pdf").name
        'pdf.svg'
        >>> get_icon_path("docx").name
        'docx.svg'
    """
    icon_id = _normalize_icon_id(fmt_or_filename)
    return _ICONS_DIR / f"{icon_id}.svg"


def get_icon_svg(fmt_or_filename: str | Path) -> str:
    """Return the raw SVG markup string for a format or filename."""
    return get_icon_path(fmt_or_filename).read_text(encoding="utf-8")


def get_icon_data_uri(fmt_or_filename: str | Path) -> str:
    """Return a ready-to-embed ``data:image/svg+xml;base64,...`` URI for ``<img src=...>``."""
    svg_bytes = get_icon_path(fmt_or_filename).read_bytes()
    b64 = base64.b64encode(svg_bytes).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def get_icon_metadata(fmt_or_filename: str | Path) -> dict[str, Any]:
    """Return icon metadata (id, file, label, name, extensions, mime_types, color, background)."""
    icon_id = _normalize_icon_id(fmt_or_filename)
    manifest = _load_manifest()
    for item in manifest.get("icons", []):
        if item["id"] == icon_id:
            return dict(item)
    return dict(manifest["icons"][-1])


def list_supported_icons() -> list[dict[str, Any]]:
    """Return metadata entries for all bundled SVG file icons."""
    return [dict(item) for item in _load_manifest().get("icons", [])]
