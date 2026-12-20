# Scan Doc Reflow · 扫描文档与笔记纯净重排 Skill

将 **扫描版 PDF（教材、讲义、论文、题库）** 或 **成组清晰手写笔记图片**，一键重排为 **阅读打印 PDF（默认 16 开/A4）与一份纯净、零样式、可直接阅读的完整 Markdown+图片包** 的开源 Agent Skill（支持作为 Antigravity Plugin 安装）。

打印编译 Markdown、轻量骨架 JSON 与打印 HTML 全部留在 `01_工程/`；`05_最终交付/` 只收阅读与打印成品。`07_网页与知识库准备/` 是框架无关、零样式的网页/知识库数据包，也是生成可编辑 Word（`.docx`）的**唯一**上游来源。

> **Word（`.docx`）强制提示规则**：只要用户提出需要 Word（`.docx`），Agent **必须**先明确告知用户：请求 `.docx` 需要先生成 `07_网页与知识库准备/`，且 `07_` 完成后会立即启动 `.docx` 构建。所有其他 `.docx` 生成路线均已移除。

> **核心优势一览**
> - **双路线自由切换**：支持 **云端路线 A**（云端主力 + 本地重点校验）与 **纯本地 OCR 路线 B**（不依赖任何云端 OCR 平台，支持 8 GB 显卡双模型串行异源校验或单模型轻量化运行）。
> - **10% 样页先行定版**：绝不盲跑整书烧额度——先按待识别页数 × 10% 报出样页方案，几分钟出齐 **样页 PDF + 纯净样页 Markdown+图片** 供你定版型、提前排雷，**通过审批后再跑全量**；样页期不生成 `.docx`。
> - **出版级 PDF 与纯净可读 Markdown 分层**：HTML/CSS/SVG 耦合的排版编译稿与轻量骨架 JSON 严格留在 `01_工程/`，打印 HTML 退回 `01_工程/byproducts/`；交付端只保留一份标准 CommonMark/GFM、普通 `$` 数学定界符、无任何打印包装杂质的完整可读 Markdown。PDF 支持 GoTo 哨兵精确书签、跨页表格表头重复与几何审计、填空题短横线双层防丢、HTML/CSS 思维导图转高清 PNG 与语义 Callout。
> - **Word 仅走 `07_` 下游**：需要 `.docx` 时先生成 `07_网页与知识库准备/`，再仅消费其中的章节化纯净 Markdown、完整结构化 JSON 与图片构建原生 OMML 公式 Word，并启用 **4 级自适应 DOCX 质检**；避免从打印编译源重复读取与重跑 Pandoc 的 Token 返工。
> - **双页红圈疑点核对台**：原件模糊、涂改或疑似笔误绝不私自猜写，全书初稿后一次性生成 **原图 × 重排 PDF 双页对照 HTML 核对台**，支持跨页独立红圈批注、键盘快捷键、自动存档与一键批处理回填。
> - **按需衔接知识库、网页开发与 Word**：`07_网页与知识库准备/`（单书扁平按类型分为 `md/chapters`+`md/image` 与 `json/manifest`+`json/structured_content`+可选 `search_index`，多书用 `--subdir`，无 `full.md`）适配 Astro / VitePress / Obsidian / 自研前端，并作为 Word 的唯一数据源。
> - **极轻零重型依赖**：仅需 Python + 5 个轻量 pip 包（含 `pypandoc-binary` 开箱自带 Pandoc）+ 系统自带 Edge/Chrome；**不需要** TeX Live、Node.js、Docker、WSL2 或 Ollama。

---

## 工作流鸟瞰

