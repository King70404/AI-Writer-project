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
