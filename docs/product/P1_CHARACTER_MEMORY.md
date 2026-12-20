# P1 人物驱动与长篇记忆实施记录

适用范围见[任务表](LONGFORM_CREATION_TASKS.md#p1)，验收设计见[验收案例](LONGFORM_CREATION_ACCEPTANCE.md)。各任务按编号分节，各自如实记录已做、未做与测试范围。

<a id="p1-01"></a>

## P1-01 故事时间与信息来源

2026-12-15 · 分支 `codex/p1-01-story-time`，基线 `51fca84`，迁移 `0028_add_story_knowledge`（`down_revision` `0027_flexible_rewrites`）。未合并，未跑 Windows 门禁与 E2E。

### 数据

| 对象 | 保存 | 说明 |
| --- | --- | --- |
| 事件（原 `story_control_revisions`） | 新增可选字段：同时发生的事件、场景（叙述所在章内）、场景内行动步骤、视角人物、分支 | 写在原 JSON 修订里，无表结构变化。旧事件没有这些字段，读回为“未知”，不补造。 |
| 命题（`story_knowledge_revisions`，kind=proposition） | 文本、作者定的客观真相（属实/不实/未定）、可选关联已确认事实、互相矛盾的命题、备注、撤销原因 | 同一谎言只建一条命题，由不同人的立场引用。 |
| 立场（同表，kind=stance） | 持有者（人物/读者/作者计划）、立场、获知途径与来源人物、起止（人物用故事事件，读者用叙述章节，起点可缺省为未知）、分支、证据（章节修订 + 原文）、备注、撤销原因 | 证据新增时逐字核对当前保存的章节正文（与 C-2 相同）；正文改动后标“证据待复核”，不自动改写。 |

每次保存追加一条完整修订，撤销也是带原因的新修订；数据库触发器禁止改写和删除。修订历史可按条查看。立场之间可以并存、互相矛盾，系统不替作者裁决。

### 故事时间

故事先后是偏序：显式“之前/之后”、同时发生，以及同一章同一场景内的行动步骤（小步在前，同步视为同时）。叙述顺序（第几章讲到）从不用于推断故事先后，因此倒叙章节讲述的早期时刻不会继承之后才发生的认知。保存事件时检查包括“同时”在内的环；不同分支之间不能建立先后关系。

### 查询

`KnowledgeService.knowledge_at`（HTTP `GET /api/v1/projects/{project_id}/story-knowledge/at`）只读、零模型请求：

- 人物：必须在某个故事事件处询问。起点在该事件之前或同时、且尚未结束的立场为“此时有效”；起点在之后的计为“尚未获知”；起点缺失、起点或终点与该事件先后不明的返回“未知”及原因，不作确定推断。
- 读者：按叙述顺序，在“读完某章”或“某个被叙述的事件”处询问；同章内先后未记录时为“未知”。
- 作者计划：只作为计划返回，不当作人物或读者的认知。
- 撤销的立场、被撤销命题上的立场、其他分支的立场都不生效，并分别计数。每条结果给出与客观真相的关系（一致/相反/未定/不涉对错）和该持有者同时持有的矛盾命题。

这项查询供 P1-02/P1-04 接入上下文，本任务没有接入任何生成、评审或交接请求。

### 接口

新增 8 个故事规划接口：看板、按时点查询、命题新建/更新/修订历史、立场新建/更新/修订历史。更新要求 `If-Match` 强 ETag（缺失 428，格式错误 400，版本不符 412 `STORY_KNOWLEDGE_VERSION_CONFLICT`），新建与更新都返回 `ETag`；写入沿用全局 CSRF。引用无效 422 `STORY_KNOWLEDGE_INVALID`，证据所在章已改版 409 `STORY_CONTROL_CONFLICT`。旧库需先“备份并启用 AI 协作”升级到 0028 才能使用故事规划，正文写作不受影响。

### 界面

结构页“长篇规划与伏笔”的时间线：事件表单可设同时发生、场景与步骤、视角人物、分支，列表显示这些信息，缺失时写“视角：未知”“故事先后未知”。其下默认折叠的“信息与认知”区，展开后才读取：列出命题与真相、矛盾关系、每条立场及待复核问题；可新建命题和立场（附当前正文原文证据）；撤销须填原因；可查询某人物在某事件时、读者读完某章时知道与相信什么。

### 验收覆盖（自动化）

`tests/backend/test_story_knowledge.py` 在真实迁移库和 HTTP 上覆盖：同一谎言由哥哥说出、弟弟相信、丙怀疑、读者识破；读到信（已获知、怀疑）与相信分属同一场景的不同步骤；第 105 章倒叙第 90 章时刻（与第 90 章事件同时）不含第 100 章的信；矛盾命题并存并互相标注；起点缺失或先后不明返回“未知”；撤销后不再生效且历史保留；旧事件缺新字段显示未知；分支隔离；证据逐字核对、改正文后待复核；If-Match、CSRF、校验拒绝和禁改触发器。`StoryOrder` 另有纯函数测试。前端 `tests/frontend/story-knowledge.test.tsx` 覆盖客户端路径与头、解析拒绝、旧事件解析、面板新建/撤销/冲突保留/查询/空态与失败，以及时间线未展开不读取。

只在 Linux 跑了受影响的后端定向测试（新测试与故事规划、时间线提取、迁移/升级、备份、接口与表清单、架构边界）和前端定向测试（vitest、tsc、eslint、prettier）。需要 `powershell.exe` 的架构测试在 Linux 上按已知基线失败，未处理。

### 未做与已知限制

- 未接入生成、评审、交接上下文（P1-04）；未做人物处境汇总（P1-02）。
- 不从正文自动提取认知，全部由作者录入；原有人物状态的“知情范围”仍是自由文本，未迁移或合并。
- 分支只是标签（空为主线，分支只看到主线和自己），没有分支管理、合并或分支正文。
- 读者认知只按章定位；人物认知必须以事件定位，不能按章推断。
- 调整早章、移走传话后对依赖认知的复查与影响清单留给 P1-07；当前只标证据待复核和起止事件失效。
- 立场校验读取事件与故事规划仓库不在同一写锁内，极端并发下仍以保存时的校验为准。
- 没有新增 Playwright 场景，未跑 Windows 门禁和 E2E。

<a id="p1-02"></a>

## P1-02 人物此刻的处境

2026-12-16 · 分支 `codex/p1-02-character-state`，基线 `ffabef5`（含 P1-01），迁移 `0030_add_character_traits`（单独分支上 `down_revision` 为 `0028_add_story_knowledge`；集成分支 `codex/p1-integ-b` 中已改接为 P1-03 的 `0029_add_scene_goal_progress_basis`，迁移链 0027→0028→0029→0030）。未合并，未跑 Windows 门禁与 E2E。

### 取舍：不建第二套人物状态

原时间线里的“人物状态区间”（`story_control_revisions` 的 state，F03 批量提取采用后也写进这里）已经是“某人物某项从哪个事件到哪个事件成立”的权威记录。P1-02 直接扩展它，而不是另建一张时点状态表：作者录入的处境项、F03 采用的状态、时间线上的状态是同一条记录，时间线的重叠警告、F03 结束旧状态都照常作用于它们。原状态接口（`POST/PUT /state-intervals`，请求体带 `expected_version`）保持兼容；更新接口另外接受 `If-Match`（见“接口”）。修订各版本保存在原表里，但没有单独的修订历史查询接口。

内在档案没有并入人物卡（`character_revisions`）。人物模块是严格分层的独立模块，人物卡的字段、请求体和 30 多个契约测试、备份与导出格式都按“名字/定位/档案文本”固定；改它的列会波及面过大。因此内在档案是挂在人物上的独立追加式文档，沿用同样的强 ETag / `If-Match` / 412 约定，但版本号与人物卡的 ETag 各自独立。这一点与任务书“沿用现有档案 ETag”的字面要求有差别，集成时如需合并可再议。

### 数据

| 对象 | 保存 | 说明 |
| --- | --- | --- |
| 内在档案（新表 `character_trait_revisions`） | 欲望、底线、价值取舍、恐惧、习惯、声音（说话方式）、成长节点（可挂故事事件，可缺省为时点未知）、备注 | 全部可选，只填关键项即可；空项在汇总里列为“未填写”。每次保存追加一个完整版本，触发器禁止改写和删除，可查修订历史。 |
| 时点状态（原人物状态区间扩展） | 新种类：单向关系、地位、承诺、能力代价、所在地点、资源余量、最近选择、立场（原有身份、伤势、持有物、知情范围、其他保留）；新字段：对方人物、作者自定度量（仅关系与资源）、物品归属（拥有/持有/借出给/借自，借出借入须写对方）、分支、原文证据（章节修订 + 原文，最多 10 条）、备注、撤销原因 | 写在原 JSON 修订里，无表结构变化。开始事件可以缺省（“未知”）；旧状态没有新字段，读回为无对方、无证据、主线，不补造。 |

校验：对方人物须是本书其他人物；新增或改动的起止事件须存在、未归档，且属于主线或本条所在分支；结束不得早于开始；新增证据逐字核对当前保存的章节正文（与 C-2/P1-01 相同，引文不在正文 422，章节已改版 409）；新关联的事实须已确认；撤销（归档）必须填写原因。F03 采用状态卡时，把已核对过的原文作为该状态的证据一并保存；F03 送给模型的“未结束状态”仍只含原有五种、起点已知、主线上的状态，模型请求契约不变。

### 查询

`CharacterSituationService.character_situation_at`（HTTP `GET /api/v1/projects/{project_id}/character-situation?character_id=&at_event_id=&branch_id=`）只读、零模型请求：

- 按 P1-01 的故事时间偏序截断，从不使用叙述顺序：开始事件在所问事件之前或同时、结束事件在其之后的项“此时生效”；区间含开始、不含结束（在“伤愈”事件处，“中箭”已结束、“痊愈”已开始）。倒叙章节讲述的早期时刻不会出现之后才发生的伤势、借还或立场变化。
- 开始未记录、开始或结束与所问事件先后不明、起止事件已归档的项返回“未知”及原因；撤销的、其他分支的、尚未开始的、已结束的项不计入并分别计数。
- 返回：内在档案及未填写项；成长节点是否已到达（已到达/尚未/未知）；本人物的各项（附对方姓名、证据及其是否待复核、失效事实、问题提示）；他人指向此人物的单向记录（关系、承诺、借出、立场），信任等不要求对称；没有任何记录的种类列为“未记录（未知）”；同一项同时有多个不同值时提示核对；最近选择只在故事先后能确定时标出，先后不明时不认定。
- 同时附上 P1-01 `knowledge_at` 给出的该人物在同一事件的认知。

这项查询供 P1-04/P1-05 接入，本任务没有接入任何生成、评审、交接或推演请求。

### 接口

新增 5 个故事规划接口：处境查询；内在档案读取（有档案时返回 `ETag`）、新建（201）、更新（`If-Match`，缺失 428、格式错 400、版本不符或已存在时再新建 412 `CHARACTER_TRAITS_VERSION_CONFLICT`）、修订历史。写入沿用全局 CSRF。引用无效 422 `STORY_CONTROL_INVALID`。原状态接口沿用并扩展字段；`PUT /state-intervals/{id}` 现可只带 `If-Match`（缺失且请求体也无 `expected_version` 时 428、格式错 400、版本不符 412 `STATE_INTERVAL_VERSION_CONFLICT`），原请求体 `expected_version` 照旧可用（不符仍 409 `STORY_CONTROL_CONFLICT`），两者同时给出须一致否则 400；新建和更新响应附 `ETag`。前端暂仍使用请求体方式。旧库需先“备份并启用 AI 协作”升级到最新版本才能使用故事规划，正文写作不受影响。

### 界面

人物编辑页底部默认折叠的“此刻的处境”区，展开后才读取：编辑内在档案（六项文本与成长节点，保存失败或版本冲突时保留输入）；列出该人物的时点状态并可新建（种类、项目、内容、归属、对方、度量、起止事件、分支、证据原文）或填原因撤销；选择事件（和分支）查看处境，显示生效项与证据、待复核与“未知”原因、未填写与未记录项、他人对此人物的单向记录、成长节点和此时认知。结构页时间线的人物状态列表兼容新种类和“开始时点未知”。

### 验收覆盖（自动化）

`tests/backend/test_character_situation.py` 在真实迁移库和 HTTP 上覆盖：甲信任乙 80、乙提防甲 −20 的不对称及互看；中箭→伤愈的区间（伤前尚未、伤中生效、伤愈处已结束）；第四章倒叙结识那天不含之后的伤；无关联事件处返回“未知”；借剑→还剑时甲“拥有+借出”、乙看到借给自己的记录，还剑后借出结束；对朝廷由效忠改为反叛的区间；最近选择及先后不明时不认定；证据逐字核对、可回看章节与原文、改正文后待复核、引用旧版 409；未附证据的提示；内在档案只填关键项时其余显示未填写、未记录种类列为未知、成长节点到达与未知；If-Match/ETag/修订历史、CSRF、禁改触发器；人物状态更新的 If-Match 与 expected_version 兼容（含 412/409/428/400 与 ETag）；撤销须原因且历史保留；分支隔离；旧状态缺新字段可读；附带 P1-01 认知；各类校验拒绝与查询参数拒绝。`test_story_control.py` 的归档用例改为须带撤销原因；`test_timeline_extraction.py` 断言 F03 采用的状态带原文证据。前端 `tests/frontend/character-situation.test.tsx` 覆盖客户端路径与头、解析拒绝、旧状态解析、内在档案编辑（冲突保留输入、首次新建）、时点状态新建（借出+证据）与撤销、按事件查看处境、读取失败与未展开不读取。

只在 Linux 跑了受影响的后端定向测试（新测试，故事规划、时间线提取、P1-01 认知，迁移/升级/备份，接口与表清单，架构边界）和前端定向测试（vitest、tsc、eslint、prettier）。需要 `powershell.exe` 的架构测试在 Linux 上按已知基线失败（与基线 `ffabef5` 同为 78 项），未处理。

### 未做与已知限制

- 未接入生成、评审、交接上下文与推演（P1-04/P1-05）。
- 不从正文自动提取处境，全部由作者录入或经 F03 批量提取后作者采用；F03 仍只提取原有五种状态。
- 内在档案独立版本化，未并入人物卡 ETag（见上文取舍）。
- 人物状态的各版本保存在库中，但没有修订历史查询接口和界面；时点状态界面只有新建与撤销，未提供逐项修改表单。
- “最近选择”只按故事先后判断；度量是作者自定刻度，系统不比较、不累加、不推算余量变化。
- 调整早章后对依赖处境的复查与影响清单留给 P1-07；当前只标证据待复核和起止事件失效。
- 状态校验读取事件与写入不在同一写锁内（沿用原有做法），极端并发下以保存时的校验为准。
- 没有新增 Playwright 场景，未跑 Windows 门禁和 E2E。

<a id="p1-03"></a>

## P1-03 把本步目标交给主笔

2026-12-16 · 分支 `codex/p1-03-scene-goal`，基线 `51fca84`，迁移 `0029_add_scene_goal_progress_basis`（集成分支 `codex/p1-integ-a` 中 `down_revision` 已改接为 P1-01 的 `0028_add_story_knowledge`；单独分支上原为 `0027_flexible_rewrites`）。未合并，未跑 Windows 门禁与 E2E。

### 数据

| 对象 | 保存 | 说明 |
| --- | --- | --- |
| 章节规划场景（`chapter_planning` 修订 JSON） | 每个场景新增可选“本场目标”：视角人物、开场局面、行动目的、未决问题、结束条件、禁露事项（最多 10 项、每项 1–200 字、不重复） | 随规划修订一同版本化，无表结构变化。视角人物必须属于本项目。旧规划没有该字段，读回为“未记录（未知）”，不补造。每个场景另有内容版本（场景内容的哈希），用于判断目标或推进点是否改过。 |
| 场景进度标记（`writing_job_scene_marks`，迁移 0029） | 新增可空列 `basis`（`adoption`/`manual`）、`evidence_kind`/`evidence_id`（采用依据：逐段任务或整章候选稿）、`scene_version` | 只加列，原表、原有行与禁改触发器不变。0029 之前的“已完成”标记依据为空，界面显示“依据未记录（旧记录），需重新核对”，不回填。存在新依据数据时拒绝降级。 |

不新增表、接口或触发器；场景目标不另建权威数据，只是规划修订的一部分。

### 本步目标进入请求

- 逐段生成、整章候选稿、一致性评审的“准备”请求可带 `scene_id` + `scene_version`（作者当前看到的场景版本）。服务端核对版本，不符返回 409 `AI_SCENE_GOAL_CHANGED`；准备后冻结为任务的 `scene_target`，预览、发送与评审都使用冻结的目标。
- 本步目标作为单独标注的上下文来源 `[scene_goal]`，紧跟正文之后、早于大范围背景；若因预算会被截断（可能丢掉禁露事项）则拒绝准备，而不是发送部分目标。系统提示要求只写本场、以视角/开场/目的为准、达到结束条件可停、不得揭示或暗示禁露事项、未记录字段不得自行补设。
- 其他场景的目标和禁露事项不进入规划正文上下文（规划序列化时排除所有场景的 goal），只有选中的场景经 `[scene_goal]` 进入。
- 本场目标或推进点改版后，按旧版本准备的任务发送被拒，需要重新准备（重核）；切换场景只影响之后新准备的请求，不改写已冻结的任务。未指定场景时行为与之前相同（按整章规划）。
- 全程沿用既有计量网关、发送前预估、严格预算与云端同意；准备阶段零模型请求。

### 场景进度（行为变化）

**收紧：原先“本章任一候选被采用后，任一场景都可标记完成”，现改为：**

- “按采用记录完成”（`basis=adoption`，默认）只认为该场景当前版本准备、并经作者采用的候选（逐段任务或整章候选稿的采用回执）；采用其他场景或未指定场景的段落不会让本场可标记完成。缺少依据返回 409 `WRITING_JOB_SCENE_EVIDENCE_REQUIRED`；场景版本与提交的不符返回 409 `WRITING_JOB_SCENE_VERSION_CHANGED`。
- “手动确认完成”（`basis=manual`）不需要采用记录，作为作者自己的确认记录，并在界面单独标明。
- 生成或采用仍不会自动改变场景进度；系统不检查、不评判正文是否写到了目标。

### 界面

- 章节规划编辑器：每个场景可“填写本场目标”（视角人物从项目人物中选），可清除；禁露事项每行一项，前端限制 10 项，重复或单项超过 200 字时就地提示并阻止保存（与服务端校验一致）。旧场景显示“尚未记录本场目标（旧规划视为未知，不会自动补设）”。
- 写作台 AI 助手的“本步目标”：选择本章场景后显示规划版本、推进点数和本场目标各字段（视角人物显示名字，未填写的显示“未填写”）；未记录目标的场景显示“未知”。当前逐段任务按其他场景准备时提示切换后需重新准备；本场目标改版后提示旧任务需重核；所选场景被删除时取消选择；可“重新读取规划并核对目标”。有跨章任务时可在此设本步目标、按本场采用记录完成、手动确认完成或重开本场。
- 写作任务抽屉的场景进度：完成按钮分为“按采用记录完成”（本场无依据时禁用）与“手动确认完成”；已完成场景显示依据（本场采用记录 / 作者手动确认 / 旧记录未记录需重新核对）；上述两个 409 有对应中文提示。

### 验收覆盖（自动化）

- 后端 `tests/backend/test_scene_goal.py`：切换场景改变冻结的请求、预览与发送；场景版本冲突与只影响目标场景的失效；整章候选稿与评审携带目标并在改版后失效；进度须有本场采用依据或明确手动确认；整章候选稿采用回执作为本场依据、旧标记显示未知；旧场景无目标为未知、视角人物须属于本项目；各字段长度与数量限制。`tests/backend/test_writing_job_scenes.py` 已按收紧后的规则更新。
- 前端 `tests/frontend/scene-goal.test.tsx`：本场目标填写保存（禁露事项去空白/空行）、重复与超长阻止保存、10 项上限提示、清除目标；本步目标选择器切换场景后的字段变化、未记录目标显示未知、按其他场景准备时提示重新准备、改版后更新所选版本并提示重核、场景删除后取消选择。`tests/frontend/writing-jobs.test.tsx` 新增两种完成方式的显示与提交参数（含 `basis`、`scene_version`）及两个 409 提示。

只在 Linux 跑了定向测试：后端 `test_scene_goal.py` + `test_writing_job_scenes.py`（11 项通过，假传输，未调用任何真实模型）；前端 tsc、eslint、prettier，以及 vitest 定向文件 `scene-goal`、`writing-jobs`、`writing-jobs-client`、`chapter-planning-editor`、`novel-structure-workspace`、`writing-preparation-api`、`story-memory-workbench`、`ai-workflow`、`ai-workflow-upgrade`、`chapter-draft` 及其他引用写作准备/任务的组件测试，全部通过。`tests/architecture` 258 项通过、78 项失败，失败全部是 Linux 上缺少 `powershell.exe` 的已知基线，未处理。后端提交时已同步更新迁移版本相关的清单测试；未跑全量后端与 Windows 门禁。

### 未做与已知限制

- 未新增或运行 E2E（浏览器中“选甲板夜谈后预览、生成、评审都明确本场目标”的验收 I 只有组件与 HTTP 层自动化覆盖）。
- 未在真实模型上评价本场目标对生成内容的实际约束效果；禁露事项只通过提示约束，系统不检测正文是否泄露。
- 不按场景自动准备下一步，也不自动推进本步目标；已结束章节的场景回改未处理。
- 0029 之前的旧“已完成”标记只显示“依据未记录”，没有提供批量重新核对的入口，需作者逐条恢复待写后重新标记。
- 迁移的 `down_revision` 已在集成分支 `codex/p1-integ-a` 改接到 `0028_add_story_knowledge`；P1-02 的 0030 在 `codex/p1-integ-b` 中接在 0029 之后。

<a id="p1-04"></a>

## P1-04 开新章与跨卷选材

2026-12-16 · 分支 `codex/p1-04-retrieval`，基线 `86fef72`（集成 B，PR #68，含 P1-01/P1-02/P1-03），迁移 `0032_add_story_entities`（`down_revision` `0030_add_character_traits`；P1-08 的 `0031` 集成时需改接，二者之一接在另一者之后）。未合并，未跑 Windows 门禁与 E2E。

### 设计

每次“准备”请求（逐段生成、整章候选稿、一致性评审）都经同一个 `MaterialSelectionService`（`backend/src/aiwebnovel/story_control/selection.py`）选材，按以下顺序：

1. **过滤**：只取本书；主线加本请求的分支；只取故事时间在本场时点或之前的事件（时点取本章/本场关联事件中故事时间最早者，倒叙场景不会继承“未来”）；按用途决定可见范围（见信息边界）。
2. **检索**：按本场目标、出场人物及其别名、地点、章节标题与规划、未完行动、到期伏笔取候选。新增追加式“名物与别名”词条（`story_entity_revisions`），词条与别名逐字匹配，不依赖任何语义服务；同名异物按词条区分，无法区分时在清单的说明里提示。事实召回新增 `RecallFocus`：被本次请求提及的事实先于“按新近”排序。
3. **区分上文与前因**：叙述顺序上的上文结尾（阅读顺序中本章前一章，可跨卷）与故事时间上的前因（时点之前的事件）分别成为来源，不混用。
4. **作者固定/排除 + 固定预算**：固定项总是优先，不能放入时拒绝而不是丢弃；排除项不进入；其余按固定字符预算（`SELECTION_CHARACTER_LIMIT` = 8000 字，不含事实召回自身的预算）取舍。

产出的选材清单（`SelectionManifest`）记录用途、分支、时点、视角、检索方式、选材设置版本，以及每一项纳入或省略的理由、命中的词、字数和来源版本，随请求冻结（存于既有请求 JSON，不建第二套权威数据）。新增来源标签：未完行动、到期伏笔、故事前因、人物认知、人物此刻的处境、名物与别名。

### 信息边界

- **主笔（writer）**：视角人物及其他出场人物的认知，标为“某人相信……”（人物所信，非客观事实）；读者已知而人物不知的内容标为“读者已知·某人不知”，并要求不得作为该人物的行动理由；尚未向读者披露、在场人物也不持有的真相一律不进入。
- **评审（reviewer）**：额外可见带标记的真相，用于检查一致性。
- **秘密泄露检查**：对主笔请求，扫描将要发送的各来源（设定、摘要、事件、规划等）里是否逐字出现被扣留的秘密命题；出现则拒绝准备（409 `AI_SELECTION_SECRET_LEAK`），提示排除该来源或改用不含秘密的片段。

### 预算拒绝与固定失效

- 必需或固定的材料放不进预算：拒绝准备（409 `AI_SELECTION_BUDGET_CONFLICT`），细节列出放不下的项，并建议把本场拆成两个场景、取消部分固定或排除大范围背景；不静默截断。
- 固定的选材不能用于本次请求（在本场时点之后、已撤销等）：409 `AI_SELECTION_BLOCKED`。固定的事实失效或超出事实召回预算：沿用 `AI_RECALL_PINS_INVALID`。
- 准备之后、发送之前，所依据的记录被修改：发送前逐项核对来源版本，不符拒绝发送（409 `AI_SELECTION_CHANGED`），需重新准备；事实和上文章节由各请求原有的版本检查负责。
- 选材预览遇到以上预算冲突、固定项失效或固定事实失效时，返回 `blocked: true` 与 `problem` 说明，而不是报错。

### 降级

- 不依赖语义服务：词条与别名逐字匹配始终可用。作者选择语义召回而语义索引不可用时，清单 `retrieval_mode` 记为实际使用的方式，`retrieval_note` 写明“语义索引不可用”，仍按词条匹配排序。
- 0032 之前的请求、评审和选材设置没有选材清单或新字段：读回为 `null`，界面显示“未记录（未知），如需核对请重新准备”，不补造。

### 固定与排除

- 沿用每章召回设置（`story_control_revisions` 中的 recall policy，同一版本号与乐观并发）：原有 `pinned_fact_ids`/`excluded_fact_ids` 之外新增 `pinned_items`/`excluded_items`（键形如 `source:story_bible`、`event:…`、`stance:…`、`entity:…`）。同一项只能固定或排除其一。
- 修改设置只影响之后新准备的请求；已准备的请求保持冻结的清单。

### 接口

新增 5 个（总数 182 → 187，故事规划 52 → 57），均不调用模型：

- `GET/POST /api/v1/projects/{project_id}/story-entities`、`PUT /api/v1/projects/{project_id}/story-entities/{entity_id}`（需 `If-Match`，缺失 428、版本不符 412 `STORY_ENTITY_VERSION_CONFLICT`）、`GET …/story-entities/{entity_id}/revisions`：名物与别名词条，写入需 CSRF，响应带强 `ETag`。
- `POST /api/v1/chapters/{chapter_id}/material-selection/preview`：只读预览本次准备将冻结的选材，以及会被拒绝的原因。
- AI 工作流（逐段）与一致性评审的准备请求可选带 `story_event_id`、`branch_id`；任务与候选稿返回 `selection`，评审结果新增 `material`（评审材料与选材清单）。

表 51 → 52（`story_entity_revisions`），触发器 48 → 50（禁改、禁删）。

### 界面

- 写作台 AI 助手“生成”页：任务预览下列出选材清单（时点、视角、检索方式、核查项、纳入与省略理由），每项可“固定纳入 / 排除 / 恢复默认”，写入本章选材设置，提示“将用于下次准备，本次请求不变”。
- 章节候选稿“下一段将发送的内容”：只读显示选材清单。
- 评审页“查看评审实际发送内容”：只读显示评审冻结的选材清单（无固定/排除按钮），旧评审显示“未记录（未知）”。
- 新增中文错误提示：预算冲突、秘密泄露、固定项被阻止、选材已变化。

### 验收覆盖（自动化）

后端 `tests/backend/test_material_selection.py`（11 项）：

- **E（人物认知与秘密）**：`test_e_belief_reaches_runs_drafts_and_reviews_by_viewpoint`（视角人物的认知以“相信”进入逐段、整章与评审）、`test_e_secret_never_leaks_through_settings_or_summaries`（未披露真相不经设定或摘要进入主笔请求，读者已知标注）。
- **G（早期伏笔与同名物）**：`test_g_empty_chapter_finds_the_early_clue_through_title_plan_and_alias`（空白新章靠标题、规划与别名找回早期线索，被新近事实挤掉的问题消失）、`test_g_same_named_object_pin_exclude_and_semantic_fallback`（同名异物区分、作者固定/排除优先、语义不可用时降级）。
- **K（跨卷与倒叙）**：`test_k_next_volume_empty_chapter_sees_previous_ending_and_open_action`（下一卷空白章看到上卷结尾与未完行动）、`test_k_flashback_keeps_narrative_ending_apart_from_lived_time`（倒叙场景区分叙述上文与故事时间前因，不取时点之后的事件）。
- 其他：别名与歧义（无语义服务）、预算冲突拒绝并给拆分建议、固定/排除/选材设置版本与发送前核对、词条追加式版本与校验、预览遇固定事实失效返回 blocked。

前端 `tests/frontend/material-selection.test.tsx`（10 项）：清单解析与旧请求为 null、任务解析保留清单、固定/排除/恢复的纯函数、带 CSRF 与版本写回设置、清单组件显示与操作、评审冻结清单的解析与评审面板只读显示/旧评审未记录。

只在 Linux 跑了定向测试（假传输，未调用任何真实模型）：后端 `test_material_selection`、`test_ai_workflow_upgrade`、`test_novel_structure_migration`、`test_migrations`、OpenAPI/接口/表/触发器/持久化清单测试（`test_character_http_openapi`、`test_project_list_api_openapi`、`test_project_api_openapi`、`test_story_bible_http_openapi`、`test_*_persistence_models`、`test_novel_structure_http_contracts`）、`test_author_backup_service`/`test_author_backup_http`、`test_export_http`、`test_story_control`、`test_story_memory`、`test_chapter_drafts`、`test_ai_writing_*`，全部通过；ruff 通过，mypy 只有 Linux 上 `ctypes.WinDLL` 的 3 个已知基线错误。`tests/architecture` 258 项通过、78 项失败，失败集合与 main 基线一致（Linux 缺 `powershell.exe` 等），未处理。前端 tsc、prettier、eslint（改动文件）通过；vitest 定向 `ai-workflow`、`ai-workflow-upgrade`、`chapter-draft`、`novel-structure-workspace`、`scene-goal`、`story-control`、`story-memory-api`、`story-memory-workbench`、`writing-jobs`、`writing-jobs-client`、`material-selection` 共 11 个文件 184 项通过。

### 未做与已知限制

- 秘密泄露检查只做逐字匹配：改写、同义、拆分表述的泄露检测不到。
- 词条允许单字名称/别名，逐字匹配时单字可能大量误命中；未做最小长度或分词限制。
- 选材尚未接入外部交接（D2 handoff）与推演（P1-05）。
- 界面不能指定故事时点或分支：默认时点由本章/本场关联事件推定；时点与分支只能经接口参数（AI 工作流与评审的准备请求、选材预览的 `story_event_id`/`branch_id`）传入，写作台没有对应选择器。
- 名物与别名词条只有接口，没有专门的编辑界面。
- 未新增或运行 Playwright E2E，未跑 Windows 门禁；未在真实模型上评价选材效果。
- 迁移 0032 接在 0030 之后；与 P1-08 的 0031 集成时需改接 `down_revision`。

<a id="p1-05"></a>

## P1-05 关键选择推演

2026-12-20 · 分支 `codex/p1-05-simulation`，基线 `62db4e3`（P1-04，PR #70；#70 含 #64–#68），迁移 `0033_add_story_simulations`（`down_revision` `0032_add_story_entities`；P1-08 的 `0031` 集成时需改接）。未合并，未跑 Windows 门禁与 E2E。

### 设计

作者在写作台“本步目标”下展开“推演关键选择（可选）”，选 1–4 位人物，给出局面或结局，准备一次推演请求，确认预估后发送一次，得到 1–3 条方案作为候选。推演结果只是候选记录，不是故事事实；只有作者明确采用的一条会写入一个场景的本场目标。

- **数据**：新表 `story_simulations`（`id`、`project_id`、`chapter_id`、`version`、`payload` JSON，按项目+章节索引；每书最多 300 条），保存冻结的逐人物请求、模型方案、作者的修改/合并/舍弃/异常与采用回执。用量操作新增 `story_simulation`（`model_usage_attempts` 的操作约束随迁移扩充，降级时若已有推演用量或推演记录则拒绝降级）。不建与正文、事实、人物状态或用量并行的第二套权威数据。
- **服务**：`backend/src/aiwebnovel/story_control/simulation.py`（`SimulationService`），模型与校验在 `simulation_models.py`，持久化在 `simulation_persistence.py`，路由在 `story_control/web.py`。
- **选材**：P1-04 的 `MaterialSelectionService` 新增用途 `character`。每位人物各自走一次选材，视角固定为该人物，只保留该人物可接触的资料（其认知标为“相信”、此刻处境、内在档案、亲历事件、相关名物），并给出每项纳入/省略理由。

### 信息边界

- 每位人物只得到自己的资料；其他人物的私密资料、其他人的认知不进入该人物的材料（`involve` 只纳入被推演者本人）。
- 本章的作者固定项（为主笔选的）不被推演继承；作者的排除项仍生效。
- 叙述上文正文、已确认的正文事实、设定与作者计划**不默认附带**：整段正文无法按人物认知安全切分，事实是否为该人物所知未记录。清单中列为省略并说明理由，需要时由作者把人物亲历的片段写进给定局面。
- 秘密检查：对每位人物，凡是该人物不持有的有效命题（包括读者已知而该人物不知的）都视为秘密，逐字扫描其冻结的各项文本；作者给定局面须不含**任何一位**参与人物不持有的秘密。出现即拒绝准备（409 `AI_SELECTION_SECRET_LEAK`）。
- 系统提示要求：人物只能引用自己材料中的键作为依据；给定局面是在场人物都可知的；给定结局是作者计划，人物并不知道，不能作为人物动机；缺能力/资源/信息/动机/时机时必须写明前提及如何补足，不得跳过。

### 给定局面与给定结局

- `mode=situation`（给定局面，≤2000 字）：推演在此局面下各人物可能的行动，`reaches_outcome` 为 `not_applicable`。
- `mode=outcome`（给定结局，≤1000 字，必填）：逆推实现结局还缺的动机和条件，`reaches_outcome` 为 yes/partial/no，并列出缺失项（`missing`）与可在前文补写的铺垫（`setups`）。
- 局面没有真正冲突或选择时，模型应返回 `quiet: true` 且只给一条方案；界面显示“模型认为本场没有真正的冲突或选择，可以直接写”。
- 可选附推演要求（≤500 字）、本章场景及其版本、故事时点 `story_event_id`、分支 `branch_id`。

### 发送与校验

- 准备（`POST …/story-simulations`）冻结完整请求，不发送任何模型请求；返回每位人物的可接触资料与清单。
- 预估（`GET …/estimate`）沿用 B-2 发送前预估；发送（`POST …/send`，`If-Match` + CSRF）在 `usage_attribution("story_simulation")` 下经现有计量网关单次发送，严格预算超出时本地拒绝且记录保持“待发送”（未发送）；云端模型需 `cloud_consent`（否则 409 `STORY_SIMULATION_CONSENT_REQUIRED`）。
- 发送前逐项核对冻结资料的来源版本与场景版本：人物利益、认知或处境改动后，旧请求被拒（`AI_SELECTION_CHANGED` / `STORY_SIMULATION_SCENE_CHANGED`），需重新准备。
- 回复必须是严格 JSON（1–3 条方案，各字段有长度与条数上限）；否则推演标为失败、保留原始回复（≤20000 字）作为证据，**不自动重试**。模型或网络失败同样标为失败。
- 每条方案自动检查：引用了该人物不可接触的依据（`unreachable_basis`）、出现未参与推演的人物（`unknown_character`）、前提未满足却没写补足办法（`unsupplied_prerequisite`）。有问题的方案在界面标出且不能采用。
- 其他错误码：`STORY_SIMULATION_VERSION_CONFLICT`（版本不符，缺 `If-Match` 为 428）、`STORY_SIMULATION_CONFLICT`（状态不允许）、`STORY_SIMULATION_INVALID`、`STORY_SIMULATION_NOT_FOUND`、`STORY_SIMULATION_OPTION_INVALID`、`STORY_SIMULATION_OUTPUT_INVALID`。

### 作者处理与采用只写本场目标

- 审阅（`PUT …/review`，`If-Match`）：修改方案、合并 2–3 条方案（合并时每位人物保留首个行动）、舍弃方案、记录最多 10 条“暂不解释的异常”。这一步不写任何故事数据。
- 采用（`POST …/adopt`，`If-Match`，带 `choice` = `option:n`/`merged:n`、场景及场景版本）：再次核对资料版本与场景版本，经正常章节规划保存写入**该场景的本场目标**——行动目的写为“【推演选定】方案名 + 各人物行动与动机”，异常追加到未决问题并注明“本场不要解释”，开场局面与结束条件只在原本为空时填入给定局面/方案预期；超过字段上限时拒绝而不截断。同一选择重复采用不再写入，换选择须新推演。
- 未选的方案留在推演记录里，不进入人物状态、事实或正文；推演不生成正文。

### 接口

新增 7 个（总数 187 → 194，故事规划 57 → 64），写入均需 CSRF，响应带强 `ETag`：

- `GET/POST /api/v1/projects/{project_id}/story-simulations`（列表可按 `chapter_id` 过滤；准备）
- `GET …/story-simulations/{simulation_id}`、`GET …/{simulation_id}/estimate`
- `POST …/{simulation_id}/send`、`PUT …/{simulation_id}/review`、`POST …/{simulation_id}/adopt`（均需 `If-Match`）

表 52 → 53（`story_simulations`），触发器保持 50（推演记录是可变的候选记录，以版本号做乐观并发，不加禁改触发器）。

### 界面

`frontend/src/features/story-control/components/StorySimulationPanel.tsx` 挂在写作台 AI 助手“本步目标”下，默认折叠，展开前不读取。选择人物（最多 4 位）、入口（给定局面/给定结局）、推演要求和模型；准备后显示“每位人物实际可接触的资料”和“查看将发送的完整内容”；预估后单次发送；方案逐条显示行动、动机、依据、前提、代价、预期、反应、风险与问题标记；可修改、合并、舍弃、记录异常；采用写入当前在“本步目标”选中的场景并刷新规划。发送被拒时保留冻结请求与错误提示；失败时可查看模型原始回复。API 客户端 `frontend/src/features/story-control/api/storySimulation.ts` 严格解析并拒绝其他书的记录与未知问题码。

### 验收覆盖（自动化）

后端 `tests/backend/test_story_simulation.py`（8 项）：

- `test_each_character_gets_only_their_reach_and_preparation_sends_nothing`：每位人物只得到自己可接触的资料；准备不发请求。
- `test_shared_situation_may_not_carry_a_secret_any_participant_lacks`：给定局面含任一人物不持有的秘密时拒绝。
- `test_send_is_metered_once_and_options_stay_candidates`：单次计量发送，方案只是候选，不写故事数据。
- `test_changing_a_characters_interests_changes_the_request_and_blocks_the_old_one`：人物利益变化后新请求不同、旧请求被拒。
- `test_only_the_adopted_option_is_written_into_the_scene_goal`：只有采用项写入本场目标，未选方案不进入。
- `test_outcome_entry_quiet_scene_and_invalid_reply`：给定结局入口、无冲突场景、无效回复保留证据且不重试。
- `test_budget_consent_if_match_and_output_parsing`：严格预算拒绝、云端同意、`If-Match`、输出解析上限。
- `test_migration_adds_the_table_and_ledger_operation_and_downgrades`：迁移建表与用量操作、可降级（无数据时）。

前端 `tests/frontend/story-simulation.test.tsx`（7 项）：接口带 CSRF/If-Match 且严格解析；拒绝他书记录与未知问题码并映射错误；合并保留每人首个行动；展开前不读取、按所选场景准备并显示每人资料；给定结局须先填结果；舍弃/合并/记录异常并只采用所选方案；发送被拒不丢失冻结请求。

只在 Linux 跑了定向测试（假传输，未调用任何真实模型）：后端 `test_story_simulation`（8）、`test_material_selection`（11）、`test_ai_workflow_upgrade`（28）、`test_ai_writing_http`（38）、`test_novel_structure_http_contracts`（56）、`test_migrations`、`test_*_migration`（novel_structure/character/story_bible/project）、OpenAPI 清单（character/project/project_list/story_bible/revision_history）、`test_*_persistence_models`（character/project/story_bible）、`test_author_backup_service`（72）/`test_author_backup_http`（25）、`test_export_http`/`test_export_application`，全部通过；ruff（format + check，backend/src、tests/backend、tests/architecture）通过；`mypy --platform win32 backend/src/aiwebnovel` 无问题（321 个文件）。`tests/architecture` 258 项通过、78 项失败，失败集合与基线 `62db4e3` 逐条一致（Linux 缺 `powershell.exe` 等），无新增。前端 tsc、prettier 全量、eslint（改动文件）通过；vitest 定向 `ai-workflow`、`ai-workflow-upgrade`、`scene-goal`、`chapter-draft`、`novel-structure-workspace`、`material-selection`、`writing-jobs`、`writing-jobs-client`、`story-control`、`story-simulation` 共 10 个文件 162 项通过。

### 未做与已知限制

- 秘密检查只做逐字匹配（沿用 P1-04）：改写、同义、拆分表述的泄露检测不到。
- 推演不默认附带正文（上文结尾、已确认事实、设定、作者计划），只能由作者把人物亲历的片段写进给定局面。
- 每次最多 4 位人物、3 条方案（合并方案最多 3 条），每书最多 300 条推演记录。
- 推演不生成正文，也不自动修改人物状态、认知或事实；采用只写一个场景的本场目标。
- 界面不能指定故事时点或分支：只能经准备接口的 `story_event_id`/`branch_id` 传入；采用只能写入“本步目标”当前选中的场景。
- 未在真实模型上评价推演质量（方案是否真有差别、是否守住信息边界只由提示与结构校验约束，未做语义判断）。
- 未新增或运行 Playwright E2E，未跑 Windows 门禁。
- 迁移 0033 接在 0032 之后；与 P1-08 的 0031 集成时需改接迁移链。

<a id="p1-06"></a>

## P1-06 全书、分卷与配角行动

2026-12-20 · 分支 `codex/p1-06-wholebook`，基线 `5b58845`（P1-05，PR #71），迁移 `0034_add_book_plan`（`down_revision` `0033_add_story_simulations`；与 P1-08 的 `0031` 集成时随整条链改接）。未合并，未跑 Windows 门禁与 E2E。

### 取舍：不建第二套规划

主支线、阶段与结局仍是原有的全书/分卷目标（`story_control_revisions` 里的目标修订），伏笔去向仍写在原伏笔修订里：都是可选新字段，无表结构变化。P1-06 之前保存的目标读回为“线别未标注、无阶段、无备选结局”，伏笔读回为“无去向记录”，不补造。旧客户端只改原目标字段时（不带 `line`/`stages`/`ending_options`），服务端保留已存的这些字段；伏笔的去向记录只能由去向动作追加，普通保存带了不同的去向列表会被拒绝（422），不带则保留。新增的两张表：配角场外行动（追加式修订）和全书构想候选记录（候选，不是故事数据）。降级时若已有构想、配角行动、构想用量或带 P1-06 字段的目标/伏笔修订，拒绝降级。

### 数据

| 对象 | 保存 | 说明 |
| --- | --- | --- |
| 目标（原表 JSON） | `line`（主线/支线/未标注）；`stages`（最多 30 个：阶段名、变化、兑现条件、所需场景〔可指向章节与规划场景〕、依赖节点、状态〔计划/进行中/已达成/延后/放弃，后两者须理由〕、服务端维护的依赖基准 `basis`）；`ending_options`（仅全书目标，最多 5 个备选结局，来源为作者或构想） | `outcome` 仍是作者定下的结局，备选结局从不写入它。阶段版本为阶段内容的哈希（不含基准），其他阶段或目标其他字段的改动不改变它。 |
| 伏笔（原表 JSON） | `dispositions`：每次去向的种类（延迟/变形/部分兑现/回收/放弃）、理由、时间、改动前的标题、说明、状态与计划兑现章/卷、证据 | 新证据类型 `partial_payoff`（部分兑现，伏笔保持未完）。 |
| 配角场外行动（新表 `story_agenda_revisions`） | 人物、标题、计划、想要什么、联盟（盟友/对手/未定/利用）、误判（关于什么、误以为什么，可指向 P1-01 命题）、依赖节点、反应（未定/配合/拒绝/谈判/离开 + 做法 + 理由）、作者已定/暂定、状态（在场/离开）、备注、撤销原因、服务端维护的依赖基准 | 追加式，触发器禁止改写和删除，可查修订历史；更新需 `If-Match`。非“未定”的反应须写理由；“离开”与离场状态相互约束。暂定（默认）的场外行动在看板上列为“暂定，不作为场外事实”。 |
| 全书构想候选（新表 `book_blueprints`） | 冻结的灵感或旧稿章节（版本+正文）、人物表、已有目标标题、模型快照、模型卡片、作者修改、逐卡采用回执 | 候选记录，以版本号做乐观并发，不加禁改触发器；每书最多 200 条。 |

### 只重排受影响部分

依赖节点是目标、伏笔、事件、人物状态和阶段（`stage:<目标>/<阶段>`）。阶段或配角行动保存时，服务端为它的依赖记下当时的版本（基准）；之后只要某个依赖的版本变了或被删除，它就显示“需复核”并列出是哪一个节点（已改动/已删除）。基准只在作者新建、改动该阶段（或改动配角的反应/依赖）、或明确“确认仍成立”（`reconfirm_stage_ids` / `reconfirm`）时重新记下，只改计划文字不会悄悄清除需复核。因此改动主角的选择后：直接依赖它的阶段和配角被标出，未依赖它的阶段、配角和更深一层的阶段保持原样。影响预览（`GET …/book-plan/impact?key=`）沿依赖链列出所有受影响的阶段（含层级）、配角和所需场景，以及不受影响的阶段与配角数量；改动前后都可以查。阶段之间的依赖不得成环，阶段不能依赖自己所在的目标。

系统不会自动重写或重排受影响的阶段与配角反应：作者逐个确认仍成立，或为配角记录新的反应（拒绝、谈判、离开或配合）。

### 伏笔去向

`POST …/plot-threads/{id}/dispositions`（`If-Match` 为伏笔版本，不符 412 `PLOT_THREAD_VERSION_CONFLICT`）只对未完结伏笔（计划/已埋设/推进中）：

- 延迟：须给新的兑现章或兑现卷（不能与原计划相同），记下原计划；
- 变形：改标题或说明（须真有变化），记下原文字；
- 部分兑现：原文须逐字出自该章当前保存正文，追加 `partial_payoff` 证据，已埋设的伏笔转为推进中；
- 回收：同样逐字核对，追加兑现证据，转为已兑现；
- 放弃：理由写入伏笔备注（伏笔原有“放弃须写理由”的规则照旧）。

每一步都须写理由；已兑现或已放弃的伏笔不能再记录去向（需要时由作者正常编辑重开）。

### 长期搁置

看板按阅读顺序找到最后一个有正文的章节，列出在此之前超过 N 章（`dormant_after`，默认 10，1–1000）没有再出现的：未完伏笔（看原文证据所在章）、未结束的承诺（人物状态“承诺”的证据所在章）、人物（事件所在章、状态证据、伏笔证据）。没有任何带章节记录的列为“无法判断”及原因，不当作搁置。

### 全书构想候选

1. 准备（`POST …/book-blueprints`）：一句灵感（≤2000 字）或旧稿章节（≤10 章、合计 ≤3 万字、不含空章），可附额外要求；冻结请求与人物表、已有目标标题，**不调用模型**。
2. 预估（B-2）后发送（`If-Match` + CSRF）：在 `usage_attribution("book_blueprint")` 下经现有计量网关单次发送；严格预算超出时本地拒绝且记录保持“待发送”；云端模型须同意（否则 403 `BOOK_BLUEPRINT_CONSENT_REQUIRED`）。回复须为严格 JSON（核心矛盾 ≤3、阅读期待 ≤8、人物成长 ≤8、结局选项 ≤3、主支线 ≤6 且每条 ≤8 个阶段、待作者决定的问题 ≤8），否则标为失败并保留原始回复作证据，**不自动重试**；系统提示要求不得替作者定结局或编造场外事实，拿不准的写进问题。
3. 卡片自动核对：旧稿模式下卡片引文须逐字出自冻结正文；人物成长只能落到已有人物（模型给 `null` 时标“需要选定人物”）。有问题的卡不能采用；作者可在采用时修改卡片（保留模型原卡对照）。
4. 采用（`If-Match`）：勾选的卡逐张经正常校验写入，按卡确定的 id 幂等（重复采用不重复写入，已采用的卡不能再改）。核心矛盾 → 全书目标（结局为空，“未决定”）；主支线 → 带线别与阶段的全书目标（阶段依次依赖前一阶段，若本构想只采用了一条核心矛盾则挂在其下）；阅读期待 → 高优先级、状态“计划”的伏笔；人物成长 → 该人物内在档案的成长节点（时点未知）；结局选项 → 指定（或本构想唯一采用的核心矛盾）全书目标的**备选结局**，从不写入 `outcome`。旧稿引文所在章在准备后被修改则 409 `BOOK_BLUEPRINT_STALE`，一张都不写。未采用的卡和问题只留在构想记录里。

结局只有作者在目标上写下 `outcome` 后才算“已决定”；看板“等待作者决定”列出结局未定的全书目标、反应未定的配角和暂定的场外行动。

### 接口

新增 12 个故事规划接口（总数 194 → 206，故事规划 64 → 76），写入需 CSRF，带版本的响应附强 `ETag`：

- `GET /api/v1/projects/{project_id}/book-plan?dormant_after=`（看板：主支线与阶段及需复核、配角行动及需复核、伏笔去向、长期搁置、等待作者决定）
- `GET …/book-plan/impact?key=`（影响预览）
- `POST …/story-agendas`、`PUT …/story-agendas/{agenda_id}`（`If-Match`，缺失 428、不符 412 `STORY_AGENDA_VERSION_CONFLICT`）、`GET …/story-agendas/{agenda_id}/revisions`
- `POST …/plot-threads/{thread_id}/dispositions`（`If-Match`）
- `GET/POST …/book-blueprints`、`GET …/book-blueprints/{blueprint_id}`、`GET …/estimate`、`POST …/send`、`POST …/adopt`（后两者 `If-Match`）

阶段、线别与备选结局经原有目标接口（`POST/PUT …/arc-plans`）保存，`PUT` 可带 `reconfirm_stage_ids`。其他错误码：`STORY_AGENDA_INVALID`、`STORY_AGENDA_NOT_FOUND`、`BOOK_BLUEPRINT_CONFLICT/VERSION_CONFLICT/STALE/INVALID/NOT_FOUND/CARD_INVALID/OUTPUT_INVALID`。表 53 → 55，触发器 50 → 52，用量操作新增 `book_blueprint`。看板、影响预览、配角行动与伏笔去向都不调用模型。

### 界面

`frontend/src/features/story-control/components/BookPlanPanel.tsx`，挂在结构页“长篇规划与伏笔”底部，默认折叠、展开前不读取：等待作者决定；全书构想候选（来源、灵感或旧稿章节、模型、查看将发送的完整内容、预估后单次发送、失败查看原始回复、卡片勾选、为人物成长选定已有人物、为结局选项选择挂靠的全书目标、采用所选）；主支线与阶段（线别、结局已定/未定及备选、阶段详情、需复核原因与“确认仍成立”、改状态〔延后/放弃须理由〕、添加阶段〔依赖节点勾选〕、查看改动影响）；配角场外行动（作者已定/暂定、联盟、误判、反应、需复核提示、记录反应〔离开即离场，非未定须理由〕、“原反应仍成立”、新建/修改）；伏笔去向（记录去向表单与历史）；长期搁置（阈值、搁置列表与“无法判断”）。客户端 `frontend/src/features/story-control/api/bookPlan.ts` 严格解析并拒绝其他书的记录与未知枚举。用量面板补上 `story_simulation`（P1-05 遗漏）与 `book_blueprint` 的标签，否则这两类用量会让面板解析失败。

### 验收覆盖（自动化）

后端 `tests/backend/test_book_plan.py`（7 项）：

- `test_stage_basis_marks_only_dependents_and_impact_lists_them`：主角选择阶段改动后只有直接依赖它的阶段和配角需复核，更深一层和无关的不受影响；影响预览列出层级、配角与不受影响数；依赖自身目标、成环、未知节点被拒；旧客户端保存保留阶段；“确认仍成立”才清除。
- `test_supporting_characters_refuse_negotiate_or_leave_after_the_choice_changes`：改主角选择后两位配角需复核，只改计划文字不清除；作者为一人记录谈判、另一人先拒绝后离开；暂定场外行动与未定结局列入等待决定；校验、`If-Match`、修订历史、撤销与禁改触发器。
- `test_threads_delay_transform_partially_pay_off_pay_off_or_are_abandoned_with_reason`：延迟、变形、部分兑现（逐字证据）、回收、放弃须理由；保留原值；普通保存不能改写去向；已完结不再记录。
- `test_long_dormant_promises_threads_and_characters`：12 章中第 1 章后再未出现的伏笔、承诺、人物列为搁置，近章出现的人物不列，无记录的列为无法判断。
- `test_blueprint_from_one_idea_is_a_candidate_and_never_decides_the_ending`：准备不发请求、单次计量发送、卡片不改故事数据；成长卡须选定已有人物；采用写成目标/阶段/伏笔/成长节点/备选结局，结局保持未决定直到作者写入；重复采用不重复写入。
- `test_blueprint_from_old_manuscript_checks_quotes_staleness_failures_and_budget`：旧稿引文逐字核对、修改后采用、准备后改正文 409、无效回复失败留证不重试、严格预算本地拒绝、`If-Match`。
- `test_migration_adds_agendas_blueprints_and_ledger_operation_and_downgrades`。

前端 `tests/frontend/book-plan.test.tsx`（7 项）：接口路径、CSRF、`If-Match`、阶段保存带齐原目标字段、配角保存不带 id/版本；拒绝他书记录与未知去向；折叠前不读取；只有需复核的阶段有“确认仍成立”并按该阶段重核、影响预览；配角离开须理由并以离场保存；伏笔放弃须理由、搁置与无法判断显示；构想准备→单次发送→成长须选人物→只采用所选并指定结局挂靠目标。

只在 Linux 跑了定向测试（假传输，未调用任何真实模型）：后端 `test_book_plan`（7）、`test_story_control`、`test_foreshadow_extraction`、`test_plan_proposals`、`test_proposal_card_edit_undo`（共 62）、`test_story_simulation`、`test_material_selection`、`test_migrations`、`test_novel_structure_migration`、OpenAPI/接口/表清单（character/project/project_list/story_bible、`test_*_persistence_models`、`test_novel_structure_http_contracts`、`test_ai_writing_http`）、`test_export_http`/`test_export_application`、`test_character_situation`、`test_story_knowledge`、`test_timeline_extraction`、`test_chapter_drafts`、`test_usage_ledger`（共 234）、`test_ai_workflow_upgrade`、`test_author_backup_service`、`test_author_backup_http`（共 125），全部通过；ruff（format + check）通过；`mypy --platform win32 backend/src/aiwebnovel` 无问题（327 个文件）。`tests/architecture` 258 项通过、78 项失败，失败集合与基线 `5b58845` 逐条一致（Linux 缺 `powershell.exe` 等），无新增。前端 tsc、prettier 全量、eslint（改动文件）通过；vitest 定向 `book-plan`、`story-control`、`story-simulation`、`story-knowledge`、`character-situation`、`plan-proposal`、`foreshadow-extraction`、`timeline-extraction`、`model-usage-layout`、`usage-csv`、`candidate-comparison-usage`、`novel-structure-workspace`、`ai-workflow`、`scene-goal`、`chapter-draft`、`material-selection`、`semantic-index` 共 17 个文件 208 项通过。

### 未做与已知限制

- 不自动重排或改写受影响的阶段与配角反应：系统只标出需复核、列出影响，重排和新反应由作者完成；也没有“由模型为受影响配角生成反应候选”的入口（可手动用 P1-05 推演该配角）。
- 构想采用不可撤销（无撤销接口），已采用的卡不能再改；想撤回须手动编辑或删除对应目标/伏笔/成长节点。
- 阶段、配角场外行动、备选结局尚未进入写作、评审或交接上下文与 P1-04 选材（写作上下文里的目标仍只取原有字段，`outcome` 为作者定下的结局）。
- 依赖只认作者显式登记的节点；未登记依赖的阶段或配角不会被标出。人物状态可作为依赖节点，但界面的依赖勾选只列阶段、目标、伏笔和事件。
- 长期搁置只看带章节的记录（证据、事件所在章），不扫描正文里的名字或别名；按章节位置计距离，空章也计入。
- 界面只提供添加阶段与改状态，未提供逐项改写阶段文字、挂接规划场景、编辑备选结局的表单（接口支持）；配角行动的联盟种类在界面固定为“盟友”，误判不能指向命题（接口支持）。
- 构想的人物成长只能落到已有人物；不会为模型提出的新人物建档。
- 未新增或运行 Playwright E2E，未跑 Windows 门禁；未在真实模型上评价构想质量。

<a id="p1-07"></a>

## P1-07 收场、纠错与后文复核

2026-12-20 · 分支 `codex/p1-07-closure-review`，基线 `55b9a60`（P1-06，PR #72），迁移 `0035_add_closure_review`（`down_revision` `0034_add_book_plan`；与 P1-08 的 `0031` 集成时随整条链改接）。草稿 PR #73（base `codex/p1-character-memory`，依赖 #72）。未合并，未跑 Windows 门禁与 E2E。

### 取舍：提取结果写回原有记录，不建第二套故事数据

收场提取的变化只是候选；采用时逐张经原有接口的校验写入原有记录：事件写入时间线事件（本章、可带规划场景），资源与关系写入人物状态区间（`possession`/`resource`/`relation`，原文作为证据，开始时点取同批采用的事件，否则为“未知”），认知写入 P1-01 的命题与立场（相同文字的命题复用，读者立场的起点为本章），伏笔写入原伏笔的证据锚点或 P1-06 的去向（部分兑现/回收），新伏笔以“已埋设”新建。新增的只有三类：收场候选记录（候选，不是故事数据）、分层摘要的修订（带覆盖范围与来源）、作者的复核决定。正文从不由本任务写入。

### 数据

| 对象 | 保存 | 说明 |
| --- | --- | --- |
| 收场候选（新表 `story_closures`） | 章节范围：冻结的章节修订、选定字符区间与正文（≤3 万字）、本章规划场景及版本、人物表、未完伏笔、有效命题；卷/全书范围：冻结的下一层摘要（摘要 id + 修订 id）与未覆盖项；模型快照、回复卡片、作者修改、逐卡采用回执 | 以版本号做乐观并发，不加禁改触发器；每书最多 500 条。 |
| 分层摘要（新表 `story_summary_revisions`） | 层级（场景/章/卷/全书）、目标、正文、覆盖范围（章节修订及字符区间、场景版本、下一层摘要的修订）、未覆盖项、是否只覆盖部分正文、来源（收场候选 id、卡片、模型名、是否作者修改）、撤回理由 | 追加式，触发器禁止改写和删除；同一目标再次采用为新修订；可查修订历史。 |
| 复核决定（新表 `story_impact_reviews`） | 改动键、改动指纹（`键@当前版本`）、受影响项及其版本、决定（保留/补铺垫/局部改写）、说明、补铺垫建立的计划伏笔 | 追加式，触发器禁止改写和删除；决定只对作出时的改动版本有效。 |

用量操作新增 `story_closure`（迁移扩充 `model_usage_attempts` 的操作约束）。降级时若已有收场用量或三表任一有记录则拒绝降级。

### 收场提取（选定正式正文 → 有定位的变化与摘要）

1. 准备（`POST …/story-closures`，`scope=chapter`）：整章或作者给定的字符区间（结束不含），冻结请求，**不调用模型**。正文为空或超过 3 万字拒绝（提示选更小的范围）。
2. 预估（B-2）后发送（`If-Match` + CSRF）：在 `usage_attribution("story_closure")` 下经现有计量网关单次发送；严格预算超出时本地拒绝且保持“待发送”；云端模型须同意；**准备后正文已改动则拒绝发送**（409 `STORY_CLOSURE_STALE`）。回复须为严格 JSON（变化 ≤30 条，每条带逐字原文；场景摘要 ≤12；章摘要 ≤2000 字；待作者判断 ≤8 条），否则标为失败、保留原始回复，**不自动重试**。
3. 卡片核对（不调用模型）：原文定位（相对整章的字符位置、第几段、出现次数与摘录；只能在选定区间内找到）；人物、场景、伏笔、命题与 `event_ref` 是否有效；已完结的伏笔不能再记录变化；**重复**（本章已有同名事件、相同的未结束状态、相同持有者与立场、伏笔已记录同一原文、同名伏笔、同一回复里的重复卡）；**冲突**（同一人物同一项目仍有未结束的不同值、同一命题的不同立场、与其仍相信的矛盾命题）。
4. 采用（`POST …/adopt`，`If-Match`）：逐项或勾选；有硬问题的卡拒绝（422 `STORY_CLOSURE_CARD_INVALID`，一张都不写），冲突须在 `acknowledge_conflicts` 中确认才并存写入；可修改卡片后采用（保留原卡对照），已采用的卡不能再改。每张卡按确定 id 写入并立刻保存回执，重复采用不重复写入。准备后正文改动则整批拒绝（409 `STORY_CLOSURE_STALE`）。

### 分层摘要

- 场景摘要与章摘要来自章节收场提取；覆盖范围记下章节修订与字符区间（不是整章时标“只覆盖部分正文”），场景摘要另记场景版本。
- 卷摘要（`scope=volume`）汇总本卷各章当前有效、未过期、覆盖整章的章摘要；全书摘要（`scope=book`）汇总各卷摘要。没有摘要、已过期或只覆盖部分正文的下一层列为“未覆盖”及原因，写入请求和摘要本身，提示词要求不补写。没有任何可用下一层摘要时拒绝准备。
- 看板（`GET …/story-summaries`）逐条判断是否过期：覆盖的章节已改版、场景规划已改动、下一层摘要已改写/撤回，或下一层摘要覆盖的正文已改动（向上传递到卷与全书）。过期只标出，不自动重写。
- 作者可改写摘要正文（`PUT`，`If-Match`，覆盖范围不变，来源标“作者修改”）或填写理由撤回。

### 改动影响与复核（`GET …/story-impact?key=`，零模型请求）

改动键为 `chapter:`（正文）、`fact:`、`event:`、`stance:`、`proposition:`、`state:`、`thread:`、`entity:`。结果分两栏：

- **明确过期**：逐段任务（仍有待采用候选或未完成的）、整章候选稿、评审、外部交接所冻结的来源引用或 P1-04 选材清单引用了该项的旧版本（或已删除、已失效的事实）；改正文时，证据引用该章旧修订且**原文已不在当前正文**的认知、人物状态、伏笔、事实，以及引用了这些记录的上述请求；覆盖该章旧修订的摘要（及其上层）；依据旧正文、仍有未采用卡片的收场候选；固定/排除了已删除项的选材设置。
- **可能受影响**：证据原文仍在但章节已改版的记录（需重新核对证据）；未直接引用、但引用了同一命题或同一事件相关记录的请求（如新增一位提前传话的证人）；时间窗口内正文逐字提到相关人物（名字及其词条别名）、名物或命题词的章节，附最多 3 处段落定位与摘录；提到这些词的摘要；以该事件为起止的状态与认知、同一命题的其他认知、窗口内涉及相同人物的事件；固定/排除了该项的选材设置。
- 时间窗口：正文与事实取叙述顺序之后；事件、状态与人物认知取故事时间自起点之后（只讲述更早时刻的倒叙章节不算）；认知时点被调整时取调整前后较早者，读者认知按叙述顺序。未落在窗口内或没有提及的章节不列出，也不会被锁定；结果给出未受影响的章节数。
- 复核（`POST …/story-impact/reviews`）：作者对某一项记录“保留”、“补铺垫”（建立一条“计划”状态的伏笔，可指定计划补在哪一章）或“局部改写”（须写明改哪里，只记录决定）。服务端重新计算影响，改动指纹或该项版本已变则拒绝（409 `STORY_IMPACT_CHANGED`）。任何决定都不改写正文；局部改写需到该章用 P0-04 的选区精修生成候选，再由作者确认。

### 接口

新增 11 个故事规划接口（总数 206 → 217，故事规划 76 → 87），写入需 CSRF，带版本的响应附强 `ETag`：

- `GET/POST …/story-closures`（列表可按 `chapter_id` 过滤；准备）、`GET …/story-closures/{id}`、`GET …/estimate`、`POST …/send`、`POST …/adopt`（后两者 `If-Match`）
- `GET …/story-summaries`、`PUT …/story-summaries/{id}`（`If-Match`，缺失 428，不符 412 `STORY_SUMMARY_VERSION_CONFLICT`）、`GET …/story-summaries/{id}/revisions`
- `GET …/story-impact?key=`、`POST …/story-impact/reviews`

其他错误码：`STORY_CLOSURE_CONFLICT/VERSION_CONFLICT/INVALID/NOT_FOUND/CONSENT_REQUIRED/OUTPUT_INVALID`、`STORY_SUMMARY_INVALID/NOT_FOUND`、`STORY_IMPACT_INVALID`。表 55 → 58，触发器 52 → 56。P1-01 的命题与立场保存新增可选的确定 id（仅供采用时防重复写入）。

### 界面

`frontend/src/features/story-control/components/ClosureReviewPanel.tsx`，挂在结构页“长篇规划与伏笔”底部，默认折叠、展开前不读取：收场提取（选章、可选字符区间、额外要求、模型、查看将发送的完整内容、预估后单次发送、失败查看原始回复、卡片逐张显示原文定位与问题、冲突须勾选“已看到冲突，仍要并存”、摘要卡可修改后采用）；分层摘要（准备卷/全书汇总、未覆盖项、已采用摘要的覆盖范围与来源、过期原因、填理由撤回）；改动影响与复核（选择正文或事件，或输入其他改动键；两栏列出过期与可能受影响、段落定位、提到的词、已有决定；逐项记录保留/补铺垫/局部改写）。客户端 `frontend/src/features/story-control/api/closureReview.ts` 严格解析并拒绝其他书的记录与未知枚举。用量面板补上 `story_closure` 标签。

### 验收覆盖（自动化）

后端 `tests/backend/test_closure_review.py`（7 项）：

- `test_closure_extracts_located_changes_and_writes_only_what_the_author_adopts`：准备不发请求、单次计量发送、候选不改故事数据；原文定位（段落、字符位置、摘录）；引文找不到、本章已有同名事件（重复）、同一回复内重复、与未结束关系冲突；硬问题或未确认冲突时一张都不写；采用后事件、持有物（开始于同批事件、原文证据）、关系（冲突确认后并存，旧记录不变）、人物与读者认知、伏笔埋设、场景与章摘要（作者修改、覆盖修订）分别写入；重复采用不重复写；正文改动后剩余卡拒绝、摘要标过期。
- `test_selected_range_send_failures_budget_and_validation`：字符区间只发送所选部分、区间外引文找不到、部分覆盖的章摘要；请求校验；`If-Match` 428/412；无效回复失败留证不重试；准备后正文改动拒绝发送且零请求；严格预算本地拒绝；输出解析与卡片校验。
- `test_layered_summaries_record_coverage_gaps_and_go_stale_upward`：卷摘要只汇总有章摘要的章节并列出未覆盖；全书汇总卷摘要；改动章节后章、卷、全书摘要都标过期（原因逐层）；作者改写（`If-Match`、来源标修改、覆盖不变）、撤回、修订历史；禁改触发器。
- `test_f_red_cord_to_blue_cord_lists_stale_results_and_spares_unrelated_chapters`（验收 F）：早章红绳改蓝绳后，后章的整章候选稿、逐段任务、评审、外部交接、早章摘要与该事实都列为明确过期，固定了该事实的选材设置列为可能受影响；无关的雨夜章节不列出；列出不改写任何正文。
- `test_moving_the_message_scene_out_marks_dependents_and_review_never_rewrites`（故事实验 1·移走传话）：删去管家传话后，依据该原文的认知明确过期，引用该认知的逐段任务明确过期，提到弟弟与管家的后章列为可能受影响并给出段落摘录，未提及的章节不列；保留、补铺垫（建立计划伏笔并指定章节）、局部改写（须说明）都只记录决定，正文不变；指纹或项版本不符拒绝；再改正文后旧决定不再套用。
- `test_new_witness_and_moved_reveal_list_possible_effects_without_false_alarms`（故事实验 1·新证人与改揭密时点）：新增证人后，未曾引用旧传话但引用同一命题的逐段任务列为可能受影响，窗口内提到证人的章节列出，之前的章节不列；读者获知时点后移时说明“已调整”，之前合理误信的章节不误报。
- `test_migration_adds_closure_tables_triggers_and_ledger_operation_and_downgrades`。

前端 `tests/frontend/closure-review.test.tsx`（6 项）：接口路径、CSRF、`If-Match` 与请求体；拒绝他书记录与未知枚举、可采用判断与错误映射；折叠前不读取；按所选区间准备→单次发送→冲突须确认→只采用所选并带摘要修改；摘要覆盖、过期原因与有理由撤回、卷摘要准备；影响两栏与段落定位，局部改写须说明，保留与补铺垫的记录参数。

只在 Linux 跑了定向测试（假传输，未调用任何真实模型）：后端 `test_closure_review`（7）、`test_ai_workflow_upgrade`（28）、`test_novel_structure_migration`、`test_migrations`、`test_author_backup_service`（72）、`test_author_backup_http`（25）、`test_export_http`、`test_export_application`、`test_ai_writing_http`（38）、`test_novel_structure_http_contracts`（56）、OpenAPI 与表清单（character/project_list、`test_*_persistence_models`）、`test_story_control`、`test_book_plan`、`test_material_selection`、`test_story_simulation`、`test_story_knowledge`、`test_character_situation`、`test_timeline_extraction`、`test_usage_ledger`、`test_chapter_drafts`、`test_external_handoff`、`test_story_memory`，全部通过；ruff（format + check）通过；`mypy --platform win32 backend/src/aiwebnovel` 无问题（332 个文件）。`tests/architecture` 失败 78 项，失败集合与基线 `55b9a60` 临时检出逐条一致（Linux 缺 `powershell.exe` 等），无新增。前端 tsc、prettier 全量、eslint（改动文件）通过；vitest 定向 `closure-review`、`book-plan`、`story-control`、`novel-structure-workspace`、`model-usage-layout`、`usage-csv`、`story-simulation`、`story-knowledge`、`candidate-comparison-usage`、`character-situation`、`material-selection` 共 11 个文件 119 项通过。

### 未做与已知限制

- 分层摘要尚未进入写作、评审或交接上下文与 P1-04 选材（只用于覆盖核对与影响定位）；没有直接新建作者手写摘要的入口（只能改写已采用的摘要）。
- 影响扫描未覆盖 P1-05 推演记录、P1-06 阶段与配角行动（它们有各自的需复核标记）、方法试写与写作任务；已全部采用或已完成的逐段任务视为历史，不列出。
- “可能受影响”只按逐字词匹配（人物名、词条名与别名、出现在命题或引文中的词条，至少 2 个字），不做语义判断；改正文时，相关人物只取自原文已被删改的记录，若没有这样的记录，只列直接引用。
- 每次影响查询都读取窗口内各章全文；未在 P1-08 的百万字样本上测过耗时。
- 局部改写只记录决定，不自动生成改写候选；补铺垫只建立计划伏笔。收场采用不可撤销（需手动编辑或撤销对应记录）。
- 重复与冲突是规则判断；引文出现多次时取第一处定位；场景摘要只在本章有规划场景时提供。
- 界面的影响入口只列章节与事件，其他改动键须手动输入；没有从编辑正文处直接跳转查看影响。
- 未新增或运行 Playwright E2E，未跑 Windows 门禁；未在真实模型上评价提取与摘要质量。

<a id="p1-08"></a>

## P1-08 大书存储和增量更新

2026-12-16 · 分支 `codex/p1-08-large-book`（基于 `codex/p1-01-story-time`），迁移 `0031_add_story_record_index`（`down_revision` `0028_add_story_knowledge`，依赖 P1-01 的 #64；编号与接线在集成时改接）。未合并，未跑 Windows 门禁与 E2E。

### 做了什么

- **派生索引，不是第二套权威数据。** 新增 3 张表：`story_record_index`（五类记录每条最新修订一行摘要：章、卷、状态、归档、标题、人物、起止事件、场景、分支）、`story_record_sources`（每条记录引用的章节/修订、卷、人物、事件、事实、目标）、`story_index_states`（每本书一行：状态、版本、两个修订水位、已处理行数、不一致数、时间、最后错误）。事实仍只在 `story_memory_revisions`，目标/伏笔/事件/状态仍只在 `story_control_revisions`；索引随时可删、可从这两张追加式修订表重建，条目内容始终从索引指向的权威修订读取。无新触发器。表 50 → 53。
- **分页时点查询与来源查询。** 两条路径共用同一套过滤：索引为 `ready` 且两个水位都追上最新修订时走索引，否则（缺失、构建中、暂停、已建未校验、失败、过期）从权威修订按类型重算。返回里 `index.source` 标明 `index` 或 `raw`，两条路径答案一致（自动化测试与百万字检查均逐项比对）。故事时间沿用 P1-01 偏序，先后未知的条目单独计入 `unknown_total`，不猜。
- **索引维护。** `start`/`step`（每批 1–2,000 行，默认 500）/`pause`/`reset`/`verify` 五个动作，均在 SQLite 写锁内执行，并以 `expected_version` 防并发操作。`verify` 先补齐水位，再把索引与重算结果逐条比较，一致才置 `ready`，否则 `failed` 并记不一致数。`ready` 后，事实与故事规划写入在同一事务里增量更新索引；增量失败只回滚到保存点、把索引标 `stale`，不阻断作者写入，读取自动退回重算。
- **保存章节不碰索引。** 正文保存不写索引、不发模型请求；引用过期在读取时比较章节当前修订得出（`stale`/`current` 字段）。
- **移除阻塞长篇的整书总量检查，保留单次请求与资源限制**（见下表）。
- **性能跟进（2026-12-16）。** 章节顺序改走只读结构列的轻量查询（不读不校验正文，归属/头/修订/序号一致性照查）；走索引的查询在 SQL 层按游标 + 限制过滤、计数和分页，只读一页摘要；事件等保存只读本类记录。走索引的典型查询由 0.3–2 秒降到 20–120 毫秒，新建/修订事件由约 2.1 秒降到约 0.35 秒，答案与修前逐项相同（见“容量结果”）。不改接口与行为契约，未新增表、索引或迁移。

### 上限盘点

| 上限 | 原值 | 处理 | 说明 |
| --- | --- | --- | --- |
| 全书事实总量（新增事实时数本书全部事实） | 2,000 | 移除 | 百万字必然超过；单条事实的文本 ≤1,000 字、引文 ≤2,000 字限制不变 |
| 目标总量 `MAX_GOALS` | 500 | 移除 | 单个目标的父目标 ≤20、链接 ≤100 不变 |
| 伏笔总量 `MAX_THREADS` | 1,000 | 移除 | 单条伏笔的人物 ≤20、证据锚点 ≤30 不变 |
| 事件总量 `MAX_EVENTS` | 2,000 | 移除 | 单个事件的人物、前后、同时关系各 ≤20 不变 |
| 状态总量 `MAX_STATES` | 2,000 | 移除 | 单条状态的值长度、关联事实 ≤12 不变 |
| 命题总量 `MAX_PROPOSITIONS`（P1-01） | 2,000 | 移除 | 单条证据 ≤10 不变 |
| 立场总量 `MAX_STANCES`（P1-01） | 4,000 | 移除 | 同上 |
| 规划拆分 / 伏笔提取 / 时间线提取建议记录 `MAX_PROPOSALS_PER_PROJECT` | 200（含已完成、失败） | 放宽 | 只计未完成（ready、running）；已完成和失败的记录不再占名额 |
| 分页大小 | — | 新增 | 默认 50，最大 200 |
| 索引构建每批 | — | 新增 | 默认 500，最大 2,000 |
| 召回固定 ≤24、排除 ≤200、召回 24 条 / 10,000 字 | — | 保留 | 单次请求上下文上限 |
| 建议卡片数、冻结章节/事件/状态/人物数、输入与输出字数、撤销次数 | — | 保留 | 单次模型请求的输入与资源上限 |
| 标题、文本、引文、备注长度 | — | 保留 | 单条记录大小 |

### 接口

新增 4 个（总数 177 → 181，故事规划 47 → 51），均不调用模型：

- `GET /api/v1/projects/{id}/story-records`：`kind`（fact/event/state/thread/goal）必填；`status`、`archived`（include/exclude/only）、`character_id`、章节区间 `chapter_from`/`chapter_to`、叙述时点 `at_chapter_id` 或故事时点 `at_event_id`；`limit`、不透明游标 `cursor`。返回 `total`、`unknown_total`、`next_cursor`、`index`。
- `GET /api/v1/projects/{id}/story-records/sources`：按章节、卷、人物、事件、事实、目标查谁引用了它，章节引用标出是否为当前修订。
- `GET /api/v1/projects/{id}/story-index`：索引状态与计数。
- `POST /api/v1/projects/{id}/story-index/{start|step|pause|reset|verify}`：body 带 `expected_version`（`step` 可带 `batch_size`），版本不符或状态不允许返回 409；写入沿用全局 CSRF。

### 旧库升级

旧库需像其他 AI 协作表一样，经“备份并启用 AI 协作”升级到 0031；正文写作不受影响。升级后没有索引行，状态为 `missing`，所有查询自动退回从修订重算，答案正确、只是慢一些；作者（或后续界面）启动构建并校验通过后才改走索引。历史记录缺少 P1-01 新字段的，在索引里同样为空，查询按“未知”处理，不补造。

### 备份与恢复

索引表随数据库一起进入作者备份。恢复到新副本后，若索引状态为 `ready` 且水位覆盖全部修订则继续使用，否则退回重算；恢复副本的查询结果与原库逐项一致（百万字检查覆盖）。

### 失败恢复

- 增量维护出错：索引标 `stale`，读取退回重算；`reset` 清空后分批重建，再 `verify`。
- 索引被改坏：`verify` 逐条比对发现不一致，置 `failed` 并记数，读取退回重算；`reset` → `step` → `verify` 修复。注意：未校验前读取仍会使用已损坏的 `ready` 索引，损坏只能由校验发现。
- 构建中断（关机、暂停）：水位已持久化，重启后 `step` 从断点继续。
- 放弃本功能：`alembic downgrade 0028_add_story_knowledge` 只删除三张派生表，所有修订保留（自动化测试覆盖）。

### 合成库写入方式

`scripts/large_book_generate.py` 在独立数据目录里经真实 HTTP 建 10 卷 × 40 章正文；事实、事件、状态、伏笔、目标五类记录先经产品自身领域模型（Pydantic）校验，再直接追加到两张修订表，因为逐条走 HTTP 会在每次写入时重新校验整本书，生成会过慢。报告中注明了这一点；预期答案 `truth.json` 由脚本按自己生成的数据计算，不来自产品查询。生成和检查全程零模型请求（回环假模型计数）。

### 容量结果（参考）

百万字合成库，2026-12-16 在 **Linux 沙盒**（aarch64，2 核，Python 3.12）运行，**不是目标 Windows 设备，数值仅供参考**，不能代替 P4-02 的设备测量。生成：10 卷 × 400 章，正文非空白字符 1,031,630；事实 6,400（已确认 5,200 / 待确认 800 / 已拒绝 400）、事件 3,000、状态 4,000、伏笔 1,050、目标 518（均超过原总量上限）；含修订历史、备选分支和同名人物的第二本书。生成约 35 秒，库 20 MB；检查后 35 MB。检查脚本 `scripts/large_book_check.py` 经真实 FastAPI（进程内）与回环假模型运行。

下表“修前 / 修后”是同一台沙盒、同一份未改动的合成库各复制一份后，分别用 `251fc27`（修前）与本次性能跟进（修后）**顺序**各跑一遍完整检查得到的（数据目录放在本地盘 `/tmp`：工作区是 FUSE 网络盘，SQLite WAL 在其上会偶发 `disk I/O error`，修前第一次在网络盘上跑到“改坏索引”一步即因此中断，换本地盘后两次均完整通过）。两次全部 14 项检查 PASS；7 条典型路径在“重算”和“走索引”两阶段的返回（含 `total`、`unknown_total`、游标、条目内容）修前修后逐项相同，也都与 `truth.json` 一致。

| 检查 | 修前 | 修后 |
| --- | --- | --- |
| 无索引时各类总数、按卷区间、叙述时点、故事时点（含未知数）与 `truth.json` 一致；第二本书不串号 | PASS | PASS |
| 分批构建（9 批，摘要 14,968 行、来源 36,742 行）并校验通过 | PASS（11.3 秒） | PASS（12.3 秒） |
| 走索引时与 `truth.json` 一致；7 条典型路径各 30 次，索引答案与重算逐项相同 | PASS | PASS |
| 越过原上限再新增、修订事实与事件各 10 次后总数正确，索引仍 `ready` 并跟随写入 | PASS | PASS |
| 保存章节 30 次：零模型请求、索引状态不变、只改动目标章；该章引用显示为过期 | PASS | PASS |
| 写入后再校验通过；重启后索引仍 `ready`、读取结果不变 | PASS | PASS |
| 离线改坏 1 行摘要、删 1 行来源：校验发现 2 处不一致并置 `failed`，读取退回重算；清空重建后 `ready` | PASS（重建 12.4 秒） | PASS（重建 13.1 秒） |
| 备份（4.3 MB）校验有效，恢复到新副本后查询结果与原库相同 | PASS | PASS |
| 全程零模型请求 | PASS | PASS |

典型路径耗时（毫秒，p50 / p95；每条 30 次）：

| 路径 | 重算·修前 | 重算·修后 | 走索引·修前 | 走索引·修后 |
| --- | --- | --- | --- | --- |
| 事实首页（50 条） | 402 / 486 | 161 / 249 | 613 / 621 | 24 / 31 |
| 事实深分页（第 3,200 条后） | 407 / 491 | 164 / 249 | 615 / 628 | 24 / 29 |
| 某卷章节区间内的事件 | 448 / 466 | 137 / 229 | 561 / 633 | 22 / 25 |
| 某章时点的状态 | 592 / 597 | 335 / 367 | 887 / 977 | 29 / 34 |
| 某故事事件时点的状态 | 1,728 / 1,823 | 361 / 428 | 2,052 / 2,209 | 120 / 231 |
| 某章时点仍未回收的伏笔 | 313 / 403 | 63 / 142 | 343 / 416 | 27 / 30 |
| 引用某章的记录 | 881 / 903 | 615 / 669 | 1,001 / 1,109 | 19 / 20 |

写入（p50 / p95，修前 → 修后）：新增事件 2,130 / 2,323 → 346 / 385；修订事件 2,142 / 2,239 → 350 / 403；保存章节 8 / 12 → 8 / 12；新增事实 15 / 22 → 15 / 25；修订事实 372 / 511 → 410 / 485（未改动，属波动）。冷启动 7.8 → 3.3 秒，重启 0.9 → 0.9 秒；整次检查 574 → 169 秒，峰值内存约 352 → 222 MiB。旧整书接口（各 5 次 p50，修前 → 修后）：时间线 2,494 → 2,286、弧线规划 832 → 534、事实检索 703 → 668、章节记忆工作台 2,375 → 2,296。

`GET /timeline` 单独对比（同一份库副本各 5 次）：上一轮修复前 p50 约 9.0 秒，上一轮修复后约 2.5 秒；本次修前 2,556 / 2,584，修后 2,166 / 2,315（p50 / p95），JSON 输出逐字节相同。

**结论**：走索引的分页查询从比重算慢 10–50% 变为快一到两个数量级（典型 20–30 毫秒，故事时点约 120 毫秒）；重算路径也因章节顺序不再读取正文而快约 1.5–5 倍；新建/修订事件从约 2.1 秒降到约 0.35 秒。剖析与改动：

- **章节顺序只读结构列。** 原先每次查询经结构服务逐卷读取全书章节（连同正文逐字符校验）来构造章节顺序，约占六成时间。现新增结构服务只读查询 `list_chapter_places`：一条 SQL 读出全书每章的 id、卷、序号与当前修订 id（标识按存储字符串读取，不逐行解码），不读正文、标题、摘要；仍逐章校验项目/卷归属、章节头存在、修订存在且属于该章、当前序号与修订序号一致，不一致即报数据损坏。分页查询、来源反查与目标/伏笔/事件/状态保存时的校验使用它。这些判断只用到顺序、卷归属和当前修订 id，从不读正文；凡要读正文的地方（证据引文校验、兑现章是否有正文、章节正文读取）仍走 `get_chapter_content`，正文照旧完整校验，所以这里不校验正文不降低安全性。需要章节标题的视图（时间线、弧线规划、伏笔/目标视图）改用 `list_project_chapters`：同样一条 SQL、不读正文，但完整构造并校验章节快照。
- **索引查询在 SQL 层过滤、计数与分页。** 走索引时按游标（`seq`）+ `limit` 在 SQL 中取一页（多取 1 条判断是否有下一页），总数与未知数用同一组条件聚合；章节顺序以 `json_each` 传入并物化，状态的叙述时点经起止事件所在章判定，伏笔经 setup/payoff 引用判定，故事时点由 Python 先算出每个活动事件相对截止事件的先后（`StoryOrder.relations_to`，两次图遍历代替逐事件比较）再交给 SQL。只读取本页摘要，不再加载整类摘要行与全部来源。来源反查只取被引用记录的摘要。重算路径保持原过滤逻辑（仅把逐事件比较换成同一份先后表），两条路径的判定由自动化测试逐项对拍。不需要新增索引，迁移 0031 未改。
- **事件保存。** 原先一次保存在写锁外读两次、锁内再读一次全部故事规划记录（八千余条，逐条解析与校验）。现在写锁外只读一次，且目标/伏笔/事件/状态的保存只读取并校验本类记录（状态保存的起止事件校验只读事件）；读取时不再加载并解码每行的项目 id。校验规则、写锁与版本检查不变。

剩余开销：故事时点查询约八成时间在读取全部事件的排序列与事件间引用并建立偏序；旧整书接口（时间线、事实检索、章节记忆工作台）与修订事实仍各约 0.4–2.3 秒，本次未处理。

### 测试

`tests/backend/test_story_record_index.py`（8 项；性能跟进新增一项：建索引前后对约 130 组过滤/区间/时点/人物/游标组合逐页对拍，并对拍 14 个来源目标，含未知计数与多页）在真实迁移库和 HTTP 上覆盖：无索引分页与过滤、时点（含故事时间未知计数）、来源与过期引用、分批构建/暂停/恢复/校验且与重算一致、`ready` 后随写入更新、改坏后检测与修复、保存章节不动索引且不发请求、越过原总量仍可写入/查询/修订、重启保留索引、降级保留修订。`tests/backend/test_story_control_layout.py`（53 项）锁定 `Layout` 查表与 `topological_groups` 行为与修前一致（含随机图和重复键对照），并以 25 组随机图（含环、同场景、同时）对拍 `relations_to` 与逐对 `compare`。`tests/backend/test_novel_structure_repository.py` 新增一项：整书章节列表与章节位置和逐卷读取逐项一致（含跨卷、移动章节、其他项目），序号与修订不一致时三条读取都报数据损坏。另跑 `test_story_control`、`test_story_memory`、`test_story_knowledge`、`test_timeline_extraction`、`test_foreshadow_extraction` 与 `tests/architecture`，ruff、mypy（backend）。需要 `powershell.exe`/DPAPI 的架构测试与 mypy `WinDLL` 报错在 Linux 上属已知基线，未处理。只在 Linux 跑定向测试。

### 未做与已知限制

- 前端没有索引管理界面，构建、校验、重建只能通过接口；结构页仍使用旧的整书接口。
- 旧整书接口（时间线、弧线规划、事实检索、章节记忆工作台）仍整书读取，百万字库上每次约 0.5–2.3 秒；修订事实约 0.4 秒。新分页查询走索引约 20–30 毫秒、故事时点约 120 毫秒，未建索引时重算约 0.06–0.6 秒（见上）。新建/修订事件仍对全书事件做环检测与偏序校验（约 0.35 秒）。
- 分页查询尚未接入生成、召回、评审或交接链路（上下文仍走原有召回）。
- 语义索引与 P1-01 知情（命题/立场）复核未纳入本派生索引；命题与立场只移除了总量上限。
- 未做 P4-02 要求的真实 Windows 设备测量、换卷与密集变更等系统评测。

<a id="integ-c"></a>

## 集成 C（P1-01..08，仅用于门禁）

2026-12-20 · 分支 `codex/p1-integ-c`，从 `2b6663b`（P1-07 / PR #73，已含 P1-01..07，即 #64–#73 中除 #69 外的各分支）新建，以普通合并提交（不变基）并入 `origin/codex/p1-08-large-book`（PR #69，head `f2ca8d6`）。草稿 PR 仅用于 Windows 门禁，不直接合并。

### 迁移链与改接

- 迁移链：`0027_flexible_rewrites` → `0028_add_story_knowledge`（P1-01）→ `0029_add_scene_goal_progress_basis`（P1-03）→ `0030_add_character_traits`（P1-02）→ `0032_add_story_entities`（P1-04）→ `0033_add_story_simulations`（P1-05）→ `0034_add_book_plan`（P1-06）→ `0035_add_closure_review`（P1-07）→ `0036_add_story_record_index`（P1-08）。
- P1-08 的 `0031_add_story_record_index` 改名为 `0036_add_story_record_index`，`down_revision` 由 `0028_add_story_knowledge` 改为 `0035_add_closure_review`；迁移内容未改（三张派生表，无触发器）。同步改了 `author_schema`（`CURRENT_REVISION`、新增 `CLOSURE_REVIEW_REVISION`，各历史版本的表集合都排除索引三表）、备份/升级/启动脚本测试中的当前版本号。`0031` 编号在链上空缺，不影响 Alembic。
- P1-08 记录中的“放弃本功能”在集成链上应为 `alembic downgrade 0035_add_closure_review`（只删三张派生表，P1-02..07 的表和全部修订保留），对应测试已改为降到 0035 并断言 P1-07 等表仍在。
- 单独分支上的 P1-08 旧库（版本号 `0031_add_story_record_index`）不在集成链上，无法直接升级；只在沙盒里为百万字检查把副本的空索引表删去、版本号置回 0028 后升级（见下）。正式库从未处于 0031。

### 合并冲突的处理

- 整书总量：P1-08 移除了事实、目标、伏笔、事件、状态、命题、立场的全书总量上限，P1-01..07 新增的 `create_id` 等参数保留，`_save` 不再带总量参数（P1-06 伏笔去向的保存同样去掉 `MAX_THREADS`）。
- 章节顺序：P1-08 把 `Layout` 改为泛型（`BookLayout` 带标题等完整快照，`PlaceLayout` 只含顺序与修订）。P1-02/04/06 中的视图与选材代码改标注为 `BookLayout`（它们读 `_layout`）；保存校验仍用 P1-08 的 `_places`。P1-02 扩展后的人物状态校验（对方人物、分支、可缺省开始事件）保留，事件读取改为只读本类（`("event",)`）。
- 服务装配、路由、错误码、清单测试：两边并存。

### 计数（实数）

- 生产 API 217 + 4 = **221**；故事规划操作 87 + 4 = **91**。
- 业务表 58 + 3 = **61**；启动后 SQLite 触发器 **56**（P1-08 无新触发器）。

### 派生索引与 P1-02..07 写入路径

- 索引维护钩子（`after_write`）挂在故事规划仓库（`story_control_revisions` 的保存与撤回）和事实仓库（`story_memory_revisions`）上。P1-02..07 写入目标、伏笔、事件、状态的路径——人物状态保存（P1-02）、P1-06 全书构想采用（`create_goal_with_id`/`create_thread_with_id`/`save_goal`）、伏笔去向、P1-07 收场采用（事件、状态、伏笔与去向）、补铺垫建立的计划伏笔——全部经 `StoryControlService._save`/仓库 `save`/`retract`，因此 `ready` 索引在同一事务里跟随；P1-07 收场不写事实；P1-05 推演采用只写场景规划（不是索引的记录类型）。逐个搜索确认没有绕过仓库直接写这两张修订表的代码。
- P1-02..07 新增的独立表（内在档案、名物、推演、配角行动、全书构想、收场候选、分层摘要、复核记录、命题与立场）不是索引的记录类型，不需要维护；索引也不覆盖它们（P1-08 原本未纳入命题与立场）。
- 补维护：P1-08 的索引摘要从记录中提取引用时不认识 P1-02/P1-06 的新字段。集成 C 在 `record_extract.entry_of` 补上：状态的对方人物（`state_target`）和原文证据章节及修订（`state_evidence`）、目标阶段所需场景的章节（`stage_scene`）和阶段依赖中的目标/事件（`stage_depends`；伏笔、状态、阶段键没有对应来源类型，不入索引）。两条路径共用此函数，答案仍一致；因此“某章节区间内的目标”现在也包含只经阶段场景引用该章的目标。伏笔去向的证据本就写成伏笔锚点，已被覆盖。新增测试 `test_p1_02_and_p1_06_references_are_indexed_and_match_raw`（建索引前后对拍）。
- 语义差异（未改，如实记录）：P1-08 分页时点查询没有分支参数，不区分主线与分支——P1-02 起状态也可挂分支，按故事时点查询时会一并计入分支上的状态与事件；开始事件缺省的状态（P1-02 起允许）按时点查询计为“未知”，与 P1-02 的处境查询一致。

### 验证（只在 Linux）

后端定向测试全部通过：`test_story_knowledge`（9）、`test_scene_goal`（8）、`test_character_situation`（8）、`test_material_selection`（11）、`test_story_simulation`（8）、`test_book_plan`（7）、`test_closure_review`（7）、`test_story_record_index`（9）、`test_story_control_layout`（53）、`test_novel_structure_repository`（16）、`test_story_control`（11），以及迁移/升级/备份/导出/OpenAPI/持久化清单：`test_ai_workflow_upgrade`（28）、`test_novel_structure_migration`、`test_migrations`、`test_author_backup_service`（72）、`test_author_backup_http`（25）、`test_export_http`、`test_export_application`、`test_ai_writing_http`（38）、`test_character_http_openapi`、`test_novel_structure_http_contracts`（56）、`test_project_list_api_openapi`、`test_project_api_openapi`、三个 `*_persistence_models`、三个 `*_migration`、两个 `*_unmigrated`、`test_story_bible_http_openapi`。ruff（format/check）与 `mypy --platform win32` 通过。`tests/architecture`：78 项失败、258 项通过、1 项跳过，失败清单与在 `2b6663b` 临时检出上重跑的结果逐项相同（均为需要 `powershell.exe`/Windows 进程的已知基线）。 前端无改动，仍跑了 `tsc -b`、prettier、eslint 与 11 个相关 vitest 文件（118 项）均通过。另跑了受 P1-08 改动波及的 `test_story_memory`（29）、`test_foreshadow_extraction`（21）、`test_timeline_extraction`（20）、`test_plan_proposals`（21）、`test_proposal_card_edit_undo`（8）、`test_review_recall_policy`（5）、`test_writing_method_selection`（6），全部通过。

### 百万字检查（集成分支，参考值）

把 `p1-08-largebook-pristine` 复制到沙盒 `/tmp`（原件未改），删去副本中为空的三张索引表、版本号置回 0028，经集成链升级到 0036（升级约 3 秒），再用 `scripts/large_book_check.py` 跑完整检查。10 卷 × 400 章、正文非空白字符 1,031,630，事实 6,400、事件 3,000、状态 4,000、伏笔 1,050、目标 518。14 项检查全部 PASS，全程零模型请求。

| 项目 | 结果 |
| --- | --- |
| 无索引时总数、按卷区间、叙述时点、故事时点（含未知数）与 `truth.json` 一致，第二本书不串号 | PASS |
| 分批构建（9 批，摘要 14,968 行、来源 36,742 行，11.6 秒）并校验通过（0 处不一致） | PASS |
| 走索引时与 `truth.json` 一致；7 条典型路径各 30 次，索引答案与重算逐项相同 | PASS |
| 越过原总量再新增/修订事实与事件各 10 次，总数正确，索引保持 `ready` 并跟随写入 | PASS |
| 保存章节 30 次：零模型请求、索引不变、只改动目标章，该章引用显示为过期 | PASS |
| 写入后再校验通过；重启后索引仍 `ready`、结果不变 | PASS |
| 离线改坏 1 行摘要、删 1 行来源：校验发现 2 处不一致并置 `failed`，读取退回重算；清空重建（11.9 秒）后 `ready` | PASS |
| 备份（4.3 MB，创建 1.8 秒、校验 0.7 秒、恢复 1.4 秒）有效，恢复副本查询结果相同 | PASS |
| 全程零模型请求 | PASS |

关键耗时（毫秒，p50 / p95，在空闲沙盒上的第二次完整运行；第一次与后端测试并发运行，同样 14 项 PASS，但耗时约慢 1.5–2 倍，不采用）：走索引的事实首页 24 / 25、深分页 24 / 25、卷区间事件 23 / 24、某章时点状态 30 / 31、故事时点状态 112 / 213、某章未回收伏笔 27 / 28、引用某章的记录 20 / 20；重算路径 63–642 / 157–703。写入：新增事件 245 / 432、修订事件 342 / 363、保存章节 7 / 8、新增事实 15 / 21、修订事实 383 / 483。旧整书接口：时间线 2,641 / 2,683、弧线规划 484 / 562、事实检索 649 / 756、章节记忆工作台 3,130 / 3,215。冷启动 3.7 秒，重启 1.0 秒，完整检查 176 秒，峰值内存约 247 MB，库 35 MB。与 P1-08 单独分支的“修后”值相比，走索引与重算路径基本持平；旧整书接口中章节记忆工作台（约 3.1 秒）和时间线（约 2.6 秒）比 P1-08 记录的 0.5–2.3 秒更慢，可能来自 P1-02..07 在这些整书接口上新增的读取，本次未定位。

Linux 沙盒（aarch64，2 核）**不是目标 Windows 设备**，数值仅供参考，不能代替 P4-02 的设备测量。

### Windows 门禁结果与修复（PR #74）

- `4a2cedc`：push run 50616137985 的 Windows Default 通过；pull_request run 50616156272 的 Windows Default 通过，Windows Full 在浏览器端到端测试 E2E-INT-019 失败（后端 3583 项、前端 95 个文件 1233 项均通过；E2E 前 22 项通过，019 之后的 020–031 与 STARTUP-001 因中断未执行）。
- 原因：写作页的 P1-03 本步目标场景选择（以及 P1-05 推演入口）只按 `upgradeRequired` 隐藏，而该标记要等首次读取模型和任务列表后才确定；首屏渲染时它还是 false，组件已读取一次 `GET /chapters/{id}/planning`，在升级 AI 工作流之前按设计返回 503，浏览器审计记为未预期的控制台错误。
- 修复：两处改为首次读取完成（`!ai.loading`）且不需升级时才显示；新增前端测试“升级状态确定前不读取章节规划”（修前失败、修后通过）。只在 Linux 跑了相关 vitest、`tsc -b`、eslint、prettier，没有在 Linux 跑 Playwright。
- （`4a2cedc` 时的）Windows 本地检查项：重跑 `scripts/run_e2e.ps1 -Mode All`，确认 E2E-INT-019 不再出现 planning 503，并确认此前未执行的 E2E-INT-020..031 与 E2E-STARTUP-001 通过。
- `66e09f3`：push run 50622062842 的 Windows Default 通过；pull_request run 50622066228 的 Windows Default 通过，Windows Full 中 E2E-INT-001..020 通过（INT-019 已无 planning 503），E2E-INT-021 失败（后端 3583 项、前端 95 个文件 1234 项均通过；022–031 与 STARTUP-001 因中断未执行）。
- 原因：P1-03 把评审过期提示改为“正文、依据事实或本步目标已变化，此评审仅供追溯。请重新准备评审。”，组件测试已跟进，但 `tests/e2e/integrated/story-memory.spec.ts` 仍断言旧文案“正文或依据事实已变化……”。这是断言过期，不是 Windows 专有问题；失败时的 trace 中没有 4xx/5xx 响应与控制台错误。
- 修复：E2E-INT-021 断言改为现行文案。另用脚本比对了 `51fca84` 以来前端删去的中文界面文案与全部 E2E 断言，没有发现其他过期文案。
- 为免再等一轮 Windows 才发现后面的问题，在 Linux 沙盒用仓库的 Playwright 配置按 `run_e2e_service.ps1` 的环境变量手工起后端（每个场景新数据目录、迁移到 head、托管已构建前端）逐个跑了 E2E-INT-019..031 与 E2E-STARTUP-001（STARTUP 用空的前端构建目录）。由此发现 E2E-INT-027 也会失败：P1-06 在“新建事件”表单加了“场景（叙述所在章内，可留空）”输入框，`getByLabel("叙述所在章")` 同时匹配下拉框和该输入框，触发严格模式冲突。改为 `getByRole("combobox", { name: /^叙述所在章/u })`（下拉框的可访问名称含选项文字，`exact` 不适用）。
- 修复后 Linux 结果（`a208620` 之后的工作区）：E2E-INT-020..031 与 E2E-STARTUP-001 全部通过；E2E-INT-019 在 Linux 上因保存云端密钥需要 Windows DPAPI 而返回 503，属已知 Linux 基线（该场景在 `66e09f3` 的 Windows Full 中已通过）。这只是 Linux 手工起服务的近似运行，没有执行 Windows 脚本里的逐场景数据库断言与日志金丝雀检查。两个 spec 已过 tsc（`tsconfig.e2e.json`）、eslint、prettier。
- Windows 本地检查项：重跑 `scripts/run_e2e.ps1 -Mode All`，确认 E2E-INT-021、E2E-INT-027 通过，并确认此前未在 Windows 执行的 E2E-INT-022..031 与 E2E-STARTUP-001 通过（含脚本中的逐场景数据库断言与日志金丝雀检查）。

### 未覆盖与未做

- 没有在 Windows 上跑门禁、E2E 或 Playwright；未跑后端全量（只跑上述定向测试与 `tests/architecture`）。
- 百万字合成库只有 P1-08 的五类记录，不含 P1-02 新字段、P1-06 阶段、P1-07 摘要等，未测这些数据量下的影响查询、全书看板与选材耗时。
- 分页时点查询不区分分支（见上）；索引不含命题/立场、名物、摘要等新表。
- 前端仍没有索引管理界面；P1-08 的分页查询未接入 P1-04 选材、生成、评审或交接。
- 单独分支上的 0031 旧库没有升级路径（只是开发分支数据，正式库不受影响）。
