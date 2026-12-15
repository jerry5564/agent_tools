"""Unit tests for agent_tools (zero external test dependencies; runs with unittest or pytest)."""

from __future__ import annotations

import io
import unittest
import zipfile
import zlib

from agent_tools import (
    ConvertOptions,
    convert_to_markdown,
    csv_to_markdown,
    doc_to_markdown,
    docx_to_markdown,
    eml_to_markdown,
    epub_to_markdown,
    get_icon_data_uri,
    get_icon_metadata,
    get_icon_path,
    get_icon_svg,
    get_tool_schemas,
    list_supported_icons,
    html_to_markdown,
    pdf_to_markdown,
    pptx_to_markdown,
    xls_to_markdown,
    xlsx_to_markdown,
)


def _build_minimal_docx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "[Content_Types].xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
              <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
              <Default Extension="xml" ContentType="application/xml"/>
              <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
            </Types>""",
        )
        zf.writestr(
            "word/_rels/document.xml.rels",
            """<?xml version="1.0" encoding="UTF-8"?>
            <Relationships xmlns="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://github.com/jerry5564/agent_tools" TargetMode="External"/>
            </Relationships>""",
        )
        zf.writestr(
            "word/styles.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
              <w:style w:type="paragraph" w:styleId="Heading1">
                <w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr>
              </w:style>
            </w:styles>""",
        )
        zf.writestr(
            "word/numbering.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
              <w:abstractNum w:abstractNumId="1">
                <w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl>
                <w:lvl w:ilvl="1"><w:numFmt w:val="decimal"/></w:lvl>
              </w:abstractNum>
              <w:num w:numId="1"><w:abstractNumId w:val="1"/></w:num>
            </w:numbering>""",
        )
        zf.writestr(
            "word/document.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
                        xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <w:body>
                <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Agent Tools 设计文档</w:t></w:r></w:p>
                <w:p>
                  <w:r><w:t>这是</w:t></w:r>
                  <w:r><w:rPr><w:b/></w:rPr><w:t>加粗</w:t></w:r>
                  <w:r><w:t>与</w:t></w:r>
                  <w:r><w:rPr><w:i/></w:rPr><w:t>斜体</w:t></w:r>
                  <w:r><w:t>以及</w:t></w:r>
                  <w:hyperlink r:id="rId1"><w:r><w:t>项目主页</w:t></w:r></w:hyperlink>
                </w:p>
                <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>第一项</w:t></w:r></w:p>
                <w:p><w:pPr><w:numPr><w:ilvl w:val="1"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>子项一</w:t></w:r></w:p>
                <w:tbl>
                  <w:tr>
                    <w:tc><w:p><w:r><w:t>模块</w:t></w:r></w:p></w:tc>
                    <w:tc><w:p><w:r><w:t>协议</w:t></w:r></w:p></w:tc>
                  </w:tr>
                  <w:tr>
                    <w:tc><w:p><w:r><w:t>pdf2md</w:t></w:r></w:p></w:tc>
                    <w:tc><w:p><w:r><w:t>MIT</w:t></w:r></w:p></w:tc>
                  </w:tr>
                </w:tbl>
              </w:body>
            </w:document>""",
        )
    return buf.getvalue()


def _build_pdf_with_stream(content: bytes) -> bytes:
    comp = zlib.compress(content)

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        (
            f"5 0 obj\n<< /Length {len(comp)} /Filter /FlateDecode >>\nstream\n".encode("ascii")
            + comp
            + b"\nendstream\nendobj\n"
        ),
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _build_minimal_pdf() -> bytes:
    content = (
        b"BT /F1 20 Tf 72 740 Td (Agent Tools Report) Tj ET\n"
        b"BT /F1 11 Tf 72 700 Td (Zero dependency pure Python PDF parser.) Tj ET\n"
        b"BT /F1 11 Tf 72 660 Td (Module) Tj 260 0 Td (License) Tj ET\n"
        b"BT /F1 11 Tf 72 642 Td (pdf2md) Tj 260 0 Td (MIT) Tj ET\n"
    )
    return _build_pdf_with_stream(content)


