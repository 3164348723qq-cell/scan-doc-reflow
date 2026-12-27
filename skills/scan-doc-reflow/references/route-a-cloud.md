# OCR 多路线接入与重排执行规范

> 适用对象：希望将扫描版教材、讲义、题库、论文 PDF 或成组学习笔记图片，高质量重排为 **阅读打印 PDF 与一份纯净、零样式、完整可读的 Markdown+图片包**，并可按需生成 `07_网页与知识库准备/`（网页/知识库数据源与 Word 唯一上游）的普通用户与执行 Agent。
> 目录结构细则请参照[folder-spec.md](./folder-spec.md)；不依赖云端 OCR 的本地专项细则请参照[route-b-local.md](./route-b-local.md)。

> **Word（`.docx`）强制提示规则**：只要用户提出需要 Word（`.docx`），Agent **必须**先明确告知用户：请求 `.docx` 需要先生成 `07_网页与知识库准备/`，且 `07_` 完成后会立即启动 `.docx` 构建。所有其他 `.docx` 生成路线均已移除。

---

## 1. 准备工作与路径约定

开始处理前，请先明确以下逻辑位置（文中均用占位符表示，实际使用时替换为本机路径）：

```text
<输入源>            原始扫描 PDF 文件，或包含成组页面图片的文件夹
<项目根目录>        本次文档重排的独立工作目录（与原件主名一致）
<工具脚本目录>      全局可复用的初始化、OCR 客户端、构建与核对台脚本目录
<密钥目录>          存放云端 API Key 的本机受保护目录（位于项目目录之外，仅云端 A 路线使用）
<本地OCR目录>       可选：本机 OCR 模型目录（如官方原版轻量 OCR 服务）
```

### 四条基本红线

1. **原件只读锁定**：原始 PDF 或原图始终保留在原位不改名、不覆盖；开工时先完整复制进 `<项目根目录>/00_原始扫描件/` 并核对 SHA-256。
2. **密钥绝不入聊、不入库**：云端 API Key 只通过环境变量或 `<密钥目录>` 读取；**严禁在聊天框粘贴密钥**，严禁把密钥写入日志、代码、Prompt、项目目录或 Git 仓库。
3. **相对路径与目录洁癖**：项目内所有清单（JSON）一律使用相对 `<项目根目录>` 的正斜杠相对路径；严禁在 `<项目根目录>` 外生成 `_preview`、`_tools` 等散落临时目录，所有辅助实验与渲染质检产物统一收容在 `01_工程/byproducts/`。
4. **合规与诚实隐私边界**：使用云端 OCR 会将页面上传至第三方服务端，请仅处理拥有合法使用权的资料；使用纯本地 OCR 路线时，原始扫描页面全程不上传第三方 OCR 平台，但若编排 Agent 本身运行在云端模型服务上，对话上下文与辅助看图裁片仍会经过对应 Agent 服务商（仅搭配本地部署 Agent 时才构成全链路离线）。

---

## 2. 路线选择与平台分工

### 2.1 三种执行模式

| 模式 | 适用场景 | 核心组合与引擎分工 | 交付校验标注 |
|---|---|---|---|
| **云端 A 路线（推荐大书）** | 整书/大批量扫描件，兼顾速度与精度 | 云端主力平台全量识别 + 本机官方轻量 OCR **仅对风险页与定比抽检页做精准异源校验**（绝不无脑全量复跑） | 标注「已通过本地异源校验」 |
| **纯本地 OCR B 路线（不依赖云端 OCR）** | 私有资料、无云端额度或希望原图不上传云端 OCR 平台 | **B1 满配串行**：默认速度型本地视觉 OCR 主跑全量 → 释放显存 → 高精度本地官方原版轻量 OCR 精准校验风险/抽检页（短文档/重手写也可按样页对比切为高精度主跑 + 速度型补漏）；<br>**B2 单模型降级**：仅装 1 款本地 OCR + 脚本机械校验 | B1 标注「已通过本地双引擎异源校验」；B2 必标「未经异源校验」 |
| **低配硬件降级模式** | 本机显卡/内存无法运行轻量本地 OCR | 云端主力平台识别 + 全书脚本与结构机械校验（不强求本地复识别） | 必标「未经异源校验」 |

> **路线彻底隔离**：一个项目只走一条路线。纯本地 B 路线严禁建立 `03_云端原始产物_from-*` 目录，且 `06_归档QA/` 与最终收工报告一律不出现云端 OCR 额度项。

