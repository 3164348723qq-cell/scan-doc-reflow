# Scan Doc Reflow · 扫描文档与笔记四格式重排 Skill

将 **扫描版 PDF（教材、讲义、论文、题库）** 或 **成组清晰手写笔记图片**，一键重排为 **阅读打印 PDF、原生公式可编辑 Word（`.docx`）、结构化 JSON 与 Markdown 工程源** 的开源 Agent Skill（同时支持作为 Antigravity Plugin 安装，并可在交付后按需导出**框架无关、零样式绑定的通用网页/知识库数据包**）。

> **核心优势一览**
> - **双路线自由切换**：支持 **云端路线 A**（云端主力 + 本地重点校验）与 **纯本地 OCR 路线 B**（不依赖任何云端 OCR 平台，支持 8 GB 显卡双模型串行异源校验或单模型轻量化运行）。
> - **10% 样页先行定版**：绝不盲跑整书烧额度——先按待识别页数 × 10% 报出样页方案，几分钟出齐样页供你定版型、提前排雷，**通过审批后再跑全量**。
> - **出版级公式、填空横线与语义卡片**：Markdown 为唯一真相源（打印 HTML 退回 `byproducts/` 中间层，支持 `--print-css` 覆写），原生可编辑 Word OMML 公式 + 填空题短横线双层防丢保护 + `> [!definition/example/solution]` 语义 Callout 自动渲染 + 矢量 SVG 重绘 + **4 级自适应 DOCX 质检**（自动适配 Word / WPS / LibreOffice，三者皆无自动降级纯 XML 静态全检）。
> - **双页红圈疑点核对台**：原件模糊、涂改或疑似笔误绝不私自猜写，全书初稿后一次性生成 **原图 × 重排 PDF 双页对照 HTML 核对台**，支持跨页独立红圈批注、键盘快捷键、自动存档与一键批处理回填。
> - **按需衔接知识库与网页开发**：交付收工后主动询问，仅当你点头需要时按需在 `07_网页与知识库准备/<book-slug>/` 导出零样式通用纯数据包（适配 Astro / VitePress / Obsidian / 自研前端）。
> - **极轻零重型依赖**：仅需 Python + 5 个轻量 pip 包（含 `pypandoc-binary` 开箱自带 Pandoc）+ 系统自带 Edge/Chrome；**不需要** TeX Live、Node.js、Docker、WSL2 或 Ollama。

---

## 工作流鸟瞰

