# 纯本地 OCR 扫描重排指南

> **适用对象**：希望**不依赖任何云端 OCR 平台**，将扫描版教材、讲义、论文 PDF 或成组学习笔记图片，在本机完成识别、校对与高质量重排（默认交付阅读打印 PDF + 一份纯净、零样式、完整可读的 Markdown+图片包；按需生成 `07_网页与知识库准备/`，且 Word 只能从 `07_` 下游构建）的普通用户与执行 Agent。
> 项目目录结构请同步参照[folder-spec.md](./folder-spec.md)。

> **Word（`.docx`）强制提示规则**：只要用户提出需要 Word（`.docx`），Agent **必须**先明确告知用户：请求 `.docx` 需要先生成 `07_网页与知识库准备/`，且 `07_` 完成后会立即启动 `.docx` 构建。所有其他 `.docx` 生成路线均已移除。

---

## 1. 定位与边界说明

### 1.1 为什么选择纯本地 OCR 路线

- **原件不上传第三方 OCR 平台**：扫描页面原图与整本 PDF 均在本机完成光学识别，无需注册云端 OCR 账号，不受每日/每月云端页数配额或 200 MB 上传分片限制，适合私有讲义、手写笔记或大批量反复调试场景。
- **诚实隐私与联网边界**：本指南中的“纯本地 OCR”严格指 **OCR 图像识别引擎运行在本机、页面原图不发往外部 OCR 平台**；但若你使用的编排 Agent 运行在云端大模型服务上，执行过程中的指令文本与 Agent 核对原图时的局部裁片仍需联网并经过对应 Agent 服务商（仅当编排 Agent 本身亦部署在本地时，才构成全链路断网离线）。

### 1.2 四条基本红线

1. **原件只读锁定**：原始 PDF 或原图文件夹留在原位不动、不改名、不修改；开工先完整复制锁存至 `<项目名>/00_原始扫描件/` 并核对 SHA-256。
2. **路线彻底隔离**：纯本地项目内**严禁建立** `03_云端原始产物_from-*` 或任何包含云端平台标识的目录；最终交付报告与 `06_归档QA/` 亦不汇报云端 OCR 额度项。
3. **相对路径与目录洁癖**：项目内所有 JSON 清单统一采用相对 `<项目名>` 的正斜杠路径，不写入含盘符或用户名的本机绝对路径；临时质检与实验产物统一收容至 `01_工程/byproducts/`，不在项目目录外散落 `_preview`、`_tools` 等目录。
4. **严禁单模型冒充异源校验**：绝不允许把同一款本地 OCR 模型对同一页重复跑两遍并标注为“异源校验”。

---

## 2. 本地引擎组合与显存串行策略

### 2.1 两种运行档位

| 档位 | 适用硬件与场景 | 引擎分工策略 | 交付校验标注 |
|---|---|---|---|
| **B1 双引擎串行模式（推荐满配）** | 独立显卡（如 8 GB+ 显存），本机装有两款不同架构轻量视觉 OCR | **默认（速度均衡）**：速度型本地视觉 OCR（如 0.9B 级 PaddleOCR-VL）主跑全量 → 释放显存 → 高精度官方原版轻量 OCR（如 BF16 0.8B）**仅针对风险页、公式/表格密集页及定比抽检页做精准异源校验与救场**（绝不无脑全量复跑慢引擎）。<br>**可选（短文档/重手写高精度优先）**：根据样页对比，也可改为高精度引擎主跑（配合去页眉掩膜防伪表格）+ 速度型引擎极速全量扫漏。 | 标注 **「已通过本地双引擎异源校验」** |
| **B2 单模型轻量化降级模式** | 显存有限或本机仅部署了 1 款本地 OCR 模型 | 单引擎跑全量 + 全书脚本机械检查与渲染门禁（不重复跑第二遍） | 必须标注 **「未经异源校验」** |

### 2.2 可选组件：本地多候选视觉评分器

如果本机另行部署了轻量多候选 OCR 质量评分服务（如 MiniCPM-OCR Jev 类视觉裁判服务），可作为 **可选辅助组件** 接入：

