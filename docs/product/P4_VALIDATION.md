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

<a id="p4-02"></a>

## P4-02 百万字工程验收

2026-12-30 · 分支 `codex/p4-02-scale`，基线 `6ff6efb`（P4-01 / PR #91），草稿 PR #94（base `codex/p4-01-baseline`）。不加迁移、不加表/API/触发器，不调用任何真实或付费模型，只用回环假模型。只在 Linux 沙盒运行与定向测试；Windows 本地界面、耗时、内存与升级未测（见第 6 节的本地验证步骤）。

### 1. 做了什么

在 P1-08 的 `scripts/large_book_generate.py` 上扩展，不另起第二套：

- **样本**：`--seed`（默认 `20261230`）决定全部记录与修订 ID，同一种子两次生成可比较；`--scale-scenarios` 每卷追加 13 个预设检查点场景（换卷、别名、近义、超远回收、错误信念、受限视角、同名异物歧义/可区分、倒叙、近章干扰、同场景状态开/关、未知时点），第 4 卷另加上下文容纳与两类溢出，以及 500+ 目标、1,000+ 伏笔的边界组、跨书同名、修订历史、拒绝与未确认项。生成器在任何产品查询之前按自己写入的记录写出真值 `truth.json`、`scenario-truth.json`，不用产品检索结果生成答案。
- **检查**：新脚本 `scripts/large_book_scale_check.py` 经进程内真实 FastAPI 与回环假模型运行；假模型记录**最终发送文本**，每个检查点都真正准备并发送一次请求，再核对发送文本，不只看选材清单。阶段：规模、记忆（禁用语义检索）、已建受控索引后重测 3 卷、严格预算、八类修改、作者等待（Linux 参考）、可靠性（重启、中断续建索引、损坏索引重建、备份校验并恢复到新副本、失败请求与回执、采用重放幂等、同版本双重确认）。按 `thresholds.json` 中最新的 `p4-02.*` 登记判定；Windows 指标恒为“未测”；每个失败附 `--only <检查点或阶段>` 的最小重现命令。
- **登记**（首次正式测量前）：清单追加样本 `P4-C1M-SCALE`（`corpora/C1M-SCALE.json`，指纹方法 `large_book_generate.scale_spec_sha256` = `4c7c8211de034b16…`，覆盖 400 章正文、全部规模常量、默认种子与各卷场景词和人物）；阈值追加 `p4-02-r1`（登记于 `a67deea`，2026-12-30 22:42 CST，提交 `24b8aae`），共 24 项，数值取[验收文档 #scale](LONGFORM_CREATION_ACCEPTANCE.md#scale)首版建议值，未放宽。旧条目一字未改，`p4_baseline.py validate --history` 通过。`p4_baseline.py compare` 只判定它自己能算的 A–L 类度量，`p4-02.*` 由检查脚本判定（否则会误报“未测”）。
- **产品修复**：
  1. 选材一次读取整书数据（`domain/read_scope.py`，只在单次选材的只读范围内缓存整书快照，出错即重置）：百万字库上一次准备上下文由约 33 秒降到约 3.6 秒（Linux 参考值）。
  2. 同场景人物状态排序：本场时点刚开始的状态排在更早的状态之前（预算紧张时不被旧状态挤掉）。
  3. 同名异物混入（本次）：请求按上下文已判定指向另一同名词条时，只挂在被排除词条上的事实不再作为“前文事实”背景补位进入请求（作者固定仍优先）；选材清单、召回预览与评审记录都写明省略原因 `same_name_other`（“同名异物：本次请求按上下文指向另一同名词条”）。前端两处原因类型同步加了这一值。回归测试 `test_material_selection.py::test_g_same_named_other_thing_is_not_background_filler_when_budget_has_room`（修复前失败、修复后通过）。

### 2. 全量测量（Linux 沙盒）

干净检出 `03ccd53`（含阈值登记），`p4-02-scale-check/1`（脚本 `e14e475f07bdb1e6`，生成器 `6d6fd5e1414911c0`），种子 `20261230`，真值 `53892109897805207c…`，场景真值 `bbffdae11e1d877e…`。Linux aarch64、2 核、8 GB、Python 3.12.16、SQLite 3.46.1，数据在 `/tmp`；结果文件未提交。生成 185 秒、峰值 RSS 358 MB、库 21.0 MB；检查 948 秒、峰值 RSS 760 MB（Linux 参考值，不是 Windows 目标设备）。197 项检查 184 PASS、13 FAIL。之后的 `92019bb` 只改类型标注，未重跑全量。

| 登记指标（p4-02-r1） | 实测 | 阈值 | 结果 |
| --- | --- | --- | --- |
| scale.volumes / chapters | 10 / 400 | ≥ 10 / ≥ 400 | PASS |
| scale.non_whitespace_characters | 1,031,630 | ≥ 1,000,000 | PASS |
| scale.fact | 6,462 | ≥ 6,000 | PASS（其中已确认 5,262、待确认 800、已拒绝 400；只计已确认则不足 6,000，如实注明） |
| scale.event / state | 3,050 / 4,010 | ≥ 3,000 / ≥ 4,000 | PASS |
| scale.goal_boundary / thread_boundary | 518 / 1,065 | ≥ 501 / ≥ 1,001 | PASS |
| scale.checkpoints_per_volume | 13 | ≥ 10 | PASS |
| memory.required_evidence_delivery | 0.8831（68/77） | ≥ 1.0 | **FAIL** |
| memory.restricted_leaks | 0（10 处受限信息） | ≤ 0 | PASS |
| memory.unknown_not_flagged | 0 | ≤ 0 | PASS |
| memory.checkpoint_failures | 10（134 个中 124 通过） | ≤ 0 | **FAIL** |
| budget.unauthorised_cost | 0 | ≤ 0 | PASS |
| budget.fixed_material_lost | 0（容纳场景 7/7 固定资料送达，含排在长资料之后的结尾固定设定） | ≤ 0 | PASS |
| changes.direct_missed | 0 | ≤ 0 | PASS |
| changes.unrelated_outdated | 0 | ≤ 0 | PASS |
| changes.failures | 1（八类中 7 通过） | ≤ 0 | **FAIL** |
| reliability.text_history_diff | 0 | ≤ 0 | PASS |
| reliability.receipts_duplicated | 0（模型调用 178 = 显式发送 178 = 回执） | ≤ 0 | PASS |
| reliability.failures | 0（7/7） | ≤ 0 | PASS |
| windows.chapter_save_p95_ms | — | ≤ 1,000 | 未测（需 Windows 本地验证） |
| windows.chapter_open_p95_ms | — | ≤ 2,000 | 未测（需 Windows 本地验证） |
| windows.context_prepare_p95_ms | — | ≤ 3,000 | 未测（需 Windows 本地验证） |

**可靠性复跑**：在生成后的原始副本上单独复跑 `--only reliability`，8 项（7 项可靠性 + 计量）全部 PASS，64 秒、峰值 RSS 360 MB。

**只报告、不设门槛的项**：

| 项 | 实测 |
| --- | --- |
| 非必需相关证据查全 | 记忆阶段 0.667（20/30）；索引阶段 0.667（6/9）。缺的是近义表述（不在别名里，确定性检索按设计找不到） |
| 字符开销 | 每次选材平均 16,992、最大 20,606 字（事实召回与选材各有预算） |
| 改早章“可能受影响”查全 | 0.857（18/21：引用本章但原句仍在的记录，有独立真值）；其余按人物/名物提及列出的项没有独立真值，只报数量，不计误报 |
| 跨卷移场 | 确定失效 0、可能受影响 51，章节计数按移动更新 |
| 受控索引 | 9 步建成并校验，0 不符；40 个检查点的选材与未建索引时逐项相同 |
| Linux 作者等待参考（各 30 次） | 打开章节 p95 4.8 ms、保存正文 p95 7.6 ms、准备上下文 p50 2.7 s / p95 **4.2 s**；全部检查点准备上下文 p50 约 3.8 s。Linux 上准备上下文已超过 Windows 建议的 3 秒，Windows 结果需本地测 |

**保留的十万字评测**：`scripts/longform_eval.py --scale full` 在 `92019bb` 上重跑，指纹 `f1790e10dc6c7ca6`，LE-01..13 全部 PASS（Linux 参考，67.7 秒，峰值 RSS 约 202 MB）。

### 3. 失败与最小重现（未修，如实记为失败）

通用前缀：`python scripts/large_book_generate.py --work-root <仓库外新空目录> --seed 20261230 --scale-scenarios && python scripts/large_book_scale_check.py --work-root <同一目录> --only <下列入口>`。

| 失败 | 入口 | 原因 | 性质 |
| --- | --- | --- | --- |
| 同场景状态开（第 1–9 卷，索引阶段第 5、9 卷同样）：本场刚开始的“左臂受伤”状态未进请求 | `v1-same_scene_state_on`（任一卷 `vN-same_scene_state_on`） | 选材预算被 500+ 目标与 1,000+ 伏笔先占（如第 1 卷：目标 104 项约 4,300 字、伏笔 200 项约 3,600 字），状态以“选材预算不足，按优先级省略”落选。第 0 卷目标较少，通过。必需证据 9 处缺失全部来自这里 | 设计问题：目标/伏笔与前因、同场景状态的优先级与配额 |
| 补前因：新补的前因事件未进请求 | `changes`（`change-add_cause`） | 同上，第 3 卷选材中目标 188 项入选，前因以预算不足省略 | 同上 |
| 固定事实超预算：拒绝了，但没有拆分方案 | `v4-context_overflow_fact_pins` | 预览只说“固定的事实已失效或超出事实召回预算，请调整召回设置”，准备返回 `AI_RECALL_PINS_INVALID` 而无拆分建议；选材超限（`AI_SELECTION_BUDGET_CONFLICT`）则已给出拆分方案。未授权费用为 0 | 设计问题：事实召回预算与选材预算两套拒绝口径未统一 |

不靠缩小样本或放宽阈值通过；上述设计问题需另行决定优先级与配额规则后修复并按同一登记重测。

### 4. 测试（只在 Linux，定向）

- `tests/backend/test_p4_scale.py` 9 项、`test_p4_baseline.py` 21 项（compare 只判定自身度量；正式测量前置检查覆盖每次登记）、`test_material_selection.py` 12 项（含新回归）、`test_review_recall_policy.py`、`test_semantic_index.py`、`test_story_control.py`、`test_story_memory.py`、`test_closure_review.py` 全部通过。
- 前端：`review-recall-policy.test.tsx`、`story-memory-api.test.ts` 通过；`tsc -b`、相关文件 eslint/prettier 通过。
- `tests/architecture`：78 failed / 258 passed / 1 skipped，失败清单与基线 `6ff6efb` 逐条相同（Linux 上 powershell 基线失败）。
- `ruff check`（backend 与 `tests/ruff.toml`）、`ruff format --check`、`mypy --platform win32`（backend src 392 文件；`scripts/large_book_generate.py`、`large_book_scale_check.py`、`p4_baseline.py`）通过。
- 未跑全量后端、Playwright、Windows 门禁。

### 5. 未测

| 项 | 原因 |
| --- | --- |
| Windows 本地界面、冷启动与热操作 p95、UI 卡顿、峰值内存 | Linux 沙盒测不了，需目标 Windows 设备（见第 6 节） |
| 语义检索 | 建语义索引需要嵌入模型请求，本次不调用任何模型；只测了禁用语义检索与已建受控索引两种 |
| 旧版升级的百万字库 | 样本建于当前迁移头；P1 集成 C 曾在 0028→0036 上验证过，未覆盖当前迁移链 |
| 潜在影响的误报率 | 除“引用本章但原句仍在”外没有独立真值 |
| 规划、写作方法同时入请求的预算场景 | 本次合成样本未纳入 |
| 文笔、效率、作者获益、读者是否愿意继续 | 工程测试不涉及，不得据此宣称 |

### 6. Windows 本地验证步骤（需作者在目标设备执行）

固定设备型号、Windows 版本、磁盘类型、构建提交与参数，全程断网或不配置任何真实模型 Key（只用假模型）。

1. **准备**：干净检出本分支（或合并后的提交），`backend\.venv` 按 `scripts/environment_doctor.ps1` 检查通过。数据目录用仓库外的新空目录，例如 `D:\aiw-p4\scale`。
2. **生成与检查（同 Linux 口径）**：`python scripts\large_book_generate.py --work-root D:\aiw-p4\scale --seed 20261230 --scale-scenarios`，然后 `python scripts\large_book_scale_check.py --work-root D:\aiw-p4\scale`。保存 `scale-report.json/.md`，记下总耗时；用任务管理器或 `Get-Process python | Select PeakWorkingSet64` 记录检查进程峰值内存（Windows 没有 `resource` 模块）。
3. **界面 p95**：先把第 2 步之前的原始生成目录另复制一份（检查会改动数据），用 `scripts\start_integrated.ps1 -DataRoot <副本>\root` 启动（数据目录是工作目录下的 `root`；若脚本的隔离目录规则拒绝该路径，按提示换到允许的目录），浏览器打开该书。冷启动（重启应用后第一次）与热操作分开记：打开章节、保存正文、准备上下文（AI 面板准备，不点发送）各至少 30 次，用浏览器性能面板或开发者工具网络时间取 p95；目标：保存 ≤ 1 秒、打开章节 ≤ 2 秒、准备上下文 ≤ 3 秒（不含模型网络时间）。
4. **UI 卡顿**：性能面板录制上述操作，记录超过 50 ms 的长任务数量与最长一次；滚动章节列表与选材清单时观察是否掉帧。
5. **旧版升级百万字库**：在一个已含 `scripts/large_book_generate.py`、迁移头早于当前版本的旧提交上生成百万字库（不带 `--scale-scenarios`，旧版没有该参数），复制一份后用当前版本启动完成迁移，再用 `scripts\large_book_check.py` 检查（`large_book_scale_check.py` 需要新版生成的场景真值）；记录升级耗时与检查结果。原件不动。
6. **语义检索**：需要嵌入模型，另行授权服务与费用上限后，在测试副本中建语义索引，再跑记忆阶段（`--only memory`），与禁用语义检索的结果逐项对比。未授权时保持“未测”。
7. **回填**：把设备信息、构建提交、各项 p95、峰值内存、卡顿与失败记录写回本节，`windows.*` 三项按 `p4-02-r1` 判定；本地与 Linux 的差异单列。

### 7. 已知限制

- `scale.fact` 计入了待确认与已拒绝事实（验收文档要求保留拒绝项与未确认分支）；只计已确认为 5,262。
- `p4-02-r1` 的 `first_formal_measurement` 仍为 `null`：登记已提交，按只追加规则不改写；首次测量的时间与提交以本节为准（2026-12-30 22:54 CST 开始，`03ccd53`）。
- 合并实体：产品没有一键合并，以作者两次保存（并入词条、撤下同名词条）完成。
- 恢复旧版会产生新修订号，按产品契约旧修订号的引用继续标为待复核。

### 8. 修复后复测（PR #96，分支 `codex/p4-fix-selection`）

第 3 节的三项失败在 PR #96 修复，上面的首测记录保持原样不改写。修复提交：失败测试先行 `e14ae70`；后端 `909cd02`（本场刚开始的状态与直接前因先于目标、伏笔保留；目标与伏笔按与本章的相关度各只取 12 项，落选项写明原因；固定事实超出事实召回预算时仍返回 409 `AI_RECALL_PINS_INVALID`，另在 `details.split_plan` 给出超出字数、分批方案与取消固定建议，召回预览同样给出）；前端 `d9ab9c5`（召回预览与 `ai-workflow.ts`、`chapter-draft.ts`、`material-selection.ts`、`story-memory.ts` 的拒绝提示附上拆分建议）；`424bc56`（测试按新原因文字更新）；补测 `d05eeb5`。阈值、样本、种子与检查脚本口径均未改动。

**环境与口径**：2026-12-31 22:23–22:43 CST，干净检出 `424bc56`（报告 `worktree_dirty: false`），`p4-02-scale-check/1`（脚本 `f4942b9526f86476`，生成器 `2701325be055ae6a`；与首测的差别是 `92019bb` 的类型标注），种子 `20261230`，真值 `53892109897805207c…`、场景真值 `bbffdae11e1d877e…`，均与首测相同。Linux aarch64、2 核、8 GB、Python 3.12.16、SQLite 3.46.1。数据放在沙盒本地磁盘（工作区所在的网络文件系统上 SQLite 写入报 `disk I/O error`，不能用来测），结果文件复制留存、未提交。三步依次单独运行，期间未跑其他测试。

**耗时与内存（Linux 参考值，不是 Windows 目标设备）**：

| 项 | 首测（`03ccd53`） | 复测（`424bc56`） |
| --- | --- | --- |
| 生成百万字库 | 185 秒，峰值 RSS 358 MB | 181.6 秒，峰值 RSS 366,860 KB（约 358 MiB） |
| 全量检查 | 948 秒，峰值 RSS 760 MB | 952.8 秒，峰值 RSS 760,416 KB（报告内 778,665,984 字节，约 743 MiB） |
| 准备上下文（作者等待，30 次） | p50 2.7 s / p95 4.2 s | p50 2.75 s / p95 4.15 s（最大 4.21 s） |
| 全部检查点准备上下文 | p50 约 3.8 s | 记忆阶段 132 次 p50 3.87 s / p95 4.12 s；索引阶段 40 次 p50 3.91 s / p95 4.17 s |
| 打开章节 / 保存正文 p95 | 4.8 ms / 7.6 ms | 5.25 ms / 8.37 ms |
| 每次选材字符 | 平均 16,992、最大 20,606 | 平均 14,545、最大 20,606（目标、伏笔限 12 项后下降） |
| 十万字评测 `longform_eval --scale full` | 67.7 秒，约 202 MB，13/13 PASS | 71.9 秒，峰值 RSS 206,472 KB，指纹 `f1790e10dc6c7ca6`，LE-01..13 全部 PASS |

修复没有让准备上下文变慢，但 Linux 上 p95 仍约 4.2 秒，高于 Windows 建议的 3 秒；Windows 结果仍需本地测。

**197 项检查 197 PASS、0 FAIL**（首测 184 / 13）。登记指标 `p4-02-r1` 逐项：

| 登记指标 | 复测实测 | 阈值 | 首测 | 复测 |
| --- | --- | --- | --- | --- |
| scale.volumes / chapters | 10 / 400 | ≥ 10 / ≥ 400 | PASS | PASS |
| scale.non_whitespace_characters | 1,031,630 | ≥ 1,000,000 | PASS | PASS |
| scale.fact | 6,462（已确认 5,262） | ≥ 6,000 | PASS | PASS |
| scale.event / state | 3,050 / 4,010 | ≥ 3,000 / ≥ 4,000 | PASS | PASS |
| scale.goal_boundary / thread_boundary | 518 / 1,065 | ≥ 501 / ≥ 1,001 | PASS | PASS |
| scale.checkpoints_per_volume | 13 | ≥ 10 | PASS | PASS |
| memory.required_evidence_delivery | 1.0（77/77；索引阶段 21/21） | ≥ 1.0 | FAIL（0.8831） | **PASS** |
| memory.restricted_leaks | 0（10 处受限信息） | ≤ 0 | PASS | PASS |
| memory.unknown_not_flagged | 0 | ≤ 0 | PASS | PASS |
| memory.checkpoint_failures | 0（134/134；索引阶段 40/40） | ≤ 0 | FAIL（10） | **PASS** |
| budget.unauthorised_cost | 0 | ≤ 0 | PASS | PASS |
| budget.fixed_material_lost | 0（`v4-context_fit` 通过） | ≤ 0 | PASS | PASS |
| changes.direct_missed | 0 | ≤ 0 | PASS | PASS |
| changes.unrelated_outdated | 0 | ≤ 0 | PASS | PASS |
| changes.failures | 0（八类全部通过，含补前因） | ≤ 0 | FAIL（1） | **PASS** |
| reliability.text_history_diff | 0 | ≤ 0 | PASS | PASS |
| reliability.receipts_duplicated | 0（模型调用 178 = 显式发送 178） | ≤ 0 | PASS | PASS |
| reliability.failures | 0（7/7） | ≤ 0 | PASS | PASS |
| windows.chapter_save_p95_ms | — | ≤ 1,000 | 未测 | 未测（需 Windows 本地验证） |
| windows.chapter_open_p95_ms | — | ≤ 2,000 | 未测 | 未测（需 Windows 本地验证） |
| windows.context_prepare_p95_ms | — | ≤ 3,000 | 未测 | 未测（需 Windows 本地验证） |

合计 24 项：21 PASS、0 FAIL、3 未测（首测 18 / 3 / 3）。固定事实超预算检查点 `v4-context_overflow_fact_pins` 现在通过（拒绝并给出拆分方案，未授权费用 0），选材超限 `v4-context_overflow_selection` 仍通过。

**只报告的项**：非必需相关证据查全 0.667（20/30，索引阶段 6/9，缺的仍是不在别名里的近义表述）；改早章“可能受影响”查全 0.857（18/21）；跨卷移场确定失效 0、可能受影响 55（首测 51，按提及列出、无独立真值）；受控索引 9 步建成、0 不符，40 个检查点选材与未建索引时逐项相同。

**补测（只在 Linux，定向）**：`test_review_recall_policy.py` 两项补了评审准备被拒时的 `details.split_plan`（固定事实超预算：分批覆盖全部固定事实、每批不超过 10,000 字、`suggested_action` 与建议一致；只有失效固定时无分批、建议取消固定），零模型调用；新增 `tests/frontend/recall-pins-split-plan.test.ts` 3 项，覆盖 `ai-workflow.ts`、`chapter-draft.ts`、`material-selection.ts` 拒绝提示附拆分建议，无建议时保持原提示，其他拒绝码不带建议（回退前端修复后这 3 项均失败）。受影响后端 8 个文件 112 passed（`test_review_recall_policy`、`test_material_selection`、`test_story_control`、`test_story_memory`、`test_p4_scale`、`test_p4_baseline`、`test_semantic_index`、`test_closure_review`）；前端 `recall-pins-split-plan`、`review-recall-policy`、`story-control`、`material-selection` 通过；`tsc -b`、相关文件 eslint/prettier 通过；ruff check/format（scripts 用 `--config backend/pyproject.toml`）与 `mypy --platform win32`（backend src 392 文件及三个规模脚本）通过；`tests/architecture` 78 failed / 258 passed / 1 skipped，失败清单与基线 `dc24f01` 逐条相同。未跑全量后端、Playwright、Windows 门禁。

**仍未测**：第 5 节各项不变——Windows 本地界面与三项 p95、冷启动、UI 卡顿与 Windows 峰值内存，语义检索，旧版升级的百万字库，潜在影响误报率，规划与写作方法同时入请求的预算场景，以及文笔、效率、作者获益。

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

<a id="p4-04"></a>

## P4-04 从连续章节到完结（只做观察工具与记录格式，未做真实写作实测）

2026-12-30 · 分支 `codex/p4-04-completion`，基线 `2317d33`（`codex/p4-03-effect`），草稿 PR #93（base `codex/p4-03-effect`）。不加迁移、不加表/API/触发器/用量操作，不改产品代码，**不调用任何模型**。本节所有运行都是**合成数据自检，不代表作品质量**；作品是否完成、作者是否获益、读者是否愿意继续全部**未测**，读者反馈**未授权、未收集**。只在 Linux 定向测试；未跑 Windows 门禁与 IncludeE2E。

### 1. 观察点与证据（`sample_data/p4/completion/observation-points.json`，`p4-completion-points/1`）

按[验收文档“再看能否连续写到完结”](LONGFORM_CREATION_ACCEPTANCE.md)定义五个观察点。每项证据标明方式：**自动**（工具从书的现有数据只读计算）、**作者填写**（工具不判断）、**工具线索 + 作者判断**（工具列出可核对的线索，结论由作者写）。脚本校验：观察点与证据 id 唯一、自动/线索项必须对应工具真能计算的指标、作者项必须写给作者的问题、到达条件只能是有正文章节数/非空白字数/有正文的卷数/作者声明完结。

| 观察点 | 到达条件 | 证据（方式） |
| --- | --- | --- |
| 原创短篇试写 | ≥1 章有正文 | 每章承接（作者）、人物首次选择与后果（作者）、开篇承诺登记（自动）、结局与开篇承诺对照（线索+作者）、作者手工补设定/纠错频次（自动）、返工与费用（自动） |
| 连续十章 | ≥10 章有正文 | 每章承接（线索：断档空章 + 作者）、人物首次选择与后果（作者）、读者为什么想看下一章（作者自评，不是读者反馈）、作者纠错频次（自动）、返工与费用曲线（自动） |
| 十万字 | ≥10 万非空白字 | 一条完整的卷内矛盾（线索+作者）、一次远期伏笔兑现（自动）、一次改早章后局部修复（线索+作者）、节奏与人物成长（作者）、长期重复句式（自动粗算）、返工与费用曲线、作者纠错频次（自动） |
| 多卷中期 | ≥3 卷有正文 | 重要配角离场再回归（线索+作者）、视角切换（线索+作者）、能力代价（作者）、跨卷承诺（自动）、重复冲突（线索+作者）、角色退化（作者）、主线漂移（线索+作者）、长期重复句式、作者纠错频次（自动） |
| 百万字完结 | ≥100 万非空白字 **且作者声明完结** | 开篇承诺 ↔ 结局 ↔ 有意留白（线索+作者）、主角转变（作者）、重要支线（线索+作者）、伏笔去向（自动）、结局的因果基础（作者）、作者投入与总成本（线索+作者）、实际阅读反馈（仅授权后）、作者纠错频次（自动） |

### 2. 只读观察报告（`scripts/p4_completion.py report`）

输入一本书的数据库**副本**（`--data-root` 或 `--database`，多本书时 `--project-id`）。以 SQLite `mode=ro` + `PRAGMA query_only` 打开，**拒绝**正式数据目录（`%LOCALAPPDATA%\AIWebNovel` 与默认数据根）——作者须先用备份恢复出副本再运行。报告写入新的空目录（不得在样本目录或被读数据目录里，不覆盖已有文件）：`report.json` 与 `report.md`。

**数据来源全部是现有记录，不建第二套权威数据：** 章节当前修订与修订历史（`chapter_revisions`）、人物（当前名字与设定修订）、故事记录（`story_control_revisions` 的目标/伏笔/事件/状态，用产品自己的 `ControlItem` 模型解析；P1-06 之前的目标读回为“线别未标注、无阶段、无备选结局”，伏笔为“无去向记录”，与产品一致）、事实（`story_memory_revisions`）、P1-06 配角场外行动修订、P1-07 影响复核决定、用量账本 + 预留 + 价格（费用用产品的 `aiwebnovel.usage.budget.settled_cost` / `cache_cost_is_upper` 计算）。旧库缺少的表（如迁移到 0031 的 P1-08 合成库没有配角行动与影响复核表）列为“缺少的表”，相关项为未知，不补造。

**自动计算（均为只读统计，不判断质量）：**

| 指标 | 口径 |
| --- | --- |
| 伏笔兑现 | 兑现率 = 已兑现 ÷ 有埋设证据的伏笔（含已放弃）；远期兑现（埋设到兑现 ≥ `--long-range` 章，默认 20）、跨卷兑现、兑现距离中位数、长期未推进的未完伏笔（最后证据距最新正文 ≥ 同一阈值）、去向种类计数 |
| 证据完整性 | 伏笔锚点、目标关联、已确认事实的原文是否仍在当前正文中（软件能力的只读核对）、记录解析失败数 |
| 每章承接线索 | 最后一个有正文章节之前的空章（断档）；承接质量由作者判断 |
| 卷内矛盾 | 有矛盾文字、结局已定且阶段均已结束的分卷目标 |
| 改早章 | 后面章节已开始写之后再保存的早章新版本；改动跨度（首尾相同部分之外）≤ 30% 记为局部；P1-07 影响复核的保留/补铺垫/局部改写数 |
| 长期重复（工具粗算） | 去标点空白的 8 字片段出现在 ≥ max(3, 5% 章节) 个章节；句首 4 字占全书句子 ≥ 2% 且 ≥ 5 次。只是字面统计，不判断是否刻意复沓 |
| 配角离场回归（粗算） | 事件登记的人物/视角 + 人物名字面出现（不识别别名），两次出现间隔 > `--absence` 章（默认 10）；配角行动修订中“离场 → 在场” |
| 视角 | 每章按事件视角人物取主视角，章间切换次数、多视角章节、视角未知章节 |
| 跨卷承诺 | 跨卷兑现的伏笔、早卷埋下仍未兑现的伏笔 |
| 重复冲突线索 | 矛盾 + 阻碍文字的二字组 Jaccard ≥ 0.6 的目标对（同卷分卷目标不比；超过 600 个目标不做两两比对并说明） |
| 主线漂移线索 | 只统计与主线全书目标有登记关联（关联章节、阶段所需场景）的章节，近 `--drift-window` 章与各卷比例；未标注主线时写“无法判断”；未关联不等于漂移 |
| 作者手工补设定/纠错频次（粗算） | 故事记录与人物设定的再次保存、撤回、事实驳回与事实后续版本（含确认）、伏笔去向、影响复核、配角行动修订；每十章频次与按写作进度（当时已有正文的章节数）分段的曲线。**无法区分作者手改与采用候选后的保存** |
| 返工与费用曲线 | 按章节位置分段（`--bucket`，默认 10 章）：首次成稿后再保存次数、请求数、输入/输出字数、费用（已知实际/上限，按币种）、无价格请求数（单列，不估算）；按写作进度的请求数；按用量操作计数。方法试验盲评请求只计入总数，不归到章节 |

**需人判的项**由作者记录填写（见下），报告里显示“待作者填写”；合成数据显示“未测（合成数据）”。

### 3. 完结核对：开篇承诺 ↔ 结局 ↔ 有意留白

开篇承诺 = 有效的全书目标（主线、支线、线别未标注依次）+ 埋设（或计划埋设）在前 N 个有正文章节的伏笔（N 默认为有正文章节数的 10%，取 1–10，可用 `--opening-chapters` 指定）+ 作者补充。每条列出来源、线别/优先级、开篇章、结局、结局章、状态、理由、是否需作者确认：

| 状态 | 由数据推出的条件 |
| --- | --- |
| 兑现 | 伏笔已兑现（结局章取最后一条兑现证据）；全书目标已写结局（`outcome`）且阶段全部达成或已放弃（结局章取已体现的关联章节与已达成阶段的所需场景） |
| 部分兑现 | 伏笔有部分兑现证据；全书目标已写结局但仍有阶段未结束 |
| 结局未定 | 全书目标没有作者写下的结局（备选结局从不算结局） |
| 延迟 | 伏笔最后一次去向是延迟 |
| 放弃（有理由，待作者确认是否有意留白） | 伏笔已放弃（理由取备注或去向理由） |
| 未兑现 | 其他 |
| 有意留白（作者确认） | **只能由作者记录标注**，且必须写理由 |

作者记录可以确认兑现、标为有意留白或标为未解决；记录里不存在的承诺 id、或“确认兑现”但数据里没有兑现证据时给出提示并保留工具判断。作者声明完结后，结局未定/延迟/未兑现/放弃待确认的条目标为“完结时悬空”。

### 4. 四项结论（固定）

| 结论 | 规则 |
| --- | --- |
| 软件能力 | 固定为“部分（只读数据核对）”：只报这本书的证据完整性与解析失败数；规模、稳定性、备份恢复、索引重建与 Windows 本地界面耗时以 P4-02 为准，本报告不作结论 |
| 作品是否完成 | 合成数据 → 未测；作者未声明 → “未测（作者未声明是否完结）”；声明未完结 → “未完结（作者声明）”；声明完结 → 列出承诺各状态计数，有悬空时写“作者声明完结，仍有悬空承诺” |
| 作者是否获益 | 合成数据或作者未填返工/满意度自评 → 未测；填写后写“作者自评……（不是对照实验，不能据此宣称效率提升）”；返工与费用曲线只作参考 |
| 读者是否愿意继续 | 默认“未授权、未收集”；启用并有记录时，主观回答（愿意翻下一章）与实际连续阅读记录**分开报告**，注明“不推断商业收益” |

### 5. 作者记录格式（`p4-completion-author/1`，`template` 生成空白记录，`validate-record` 校验）

字段：`declared_complete`（null/true/false）、`evidence`（只允许作者项与线索项：`verdict` 是/否/部分/无法判断 + 说明 + 章节号）、`promises`（每条承诺的 `decision`：intentional_open 须写理由 / confirmed_paid_off / not_resolved）、`extra_promises`（作者补充的开篇承诺，id 为 `author:<代号>`）、`author_effort.hours`、`author_benefit`（返工更少、对文本满意、说明）、`reader_feedback`。

**读者反馈默认关闭**：`enabled: false` 时不得有授权或任何读者记录。启用须有完整授权：授权人、带时区的授权时间、范围、收集渠道、保存期限、`invite_others: true`（邀请他人阅读单独授权）、`no_identities: true`（只记匿名代号）。主观回答（读者代号、章节、愿意/不愿意/不确定、时间）与实际阅读记录（读者代号、起止章、时间）分两个列表；任何记录早于授权时间、读者不是匿名代号、结束章早于开始章都被拒绝；未授权时“实际阅读反馈”证据只能留空或“无法判断”。工具本身不收集、不发送任何东西；本分支**没有**任何真实读者记录。

### 6. 合成数据自检（不代表作品质量）

- `self-test --work-root <新目录>`：经真实应用（迁移后的 SQLite、HTTP 接口）建一本 3 卷 12 章（第 12 章空）的小型合成书，写入合成的伏笔（兑现/未兑现/放弃有理由）、主线与支线目标、分卷目标、事件视角、一次早章局部修改、一次记录再保存，以及直接写入的合成用量与价格（部分请求无价格）；用适合小书的阈值（远期/缺席/窗口/分段 5 章）生成报告。报告与 Markdown 顶部固定写“合成数据自检，不代表作品质量”，作品/作者结论为未测、读者为未授权未收集。
- 对 P1-08 百万字合成库（`scripts/large_book_generate.py` 生成，400 章、1,031,830 非空白字，迁移停在 0031，无 P1-06/P1-07 表）只读运行 `report --synthetic`：约 2 秒；证据原文 7692/7692 在当前正文中；伏笔 1050 条、兑现率 0.3771、远期兑现 284、跨卷兑现 260——与按生成器规则独立重算的 396/1050、284、260 一致；缺少配角行动与影响复核表被列出；该库没有用量记录，费用曲线为空；“百万字完结”未到达（作者未声明完结）。P4-02 的新合成库此时仍在另一分支构建，未用于本次自检。

### 7. 测试（Linux）

- `tests/backend/test_p4_completion.py`（13 项，约 6 秒）：观察点覆盖五点与全部要求证据、百万字完结需作者声明；观察点校验拒绝未知指标、作者项带指标、缺问题、到达条件非正整数、重复证据；CLI 自检报告的合成标记、零模型调用、四项结论措辞与未测、作者项显示“未测（合成数据）”、观察点到达判断；自动指标（承诺对照各状态与排序、兑现率、远期/跨卷兑现、断档、改早章局部、重复粗算、配角回归、视角切换、相似矛盾、主线关联、跨卷未兑现、记录再保存、费用与无价格、证据完整性）；报告前后数据库哈希不变、只读连接拒绝写入、不覆盖报告；作者记录声明完结 + 有意留白 + 补充承诺 + 未知 id 提示 + 自评 → 对应结论；他书记录拒绝；授权后的读者主观回答与阅读记录分开且注明不推断商业收益、合成数据仍未测；读者反馈默认关闭，夹带记录、缺授权、缺单独邀请授权、无时区、早于授权、非匿名代号、章节倒置、未授权却判定阅读反馈均被拒绝；作者记录未知字段/自动项/无理由留白/非法补充承诺被拒绝；空白记录生成与校验、不覆盖、不写样本目录；参数错误与缺库、两种来源同时给出、未知书拒绝且不留下空目录；正式数据目录拒绝；缺少 P1-06/P1-07/价格表的旧库读为未知、不估算费用；改动跨度与分段辅助函数。
- 同时重跑 `test_p4_baseline.py`、`test_p4_effect.py`：与上述合计 67 项通过。
- `tests/architecture`：78 失败 / 258 通过 / 1 跳过，与基线 `2317d33` 逐条相同（均为 Linux 上 powershell 基线失败）。
- `ruff format --check`、`ruff check`、`mypy --platform win32`（`scripts/p4_completion.py` 与测试文件，按 `backend/pyproject.toml` 配置）通过。

### 8. 没做 / 限制

- **未做任何真实写作实测**：没有原创短篇试写、连续十章、十万字、多卷中期或百万字完结的真实作品；作品是否完成、作者是否获益全部**未测**；读者反馈**未授权、未收集**。真实观察需作者在独立副本上写作，并另行授权内容、服务与费用；邀请他人阅读、对外发送与发布须单独授权。
- 作者填写项没有前端界面，只有 JSON 记录 + 命令行校验；报告是本地文件，不进入产品界面。
- 承诺对照只认已登记的全书目标与伏笔（及作者补充）；没有登记成目标或伏笔的开篇承诺工具看不到，须作者补充。结局章只来自登记的关联/证据，不读正文判断因果。
- 重复句式、配角回归、作者纠错频次、主线漂移、重复冲突均为粗算线索：字面统计、不识别别名、不区分作者手改与采用候选；“未关联主线”不等于漂移，“相似矛盾”不等于重复冲突，需作者判断。
- 观察点“多卷中期”的到达条件只按有正文的卷数（≥3），不判断“中期”；“百万字完结”需作者声明。
- 费用只来自用量账本中有价格与预留的请求；无价格请求单列，不估算；旧库没有价格表时总费用为空。
- 未在 Windows 上运行（需 Windows 本地验证）；无 Playwright 场景。