```mermaid
flowchart LR
    In(["扫描 PDF / 图片文件夹"]) --> Lock["① 锁源体检 + 定 10% 样页数"]
    Lock --> Route{"② 选择路线"}
    Route -->|"云端 A 路线"| A["云端主力 + 本地重点校验"]
    Route -->|"纯本地 B 路线"| B["纯本地双模型串行 / 单模型"]
    A --> Sample["③ 极速出样页定版型"]
    B --> Sample
    Sample -->|"审批通过"| Full["④ 全量识别 + 精准校验"]
    Full --> Check["⑤ 双页核对台清疑点（按需）"]
    Check --> Out(["⑥ 交付四格式成品与耗时/Token 报告（按需导出 07 网页包）"])

    style Lock fill:#fff7ed,stroke:#ea580c,color:#9a3412
    style Sample fill:#fff7ed,stroke:#ea580c,color:#9a3412
    style Check fill:#fff7ed,stroke:#ea580c,color:#9a3412
    style Out fill:#dcfce7,stroke:#15803d,color:#14532d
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
- `帮我把这份扫描 PDF 重排为 PDF、可编辑公式 Word 和 Markdown 工程源`
- `我有一组清晰手写学习笔记图片，请走不依赖云端 OCR 的本地路线重排`

> **首次使用透明说明**：首次启用时，Agent 会在**征得你同意**后读取本机环境与硬件配置，协助选择云端或本地 OCR 路线，并将初始化状态记录到项目外的本机配置文件（`~/.config/scan-doc-reflow/profile.json`），后续使用不再重复介绍；下载任何本地模型前必先明示模型名、磁盘体积与目标目录，绝不静默下载，也不改写技能本体文件。

---

## 两条识别路线怎么选

| 路线 | 适合谁 | 核心做法 | 交付校验标注 |
|---|---|---|---|
| **云端路线 A** | 几百页教材、讲义、题库，追求高吞吐与高精度兼顾 | 云端主力平台（如 PaddleOCR-VL / MinerU）全量识别 + 本机官方轻量 OCR **仅对风险页与定比抽检页做精准异源校验**（无独显则平滑降级为机械校验） | 完整模式标「已通过本地异源校验」；低配降级标「未经异源校验」 |
| **纯本地 OCR 路线 B**（不依赖云端 OCR） | 私有讲义、手写笔记、无云端额度或不希望原图发往云端 OCR 平台 | **B1 满配串行（8 GB+ 独显）**：速度型本地视觉 OCR 主跑全量 → 释放显存 → 高精度官方原版 BF16 OCR 仅校验风险/抽检页（短文档可切高精度主跑）；<br>**B2 单模型轻量化降级**：单模型 + 机械校验 | B1 标「已通过本地双引擎异源校验」；B2 必标「未经异源校验」 |

> **路线彻底隔离**：纯本地 B 路线绝不建立 `03_云端原始产物_*` 目录，QA 归档与最终收工报告亦绝不出现云端 OCR 额度项。

---

## 四种交付成品、质量门禁与可选网页数据包

所有正式成品输出在 `<项目名>/05_最终交付/` 外层平铺（无多余 `pdf/`、`docx/`、`json/` 包装子目录，配图统一在 `markdown-with-picture/image/`，绝不生成 `assets/`）；用于无头浏览器打印 PDF 的中间层 HTML 统一退回 `01_工程/byproducts/print_stage.html`，严禁手改或混入交付目录：

| 成品格式 | 特点与验收门禁 |
|---|---|
| **`<项目名>.pdf`** | 适合阅读、打印与批注；单调递增层级书签、平滑实心填空横线、语义 Callout 中文卡片、`literal_dollar == 0`、`inverted_qmark == 0` |
| **`<项目名>.docx`** | 原生可编辑 OMML 数学公式、原生表格、2x 高清插图（缺失 PNG 自动由 SVG 兜底渲染）；内置 **4 级自适应质检**（静态 XML 全检 + 自动探测 Microsoft Word → WPS → LibreOffice 静默渲染，三者皆无自动降级纯 XML 静态全检并提示） |
| **`<项目名>.json`** | 章节标题、原页码标记与插图结构化索引 |
| **`markdown-with-picture/`** | `<项目名>.md`（**唯一内容真相源**）+ `image/` 相对引用，`missing_images == 0`，填空横线统一全角 `＿＿＿＿＿＿`，支持 `> [!definition/theorem/example/solution/warning]` 语义块 |
| **`07_网页与知识库准备/<slug>/`**（按需可选） | 交付收工后由 Agent 主动询问，仅当用户需要时生成：零样式、框架无关的 `manifest.json`、`full.md`、`chapters/*.md`、全 ASCII 小写 `image/` 与可选 `search_index.json` |

**透明收工汇报（每次交付必附）**：
1. 四格式成品清单、`SHA256SUMS.txt` 逐文件哈希核验与真实门禁指标（未经独立人工盲评，绝不宣称具体文字/公式准确率百分比）；
2. **本次实际有效总耗时（严格排除人工等待）及各阶段耗时拆分**；
3. **云端 OCR 额度消耗与实时剩余**（仅云端 A 路线汇报）；
4. **本次扫描 Agent 侧 Token 消耗统计（换算为「亿」计数单位）**；
5. **可选后续询问**：收工末尾询问用户是否需要按需导出 `07_网页与知识库准备/` 通用数据包。

---

## 安全、隐私与合规红线

1. **密钥绝不入聊、不入库**：云端 API Key 仅通过环境变量（如 `PADDLEOCR_ACCESS_TOKEN`）或项目目录之外的受保护密钥文件静默读取（自动兼容 Windows `utf-8-sig` BOM），严禁在聊天框粘贴密钥或写入项目目录。
2. **原件只读锁定**：原始 PDF 与原图始终保留在原位不移动、不覆盖，初始化时完整复制至 `00_原始扫描件/` 并核验 SHA-256。
3. **本地化联网边界诚实披露**：纯本地 B 路线保证**原始扫描页面不上传至任何第三方 OCR 平台**；但若你使用的编排 Agent 运行在云端大模型服务上，对话上下文与辅助看图核对的局部裁片仍会经过对应 Agent 服务商（仅搭配本地部署 Agent 时才构成全链路断网离线）。
4. **版权合规**：请仅处理你拥有合法使用权的文档与笔记，禁止使用本工具分发未经授权的受版权保护内容。

---

## 仓库结构与文档导航

```text
scan-doc-reflow/
├── README.md                                  # 本文件（核心价值、快速上手与总览）
├── plugin.json                                # Antigravity 标准插件清单
├── requirements.txt                           # 5 个核心 Python 依赖
├── LICENSE                                    # MIT 开源协议
├── docs/
│   └── workflows.md                           # 仓库附件：云端 A & 纯本地 B 详尽版流程图
└── skills/scan-doc-reflow/
    ├── SKILL.md                               # Agent 技能入口（路由表 + 黄金时序 + 安全铁律）
    ├── references/
    │   ├── onboarding.md                      # 首次使用硬件评估与路线配置引导
    │   ├── folder-spec.md                     # 00-06（及可选 07）项目目录建立、命名与归档规范
    │   ├── route-a-cloud.md                   # 云端多路线接入与重排执行规范
    │   ├── route-b-local.md                   # 纯本地 OCR 扫描重排指南（B1/B2）
    │   └── web-export-spec.md                 # 按需导出通用知识库/网页数据包规范（07 目录）
    └── scripts/
        ├── _common.py                         # 跨脚本共享工具（路径探测、自然排序、白底合成、防碰撞）
        ├── preflight.py                       # 一键环境、Pandoc 二进制与硬件体检
        ├── init_project.py                    # 建项锁源（PDF 文字层体检 + 图片白底合成、A/B1/B2）
        ├── paddleocr_client.py                # 云端 PaddleOCR-VL 异步客户端（重试 + image/ 统一）
        ├── paddleocr_vl_local.py              # 本地 PaddleOCR-VL 客户端（线性防复读重试）
        ├── local_verify_ocr.py                # 本地官方轻量 OCR 校验客户端（防 Ollama 碰撞 + 填空横线约束）
        ├── build_deliverables.py              # 四格式构建（打印 HTML 退回 byproducts + 填空/Callout 保护 + 4 级 DOCX 质检）
        ├── build_defect_workbench.py          # 双页对照 HTML 疑点核对台生成器（分桶批注 + 快捷键 + .bat/.sh）
        ├── export_web_ready.py                # 按需导出框架无关通用网页/知识库数据包（07 目录）
        └── validate_project.py                # 项目规范、SHA-256、JSON、无 HTML 泄漏与路线隔离全检
```

## License

本项目采用 [MIT License](./LICENSE) 开源。