```mermaid
flowchart LR
    In(["扫描 PDF / 图片文件夹"]) --> Lock["① 锁源体检 + 定 10% 样页数"]
    Lock --> Route{"② 选择路线"}
    Route -->|"云端 A 路线"| A["云端主力 + 本地重点校验"]
    Route -->|"纯本地 B 路线"| B["纯本地双模型串行 / 单模型"]
    A --> Sample["③ 样页定版：PDF + 纯净可读 Markdown"]
    B --> Sample
    Sample -->|"审批通过"| Full["④ 全量识别 + 精准校验"]
    Full --> Check["⑤ 导图重绘 + 双页核对台清疑点（按需）"]
    Check --> Out["⑥ 交付 PDF + 纯净完整 Markdown（05_最终交付）"]
    Out --> Ask{"需要 07 数据包或 Word？"}
    Ask -->|"否 / 收工"| Report(["如实汇报成品、耗时与 Token"])
    Ask -->|"网页/知识库"| Export07["生成 07_网页与知识库准备/（md/ + json/，无 full.md）"]
    Ask -->|"Word（先强制告知）"| Export07
    Export07 -->|"仅网页/知识库"| Report
    Export07 -->|"用户要求 Word"| Word["仅从 07 章节 MD + 完整结构化 JSON + 图片构建 DOCX"]
    Word --> Report

    style Lock fill:#fff7ed,stroke:#ea580c,color:#9a3412
    style Sample fill:#fff7ed,stroke:#ea580c,color:#9a3412
    style Check fill:#fff7ed,stroke:#ea580c,color:#9a3412
    style Out fill:#dcfce7,stroke:#15803d,color:#14532d
    style Export07 fill:#dcfce7,stroke:#15803d,color:#14532d
```

> 查看完整状态机细节（含常规/脏扫描分流、显存串行释放、三层裁决与 4 级门禁）：👉 [完整执行流程图附件（云端 A & 纯本地 B）](./docs/workflows.md)

---

## 30 秒快速安装与上手

### 1. 安装 Skill / Plugin

- **方式 A：作为 Antigravity Plugin 安装（推荐）**
  ```bash
  git clone https://github.com/3164348723qq-cell/scan-doc-reflow.git ~/.gemini/config/plugins/scan-doc-reflow
  ```
- **方式 B：作为通用 Agent Skill 安装（兼容 Antigravity / Claude Code / Codex / Cursor 等）**
  ```bash
  git clone https://github.com/3164348723qq-cell/scan-doc-reflow.git
  # 将仓库内的 skills/scan-doc-reflow/ 目录复制到你的工作区 .agents/skills/ 或全局技能目录
  ```

### 2. 安装 5 个轻量 Python 依赖并运行体检

```bash
pip install -r requirements.txt
python skills/scan-doc-reflow/scripts/preflight.py
```

### 3. 直接对你的 AI Agent 开口使用

直接把扫描 PDF 路径或图片文件夹路径发给 Agent 即可，例如：
- `帮我把这份扫描 PDF 重排为阅读打印 PDF 和一份纯净可读的 Markdown+图片包`
- `我有一组清晰手写学习笔记图片，请走不依赖云端 OCR 的本地路线重排`
- `我需要可编辑 Word（.docx）；请先生成 07_网页与知识库准备，再立即从 07 构建 Word`

> **首次使用透明说明**：首次启用时，Agent 会在**征得你同意**后读取本机环境与硬件配置，协助选择云端或本地 OCR 路线，并将初始化状态记录到项目外的本机配置文件（`~/.config/scan-doc-reflow/profile.json`），后续使用不再重复介绍；下载任何本地模型前必先明示模型名、磁盘体积与目标目录，绝不静默下载，也不改写技能本体文件。

---

## 两条识别路线怎么选

| 路线 | 适合谁 | 核心做法 | 交付校验标注 |
|---|---|---|---|
| **云端路线 A** | 几百页教材、讲义、题库，追求高吞吐与高精度兼顾 | 云端主力平台（如 PaddleOCR-VL / MinerU）全量识别 + 本机官方轻量 OCR **仅对风险页与定比抽检页做精准异源校验**（无独显则降级为机械校验） | 绑定实际证据后标「已通过异源校验」或「已通过异源抽检」；无证据默认「待核验」 |
| **纯本地 OCR 路线 B**（不依赖云端 OCR） | 私有讲义、手写笔记、无云端额度或不希望原图发往云端 OCR 平台 | **B1 满配串行（8 GB+ 独显）**：速度型本地视觉 OCR 主跑全量 → 释放显存 → 高精度官方原版 BF16 OCR 仅校验风险/抽检页（短文档可切高精度主跑）；<br>**B2 单模型轻量化降级**：单模型 + 机械校验 | B1 仍需实际异源证据；显式本地单路配置标「仅本地单路待复核」 |

> **路线彻底隔离**：纯本地 B 路线绝不建立 `03_云端原始产物_*` 目录，QA 归档与最终收工报告亦绝不出现云端 OCR 额度项。

---

## 纯净交付、07 数据源与 Word 下游构建

