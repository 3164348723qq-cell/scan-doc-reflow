# 构建、纯净交付、可选题库版式、元数据与 QA

所有命令从仓库根目录运行，示例中的 `project/` 指实际项目根目录。1.3.0/1.4.0 契约把工程态与交付态分开：与 HTML/CSS/SVG 耦合的打印编译 Markdown、轻量标题/元数据/`build_binding` 骨架 JSON 与 `print_stage.html` / `sample_print_stage.html` 全部留在 `01_工程/`；`05_最终交付/` 只收打印 PDF 与一份纯净、零样式、完整可读的 `markdown-with-picture/<项目名>.md` + `image/`。`07_网页与知识库准备/` 是网页/知识库数据源，也是 Word 的唯一上游。

> **Word（`.docx`）强制提示规则**：只要用户提出需要 Word（`.docx`），Agent **必须**先明确告知用户：请求 `.docx` 需要先生成 `07_网页与知识库准备/`，且 `07_` 完成后会立即启动 `.docx` 构建。所有其他 `.docx` 生成路线均已移除。

> **1.4.0 交付布局（实战沉淀）**：单本书 `07_网页与知识库准备/` 扁平按类型分组为 `md/`（`chapters/` + `image/`）与 `json/`（`manifest.json` + `structured_content.json` + 可选 `search_index.json`），去掉多余 `<book-slug>/` 包裹层，多本书用 `--subdir <slug>/` 子目录；**不再生成 `full.md`**，全本可读 Markdown 只保留 `05_最终交付/markdown-with-picture/<项目名>.md`；`.docx` 成品统一落盘 `05_最终交付/<项目名>.docx`（技术上仍严格仅从 `07_` 下游构建，请求 `.docx` 前必须先提示并先生成 `07_`）。

## 构建 → 内容审计 → 打包 → 验收

```powershell
python -B -X utf8 skills/scan-doc-reflow/scripts/build_deliverables.py --md "project/01_工程/02_全书/05_排版构建/Notes.md" --svg-dir "project/01_工程/00_共享/svgs" --outdir "project/05_最终交付" --book Notes --author "作者" --subject "讲义" --version v3 --date 2026-12-01 --page-size 16k --qa-out "project/06_归档QA/build_qa.json"
python -B -X utf8 skills/scan-doc-reflow/scripts/audit_deliverables.py --md "project/05_最终交付/markdown-with-picture/Notes.md" --pdf "project/05_最终交付/Notes.pdf" --html "project/01_工程/byproducts/print_stage.html" --out "project/06_归档QA/content_audit.json"
python -B -X utf8 skills/scan-doc-reflow/scripts/package_delivery.py --project project --book Notes --build-qa "project/06_归档QA/build_qa.json" --audit-json "project/06_归档QA/content_audit.json"
python -B -X utf8 skills/scan-doc-reflow/scripts/validate_project.py --project project --stage delivery
```

按 1.3.0 目标契约，构建器把打印 PDF（`<项目名>.pdf` 或适用拼版 PDF）、一份纯净完整 Markdown、写入 `01_工程/byproducts/` 的打印 HTML 中间产物与 `--qa-out` 实测报告分开写出；`package_delivery.py` 才生成 `delivery_manifest.json`、完整 `SHA256SUMS.txt` 和八份 QA 归档。`02_样页审阅/` 同样只交付样页 PDF + 纯净可读样页 Markdown+图片，不生成 `.docx`。`--qa-out` 应保存独立的 `build_qa.json`，供打包器读取并归档为 `format_qa_matrix.json`。打包不会替代内容审计、人工审阅或 OCR。缺少实测证据的阶段保持 `not_run` / `unknown`，不会因为文件存在而转成 `pass`。

### 1.3.0 目标契约与当前脚本兼容状态

当前仓库只更新了规则文档、插件清单与变更记录，以下脚本行为仍是代码迁移后续项，必须如实记录，不能把旧行为写成受支持的 1.3.0 新流程：

