# 通用知识库与网页开发数据包导出规范（`07_网页与知识库准备/`）

> 本规范为**交付完成后按需触发的可选扩展规范**。常规扫描重排任务默认只产出 `00`–`06` 目录与 `05_最终交付/` 纯净三格式成品（按需可补充 `.docx`，绝不提前建立空的 `07_` 目录）；仅当收工汇报后 Agent 询问、且用户明确表示希望为后续知识库或网页开发做准备时，才运行 `scripts/export_web_ready.py` 按需导出。

---

## 1. 核心设计原则

1. **框架无关、零样式绑定**：数据包内**严禁包含**任何 `.html`、`.css`、主题配色、组件代码或特定前端框架（Astro / VitePress / Docusaurus / Next.js）的专有配置。无论后续选用静态站生成器、Obsidian 还是自研前后端，都可直接消费。
2. **Markdown 为唯一真相源**：导出脚本以 `05_最终交付/markdown-with-picture/<项目名>.md` 与 `image/` 为只读输入源；如后续修改内容，一律回改源 Markdown 再重跑构建与导出，绝不反向改写生成物。
3. **默认位置与可定制性**：默认按需建立在项目根目录下 `07_网页与知识库准备/<book-slug>/`（与 `05_最终交付/` 彻底解耦）；亦支持通过 `--outdir` 直接导出到外部网站仓库的 `content/` 目录。
4. **路径与配图安全**：输出路径不能与源 Markdown、源目录、源 `image/` 或项目根目录重叠，项目内仅允许上述 `07_网页与知识库准备/<book-slug>/` 位置。仅传 `--md` 时默认输出到源 Markdown 所在目录的同级 `web-ready-<slug>/`。所有 Markdown 图片必须存在于源 `image/` 内（支持内联与引用式图片）；缺失或越界时构建失败。导出先在同级临时目录完成，再替换受管理文件，构建失败保留已有数据包与输入；输出 `image/`、`chapters/` 等目录别名会被拒绝。校验器同时检查 `full.md` 与 `chapters/*.md` 的图片能否解析到数据包的 `image/` 文件。

---

## 2. 导出目录结构

```text
07_网页与知识库准备/
└─ <book-slug>/                      # 纯 ASCII 小写字母、数字与连字符（如 data-structures-notes）
   ├─ manifest.json                  # 轻量元数据：book、stats、chapters、树形 toc、含宽高的 assets 与静检告警
   ├─ full.md                        # 完整 Markdown（带标准 YAML Frontmatter + <!-- page:N --> + Callout）
   ├─ chapters/                      # 按一级标题（#）切片的章节 Markdown（自带 prev/next 与 ../image/ 相对引用）
   │  ├─ 01-<chapter-slug>.md
   │  └─ 02-<chapter-slug>.md
   ├─ image/                         # 全 ASCII 小写无空格命名的矢量 SVG / PNG（无插图时不建空目录）
   └─ search_index.json              # 可选（传入 --include-search-index 时生成）：去噪 plain_text 搜索索引
```

> **零冗余原则**：`manifest.json` 仅索引结构与插图尺寸，**不重复嵌套整章全文**；若自研前端需要纯文本搜索，加传 `--include-search-index` 单独输出 `search_index.json`，避免主索引膨胀。

---

## 3. Markdown 语义与渲染契约（同时兼容 PDF/Word 与 Web）

### 3.1 YAML Frontmatter
- `full.md` 头部自动写入通用字段：`slug`、`title`、`subject`、`tags`、`source_type`、`page_count`、`verified_badge`、`updated_at`。
- `chapters/*.md` 头部写入轻量导航字段：`id`、`order`、`title`、`book_slug`、`page_range`、`prev`、`next`。
- 输入 Markdown / 项目 JSON 接受 UTF-8 BOM，完整剥离已有 YAML frontmatter 后生成新头部。`verified_badge` 只继承与当前交付 Markdown 哈希绑定的同名成品 JSON `meta.badge`，否则为 `待核验`；不从路由清单推断已完成异源校验。构建器元数据／证据参数与 PowerShell、cmd、Bash 编码设置见 [build-and-qa.md](build-and-qa.md)。

### 3.2 通用语义 Callout 块（GitHub / Obsidian 标准语法）
在源 Markdown 中可按需使用以下标准 Callout 语法，方便未来网页端做配色卡片与“点击展开解答”：

| 语法 | 含义 | PDF / Word 导出自动处理（零英文标签残留） |
|---|---|---|
| `> [!definition] 标题` | 定义 | PDF 渲染为蓝色边栏「**【定义】标题**」卡片；Word 转为标准中文引用块 |
| `> [!theorem] 标题` | 定理 / 核心结论 | PDF 渲染为靛蓝色边栏「**【定理 / 核心结论】标题**」卡片 |
| `> [!example] 标题` | 例题 | PDF 渲染为琥珀色边栏「**【例题】标题**」卡片 |
| `> [!solution] 标题` | 解答 / 证明（网页端可默认折叠） | PDF 渲染为绿色边栏「**【解答】标题**」卡片 |
| `> [!warning] 标题` | 易错辨析 / 疑点说明 | PDF 渲染为橙色边栏「**【易错辨析】标题**」卡片 |
| `> [!note]` / `> [!tip]` | 补充说明 / 小提示 | PDF 渲染为灰/青色边栏中文卡片 |

> **避坑约定**：Callout 块内放文字、列表与公式推导最稳妥；大张复杂 Markdown 表格请放在正文顶层，不要嵌套在 `>` 引用块内。

### 3.3 填空题短横线规范
- 源 Markdown 中填空横线统一使用 **连续全角下划线 `＿＿＿＿＿＿`**（`U+FF3F`），杜绝任意 Markdown/Web 解析器将成对 `____` 误识别为粗体 `<strong>` 吞掉横线；
- `build_deliverables.py` 导出 PDF 时会自动渲染为平滑实心出版横线，导出 Word 时保持连续底线不失真。

### 3.4 KaTeX / `remark-math` 严格公式边界与页码锚点
- **行内公式**：`$...$` 内侧紧贴内容，**严禁留空格**（写 `$x + 1$`，禁止 `$ x + 1 $`）；`export_web_ready.py` 保留公式原文并在清单中报告边界问题，修正须回到源 Markdown。
- **独立公式**：`$$` 须**单独占一行**且上下空行。
- **机器可读页码锚点**：导出时自动在 `〔原书/原笔记 p.N〕` 上方补全标准 HTML 注释 `<!-- page:N -->`，便于前端做“页码显示开关”或原图弹窗联动。

### 3.5 静态图片与 SVG 暗黑模式友好规范
- **全 ASCII 小写命名**：`export_web_ready.py` 自动将 `image/` 下含中文、大写或空格的插图文件名规范化为纯 ASCII 小写连字符格式（如 `fig-001.svg`），并同步改写 `full.md` 与 `chapters/*.md` 引用。
- **SVG 暗黑模式兼容**：矢量重绘 SVG 须带完整 `viewBox`，**避免写死覆盖全画布的纯白不透明 `<rect>` 背景**；导出器会自动提取所有 SVG/PNG 的 `width` / `height` 写入 `manifest.json -> assets`（防网页加载 CLS 抖动），并在检测到缺失 `viewBox` 或全画布纯白底框时给出明确告警。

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
