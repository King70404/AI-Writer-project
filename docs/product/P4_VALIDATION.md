# P4 用工程和真实创作分别验证 · 实施记录

适用范围见[任务表](LONGFORM_CREATION_TASKS.md#p4)，验收设计见[验收案例](LONGFORM_CREATION_ACCEPTANCE.md)。各任务按编号分节，各自如实记录已做、未做与测试范围。P4 在已有[十万字评测](../LONGFORM_EVALUATION.md)、`scripts/longform_eval.py`、`scripts/large_book_generate.py` / `large_book_check.py` 之上扩展，不另起第二套。工程测试与真实创作效果严格分开：没有实际测量的指标一律标“未测”。

<a id="p4-01"></a>

## P4-01 留下可比较的起点

2026-12-30 · 分支 `codex/p4-01-baseline`，基线 `6b556a5`（`codex/p4-validation` = main），草稿 PR #91（base `codex/p4-validation`）。不加迁移、不加表/API/触发器，不调用任何模型。只在 Linux 定向测试；未跑 Windows 门禁与 IncludeE2E。

### 1. 盘点：仓库里已有的、不重造的部分

| 已有资产 | 位置 | P4-01 怎么用 |
| --- | --- | --- |
| A–L 十二组修复后行为（期望行为） | [验收文档 #cases](LONGFORM_CREATION_ACCEPTANCE.md#cases) | 逐条转录为 `sample_data/p4/cases/A..L.json` 的 `expected_behavior` |
| 旧版 12 项表现（基线 `912a0f8`） | [P0 记录·对照样本](P0_WRITING_RELIABILITY.md#对照样本) | 原文转录为只读的原始观察 `sample_data/p4/observations/baseline-912a0f8.json`；P0 当时只用 A、B、C、D、F、H、J 验证工程行为，记录里保留 `verified_in_p0` |
| A–L 修复断言（后端定向测试） | `test_chapter_drafts`（A–D、F）、`test_candidate_edits_budget`（A）、`test_material_selection`（E、G、K）、`test_three_reviewers`（E、L）、`test_closure_review`（F）、`test_writing_method_selection` 与 `test_method_trial_contract`（H）、`test_scene_goal`（I）、`test_review_targets`（J、L）、`test_revision_rounds`（J） | 每个案例的 `checks` 引用具体测试函数；校验时确认函数仍存在。测试函数本身可以加强，不纳入样本哈希 |
| 浏览器场景 | `tests/e2e/integrated/core-ai-flows.spec.ts` 的 E2E-INT-031（C、D） | 记入 `browser_checks`，对照工具不跑（需 Playwright/Windows） |
| 四个跨阶段故事实验 | 验收文档第二节 | 转录为 `experiments/X1..X4.json`；X1、X3、X4 已有部分后端自动化入口（`test_closure_review` 传话/证人、`test_revision_rounds`、`test_three_reviewers` 中断、`test_method_validation_trials` 反例），X2 没有自动化入口 |
| 十万字评测样本（RF-16） | `scripts/longform_eval.py --scale full/small` | 登记为 `corpora/C100K*.json`，用生成器自带指纹（full 为 `f1790e10dc6c7ca6…`，与 [LONGFORM_EVALUATION](../LONGFORM_EVALUATION.md) 记录一致）；LE-01..13 阈值沿用原文，不重登记 |
| 百万字合成库（P1-08） | `scripts/large_book_generate.py` | 登记为 `corpora/C1M.json`，指纹为 400 章正文文本的 SHA-256（`28509b79dc94948f…`）。记录 ID 由 `uuid4` 生成，每次不同；真值由脚本按自身构建结果计算。#scale 指标由 P4-02 登记 |
| P3 方法提炼/验证材料 | `test_method_validation_trials`、`test_transferable_methods`、`test_reference_library`、`test_reference_mechanics`、`test_author_edit_learning`、`test_personal_experience`、`test_method_trial_contract` | 登记为 `fixtures/P3-METHOD.json`，标“已参与方法提炼，不得用于效果评测”；这些文件同时是锁定场景的重合检查来源 |
| 12 个未参与方法提炼的原创场景 | 仓库中**没有** | 新建 `holdout/H01..H12.json`（见下） |

### 2. 版本化样本清单

`sample_data/p4/manifest.json`（`manifest_version` `p4-samples/1`）登记 32 个样本：12 个回归案例（A–L）、12 个锁定场景（H01–H12）、4 个故事实验（X1–X4）、3 个生成语料（十万字 full/small、百万字）、1 组 P3 方法材料。每条有：

- `id`、`kind`、`title`、`path`、`tasks`；
- `generator`：`hand_written`（人工编写）/`transcribed`（按文档转录）/`script`（生成脚本），并写明 `script` 与 `seed`。现有生成器都不用随机数，`seed` 写 `null` 并说明；百万字库的记录 ID 是 uuid4，已注明不影响正文指纹；
- `content_sha256`：内容文件规范化 JSON（键排序、UTF-8、无空白）的 SHA-256，不受换行（Windows CRLF）与键序影响；脚本样本另在内容里登记生成器指纹，校验时重算；
- 内容文件里的 `expected_behavior`（期望行为）、`measurement`（测量口径）、`source`（来源）与 `checks`；
- `strata` 分层标签：`genre`、`pov`、`scene_type`、`scale`；
- `usage` 用途标记：`engineering_only` 仅测工程（19 个）、`creative_effect` 可用于创作效果（0 个）、`method_extraction_used` 已参与方法提炼不得用于效果评测（1 组）、`locked_holdout` 锁定且未参与方法提炼（12 个）。

**锁定场景。** 按验收文档建议，信息差、多人谈判、伏笔兑现、安静过渡、情绪克制、连续行动各两例。每类一例用最初设想的都市异能与番茄男频节奏（第三人称有限），另一例换题材或视角（古代悬疑第一人称、架空科幻全知、民国第一人称、乡土现实第一人称、古风权谋、武侠第二人称回望）。只有场景设定、人物各自知道与不知道的事、读者已知、约束和判断要点；`prose` 为 `null`，正文留给作者。这些设定由开发代理在本次提交中人工编写，没有经产品模型请求生成，也没有取自范文或作者作品；作者可在首次正式测量前审阅，替换或修改须登记新 id。

校验脚本对锁定场景强制：用途必须是 `locked_holdout`，`prose` 必须为空，类别每类至少 2 例，生成方式只能是人工编写；故事材料字段（标题、设定、人物、读者已知、约束）与清单内其他样本的合成输入以及 P3 方法材料文件中的中文字面量不得有 ≥8 字连续重合（去标点空白后比较，与 P3-04 的重合判定同一阈值）。`select --purpose creative` 只返回 12 个锁定场景，P3 方法材料不会被选入效果评测。

### 3. 校验与对照工具

入口 `scripts/p4_baseline.py`（不调模型、不碰作者数据，测试库只在临时目录）：

| 命令 | 作用 |
| --- | --- |
| `validate [--history] [--no-generators]` | 重算全部内容哈希与生成器指纹；检查字段、用途规则、锁定场景、引用的测试函数是否存在、原始观察哈希与基线一致、阈值登记。`--history` 再用 `git log` 核对：任何提交过的样本条目、原始观察记录和阈值登记都必须原样保留（改动或删除即失败；改样本只能新增 id）。浅克隆没有历史时报错，不当作通过 |
| `select --purpose engineering\|creative` | 按用途列出可用样本 |
| `run --target <检出> --label <名> --out <新文件> [--checks-from tool\|target] [--formal]` | 对一个检出（旧版或候选版）跑全部样本的自动化检查，写新的结果文件 |
| `compare <旧结果> <新结果> --out <新文件>` | 两次结果必须来自同一清单摘要和同一份断言文件，否则拒绝比较；逐样本给出 fixed / regressed / unchanged_pass / still_not_passing，旁列只读的原始观察，并按已登记阈值判定，另写 Markdown |
| `hash <文件>` | 计算新样本的规范化哈希，供登记新版本 |

要点：

- **同一份断言对旧版和候选版。** 默认 `--checks-from tool`：用本检出（候选版）的 `tests/backend` 和 `pytest.ini`，其余目录（后端代码、脚本、迁移）链接到目标检出，再以目标的 `backend/src` 优先导入。这样旧版回答的是修复后的断言。`--checks-from target` 才跑目标自己的同名测试，结果里记 `checks_from` 与断言文件哈希 `checks_sha256`，两者不同的结果不能比较。原因见下方实测：基线里有同名但更弱的旧测试。
- **原始观察另存。** 基线观察文件登记在清单里并参与哈希与历史检查；结果和对照只能写到样本目录之外的新文件，已存在的文件不覆盖。
- **找不到的检查不静默跳过。** 目标里没有该测试为 `missing`；收集失败（如旧代码缺少候选测试导入的模块）为 `fail` 并标 `collected: false`；一个文件收集失败不影响其他文件（`--continue-on-collection-errors`）；只保留 FAILED/ERROR 摘要行。
- **阈值先登记。** `sample_data/p4/thresholds.json` 只能追加登记；同一指标的新登记只能收紧，放宽即校验失败；登记带时区时间与所在提交；`first_formal_measurement` 早于登记时间即失败。`run --formal` 要求目标是干净的 Git 检出、包含每次登记所在的提交和登记本身的提交、登记时间早于测量时间。

首次登记 `p4-01-r1`（2026-12-30 21:30 CST，登记于 `6b556a5`，随本分支首个提交入库）只含工程阈值：

| 指标 | 口径 | 阈值 |
| --- | --- | --- |
| `p4-01.regression.fix_assertions_pass` | 候选版上 A–L 修复断言全部通过的案例数 | ≥ 12 |
| `p4-01.regression.regressed` | 已通过的 A–L 案例回退为未通过的数量 | ≤ 0 |
| `p4-01.engineering.automated_not_passing` | X1、X3、X4、P3 方法材料、十万字缩小样本的自动化入口未通过数 | ≤ 0 |

**创作效果阈值未登记。** 验收文档要求“预先约定最重要的评价问题及可接受代价”，这需要作者参与；P4-03 首次正式测量前须由作者约定并作为新登记追加。

### 4. 本次实际运行（非正式，Linux）

清单摘要 `eb565b0a04fdf812…`（`p4-samples/1`），候选断言文件哈希 `49afe38c17fb6db3…`。旧版为 `912a0f8` 的干净检出；候选版为本分支 `6d212ae`（运行时工作区有未提交的文档改动，产品代码与测试无改动）。Linux 沙箱、Python 3.12，受控假模型，不调真实模型。均为非正式运行（`formal: false`），原始结果文件未提交。

| 运行 | A–L | X1/X3/X4、P3 材料 | 十万字缩小样本 | 未自动化 |
| --- | --- | --- | --- | --- |
| 旧版，候选断言（默认） | 12 项 fail（候选测试模块在旧代码上无法导入，`collected: false`） | 4 项 fail（同上） | pass | 15 |
| 旧版，旧版自己的同名测试（`--checks-from target`） | 9 项 missing、3 项部分 missing；**D 显示 pass** | missing | pass | 15 |
| 候选版，候选断言 | 12 项 pass | 4 项 pass | pass | 15 |

对照（旧版默认运行 → 候选版）：A–L 十二项、X1、X3、X4、P3 材料均为 fixed，十万字缩小样本 unchanged_pass，其余 15 项（12 个锁定场景、X2、十万字 full、百万字）not_automated。登记的三项工程阈值：`fix_assertions_pass` 12（≥ 12）PASS，`regressed` 0（≤ 0）PASS，`automated_not_passing` 0（≤ 0）PASS。

**为什么默认用候选断言。** 旧版 `912a0f8` 已有同名测试 `test_adopt_one_segment_then_whole_draft_idempotently`，跑旧版自己的测试时 D 显示通过，而 P0 当时在同一基线上观察到“返回成功但仍待定”。同名测试在旧版里是更弱的旧断言。只有让两边回答同一份断言，结果才可比较；旧版的具体错误表现仍以只读原始观察为准。

本次运行没有覆盖：十万字 full 与百万字完整评测、浏览器场景、Windows。

### 5. 测试

- `tests/backend/test_p4_baseline.py`（21 项，unit，约 2 秒）：提交的清单通过校验并满足锁定场景规则；十万字生成器指纹与 RF-16 记录一致；改动已登记样本、生成器输出变化、引用不存在的测试、错误用途标记、分层标签缺项都被拒绝；CRLF 与键序不改变哈希；锁定场景混入 P3 材料原句、写入正文、类别不足都被拒绝；创作用途排除 P3 材料；阈值放宽、登记晚于首次测量、无时区时间被拒绝，收紧允许；临时 Git 仓库中改写或删除已提交样本/阈值登记被历史检查发现，追加新版本允许，没有 Git 历史时报错；无测试的检出全部 `missing` 且不启动 pytest；默认模式确实把候选断言放到旧代码上跑（同名旧测试不被使用，`PYTHONPATH` 以目标后端优先）；JUnit 解析与参数化匹配；对照的状态变化、原始观察旁列、阈值 PASS/FAIL；不同清单或不同断言拒绝比较；结果不写入样本目录、不覆盖已有文件；正式测量需干净检出且包含登记提交；命令行退出码。
- `ruff format --check`、`ruff check`、`mypy --platform win32`（`scripts/p4_baseline.py` 与测试文件）通过。脚本不在默认质量门的 ruff/mypy 路径内，本次单独检查。
- 未改产品代码，未跑 `tests/architecture` 全量以外的后端测试（只跑了上表实际运行中的 A–L 等定向测试）。

### 6. 哪些只测工程，哪些未测

| 范围 | 状态 |
| --- | --- |
| A–L 修复断言、X1/X3/X4 与 P3 材料的自动化入口、十万字缩小样本 | 工程：可由对照工具在任一检出上重跑（受控假模型，不调真实模型） |
| 十万字 full、百万字库的完整评测 | 只登记指纹与命令；本次未运行完整评测（由 P4-02 扩展与实测） |
| X2（同一结果、不同人物路径）与 X1/X3/X4 中的人评部分 | 未测：裁决是否合理、人物路径质量需作者评 |
| 12 个锁定场景的创作效果（人物推演、团队审阅、方法应用、作者偏好的增量） | 未测：需真实模型、作者盲评、独立授权与费用上限（P4-03）；正文由作者写 |
| 浏览器场景（E2E-INT-031）与 Windows 本地界面/耗时 | 未跑：需 Playwright 与 Windows 本地验证 |
| 文笔、效率、作者获益、读者是否愿意继续 | 未测，不得据本节任何结果宣称提升 |

### 7. 已知限制

- 测试函数可以随修复加强，不纳入样本哈希；对照时以 `checks_sha256` 锁定“同一份断言”，换断言须两边重跑。
- 叠加模式在旧版上主要表现为“候选测试无法导入旧代码”（收集失败计为 `fail`），它说明旧版不满足修复断言，但不区分是行为错误还是接口不存在；具体旧行为仍以只读原始观察为准。
- 叠加目录用符号链接；Windows 上需要允许创建符号链接（开发者模式或管理员），否则请用 `--checks-from target` 或在 Linux 运行。未在 Windows 上运行本工具（需 Windows 本地验证）。
- 历史检查依赖完整 Git 历史；CI 的浅克隆会报“无法核对”，不会当作通过。
- 锁定场景由开发代理编写，题材/视角覆盖按验收文档建议，样本小，只用于查找问题，不能代表所有作品。

<a id="p4-03"></a>

## P4-03 创作效果对照（只做工具与记录格式，未做实测）

2026-12-30 · 分支 `codex/p4-03-effect`，基线 `6ff6efb`（`codex/p4-01-baseline`），草稿 PR #92（base `codex/p4-01-baseline`）。不加迁移、不加表/API/触发器、不新增用量操作。**没有调用任何真实或付费模型**；本节所有运行都是假模型/工具自检，**不代表创作效果，未测，不得宣告提升**。只在 Linux 定向测试；未跑 Windows 门禁与 IncludeE2E。

### 1. 做了什么

入口 `scripts/p4_effect.py`（复用 P4-01 的清单、锁定场景与哈希，不另起一套）；数据格式在 `sample_data/p4/effect/`：

| 文件 | 作用 |
| --- | --- |
| `plans.json` | 对照计划登记（`p4-effect-registry/1`），只能追加；计划与作者授权分列。**当前为空：没有登记任何计划，也没有任何授权** |
| `plan-template.json` | 草拟模板（人物推演对照，12 个锁定场景，费用上限占位 20.00 CNY），不是登记 |

**四组对照，只改一项。** `comparison` 取 `character_simulation`（基础起草 vs 先人物推演再起草）、`team_review`（同一初稿：单次改写 vs 三名独立审稿后返修）、`single_method`（无方法 vs 一条作者已确认的方法，可判“方法不适用”）、`author_preferences`（关闭 vs 开启作者已确认的偏好，同时要求保留人物声音）。校验强制：A 为对照、B 为处理；两组设置项相同且只有该对照的一个键不同；模型配置（profile、kind、地址、模型名、输出上限）、场景、字数、资料（路径 + 内容 SHA-256，方法/偏好须 `author_confirmed: true`）都在 `fixed` 里固定；场景只能用 P4-01 的 12 个锁定场景（P3 方法材料、A–L、X1–X4 一律拒绝），载入时重算清单哈希。

**登记与许可。** 计划须登记最重要的评价问题、可接受代价（处理/对照费用上限比、可接受的新错增加、每千字主动改稿分钟增加）、费用上限（币种 + 金额）、同任务与同费用上限两种口径。授权单列，绑定计划的规范化哈希（计划改一个字就失效），写明授权人、时间（不早于登记）、内容范围、与计划一致的费用上限，云端模型须 `cloud_consent: true`，并确认只在独立测试副本运行（`test_copy: true`）。`validate --history` 用 Git 历史核对已提交的计划与授权未被改写或删除。

**拒绝运行的情形（都在任何请求离开进程之前）：** 计划未登记、登记有误、未授权、计划或授权未提交到 HEAD；数据根是默认正式数据目录或缺 `P4_TEST_COPY` 标记；云端模型未同时有授权同意和本次 `--cloud-consent`；资料哈希不符；任何请求价格未知（无法保证上限）；现有预算预估判 `refused`；价格币种与计划不同；全部请求的保守上限合计超过费用上限（依赖前一步输出的请求按每输出 token 4 字的占位估算）。运行中每次发送前再次预估，累计上限将超过费用上限即停止，其余标“未运行”。

**发送走现有路径，不建第二套。** `GatewaySender` 调 `AIWorkflowService.send_text`（本次加了可选的 `profile_id` / `model_snapshot` 参数以固定模型，默认行为不变），即与正式写作相同的组合：P3-01 范文请求守卫 → 用量账本 → 严格预算预留 → `ModelGatewayService.generate`（配置变了报 `AIContextChanged`）。预估用 `UsageBudgetService.estimate`。每个请求按其对应的既有用量操作归属（起草 `chapter_draft`、推演 `story_simulation`、三审 `character_review`/`continuity_review`/`language_review`、返修/改写 `revision`、方法对照 `method_trial`），任务 id 是该次试验 id。请求记录只有字数、预估上限、供应方报告的 token 与已知实际费用，不写正文；正文只写入运行目录的 `sealed/outputs/`。

**随机匿名盲评（CLI + 本地静态 HTML）。** 发送顺序随机打乱（共享初稿先发，之后组别与场景交错），种子只记在 `sealed/run.json`。`blind-export` 生成 `blind/packet.json` 与只读的 `blind/packet.html`：每项只有随机编号、场景设定和左右两版正文，左右随机，不含组别、试验 id、发送顺序、时间或重复序号；揭晓钥匙 `sealed/key.json` 另存，盲评包里只放其哈希承诺。`judge` 记录作者选择：左/右更好、两版都好、都差、相同、无法判断、弃权、无效；判优劣须标注至少一处具体句段（须是该版原文的连续片段，4–200 字），判左/右更好须标注被选那版，判无效须写原因。`reveal` 只在每项都有判定后进行，核对钥匙承诺，映射为胜/平/负/无效/弃权（两版都好/都差/相同计平；无法判断/弃权计弃权），任一侧未完成的配对计失败；揭晓后判定锁定。

**指标与报告。** `record-metrics`（揭晓后）录入作者实测：主动改稿分钟与定稿字数（算每千字分钟）、采用后再次返工量、未解硬伤、改出新错、角色辨识度（1–5）、原创建议是否可用、阅读期待（1–5）；未填即“未测”。重复句式由工具粗算（同一句首三字 ≥3 次、同一 6 字片段 ≥3 次），标“工具粗算”。`report` 写 `report.json`/`report.md`：费用按共享初稿、对照组、同费用口径的对照重复版本、处理组分列预估上限、已知实际与实际未知请求数；**同任务**（每场景一对）与**同费用上限**（便宜的一组按预估上限可重复至与处理组同费用，最多 5 版；处理组须胜过全部对照版本才计胜，任一对照版本胜出计负）两种口径；按题材、视角、场景类型、类别分层；保留失败、未运行与无差异结果。结论规则：假模型运行一律写“假模型/工具自检，不代表创作效果；未测，不得宣告提升”；未揭晓写“未测，不得宣告提升”；真实运行也只写“小样本只用于查找问题……不得据单次胜出默认全书启用”，目标效果无改善（胜不多于负）或费用比、新错、硬伤、角色辨识度、改稿分钟超出约定时写“保留为可选实验或退回修订”。

`self-test --comparison <四选一>` 用受控假模型（确定性文本、虚拟价格，从不联网）和脚本判定（标“自检脚本（非作者）”）跑通全流程，所有文件都带“假模型/工具自检，不代表创作效果”。

### 2. 测试（Linux）

- `tests/backend/test_p4_effect.py`（33 项）：已提交登记与模板有效且无授权；四组对照只改一项、对照/处理方向、资料须登记且作者确认、哈希不符拒绝；非锁定场景、缺评价问题/可接受代价/费用上限/口径被拒；授权绑定计划哈希、费用上限、云端同意、测试副本、时间顺序；未登记/未授权/登记有误拒绝运行；临时 Git 仓库中未提交的授权拒绝运行、已提交计划改写或删除被历史检查发现；价格未知、预算拒绝、超上限、币种不同都在发送前拒绝且零调用；真实运行须授权、运行目录不得在样本目录或非空目录；随机发送顺序、失败保留、同费用重复版本、请求记录不含正文；运行中费用上限再次生效；盲评包与 HTML 不含组别/试验 id/顺序/时间、HTML 转义、左右随机、钥匙承诺、不重复导出；句段校验、未判完不能揭晓、揭晓后锁定、篡改钥匙拒绝揭晓；结果映射与同费用口径汇总；未测/假模型报告措辞；指标揭晓后录入与校验；小样本措辞、分层、无差异保留；新错增加/人物趋同时“保留为可选实验或退回修订”；四种对照的 CLI 自检；命令行拒绝与参数错误；缺测试副本标记拒绝。**经现有网关的集成测试**（迁移后的 SQLite、组合好的应用，只替换出站 `generate_text`）：请求经预估、账本（操作与试验 id 入账）与网关发出，实际费用由作者录入的价格算出；严格预算在发送前拒绝且账本无行、传输零调用；价格缺失拒绝；云端未同意拒绝；模型配置被改时 `AIContextChanged`，传输零调用。
- 同时重跑 `test_p4_baseline.py`、`test_usage_ledger.py`、`test_ai_workflow.py`（`send_text` 改动）：共 92 项通过。
- `tests/architecture`：78 失败 / 258 通过 / 1 跳过，与基线 `6ff6efb` 逐条相同（均为 Linux 上 powershell 基线失败）。
- `ruff format --check`、`ruff check`、`mypy --platform win32`（`scripts/p4_effect.py`、测试文件、`backend/src/aiwebnovel` 全量）通过。

### 3. 没做 / 限制

- **未做任何实测。** 没有真实模型请求、没有作者盲评、没有返工记录；创作效果、文笔、效率、作者获益全部**未测，不得宣告提升**。
- **实测需作者另行授权：** 由作者在 `plans.json` 登记计划（评价问题、可接受代价、费用上限）并另行登记授权（费用上限、内容范围、云端同意、测试副本），提交后在独立测试副本（根目录放 `P4_TEST_COPY`，先在副本里录入模型价格，建议同时开严格预算）上 `preflight` → `run` → `blind-export` → 作者 `judge` → `reveal` → `record-metrics` → `report`。费用上限由作者定，本分支没有登记任何金额。
- 四组对照的请求由工具内的固定“配方”构成（同一场景设定、同一模型、只差一项），**没有**驱动产品内完整的人物推演（P1-05 `SimulationService`）、团队任务（P2-02..06）、P3-04 方法验证试验或作者偏好注入流程——那些需要在测试副本里先建章节、规划、材料与已确认经验。发送路径与正式写作相同，但请求内容不等同于产品实际流程的提示词；单条方法的正式对照可优先用 P3-04 已有的产品内方法验证试验。
- 盲评只有 CLI 与本地只读 HTML，没有前端盲评面板；判定须用命令记录。
- 返工指标靠作者手工录入；角色辨识度、阅读期待是作者主观分；重复句式是粗略字面统计。
- `run` 命令组合真实测试副本（`test_copy_services`）只测了缺标记时拒绝，没有对一个完整迁移的副本端到端跑过 CLI（网关路径已在测试夹具里以假传输验证）。
- 未在 Windows 上运行（需 Windows 本地验证）；无 Playwright 场景。
