# 完整执行流程图附件（云端路线 A & 纯本地路线 B）

本文档作为仓库主 `README.md` 的详细流程附件，展示 **云端路线 A** 与 **纯本地 OCR 路线 B** 的完整状态机视图，供深度用户与执行 Agent 按需查阅。

实际脚本命令、opt-in `--profile question-bank`、`--author` / `--subject` / `--version` / `--date` / `--meta-json`、证据徽章、核对台绑定与 Windows 编码说明见 [构建与 QA 参考](../skills/scan-doc-reflow/references/build-and-qa.md)。通用默认不施加题库规则；OCR 分片 `--start-page` / `--page-map` 与 resume 溯源见 [P1 说明](p1-reliability.md)。下图是任务流程，未运行的审阅、额度／Token 统计不会由构建器或打包器自动补成通过。

> **Word（`.docx`）强制提示规则**：只要用户提出需要 Word（`.docx`），Agent **必须**先明确告知：请求 `.docx` 需要先生成 `07_网页与知识库准备/`，且 `07_` 完成后会立即启动 `.docx` 构建。所有其他 `.docx` 生成路线均已移除，Word 只从 `07_` 的章节化纯净 Markdown、完整结构化 JSON 与 `image/` 下游构建。

- **橙色节点**：需要用户拍板的 3 个关键决策点；
- **红色节点**：降级模式与诚实标注分支；
- **绿色节点**：`05_最终交付/` 仅含 PDF 与一份纯净可读 Markdown 的默认交付，以及按需生成的 `07_` 数据源与唯一 Word 下游路线。

---

## 1. 云端路线 A（云端主力识别 + 本地重点精准校验）

