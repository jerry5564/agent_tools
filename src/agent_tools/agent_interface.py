"""Agent-ready tool schemas (OpenAI / DeepAgents / LangChain) and unified dispatcher."""

from __future__ import annotations

import json
from typing import Any

from .common import ConvertOptions, ImageCaptioner
from .csv2md import csv_to_markdown
from .doc2md import doc_to_markdown
from .docx2md import docx_to_markdown
from .eml2md import eml_to_markdown
from .epub2md import epub_to_markdown
from .file2img import RenderOptions, file_to_images
from .html2md import html_to_markdown
from .pdf2md import pdf_to_markdown
from .pptx2md import pptx_to_markdown
from .xls2md import xls_to_markdown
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
            "description": "Whether to extract embedded images as Vision-ready base64 data URIs in images (and optionally save to image_output_dir).",
            "default": True,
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
                    "Convert a PDF file to structured Markdown (text, tables, and Vision-ready images) "
                    "using a pure-Python zero-dependency parser. Returns markdown, page_count, metadata, "
                    "extracted_images, and images (base64 data URIs for image-only/scanned pages or extracted visuals)."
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
                    "lists, tables (including merged cells), OMML math equations as LaTeX, review comments, "
                    "hyperlinks, footnotes, inline styles, and embedded images."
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
                "name": "xls_to_markdown",
                "description": (
                    "Convert a legacy Excel 97-2003 (.xls) binary BIFF8/OLE2 workbook to multi-sheet Markdown tables "
                    "with shared strings, dates, percentages, cached formula values, merged cells, and embedded images."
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
        {
            "type": "function",
            "function": {
                "name": "html_to_markdown",
                "description": (
                    "Convert an HTML/XHTML web page or document to clean semantic Markdown, stripping scripts/styles, "
                    "preserving tables, lists, code blocks, links, and extracting inline data-URI images."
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
                "name": "eml_to_markdown",
                "description": (
                    "Convert an RFC 5322 / MIME email (.eml) file to structured Markdown including headers "
                    "(From, To, Cc, Date, Subject), HTML/plain body, inline cid: images, and attachment listings."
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
                "name": "epub_to_markdown",
                "description": (
                    "Convert an EPUB2/EPUB3 e-book (.epub) to structured Markdown following the OPF spine reading order, "
                    "including Dublin Core metadata, formatted chapters, and embedded image extraction."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        **common_props,
                        "include_page_breaks": {
                            "type": "boolean",
                            "description": "Insert '---' separators between chapters.",
                            "default": False,
                        },
                        "max_pages": {
                            "type": "integer",
                            "description": "Optional limit on maximum number of chapters to parse.",
                        },
                    },
                    "required": ["file_path"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "csv_to_markdown",
                "description": (
                    "Convert a CSV or TSV file to a GitHub-Flavored Markdown table with automatic encoding "
                    "(UTF-8, GB18030, Latin-1) and delimiter detection."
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
                "name": "file_to_images",
                "description": (
                    "Render a PDF, DOCX, or DOC file into page images (PNG/JPEG with Vision-ready base64 data URIs) "
                    "so a Vision LLM can read complex layouts, tables, or scanned pages directly."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "file_path": {
                            "type": "string",
                            "description": "Absolute or relative path to the input .pdf, .docx, or .doc file.",
                        },
                        "dpi": {
                            "type": "integer",
                            "description": "Rendering resolution in DPI (default: 150).",
                            "default": 150,
                        },
                        "image_format": {
                            "type": "string",
                            "enum": ["png", "jpeg"],
                            "description": "Output image format (default: png).",
                            "default": "png",
                        },
                        "max_pages": {
                            "type": "integer",
                            "description": "Optional limit on maximum number of pages to render.",
                        },
                        "output_dir": {
                            "type": "string",
                            "description": "Optional directory to save rendered page images to disk.",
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

    if tool_name == "file_to_images":
        r_opts = RenderOptions(
            dpi=int(args.get("dpi", 150)),
            image_format=str(args.get("image_format", "png")),
            max_pages=args.get("max_pages"),
            output_dir=args.get("output_dir"),
        )
        return file_to_images(file_path, options=r_opts).to_dict()

    options = ConvertOptions(
        extract_images=bool(args.get("extract_images", True)),
        image_output_dir=args.get("image_output_dir"),
        image_captioner=image_captioner,
        include_page_breaks=bool(args.get("include_page_breaks", False)),
        strip_headers_footers=bool(args.get("strip_headers_footers", True)),
        max_pages=args.get("max_pages"),
        preserve_tables=bool(args.get("preserve_tables", True)),
    )

    dispatch_map = {
        "pdf_to_markdown": pdf_to_markdown,
        "docx_to_markdown": docx_to_markdown,
        "doc_to_markdown": doc_to_markdown,
        "xlsx_to_markdown": xlsx_to_markdown,
        "xls_to_markdown": xls_to_markdown,
        "pptx_to_markdown": pptx_to_markdown,
        "html_to_markdown": html_to_markdown,
        "eml_to_markdown": eml_to_markdown,
        "epub_to_markdown": epub_to_markdown,
        "csv_to_markdown": csv_to_markdown,
    }
    fn = dispatch_map.get(tool_name)
    if fn is None:
        raise ValueError(f"Unknown tool name: {tool_name!r}")
    return fn(file_path, options=options).to_dict()