`05_最终交付/` **只放阅读与打印成品**。无 `pdf/`、`docx/`、`json/` 包装子目录；配图统一在 `markdown-with-picture/image/`，绝不生成 `assets/`：

```text
05_最终交付/
├─ <项目名>.pdf                         # 打印成品；适用时可另附拼版打印 PDF
├─ <项目名>.docx                        # 仅当用户请求 Word：仅从 07_ 下游构建（是文件，不是 docx/ 目录）
├─ delivery_manifest.json
├─ SHA256SUMS.txt
└─ markdown-with-picture/
   ├─ <项目名>.md                      # 唯一交付版：纯净、零样式完整可读 Markdown
   └─ image/
```

| 成品 | 特点与验收门禁 |
|---|---|
| **`<项目名>.pdf` 等打印 PDF** | 适合阅读、打印与批注；支持 `--page-size 16k/a4`、GoTo 哨兵精确层级书签、跨页表格重复表头、独立/行内填空横线、语义 Callout 中文卡片、`literal_dollar == 0`、`inverted_qmark == 0`；拼版打印页可作为额外 PDF 同层交付 |
| **`markdown-with-picture/`** | 一份纯净、面向人的完整大 Markdown + `image/` 相对引用；标准 CommonMark/GFM、普通 `$` 数学定界符、干净正文/表格/Callout，**零 HTML/CSS/SVG 打印包装、内联样式或脚本杂质**；`missing_images == 0`，填空横线统一使用全角 `＿＿＿＿＿＿` |
| **`delivery_manifest.json` + `SHA256SUMS.txt`** | 交付清单绑定实测 QA、文件字节数与 SHA-256；校验清单递归覆盖全部交付文件 |

以下工程中间物**只能**留在 `01_工程/`，绝不得进入 `02_样页审阅/` 或 `05_最终交付/`：与 HTML/CSS/SVG 耦合的打印编译 Markdown（如 `01_工程/02_全书/05_排版构建/*.md`、`full_exam.md`）、轻量标题/元数据/`build_binding` 骨架 JSON，以及 `byproducts/print_stage.html` / `sample_print_stage.html`。轻量骨架 JSON 不再属于最终交付；记录完整正文、题目、选项、答案与解析的是 `07_` 中另一类完整结构化 JSON。

`02_样页审阅/` 只交付 **样页 PDF + 纯净可读样页 Markdown+图片**、预览和审批清单；样页编译 Markdown、骨架 JSON 与 `sample_print_stage.html` 留在 `01_工程/`，样页审阅阶段**不构建 `.docx`**。

### `07_网页与知识库准备/`：网页、知识库与 Word 唯一上游

当用户需要网页/知识库数据，或提出需要 Word 时，生成 `07_网页与知识库准备/`（默认不预建；单本书扁平按类型分组，多本书用 `--subdir <slug>/`，**不再生成 `full.md`**）：

```text
07_网页与知识库准备/
├─ md/
│  ├─ chapters/                        # 唯一章节化 Markdown，含 prev/next 与 ../image/ 链接
│  └─ image/                           # 有图时必需，全 ASCII 小写（封面等前置图不得漏迁）
└─ json/
   ├─ manifest.json                    # 元数据、TOC、资产索引、files 路径与 downstream_docx
   ├─ structured_content.json          # 完整结构化数据
   └─ search_index.json                # 可选搜索索引
```

- `json/structured_content.json` 保存完整语义结构与题库数据，不是被退回 `01_工程/` 的轻量骨架；`json/manifest.json.files` 指向 `../md/chapters`、`../md/image`、`structured_content.json`、`search_index.json`，顶层 `downstream_docx` 记录 Word 成品目标 `05_最终交付/<项目名>.docx`；无插图时不保留空 `md/image/`。
- **Word 生成只允许发生在 `07_` 下游**：仅消费 `07_` 的 `md/chapters/*.md`、`json/structured_content.json` 与 `md/image/`，成品统一落盘 `05_最终交付/<项目名>.docx`，并执行静态 XML + Word / WPS / LibreOffice 静默渲染等 **4 级自适应质检**。不得从 `01_工程/` 打印编译 HTML/Markdown 直接生成，也不得在 `02_样页审阅/` 或默认 PDF 构建中生成；请求 Word 时须先执行上面的强制提示，`07_` 完成后立即构建。