### 2.2 五个云端平台定位与额度策略（仅云端 A 路线）

| 平台 | 定位与适用特点 | 额度性质与使用策略 | 建议单次产物 |
|---|---|---|---|
| **PaddleOCR-VL** | **批量主力（公式/手写/推导优先）**：数学公式、复杂版面与清晰手写笔记表现稳定 | 按天配额较充裕，可作为整书批量主跑平台 | Markdown + JSON + 图片 |
| **MinerU** | **批量主力（表格/跨页结构优先）**：长表格、复杂版面与结构化 `content_list.json` 首选 | 按天配额，按分段限制作为整书主跑平台 | **平台原始产物**：Markdown、JSON、LaTeX、HTML、原生 DOCX（仅归档，不作交付 Word 路线） |
| **SoMark / SoPDF** | **小批量兜底**：跨页表格/文本合并能力强，适合主平台失败页或重点页补跑 | **稀缺月度额度**；默认不承接整本批量，整本调用须经用户明确授权 | Markdown + JSON + 图片 |
| **ModelBest** | **抽样校验与候选评分**：少量代表页质量抽检、OCR 评分选优、图像理解 | **稀缺限时/积分额度**；默认仅做抽检，不承接整本批量 | Markdown + JSON |
| **Sciverse** | **文献检索与引用核验**：学术背景检索与正文证据定位 | Token 计费；**严禁用于教材/笔记 OCR** | 检索文本 |

> **选型原则**：一本书只选 **一个** 主平台（PaddleOCR-VL 或 MinerU）跑全量，禁止把同一本书同时喂给多个云端平台重复跑；每个分片只取首轮成功结果，失败先尝试 `resume` 断点续拉，同平台最多重试一次，仍失败才由备用平台仅补该分片。

### 2.3 本地 OCR 模型、可选评分器与端口安全规范

- **官方原版优先**：若本机使用轻量视觉 OCR 模型（如官方原版 BF16 推理服务），应直接运行官方原版推理服务端；**禁止使用经量化易导致密集公式漏转置或括号失真的非官方 GGUF / Ollama 封装替代官方原版**。
- **精准狙击、不做无脑全量复跑**：高精度轻量本地 OCR 单页推理相对较慢，无论云端 A 路线还是本地 B1 默认策略，均只对**机械报错页、密集公式/表格页、疑似漏段页、污损手写页以及固定比例抽检页**调用其做精准异源校验。
- **防端口冲突校验**：连接本地 OpenAI 兼容 OCR 服务（如 `http://127.0.0.1:<端口>/v1`）前，除检查 `/health` 外，**必须核对 `/v1/models` 返回的模型标识，并主动检测拦截 Ollama 端口碰撞**；不同本地模型应分配互不冲突的独立端口。
- **显存串行策略**：8 GB 级消费级显卡运行双本地模型或可选评分器时，应按「启动引擎 1 跑完 → 彻底停止并核验显存释放 → 启动引擎 2」的串行方式执行，避免多模型常驻争抢显存。
- **可选多候选评分器边界**：如本机部署了视觉评分器（如 MiniCPM-OCR Jev 类服务），仅可在**通过机械拦截过滤之后**用于多候选排序预筛，不得绕过机械拦截，也不得取代原图核对或人工疑点终审。
- **独立校验原则**：严禁把同一个本地模型对同一页重复跑两遍冒充异源校验。

---

## 3. 云端平台限制与安全分片规格

实际额度会随平台政策变化，每次批量提交前应通过客户端的 `check` / `usage` 命令核实连通性与实时剩余额度，切勿依赖静态数字。以下为常见的单文件安全分片边界（已留安全余量）：

| 平台 | 单文件体积上限 | 单文件页数上限 | 建议安全分片 | 并发与保留提醒 |
|---|---|---|---|---|
| **PaddleOCR-VL** | ≤ 200 MB | ≤ 1,000 页（超出截断） | 每片 ≤ 900 页且 ≤ 190 MB | 建议串行提交，支持按页码范围分段 |
| **MinerU** | ≤ 200 MB | ≤ 200 页 | 每片 ≤ 180 页且 ≤ 190 MB | 建议串行提交，单次上传链接数不超平台限制 |
| **SoMark / SoPDF** | ≤ 200 MB | 以平台返回为准 | 仅兜底/重点页；整本需授权且 ≤ 190 MB | 一次一个任务，提交前必查实时剩余额度 |
| **ModelBest** | ≤ 64 MiB | ≤ 500 页 | 小批量抽检，每片 ≤ 60 MiB | 最多 2 个活动异步任务；**结果仅保留 24 小时**，完成须立刻下载 |

