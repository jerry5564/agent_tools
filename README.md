# agent_tools

纯 Python 标准库手搓的文档转 Markdown 工具集，专为**闭源商用 AI Agent / RAG 管线**设计，**零第三方依赖**，MIT 协议，无任何 GPL/AGPL 传染风险。

## 核心工具

| 工具 | 模块 | 实现原理 | 支持特性 |
| :--- | :--- | :--- | :--- |
| **PDF → Markdown** | `agent_tools.pdf2md` | 纯手写 PDF 词法/对象解析器（支持经典 XRef、PDF 1.5+ XRef 流、ObjStm 压缩对象流）、Flate/PNG Predictor/LZW/ASCII85 流解码、ToUnicode CMap 中英文解码、内容流坐标系版面还原 | 标题层级识别、段落智能拼接（中英文空格自适应）、多列对齐表格还原、列表识别、多页页眉页脚去重、扫描页自动预警（便于 Agent 路由 OCR/VLM） |
| **DOCX → Markdown** | `agent_tools.docx2md` | 纯标准库 `zipfile` + `xml.etree.ElementTree` 解析 OOXML（`document.xml` / `styles.xml` / `numbering.xml` / `rels` / `footnotes.xml`） | 标题（样式 + `outlineLvl`）、加粗/斜体/删除线/行内代码、超链接、有序/无序多级嵌套列表、合并单元格表格（`gridSpan` / `vMerge`）、引用块、代码块、脚注/尾注、图片提取 |
| **DOC → Markdown** | `agent_tools.doc2md` | 纯手写 OLE2 复合文档（MS-CFB：FAT/DIFAT/MiniFAT/Directory）+ Word 97-2003 二进制（MS-DOC：FIB + Piece Table `PlcPcd`）解析器 | CP1252 压缩文本与 UTF-16LE 中文文本、表格（`\x07` 单元格与行结束符）还原、Word 域（`HYPERLINK`）解析；同时内置 RTF / HTML / 误命名 DOCX 自动嗅探回退 |

## 快速开始

需要 Python `>= 3.10`，无任何外部依赖：

```bash
pip install -e .
```

### Python API

```python
from agent_tools import (
    pdf_to_markdown,
    docx_to_markdown,
    doc_to_markdown,
    convert_to_markdown,
    ConvertOptions,
)

# 按格式直接调用
res_pdf = pdf_to_markdown("report.pdf")
res_docx = docx_to_markdown("spec.docx", options=ConvertOptions(extract_images=True, image_output_dir="./images"))
res_doc = doc_to_markdown("legacy.doc")

# 自动识别格式（支持路径或 bytes）
res = convert_to_markdown("contract.pdf")
print(res.markdown)
print(res.metadata, res.warnings)
```

### 接入 AI Agent（Function Calling / DeepAgents / OpenAI 兼容）

```python
from agent_tools import get_tool_schemas, dispatch_tool_call

# 1. 注册到 Agent 工具列表
tools = get_tool_schemas()

# 2. 执行模型返回的工具调用
result = dispatch_tool_call("pdf_to_markdown", {"file_path": "architecture.pdf"})
# result 包含: markdown, source_format, page_count, metadata, warnings, extracted_images
```

### 命令行（CLI）

```bash
# 转换并输出到终端
agent-tools convert input.pdf

# 转换并写入文件
agent-tools convert input.docx -o output.md

# 输出完整 JSON（含 metadata 与 warnings，便于脚本集成）
agent-tools convert input.doc --json
```

## 推送到你的 GitHub 仓库

```bash
cd agent_tools
git init
git add .
git commit -m "feat: initial pure-Python pdf/docx/doc to markdown tools"
git branch -M main
git remote add origin https://github.com/relliex/agent_tools.git
git push -u origin main
```

## 边界说明

- **扫描件 PDF**：纯解析器不内置 OCR 模型；若某页仅含图片而无可选中文本，`ConvertResult.warnings` 会明确返回页码提示，Agent 可据此自动路由至多模态 VLM 或 OCR 服务。
- **加密文档**：受密码保护的加密 PDF / DOC 会返回明确提示或异常，不会静默输出乱码。
