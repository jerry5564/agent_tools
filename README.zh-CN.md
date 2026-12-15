<div align="center">

<img src="docs/assets/banner.jpg" alt="agent_tools — 零依赖纯 Python 文档转 Markdown 引擎" width="100%" />

# `agent_tools`

**专为闭源商用 AI Agent 与企业级 RAG 打造的零依赖、纯 Python 文档转 Markdown 引擎（`PDF` / `DOCX` / `DOC` / `XLSX` / `XLS` / `PPTX` / `HTML` / `EML` / `EPUB` / `CSV`）**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![零外部依赖](https://img.shields.io/badge/Dependencies-0%20外部依赖-10B981?style=for-the-badge)](pyproject.toml)
[![MIT 商用友好](https://img.shields.io/badge/License-MIT%20闭源商用友好-6366F1?style=for-the-badge)](LICENSE)
[![支持格式](https://img.shields.io/badge/Formats-10%20种格式%20(PDF%20%7C%20Office%20%7C%20HTML%20%7C%20EML%20%7C%20EPUB%20%7C%20CSV)-F59E0B?style=for-the-badge)](#功能对比矩阵)

[English](README.md) · **简体中文** · [Español](README.es.md) · [Français](README.fr.md) · [Русский](README.ru.md) · [العربية](README.ar.md)

</div>

---

## 为什么选择 `agent_tools`？

在企业级 AI Agent 和知识库（RAG）落地过程中，常见开源文档解析工具往往存在两难：要么引入沉重的二进制依赖和 **GPL/AGPL 等强传染协议** 阻碍闭源商用，要么解析精度差——丢表格、中文乱码、直接忽略文档里至关重要的图表与截图。

`agent_tools` 完全基于 **Python 3.10+ 标准库实现**：

- **100% 闭源商用无忧** — MIT 协议，**零第三方依赖**，无需安装 `LibreOffice`、`Poppler`、`PyMuPDF`、`antiword` 等任何外部组件。
- **文字 + 表格 + 图片全要素提取** — 完整还原标题层级、列表、Markdown 表格（含合并单元格），并无损提取内嵌 PNG/JPEG 图片按阅读顺序插回正文。
- **原生面向 AI Agent 与多模态 RAG** — 内置 OpenAI / DeepAgents / LangChain 兼容的 Function Calling Schema、扫描页自动预警机制，以及可插拔的 `image_captioner` 多模态图注回调接口。

---

## 架构总览

<div align="center">
<img src="docs/assets/architecture.jpg" alt="纯 Python 零依赖文档解析引擎架构" width="92%" />
</div>

所有解析引擎均直接面向底层文件格式规范实现，仅依赖 Python 标准库（`zlib`、`struct`、`zipfile`、`xml.etree.ElementTree`）：

```text
agent_tools/
├── pdf2md/   # PDF 词法与对象解析器（XRef/XRef流/ObjStm）、Flate/PNG预测器/LZW 解码、ToUnicode CMap、版面与图片提取
├── docx2md/  # OOXML ZIP + XML 解析引擎（样式继承、大纲层级、多级编号、合并单元格表格、脚注、DrawingML 与 VML 图片）
├── doc2md/   # OLE2 复合文档（MS-CFB FAT/DIFAT/MiniFAT）+ MS-DOC 片段表（PlcPcd）+ 二进制/RTF 图片提取
├── xlsx2md/  # OOXML 多 Sheet 表格引擎（共享字符串、ISO 日期、百分比、合并单元格对齐、工作表图片提取）
├── xls2md/   # 传统 Excel 97-2003 BIFF8/OLE2 引擎（SST 续块、RK/MULRK、公式缓存、日期、加密检测与图片提取）
├── pptx2md/  # OOXML 幻灯片引擎（逐页标题、多级列表、表格、原生图表直转数据表、演讲者备注、图片提取）
├── html2md/  # 语义化 HTML/XHTML 解析器（剥离脚本样式、表格合并展开、代码块、data-URI 图片提取）
├── eml2md/   # RFC 5322 / MIME 邮件引擎（邮件头、HTML/纯文本正文、cid: 内嵌图、文本附件内联）
├── epub2md/  # EPUB2/EPUB3 电子书引擎（OPF 章节阅读顺序、Dublin Core 元数据、插图提取）
├── csv2md/   # 结构化表格引擎（自动嗅探 UTF-8/GB18030 编码与分隔符直出 GFM 表格）
├── images.py # 纯 Python PNG 编码器、二进制 PNG/JPEG 雕刻提取器、SHA-256 去重与多模态 VLM 图注收集器
└── agent_interface.py  # 开箱即用的 Agent Tool Schema 与统一调度器
```

---

## 功能对比矩阵

| 能力维度 | `pdf2md`（PDF 1.4–1.7） | `docx2md`（OOXML `.docx`） | `doc2md`（传统 `.doc`） |
| :--- | :--- | :--- | :--- |
| **外部依赖** | 0（纯 Python 标准库） | 0（纯 Python 标准库） | 0（纯 Python 标准库） |
| **文字与排版** | 字号比例识别标题、中英文自适应智能拼接、项目符号/编号列表、多页重复页眉页脚去重 | 样式与 `outlineLvl` 标题、加粗/斜体/删除线/行内代码、多级嵌套列表、超链接、引用、代码块、脚注/尾注 | UTF-16LE 中文与 CP1252 英文、`HYPERLINK` 域解析、基础列表；自动嗅探 RTF / HTML / 误命名 DOCX |
| **表格还原** | 基于文本坐标列对齐还原 GFM 表格 | 完整 GFM 表格，支持横向 `gridSpan` 与纵向 `vMerge` 合并单元格 | 按 Word 二进制 `\x07` 单元格与行结束符还原 GFM 表格 |
| **图片提取** | 原生提取 JPEG/JP2，纯标准库 PNG 编码器处理 Flate/RGB/Gray/CMYK/Indexed + `/SMask` 透明通道，并按页面坐标插回阅读顺序 | 完整支持现代 DrawingML（`<w:drawing>`）与传统 VML（`<w:pict>`）内嵌图片落盘 | 从 OLE2 `Data`/`WordDocument` 流及 RTF `\pict` 无损提取 PNG/JPEG，并按 `\x01`/`\x08` 锚点插排 |
| **VLM 多模态图注** | 支持 `image_captioner(bytes, mime) -> str` | 支持 `image_captioner(bytes, mime) -> str` | 支持 `image_captioner(bytes, mime) -> str` |
| **Agent 容错机制** | 自动检测纯图扫描页并在 `warnings` 返回页码，便于路由 OCR/VLM | 缺失关系或媒体文件优雅降级 | 加密文档检测与伪 `.doc` 容器自动切换 |

| 能力维度 | `xlsx2md`（Excel `.xlsx`） | `pptx2md`（PowerPoint `.pptx`） |
| :--- | :--- | :--- |
| **结构与文字** | 多 Sheet 自动分节、合并横幅标题识别、ISO 日期与百分比格式化、公式缓存值读取 | 按真实顺序逐页还原标题、多级项目符号、加粗/斜体、超链接与**演讲者备注（Speaker Notes）** |
| **表格与图表** | 自动裁剪空行列并对齐合并单元格生成 GFM 表格 | 还原原生表格 + **直接解析 `<c:chart>` 图表 XML 为 Markdown 数据表**（免 OCR 读懂柱状/折线/饼图数值） |
| **图片与 VLM** | 提取工作表内嵌图片 + `image_captioner` 回调 | 按版面坐标提取幻灯片图片 + `image_captioner` 回调 |

| 能力维度 | `xls2md`（旧版 `.xls`） | `html2md`（`.html`/`.htm`） | `eml2md`（邮件 `.eml`） | `epub2md`（电子书 `.epub`） | `csv2md`（`.csv`/`.tsv`） |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **核心解析** | BIFF8/OLE2 共享字符串跨块续读、RK/MULRK、日期与百分比、公式缓存、加密文件保护 | 标准库 `html.parser` 剔除脚本样式，还原标题、列表、引用、代码块与合并表格 | 完整邮件头（发件人/收件人/抄送/时间/主题）、HTML 与纯文本正文、文本附件直接内联 | 解析 `container.xml` 与 OPF `<spine>` 章节顺序及书目元数据 | 自动识别 UTF-8/GB18030 编码与 `,`/`	`/`;` 分隔符生成 GFM 表格 |
| **图片与 VLM** | 二进制 PNG/JPEG 雕刻提取 + `image_captioner` | 提取 `data:image/...` 内联图 + `image_captioner` | 解析 `cid:` 正文内嵌图与图片附件 + `image_captioner` | 提取电子书 ZIP 相对路径插图 + `image_captioner` | — |

---

## 多模态 AI Agent 接入指南

<div align="center">
<img src="docs/assets/multimodal_agent.jpg" alt="多模态 AI Agent 文档理解场景" width="92%" />
</div>

### 安装

仅需 **Python 3.10+**，不会安装任何第三方库：

```bash
git clone https://github.com/jerry5564/agent_tools.git
cd agent_tools
pip install -e .
```

### Python API（图片落盘 + VLM 自动生成图注）

```python
from agent_tools import (
    pdf_to_markdown,
    docx_to_markdown,
    doc_to_markdown,
    convert_to_markdown,
    ConvertOptions,
)

# 可选：接入企业多模态模型（Qwen-VL / Gemini / GPT-4o 等），让纯文本 LLM 也能读懂文档图表
def enterprise_vlm_captioner(img_bytes: bytes, mime_type: str) -> str:
    # 调用你的多模态 API 返回图片内容描述
    return "系统架构图：展示 Agent 工具调度与企业知识库 RAG 检索流程"

options = ConvertOptions(
    extract_images=True,
    image_output_dir="./extracted_images",
    image_captioner=enterprise_vlm_captioner,
    include_page_breaks=False,
    strip_headers_footers=True,
)

res_pdf = pdf_to_markdown("季度报告.pdf", options=options)
res_docx = docx_to_markdown("架构规范.docx", options=options)
res_doc = doc_to_markdown("历史操作手册.doc", options=options)

# 或自动识别扩展名 / 二进制文件头
res = convert_to_markdown("采购合同.pdf", options=options)
print(res.markdown)
print("提取图片列表:", res.extracted_images)
print("解析告警:", res.warnings)
```

### 接入 AI Agent（OpenAI / DeepAgents / LangChain 兼容）

```python
from agent_tools import get_tool_schemas, dispatch_tool_call

# 1. 注册工具定义到你的 Agent 框架
tools = get_tool_schemas()

# 2. 执行大模型发起的工具调用
output = dispatch_tool_call(
    tool_name="pdf_to_markdown",
    arguments={
        "file_path": "/data/uploads/report.pdf",
        "extract_images": True,
        "image_output_dir": "/data/tmp/images",
    },
    image_captioner=enterprise_vlm_captioner,  # 可选
)
# 返回可直接 JSON 序列化的字典：
# {markdown, source_format, source_path, page_count, metadata, warnings, extracted_images}
```

### 命令行（CLI）

```bash
# 转换 PDF / DOCX / DOC 并提取全部内嵌图片
agent-tools convert input.pdf -o output.md --extract-images ./imgs

# 输出完整结构化 JSON（含元数据、告警与图片路径），便于脚本与工作流集成
agent-tools convert legacy.doc --extract-images ./imgs --json
```

---

## 已知边界说明

- **纯扫描件 PDF**：纯解析器不内置 OCR 模型权重；遇到仅含图片无文字层的页面时，`agent_tools` 会将整页图片提取落盘并在 `ConvertResult.warnings` 中返回具体页码，Agent 可自动将其路由至 OCR 或 VLM 服务。
- **加密文档**：受密码保护的 PDF 与加密 `.doc` 会返回明确告警或异常，不会静默输出乱码。
- **特殊传真压缩**：PDF 中极少数老式传真编码图片（`CCITTFaxDecode` / `JBIG2Decode`）会被安全跳过，不影响正文与表格提取。

---

## 开源协议

本项目基于 [MIT License](LICENSE) 开源，可自由用于企业级商业产品与闭源项目。

---

## 开发者文件图标库（`icons/`）

为方便前端与全栈开发者直接对接上传队列、知识库列表和对话附件卡片，项目内置了一套统一风格的 **MIT 协议 48×48 矢量 SVG 文件图标**（共 14 枚，覆盖全部已支持格式 + Markdown + 通用兜底图标），并附带 `icons/manifest.json` 扩展名/MIME/配色映射表与 Python API：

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

完整图库、React/Vue 接入示例与 Python 接口（`get_icon_svg`、`get_icon_data_uri`、`get_icon_metadata`）详见 [`icons/README.md`](icons/README.md)。
