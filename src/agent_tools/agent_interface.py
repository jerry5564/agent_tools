"""Agent-ready tool schemas (OpenAI / DeepAgents / LangChain) and unified dispatcher."""

from __future__ import annotations

import json
from typing import Any

from .common import ConvertOptions, ImageCaptioner
from .doc2md import doc_to_markdown
from .docx2md import docx_to_markdown
from .pdf2md import pdf_to_markdown
from .pptx2md import pptx_to_markdown
from .xlsx2md import xlsx_to_markdown


def get_tool_schemas() -> list[dict[str, Any]]:
    """Return OpenAI-compatible function calling tool definitions for AI Agents."""
    common_props: dict[str, Any] = {
        "file_path": {
            "type": "string",
            "description": "Absolute or relative path to the input document file.",
        },
        "preserve_tables": {
            "type": "boolean",
            "description": "Whether to reconstruct tables as GitHub-Flavored Markdown tables.",
            "default": True,
        },
        "extract_images": {
            "type": "boolean",
            "description": "Whether to extract embedded images (PNG/JPEG) to image_output_dir.",
            "default": False,
        },
        "image_output_dir": {
            "type": "string",
            "description": "Directory to save extracted images when extract_images is true.",
        },
    }

    return [
        {
            "type": "function",
            "function": {
                "name": "pdf_to_markdown",
                "description": (
                    "Convert a PDF file to structured Markdown (text, tables, and embedded images) "
                    "using a pure-Python zero-dependency parser. Returns markdown, page_count, metadata, "
                    "extracted_images, and warnings (e.g. if scanned pages need OCR/VLM)."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        **common_props,
                        "include_page_breaks": {
                            "type": "boolean",
                            "description": "Insert '---' page separators between PDF pages.",
                            "default": False,
                        },
                        "strip_headers_footers": {
                            "type": "boolean",
                            "description": "Automatically strip repeated running headers/footers on multi-page PDFs.",
                            "default": True,
                        },
                        "max_pages": {
                            "type": "integer",
                            "description": "Optional limit on maximum number of pages to parse.",
                        },
                    },
                    "required": ["file_path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "docx_to_markdown",
                "description": (
                    "Convert a Microsoft Word (.docx) file to structured Markdown preserving headings, "
                    "lists, tables (including merged cells), hyperlinks, footnotes, inline styles, and embedded images."
                ),
                "parameters": {
                    "type": "object",
                    "properties": common_props,
                    "required": ["file_path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "doc_to_markdown",
                "description": (
                    "Convert a legacy Microsoft Word (.doc) binary file (OLE2 MS-DOC, plus RTF/HTML/DOCX fallback) "
                    "to structured Markdown including tables and embedded PNG/JPEG images with zero external dependencies."
                ),
                "parameters": {
                    "type": "object",
                    "properties": common_props,
                    "required": ["file_path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "xlsx_to_markdown",
                "description": (
                    "Convert an Excel (.xlsx) workbook to multi-sheet Markdown tables with automatic date/percentage "
                    "formatting, merged-cell alignment, formula cached values, and embedded image extraction."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        **common_props,
                        "max_pages": {
                            "type": "integer",
                            "description": "Optional limit on maximum number of sheets to parse.",
                        },
                    },
                    "required": ["file_path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "pptx_to_markdown",
                "description": (
                    "Convert a PowerPoint (.pptx) presentation to slide-by-slide Markdown including titles, "
                    "bullet hierarchy, tables, native chart data tables, speaker notes, and embedded images."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        **common_props,
                        "include_page_breaks": {
                            "type": "boolean",
                            "description": "Insert '---' separators between slides.",
                            "default": False,
                        },
                        "max_pages": {
                            "type": "integer",
                            "description": "Optional limit on maximum number of slides to parse.",
                        },
                    },
                    "required": ["file_path"],
                },
            },
        },
    ]


def dispatch_tool_call(
    tool_name: str,
    arguments: dict[str, Any] | str,
    *,
    image_captioner: ImageCaptioner | None = None,
) -> dict[str, Any]:
    """Execute a tool call by name and return a JSON-serializable result dictionary."""
    if isinstance(arguments, str):
        args = json.loads(arguments)
    else:
        args = dict(arguments)

    file_path = args.get("file_path")
    if not file_path:
        raise ValueError("Missing required argument: 'file_path'")

    options = ConvertOptions(
        extract_images=bool(args.get("extract_images", False)),
        image_output_dir=args.get("image_output_dir"),
        image_captioner=image_captioner,
        include_page_breaks=bool(args.get("include_page_breaks", False)),
        strip_headers_footers=bool(args.get("strip_headers_footers", True)),
        max_pages=args.get("max_pages"),
        preserve_tables=bool(args.get("preserve_tables", True)),
    )

    if tool_name == "pdf_to_markdown":
        return pdf_to_markdown(file_path, options=options).to_dict()
    if tool_name == "docx_to_markdown":
        return docx_to_markdown(file_path, options=options).to_dict()
    if tool_name == "doc_to_markdown":
        return doc_to_markdown(file_path, options=options).to_dict()
    if tool_name == "xlsx_to_markdown":
        return xlsx_to_markdown(file_path, options=options).to_dict()
    if tool_name == "pptx_to_markdown":
        return pptx_to_markdown(file_path, options=options).to_dict()
    raise ValueError(f"Unknown tool name: {tool_name!r}")
