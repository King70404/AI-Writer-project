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
