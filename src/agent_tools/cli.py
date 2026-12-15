"""Command-line interface for agent_tools."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import convert_to_markdown
from .common import ConvertOptions

_SUPPORTED_FORMATS = ["pdf", "docx", "doc", "rtf", "xlsx", "xls", "pptx", "html", "eml", "epub", "csv", "tsv"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="agent-tools",
        description=(
            "Zero-dependency pure-Python document-to-Markdown converter "
            "(PDF, DOCX, DOC, XLSX, XLS, PPTX, HTML, EML, EPUB, CSV/TSV)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    conv = sub.add_parser("convert", help="Convert a document file to Markdown.")
    conv.add_argument("input", help="Path to input file (.pdf, .docx, .doc, .xlsx, .xls, .pptx, .html, .eml, .epub, .csv, .tsv)")
    conv.add_argument("-o", "--output", help="Optional output .md file path (defaults to stdout)")
    conv.add_argument("--format", choices=_SUPPORTED_FORMATS, help="Force input format")
    conv.add_argument("--json", action="store_true", help="Output full ConvertResult as JSON")
    conv.add_argument("--page-breaks", action="store_true", help="Insert '---' page/slide/chapter breaks")
    conv.add_argument("--max-pages", type=int, default=None, help="Limit max pages/sheets/slides/chapters to parse")
    conv.add_argument("--extract-images", metavar="DIR", help="Extract embedded images into DIR")

    args = parser.parse_args(argv)
    if args.command == "convert":
        opts = ConvertOptions(
            extract_images=bool(args.extract_images),
            image_output_dir=args.extract_images,
            include_page_breaks=args.page_breaks,
            max_pages=args.max_pages,
        )
        result = convert_to_markdown(args.input, file_format=args.format, options=opts)
        output_text = (
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
            if args.json
            else result.markdown
        )
        if args.output:
            Path(args.output).write_text(output_text, encoding="utf-8")
        else:
            sys.stdout.write(output_text)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
