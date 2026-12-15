"""file2img: Render documents (PDF, DOCX, DOC) into page images for Vision LLM ingestion."""

from .converter import file_to_images, list_available_backends
from .models import RenderedPage, RenderOptions, RenderResult
from .office_renderer import doc_to_images, docx_to_images
from .pdf_renderer import pdf_to_images

__all__ = [
    "RenderOptions",
    "RenderedPage",
    "RenderResult",
    "file_to_images",
    "pdf_to_images",
    "docx_to_images",
    "doc_to_images",
    "list_available_backends",
]