---

## 4. 云端密钥配置与客户端读取方式（仅云端 A 路线）

### 4.1 密钥存放约定

推荐使用环境变量，或在 `<密钥目录>` 中按平台分别存放纯文本密钥文件（仅含密钥本身，不附多余说明文字）：

| 平台 | 环境变量名 | 推荐密钥文件名 | 格式提醒 |
|---|---|---|---|
| PaddleOCR-VL | `PADDLEOCR_ACCESS_TOKEN` | `PaddleOCR.txt` | Access Token，不一定是 `sk-` 开头 |
| MinerU | `MINERU_API_KEY` | `minerU.txt` | 注意大小写一致 |
| SoMark / SoPDF | `SOMARK_API_KEY` | `somark_api_key.txt` | `sk-` 开头 |
| ModelBest | `MODELBEST_API_KEY` | `modelbest.txt` | `sk-` 开头 |
| Sciverse | `SCIVERSE_API_KEY` | `sciverse.txt` | 检索专用 |

### 4.2 安全读取范式

客户端脚本统一采用 `utf-8-sig` 编码读取密钥文件（自动剥离 Windows BOM，避免 `401` 或非法请求头），且只返回不打印：

```python
import os
from pathlib import Path

def load_secret(env_name: str, env_file_name: str, default_file: Path) -> str:
    val = os.environ.get(env_name, "").strip()
    if val:
        return val
    file_path = Path(os.environ.get(env_file_name, str(default_file)))
    if file_path.is_file():
        val = file_path.read_text(encoding="utf-8-sig").strip()
    if not val:
        raise SystemExit(f"未找到有效凭据：请配置环境变量 {env_name} 或检查 {file_path}")
    return val  # 严禁 print 或写入日志
```

---

## 5. 标准端到端工作流程（黄金时序）

无论云端 A 路线还是纯本地 B 路线，均严格遵守 **「先体检报价定样页 → 极速出样页定版型与排雷 → 审批后跑全量与精准校验 → 全书初稿后一次集中核对疑点 → 交付打印 PDF + 一份纯净可读 Markdown → 透明汇报 → 仅在用户需要时生成 `07_` 及其下游 Word」** 的不可颠倒顺序。

### 5.1 云端路线 A 详尽执行流程图

> 纯本地路线 B 详尽流程图请见[route-b-local.md](./route-b-local.md)。

