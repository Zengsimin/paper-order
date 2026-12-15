# Paper Order 2.0 使用与维护

## 可选的 Docling 增强

使用 Python 3.10+ 的独立环境安装 Docling，在可联网的准备环境下载权重。以下命令基于 [Docling 官方使用说明](https://docling-project.github.io/docling/usage/advanced_options/)。

```sh
python -m pip install 'docling>=2,<3'
docling-tools models download layout tableformer code_formula --output-dir /path/to/models
```

先完成基线提取，再复核包含表格与公式的页。也可在同一次运行中指定复核范围。

```sh
export PAPER_ORDER_DOCLING_MODELS=/path/to/models
export PAPER_ORDER_DOCLING_PYTHON=/path/to/docling-env/bin/python
python3 -B scripts/parse.py paper.pdf parsed --docling-pages 7 7
```

增强阶段禁用远程服务和模型下载，单次最多六页，子进程总时限 125 秒。该阶段使用 TableFormer accurate 和公式增强。脚本保留单元格坐标、模型提供的行列跨度、数字核对标志和公式 LaTeX 候选。原始文字行以同页坐标匹配。旋转页或页面尺寸不同会跳过原文自动关联。数字核对使用相交区域内的原生行，遇到原生跨单元格整行时可能提示人工复核。对于扫描件，先用原生 OCR 流程。候选与原文不符时，在最终产物中采纳有证据的内容并记录歧义。

运行失败或权重未配置时，index.json 会记录增强状态。提取好的原生结果仍可用。横线表保留叶列分界和每段文本覆盖的列，便于手工重建多层表头。公式证据保留字号、基线及同一行上的候选编号，供对照原图。

加载同目录 SKILL.md 后向 Agent 提出“解析这篇双栏论文，保留各段页码、表格及公式编号，交付 Markdown 和来源 JSON”。提供原 PDF、目标页范围、要求的输出格式和语言。普通用户也可直接运行脚本生成候选结构。

## 环境和资源

四个解析与检查脚本及演示生成器均为本作品编写。Python 3.9+。首选 PyMuPDF 1.24 或兼容版本，本地实测 1.24.0。普通环境可用 python3 -m pip install PyMuPDF==1.24.0 安装。评测优先使用预装模块，不要求联网。无 PyMuPDF 时需要 Poppler 的 pdftotext，先试 -tsv，再试 -bbox-layout。该路径保留词框，缺少字体、矢量表格与图片对象信息。Poppler 渲染用 pdftoppm。脚本从 PATH 查找外部命令。

OCR 可用 Tesseract 5 命令行与对应语言包，或具备 OCR 支持的 PyMuPDF 与指向 traineddata 目录的 TESSDATA_PREFIX。使用 tesseract --list-langs 检查已安装语言。英文默认 eng，中英混排可选 chi_sim+eng。PyMuPDF OCR 后备路径不提供逐词置信度。语言包由运行环境提供，不随包提交。上游项目可查 [PyMuPDF](https://pymupdf.readthedocs.io/)、[Poppler](https://poppler.freedesktop.org/)、[Tesseract](https://github.com/tesseract-ocr/tesseract) 与 [tessdata_fast](https://github.com/tesseract-ocr/tessdata_fast)。

## 最小示例（虚构排版，非正式案例）

从 Skill 根目录执行。演示在系统临时目录即时生成一份 5 页虚构 PDF，含双栏、三栏、单栏、合并表头、中文、公式编号和纯图像页，文件路径会打印到终端。无需手工准备文档。演示依赖 PyMuPDF。可加 --require-ocr 要求六行扫描文本均匹配预期前缀。

```sh
python3 -B scripts/check_demo.py
```

示意输入为第二页三栏样例，行首标记依次为 p2z0c0r0、p2z0c0r1 等。示意输出中，同一区域先读第一栏的九行，再读第二栏和第三栏。随后出现跨栏标题，再按相同方式读取下半页。第四页合并表头对应的单元格含 row=1、col=2、colspan=2，物理页 4。第五页无可用 OCR 时有明确的未读标记。以上仅演示接口。

在普通环境中，用自己的实际 PDF 路径替换 paper.pdf，使用新的可写目录。下例单独重读第 7 页并将栏分隔线设在 x=299 点。只在已检查该页几何后才手动指定坐标。

```sh
python3 -B scripts/parse.py paper.pdf initial
python3 -B scripts/verify.py initial paper.pdf
python3 -B scripts/parse.py paper.pdf retry7 --first 7 --last 7 --cuts 299
```

- --first 和 --last 均含端点。--cuts 200,400 指定三栏，--cuts "" 强制单栏。不要将同一组坐标套到宽度不同的所有页。
- --ocr auto 在文字过少或异常字形比例较大时尝试识别。always 强制，off 关闭。--ocr-limit 默认 6 页，--seconds 默认 420 秒，均为脚本内软限制。长扫描件需按页分批。--crops 控制额外裁图总数，默认 30。--no-tables 跳过表格候选检测，可用于几何图形密集的页面。
- index.json 记录原文哈希、物理页数、逐页索引、标题候选、异常。reading.md 含可回查的区块注释，属于阅读初稿。pN.json 保存逐行、区块、图像与表格。坐标 [左,上,右,下] 单位为 PDF 点，原点在左上角。PyMuPDF 使用去除页面旋转后的页面，rotation 记录原始值。Poppler 使用其输出页面方向，不直接混合两者的坐标。
- p2-b3 表示第 2 页第 3 个阅读区块，lines 指向同页行号或表格 ID，表格 line_ids 再指向原行。band 从 0 起，column 从 1 起，0 表示跨栏。边缘内容另存 margins。原始行保留分段字体或词坐标。横线表 col_candidate 是估算，格线表行列从 1 起。保留识别过程中的空值，修改另记。打开原页匹配原始坐标可独立复核。
- verify.py 检查源文件摘要、页序、每行唯一归属、表格引用、阅读锚点、裁图和边界。失败请重查相应页和原始文件。检查通过不能证明语义、字符、公式或表头正确。维护时先保留失败页的匿名几何特征，用演示脚本构造相同版式，比较修正前后的次序和原文覆盖。不要将真实论文、密钥或私有数据写入脚本。