```mermaid
flowchart TD
    Start(["开始：提供扫描 PDF 或图片文件夹"]) --> Prep["0. 准备检查：静默读取本机密钥目录 / 核验云端平台连通与实时余额 / 检测本机轻量 OCR 端口"]
    Prep --> S1["1. 原件只读锁存至 00_原始扫描件（图片自然排序 + 校方向 + 无损封 PDF + SHA-256）"]
    S1 --> TextCheck{"扫描 PDF 是否自带文字层？"}
    TextCheck -->|"是"| VisualSpot["抽查 3-5 页看图逐字核对"]
    VisualSpot -->|"文字层准确"| U1
    VisualSpot -->|"漏字/公式错位，弃用文字层"| U1
    TextCheck -->|"否 / 图片输入"| U1

    U1{"【用户决策 ①】确认页序、book_map 与样页数（默认报 总页数 × 10%，支持自定义）"}
    U1 -->|"确认样页范围"| SampleRun["2. 极速样页小闭环：仅切样页上传云端识别 + 校对，交付样页 PDF + 纯净可读样页 MD+image；编译稿/骨架 JSON/sample_print_stage 留 01_工程，不建 DOCX"]
    SampleRun --> U2{"【用户决策 ②】审阅样页：定版型风格 + 提前交代避坑与注意事项"}
    U2 -->|"需调整版式"| ReviseSample["旧样页归档至 改版记录/vN_说明/，按意见调整后重出样页"]
    ReviseSample --> U2

    U2 -->|"通过审批"| QualitySplit{"3. 扫描画质体检分流"}
    QualitySplit -->|"常规 / 高清扫描（默认）"| LosslessSplit["无损按平台大小与页数上限拆片上传"]
    QualitySplit -->|"重度脏扫描（歪斜/黑边/极暗）"| CleanPack["纠偏去黑边增强后控体积直接打包分片（水印压字不硬擦）"]

    LosslessSplit --> CloudAll["全量云端串行识别（复用样页缓存、断网优先 resume 续拉）→ 归档 03_云端原始产物_from-平台名"]
    CleanPack --> CloudAll

    CloudAll --> MechCheck["4. 全书机械预检 + 像素级作答横线扫描（拦截奇数美元符、未闭合公式、复读、页眉广告与缺图）"]
    MechCheck --> HardwareCheck{"本机是否具备官方轻量本地 OCR？"}

    HardwareCheck -->|"是（推荐完整模式）"| LocalVerify["本地精准狙击校验（不全量复跑）：仅复核机械报错页 + 公式/跨页表格难页 + 定比随机抽检页"]
    HardwareCheck -->|"否（低配硬件降级）"| Degrade["跳过本地复识别，标注【未经异源校验】"]

    LocalVerify --> Decide["三层裁决 + 导图转图：机械拦截 → 可选评分器预筛 → 多模态直修清错字；render_html_mindmap 生成高清导图"]
    Degrade --> DraftFull
    Decide --> DraftFull["5. 全书重排初稿生成，并汇总原件自身模糊/涂改/笔误至 06_归档QA/source_defects.json"]

    DraftFull --> HasDefects{"全书是否存在原件自身疑点？"}
    HasDefects -->|"无原件疑点"| BuildFinal
    HasDefects -->|"存在原件疑点"| Workbench["一次性生成 04_原书疑点核对（book_map 前言/目录映射 × 原图与重排 PDF 双页对照工作台）"]
    Workbench --> U3{"【用户决策 ③】双击 .bat/.sh 集中核对、红圈批注 → 一键批处理复制指令发给 Agent"}
    U3 --> ApplyFix["Agent 二次核验红圈局部裁片防误读 → 按锚点批量回填修正并同步疑点状态"]
    ApplyFix --> BuildFinal

    BuildFinal["6. 构建 05_最终交付：打印 PDF（可含拼版）+ 一份纯净完整 Markdown+image；编译 MD/骨架 JSON/print_stage 留 01_工程"]
    BuildFinal --> QA["PDF / 打印 HTML / 表格几何 / 写字横线 + 纯净 Markdown 无包装杂质硬门禁"]
    QA -->|"发现渲染或几何异常"| FixQA["单向回改 Markdown 或 --print-css / --theme-css，严禁手改 print_stage.html"]
    FixQA --> BuildFinal
    QA -->|"实测检查完成"| Package["audit_deliverables --html → package_delivery：QA 归档 + manifest + 完整 SHA256SUMS；validate_project --stage delivery"]
    Package -->|"检查状态与证据"| Report(["完成默认交付：如实报告 PDF+纯净 MD、pass/warn + 耗时 + 已测额度/Token；询问 07 数据包或 Word"])
    Report --> Ask{"用户需要 07 或 Word？"}
    Ask -->|"否"| Done(["结束"])
    Ask -->|"网页 / 知识库"| Export07["生成 07_网页与知识库准备/（单书扁平/多书 --subdir）：md/chapters + md/image + json/manifest + json/structured_content + json/search_index（无 full.md）"]
    Ask -->|"Word：必须先强制告知 07 前置"| Export07
    Export07 -->|"仅网页 / 知识库"| Done
    Export07 -->|"用户要求 Word"| WordBuild["仅从 07 的 md/chapters + structured_content.json + md/image 构建 DOCX，成品落盘 05_最终交付/<项目名>.docx，并执行 4 级 Word QA"]
    WordBuild --> Done

    style U1 fill:#fff7ed,stroke:#ea580c,stroke-width:2px,color:#9a3412
    style U2 fill:#fff7ed,stroke:#ea580c,stroke-width:2px,color:#9a3412
    style U3 fill:#fff7ed,stroke:#ea580c,stroke-width:2px,color:#9a3412
    style Degrade fill:#fef2f2,stroke:#dc2626,stroke-width:1.5px,color:#991b1b
    style BuildFinal fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style QA fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style Export07 fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style WordBuild fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style Report fill:#dcfce7,stroke:#15803d,stroke-width:2px,color:#14532d
```

---

## 2. 纯本地 OCR 路线 B（不依赖云端 OCR 平台）