- `_metadata.DEFAULT_DELIVERY_FORMATS` 目前仍是 `("pdf", "json", "md")`；`init_project.py` 仍接受 `--include-docx` 与 `--formats`；`package_delivery.py` 与 `validate_project.py` 仍按旧格式集合解析默认交付。
- `build_deliverables.py` 目前仍直接接受 `--formats pdf,docx,json,md` / `--docx-render-qa` 从打印编译源并行导出 DOCX，并且即使未在 `--formats` 请求 `json`，也仍会**无条件**把轻量 `<book>.json` 骨架写到 `outdir`。这些直接打印源 DOCX 参数与导出路径在规则/契约层**已废弃**，后续应改为先由 `07_` 生成，再从 `07_` 下游构建 Word；当前行为仅作为迁移事实保留。
- 当前 `build_deliverables.py` 将输入 Markdown 原样复制到交付包，尚未自动剥离 HTML/CSS/SVG 打印包装生成独立纯净交付稿；把骨架 JSON 迁到 `01_工程/`、默认交付收敛为 PDF + 纯净 Markdown、增加纯净度门禁也都是后续代码实现项。
- `build_defect_workbench.py` 目前仍在候选 PDF 同目录寻找同名 JSON 作为 `build_binding`；1.3.0 契约要求绑定骨架位于 `01_工程/`，不得为兼容旧查询而把骨架泄漏进 `02_样页审阅/` 或 `05_最终交付/`。
- `export_web_ready.py` 已升级为 1.4.0 扁平布局：生成 `md/chapters/*.md`、`md/image/`、`json/manifest.json`、`json/structured_content.json` 与可选 `json/search_index.json`，**不再生成 `full.md`**；`manifest.json` 的 `files` 记录 `../md/chapters`、`../md/image`、`structured_content.json`、`search_index.json` 相对路径，顶层 `downstream_docx` 记录 Word 成品目标 `05_最终交付/<项目名>.docx`。消费 `07_` 的下游 Word 构建入口仍属后续实现项。

| 状态 | 实际含义 |
|---|---|
| `pass` | 本项检查已运行，未发现阻断项或提示 |
| `warn` | 有建议复核的问题，如图注潜在重复、命名或书签歧义；不是完整无提示通过 |
| `fail` | 内容损失、缺图、公式边界、残留渲染标记、表格/写字横线几何失真、已安装渲染器失败等；CLI 返回非零 |
| `degraded` | 能力降级，如下游 Word 流程启用 Office 静默渲染但本机无可用引擎；不等于完成渲染验证 |
| `skipped` | 仅用于某个显式可选子检查被明确跳过；当前旧脚本在跳过 DOCX 时仍可能写入该状态，属于迁移兼容 |
| `not_run` | 该项未执行，例如未请求下游 Word，或 Word 流程未执行渲染复验 |

`unknown` 用于未测量的耗时、OCR 记录或原件疑点资料，不代表 QA 通过。构建汇总优先级为 `fail` → `warn` → `degraded` → `pass`，请同时查看分项。交付验证拒绝失败、无效状态、待办占位、顶层门禁未执行、源件或成品哈希过期，以及 `05_最终交付/` 中的骨架 JSON、打印编译 Markdown、HTML 泄漏（`.docx` 仅允许作为已请求的 `<项目名>.docx` 成品，仍从 `07_` 下游构建）；允许的 `warn` / `degraded` 必须在报告中说明。PDF 表格拓扑项明确为 `not_run`，若用户请求下游 Word，则由 `07_` Word QA 提供逻辑单元格核验；文字审计不能替代看图复核。

## 样页审阅与纯净可读 Markdown

- `02_样页审阅/` 只放样页打印 PDF（适用时可含拼版）、`markdown-with-picture/<项目名>.md` + `image/`、预览、审批与改版记录。样页编译 Markdown 和轻量骨架 JSON 放在 `01_工程/01_样页/05_排版构建/`，`sample_print_stage.html` 放在 `01_工程/byproducts/`；样页期不构建 `.docx`。
- `05_最终交付/markdown-with-picture/<项目名>.md` 是面向人的一份完整大 Markdown：标准 CommonMark/GFM、普通 `$...$` / `$$...$$`、干净正文/原生表格/Callout、相对 `image/` 引用、全角填空横线，且无任何 HTML/CSS/SVG 打印包装、内联样式或脚本杂质。审计器应显式检查该纯净度；出现包装杂质即 `fail`。

