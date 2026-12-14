---
name: scan-doc-reflow
description: >-
  Reflow scanned PDFs (textbooks, lecture notes, papers, problem sets) and
  grouped clear handwritten note images into print-ready PDF, structured JSON,
  and Markdown+image source by default (with opt-in Word .docx and
  framework-agnostic web/knowledge-base bundle export). Supports Cloud Route A
  (cloud OCR + targeted local cross-verification) and Local-OCR Route B (B1
  dual-model serial or B2 single model, zero cloud OCR dependency), with 10%
  sample-first layout gating, HTML+CSS mindmap/SVG illustration handling,
  fill-in-the-blank underline protection, cross-page table audits, semantic
  callouts, GoTo sentinel bookmarks, and dual-pane HTML defect review
  workbench. Use whenever the user asks to OCR, clean, typeset, or reflow
  scanned PDFs or study note image folders, or to set up a local/cloud OCR
  reflow workflow. Do not use for plain text editing of born-digital docs that
  do not need OCR, or for unauthorized copyrighted distribution.
---

# Scan Doc Reflow

本技能用于将扫描版 PDF 或成组清晰学习笔记图片，默认高质量重排为 **阅读打印 PDF、结构化 JSON 与 Markdown+image 工程源** 三种纯净成品；可在初始化或收工阶段按用户确认可选补充原生公式可编辑 Word（`.docx`）及交付后通用网页/知识库数据包（`07_网页与知识库准备/`）。

---

## 首次运行兜底检查（严禁改写本文件）

开始处理前，先检查外部本机用户配置文件（如 `~/.config/scan-doc-reflow/profile.json`）是否存在且 `onboarding_completed == true`。
- 若**尚未完成首次引导**：读取 [references/onboarding.md](./references/onboarding.md) 按引导分支完成硬件评估、本地/云端路线配置与自检，并将状态写入外部 `profile.json`（**绝不修改 `SKILL.md` 本体**）。
- 若**已完成首次引导**：直接跳过开场介绍，进入下方路由与黄金执行时序。

---

## 快速路由表（按需渐进加载）

| 当前阶段 / 用户诉求 | 必读参考文档 | 调用脚本 |
|---|---|---|
| 首次启用、硬件评估、安装本地/云端 OCR | [references/onboarding.md](./references/onboarding.md) | [scripts/preflight.py](./scripts/preflight.py) |
| 初始化目录、原件锁源、归档与命名规范 | [references/folder-spec.md](./references/folder-spec.md) | [scripts/init_project.py](./scripts/init_project.py) · [scripts/validate_project.py](./scripts/validate_project.py) |
| 走 **云端 A 路线**（云端主力 + 本地重点校验 / 低配降级） | [references/route-a-cloud.md](./references/route-a-cloud.md) | [scripts/paddleocr_client.py](./scripts/paddleocr_client.py) · [scripts/local_verify_ocr.py](./scripts/local_verify_ocr.py) |
| 走 **纯本地 OCR B 路线**（不依赖云端 OCR：B1 串行 / B2 单模型） | [references/route-b-local.md](./references/route-b-local.md) | [scripts/paddleocr_vl_local.py](./scripts/paddleocr_vl_local.py) · [scripts/local_verify_ocr.py](./scripts/local_verify_ocr.py) |
| 交付构建（默认三格式 / 可选 DOCX）、profile、QA 与打包 | [references/build-and-qa.md](./references/build-and-qa.md) | [scripts/build_deliverables.py](./scripts/build_deliverables.py) · [scripts/render_html_mindmap.py](./scripts/render_html_mindmap.py) · [scripts/audit_deliverables.py](./scripts/audit_deliverables.py) · [scripts/package_delivery.py](./scripts/package_delivery.py) |
| 生成 `04_原书疑点核对` 双页 HTML 核对台或处理批注回填 | [references/folder-spec.md](./references/folder-spec.md) | [scripts/build_defect_workbench.py](./scripts/build_defect_workbench.py) |
| 交付后按需导出 `07_网页与知识库准备/` 通用数据包 | [references/web-export-spec.md](./references/web-export-spec.md) | [scripts/export_web_ready.py](./scripts/export_web_ready.py) |

---

## 不可颠倒的黄金执行时序（云端 A / 纯本地 B 统一）

1. **步骤 0 — 体检、锁源与动态样页数决策（用户决策 ①）**
   - 原 PDF / 原图留在原位不动；通过 `init_project.py` 复制锁存至 `00_原始扫描件/` 并核对 SHA-256（图片文件夹按自然顺序排好并经用户确认顺序、修正 EXIF 方向、无损封装为基准 PDF）。
   - 若 PDF 自带文字层，参考 `source_manifest.json -> text_layer_audit` 启发式诊断并抽查 3–5 页看图逐字核对，发现漏字或公式错位立即弃用文字层。
   - 建立 `01_工程/00_共享/book_map.json`，并按 **待识别总页数 × 10%** 明确报出建议样页数请用户决策（用户有指定页数或特定难页要求完全照办）。