```mermaid
flowchart TD
    Start(["开始：提供扫描 PDF 或图片文件夹"]) --> Prep["0. 准备检查：静默读取本机密钥目录 / 核验云端平台连通与实时余额 / 检测本机轻量 OCR 端口"]
    Prep --> S1["1. 原件只读锁存至 00_原始扫描件（图片自然排序 + 校方向 + 无损封 PDF + SHA-256）"]
    S1 --> TextCheck{"扫描 PDF 是否自带文字层？"}
    TextCheck -->|"是"| VisualSpot["抽查 3-5 页看图逐字核对"]
    VisualSpot -->|"文字层准确"| U1
    VisualSpot -->|"漏字/公式错位，弃用文字层"| U1
    TextCheck -->|"否 / 图片输入"| U1

    U1{"【用户决策 ①】确认页序、book_map（含前言/目录映射）与样页数（默认报 总页数 × 10%）"}
    U1 -->|"确认样页范围"| SampleRun["2. 极速样页小闭环：仅切样页上传云端识别 + 校对，交付样页 PDF + 纯净可读样页 MD+image；编译稿/骨架 JSON/sample_print_stage 留 01_工程，不建 DOCX"]
    SampleRun --> U2{"【用户决策 ②】审阅样页：定版型风格 + 提前交代避坑与注意事项"}
    U2 -->|"需调整版式"| ReviseSample["旧样页归档至 改版记录/vN_说明/，按意见调整后重出样页"]
    ReviseSample --> U2

    U2 -->|"通过审批"| QualitySplit{"3. 扫描画质体检分流"}
    QualitySplit -->|"常规 / 高清扫描（默认）"| LosslessSplit["无损按平台大小与页数上限拆片上传"]
    QualitySplit -->|"重度脏扫描（歪斜/黑边/极暗）"| CleanPack["纠偏去黑边增强后控体积直接打包分片（水印压字不硬擦）"]

    LosslessSplit --> CloudAll["全量云端串行识别（复用样页缓存、断网优先 resume）→ 归档 03_云端原始产物（含全块台账与跨页表候选）"]
    CleanPack --> CloudAll

    CloudAll --> MechCheck["4. 全书机械预检 + 像素级作答横线扫描（拦截奇数美元符、未闭合公式、复读、页眉广告与缺图）"]
    MechCheck --> HardwareCheck{"本机是否具备官方轻量本地 OCR？"}

    HardwareCheck -->|"是（推荐完整模式）"| LocalVerify["本地精准狙击校验（不全量复跑）：仅复核机械报错页 + 公式/跨页表格难页 + 定比随机抽检页"]
    HardwareCheck -->|"否（低配硬件降级）"| Degrade["跳过本地复识别，标注【未经异源校验】"]

    LocalVerify --> Decide["三层裁决 + 导图转图：机械拦截 → 可选评分器 → 多模态修清错字；render_html_mindmap 生成高清导图"]
    Degrade --> DraftFull
    Decide --> DraftFull["5. 全书重排初稿生成，并汇总原件自身模糊/涂改/笔误至 06_归档QA/source_defects.json"]

    DraftFull --> HasDefects{"全书是否存在原件自身疑点？"}
    HasDefects -->|"无原件疑点"| BuildFinal
    HasDefects -->|"存在原件疑点"| Workbench["一次性生成 04_原书疑点核对（book_map 前言/目录页码映射 × 原图与重排 PDF 双页对照）"]
    Workbench --> U3{"【用户决策 ③】双击 .bat/.sh 集中核对、红圈批注 → 一键批处理复制指令发给 Agent"}
    U3 --> ApplyFix["Agent 二次核验红圈局部裁片防误读 → 按锚点批量回填修正并同步疑点状态"]
    ApplyFix --> BuildFinal

    BuildFinal["6. 构建 05_最终交付：打印 PDF（可含拼版）+ 一份纯净完整 Markdown+image；编译 MD/骨架 JSON/print_stage 留 01_工程"]
    BuildFinal --> QA["PDF / 打印 HTML / 表格几何 / 写字横线 + 纯净 Markdown 无包装杂质硬门禁"]
    QA -->|"发现渲染或几何异常"| FixQA["单向回改 Markdown 或 --print-css / --theme-css，严禁手改 print_stage.html"]
    FixQA --> BuildFinal
    QA -->|"实测检查完成"| Package["audit_deliverables --html → package_delivery：QA 归档 + manifest + 全量 SHA256SUMS；validate_project --stage delivery"]
    Package -->|"核验通过"| Report(["完成默认交付：如实回报 PDF+纯净 MD、pass/warn + 耗时 + 已用额度/Token；询问 07 数据包或 Word"])
    Report --> Ask{"用户需要 07 或 Word？"}
    Ask -->|"否"| Done(["结束"])
    Ask -->|"网页 / 知识库"| Export07["生成 07_网页与知识库准备/（单书扁平，多书 --subdir）：md/chapters + md/image + json/manifest + json/structured_content + json/search_index（无 full.md）"]
    Ask -->|"Word：必须先强制告知 07 前置"| Export07
    Export07 -->|"仅网页 / 知识库"| Done
    Export07 -->|"用户要求 Word"| WordBuild["仅从 07 章节纯净 MD + 完整结构化 JSON + image 构建 DOCX，并执行 4 级 Word QA"]
    WordBuild --> Done

    style U1 fill:#fff7ed,stroke:#ea580c,stroke-width:2px,color:#9a3412
    style U2 fill:#fff7ed,stroke:#ea580c,stroke-width:2px,color:#9a3412
    style U3 fill:#fff7ed,stroke:#ea580c,stroke-width:2px,color:#9a3412
    style Degrade fill:#fef2f2,stroke:#dc2626,stroke-width:1.5px,color:#991b1b
    style BuildFinal fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style QA fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style Package fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style Export07 fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style WordBuild fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style Report fill:#dcfce7,stroke:#15803d,stroke-width:2px,color:#14532d
```

### 5.2 分步骤执行细则

#### 第 0 步：输入归一化、体检与动态样页数决策

根据 `<输入源>` 类型分别处理：

