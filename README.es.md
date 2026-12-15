<div align="center">

<img src="docs/assets/banner.jpg" alt="agent_tools — Motor de Documentos a Markdown sin Dependencias" width="100%" />

# `agent_tools`

**Motor puro en Python sin dependencias para convertir documentos (`PDF` / `DOCX` / `DOC` / `XLSX` / `XLS` / `PPTX` / `HTML` / `EML` / `EPUB` / `CSV`) a Markdown, diseñado para Agentes de IA comerciales y RAG empresarial**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Sin Dependencias](https://img.shields.io/badge/Dependencies-0%20Externas-10B981?style=for-the-badge)](pyproject.toml)
[![Licencia MIT](https://img.shields.io/badge/License-MIT%20Comercial-6366F1?style=for-the-badge)](LICENSE)

[English](README.md) · [简体中文](README.zh-CN.md) · **Español** · [Français](README.fr.md) · [Русский](README.ru.md) · [العربية](README.ar.md)

</div>

---

## ¿Por qué `agent_tools`?

- **100 % apto para software comercial cerrado** — Licencia MIT, cero dependencias externas y sin binarios del sistema (`LibreOffice`, `Poppler`, `MuPDF`).
- **Extracción completa (Texto + Tablas + Imágenes)** — Conserva títulos, listas, tablas GFM (incluyendo celdas combinadas) y extrae imágenes PNG/JPEG incrustadas respetando el orden de lectura.
- **Listo para Agentes de IA y RAG multimodal** — Incluye esquemas Function Calling (OpenAI / DeepAgents / LangChain), alertas automáticas para PDFs escaneados y un hook `image_captioner` para conectar modelos VLM.

<div align="center">
<img src="docs/assets/architecture.jpg" alt="Arquitectura de análisis puro en Python" width="92%" />
</div>

---

## Matriz de Capacidades

| Capacidad | `pdf2md` (PDF 1.4–1.7) | `docx2md` (OOXML `.docx`) | `doc2md` (Binario `.doc`) |
| :--- | :--- | :--- | :--- |
| **Texto y estructura** | Títulos por tamaño de fuente, listas, deduplicación de encabezados/pies | Estilos y `outlineLvl`, negrita/cursiva/código, listas anidadas, enlaces, notas | Texto UTF-16LE y CP1252, campos `HYPERLINK`; respaldo automático RTF/HTML/DOCX |
| **Tablas** | Reconstrucción por alineación de columnas a GFM | Tablas GFM completas con `gridSpan` y `vMerge` | Reconstrucción de tablas mediante marcadores binarios `\x07` |
| **Imágenes** | JPEG/JP2 nativos + codificador PNG puro en Python (RGB/Gray/CMYK/Indexed + `/SMask`) | Imágenes DrawingML (`<w:drawing>`) y VML heredadas (`<w:pict>`) | Extracción binaria PNG/JPEG desde flujos OLE2 `Data`/`WordDocument` y RTF `\pict` |
| **Hook VLM** | `image_captioner(bytes, mime) -> str` | `image_captioner(bytes, mime) -> str` | `image_captioner(bytes, mime) -> str` |

---

## Inicio Rápido

<div align="center">
<img src="docs/assets/multimodal_agent.jpg" alt="Integración con Agentes de IA Multimodales" width="92%" />
</div>

```bash
git clone https://github.com/jerry5564/agent_tools.git
cd agent_tools
pip install -e .
```

```python
from agent_tools import convert_to_markdown, ConvertOptions, get_tool_schemas, dispatch_tool_call

opts = ConvertOptions(extract_images=True, image_output_dir="./images")
result = convert_to_markdown("informe.pdf", options=opts)
print(result.markdown)
```

```bash
agent-tools convert informe.pdf -o informe.md --extract-images ./imgs
```

## Licencia

Distribuido bajo la [Licencia MIT](LICENSE).
