"""Unit tests for agent_tools (zero external test dependencies; runs with unittest or pytest)."""

from __future__ import annotations

import io
import struct
import unittest
import zipfile
import zlib

from agent_tools import (
    ConvertOptions,
    convert_to_markdown,
    dispatch_tool_call,
    doc_to_markdown,
    docx_to_markdown,
    get_tool_schemas,
    pdf_to_markdown,
)


def _build_minimal_docx() -> bytes:
    """Build a valid in-memory .docx archive using only stdlib zipfile."""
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
            <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
              <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://github.com/relliex/agent_tools" TargetMode="External"/>
            </Relationships>""",
        )
        zf.writestr(
            "word/styles.xml",
            """<?xml version="1.0" encoding="UTF-8"?>
            <w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
              <w:style w:type="paragraph" w:styleId="Heading1">
                <w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr>
              </w:style>
              <w:style w:type="paragraph" w:styleId="Heading2">
                <w:name w:val="heading 2"/><w:pPr><w:outlineLvl w:val="1"/></w:pPr>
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


def _build_minimal_pdf() -> bytes:
    """Build a valid in-memory PDF with FlateDecode stream, headings, body text, and a 2-column table."""
    content = (
        b"BT /F1 20 Tf 72 740 Td (Agent Tools Report) Tj ET\n"
        b"BT /F1 11 Tf 72 700 Td (Zero dependency pure Python PDF parser.) Tj ET\n"
        b"BT /F1 11 Tf 72 660 Td (Module) Tj 260 0 Td (License) Tj ET\n"
        b"BT /F1 11 Tf 72 642 Td (pdf2md) Tj 260 0 Td (MIT) Tj ET\n"
    )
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


class TestAgentTools(unittest.TestCase):
    def test_docx_to_markdown(self) -> None:
        raw = _build_minimal_docx()
        res = docx_to_markdown(raw)
        self.assertEqual(res.source_format, "docx")
        self.assertIn("# Agent Tools 设计文档", res.markdown)
        self.assertIn("**加粗**", res.markdown)
        self.assertIn("*斜体*", res.markdown)
        self.assertIn("[项目主页](https://github.com/relliex/agent_tools)", res.markdown)
        self.assertIn("- 第一项", res.markdown)
        self.assertIn("  1. 子项一", res.markdown)
        self.assertIn("| 模块 | 协议 |", res.markdown)
        self.assertIn("| pdf2md | MIT |", res.markdown)

    def test_pdf_to_markdown(self) -> None:
        raw = _build_minimal_pdf()
        res = pdf_to_markdown(raw)
        self.assertEqual(res.source_format, "pdf")
        self.assertEqual(res.page_count, 1)
        self.assertIn("# Agent Tools Report", res.markdown)
        self.assertIn("Zero dependency pure Python PDF parser.", res.markdown)
        self.assertIn("| Module | License |", res.markdown)
        self.assertIn("| pdf2md | MIT |", res.markdown)

    def test_doc_fallbacks_rtf_and_html(self) -> None:
        rtf_bytes = rb"{\rtf1\ansi {\fonttbl\f0 Arial;} Hello \u20013?\u25991?\par Second line.}"
        res_rtf = doc_to_markdown(rtf_bytes)
        self.assertIn("Hello 中文", res_rtf.markdown)
        self.assertIn("Second line.", res_rtf.markdown)

        html_bytes = "<html><body><h1>标题</h1><table><tr><th>键</th><th>值</th></tr><tr><td>A</td><td>1</td></tr></table></body></html>".encode(
            "utf-8"
        )
        res_html = doc_to_markdown(html_bytes)
        self.assertIn("# 标题", res_html.markdown)
        self.assertIn("| 键 | 值 |", res_html.markdown)

    def test_auto_detect_and_agent_schemas(self) -> None:
        res = convert_to_markdown(_build_minimal_pdf())
        self.assertEqual(res.source_format, "pdf")
        schemas = get_tool_schemas()
        names = [s["function"]["name"] for s in schemas]
        self.assertEqual(names, ["pdf_to_markdown", "docx_to_markdown", "doc_to_markdown"])


if __name__ == "__main__":
    unittest.main()