```mermaid
flowchart TD
    Start(["开始：提供扫描 PDF 或图片文件夹（不依赖云端 OCR）"]) --> EnvCheck["0. 本地环境自检：核验独立端口 /v1/models 身份（拦截 Ollama 碰撞）与当前可用显存"]
    EnvCheck --> Lock["1. 原件只读锁存至 00_原始扫描件（图片自然排序 + 校方向 + 无损封 PDF + SHA-256）"]
    Lock --> TextLayer{"扫描 PDF 是否自带文字层？"}
    TextLayer -->|"是"| SpotText["抽查 3-5 页看图逐字核对"]
    SpotText -->|"漏字/公式错位，弃用文字层"| U1
    SpotText -->|"文字层准确"| U1
    TextLayer -->|"否 / 图片输入"| U1

    U1{"【用户决策 ①】确认页序、book_map 与样页数（默认报 总页数 × 10%，支持自定义）"}
    U1 -->|"确认样页范围"| SampleRun["2. 极速样页小闭环：仅对样页运行本地 OCR（跑完即释显存），交付样页 PDF + 纯净可读样页 MD+image；编译稿/骨架 JSON/sample_print_stage 留 01_工程，不建 DOCX"]
    SampleRun --> U2{"【用户决策 ②】审阅样页：定版型 + 提前交代避坑注意事项 + 敲定 B1/B2 主副策略"}
    U2 -->|"需调整版式"| ReviseSample["上一版归档至 改版记录/vN_说明/，按意见调整后重出样页"]
    ReviseSample --> U2

    U2 -->|"通过审批"| PreMask["3. 本地预处理与横线扫描：页眉日期格掩膜 + 连通域插图预筛 + 像素级作答横线扫描"]
    PreMask --> PrimaryRun["启动本地主引擎全量识别（复用样页缓存 + 全块台账/跨页表候选 + repetition_penalty 自动重试）"]
    PrimaryRun --> Free1["彻底停止主引擎并核验显存完全释放"]
    Free1 --> ModeCheck{"本机是否具备第二款不同架构本地 OCR？"}

    ModeCheck -->|"是（B1 满配双引擎串行）"| RiskFilter["4. 机械预检筛选风险页：拦截报错页 + 公式/跨页表格密集页 + 疑似漏段页 + 定比随机抽检页"]
    RiskFilter --> VerifyRun["串行启动高精度第二引擎仅校验筛出页（绝不全量复跑）→ 完成后立刻停止释放显存"]
    VerifyRun --> Decide["三层裁决 + 导图转图：机械淘汰异常 → 可选评分器 → 多模态修清错字；render_html_mindmap 生成高清导图"]

    ModeCheck -->|"否（B2 单模型轻量化降级）"| MechOnly["4. 全书脚本与结构机械校验（严禁同模型复跑），标注【未经异源校验】"]
    MechOnly --> DraftFull
    Decide --> DraftFull["生成全书重排初稿，并将原件自身模糊/涂改/疑似笔误汇总至 06_归档QA/source_defects.json"]

    DraftFull --> HasDefects{"全书是否存在原件自身疑点？"}
    HasDefects -->|"无原件疑点"| BuildFinal
    HasDefects -->|"存在原件疑点"| Workbench["5. 一次性生成 04_原书疑点核对（book_map 映射 × 原图与重排 PDF 双页对照台，零云端字样）"]
    Workbench --> U3{"【用户决策 ③】双击 .bat/.sh 集中核对、红圈批注 → 一键批处理复制指令发给 Agent"}
    U3 --> ApplyFix["Agent 二次核验红圈局部裁片防误读 → 按锚点批量回填修正并同步疑点状态"]
    ApplyFix --> BuildFinal

    BuildFinal["6. 构建 05_最终交付：打印 PDF（可含拼版）+ 一份纯净完整 Markdown+image；编译 MD/骨架 JSON/print_stage 留 01_工程"]
    BuildFinal --> QA["PDF / 打印 HTML / 表格几何 / 写字横线 + 纯净 Markdown 无包装杂质硬门禁"]
    QA -->|"发现渲染或几何异常"| FixQA["单向回改 Markdown 或 --print-css / --theme-css，严禁手改 print_stage.html"]
    FixQA --> BuildFinal
    QA -->|"实测检查完成"| Package["audit_deliverables --html → package_delivery：QA 归档 + manifest + 完整 SHA256SUMS；validate_project --stage delivery"]
    Package -->|"检查状态与证据"| Report(["完成默认交付：如实报告 PDF+纯净 MD、pass/warn + 耗时 + 本地 Token（无云端额度）；询问 07 数据包或 Word"])
    Report --> Ask{"用户需要 07 或 Word？"}
    Ask -->|"否"| Done(["结束"])
    Ask -->|"网页 / 知识库"| Export07["生成 07_网页与知识库准备/（单书扁平/多书 --subdir）：md/chapters + md/image + json/manifest + json/structured_content + json/search_index（无 full.md）"]
    Ask -->|"Word：必须先强制告知 07 前置"| Export07
    Export07 -->|"仅网页 / 知识库"| Done
    Export07 -->|"用户要求 Word"| WordBuild["仅从 07 的 md/chapters + structured_content.json + md/image 构建 DOCX，成品落盘 05_最终交付/<项目名>.docx，并执行 4 级 Word QA"]
    WordBuild --> Done

    style U1 fill:#fff7ed,stroke:#ea580c,stroke-width:2px,color:#9a3412
    style U2 fill:#fff7ed,stroke:#ea580c,stroke-width:2px,color:#9a3412
    style U3 fill:#fff7ed,stroke:#ea580c,stroke-width:2px,color:#9a3412
    style MechOnly fill:#fef2f2,stroke:#dc2626,stroke-width:1.5px,color:#991b1b
    style BuildFinal fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style QA fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style Export07 fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style WordBuild fill:#f0fdf4,stroke:#16a34a,stroke-width:2px,color:#166534
    style Report fill:#dcfce7,stroke:#15803d,stroke-width:2px,color:#14532d
```

