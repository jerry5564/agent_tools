# agent_tools

纯 Python 标准库手搓的文档转 Markdown 工具集，专为**闭源商用 AI Agent / RAG 管线**设计，**零第三方依赖**，MIT 协议，无任何 GPL/AGPL 传染风险。

## 核心工具

| 工具 | 模块 | 实现原理 | 文字 / 表格 / 图片能力 |
| :--- | :--- | :--- | :--- |
| **PDF → Markdown** | `agent_tools.pdf2md` | 纯手写 PDF 词法/对象解析器（支持经典 XRef、PDF 1.5+ XRef 流、ObjStm 压缩对象流）、Flate/PNG Predictor/LZW/ASCII85 流解码、ToUnicode CMap 中英文解码、内容流坐标系版面还原 | **文字**：标题层级、段落智能拼接、列表、页眉页脚去重<br>**表格**：基于坐标列对齐还原 Markdown 表格<br>**图片**：纯手写提取 JPEG/JP2 与 Flate/RGB/Gray/CMYK/Indexed/SMask（转无损 PNG）并按页面坐标插入阅读顺序；扫描页自动在 `warnings` 预警 |
| **DOCX → Markdown** | `agent_tools.docx2md` | 纯标准库 `zipfile` + `xml.etree.ElementTree` 解析 OOXML（`document.xml` / `styles.xml` / `numbering.xml` / `rels` / `footnotes.xml`） | **文字**：标题（样式 + `outlineLvl`）、加粗/斜体/删除线/行内代码、多级嵌套列表、超链接、引用、代码块、脚注/尾注<br>**表格**：完整还原含 `gridSpan` / `vMerge` 合并单元格表格<br>**图片**：支持现代 DrawingML 与传统 VML 图片落盘提取 |
| **DOC → Markdown** | `agent_tools.doc2md` | 纯手写 OLE2 复合文档（MS-CFB：FAT/DIFAT/MiniFAT/Directory）+ Word 97-2003 二进制（MS-DOC：FIB + Piece Table `PlcPcd`）解析器 | **文字**：CP1252 英文与 UTF-16LE 中文、Word 超链接域、基础标题与列表；内置 RTF / HTML / 误命名 DOCX 自动回退<br>**表格**：按 `\x07` 单元格与行标记还原 Markdown 表格<br>**图片**：纯手写从 OLE2 `Data`/`WordDocument` 流及 RTF `\pict` 提取内嵌 PNG/JPEG 并按内联锚点插排 |

## 快速开始

需要 Python `>= 3.10`，无任何外部依赖：

```bash
pip install -e .
```

### Python API（含图片提取 + 多模态 VLM 自动图注）

```python
from agent_tools import (
    pdf_to_markdown,
    docx_to_markdown,
    doc_to_markdown,
    convert_to_markdown,
    ConvertOptions,
)

# 可选：接入你的多模态 VLM，把提取出的图表/截图直接转成 AI 可理解的文字描述
def my_vlm_captioner(img_bytes: bytes, mime_type: str) -> str:
    # 调用你的企业多模态 API（如 Qwen-VL / Gemini / GPT-4o）
    return "系统架构图：展示 Agent 路由与知识库检索流程"

opts = ConvertOptions(
    extract_images=True,
    image_output_dir="./extracted_images",
    image_captioner=my_vlm_captioner,  # 不传则默认保留文件名作为 alt 文本
)

res_pdf = pdf_to_markdown("report.pdf", options=opts)
res_docx = docx_to_markdown("spec.docx", options=opts)
res_doc = doc_to_markdown("legacy.doc", options=opts)

print(res_pdf.markdown)
print("提取图片:", res_pdf.extracted_images)
print("元数据/告警:", res_pdf.metadata, res_pdf.warnings)
```

### 接入 AI Agent（Function Calling / DeepAgents / OpenAI 兼容）

```python
from agent_tools import get_tool_schemas, dispatch_tool_call

# 1. 注册到 Agent 工具列表
tools = get_tool_schemas()

# 2. 执行模型返回的工具调用（可选传入 image_captioner）
result = dispatch_tool_call(
    "pdf_to_markdown",
    {"file_path": "architecture.pdf", "extract_images": True, "image_output_dir": "./imgs"},
    image_captioner=my_vlm_captioner,
)
```

### 命令行（CLI）

```bash
# 转换并提取内嵌图片（支持 PDF / DOCX / DOC）
agent-tools convert input.pdf -o output.md --extract-images ./imgs

# 输出完整 JSON（含 metadata、warnings 与 extracted_images）
agent-tools convert input.doc --extract-images ./imgs --json
```

## 边界说明

- **扫描件 PDF**：纯解析器不内置 OCR 模型；若某页仅含图片而无可选中文本，`ConvertResult.warnings` 会明确返回页码提示，同时已将页面整图提取落盘，Agent 可直接将图片送入多模态 VLM 或 OCR 引擎。
- **加密文档**：受密码保护的加密 PDF / DOC 会返回明确提示或异常，不会静默输出乱码。
