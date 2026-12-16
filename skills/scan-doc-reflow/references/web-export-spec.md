# 通用知识库、网页与 Word 上游数据包规范（`07_网页与知识库准备/`）

> 本规范定义“网页/知识库数据包 + Word 唯一上游”。常规扫描重排默认只产出 `00`–`06`，其中 `05_最终交付/` 仅含打印 PDF 与一份纯净可读 Markdown+图片；默认**不预建** `07_`。网页/知识库数据在用户明确需要时按需生成；Word（`.docx`）只允许从 `07_` 下游生成，不得从 `01_工程/` 打印编译源、`02_样页审阅/` 或默认 PDF 构建直出。

> **Word（`.docx`）强制提示规则**：只要用户提出需要 Word（`.docx`），Agent **必须**先明确告知用户：请求 `.docx` 需要先生成 `07_网页与知识库准备/`，且 `07_` 完成后会立即启动 `.docx` 构建。所有其他 `.docx` 生成路线均已移除。

---

## 1. 核心设计原则

1. **框架无关、零样式绑定**：数据包内**严禁包含**任何 `.html`、`.css`、主题配色、组件代码或特定前端框架（Astro / VitePress / Docusaurus / Next.js）的专有配置。无论后续选用静态站生成器、Obsidian 还是自研前后端，都可直接消费。
2. **只消费干净交付稿与完整结构化内容**：`07_` 以 `05_最终交付/markdown-with-picture/<项目名>.md`、`image/` 以及完整题目/答案数据为只读输入。禁止消费 `01_工程/` 的 HTML/CSS/SVG 耦合打印编译 Markdown、骨架 JSON 或 `print_stage.html`。内容修改一律回改 `01_工程/` 编译源并重建干净交付稿后重新导出，绝不反向改写 `07_`。
3. **数据完整而非轻量骨架**：`07_` 必须包含完整 `structured_content.json`（等价约定别名 `<book-slug>.json`），保留完整章节、练习/题目、选项、答案与解析（存在时）；它不是 `01_工程/` 的轻量标题/元数据/`build_binding` JSON。
4. **Word 唯一上游**：用户要求 Word 时必须先生成 `07_`，其完成后立即构建 `.docx`。Word 仅消费 `07_` 的 `chapters/*.md`、完整结构化 JSON 与 `image/`，并执行原生 OMML 公式与 4 级 Word QA；不得复用打印源码、打印 HTML 或 PDF 管线重跑 Pandoc。
5. **默认位置与可定制性**：默认建立在项目根目录下 `07_网页与知识库准备/<book-slug>/`；网页/知识库导出亦支持通过 `--outdir` 直接输出到外部站点 `content/` 目录。用户请求 Word 时，下游 `.docx` 保留在 `07_网页与知识库准备/<book-slug>/` 下游区域（如 `<项目名>.docx`），绝不进入 `02_样页审阅/` 或默认 `05_最终交付/`。
6. **路径与配图安全**：输出路径不能与源 Markdown、源目录、源 `image/` 或项目根目录重叠，项目内仅允许上述 `07_网页与知识库准备/<book-slug>/` 位置。仅传 `--md` 时默认输出到源 Markdown 所在目录的同级 `web-ready-<slug>/`。所有 Markdown 图片必须存在于源 `image/` 内（支持内联与引用式图片）；缺失或越界时导出失败。导出先在同级临时目录完成，再替换受管理文件，失败时保留已有数据包与输入；输出 `image/`、`chapters/` 等目录别名会被拒绝。校验器同时检查 `full.md` 与 `chapters/*.md` 的图片能否解析到数据包的 `image/` 文件。

---

## 2. 导出目录结构