构建器可写 `--qa-out "<项目目录>/06_归档QA/format_qa_matrix.json"`，记录源稿与产物的 SHA-256、字节数与实测门禁；缺图、公式边界、残留 `$` / `¿` / Callout 标签、外部 HTTP 资源、打印包装泄漏或渲染失败会得到 `fail` 并返回退出码 `1`。`validate_project.py --stage delivery` 校验交付目录纯净度、文件集合与哈希绑定；Word QA 仅在 `07_` 下游 Word 流程被请求时运行并如实记录 `pass` / `warn` / `fail` / `degraded` / `not_run`。

字面 `<CRLF>`、`<协议>` 等占位符和 `<user@example.org>` 邮箱保留为正文；需要邮箱链接时使用 `[邮箱](mailto:user@example.org)` 或 `<mailto:user@example.org>`。普通 Markdown 列表继续支持；`(N)`、`(1)` 和单独的 `+` 按字面正文处理。PDF/HTML 端支持多页表格自动分页与几何单元格对齐审计；下游 Word 从 `07_` 的完整结构化内容重建表格，不依赖打印 HTML。

**构建、审计与打包分别执行**：`build_deliverables.py --qa-out .../build_qa.json` 生成 PDF、纯净可读 Markdown 和实测报告，`audit_deliverables.py --html .../print_stage.html --out .../content_audit.json` 核验正文、表格几何、写字横线、排版完整性与纯净 Markdown 包装杂质，再由 `package_delivery.py` 写交付清单、QA 归档与全量哈希，最后运行 `validate_project.py --stage delivery`。完整命令及契约切换期的脚本兼容说明见 [构建、profile、元数据与 QA 参考](skills/scan-doc-reflow/references/build-and-qa.md)。

默认 `--profile default` 保持通用；题库需显式 `--profile question-bank` 或 meta-json 配置，才启用 PDF `.choice-options` 以及下游 `07_` / Word 对应的选项缩进、罗马数字陈述和明确答案／解答标签加粗。重复图注仅提示，不自动删除。构建器支持 `--author`、`--subject`、`--version`、`--date`、`--meta-json`；显示日期独立于实际 `generated_at`。无已绑定异源证据时徽章默认为 `待核验`，`--badge` 覆盖需 `--badge-provenance`。核对台会拒绝无绑定的旧样页／任意首个 PDF，并按源 PDF、页码、DPI 和图片哈希检查页面缓存。