## 通用默认与 opt-in 题库 profile

`build_deliverables.py --profile default` 是默认行为，适用于讲义、论文、笔记等。只有 `--profile question-bank` 或显式配置 `"profile":"question-bank"` 才启用以下规则；CLI `--profile default` 可以覆盖配置：

- 题干后的多行 `A.`–`D.`（支持到 H、常见全角标点）和同一行 `A. … B. …` 选项成为打印 HTML 的 `.choice-options` 块（`margin-left: 2em; text-indent: 0`），供 PDF 排版使用；`07_` 的完整结构化 JSON 保留选项标号/内容，下游 Word 使用等价段落缩进（当前旧路径的 `Choice Options` 段落为正文 10.5pt 下左缩进 21pt、首行缩进 0）。紧接题干的单个 A 选项也受支持。
- 罗马数字陈述（`I.` / `II.`、`Ⅰ.` / `Ⅱ.` 等）保持字面编号，打印 HTML `.statement-list`、`07_` 结构化数据与下游 Word 的 `Statement List` 使用相同缩进语义。
- `NN. 【解答】` 等显式标签加粗；`答案：①② AC.`、紧凑答案行 `NN. AC.` / `NN. ① A ② BC.` 支持圈号、多字母与句点。普通 `NN. 正文` 不会因此加粗，代码和公式保持原样。
- 自动运行**仅提示**的重复图注检查，也可在通用模式单独加 `--check-duplicate-captions`。相邻同号图注、图片 alt 图注与紧邻 OCR 图注，或裁片元数据明确含图注时，报告潜在重复；脚本不删除任何图注。

构建、审计两个命令的 `--profile` 分别指定。`audit_deliverables.py --profile question-bank` 额外检查题号连续性和题干／选项／答案配对；`--check-numbering` 可单独开启。`07_` 完整结构化 JSON 与下游 Word 也必须保留同一题库 profile 语义，不能只保存题干而丢弃选项/答案/解析。旧审计参数 `general` / `exercise` 继续兼容，分别对应通用／题库结构检查。

可向构建器和审计器传入 `--figure-meta-json project/figures.json`：

```json
{"figures":[{"path_rel":"image/fig-01.png","embedded_caption":true}]}
```

该文件提供图注包含关系的人工／裁片记录；只有显式启用检查或选择题库 profile 时才参与建议，不构成 OCR 删除依据。

## 元数据、显示日期与诚实徽章

构建器支持 `--author`、`--subject`、`--version`、`--date`、`--subtitle` 和 `--meta-json`。配置为 UTF-8 JSON 对象，CLI 同名字段覆盖配置；未知字段或非字符串值报错。示例：

```json
{
  "author":"作者",
  "subject":"网络讲义",
  "version":"v3",
  "date":"2026-12-01",
  "subtitle":"审阅稿",
  "profile":"default",
  "ocr_route":"local"
}
```

`date` 是显示文本，未指定时留空；不会自动用当前时间填封面。默认 PDF/打印 HTML、`01_工程/` 骨架/QA `meta` 与 `07_` 元数据使用同一套值；仅当用户请求下游 Word 时，DOCX 核心属性再消费 `07_` 元数据（显示日期和徽章同样进入核心属性 comments）。`generated_at` 和阶段时间仍记录实际构建时刻。同样的配置产生一致的封面/元数据文本；这不承诺 PDF/DOCX ZIP 时间戳或文件字节完全可复现。

没有已核验的异源证据时默认徽章为 `待核验`；显式 `ocr_route: local` / `b2` 时为 `仅本地单路待复核`。路由表、模型安装状态、文件哈希通过或本地格式 QA **不能**自动获得异源校验徽章。