- **情况 A：输入为 PDF**
  - 检查总页数、文件大小、是否加密、是否含文字层。
  - **含第三方 OCR 文字层的扫描件**：文字层不可直接信任，必须抽查 3–5 页（涵盖公式、表格与正文）转为图像与文字层逐字核对；如发现漏字、公式改写或错位，立即弃用文字层并转走图像 OCR。
  - 加密受限且无权打开时立即停止并报告，不得强行破解。
- **情况 B：输入为单张/多张图片或图片文件夹**（`.jpg/.jpeg/.png/.webp/.bmp/.tif`）
  - 按**自然排序**排列文件（保证 `2.jpg` 在 `10.jpg` 之前），修正 EXIF 旋转方向；
  - 将页数、首尾标题与顺序清单呈现给用户确认（避免哈希文件名导致章节错序）；
  - 将原图锁存至 `00_原始扫描件/raw_images/` 并计算 SHA-256，同时**无损封装为基准 `00_原始扫描件/<项目名>.pdf`**，后续全部流程与 PDF 输入完全统一。
- **动态样页数报价（用户决策 ①）**：
  - 确认待识别总页数后，按 **待识别总页数 × 10%** 算出具体建议样页数（覆盖章首页、密集公式、复杂表格与示意图），明确告知用户并等待决策；若用户有特殊页数或指定页码要求，完全按用户要求取样。

#### 第 1 步：初始化项目目录与 `book_map.json`

运行 `<工具脚本目录>/init_project.py` 按需建立标准 `00`–`06` 目录骨架（不预建空目录与僵尸 `pending` 清单），并建立 `01_工程/00_共享/book_map.json`，确认正文起止页、印刷页码偏移（`printed_page = pdf_page - printed_offset`）、章节划分以及需排除的广告/二维码/空白页。

#### 第 2 步：极速先出样页定版型（`02_样页审阅/` —— 必须早于全量识别与疑点核对）

1. **绝不先跑全量，样页期不建 DOCX**：仅把刚敲定的约 10%（或用户指定）样页单独切出一个极小 PDF 包（或仅取对应原页图），先跑通识别、校对与样页重排，快速输出 **样页 PDF + 纯净可读样页 `markdown-with-picture/<项目名>.md` + `image/`** 到 `02_样页审阅/`（含 `preview/` 渲染截图）。样页打印编译 Markdown、轻量骨架 JSON 留在 `01_工程/01_样页/05_排版构建/`，`sample_print_stage.html` 写入 `01_工程/byproducts/`，不得进入 `02_样页审阅/`。
2. **样页阶段核心任务（用户决策 ②）**：
   - 让用户第一时间确认**版型、字体、公式、原生/跨页表格与插图风格**（思维导图可由 `render_html_mindmap.py` 转高清裁剪 PNG，示意图支持无纯白全画布底框矢量 SVG 重绘或高清原图裁切入 `markdown-with-picture/image/`，禁止建 `assets/`）；
   - 让用户**提前交代整本书的避坑与注意事项**（如页眉水印干扰、符号惯例、模糊题处理口径）；
   - 样页阶段**不建立**全书原书疑点核对台；若需修改版型，将上一版快照归档至 `02_样页审阅/改版记录/vN_{说明}/`。
3. **审批门控**：默认必须经用户明确确认「通过审批」后方可推进全量识别（若用户明确授权跳过，须在 `审批记录.md` 与清单中如实记录）。

#### 第 3 步：全量上传分流、批量 OCR 与原始产物归档

分片提交用 `paddleocr_client.py parse ... --start-page N` 对齐一基全局源页；非连续源页用 `--page-map map.json`（优先于偏移），resume 默认复用提交时保存的映射。局部 `local_page` 与 `source_pdf_page` 不可混用，完整格式见仓库 [P1 页码溯源](../../../docs/p1-reliability.md)。

样页定版后启动全量识别（复用已跑完的样页缓存，避免重复耗额/重复算力）：

| 扫描质量档位 | 适用特征 | 云端上传处理策略（云端 A 路线） |
|---|---|---|
| **常规 / 高清扫描件（默认）** | 画面方正清晰，仅含常规页眉页脚或淡色水印 | **直接无损按平台限制拆分原 PDF** 上传；耗时极短、体积最小、分片最少且绝不误切正文 |
| **重度脏扫描件** | 明显歪斜、大面积黑边、极暗/低对比度或重噪点 | 切页做纠偏/去黑边/对比度增强后，**直接按平台页数与 ≤190 MB 上限控体积打包成分片 PDF**（跳过“先合整本增强 PDF 再二次拆分”的多余步骤） |