- **定位**：当两款本地 OCR 在某页均通过机械检查、但文本内容出现明显分歧时，按需串行启动评分器，结合原图与候选渲染图做快速排序预筛（单次评分通常仅需数秒）。
- **边界**：评分器**不可绕过机械拦截**（已发生复读死循环或截断的候选须先被脚本淘汰），在密集手写场景下绝对分值区分度较窄，仅作排序参考，**不得替代多模态原图核对或人工疑点终审**。

### 2.3 本地服务部署与显存安全守则

1. **官方原版 BF16 优先**：涉及密集数学公式、上下标、矩阵与手写符号时，应直接运行官方原版推理服务端；避免使用经重度量化易引发公式漏转置或括号变化的非官方 GGUF / Ollama 封装替代官方原版。
2. **独立端口与身份核验**：不同本地模型分配互不冲突的本地端口（例如主引擎、校验引擎与可选评分器各用独立端口）。脚本连接 `http://127.0.0.1:<端口>/v1` 前，除检查健康状态外，**必须验证 `/v1/models` 返回的模型标识，并主动拦截 Ollama 端口碰撞**。
3. **消费级显卡严格串行释放显存**：8 GB 级显卡切勿同时常驻两个以上本地视觉模型，须严格执行「启动引擎 1 跑完 → 彻底停止进程并确认显存恢复 → 再启动引擎 2 → 跑完停止释放显存」。

---

## 3. 端到端完整执行流程

```mermaid
flowchart TD
    Start(["开始：提供扫描 PDF 或图片文件夹"]) --> CheckEnv["0. 核验本地 OCR 目录、独立端口与显存状态"]
    CheckEnv --> Lock["1. 原件只读锁存至 00_原始扫描件（图片自然排序 + 校方向 + 无损封 PDF + SHA-256）"]
    Lock --> TextLayer{"PDF 是否含文字层？"}
    TextLayer -->|"是"| SpotText["抽查 3-5 页看图逐字核对"]
    SpotText -->|"不准，弃用文字层"| U1
    SpotText -->|"准确"| U1
    TextLayer -->|"否 / 图片输入"| U1

    U1{"【用户决策 ①】确认页序、book_map（含前言/目录映射）与样页数（默认报 总页数 × 10%）"}
    U1 -->|"确认样页范围"| SampleOCR["2. 极速样页小闭环：仅对样页运行本地 OCR，交付样页 PDF + 纯净可读样页 MD+image；编译稿/骨架 JSON/sample_print_stage 留 01_工程，不建 DOCX"]
    SampleOCR --> U2{"【用户决策 ②】审阅样页：定版型 + 提前交代避坑注意事项 + 敲定 B1/B2 主副策略"}
    U2 -->|"需调整版式"| ReviseSample["上一版归档至 改版记录/vN_说明/，调整后重出样页"]
    ReviseSample --> U2

    U2 -->|"通过审批"| PreMask["3. 预处理与横线扫描：页眉日期格掩膜 + 连通域插图预筛 + 像素级作答横线扫描"]
    PreMask --> PrimaryRun["启动本地主引擎全量识别（复用样页缓存 + 全块台账/跨页表候选 + repetition_penalty 自动重试）"]
    PrimaryRun --> Free1["停止主引擎并核验显存完全释放"]
    Free1 --> ModeCheck{"是否启用 B1 双引擎异源校验？"}

    ModeCheck -->|"是（B1 满配）"| RiskFilter["机械预检筛选风险页：拦截报错页 + 公式/跨页表格密集页 + 疑似漏段页 + 定比随机抽检页"]
    RiskFilter --> VerifyRun["串行启动高精度第二引擎仅校验筛出页面（不全量复跑）→ 完成后停止释放显存"]
    VerifyRun --> Decide["4. 三层裁决 + 导图转图：机械拦截 → 可选评分器 → 多模态修清错字；render_html_mindmap 生成高清导图"]

    ModeCheck -->|"否（B2 单模型降级）"| MechOnly["全书脚本与结构机械校验，标注【未经异源校验】"]
    MechOnly --> DraftFull
    Decide --> DraftFull["生成全书重排初稿，并将原件自身模糊/涂改/疑似笔误汇总至 06_归档QA/source_defects.json"]

    DraftFull --> HasDefects{"全书是否存在原件自身疑点？"}
    HasDefects -->|"无原件疑点"| BuildFinal
    HasDefects -->|"存在原件疑点"| Workbench["5. 一次性生成 04_原书疑点核对（book_map 前言/目录映射 × 原图与重排 PDF 双页对照台）"]
    Workbench --> U3{"【用户决策 ③】双击 .bat/.sh 集中核对、红圈批注 → 一键批处理复制指令发给 Agent"}
    U3 --> ApplyFix["Agent 二次核验红圈裁片防误读 → 按精确锚点批量回填修正并同步疑点状态"]
    ApplyFix --> BuildFinal

    BuildFinal["6. 构建 05_最终交付：打印 PDF（可含拼版）+ 一份纯净完整 Markdown+image；编译 MD/骨架 JSON/print_stage 留 01_工程"]
    BuildFinal --> RenderQA["PDF / 打印 HTML / 表格几何 / 写字横线 + 纯净 Markdown 无包装杂质硬门禁"]
    RenderQA -->|"发现渲染或几何异常"| FixFormula["单向回改 Markdown 或 --print-css / --theme-css，严禁手改 print_stage.html"]
    FixFormula --> BuildFinal
    RenderQA -->|"实测检查完成"| Package["audit_deliverables --html → package_delivery：QA 归档 + manifest + 全量 SHA256SUMS；validate_project --stage delivery"]
    Package -->|"核验通过"| Report(["完成默认交付：如实回报 PDF+纯净 MD、pass/warn + 耗时 + 本地 Token；询问 07 数据包或 Word"])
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
    style Export07 fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style WordBuild fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style Report fill:#dcfce7,stroke:#15803d,stroke-width:2px,color:#14532d
    style MechOnly fill:#fef2f2,stroke:#dc2626,stroke-width:1.5px,color:#991b1b
    style BuildFinal fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style RenderQA fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style Package fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style Done fill:#dcfce7,stroke:#15803d,color:#14532d
```