def _build_watermarked_legal_pdf() -> bytes:
    content = (
        b"BT /F1 18 Tf 72 740 Td (Non-Disclosure Agreement) Tj ET\n"
        b"BT /F1 11 Tf 72 700 Td (Section 1. Confidential Information shall remain protected for five years.) Tj ET\n"
        # Layer 1: Marked Content /Artifact /Watermark
        b"/Artifact << /Subtype /Watermark >> BDC\n"
        b"BT /F1 24 Tf 100 500 Td (ARTIFACT WATERMARK) Tj ET\n"
        b"EMC\n"
        # Layer 2: 45-degree diagonal watermark via CTM
        b"q 0.7071 0.7071 -0.7071 0.7071 150 300 cm\n"
        b"BT /F1 48 Tf 0 0 Td (CONFIDENTIAL DRAFT) Tj ET Q\n"
        # Layer 3: Horizontal 2D tiled grid watermark (2x2 = 4 placements)
        b"BT /F1 14 Tf 80 600 Td (INTERNAL LEGAL ONLY) Tj ET\n"
        b"BT /F1 14 Tf 340 600 Td (INTERNAL LEGAL ONLY) Tj ET\n"
        b"BT /F1 14 Tf 80 400 Td (INTERNAL LEGAL ONLY) Tj ET\n"
        b"BT /F1 14 Tf 340 400 Td (INTERNAL LEGAL ONLY) Tj ET\n"
    )
    return _build_pdf_with_stream(content)


def _build_minimal_xlsx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "xl/workbook.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
                      xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <sheets><sheet name="季度营收" sheetId="1" r:id="rId1"/></sheets>
            </workbook>""",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            """<?xml version="1.0" encoding="UTF-8"?>
            <Relationships xmlns="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
            </Relationships>""",
        )
        zf.writestr(
            "xl/sharedStrings.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="3" uniqueCount="3">
              <si><t>季度</t></si><si><t>增长率</t></si><si><t>Q1</t></si>
            </sst>""",
        )
        zf.writestr(
            "xl/styles.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
              <cellXfs count="2"><xf numFmtId="0"/><xf numFmtId="10"/></cellXfs>
            </styleSheet>""",
        )
        zf.writestr(
            "xl/worksheets/sheet1.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
              <sheetData>
                <row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row>
                <row r="2"><c r="A2" t="s"><v>2</v></c><c r="B2" s="1"><v>0.255</v></c></row>
              </sheetData>
            </worksheet>""",
        )
    return buf.getvalue()


def _build_minimal_pptx() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "ppt/presentation.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
                            xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>
            </p:presentation>""",
        )
        zf.writestr(
            "ppt/_rels/presentation.xml.rels",
            """<?xml version="1.0" encoding="UTF-8"?>
            <Relationships xmlns="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
              <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>
            </Relationships>""",
        )
        zf.writestr(
            "ppt/slides/slide1.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
                   xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
              <p:cSld><p:spTree>
                <p:sp>
                  <p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>
                  <p:txBody><a:p><a:r><a:t>架构汇报</a:t></a:r></a:p></p:txBody>
                </p:sp>
                <p:sp>
                  <p:nvSpPr><p:cNvPr id="3" name="Body"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>
                  <p:txBody><a:p><a:pPr lvl="0"><a:buChar char="•"/></a:pPr><a:r><a:t>零依赖纯 Python 解析</a:t></a:r></a:p></p:txBody>
                </p:sp>
              </p:spTree></p:cSld>
            </p:sld>""",
        )
    return buf.getvalue()


