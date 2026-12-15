<div align="center">

<img src="docs/assets/banner.jpg" alt="agent_tools — Zero-Dependency Document-to-Markdown Engine" width="100%" />

# `agent_tools`

**Zero-Dependency, Pure-Python Document-to-Markdown Engine (`PDF` / `DOCX` / `DOC` / `XLSX` / `XLS` / `PPTX` / `HTML` / `EML` / `EPUB` / `CSV`) Built for Commercial AI Agents & Enterprise RAG**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Dependencies: Zero](https://img.shields.io/badge/Dependencies-0%20External-10B981?style=for-the-badge)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT%20(Commercial%20Safe)-6366F1?style=for-the-badge)](LICENSE)
[![Formats: PDF DOCX DOC](https://img.shields.io/badge/Formats-10%20Formats%20(PDF%20%7C%20Office%20%7C%20HTML%20%7C%20EML%20%7C%20EPUB%20%7C%20CSV)-F59E0B?style=for-the-badge)](#feature-matrix)

**English** · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Français](README.fr.md) · [Русский](README.ru.md) · [العربية](README.ar.md)

</div>

---

## Why `agent_tools`?

Most open-source document parsers force an uncomfortable trade-off for production AI teams: either they pull in heavy native binaries and **copyleft licenses (GPL/AGPL)** that block closed-source commercial deployment, or they drop tables, garble CJK text, and ignore embedded images altogether.

`agent_tools` is engineered **from scratch using only the Python 3.10+ standard library**:

- **100% Commercial & Closed-Source Friendly** — MIT licensed, zero third-party packages, zero system binaries (`LibreOffice`, `Poppler`, `MuPDF`, `antiword` not required).
- **Full-Fidelity Extraction (Text + Tables + Images)** — Reconstructs headings, lists, GFM tables (including merged cells), and losslessly extracts embedded PNG/JPEG images in reading order.
- **Built for AI Agents & Multimodal RAG** — Ships with OpenAI / DeepAgents / LangChain-compatible Function Calling schemas, structured `ConvertResult` metadata, scanned-page OCR warnings, and a pluggable `image_captioner` hook for VLM pipelines.

---

## Architecture Overview

<div align="center">
<img src="docs/assets/architecture.jpg" alt="Pure-Python Zero-Dependency Parsing Architecture" width="92%" />
</div>

Every parser operates directly on the underlying file specification using Python's built-in `zlib`, `struct`, `zipfile`, and `xml.etree.ElementTree` modules:

```text
agent_tools/
├── pdf2md/   # PDF Lexer, XRef/XRef-Stream & ObjStm, Flate/PNG-Predictor/LZW, ToUnicode CMap, Layout & PNG/JPEG Extractor
├── docx2md/  # OOXML ZIP + XML Engine (styles, outlineLvl, numbering, merged tables, footnotes, DrawingML & VML images)
├── doc2md/   # OLE2 Compound File (MS-CFB FAT/DIFAT/MiniFAT) + MS-DOC Piece Table (PlcPcd) + Binary/RTF Image Carver
├── xlsx2md/  # OOXML Multi-Sheet Excel Engine (sharedStrings, ISO dates, percentages, merged cells & images)
├── xls2md/   # Legacy Excel 97-2003 BIFF8/OLE2 Engine (SST CONTINUE, RK/MULRK, formulas, dates, FILEPASS guard & images)
├── pptx2md/  # OOXML PowerPoint Engine (slides, bullet levels, tables, native chart-to-table, speaker notes & images)
├── html2md/  # Semantic HTML/XHTML Parser (strips scripts/styles, GFM tables, code blocks, data-URI images)
├── eml2md/   # RFC 5322 / MIME Email Engine (headers, HTML/plain body, cid: inline images, attachment inlining)
├── epub2md/  # EPUB2/EPUB3 E-Book Engine (OPF spine order, Dublin Core metadata, chapters & embedded images)
├── csv2md/   # Delimited Data Engine (auto UTF-8/GB18030 encoding & delimiter sniffing to GFM tables)
├── images.py # Pure-Python PNG Encoder, Binary PNG/JPEG Carver, SHA-256 Deduplicator & VLM Captioner Collector
└── agent_interface.py  # Ready-to-register Agent Tool Schemas & Unified Dispatcher
```

---

## Feature Matrix

| Capability | `pdf2md` (PDF 1.4–1.7) | `docx2md` (OOXML `.docx`) | `doc2md` (Legacy `.doc`) |
| :--- | :--- | :--- | :--- |
| **Zero Dependencies** | Pure Python stdlib | Pure Python stdlib | Pure Python stdlib |
| **Text & Structure** | Headings by font scale, CJK-aware line joining, lists, multi-page header/footer deduplication | Styles + `outlineLvl` headings, bold/italic/strike/inline code, nested lists, hyperlinks, quotes, code blocks, footnotes | UTF-16LE CJK & CP1252 text, `HYPERLINK` fields, lists; auto-sniffs RTF, HTML & misnamed DOCX |
| **Tables** | Coordinate-based multi-column alignment to GFM tables | Full GFM tables with `gridSpan` (colspan) & `vMerge` (rowspan) | Binary `\x07` cell & row marker table reconstruction |
| **Image Extraction** | Native JPEG/JP2 + pure-Python PNG encoding for Flate/RGB/Gray/CMYK/Indexed + `/SMask` alpha, interleaved by page Y-coordinate | Modern DrawingML (`<w:drawing>`) & legacy VML (`<w:pict>`) images | Binary carving of PNG/JPEG from OLE2 `Data`/`WordDocument` streams & RTF `\pict`, anchored at `\x01`/`\x08` |
| **VLM Captioning Hook** | `image_captioner(bytes, mime) -> str` | `image_captioner(bytes, mime) -> str` | `image_captioner(bytes, mime) -> str` |
| **Agent Safeguards** | Auto-detects scanned image-only pages in `warnings` for OCR/VLM routing | Graceful fallback for missing relationships/media | Detects password-encrypted `.doc` & mismatched containers |

| Capability | `xlsx2md` (Excel `.xlsx`) | `pptx2md` (PowerPoint `.pptx`) |
| :--- | :--- | :--- |
| **Structure & Text** | Multi-sheet headings, merged title banners, ISO dates, percentages & cached formula values | True slide ordering, titles, nested bullet hierarchy, bold/italic, hyperlinks & **Speaker Notes** |
| **Tables & Charts** | Full GFM tables with merged-cell alignment | Native tables (`hMerge`/`vMerge`) + **native chart XML (`<c:chart>`) converted directly into Markdown data tables** |
| **Images & VLM** | Extracts worksheet drawing images + `image_captioner` hook | Extracts slide images in reading order + `image_captioner` hook |

| Capability | `xls2md` (Legacy `.xls`) | `html2md` (`.html`/`.htm`) | `eml2md` (Email `.eml`) | `epub2md` (`.epub`) | `csv2md` (`.csv`/`.tsv`) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Core Parsing** | BIFF8 OLE2 `Workbook`, SST `CONTINUE`, RK/MULRK, dates, `%`, cached formulas, `FILEPASS` encryption guard | Stdlib `html.parser`, strips `<script>`/`<style>`, headings, lists, blockquotes, code blocks, GFM tables | RFC 5322/MIME headers (`From`/`To`/`Cc`/`Date`/`Subject`), HTML/plain body, small text attachment inlining | `container.xml` + OPF `<spine>` reading order + Dublin Core metadata | Auto encoding (`UTF-8`/`GB18030`/`Latin-1`) + delimiter sniffing to GFM table |
| **Images & VLM** | Binary PNG/JPEG carving + `image_captioner` | Base64 `data:image/...` extraction + `image_captioner` | `cid:` inline & attached images + `image_captioner` | Relative ZIP image extraction + `image_captioner` | N/A |

---

## Multimodal AI Agent Integration

<div align="center">
<img src="docs/assets/multimodal_agent.jpg" alt="Multimodal AI Agent Document Understanding" width="92%" />
</div>

### Installation

Requires **Python 3.10+**. Zero external packages will be installed:

```bash
git clone https://github.com/jerry5564/agent_tools.git
cd agent_tools
pip install -e .
```

### Python API (with Image Extraction & VLM Auto-Captioning)

```python
from agent_tools import (
    pdf_to_markdown,
    docx_to_markdown,
    doc_to_markdown,
    convert_to_markdown,
    ConvertOptions,
)

# Optional: plug in your enterprise VLM (Qwen-VL, Gemini, GPT-4o, etc.)
def enterprise_vlm_captioner(img_bytes: bytes, mime_type: str) -> str:
    # Call your multimodal model API and return a concise description
    return "Architecture diagram illustrating Agent tool routing and RAG pipeline"

options = ConvertOptions(
    extract_images=True,
    image_output_dir="./extracted_images",
    image_captioner=enterprise_vlm_captioner,
    include_page_breaks=False,
    strip_headers_footers=True,
)

res_pdf = pdf_to_markdown("quarterly_report.pdf", options=options)
res_docx = docx_to_markdown("architecture_spec.docx", options=options)
res_doc = doc_to_markdown("legacy_sop.doc", options=options)

# Or auto-detect format from extension or raw bytes
res = convert_to_markdown("contract.pdf", options=options)
print(res.markdown)
print("Extracted images:", res.extracted_images)
print("Warnings:", res.warnings)
```

### AI Agent Function Calling (OpenAI / DeepAgents / LangChain)

```python
from agent_tools import get_tool_schemas, dispatch_tool_call

# 1. Register tool definitions with your LLM / Agent runtime
tools = get_tool_schemas()

# 2. Dispatch model tool calls cleanly
output = dispatch_tool_call(
    tool_name="pdf_to_markdown",
    arguments={
        "file_path": "/data/uploads/report.pdf",
        "extract_images": True,
        "image_output_dir": "/data/tmp/images",
    },
    image_captioner=enterprise_vlm_captioner,  # optional
)
# Returns JSON-serializable dict:
# {markdown, source_format, source_path, page_count, metadata, warnings, extracted_images}
```

### Command-Line Interface (CLI)

```bash
# Convert any PDF, DOCX, or DOC and extract embedded images
agent-tools convert input.pdf -o output.md --extract-images ./imgs

# Emit full structured JSON (metadata + warnings + extracted_images) for pipelines
agent-tools convert legacy.doc --extract-images ./imgs --json
```

---

## Known Boundaries

- **Scanned / Image-Only PDFs**: Pure parsers do not bundle OCR weights. When a page contains images but zero selectable text, `agent_tools` extracts the page image and records the exact page numbers in `ConvertResult.warnings` so your Agent can route those pages to an OCR/VLM service.
- **Encrypted Documents**: Password-protected PDFs and encrypted `.doc` files are detected and surfaced clearly rather than silently producing garbled text.
- **Exotic Compression**: Legacy fax-only PDF image codecs (`CCITTFaxDecode` / `JBIG2Decode`) are skipped safely without crashing text extraction.

---

## License

Released under the [MIT License](LICENSE) — free for commercial, enterprise, and closed-source use.

---

## Developer File Icon Kit (`icons/`)

Ready-to-use, **MIT-licensed 48×48 SVG vector file icons** for all 10 supported formats plus Markdown & fallback (`icons/` + `icons/manifest.json`), also accessible in Python:

<p>
  <img src="icons/pdf.svg" width="38" alt="PDF"/>
  <img src="icons/docx.svg" width="38" alt="DOCX"/>
  <img src="icons/doc.svg" width="38" alt="DOC"/>
  <img src="icons/rtf.svg" width="38" alt="RTF"/>
  <img src="icons/xlsx.svg" width="38" alt="XLSX"/>
  <img src="icons/xls.svg" width="38" alt="XLS"/>
  <img src="icons/pptx.svg" width="38" alt="PPTX"/>
  <img src="icons/html.svg" width="38" alt="HTML"/>
  <img src="icons/eml.svg" width="38" alt="EML"/>
  <img src="icons/epub.svg" width="38" alt="EPUB"/>
  <img src="icons/csv.svg" width="38" alt="CSV"/>
  <img src="icons/tsv.svg" width="38" alt="TSV"/>
  <img src="icons/markdown.svg" width="38" alt="MD"/>
  <img src="icons/unknown.svg" width="38" alt="FILE"/>
</p>

See [`icons/README.md`](icons/README.md) for React/Vue/HTML snippets, color tokens, and Python helpers (`get_icon_svg`, `get_icon_data_uri`, `get_icon_metadata`).
