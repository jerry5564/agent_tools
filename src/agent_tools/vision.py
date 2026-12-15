"""Zero-dependency OpenAI-compatible Vision LLM captioner for agent_tools.

Allows text-only tool-calling pipelines to automatically transcribe scanned PDF pages
(e.g. image-only PDFs) and embedded charts/diagrams inside DOCX/DOC/PDF files using
the host platform's own Vision Model (OpenAI, Qwen-VL, GLM-4V, vLLM, Ollama, etc.).
"""

from __future__ import annotations

import base64
import json
import urllib.request
from typing import Any

from .common import ImageCaptioner

DEFAULT_VISION_PROMPT = (
    "Transcribe all visible text, tables (as GitHub-Flavored Markdown tables), and key visual "
    "information from this document image accurately. Preserve the original language without adding commentary."
)


def make_openai_vision_captioner(
    *,
    api_key: str,
    model: str,
    base_url: str = "https://api.openai.com/v1",
    prompt: str = DEFAULT_VISION_PROMPT,
    timeout: int = 60,
    max_tokens: int = 2048,
    extra_headers: dict[str, str] | None = None,
) -> ImageCaptioner:
    """Create a zero-dependency ImageCaptioner callback backed by any OpenAI-compatible Vision API."""
    endpoint = base_url.rstrip("/") + "/chat/completions"

    def _caption(img_bytes: bytes, mime_type: str) -> str:
        b64 = base64.b64encode(img_bytes).decode("ascii")
        data_uri = f"data:{mime_type};base64,{b64}"
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                }
            ],
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        choices = body.get("choices") or []
        if not choices:
            return ""
        content = choices[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
            return "\n".join(p for p in parts if p).strip()
        return str(content).strip()

    return _caption