`--verification-json project/verification.json`（也可写入 meta-json；相对路径相对该配置文件）读取证据对象，必须同时满足：

```json
{
  "status":"pass",
  "mode":"cross-source",
  "independent":true,
  "primary_engine":"实际主引擎名称",
  "verifier_engine":"实际不同校验引擎名称",
  "book":"Notes",
  "version":"v3",
  "source_md_sha256":"替换为当前干净交付 Markdown 文件的实际 64 位 SHA-256",
  "scope":"document",
  "provenance":"实际校验报告或人工复核记录"
}
```

两引擎名称必须不同；`book`、`version`、Markdown 哈希必须匹配，证据必须记录实际校验范围和出处。`scope: document` 生成 `已通过异源校验`，`scope: sample` 生成 `已通过异源抽检`。脚本验证证据的结构和绑定，实际校验工作及独立性须由记录负责；不推导准确率。例中的哈希占位须替换，不能直接运行。

显式覆盖使用 `--badge "徽章文字" --badge-provenance "审阅记录/原因"`，或在 meta-json 写 `badge` 与 `badge_provenance`。缺少来源说明即报错，覆盖记录保存在 `meta.verification`，不会把未执行的证据检查标成通过。`07_` 只继承与当前干净交付 Markdown 哈希绑定的证据元数据，无匹配绑定时回退为 `待核验`；不得把 `01_工程/` 轻量骨架或路由信息当作异源校验证据。

## 核对台拒绝过期样页和页面缓存

```powershell
python -B -X utf8 skills/scan-doc-reflow/scripts/build_defect_workbench.py --project project --version v3
```

自动检测只接受精确命名的 `05_最终交付/Notes.pdf`，其次是 `02_样页审阅/Notes.pdf`，并核对 `01_工程/` 轻量骨架 JSON 的 `build_binding`：书名、期望版本、PDF 哈希、当前锁源 PDF 路径／字节数／哈希、工程编译稿与项目内干净交付 Markdown 路径/哈希。发现旧版、无绑定或任意其他 PDF 即失败，不会继续偷偷选第一个文件。最终成品在提供期望版本时比较版本；**样页接入必须提供期望版本**，可由 `--version` 指定，也可来自疑点清单 `version` / 项目清单 `book.version`。没有候选时重排侧为 `not_run`；绑定有效的样页会显式记录 `sample: true`，仍需确认它覆盖待复核页。

**当前脚本兼容备注**：现有 `build_defect_workbench.py` 仍查 PDF 同目录同名 JSON 的 `build_binding`。迁移时应让它解析 `01_工程/` 骨架位置；在代码完成前也不得把骨架 JSON 复制进 `02_样页审阅/` 或 `05_最终交付/`，应明确记录这一脚本缺口。

历史材料需要显式接入时，须同时提供 `--reflowed-pdf "project/legacy.pdf" --allow-unverified-reflowed --override-reason "实际人工确认记录"`。该操作记录 `warn`、PDF 哈希和原因，不伪造绑定通过。

原图侧始终核对 `00_原始扫描件/source_manifest.json` 的 `locked_pdf_rel` / `locked_pdf_sha256`。`source_page_cache.json` 记录每张 PNG 的源 PDF 哈希、页码、DPI、图片哈希与可选指针哈希；任何失配都会重新生成。已有 `pointers.source_image_rel` 只有同时提供匹配的 `pointers.source_pdf_sha256`、`pointers.source_image_sha256`、`pointers.source_pdf_page` 时才直接复用，否则从锁定 PDF 重新渲染，避免旧识别分片的页面图片混入新版本。`pdf_page` 必须是一基源 PDF 页码。

## `07_网页与知识库准备/` 与唯一 Word 下游

当用户需要网页/知识库数据，或明确要求 Word 时，在 `07_网页与知识库准备/` 内生成（单本书扁平，多本书用 `--subdir <slug>/`；**无 `full.md`**）：