> **水印压正文/公式专项**：当半透明水印、印章或污损直接压在正文或公式上时，**严禁二值化、阈值涂抹或 inpaint 硬擦**（极易抹掉公式笔画引发幻觉）。保持清晰原貌并在后续进入疑点核对台由人工拍板。

- **云端 A 路线**：逐片串行提交，记录 `job_id`/`task_id` 与耗时；网络中断优先 `resume` 断点续拉；合并映射回原件绝对页码后归档至 `03_云端原始产物_from-{平台名}/`，核验 `merge_audit.json` 确保 0 缺页、0 重复页、0 乱序（优先以 JSON 做块级主源，Markdown 作阅读视图）。
- **纯本地 B 路线**：不走上传分片，按[route-b-local.md](./route-b-local.md)执行去页眉掩膜预防伪表格、落盘机械拦截与 `repetition_penalty` 防复读重试，并严守显存串行释放规则。

#### 第 4 步：全书机械预检、本地精准狙击校验与三层裁决

1. **全量机械预检**：对全书 OCR 结果执行脚本检查——拦截单行奇数个未转义 `$`、未闭合 `\begin{...}/\end{...}` 或 `\left/\right`、异常复读死循环、残留页眉/页脚/二维码/广告、**疑似填空题丢失短横线**及缺失图片引用。
2. **本地精准狙击校验（不全量复跑）**：按需启动本机官方高精度轻量 OCR，仅针对**机械报错页、公式密集页、关键表格页、填空/题库高危页、疑似漏段页、涂改/水印遮挡页，以及普通页固定比例抽检页**执行异源校验（低配硬件降级或 B2 单模型跳过此步，最终交付必标「未经异源校验」）。
3. **三层裁决边界**：
   - **第一层（机械拦截）**：直接淘汰复读循环、截断或畸形伪表格候选；
   - **第二层（可选评分器）**：本机装有视觉评分器时，对通过机械检查但分歧显著的候选做快速排序预筛；
   - **第三层（多模态原图裁决 vs 人工终审）**：多模态 Agent 对照高分辨率原图，**字迹清晰的普通 OCR 误识直接修正**（含补齐 OCR 遗漏的填空题短横线，源 Markdown 统一写为连续全角底线 `＿＿＿＿＿＿`）；凡原件自身模糊、污损遮挡、涂改歧义或疑似原书笔误无法 100% 唯一确认，**严禁私自猜写**，一律统一登记至单一真相源 `06_归档QA/source_defects.json`（含唯一 `defect_id`、原页码、类别、双引擎摘录、相对路径指针与 `<!-- DEFECT:D-XXX -->` 精确锚点）。

#### 第 5 步：全书重排初稿与一次性集中疑点核对（`04_原书疑点核对/`，用户决策 ③）

- 全书 100% 识别校验完成后，生成全书重排 PDF 初稿：
  - 题集/教辅中因模糊污损或原书矛盾无法唯一确认的内容，登记疑点、保留原文和题号，交由用户确认处置。通用构建器不自动删题或生成删题说明；任何删题策略须由项目显式授权；
  - 连续知识点笔记中局部涂改或疑似笔误，原地标注 `〔疑点 D-XXX〕`。
- **一次性集中核对台**：仅当全书存在原件自身疑点时，基于**全书原图 × 全书重排 PDF 初稿**一次性生成 `04_原书疑点核对/`（全书无原件疑点则直接跳过）：
  - 双击 `.bat` 拉起本地自动存档服务并在浏览器打开可拖拽分屏工作台（支持原图 × 重排 PDF 双页对照、两侧独立画红圈/红框/箭头、实时自动存档、其余未改项一键标「确认删除」）；
  - 点击 **「⚡ 一键批处理并复制指令给 Agent」**，自动合成带批注整页图与外扩局部高清裁片、写入 `feedback_manifest.json` 并同步 `source_defects.json`；
  - Agent 结合红圈裁片做二次防误读核实后，按精确锚点一次性批量回填修正。

#### 第 6 步：PDF + 纯净可读 Markdown 构建与硬性验收门禁（`05_最终交付/` + `06_归档QA/`）

