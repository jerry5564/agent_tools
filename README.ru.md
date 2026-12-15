<div align="center">

<img src="docs/assets/banner.jpg" alt="agent_tools — Движок конвертации документов в Markdown без зависимостей" width="100%" />

# `agent_tools`

**Движок конвертации документов (`PDF` / `DOCX` / `DOC` / `XLSX` / `XLS` / `PPTX` / `HTML` / `EML` / `EPUB` / `CSV`) в Markdown на чистом Python без внешних зависимостей — для коммерческих ИИ-агентов и корпоративных RAG-систем**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Без зависимостей](https://img.shields.io/badge/Dependencies-0%20Внешних-10B981?style=for-the-badge)](pyproject.toml)
[![Лицензия MIT](https://img.shields.io/badge/License-MIT%20Коммерческая-6366F1?style=for-the-badge)](LICENSE)

[English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Français](README.fr.md) · **Русский** · [العربية](README.ar.md)

</div>

---

## Почему `agent_tools`?

- **100 % безопасно для закрытого коммерческого ПО** — лицензия MIT, ноль сторонних пакетов и системных утилит (`LibreOffice`, `Poppler`, `MuPDF` не требуются).
- **Полное извлечение (Текст + Таблицы + Изображения)** — сохраняет заголовки, списки, GFM-таблицы (включая объединённые ячейки) и без потерь извлекает встроенные PNG/JPEG в порядке чтения.
- **Создано для ИИ-агентов и мультимодального RAG** — готовые схемы Function Calling (OpenAI / DeepAgents / LangChain), автоматическое обнаружение отсканированных страниц PDF и колбэк `image_captioner` для подключения VLM.

<div align="center">
<img src="docs/assets/architecture.jpg" alt="Архитектура парсера на чистом Python" width="92%" />
</div>

---

## Матрица Возможностей

| Возможность | `pdf2md` (PDF 1.4–1.7) | `docx2md` (OOXML `.docx`) | `doc2md` (Бинарный `.doc`) |
| :--- | :--- | :--- | :--- |
| **Текст и структура** | Заголовки по размеру шрифта, списки, удаление повторяющихся колонтитулов | Стили и `outlineLvl`, жирный/курсив/код, вложенные списки, ссылки, сноски | Текст UTF-16LE и CP1252, поля `HYPERLINK`; авто-откат на RTF/HTML/DOCX |
| **Таблицы** | Восстановление по координатам колонок в GFM-таблицы | Полные GFM-таблицы с `gridSpan` и `vMerge` | Восстановление таблиц по бинарным маркерам `\x07` |
| **Изображения** | Нативные JPEG/JP2 + собственный PNG-кодировщик (RGB/Gray/CMYK/Indexed + `/SMask`) | Изображения DrawingML (`<w:drawing>`) и устаревшие VML (`<w:pict>`) | Бинарное извлечение PNG/JPEG из потоков OLE2 `Data`/`WordDocument` и RTF `\pict` |
| **VLM-описания** | `image_captioner(bytes, mime) -> str` | `image_captioner(bytes, mime) -> str` | `image_captioner(bytes, mime) -> str` |

---

## Быстрый Старт

<div align="center">
<img src="docs/assets/multimodal_agent.jpg" alt="Мультимодальное понимание документов ИИ-агентами" width="92%" />
</div>

```bash
git clone https://github.com/jerry5564/agent_tools.git
cd agent_tools
pip install -e .
```

```python
from agent_tools import convert_to_markdown, ConvertOptions, get_tool_schemas, dispatch_tool_call

opts = ConvertOptions(extract_images=True, image_output_dir="./images")
result = convert_to_markdown("report.pdf", options=opts)
print(result.markdown)
```

```bash
agent-tools convert report.pdf -o report.md --extract-images ./imgs
```

## Лицензия

Распространяется под [лицензией MIT](LICENSE).
