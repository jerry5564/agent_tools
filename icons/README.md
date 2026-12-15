# `agent_tools` File Icon Kit (`icons/`)

Unified, crisp, **MIT-licensed SVG vector file icons** (`48×48` viewBox) designed for AI Agent upload queues, enterprise RAG knowledge bases, and document preview UIs.

Every icon is hand-crafted as clean, lightweight SVG (~1 KB each) with consistent folded-corner geometry, distinct micro-glyphs, and high-contrast format badges — zero copyright restrictions, infinite Retina/4K sharpness.

## Icon Gallery

| Icon | Format | Extensions | File | Primary Color | Background |
| :---: | :--- | :--- | :--- | :--- | :--- |
| <img src="pdf.svg" width="36" height="36" alt="PDF"/> | **PDF Document** | `.pdf` | `pdf.svg` | `#DC2626` | `#FEF2F2` |
| <img src="docx.svg" width="36" height="36" alt="DOCX"/> | **Word (OOXML)** | `.docx` | `docx.svg` | `#2563EB` | `#EFF6FF` |
| <img src="doc.svg" width="36" height="36" alt="DOC"/> | **Legacy Word** | `.doc` | `doc.svg` | `#1D4ED8` | `#DBEAFE` |
| <img src="rtf.svg" width="36" height="36" alt="RTF"/> | **Rich Text** | `.rtf` | `rtf.svg` | `#4F46E5` | `#EEF2FF` |
| <img src="xlsx.svg" width="36" height="36" alt="XLSX"/> | **Excel (OOXML)** | `.xlsx` | `xlsx.svg` | `#16A34A` | `#F0FDF4` |
| <img src="xls.svg" width="36" height="36" alt="XLS"/> | **Legacy Excel** | `.xls` | `xls.svg` | `#15803D` | `#DCFCE7` |
| <img src="pptx.svg" width="36" height="36" alt="PPTX"/> | **PowerPoint** | `.pptx` | `pptx.svg` | `#EA580C` | `#FFF7ED` |
| <img src="html.svg" width="36" height="36" alt="HTML"/> | **HTML / XHTML** | `.html`, `.htm`, `.xhtml` | `html.svg` | `#D97706` | `#FFFBEB` |
| <img src="eml.svg" width="36" height="36" alt="EML"/> | **Email (RFC 5322)** | `.eml` | `eml.svg` | `#0284C7` | `#F0F9FF` |
| <img src="epub.svg" width="36" height="36" alt="EPUB"/> | **EPUB E-Book** | `.epub` | `epub.svg` | `#7C3AED` | `#F5F3FF` |
| <img src="csv.svg" width="36" height="36" alt="CSV"/> | **CSV Data** | `.csv` | `csv.svg` | `#0D9488` | `#F0FDFA` |
| <img src="tsv.svg" width="36" height="36" alt="TSV"/> | **TSV Data** | `.tsv` | `tsv.svg` | `#0891B2` | `#ECFEFF` |
| <img src="txt.svg" width="36" height="36" alt="TXT"/> | **Plain Text** | `.txt`, `.text`, `.log` | `txt.svg` | `#52525B` | `#F4F4F5` |
| <img src="markdown.svg" width="36" height="36" alt="MD"/> | **Markdown Output** | `.md`, `.markdown`, `.mdx`, `.mdown`, `.mkd` | `markdown.svg` *(alias: `md.svg`)* | `#334155` | `#F1F5F9` |
| <img src="unknown.svg" width="36" height="36" alt="FILE"/> | **Generic Fallback** | *(any other)* | `unknown.svg` | `#64748B` | `#F8FAFC` |

## Quick Usage

### 1. Frontend (React / Vue / Next.js / Plain HTML)

Copy the `icons/` directory directly into your frontend `public/icons/` folder, and use `manifest.json` to map extensions automatically:

```tsx
import manifest from "./icons/manifest.json";

export function FileIcon({ filename, size = 32 }: { filename: string; size?: number }) {
  const ext = filename.slice(filename.lastIndexOf(".")).toLowerCase();
  const iconFile = (manifest.extension_map as Record<string, string>)[ext] ?? "unknown.svg";
  return <img src={`/icons/${iconFile}`} width={size} height={size} alt={ext} />;
}
```

### 2. Backend Python API (`agent_tools.icons`)

```python
from agent_tools import get_icon_svg, get_icon_data_uri, get_icon_metadata

# Inline SVG string
svg = get_icon_svg("Q4_financial_report.pdf")

# Base64 data URI ready for JSON API responses (<img src="...">)
uri = get_icon_data_uri("contract.docx")

# Brand color & MIME metadata
meta = get_icon_metadata("slides.pptx")
# {'id': 'pptx', 'file': 'pptx.svg', 'label': 'PPTX', 'color': '#EA580C', ...}
```