---

## 4. 各阶段操作细则与实战防线

### 第 1 步：资料体检、锁源与动态样页数决策

1. **输入归一化**：
   - **PDF 输入**：检查页数、加密状态与文字层；若自带第三方文字层，须抽查 3–5 页看图逐字比对，发现漏字或公式错位立即弃用文字层。
   - **图片文件夹输入**：按自然排序排列，请用户确认顺序后修正 EXIF 方向，原图锁存进 `00_原始扫描件/raw_images/`，同时无损封装出基准 `00_原始扫描件/<项目名>.pdf`。
2. **建立 `book_map.json`**：明确正文起止页、印刷页码偏移与需剔除的空白页/广告页。
3. **动态样页报价**：直接按 **待识别总页数 × 10%** 算出建议样页页数，明确报给用户决策；若用户有特殊页数或指定代表页要求，完全按用户意愿执行。

### 第 2 步：极速先出样页定版型（在全量识别与疑点核对之前）

- **绝不先跑全量，样页期不建 DOCX**：只针对刚敲定的样页运行本地 OCR，交付 **样页 PDF + 纯净可读样页 `markdown-with-picture/<项目名>.md` + `image/`** 与预览图到 `02_样页审阅/`。样页打印编译 Markdown 与轻量骨架 JSON 留在 `01_工程/01_样页/05_排版构建/`，`sample_print_stage.html` 落盘至 `01_工程/byproducts/`，三者不得进入 `02_样页审阅/`；此阶段**不建立**全书疑点核对台。
- **样页三大价值**：① 确认字号、行距、公式、表格与插图风格；② 让用户提前指出整本书的避坑与注意事项（如页眉格干扰、专业符号习惯、模糊题处理口径）；③ 顺带对比两款本地引擎在本书上的表现，决定全量采用「速度型主跑 + 高精度精准校验」还是「高精度主跑 + 速度型补漏」。
- **审批门控**：样页如需修改，将上一版快照归档至 `02_样页审阅/改版记录/vN_说明/`；**未经用户明确通过审批，不得启动全量识别**。

