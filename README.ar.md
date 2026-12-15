<div align="center">

<img src="docs/assets/banner.jpg" alt="agent_tools — محرك تحويل المستندات إلى Markdown بدون اعتمادات" width="100%" />

# `agent_tools`

**محرك بايثون نقي بدون أي اعتمادات خارجية لتحويل مستندات (`PDF` / `DOCX` / `DOC` / `XLSX` / `XLS` / `PPTX` / `HTML` / `EML` / `EPUB` / `CSV`) إلى Markdown، مصمم لوكلاء الذكاء الاصطناعي التجاريين وأنظمة RAG المؤسسية**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![بدون اعتمادات](https://img.shields.io/badge/Dependencies-0%20External-10B981?style=for-the-badge)](pyproject.toml)
[![رخصة MIT](https://img.shields.io/badge/License-MIT%20Commercial-6366F1?style=for-the-badge)](LICENSE)

[English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · [Français](README.fr.md) · [Русский](README.ru.md) · **العربية**

</div>

---

<div dir="rtl">

## لماذا `agent_tools`؟

- **مناسب بنسبة 100% للاستخدام التجاري ومغلق المصدر** — مرخص تحت رخصة MIT، بدون أي مكتبات خارجية أو أدوات نظام (`LibreOffice` أو `Poppler` أو `MuPDF`).
- **استخراج متكامل (نصوص + جداول + صور)** — يحافظ على العناوين والقوائم وجداول GFM (بما في ذلك الخلايا المدمجة)، ويستخرج صور PNG/JPEG المضمنة بدون فقدان وبترتيب القراءة الأصلي.
- **مصمم خصيصاً لوكلاء الذكاء الاصطناعي وRAG متعدد الوسائط** — يتضمن مخططات Function Calling المتوافقة مع OpenAI وDeepAgents وLangChain، وتنبيهات تلقائية للصفحات الممسوحة ضوئياً، ودالة `image_captioner` لربط نماذج الرؤية (VLM).

</div>

<div align="center">
<img src="docs/assets/architecture.jpg" alt="معمارية التحليل النقي بلغة بايثون" width="92%" />
</div>

---

<div dir="rtl">

## مصفوفة القدرات

| الميزة | `pdf2md` (PDF 1.4–1.7) | `docx2md` (OOXML `.docx`) | `doc2md` (ملفات `.doc` الثنائية) |
| :--- | :--- | :--- | :--- |
| **النصوص والبنية** | استنتاج العناوين من حجم الخط، القوائم، إزالة الرؤوس والتذييلات المتكررة | الأنماط و`outlineLvl`، التنسيقات النصية، القوائم المتداخلة، الروابط والحواشي | نصوص UTF-16LE وCP1252 وحقول `HYPERLINK`؛ مع كشف تلقائي لـ RTF وHTML وDOCX |
| **الجداول** | إعادة بناء الجداول وفق إحداثيات الأعمدة إلى GFM | جداول GFM كاملة مع دعم `gridSpan` و`vMerge` | إعادة بناء الجداول عبر علامات `\x07` الثنائية |
| **استخراج الصور** | استخراج JPEG/JP2 مباشرة + مشفر PNG نقي بلغة بايثون (RGB/Gray/CMYK/Indexed + `/SMask`) | دعم صور DrawingML (`<w:drawing>`) وVML القديمة (`<w:pict>`) | استخراج صور PNG/JPEG من تدفقات OLE2 `Data`/`WordDocument` وRTF `\pict` |
| **وصف الصور عبر VLM** | `image_captioner(bytes, mime) -> str` | `image_captioner(bytes, mime) -> str` | `image_captioner(bytes, mime) -> str` |

## البدء السريع

</div>

<div align="center">
<img src="docs/assets/multimodal_agent.jpg" alt="فهم المستندات متعدد الوسائط لوكلاء الذكاء الاصطناعي" width="92%" />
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

<div dir="rtl">

## الرخصة

مرخص بموجب [رخصة MIT](LICENSE).

</div>