用户 Markdown / JSON / CSS 兼容 UTF-8 BOM，子进程明确使用 UTF-8。Windows PowerShell 5.1 的 `>` 和管道仍需设置 shell 编码，优先使用 `--qa-out` / `--out` 写 JSON；PowerShell、cmd 和 Bash 配置示例见 [编码说明](skills/scan-doc-reflow/references/build-and-qa.md#分片页码与-bom--windows-编码)。OCR 分片 `--start-page` / `--page-map` 的源页映射与 resume 行为见 [P1 说明](docs/p1-reliability.md)。

**透明收工汇报（每次交付必附）**：
1. 成品清单（PDF + 纯净可读 Markdown；若已请求并生成 `07_` / Word 则单列）、`SHA256SUMS.txt` 逐文件哈希核验与真实门禁指标（未经独立人工盲评，绝不宣称具体文字/公式准确率百分比）；
2. **本次实际有效总耗时（严格排除人工等待）及各阶段耗时拆分**；
3. **云端 OCR 额度消耗与实时剩余**（仅云端 A 路线汇报）；
4. **本次扫描 Agent 侧 Token 消耗统计（换算为「亿」计数单位）**；
5. **可选后续询问**：收工末尾询问是否需要 `07_网页与知识库准备/` 通用数据包或 Word（`.docx`）；只要用户要求 Word，先强制说明“必须先生成 `07_`，随后立即构建 `.docx`”，再按该唯一路线执行。

---

## 安全、隐私与合规红线

1. **密钥绝不入聊、不入库**：云端 API Key 仅通过环境变量（如 `PADDLEOCR_ACCESS_TOKEN`）或项目目录之外的受保护密钥文件静默读取（自动兼容 Windows `utf-8-sig` BOM），严禁在聊天框粘贴密钥或写入项目目录。
2. **原件只读锁定**：原始 PDF 与原图始终保留在原位不移动、不覆盖，初始化时完整复制至 `00_原始扫描件/` 并核验 SHA-256。
3. **本地化联网边界诚实披露**：纯本地 B 路线保证**原始扫描页面不上传至任何第三方 OCR 平台**；但若你使用的编排 Agent 运行在云端大模型服务上，对话上下文与辅助看图核对的局部裁片仍会经过对应 Agent 服务商（仅搭配本地部署 Agent 时才构成全链路断网离线）。
4. **版权合规**：请仅处理你拥有合法使用权的文档与笔记，禁止使用本工具分发未经授权的受版权保护内容。

---

## 仓库结构与文档导航

[P1 可靠性、页码溯源、内容审计与交付打包](docs/p1-reliability.md) 说明全量哈希校验、真实 QA 归档、页码映射、片段组装和离线回归测试的用法。[构建与 QA 参考](skills/scan-doc-reflow/references/build-and-qa.md) 说明可选题库版式、元数据、证据徽章、过期样页保护和跨 shell 编码。

```text
scan-doc-reflow/
├── README.md                                  # 本文件（核心价值、快速上手与总览）
├── plugin.json                                # Antigravity 标准插件清单
├── requirements.txt                           # 5 个核心 Python 依赖
├── LICENSE                                    # MIT 开源协议
├── docs/
│   ├── workflows.md                           # 云端 A / 纯本地 B 流程与实际命令链
│   └── p1-reliability.md                      # 溯源、内容审计、打包与验证
└── skills/scan-doc-reflow/
    ├── SKILL.md                               # Agent 技能入口（路由表 + 黄金时序 + 安全铁律）
    ├── references/
    │   ├── onboarding.md                      # 首次使用硬件评估与路线配置引导
    │   ├── folder-spec.md                     # 00-06（及 07 数据/Word 上游）目录建立、命名与归档规范
    │   ├── route-a-cloud.md                   # 云端多路线接入与重排执行规范
    │   ├── route-b-local.md                   # 纯本地 OCR 扫描重排指南（B1/B2）
    │   ├── build-and-qa.md                    # profile、元数据、证据徽章、缓存绑定、编码和命令
    │   └── web-export-spec.md                 # 07 通用数据包与 Word 唯一上游规范
    └── scripts/
        ├── _common.py                         # 跨脚本共享工具（路径探测、自然排序、白底合成、防碰撞）
        ├── _layout_utils.py                   # 像素级填空横线识别、OCR 全块台账与跨页表格候选用例检测
        ├── _markdown.py                       # 保留偏移的 Markdown/数学保护与机械检查
        ├── _metadata.py                       # 统一元数据、交付格式解析、证据徽章与锁源绑定
        ├── _provenance.py                     # 页码映射（含 folio_ranges）、块级溯源与跨页组装
        ├── preflight.py                       # 一键环境、Pandoc 二进制与硬件体检
        ├── init_project.py                    # 建项锁源（A/B1/B2 路线与源件哈希）
        ├── paddleocr_client.py                # 云端 PaddleOCR-VL 异步客户端（重试 + 全块台账）
        ├── paddleocr_vl_local.py              # 本地 PaddleOCR-VL 客户端（线性防复读重试）
        ├── local_verify_ocr.py                # 本地官方轻量 OCR 校验客户端（防 Ollama 碰撞 + 填空横线约束）
        ├── render_html_mindmap.py             # HTML+CSS 思维导图转高清裁剪 PNG 与语义文本注释
        ├── build_deliverables.py              # PDF + 纯净可读 Markdown 构建（打印编译与骨架留 01_工程）
        ├── audit_deliverables.py              # 正文、HTML/PDF 表格几何、写字横线、排版与下游 Word 包审计
        ├── package_delivery.py                # 实测 QA 归档、交付清单与全量 SHA-256 打包
        ├── build_defect_workbench.py          # 双页对照 HTML 疑点核对台生成器（folio 映射 + 快捷键 + .bat/.sh）
        ├── export_web_ready.py                # 导出 07 通用数据源（Word 的唯一上游）
        └── validate_project.py                # 项目规范、交付纯净度、SHA-256 与路线隔离全检
```

> **1.3.0 契约与脚本迁移说明**：仓库当前规则文档已切换到上述目标架构；既有脚本尚待同步的格式默认值、轻量骨架 JSON 与直接 DOCX 参数行为，已在 [build-and-qa.md](skills/scan-doc-reflow/references/build-and-qa.md) 和 [p1-reliability.md](docs/p1-reliability.md) 如实列为兼容/后续实现事项，不再作为新工作流入口。

## License

本项目采用 [MIT License](./LICENSE) 开源。