```text
07_网页与知识库准备/
└─ <book-slug>/                      # 纯 ASCII 小写字母、数字与连字符（如 data-structures-notes）
   ├─ manifest.json                  # 图书元数据、stats、chapters、树形 TOC、assets、files 路径与静检告警
   ├─ full.md                        # 完整纯净 Markdown（YAML Frontmatter + <!-- page:N --> 锚点 + Callout）
   ├─ chapters/                      # 章节/单元切分 Markdown（YAML prev/next + ../image/ 相对引用）
   │  ├─ 01-<chapter-slug>.md
   │  └─ 02-<chapter-slug>.md
   ├─ structured_content.json        # 完整结构化数据（规范名；或等价 <book-slug>.json，路径写入 manifest.files）
   ├─ image/                         # 有图时必需：全 ASCII 小写无空格 SVG / PNG；无图时不留空目录
   ├─ search_index.json              # 可选（--include-search-index）：去噪 plain_text 搜索索引
   └─ <项目名>.docx                  # 仅用户请求 Word 时生成；只位于 07_ 下游，不是零样式源文件
```

- **规范文件名**：结构化内容首选 `structured_content.json`；如需兼容生态亦可用等价名 `<book-slug>.json`，但单次导出只能存在其一，且必须在 `manifest.json -> files` 记录实际相对路径。
- **职责分离**：`manifest.json` 仅索引元数据、TOC、章节、资产与实际文件名，不重复嵌套整章全文；完整正文/题目/选项/答案/解析由 `structured_content.json` 承载；如自研前端需要纯文本搜索，再加传 `--include-search-index` 输出 `search_index.json`。

---

## 3. 纯净 Markdown 与完整结构化数据契约（Web / 知识库 / Word 共用）

### 3.0 纯净 Markdown 分层
- `full.md` 与 `chapters/*.md` 必须使用标准 CommonMark/GFM、普通 `$...$` / `$$...$$` 数学定界符、干净正文/原生表格/Callout，**不含任何 HTML/CSS/SVG 打印包装、`<style>`/`<script>`、内联样式或布局容器**。
- `full.md` 带标准 YAML Frontmatter 与 `<!-- page:N -->` 页码锚点；`chapters/*.md` 按章节或教学单元切分，带 `prev` / `next` 导航并通过 `../image/` 相对路径引用图片。`chapters/*.md` 是下游 Word 的正文输入，无需再从打印 HTML 反解析版式。

### 3.0.1 完整结构化内容 JSON
`structured_content.json`（或 `<book-slug>.json`）至少保留：
- 图书元数据与稳定 section/heading ID、层级、标题、页面锚点；
- 完整章节正文/语义块、表格、公式、Callout 与图片引用；
- 源文档存在练习/题目时的题号、题型、题干、选项（含标号）、答案、解析/解答与来源页码；
- 题目输入源缺失的答案或解析不得臆造，应明确留空或标注来源缺失。

该文件用于知识库检索、题库应用与下游 Word 重建，不能退化为仅含标题列表、计数或 `build_binding` 的轻量骨架。

### 3.1 YAML Frontmatter
- `full.md` 头部自动写入通用字段：`slug`、`title`、`subject`、`tags`、`source_type`、`page_count`、`verified_badge`、`updated_at`。
- `chapters/*.md` 头部写入轻量导航字段：`id`、`order`、`title`、`book_slug`、`page_range`、`prev`、`next`。
- 干净交付 Markdown / 项目元数据 JSON 输入接受 UTF-8 BOM，完整剥离已有 YAML frontmatter 后生成新头部。`verified_badge` 只继承与当前干净交付 Markdown 哈希绑定的证据元数据，否则为 `待核验`；不从路由清单或骨架存在事实推断已完成异源校验。元数据／证据参数与 PowerShell、cmd、Bash 编码设置见 [build-and-qa.md](build-and-qa.md)。

### 3.2 通用语义 Callout 块（GitHub / Obsidian 标准语法）
在干净交付 Markdown 中可按需使用以下标准 Callout 语法，方便未来网页端做配色卡片与“点击展开解答”：