2. **步骤 1 — 极速先出样页定版型（`02_样页审阅/`，用户决策 ②）**
   - **绝不先跑全量识别，样页期不建全书疑点核对台**。仅对刚敲定的约 10% 样页运行识别与默认三格式构建（如用户需要 `.docx` 再附加 `--formats pdf,docx,json,md`；打印中间 HTML 落盘至 `01_工程/byproducts/sample_print_stage.html`），第一时间交付样页供用户**定版型、提前交代避坑注意事项**（并在 B1 下顺带敲定全量主副策略）。
   - 如需调整，旧样页快照归档至 `改版记录/vN_说明/`；**未经用户明确回复「通过审批」，严禁启动全量识别**。
3. **步骤 2 — 全量识别与精准异源校验（复用样页缓存）**
   - **云端 A 路线**：常规高清无损拆片、重度脏扫描增强直打分片（水印压字严禁硬擦），串行提交、断网优先 `resume`，合并归档至 `03_云端原始产物_from-{平台名}/`（同时落盘 `normalized_blocks.jsonl` 与跨页表格候选 `cross_page_table_candidates.json`）。
   - **纯本地 B 路线**：严禁建立任何云端目录；按需做页眉日期格掩膜防伪表格，落盘前启用机械拦截与 `repetition_penalty` 防复读单次重试；8 GB 显卡严守串行启停释放显存。
   - **精准狙击、不做无脑全量复跑**：高精度轻量本地 OCR 仅复核机械报错页、公式/表格密集页、疑似漏段页、污损手写页与固定比例随机抽检页（低配降级或 B2 单模型跳过此步并必标「未经异源校验」）。
   - **三层裁决与填空横线防漏检**：脚本机械拦截淘汰复读/截断候选 →（可选）视觉评分器排序预筛 → 多模态 Agent 看高清原图直修字迹清晰的普通 OCR 误识（可配合 `_layout_utils.py` 像素级扫描填空横线位置并区分表格竖线边框，源文件独立作答线统一写作全角底线 `＿＿＿＿＿＿`）；**原件自身模糊、遮挡、涂改或疑似笔误严禁私自猜写**，统一登记至单一真相源 `06_归档QA/source_defects.json`。
4. **步骤 3 — 全书重排初稿与一次性集中疑点核对（`04_原书疑点核对/`，用户决策 ③）**
   - 思维导图与概念图优先用 `render_html_mindmap.py`（HTML+CSS 导出透明边框裁剪 PNG + `<!-- mindmap-text: ... -->` 语义注释），或用无纯白全画布底框的矢量 SVG / 高清原图裁切存放至 `markdown-with-picture/image/`（优先纯 ASCII 小写文件名，禁止建 `assets/`）；表格统一为原生表格或跨页规范 HTML 表格（大表格放正文顶层，不嵌套于引用块内）；定义/定理/例题/解答/易错点可使用 GitHub/Obsidian 标准语义 Callout（`> [!definition]` / `[!theorem]` / `[!example]` / `[!solution]` / `[!warning]`）。
   - 全书初稿生成后，如存在原件自身疑点，运行 `build_defect_workbench.py`（自动读取 `book_map.json` 解析前言/目录/正文独立页码映射）一次性生成双页对照 HTML 核对台（无原件疑点则跳过）；收到用户批处理反馈后，先二次核验红圈局部裁片防误读，再按锚点批量回填修正。
5. **步骤 4 — 纯净三格式交付（可选 DOCX）、几何门禁、透明收工汇报与后续询问（`05_最终交付/` + `06_归档QA/`）**
   - 用 `build_deliverables.py --qa-out <项目>/06_归档QA/build_qa.json`（默认输出 `PDF` / `JSON` / `Markdown+image`，支持 `--page-size 16k/a4`、`--theme-css`、`--cover-title`；需要 Word 时显式传 `--formats pdf,docx,json,md --docx-render-qa`）生成成品及实测报告；打印中间 HTML 写入 `01_工程/byproducts/print_stage.html`。随后运行 `audit_deliverables.py --html <项目>/01_工程/byproducts/print_stage.html --out <项目>/06_归档QA/content_audit.json`（核验正文顺序、HTML/PDF 表格几何、写字横线与页面版面完整性），再由 `package_delivery.py` 生成 `delivery_manifest.json`、全覆盖 `SHA256SUMS.txt` 与 QA 归档，最后 `validate_project.py --stage delivery --project <项目>` 复验。完整可执行命令见 [构建与 QA](./references/build-and-qa.md)。
   - **可选 DOCX 4 级自适应质检**：仅在启用 `.docx` 时运行静态 XML 全检与 **Microsoft Word COM → WPS COM → LibreOffice Headless** 静默导出复测；未启用 `.docx` 时 `build_qa.json` 诚实记录 `docx.status == "skipped"`。
   - **透明收工汇报必报项**：
     1. 成品路径、渲染与几何门禁实测结果及诚实校验标注（未经独立人工盲评，绝不宣称具体准确率百分比）；
     2. **本次实际有效总耗时（严格排除人工等待）及各阶段耗时拆分**；
     3. **云端 OCR 额度已用与实时剩余**（**仅云端 A 路线汇报；纯本地 B 路线绝不提及云端额度**）；
     4. **本次扫描 Agent Token 消耗统计（换算为「亿」计数单位展示）**；
     5. **收工末尾主动询问**：向用户询问「1）是否需要顺手补充导出 Word（`.docx`）版本？2）是否需要导出框架无关、零样式绑定的通用知识库/网页数据包（`07_网页与知识库准备/<book-slug>/`）？」——仅在用户明确需要时再执行（未同意前绝不预建 `07_` 目录）。

