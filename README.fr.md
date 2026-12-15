<div align="center">

<img src="docs/assets/banner.jpg" alt="agent_tools — Moteur Document vers Markdown sans Dépendances" width="100%" />

# `agent_tools`

**Moteur pur Python sans aucune dépendance pour convertir `PDF` / `DOCX` / `DOC` / `XLSX` / `PPTX` en Markdown, conçu pour les Agents IA commerciaux et le RAG d'entreprise**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Zéro Dépendance](https://img.shields.io/badge/Dependencies-0%20Externe-10B981?style=for-the-badge)](pyproject.toml)
[![Licence MIT](https://img.shields.io/badge/License-MIT%20Commercial-6366F1?style=for-the-badge)](LICENSE)

[English](README.md) · [简体中文](README.zh-CN.md) · [Español](README.es.md) · **Français** · [Русский](README.ru.md) · [العربية](README.ar.md)

</div>

---

## Pourquoi `agent_tools` ?

- **100 % compatible commercial & code fermé** — Licence MIT, zéro dépendance tierce, aucun binaire système requis (`LibreOffice`, `Poppler`, `MuPDF`).
- **Extraction complète (Texte + Tableaux + Images)** — Reconstitue les titres, listes, tableaux GFM (cellules fusionnées comprises) et extrait sans perte les images PNG/JPEG dans l'ordre de lecture.
- **Pensé pour les Agents IA & le RAG multimodal** — Schémas Function Calling prêts à l'emploi (OpenAI / DeepAgents / LangChain), détection automatique des pages scannées et callback `image_captioner` pour les modèles VLM.

<div align="center">
<img src="docs/assets/architecture.jpg" alt="Architecture d'analyse pur Python sans dépendances" width="92%" />
</div>

---

## Matrice des Fonctionnalités

| Capacité | `pdf2md` (PDF 1.4–1.7) | `docx2md` (OOXML `.docx`) | `doc2md` (Binaire `.doc`) |
| :--- | :--- | :--- | :--- |
| **Texte & structure** | Titres par taille de police, listes, déduplication des en-têtes/pieds de page | Styles & `outlineLvl`, gras/italique/code, listes imbriquées, liens, notes | Texte UTF-16LE & CP1252, champs `HYPERLINK` ; repli auto RTF/HTML/DOCX |
| **Tableaux** | Alignement par coordonnées vers tableaux GFM | Tableaux GFM complets avec `gridSpan` et `vMerge` | Reconstruction des tableaux via les marqueurs binaires `\x07` |
| **Images** | JPEG/JP2 natifs + encodeur PNG pur Python (RGB/Gray/CMYK/Indexed + `/SMask`) | Images DrawingML (`<w:drawing>`) et VML (`<w:pict>`) | Extraction binaire PNG/JPEG depuis les flux OLE2 `Data`/`WordDocument` et RTF `\pict` |
| **Hook VLM** | `image_captioner(bytes, mime) -> str` | `image_captioner(bytes, mime) -> str` | `image_captioner(bytes, mime) -> str` |

---

## Démarrage Rapide

<div align="center">
<img src="docs/assets/multimodal_agent.jpg" alt="Compréhension documentaire multimodale pour Agents IA" width="92%" />
</div>

```bash
git clone https://github.com/jerry5564/agent_tools.git
cd agent_tools
pip install -e .
```

```python
from agent_tools import convert_to_markdown, ConvertOptions, get_tool_schemas, dispatch_tool_call

opts = ConvertOptions(extract_images=True, image_output_dir="./images")
result = convert_to_markdown("rapport.pdf", options=opts)
print(result.markdown)
```

```bash
agent-tools convert rapport.pdf -o rapport.md --extract-images ./imgs
```

## Licence

Publié sous [Licence MIT](LICENSE).
