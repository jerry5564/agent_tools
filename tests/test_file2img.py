"""Unit tests for agent_tools.file2img (PDF, DOCX, DOC -> Vision-ready page images)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agent_tools import (
    RenderOptions,
    dispatch_tool_call,
    doc_to_images,
    docx_to_images,
    file_to_images,
    list_available_backends,
    pdf_to_images,
)
from tests.test_converters import _build_minimal_docx, _build_minimal_pdf


class TestFile2Img(unittest.TestCase):
    def test_list_available_backends(self) -> None:
        info = list_available_backends()
        self.assertIn("pypdfium2", info)
        self.assertIn("pdftoppm", info)
        self.assertIn("libreoffice", info)
        self.assertIn("pillow", info)
        self.assertTrue(info["embedded_pdf_images"])

    def test_pdf_to_images_auto_and_vision_parts(self) -> None:
        raw_pdf = _build_minimal_pdf()
        with tempfile.TemporaryDirectory() as tmp:
            res = file_to_images(raw_pdf, options=RenderOptions(dpi=120, output_dir=tmp))
            self.assertEqual(res.source_format, "pdf")
            self.assertEqual(res.page_count, 1)
            self.assertEqual(len(res.pages), 1)
            p = res.pages[0]
            self.assertEqual(p.page_number, 1)
            self.assertGreater(p.width, 100)
            self.assertGreater(p.height, 100)
            self.assertTrue(p.data_uri and p.data_uri.startswith("data:image/png;base64,"))
            self.assertTrue(p.path and Path(p.path).exists())
            parts = res.to_vision_content_parts()
            self.assertEqual(len(parts), 1)
            self.assertEqual(parts[0]["type"], "image_url")
            self.assertEqual(parts[0]["image_url"]["url"], p.data_uri)

    def test_pdf_to_images_jpeg_and_pdftoppm(self) -> None:
        raw_pdf = _build_minimal_pdf()
        res = pdf_to_images(raw_pdf, options=RenderOptions(dpi=96, image_format="jpeg"))
        self.assertEqual(len(res.pages), 1)
        self.assertEqual(res.pages[0].mime_type, "image/jpeg")
        self.assertTrue(res.pages[0].data_uri and res.pages[0].data_uri.startswith("data:image/jpeg;base64,"))

        backends = list_available_backends()
        if backends["pdftoppm"]:
            res_ppm = pdf_to_images(raw_pdf, options=RenderOptions(dpi=96, backend="pdftoppm"))
            self.assertEqual(res_ppm.backend, "pdftoppm")
            self.assertEqual(len(res_ppm.pages), 1)

    def test_docx_to_images_auto_and_pillow_fallback(self) -> None:
        raw_docx = _build_minimal_docx()
        res = file_to_images(raw_docx, options=RenderOptions(dpi=120))
        self.assertEqual(res.source_format, "docx")
        self.assertGreaterEqual(len(res.pages), 1)
        self.assertGreater(res.pages[0].width, 100)
        self.assertTrue(res.pages[0].data_uri and res.pages[0].data_uri.startswith("data:image/png;base64,"))

        if list_available_backends()["pillow"]:
            res_pil = docx_to_images(raw_docx, options=RenderOptions(dpi=100, backend="pillow"))
            self.assertEqual(res_pil.backend, "pillow_fallback")
            self.assertGreaterEqual(len(res_pil.pages), 1)

    def test_doc_to_images_and_agent_dispatch(self) -> None:
        rtf_doc = rb"{\rtf1\ansi {\fonttbl\f0 Arial;} Hello \u20013?\u25991? Vision Test.\par Second paragraph.}"
        res = doc_to_images(rtf_doc, options=RenderOptions(dpi=120))
        self.assertEqual(res.source_format, "doc")
        self.assertGreaterEqual(len(res.pages), 1)
        self.assertTrue(res.pages[0].data_uri and res.pages[0].data_uri.startswith("data:image/png;base64,"))

        with tempfile.TemporaryDirectory() as tmp:
            pdf_file = Path(tmp) / "sample.pdf"
            pdf_file.write_bytes(_build_minimal_pdf())
            payload = dispatch_tool_call("file_to_images", {"file_path": str(pdf_file), "dpi": 96})
            self.assertEqual(payload["source_format"], "pdf")
            self.assertEqual(len(payload["pages"]), 1)
            self.assertTrue(payload["pages"][0]["data_uri"].startswith("data:image/png;base64,"))


if __name__ == "__main__":
    unittest.main()