### 第 3 步：预处理防线、全量识别与精准异源校验

1. **防伪表格掩膜与插图预筛**：
   - 笔记本纸顶部印刷日期栏（如星期方格）或扫描页固定页眉横线，容易诱发部分视觉 OCR 把整页正文误输出为畸形表格标记（如 `<fcel>` 或宽表格）。针对此类扫描件，可在喂入模型前对固定页眉印刷带做轻度裁切或掩膜屏蔽；
   - 含大量几何/电路/架构图的教材，可用 OpenCV 连通域预筛提前标出疑似插图页，不依赖 OCR 模型自报图位；
   - 水印或印章直接压在公式/正文上时，**严禁二值化涂抹或硬擦**，保持清晰原貌留待后续核对。
2. **落盘前自动机械拦截与防复读重试**：
   - 本地 OCR 脚本在逐页写入 `01_工程/02_全书/02_本地OCR/raw_by_page/` 前，实时检查以下高发异常：
     - 生成被 `max_tokens` 截断（`finish_reason == "length"`）；
     - 复读死循环（短子串连续重复或行唯一率过低）；
     - 单行出现奇数个未转义 `$`；
     - `\begin{...}` 与 `\end{...}` 环境未成对闭合。
   - 命中严重截断或复读时，自动启用温和采样配合**重复惩罚参数（`repetition_penalty`，如 `1.15–1.20`）**单次重试（必要时可上下分半裁图重识），并将全部重试遥测如实写入 `*.jsonl`。
3. **显存串行释放与精准异源校验（B1）**：
   - 全量主识别自动复用样页缓存；结束后彻底停止主引擎并核验显存释放。
   - 启动第二款高精度引擎，**只校验筛出的重点页**：机械拦截报错页、公式/表格密集页、字符数异常偏低疑似漏段页、手写涂改页，以及普通页按固定随机种子抽检（如 10%–20%）；校验完毕立刻停止服务释放显存。

### 第 4 步：三层裁决、插图重绘与全书初稿

1. **三层裁决分工**：
   - **第一层（机械拦截）**：直接淘汰存在复读循环、截断或畸形伪表格的劣质候选；
   - **第二层（可选评分器）**：若已部署多候选评分器且两候选均通过机械检查，可做块级打分辅助排序；
   - **第三层（多模态原图裁决 vs 人工终审）**：多模态 Agent 对照高分辨率原图，**字迹清晰的普通 OCR 误识（漏字、错符号、漏段、填空题漏短横线）直接修正，不混入原书疑点**（填空横线统一写为连续全角底线 `＿＿＿＿＿＿`）；只要原图本身模糊、污损遮挡、涂改歧义或疑似原书笔误无法 100% 唯一确认，**严禁私自猜测**，全部统一登记至单一真相源 `06_归档QA/source_defects.json`。
2. **图表与表格标准**：
   - 原理框图、架构图、流程图可采用矢量 SVG 重绘（带完整 `viewBox` 且不写死全画布纯白底框；Markdown/PDF 原生矢量呈现，`07_` 将高清图片资产统一纳入 `image/`，供下游 Word 以足够分辨率嵌入）；真实照片或复杂手绘图按原图高清裁切放入交付 `markdown-with-picture/image/`（推荐纯 ASCII 小写文件名，禁止建 `assets/` 目录）。打印编译 Markdown 与轻量骨架 JSON 仅留 `01_工程/`。
   - 所有表格统一重构为原生表格（大表格放正文顶层，不嵌套进引用块内）；定义/定理/例题/解答/易错点可使用 `> [!definition/theorem/example/solution/warning]` 语义块。

### 第 5 步：全书集中疑点核对（`04_原书疑点核对/`）

