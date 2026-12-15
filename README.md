# Paper Order

科研 PDF 的多栏阅读顺序还原与原文定位工具，附可由 Agent 加载的 [SKILL.md](SKILL.md)。本仓库对应玻尔高校挑战赛[阅读01｜科研 PDF 文档解析](https://play.bohrium.com/challenge/product-arena-08-3027d350/guide)。

Paper Order 将论文按跨栏元素分区，再逐栏读取。每个阅读区块都能通过 ID 回到原页和行坐标。表格、公式与扫描页保留复核线索。脚本可独立离线运行。

新版可按页调用 [Docling](https://docling-project.github.io/docling/usage/enrichments/)，为复杂表格补充合并单元格候选，为显示公式提供 LaTeX 候选。候选与 PDF 文字层通过页码和坐标对应，供核对。权重提前准备，运行方式见[使用指南](GUIDE.md)。

## 快速试用

使用 Python 3.9 或更高版本。在仓库根目录执行以下命令即可生成并解析一份五页的虚构样例。输出目录会打印在终端中。

```bash
python3 -m pip install PyMuPDF==1.24.0
python3 -B scripts/check_demo.py
```

将 `paper.pdf` 替换成实际论文路径。每篇论文使用新的输出目录。

```bash
python3 -B scripts/parse.py paper.pdf parsed
python3 -B scripts/verify.py parsed paper.pdf
```

| 文件 | 用途 |
| --- | --- |
| `reading.md` | 按阅读顺序整理的初稿，带区块编号 |
| `index.json` | 物理页序、章节候选、文档哈希及异常 |
| `pN.json` | 第 N 页的文本行、区块、单元格和来源坐标 |
| `*.png` | 供核对的局部裁图或异常页预览 |

## 复核与局限

检查脚本可发现重复或未分配的文本行、缺失的区块锚点及来源不匹配。复杂表头、跨页接续、上下标和图内文字仍需对照原页。扫描件需要本地 OCR 引擎及对应语言包。

- [使用指南](GUIDE.md)介绍依赖、语言包、局部重跑和输出字段。
- [参赛说明](SUBMISSION.md)列出自制样例和公开论文上的测试结果及适用边界。