实际命令分为 `build_deliverables.py --qa-out .../build_qa.json` → `audit_deliverables.py --md .../05_最终交付/markdown-with-picture/<项目名>.md --pdf .../05_最终交付/<项目名>.pdf --html .../print_stage.html --out .../content_audit.json` → `package_delivery.py --build-qa ... --audit-json ...` → `validate_project.py --stage delivery`；打包器才写 manifest／SHA／八份 QA 归档。完整参数与契约切换期脚本兼容说明见 [构建与 QA](build-and-qa.md)。`--profile default` 不施加题库规则；题库需显式 `--profile question-bank`。`--author` / `--subject` / `--version` / `--date` / `--meta-json` 统一封面，日期不随构建时钟变化。徽章默认待核验，已配置异源路线不代表已有实际证据。

最终成品输出至 `05_最终交付/`，只允许阅读与打印成品，不建 `pdf/`、`docx/`、`html/`、`json/` 包装子目录；打印编译 Markdown、轻量骨架 JSON 留在 `01_工程/`，中间层 HTML 固定写入 `01_工程/byproducts/print_stage.html`（严禁手改或混入交付目录，调整版式一律修改 `--print-css` / `--theme-css` 后重编）：

```text
05_最终交付/
├─ <项目名>.pdf                         # 打印成品；适用时可另附拼版打印 PDF
├─ delivery_manifest.json
├─ SHA256SUMS.txt
└─ markdown-with-picture/
   ├─ <项目名>.md                      # 纯净、零样式、完整可读 Markdown
   └─ image/
```

**交付前必须通过的验收门禁**：

1. **纯净 Markdown 交付稿**：`missing_images == 0`，所有图片采用 `image/文件名` 相对路径（推荐纯 ASCII 小写），填空横线统一使用全角 `＿＿＿＿＿＿`，语义块可使用 `> [!definition/theorem/example/solution/warning]`（大表格放正文顶层不嵌套进引用块），广告/页眉残留命中 `0`；标准 CommonMark/GFM、普通 `$` 数学定界符，**零 HTML/CSS/SVG 打印包装、内联样式或脚本杂质**。
2. **打印中间层 HTML（`01_工程/byproducts/print_stage.html`）**：仅作 PDF 渲染输入，图片与矢量图内联，`external_http_refs == 0`，不进入最终交付与 `SHA256SUMS.txt`。
3. **PDF**：页码连续、单调递增层级书签、平滑实心填空横线、`literal_dollar == 0`、`inverted_qmark == 0`、`raw_callout_tags == 0`，抽查关键公式/图表/表格渲染图无裁切重叠。
4. **目录纯净度**：`05_最终交付/` 无轻量骨架 `<项目名>.json`、打印编译 Markdown、`*.html`（仅请求 Word 时允许文件名 `<项目名>.docx`，仍从 `07_` 下游构建）；打印编译 `*.md`、骨架 JSON 与 `print_stage.html` 仅在 `01_工程/`。
5. **诚实口径**：结构检查、异源校验与渲染门禁通过不等同于「文字/公式准确率 ≥ 99.5%」；未经独立人工盲评时，所有 QA 报告与交付说明不得宣称具体准确率百分比。

#### 第 7 步：透明收工汇报、`07_` 数据包与唯一 Word 下游

写齐 `06_归档QA/` 全套审计清单后，向用户提交精简真实的最终交付报告，必须包含：

1. **成品路径、渲染门禁实测数据与异源校验标注**（含 `SHA256SUMS.txt` 复核结果）；
2. **本次实际有效总耗时（严格排除人工等待）及各阶段耗时拆分**（对应 `06_归档QA/stage_timings.json`）；
3. **云端 OCR 额度消耗与剩余（仅云端 A 路线汇报）**：列出本次调用平台、实际消耗页数/次数与实时查询到的剩余额度（未开放余额查询接口的平台则如实报已用页数并提醒在控制台核对；**纯本地 B 路线一律不汇报云端额度**）；
4. **本次扫描 Agent Token 消耗（换算为「亿」计数单位展示）**：基于真实日志汇总输入、输出与缓存读取量（对应 `06_归档QA/agent_token_usage.json`），纯本地路线可同步列出零 API 费用的本地 OCR 推理 Token 汇总；
5. **按需衔接 `07_` 与 Word**：收工末尾询问是否需要 `07_网页与知识库准备/` 通用数据包或 Word（`.docx`）；未获需求前不预建 `07_`。

若用户需要网页/知识库数据，生成 `07_`（单书扁平、多书 `--subdir`，**无 `full.md`**）并交付：`md/chapters/*.md`（带 `prev`/`next` 与 `../image/` 引用）、`md/image/`（有图时全 ASCII 小写，封面等前置图不得漏迁）、`json/manifest.json`（`files` 指向 `../md/chapters`、`../md/image`、`structured_content.json`、`search_index.json`，并记录 `downstream_docx`）、`json/structured_content.json`（保存完整正文/题目/选项/答案/解析）、可选 `json/search_index.json`（详见[web-export-spec.md](./web-export-spec.md)）。