- 当全书 100% 识别校验并生成重排 PDF 初稿后，若 `06_归档QA/source_defects.json` 中存在原件自身疑点，一次性生成 `04_原书疑点核对/` 双页对照工作台（全书无疑点时直接跳过此步）：
  - 双击目录内 `.bat` 拉起本地自动存档服务并在浏览器打开分屏界面（左栏为疑点列表与双本地引擎摘录对照，右栏默认 **原图 × 全书重排 PDF** 左右并排，支持拖拽调宽与两侧独立红笔/红框/箭头批注）；
  - 全部核完点击 **「⚡ 一键批处理并复制指令给 Agent」**，本地服务自动合成红圈标注图与外扩局部高清裁片、输出 `feedback_manifest.json` 并同步真相源；
  - Agent 结合红圈裁片做二次防误读核实后，按精确锚点一次性回填修订。

### 第 6 步：PDF + 纯净可读 Markdown 构建、公式防线与硬性验收门禁

最终成品纯净输出至 `05_最终交付/`，只允许打印 PDF（及适用拼版 PDF）、一份 `markdown-with-picture/<项目名>.md` + `image/`、`delivery_manifest.json` 与 `SHA256SUMS.txt`；单文件外层平铺，无 `pdf/`、`docx/`、`html/`、`json/` 包装目录，零 `*.html`、零轻量骨架 `<项目名>.json`、零打印编译 Markdown；仅当用户请求 Word 时额外落盘 `<项目名>.docx`（仍从 `07_` 下游构建）。打印编译 Markdown、骨架 JSON 固定留在 `01_工程/`；打印中间层 HTML 固定写入 `01_工程/byproducts/print_stage.html` 且严禁手改。

实际执行 `build_deliverables.py --qa-out .../build_qa.json` → `audit_deliverables.py --md .../05_最终交付/markdown-with-picture/<项目名>.md --pdf .../05_最终交付/<项目名>.pdf --html .../print_stage.html --out .../content_audit.json` → `package_delivery.py --project ... --book ... --build-qa ... --audit-json ...` → `validate_project.py --stage delivery`。构建器写 PDF、纯净 Markdown、打印 HTML 与实测报告，打包器写 manifest、SHA 与八份归档；详细命令、状态、UTF-8 BOM／Windows shell 编码及脚本迁移兼容说明见 [build-and-qa.md](build-and-qa.md)。

通用默认 `--profile default` 不套题库规则，题库需显式 `--profile question-bank` 或配置。统一 `--author` / `--subject` / `--version` / `--date` / `--meta-json`；显示日期与 `generated_at` 分开。显式本地单路配置无异源证据时标 `仅本地单路待复核`，B1 也须有绑定当前干净 Markdown、书名、版本的实际证据才获得异源校验／抽检徽章。核对台拒绝无绑定旧样页，绑定骨架留 `01_工程/`；原图缓存核对源 PDF 哈希、页码和图片哈希后复用。

#### 硬性验收门禁

1. **纯净 Markdown 交付稿**：`missing_images == 0`，全部采用 `image/文件名` 相对引用，标准 CommonMark/GFM、普通 `$` 数学定界符、填空横线统一全角 `＿＿＿＿＿＿`，广告/页眉残留命中 `0`，**零 HTML/CSS/SVG 打印包装、内联样式或脚本杂质**。
2. **打印中间层 HTML（`01_工程/byproducts/print_stage.html`）**：仅作 PDF 渲染输入，不进入交付目录，`external_http_refs == 0`。
3. **PDF**：单调书签层级正常，平滑实心填空横线、`literal_dollar == 0`、`inverted_qmark == 0`、`raw_callout_tags == 0`，关键图表页抽查无重叠裁切。
4. **目录纯净度**：`05_最终交付/` 无轻量骨架 JSON、打印编译 Markdown、`*.html`（仅请求 Word 时允许文件名 `<项目名>.docx`，仍从 `07_` 下游构建）；上述工程物仅在 `01_工程/`。
5. **公式写法防线**：禁止跨行单 `$...$`；中文行文中的孤立运算符（如 `$=$`、`$+$`、`$= 1$`、`$\rightarrow$`）不要单独包进 `$...$`，避免下游 Word 的 LibreOffice StarMath 产生 `¿`。上游修复须回改工程编译源并重建干净交付稿。
6. **诚实口径**：未做独立人工盲评时，绝不宣称具体文字/公式准确率百分比。