| 语法 | 含义 | PDF 与 07 下游 Word 自动处理（零英文标签残留） |
|---|---|---|
| `> [!definition] 标题` | 定义 | PDF 渲染为蓝色边栏「**【定义】标题**」卡片；Word 转为标准中文引用块 |
| `> [!theorem] 标题` | 定理 / 核心结论 | PDF 渲染为靛蓝色边栏「**【定理 / 核心结论】标题**」卡片 |
| `> [!example] 标题` | 例题 | PDF 渲染为琥珀色边栏「**【例题】标题**」卡片 |
| `> [!solution] 标题` | 解答 / 证明（网页端可默认折叠） | PDF 渲染为绿色边栏「**【解答】标题**」卡片 |
| `> [!warning] 标题` | 易错辨析 / 疑点说明 | PDF 渲染为橙色边栏「**【易错辨析】标题**」卡片 |
| `> [!note]` / `> [!tip]` | 补充说明 / 小提示 | PDF 渲染为灰/青色边栏中文卡片 |

> **避坑约定**：Callout 块内放文字、列表与公式推导最稳妥；大张复杂 Markdown 表格请放在正文顶层，不要嵌套在 `>` 引用块内。

### 3.3 填空题短横线规范
- 干净交付 Markdown 中填空横线统一使用 **连续全角下划线 `＿＿＿＿＿＿`**（`U+FF3F`），杜绝任意 Markdown/Web 解析器将成对 `____` 误识别为粗体 `<strong>` 吞掉横线；
- PDF 端自动渲染为平滑实心出版横线；`07_` 下游 Word 消费同一全角底线并保持连续底线不失真。

### 3.4 KaTeX / `remark-math` 严格公式边界与页码锚点
- **行内公式**：普通 `$...$` 内侧紧贴内容，**严禁留空格**（写 `$x + 1$`，禁止 `$ x + 1 $`）；`export_web_ready.py` 保留公式原文并在清单中报告边界问题，修正须回改工程编译源后重建干净交付 Markdown。
- **独立公式**：`$$` 须**单独占一行**且上下空行。
- **机器可读页码锚点**：导出时自动在 `〔原书/原笔记 p.N〕` 上方补全标准 HTML 注释 `<!-- page:N -->`，便于前端做“页码显示开关”或原图弹窗联动。

### 3.5 静态图片与 SVG 暗黑模式友好规范
- **全 ASCII 小写命名**：`image/` 下插图文件名必须规范为纯 ASCII 小写连字符格式（如 `fig-001.svg`），并同步改写 `full.md` 与 `chapters/*.md` 引用；Word 同样只消费这套 `07_` 图片资产。无插图时不保留空 `image/`。
- **SVG 暗黑模式兼容**：矢量重绘 SVG 须带完整 `viewBox`，**避免写死覆盖全画布的纯白不透明 `<rect>` 背景**；资产索引记录所有 SVG/PNG 的 `width` / `height`（防网页加载 CLS 抖动），并在检测到缺失 `viewBox` 或全画布纯白底框时给出明确告警。

---

## 4. 常用调用命令

```bash
# 默认导出到 <项目目录>/07_网页与知识库准备/<book-slug>/
python skills/scan-doc-reflow/scripts/export_web_ready.py \
  --project "<项目目录>" \
  --slug "data-structures-notes" \
  --subject "计算机基础" \
  --tags "数据结构,手写笔记"

# 需要为自研前端附带纯文本搜索索引，或直接导出到外部站点仓库：
python skills/scan-doc-reflow/scripts/export_web_ready.py \
  --project "<项目目录>" \
  --slug "data-structures-notes" \
  --include-search-index \
  --outdir "/path/to/my-site/content/books/data-structures-notes"
```

现有 `export_web_ready.py` 已生成 `manifest.json`、`full.md`、章节 Markdown、图片与可选搜索索引；完整 `structured_content.json` 的生成以及消费 `07_` 的下游 Word 构建属于 1.3.0 代码迁移后续项。当前脚本行为与迁移缺口如实记录在 [build-and-qa.md](build-and-qa.md) 和 [p1-reliability.md](../../../docs/p1-reliability.md)，不得以复制 `01_工程/` 骨架 JSON 冒充完整结构化内容。