```text
07_网页与知识库准备/
├─ md/
│  ├─ chapters/*.md                # 唯一章节化 Markdown + prev/next + ../image/ 引用
│  └─ image/                       # 有图时必需，全 ASCII 小写（封面等前置图不得漏迁）；无图不留空目录
└─ json/
   ├─ manifest.json                # 元数据、TOC、chapters、assets、files 路径与 downstream_docx
   ├─ structured_content.json      # 完整结构化数据（规范名）
   └─ search_index.json            # 可选（--include-search-index）
```

- `json/structured_content.json` 必须保存完整章节语义结构、练习/题目、选项、答案与解析（存在时），不能用 `01_工程/` 轻量骨架代替。`json/manifest.json.files` 必须指向 `../md/chapters`、`../md/image`、`structured_content.json`、`search_index.json`，并在顶层 `downstream_docx` 记录 Word 成品目标 `05_最终交付/<项目名>.docx`。
- **Word 只允许从 `07_` 下游生成**：先发送强制提示，再生成完整 `07_`，随后立即消费其 `md/chapters/*.md` + `json/structured_content.json` + 有图时的 `md/image/` 构建 `.docx`，成品落盘 `05_最终交付/<项目名>.docx`。禁止消费 `01_工程/` 打印编译 MD/HTML、样页或默认 PDF 链路。
- 下游 Word 继续使用原生可编辑 OMML、表格与高分辨率图片，并执行 4 级自适应质检：纯 Python Word XML 静态全检（`literal_dollar == 0`、`literal_frac == 0`、`empty_omml_slots == 0`、`raw_callout_tags == 0`、孤立运算符与媒体完整），再依次探测 **Microsoft Word COM → WPS COM → LibreOffice Headless** 静默导出 PDF，复测 `inverted_qmark == 0`、`literal_dollar == 0`。无引擎为 `degraded`，已安装引擎全部失败为 `fail`，未执行渲染为 `not_run`；借用/未知 COM 实例不隐藏或退出。
- `export_web_ready.py` 现已生成 `md/` + `json/`（含 `structured_content.json`、无 `full.md`）；`07_` 下游 Word 入口仍属后续实现项，当前 `build_deliverables.py` 直出 DOCX 的参数/逻辑仅作为迁移兼容参考，不构成 v1.4.0 支持路线。

## 清洗与排版硬规范（1.4.0 实战沉淀，源自 442 页《红宝书》全书重排）

### 裸 LaTeX 残渣扫描（P0）
- `audit_deliverables.scan_latex_residue()` 增加**无反斜杠裸 LaTeX 残渣**扫描并计入 `checks["latex_residue"]`（命中即 `fail`）。至少覆盖 `mathbf`、`textbf`、`textit`、`textrm`、`textsubscript`、`textsuperscript`、`mathrm`、`frac\d{1,2}`、`(?<!ane)cdot`，以及中文/括号邻近的裸 `arrow`。
- 目的：捕捉只查 `\...`/`$` 会漏掉的 `water mathbfvapour`、`vtextsubscript…`、`frac12`、`cdot s cdot s … arrow …` 等残渣；`arrow` 仅在邻近 CJK/括号/逗号时报告，避免误伤英文 `draw an arrow`，`anecdote` 中的 `cdot` 不误报，代码/公式内的 `\mathbf` 已掩膜不重复报告。

### `07_` 跨产物一致性校验（P0）
- `validate_project.audit_web_ready_dir()`（严格错误）与 `validate_web_ready_dir()`（仅错误列表）检查：
  - `md/chapters/*.md` 内所有相对图片引用真实可达（`../image/...`；`01-front.md` 少写 `../` 会被捕获为逃逸/缺失）；
  - `json/manifest.json.files` 的 `chapters_dir` / `image_dir` / `structured_content` / `search_index` 指向的文件/目录存在且不越界；
  - `manifest.book.page_count` 与 `01_工程/00_共享/project_manifest.json` 不一致即为 **page_count 漂移** 错误；`structured_content.json` 的 page_count 也需一致；
  - `md/image/` 中的孤图（未被任何章节引用）列为 **提醒（warnings）**，与严格错误清晰区分。