## 3. 实际构建与验收状态

使用 [参考中的四步命令](../skills/scan-doc-reflow/references/build-and-qa.md#构建--内容审计--打包--验收)：构建器写 `--qa-out .../build_qa.json`，内容审计写 `--out .../content_audit.json`，打包器读取两者，最后交付验证检查全覆盖哈希、QA 绑定与 `05_最终交付/` 纯净度。默认门禁只针对打印 PDF、纯净可读 Markdown 及 `01_工程/` 打印中间层；`05_` 出现骨架 JSON、打印编译 Markdown、HTML 或 `.docx` 均不符合 1.3.0 交付契约。`fail` 阻断；`warn` 是提示，`degraded` 表示能力降级，`not_run` 表示分项未执行。

`07_` 的常规网页/知识库导出按需执行；只有用户请求 Word 时才进入下游 Word 构建与 4 级 QA（静态 XML + Word / WPS / LibreOffice 静默渲染）。无已安装 Office 渲染器记 `degraded`，已安装引擎全部渲染失败记 `fail`，未请求或未执行记 `not_run`。默认（未请求 Word）`05_最终交付/` 不构建 `.docx`；一旦请求 Word，成品 `<项目名>.docx` 统一落盘 `05_最终交付/`（仍严格从 `07_` 下游构建）。

异源徽章依据 `--verification-json` 的实际范围和干净交付 Markdown／书名／版本绑定；只抽检的证据标为异源抽检，无证据为待核验。历史样页接入需要有效绑定或带原因的显式覆盖，原图缓存失配会从锁定 PDF 重渲染。显示日期由 `--date` / meta-json 提供，实际构建时间只记录在审计时间戳中；现有脚本的契约迁移兼容细节以 [build-and-qa.md](../skills/scan-doc-reflow/references/build-and-qa.md) 与 [p1-reliability.md](p1-reliability.md) 为准。