---

## 核心安全与合规铁律

1. **Markdown 唯一真相源与单向构建铁律**：**严禁 Agent 直接手工修改 `01_工程/byproducts/print_stage.html`**；任何文字、公式、表格修改一律回改源 Markdown，任何字号、页边距、配色等打印版式调整一律修改独立 `--print-css` 模板，随后重新运行 `build_deliverables.py` 单向重建全部成品。
2. **密钥绝不入聊、不入库**：云端 API Key 只通过环境变量或项目外密钥目录静默读取（`utf-8-sig`），绝不打印到终端、日志、清单或聊天窗口。
3. **官方原版与防撞端口**：本地轻量 OCR 优先官方原版 BF16 推理服务，禁止用易致公式失真的非官方量化 GGUF/Ollama 替代；连接前必须核对 `/v1/models` 并拦截 Ollama 端口碰撞。
4. **相对路径与目录洁癖**：清单使用正斜杠相对路径，并遵循其明确的基准（源件／项目清单相对项目根，构建 QA 绑定相对 QA 文件父目录，交付清单相对交付目录）；所有中间质检产物（含 `print_stage.html`）统一放 `01_工程/byproducts/`，绝不在项目目录外散落临时目录。
5. **安装前透明告知**：若需协助用户下载安装本地 OCR 模型，动工前必先说明模型名、磁盘体积、目标目录与依赖；安装失败时提供手动命令并附「如果你需要我帮助你重试一次也可以」。

## 通用默认、元数据与证据边界

- 默认 `--profile default` 保持通用；只有 `--profile question-bank` 或显式 meta-json 配置才启用选项缩进、罗马数字陈述、明确答案／解答标签加粗和重复图注提示。审计器的题号检查也须单独 opt-in；提示图注疑似重复不代表允许直接删除。
- `--author` / `--subject` / `--version` / `--date` / `--meta-json` 统一封面与文档属性；`date` 是稳定显示文本，`generated_at` 是实际构建时间，两者分开。CLI 字段覆盖配置，不能把当前日期作为未配置封面的隐式变化来源。
- 无异源证据时默认 `待核验`，显式本地单路配置为 `仅本地单路待复核`。只有绑定当前源 Markdown、书名、版本且通过的独立引擎证据 `--verification-json` 才可自动获得异源校验／抽检徽章；手动 `--badge` 必须附 `--badge-provenance` 并保留覆盖来源。模型已安装、路由清单或格式 QA 不能替代校验。
- QA 状态使用 `pass` / `warn` / `fail` / `degraded` / `not_run`；原始资料未知可标 `unknown`。缺图、内容／公式损失和已安装渲染器失败阻断；无渲染能力或未执行的检查必须如实披露。打包不会自动补齐未执行的内容／视觉审阅。
- 核对台自动 PDF 必须通过当前成品 JSON 的源件／版本／文件哈希绑定；旧样页和任意首个 PDF 不得静默接入。历史 PDF 覆盖需 `--reflowed-pdf`、`--allow-unverified-reflowed` 和 `--override-reason`。旧原图缓存也必须核验源 PDF、页码、DPI 和图片哈希，失配重渲染。
- `--start-page` / `--page-map` 是 OCR 分片到一基全局源 PDF 页码的映射参数，parse 提交保存、resume 默认复用。不要把分片局部页码直接用于疑点 `pdf_page`。
- 用户 Markdown / JSON / CSS 兼容 UTF-8 BOM，输出 UTF-8；Windows PowerShell / cmd / Bash 的终端及重定向编码设置见 [构建与 QA](./references/build-and-qa.md#分片页码与-bom--windows-编码)，QA 优先使用 `--qa-out` 文件而非 shell 重定向。