若用户提出需要 Word，**必须**先明确告知“需要先生成 `07_`，`07_` 完成后立即构建 `.docx`”，再先生成完整 `07_`；Word 仅消费 `07_` 的 `md/chapters/*.md`、`json/structured_content.json` 与 `md/image/`，不从打印编译 HTML/Markdown 重跑 Pandoc。Word 成品统一落盘 `05_最终交付/<项目名>.docx`，执行 Word XML 静态全检（`literal_dollar == 0`、`literal_frac == 0`、`empty_omml_slots == 0`、`raw_callout_tags == 0`）与 **Microsoft Word COM → WPS COM → LibreOffice Headless** 静默渲染复测（`inverted_qmark == 0`、`literal_dollar == 0`）；无已安装引擎记 `degraded`，已安装引擎全部失败记 `fail`，未执行记 `not_run`，未知/借用 COM 实例不得隐藏或退出；`07_` 无插图时不留空 `md/image/`。

> **云端 OCR 与词典避坑（1.4.0–1.5.0 实测）**：
> - SoMark / SoPDF 必须 `output_formats=markdown,json`（`zip+markdown` 报 `code=1105`），安全分片 `<300 页 / <200 MB`；归档图片目录可能为单数 `image/`（而非 `images/`），切勿对已清洗灰度图重复执行 `clean_image()`。
> - SoMark `text_cross_page` 标记多数打在**段首块**而非续接块，跨页合并前必须按 `source_ref`（part/page/block）排序确定段首，且答案标号整段不跨页合并。
> - 异常中断后若分片 `job_submit.json` 出现全 `\x00` 空字节导致 `resume` 失败，删除该分片目录后重提可命中服务端缓存快速取回（如 PaddleOCR）。
> - 音标校验**禁用** `open-dict-data/ipa-dict/en_UK.txt`（eSpeak-NG 偏移重音脏数据），改用学习型权威英音词典（如 `skywind3000/ECDICT` `ecdict.csv`，MIT），并清洗条目内嵌反斜杠 `\`。

---

## 6. 执行前快速检查表

- [ ] 原 PDF 或原图文件夹已只读锁存至 `00_原始扫描件/`，原位未动且 SHA-256 一致
- [ ] 图片输入已完成自然排序、EXIF 校正、用户确认页序并无损合成为基准 PDF
- [ ] 已按「待识别总页数 × 10%」明确报出建议样页数并获用户决策
- [ ] 云端 A 路线已通过 `check` / `usage` 校验密钥与实时额度（绝不在聊天/日志中打印密钥）；稀缺平台未经授权不跑整本
- [ ] 本地 OCR（如启用）已核验 `/v1/models` 身份、独立端口无碰撞且严守显存串行释放；高精度本地模型仅做重点/抽检校验，不全量复跑
- [ ] 样页已先于全量识别与疑点核对交付，并获得用户「通过审批」（或如实记录跳过授权）
- [ ] 全书初稿完成后再一次性集中进 `04_原书疑点核对/`（仅记录原件真实疑点，未混入常规 OCR 修补）
- [ ] `05_最终交付/` 仅含打印 PDF（及适用拼版）、一份纯净完整 Markdown+image、`delivery_manifest.json` 与 `SHA256SUMS.txt`，无骨架 JSON、打印编译 Markdown、`*.html`（仅请求 Word 时允许文件名 `<项目名>.docx`）；PDF/HTML/表格几何门禁满足 `literal_dollar == 0`、`inverted_qmark == 0`、`raw_callout_tags == 0`、`missing_images == 0`
- [ ] 若用户请求 Word：已先强制告知 `07_` 前置且随后立即构建；`07_` 完整后仅由章节纯净 MD + 完整结构化 JSON + 有图时的 `image/` 生成 `.docx`，其他 DOCX 路线未使用
- [ ] 全项目无 `assets/` 目录、无项目外残留临时目录、无本机绝对路径硬编码写入清单；纯本地项目零 `03_云端*` 目录
- [ ] 收工报告完整包含有效总耗时及分阶段耗时、Agent Token 消耗（换算亿单位），以及云端额度消耗与剩余（仅云端 A 路线）