### 圈号退化归一化 + 词头摘要同步（P0，词汇/工具书）
- 全书扫描并修复 `①–⑩` / `❶–❿` 退化为纯数字（如 `2 adj.`）、误识别（如 `®n.`）及多词性首行缺圈号；词头首行摘要词性必须与正文各词性块一致。
- 硬断言：`plain_digit=0`、`multi_pos_bad=0`、`reg_copy_tm=0`（正文 ®/©/™ 仅允许封面品牌 1 处 ® 上标）。

### 权威音标词典避坑（P0）
- **严禁**使用 `open-dict-data/ipa-dict/en_UK.txt`（eSpeak-NG 偏移重音脏数据，如 `ɹɪlˈaɪəbəl` / `ɐbnˈɔːməl`）。
- 推荐学习型权威英音（BrE）词典，如 `skywind3000/ECDICT` 的 `ecdict.csv` phonetic 字段（MIT 许可）；统一 `'→ˈ`、`,→ˌ`、`:→ː`、`ɹ→r`，并清洗词典条目内嵌反斜杠 `\`（避免 `[fl\lambdad]` 之类 LaTeX 泄露）。

### 多栏/卡片版式校验适配（P0）
- `audit_deliverables.py --layout {single-column,multi-column,card}`：双栏词汇书/卡片版式下，线性正文覆盖与表格 DOM 结构检查降级为 `warn` 并附「verify visually」说明，不再硬报 `fail`；默认 `single-column` 模式保持严格，单栏表格测试不受影响。

### 双栏阅读序与底部通栏格言重组（P2）
- 双栏版式严禁仅用几何 `(y, x)` 排序：应「先整栏上→下，再左→右栏」，避免把单元末尾格言劈成左右两半。
- 全书单元末尾格言按原始 `bbox` 的 `(y, x)` 提取重拼（排除被误标的音标行），跨两栏统一置于该单元末页最底部居中，固定 4 行：英文格言（斜体加粗）→ `(国)作者`（斜体加粗）→ 中文译文 → `——[国]作者`。

### 内联样式边界硬断言（P2）
- `vt.`/`vi.` 等词性缩写不得跨标签劈开（`<em>v</em>…t.` 全书零劈开）；`<strong>word</strong>` 与词尾不得被多余空格切开（如 `hug ging`）；斜体 `example-en` 不得吞掉 `【词组】`/`[口]` 等中文注记的方括号左半边。
- 硬断言：`broken_vt_vi=0`、`part_phrase` 内 `example-en=0`、`example-en` 末尾 `[` 残留=0、`<strong>` 断词空格=0、裸 `**`=0。

### 对称居中页边距校验与坏损索引程序化重建（P2）
- 取消奇偶镜像偏移时，验收 `|L-R|` 对称差（如 L=R=15mm，实测量级 0.3mm）并检查文本倾角 0.0°。
- 坏损原书多栏索引禁止照搬 OCR：直接从清洗后的真实词条 + 重排后 PDF 的真实页码程序化重建（Pass 1 真页码 + 结构化词条），单词左对齐、细点线引导、页码右对齐，长词换行不粘连页码。

### `04_` 与 `source_defects.json` 语义诚实（P2）
- `source_defects.json` 的 `count=0`（items 空）仅表示**未登记原书自身的模糊/涂改/残缺/疑似笔误**，**不代表全书零 OCR 瑕疵**；OCR 误识与清洗修复另记于对应台账，二者不得混淆。

### SoMark / SoPDF 实测避坑（P2）
- 必须 `output_formats=markdown,json`；使用 `zip+markdown` 会报 `code=1105`。
- 安全分片：单片 `<300 页` 且 `<200 MB`（实战 300 dpi JPEG、剥离损坏文字层），每片完成立即落盘并查 `/api/v1/usage`，失败先 `resume`，绝不重复提交已成功分片。

## 四书 408 重排实战沉淀（1.5.0，源自 DS / CO / OS / NET 共 ~1,824 页）

### HTML 表格未解析 `$` 与十六进制转储校验（P0）
- Pandoc 对 Markdown 内的 raw HTML `<table>...</table>` 原样透传，**不解析** `<td>`/`<th>` 中的 LaTeX `$...$`，可能出现 Word 单独转换器报 `literal_dollar == 0` 而 PDF/HTML 实际漏出几十处 `$` 的盲区。`audit_deliverables.py` 现已默认启用 `checks["html_table_dollars"]`（忽略单个价格 `$100` 和转义 `\$`）；修复时将数学变量/幂次改写为 `<em>`/`<sup>` 或转为标准 GFM 表格。
- 抓包 Hex/ASCII 转储表必须按十六进制字节值反核 ASCII 列，常见 OCR 误识为把表格竖线吃成 `$`、把 `0x6f` `o` 或 `0x51` `Q` 误识为 `O`。

### OCR 公式退化、Callout 误包裹与合法 `$` 白名单（P0）
- 组装脚本侧常见根因修复：`\uwave{…}` → `\underline{…}`、花括号失衡 `\overrightarrow` 还原、数组 `\\\hline` 补空格为 `\\ \hline`、`\end{array}\\` 尾随 `\\` 改 `\quad`、紧接数字的 `$\underline{00}$`/`$^{3}$` 改 `<u>`/Unicode 上标、结果数值收进公式内（避免 `$...=$0.0512ms` 触发 StarMath 失败）。
- 若 `$$…$$` 误包裹 `> [!tip]` 等引用块，会导致 `[!tip]` 字面泄漏与异常 `$`，应先剥离非数学/引用块上的 `$$` 定界符并让显示公式 `$$` 独占行。
- 汇编/命令行（如 `int $0x80`）或正文说明字符（如 `立即数前加 “$”`）属合法字面 `$`，应显式登记白名单，避免与未闭合公式混淆。

### 重复斜体图注与 Pandoc 语法撞车（P0）
- `![alt](image/...)` 会被 Pandoc 渲染成 `<figcaption>`，**严禁**在下方再重复输出独立斜体/加粗 `*{caption}*`（四书合计剔除 450+ 处）。`_markdown.duplicate_caption_advisories()` 现已兼容 `*...*`/`**...**`/`_..._` 包裹图注。
- 组装期须还原被转义的答案标号点 `NN\. D` → `NN. D`；将行首 `N) ` 归一化为 `N）`、转义 `(N\)` 与 `\+ ` 防 Pandoc 误建列表；对公式外 `<CRLF>`/`<协议>`/`<邮箱>` 转义 `\<`（否则 DOCX 直接丢弃 raw HTML 尖括号块）；句末标点后紧跟单换行且下行非空时拆分段落；丢弃孤立纯数字 `(5)` 噪声块。

### 矢量 SVG / HTML+CSS 重绘与 Word 栅格化兼容（P1）
- `audit_deliverables.py` 新增 `scan_svg_compatibility()`（`--svg-dir` 可显式指定，且 `--md` 引用本地 `.svg` 时自动触发）：
  - `fail`：非法 XML、禁用标签 `<marker>`（改显式 `<polygon>` 箭头）、`<pattern>`（改显式 `<line>`/`<path>`）、`<script>`；
  - `warn`：全画布不透明白底 `<rect>`、`stroke-dasharray`（PyMuPDF 在部分预览/栅格化中忽略虚线；跨端一致虚线应改显式分段 `<path>`）。
- 避免多 `<tspan>` 嵌套在 `text-anchor="end"`/`"middle"` 中，建议拆分为独立 `<text>` 或带底色药丸框防止重叠/裁边。
- HTML+CSS 简单框图使用 `background: transparent` + `inline-block` + 2× Node CDP 截图 + Alpha 自动裁边，且**必做裁剪宽高 vs 视口上限检查**（逼近视口边缘即疑似截断）。
- **Word `.docx` 禁直接嵌入原始 SVG**：统一经 Chromium CDP 栅格化为 2× PNG 后再嵌入，PDF/HTML 则保留纯矢量 `.svg` + HTML 2× PNG。

### 并行重绘断点协议、工程脚本防坑与收尾瘦身（P2）
- 大规模并行重绘按互不重叠的 `tasks_*.json` → `done_*.json` 分片并维护 `resume_checkpoint.json`，字段名统一使用 `orig_file`（避免混用 `orig_src`）；收尾校验须确认 ID 全覆盖、无重复、XML/HTML 合法且核对源 MD 图注误识（如 `OAM`→`QAM`、`ARO`→`ARQ`、空图注/合并图注）。
- 自定义 `copy_katex` 须短路 `source.resolve() == destination.resolve()`，避免 `shutil.copytree(..., dirs_exist_ok=True)` 抛出 `SameFileError`；Windows `mimetypes` 默认不识别 `.woff2`，`build_deliverables.MIME_MAP` 现已显式补齐 `font/woff2` 与 `font/woff`。
- 自动生成单页 TOC 时，二级标题建议按 `^\d+\.\d+\s+` 过滤以防杂项条目溢出；系列书统一封面建议独立渲染 `@page :first { margin: 0 }` 满版 PDF，再用 PyMuPDF 替换第 0 页。
- 重建脚本必须显式传全 `--out-dir`、`--work-dir`（预先创建）、`--author`、`--subject`、`--date`、`--katex-source`；因 DOCX 构建可能回写旁侧 `format_qa.json` 且打包器会 `rmtree` 重建 `image/`，务必所有成品定稿后再打包。
- 交付后瘦身仅按白名单清理可再生数据（如 `pages_300dpi`/`mb_image_pages`/`chunk*.pdf`/`_docx_work`/`__pycache__`/`print_stage.html`/过期预览图/已解压冗余 zip），**必须保留** `00_原始扫描件/`、`03_云端原始产物_*/` 及共用 `_unified_cover_*.pdf`。
- 重绘发现原书疑似印刷差异时默认忠实按原书保留（不擅改考题数据），并在收尾报告单列说明。

## 分片页码与 BOM / Windows 编码

云端客户端 `parse` / `resume` 的 `--start-page` 指定分片第 1 页对应的全局源页；`--page-map` 支持非连续页面和印刷页标签，优先于偏移。提交时保存映射，resume 默认复用；具体格式与片段组装见仓库 [docs/p1-reliability.md](../../../docs/p1-reliability.md)。它们属于 OCR 页码溯源参数，不是构建器的分页参数。

Markdown、JSON、外部 CSS（含 OCR 客户端页码映射和本地复核清单）使用共享 `utf-8-sig` 读取，兼容有／无 UTF-8 BOM；生成文本写 UTF-8。构建器／校验器／网页导出等控制台统一使用 UTF-8。Pandoc 以 UTF-8 字节传入/解码，浏览器、LibreOffice、PowerShell 子进程明确 UTF-8 解码和替换非法字节；PowerShell COM 命令也设置 `OutputEncoding`，体检脚本同样显式解码。

Windows PowerShell 5.1 的管道和重定向仍由 shell 自己控制。需要通过管道传递中文或重定向 JSON 时先设置编码，优先让 `--qa-out` / `--out` 写文件，避免 `>` 生成 UTF-16 或丢字：

```powershell
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8:replace"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [Console]::OutputEncoding
python -B -X utf8 -m unittest discover -s tests -v
```

cmd.exe：

```bat
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8:replace
python -B -X utf8 -m unittest discover -s tests -v
```

Bash（终端需使用 UTF-8 locale，例如系统已提供的 `C.UTF-8`）：

```bash
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8:replace
python -B -X utf8 -m unittest discover -s tests -v
```

离线测试使用真实 Pandoc/PyMuPDF；浏览器打印、Office COM 和网络边界使用模拟。真实 Office 渲染的视觉结果仍取决于本机字体和引擎。现有测试仍覆盖旧三格式默认与打印源直接 DOCX 路径，需随 1.3.0 代码迁移更新；本次规则更新未修改脚本或测试。