### 第 7 步：收工汇报、`07_` 数据包与唯一 Word 下游

写齐 `06_归档QA/` 后向用户提交精简真实报告（**不汇报云端 OCR 额度**）：

1. **成品与哈希核验**：列出 `05_最终交付/` 的 PDF + 纯净 Markdown、文件规模、渲染与几何门禁实测指标及校验徽章；
2. **本次实际有效总耗时与分阶段耗时**：严格扣除人工审阅与等待时间，列出初始化、主引擎识别、显存切换、异源校验、样页审阅与全书构建质检各阶段；
3. **Token 消耗统计（换算「亿」单位）**：基于真实日志汇报 Agent 输入/输出/缓存读取 Token，以及本机 OCR 引擎推理 Token 汇总（零云端 OCR API 费用）；
4. **按需询问 `07_` 或 Word**：收工末尾询问是否需要 `07_网页与知识库准备/` 或 Word（`.docx`）；未获需求前不预建 `07_`。

若用户需要网页/知识库数据，生成 `07_`（单书扁平、多书 `--subdir`，**无 `full.md`**）：`md/chapters/*.md`（带 `prev`/`next` 与 `../image/`）、`md/image/`（有图时全 ASCII 小写，封面等前置图不得漏迁）、`json/manifest.json`（`files` 指向 `../md/chapters`、`../md/image`、`structured_content.json`、`search_index.json` 并记录 `downstream_docx`）、`json/structured_content.json`（保存完整正文/题目/选项/答案/解析）、可选 `json/search_index.json`（详见[web-export-spec.md](./web-export-spec.md)）。

若用户提出需要 Word，**必须**先明确告知“需要先生成 `07_`，`07_` 完成后立即启动 `.docx` 构建”，再先生成完整 `07_`；Word 仅消费 `07_` 的 `md/chapters/*.md`、`json/structured_content.json` 与 `md/image/`，成品统一落盘 `05_最终交付/<项目名>.docx`，绝不从打印编译源或样页直接生成。下游 Word 执行纯 Python XML 静态全检（`literal_dollar == 0`、`literal_frac == 0`、`empty_omml_slots == 0`、`raw_callout_tags == 0`、孤立运算符与插图媒体完整）与 **Microsoft Word COM → WPS COM → LibreOffice Headless** 静默渲染复测（`inverted_qmark == 0`、`literal_dollar == 0`）；无已安装渲染器记 `degraded`，已安装引擎全部失败记 `fail`，未执行记 `not_run`，借用/未知 COM 实例不得隐藏或退出；`07_` 无插图时不留空 `md/image/`。

---

## 5. 执行前快速自检表

- [ ] 原件已只读锁存至 `00_原始扫描件/`，原位未动且 SHA-256 一致
- [ ] 已按「待识别总页数 × 10%」向用户明确报出样页数并获确认
- [ ] 本地 OCR 服务端均已核验为官方原版、端口互不冲突且避开 Ollama 碰撞
- [ ] 8 GB 级显卡严格遵守串行启停显存释放原则，绝不双模型同时常驻
- [ ] 样页已先于全量识别与疑点核对交付，并获得用户「通过审批」
- [ ] `01_工程/02_全书/` 已开启落盘机械拦截与防复读重试；B1 校验仅狙击风险/抽检页
- [ ] 原件自身疑点已统一登记于 `06_归档QA/source_defects.json`，未混入常规 OCR 修补
- [ ] `05_最终交付/` 仅含打印 PDF（及适用拼版）、一份纯净完整 Markdown+image、`delivery_manifest.json` 与 `SHA256SUMS.txt`，无骨架 JSON、打印编译 Markdown、`*.html`（仅请求 Word 时允许文件名 `<项目名>.docx`），并满足 PDF/HTML/表格几何与纯净 Markdown 门禁
- [ ] 全项目零 `03_云端*`、零 `assets/`、零本机绝对路径硬编码；如请求 Word，已先强制告知 `07_` 前置并由完整 `07_` 下游构建及验收
- [ ] 收工报告完整包含有效总耗时及分阶段耗时、Agent 与本地 OCR Token 消耗（含亿单位），且不含云端额度项