class TestAgentTools(unittest.TestCase):
    def test_docx_to_markdown(self) -> None:
        res = docx_to_markdown(_build_minimal_docx())
        self.assertEqual(res.source_format, "docx")
        self.assertIn("# Agent Tools 设计文档", res.markdown)
        self.assertIn("**加粗**", res.markdown)
        self.assertIn("| 模块 | 协议 |", res.markdown)

    def test_pdf_to_markdown(self) -> None:
        res = pdf_to_markdown(_build_minimal_pdf())
        self.assertEqual(res.source_format, "pdf")
        self.assertIn("# Agent Tools Report", res.markdown)
        self.assertIn("| Module | License |", res.markdown)

    def test_pdf_watermark_stripping(self) -> None:
        raw = _build_watermarked_legal_pdf()
        clean = pdf_to_markdown(raw)
        self.assertIn("Non-Disclosure Agreement", clean.markdown)
        self.assertIn("Confidential Information shall remain protected for five years.", clean.markdown)
        self.assertNotIn("ARTIFACT WATERMARK", clean.markdown)
        self.assertNotIn("CONFIDENTIAL DRAFT", clean.markdown)
        self.assertNotIn("INTERNAL LEGAL ONLY", clean.markdown)
        self.assertGreaterEqual(clean.metadata.get("watermarks_stripped", 0), 6)

        kept = pdf_to_markdown(raw, options=ConvertOptions(strip_watermarks=False))
        self.assertIn("CONFIDENTIAL DRAFT", kept.markdown)
        self.assertIn("INTERNAL LEGAL ONLY", kept.markdown)

    def test_doc_fallbacks_rtf_and_html(self) -> None:
        rtf_bytes = rb"{\rtf1\ansi {\fonttbl\f0 Arial;} Hello \u20013?\u25991?\par Second line.}"
        res_rtf = doc_to_markdown(rtf_bytes)
        self.assertIn("Hello 中文", res_rtf.markdown)

        html_bytes = "<html><body><h1>标题</h1><table><tr><th>键</th><th>值</th></tr><tr><td>A</td><td>1</td></tr></table></body></html>".encode("utf-8")
        res_html = doc_to_markdown(html_bytes)
        self.assertIn("# 标题", res_html.markdown)

    def test_xlsx_to_markdown(self) -> None:
        res = xlsx_to_markdown(_build_minimal_xlsx())
        self.assertEqual(res.source_format, "xlsx")
        self.assertEqual(res.page_count, 1)
        self.assertIn("## Sheet: 季度营收", res.markdown)
        self.assertIn("| Q1 | 25.5% |", res.markdown)

    def test_pptx_to_markdown(self) -> None:
        res = pptx_to_markdown(_build_minimal_pptx())
        self.assertEqual(res.source_format, "pptx")
        self.assertEqual(res.page_count, 1)
        self.assertIn("## Slide 1: 架构汇报", res.markdown)
        self.assertIn("- 零依赖纯 Python 解析", res.markdown)

    def test_auto_detect_and_agent_schemas(self) -> None:
        self.assertEqual(convert_to_markdown(_build_minimal_pdf()).source_format, "pdf")
        self.assertEqual(convert_to_markdown(_build_minimal_xlsx()).source_format, "xlsx")
        self.assertEqual(convert_to_markdown(_build_minimal_pptx()).source_format, "pptx")
        names = [s["function"]["name"] for s in get_tool_schemas()]
        self.assertEqual(
            names,
            [
                "pdf_to_markdown",
                "docx_to_markdown",
                "doc_to_markdown",
                "xlsx_to_markdown",
                "xls_to_markdown",
                "pptx_to_markdown",
                "html_to_markdown",
                "eml_to_markdown",
                "epub_to_markdown",
                "csv_to_markdown",
                "file_to_images",
            ],
        )

    def test_html_to_markdown(self) -> None:
        raw = (
            "<!doctype html><html><head><title>Doc</title><style>body{color:red}</style></head>"
            "<body><h1>Hello</h1><blockquote><p>Quoted line</p></blockquote>"
            "<table><tr><th>K</th><th>V</th></tr><tr><td>A</td><td>1</td></tr></table></body></html>"
        ).encode("utf-8")
        res = html_to_markdown(raw)
        self.assertEqual(res.source_format, "html")
        self.assertIn("# Hello", res.markdown)
        self.assertIn("> Quoted line", res.markdown)
        self.assertIn("| K | V |", res.markdown)
        self.assertNotIn("color:red", res.markdown)
        self.assertEqual(convert_to_markdown(raw).source_format, "html")

    def test_eml_to_markdown(self) -> None:
        raw = (
            b"From: Alice <alice@example.com>\r\n"
            b"To: Bob <bob@example.com>\r\n"
            b"Subject: Quarterly Sync\r\n"
            b"MIME-Version: 1.0\r\n"
            b"Content-Type: text/plain; charset=utf-8\r\n\r\n"
            b"Agenda item 1: ship v0.3.0.\r\n"
        )
        res = eml_to_markdown(raw)
        self.assertEqual(res.source_format, "eml")
        self.assertIn("# Quarterly Sync", res.markdown)
        self.assertIn("Alice <alice@example.com>", res.markdown)
        self.assertIn("Agenda item 1: ship v0.3.0.", res.markdown)
        self.assertEqual(convert_to_markdown(raw).source_format, "eml")

    def test_epub_to_markdown(self) -> None:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("mimetype", "application/epub+zip")
            zf.writestr(
                "META-INF/container.xml",
                '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
            )
            zf.writestr(
                "OEBPS/content.opf",
                '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" xmlns:dc="http://purl.org/dc/elements/1.1/">'
                '<metadata><dc:title>Mini Book</dc:title><dc:creator>Ada</dc:creator></metadata>'
                '<manifest><item id="c1" href="ch1.xhtml" media-type="application/xhtml+xml"/></manifest>'
                '<spine><itemref idref="c1"/></spine></package>',
            )
            zf.writestr("OEBPS/ch1.xhtml", "<html><body><h2>Chapter One</h2><p>Pure Python EPUB.</p></body></html>")
        raw = buf.getvalue()
        res = epub_to_markdown(raw)
        self.assertEqual(res.source_format, "epub")
        self.assertIn("# Mini Book", res.markdown)
        self.assertIn("## Chapter One", res.markdown)
        self.assertIn("Pure Python EPUB.", res.markdown)
        self.assertEqual(convert_to_markdown(raw).source_format, "epub")

    def test_csv_and_xls_fallback(self) -> None:
        csv_raw = "Name,Score\nAlice,98\nBob,95\n".encode("utf-8")
        res = csv_to_markdown(csv_raw)
        self.assertEqual(res.source_format, "csv")
        self.assertIn("| Name | Score |", res.markdown)
        self.assertIn("| Alice | 98 |", res.markdown)

        # xls_to_markdown gracefully handles renamed .xlsx files
        res_xls = xls_to_markdown(_build_minimal_xlsx())
        self.assertIn("## Sheet: 季度营收", res_xls.markdown)

    def test_file_icon_kit(self) -> None:
        icons = list_supported_icons()
        self.assertEqual(len(icons), 15)
        self.assertEqual(get_icon_path("quarterly_report.PDF").name, "pdf.svg")
        self.assertEqual(get_icon_path("docx").name, "docx.svg")
        self.assertEqual(get_icon_path("notes.txt").name, "txt.svg")
        self.assertEqual(get_icon_path("server.log").name, "txt.svg")
        self.assertEqual(get_icon_path("README.md").name, "markdown.svg")
        self.assertEqual(get_icon_path("guide.mdx").name, "markdown.svg")
        self.assertEqual(get_icon_path("archive.unknownext").name, "unknown.svg")
        svg = get_icon_svg("slides.pptx")
        self.assertIn("<svg", svg)
        self.assertIn("PPTX", svg)
        self.assertIn("TXT", get_icon_svg("readme.txt"))
        self.assertIn("MD", get_icon_svg("doc.md"))
        uri = get_icon_data_uri("sheet.xlsx")
        self.assertTrue(uri.startswith("data:image/svg+xml;base64,"))
        meta = get_icon_metadata("mail.eml")
        self.assertEqual(meta["color"], "#0284C7")
        self.assertEqual(get_icon_metadata("notes.txt")["color"], "#52525B")



    def test_trilingual_cmap_and_docx_hardening(self) -> None:
        from agent_tools.pdf2md.cmap import ToUnicodeCMap

        # Overlapping bfrange: single-code <109d><109d><96fb> must override broader <0fff><10ff><7f72>
        cmap_stream = (
            b"1 begincodespacerange\n<0000><ffff>\nendcodespacerange\n"
            b"2 beginbfrange\n<0fff><10ff><7f72>\n<109d><109d><96fb>\nendbfrange\n"
        )
        cmap = ToUnicodeCMap.parse(cmap_stream)
        self.assertEqual(cmap.decode_bytes(b"\x10\x9d"), "電")

        # Traditional Chinese DOCX: 標題 1 style, adjacent bold merge, <w:ruby>, <w:moveFrom> skip
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "word/styles.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
                <w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                  <w:style w:type="paragraph" w:styleId="TC1"><w:name w:val="標題 1"/></w:style>
                </w:styles>""",
            )
            zf.writestr(
                "word/document.xml",
                """<?xml version="1.0" encoding="UTF-8"?>
                <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
                  <w:body>
                    <w:p><w:pPr><w:pStyle w:val="TC1"/></w:pPr><w:r><w:t>繁體合約書</w:t></w:r></w:p>
                    <w:p>
                      <w:r><w:rPr><w:b/></w:rPr><w:t>佛光</w:t></w:r>
                      <w:r><w:rPr><w:b/></w:rPr><w:t>大學</w:t></w:r>
                      <w:ruby><w:rt><w:r><w:t>fǎ</w:t></w:r></w:rt><w:rubyBase><w:r><w:t>法</w:t></w:r></w:rubyBase></w:ruby>
                    </w:p>
                    <w:moveFrom><w:p><w:r><w:t>OLD_MOVED_CLAUSE</w:t></w:r></w:p></w:moveFrom>
                  </w:body>
                </w:document>""",
            )
        res = docx_to_markdown(buf.getvalue())
        self.assertIn("# 繁體合約書", res.markdown)
        self.assertIn("**佛光大學**法", res.markdown)
        self.assertNotIn("****", res.markdown)
        self.assertNotIn("OLD_MOVED_CLAUSE", res.markdown)



    def test_pdf_faux_bold_dedup(self) -> None:
        # Simulated CJK/EN faux-bold double-strike at dx=0.3pt
        content = (
            b"BT /F1 16 Tf 72 740 Td (Annual Report) Tj ET\n"
            b"BT /F1 16 Tf 72.3 740 Td (Annual Report) Tj ET\n"
            b"BT /F1 11 Tf 72 700 Td (Normal body paragraph text.) Tj ET\n"
        )
        res = pdf_to_markdown(_build_pdf_with_stream(content))
        self.assertIn("Annual Report", res.markdown)
        self.assertEqual(res.markdown.count("Annual Report"), 1)



    def test_pdf_vector_grid_table(self) -> None:
        # 2x3 bordered vector grid table with multi-line wrapped cell in row 2
        content = (
            b"50 700 m 450 700 l 50 660 m 450 660 l 50 600 m 450 600 l "
            b"50 600 m 50 700 l 180 600 m 180 700 l 320 600 m 320 700 l 450 600 m 450 700 l S\n"
            b"BT /F1 10 Tf 56 675 Td (Dim) Tj ET\n"
            b"BT /F1 10 Tf 186 675 Td (Plan A) Tj ET\n"
            b"BT /F1 10 Tf 326 675 Td (Plan B) Tj ET\n"
            b"BT /F1 10 Tf 56 635 Td (License) Tj ET\n"
            b"BT /F1 10 Tf 186 640 Td (MIT zero) Tj ET\n"
            b"BT /F1 10 Tf 186 622 Td (dependency) Tj ET\n"
            b"BT /F1 10 Tf 326 635 Td (GPL viral) Tj ET\n"
        )
        res = pdf_to_markdown(_build_pdf_with_stream(content))
        self.assertIn("| Dim | Plan A | Plan B |", res.markdown)
        self.assertIn("| License | MIT zero dependency | GPL viral |", res.markdown)



    def test_pdf_horizontal_rule_table(self) -> None:
        # 3-column horizontal-rules-only table (ZERO vertical lines) with wrapped multi-line cells
        content = (
            b"50 700 m 450 700 l 50 672 m 450 672 l 50 618 m 450 618 l 50 568 m 450 568 l S\n"
            b"BT /F1 10 Tf 56 682 Td (File) Tj ET\n"
            b"BT /F1 10 Tf 180 682 Td (Status) Tj ET\n"
            b"BT /F1 10 Tf 310 682 Td (Conclusion) Tj ET\n"
            b"BT /F1 10 Tf 56 650 Td (test.pdf) Tj ET\n"
            b"BT /F1 10 Tf 180 652 Td (Success) Tj ET\n"
            b"BT /F1 10 Tf 180 634 Td (no warning) Tj ET\n"
            b"BT /F1 10 Tf 310 652 Td (Table parsed) Tj ET\n"
            b"BT /F1 10 Tf 310 634 Td (cleanly in 3 cols) Tj ET\n"
            b"BT /F1 10 Tf 56 595 Td (cesh.pdf) Tj ET\n"
            b"BT /F1 10 Tf 180 595 Td (Image page) Tj ET\n"
            b"BT /F1 10 Tf 310 595 Td (Passed to VLM) Tj ET\n"
        )
        res = pdf_to_markdown(_build_pdf_with_stream(content))
        self.assertIn("| File | Status | Conclusion |", res.markdown)
        self.assertIn("| test.pdf | Success no warning | Table parsed cleanly in 3 cols |", res.markdown)
        self.assertIn("| cesh.pdf | Image page | Passed to VLM |", res.markdown)

    def test_pdf_image_only_page_vision_ready(self) -> None:
        # Scanned/image-only PDF (1 embedded RGB image, zero selectable text)
        # Should return Vision-ready data_uri in res.images with ZERO OCR warnings
        img_raw = bytes([200, 120, 60] * 16)  # 4x4 RGB image
        stream_content = b"q 400 0 0 600 50 100 cm /Im1 Do Q\n"
        objs = [
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /XObject << /Im1 5 0 R >> >> /Contents 4 0 R >>\nendobj\n",
            f"4 0 obj\n<< /Length {len(stream_content)} >>\nstream\n".encode("ascii") + stream_content + b"endstream\nendobj\n",
            (
                f"5 0 obj\n<< /Type /XObject /Subtype /Image /Width 4 /Height 4 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Length {len(img_raw)} >>\nstream\n".encode("ascii")
                + img_raw
                + b"\nendstream\nendobj\n"
            ),
        ]
        pdf = bytearray(b"%PDF-1.4\n")
        offsets = []
        for obj in objs:
            offsets.append(len(pdf))
            pdf.extend(obj)
        xref_pos = len(pdf)
        pdf.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
        for off in offsets:
            pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        pdf.extend(
            f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
        )

        res = pdf_to_markdown(bytes(pdf))
        self.assertEqual(res.warnings, [])
        self.assertEqual(res.metadata.get("image_only_pages"), [1])
        self.assertEqual(len(res.images), 1)
        self.assertEqual(res.images[0]["page"], 1)
        self.assertTrue(res.images[0]["data_uri"].startswith("data:image/png;base64,"))


    def test_pdf_filled_polygon_table_spacing_and_headings(self) -> None:
        # 1) Chrome/Skia-style filled thin polygon borders (m l l l h f)
        # 2) TJ kerning -180 between ASCII words ("WeKnora vs RAGFlow vs LlamaIndex")
        # 3) Dynamic H1 (16pt) / H2 (13pt) / body (10.5pt) hierarchy
        content = (
            b"BT /F1 16 Tf 50 780 Td [(WeKnora) -180 (vs) -180 (RAGFlow) -180 (vs) -180 (LlamaIndex)] TJ ET\n"
            b"BT /F1 13 Tf 50 745 Td (Section Two Comparison) Tj ET\n"
            b"BT /F1 10.5 Tf 50 720 Td (This is normal body text paragraph for baseline font sizing.) Tj ET\n"
            b"50 700 m 450 700 l 450 701 l 50 701 l h f\n"
            b"50 672 m 450 672 l 450 673 l 50 673 l h f\n"
            b"50 622 m 450 622 l 450 623 l 50 623 l h f\n"
            b"BT /F1 10.5 Tf 56 682 Td (Engine) Tj ET\n"
            b"BT /F1 10.5 Tf 180 682 Td (License) Tj ET\n"
            b"BT /F1 10.5 Tf 310 682 Td (Notes) Tj ET\n"
            b"BT /F1 10.5 Tf 56 650 Td (WeKnora) Tj ET\n"
            b"BT /F1 10.5 Tf 180 650 Td (MIT) Tj ET\n"
            b"BT /F1 10.5 Tf 310 652 Td (Clean Go/Python) Tj ET\n"
            b"BT /F1 10.5 Tf 310 636 Td (wrapped second line) Tj ET\n"
        )
        res = pdf_to_markdown(_build_pdf_with_stream(content))
        self.assertIn("# WeKnora vs RAGFlow vs LlamaIndex", res.markdown)
        self.assertIn("## Section Two Comparison", res.markdown)
        self.assertIn("| Engine | License | Notes |", res.markdown)
        self.assertIn("| WeKnora | MIT | Clean Go/Python wrapped second line |", res.markdown)

    def test_multimodal_content_and_vision_captioner(self) -> None:
        from agent_tools import make_openai_vision_captioner

        cap = make_openai_vision_captioner(api_key="test-key", model="gpt-4o-mini")
        self.assertTrue(callable(cap))

        img_raw = bytes([180, 90, 40] * 16)
        stream_content = b"q 400 0 0 600 50 100 cm /Im1 Do Q\n"
        objs = [
            b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
            b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /XObject << /Im1 5 0 R >> >> /Contents 4 0 R >>\nendobj\n",
            f"4 0 obj\n<< /Length {len(stream_content)} >>\nstream\n".encode("ascii") + stream_content + b"endstream\nendobj\n",
            f"5 0 obj\n<< /Type /XObject /Subtype /Image /Width 4 /Height 4 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Length {len(img_raw)} >>\nstream\n".encode("ascii") + img_raw + b"\nendstream\nendobj\n",
        ]
        pdf = bytearray(b"%PDF-1.4\n")
        offsets = []
        for obj in objs:
            offsets.append(len(pdf))
            pdf.extend(obj)
        xref_pos = len(pdf)
        pdf.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
        for off in offsets:
            pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
        pdf.extend(f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii"))

        res = pdf_to_markdown(bytes(pdf))
        mm = res.to_multimodal_content()
        types = [p["type"] for p in mm]
        self.assertIn("text", types)
        self.assertIn("image_url", types)


    def test_docx_and_doc_default_image_extraction_for_vlm(self) -> None:
        from agent_tools.images import encode_png

        png = encode_png(bytes([255, 0, 0] * 4), 2, 2, color_type=2)

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(
                "word/_rels/document.xml.rels",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/chart.png"/>'
                '</Relationships>',
            )
            zf.writestr("word/media/chart.png", png)
            zf.writestr(
                "word/document.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
                '<w:body><w:p><w:r><w:t>Architecture Diagram:</w:t></w:r>'
                '<w:r><w:drawing><a:blip r:embed="rId1"/></w:drawing></w:r></w:p></w:body></w:document>',
            )
        res_docx = docx_to_markdown(buf.getvalue())
        self.assertEqual(len(res_docx.images), 1)
        self.assertTrue(res_docx.images[0]["data_uri"].startswith("data:image/png;base64,"))
        mm_docx = res_docx.to_multimodal_content()
        self.assertEqual([p["type"] for p in mm_docx], ["text", "image_url"])

        hex_png = png.hex().encode("ascii")
        rtf_doc = b"{\\rtf1\\ansi Hello Doc Image {\\pict\\pngblip " + hex_png + b"}}"
        res_doc = doc_to_markdown(rtf_doc)
        self.assertEqual(len(res_doc.images), 1)
        self.assertTrue(res_doc.images[0]["data_uri"].startswith("data:image/png;base64,"))
        mm_doc = res_doc.to_multimodal_content()
        self.assertEqual([p["type"] for p in mm_doc], ["text", "image_url"])

if __name__ == "__main__":
    unittest.main()
