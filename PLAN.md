# 当前交付

本地作者流程补充以 #97 合并后的 main `2c66839` 为基线。见[原始目标、30 项功能对照与本地检查](docs/product/AUTHOR_WORKFLOW_COMPLETION.md)。第一批补充人物处境编辑、场外计划参与推演、总编原文对照和改稿学习。第二批已接入人物历史对照、行动后果追踪、分岗位方法对照与偏好应用反馈。作者接手规模、可靠性与创作效果验证。下文为此前合并记录。

更新于 2027-01-01。P0–P4 的工程与工具部分已全部合并到 main `06b61b7`（P4 门禁 [#95](https://github.com/King70404/AI-Writer-project/pull/95)，Windows Quality 全绿）。剩余事项——锁定场景审阅、创作效果阈值登记、真实模型对照、真实写作观察、Windows 本机指标——见[交接清单](docs/product/HANDOFF_AFTER_P4.md)。各阶段记录：[P0](docs/product/P0_WRITING_RELIABILITY.md) · [P1](docs/product/P1_CHARACTER_MEMORY.md) · [P2](docs/product/P2_TEAM_REVIEW.md) · [P3](docs/product/P3_WRITING_METHODS.md) · [P4](docs/product/P4_VALIDATION.md)。

[作者流程与阶段目标](docs/product/LONGFORM_CREATION_PLAN.md) · [30 项任务](docs/product/LONGFORM_CREATION_TASKS.md) · [复现与验收](docs/product/LONGFORM_CREATION_ACCEPTANCE.md)

## C/D 系列（2026-11-21 合并）

经作者授权按 #52→#60 顺序合入 main：

| 项目 | PR | merge SHA |
| --- | --- | --- |
| C-3 评审使用召回策略 | [#52](https://github.com/King70404/AI-Writer-project/pull/52) | `0459d69` |
| D3-S 场景进度（0021） | [#53](https://github.com/King70404/AI-Writer-project/pull/53) | `a606531` |
| C-1 AI 建议拆分规划（0022） | [#54](https://github.com/King70404/AI-Writer-project/pull/54) | `c863468` |
| C-2 批量提取伏笔建议（0023） | [#55](https://github.com/King70404/AI-Writer-project/pull/55) | `157f636` |
| D3-C 整章候选稿（0024） | [#56](https://github.com/King70404/AI-Writer-project/pull/56) | `c3c54d5` |
| #57 建议卡修改/撤销、#58 窄栏与分段编辑、#60 C-4 语义索引（0025）、#59 F03 事件/人物状态（0026）及集成修复、E2E-INT-031 | [#61](https://github.com/King70404/AI-Writer-project/pull/61) | `5c8ced4` |

#57–#60 的提交全部随 #61 进入 main，已注明后关闭。合并后的 main 与 Windows 门禁全绿的候选 `7cc6dc9`（另加纯文档提交）零差异：PR run `44904813807` Default/Full、push run `44904808094` Default 通过，后端 3,443、前端 1,175、E2E 35 场景。Windows 本机补验基于 `e171314`：合成旧库备份与显式 0020→0026、启动器脚本与端口释放、F03/D3-S 浏览器流程、分段编辑和撤销中断 409 已验证。用量面板在整章候选发送后需重开才刷新。覆盖与待验项见 [C/D 集成门禁](docs/C_D_INTEGRATION_WINDOWS_GATE_20261121.md)。

## 已合并能力（2026-11-18）

前序 PR #38–#42 已完成 D2、D3、旧接口计量与预算、用量 CSV 和 D2 三项后续修复。

| 第四步项目 | PR | merge SHA |
| --- | --- | --- |
| A1-2 保存规划后准备 | [#43](https://github.com/King70404/AI-Writer-project/pull/43) | `530a8ce` |
| A1-1 检查连接 | [#44](https://github.com/King70404/AI-Writer-project/pull/44) | `eca5975` |
| A2-1 全书架汇总 | [#47](https://github.com/King70404/AI-Writer-project/pull/47) | `8543a06` |
| A2-2 到期伏笔与预算提醒 | [#48](https://github.com/King70404/AI-Writer-project/pull/48) | `9c56462` |
| B-2 分析/评审发送前预估 | [#45](https://github.com/King70404/AI-Writer-project/pull/45) | `f15bdb8` |
| B-3 缓存计价、迁移及费用 CSV | [#46](https://github.com/King70404/AI-Writer-project/pull/46) | `be311ca` |
| E/F08 方法验证 | [#49](https://github.com/King70404/AI-Writer-project/pull/49) | `16adc1e` |

各项独立完整 Windows 门禁与最新 main 同步补验证据见对应 `docs/*WINDOWS_GATE*.md` 和 PR。普通 merge、未绕过保护；此前 GitHub hosted 检查曾因账户付款/额度未启动，后续实际恢复执行并通过，最新云端证据见下节。

## 方法验证的有效证据

E/F08 [PR #49](https://github.com/King70404/AI-Writer-project/pull/49)：规则场景元数据、作者手工标注、冻结来源 A/B 试写、评分后揭示方法、作者验证后模板跨书复制。两臂串行，复用台账与预算，不自动重发或采用。

代码 `8dcf46cfa9b91806acb5225268e37ccdb3301a15` 完整 Windows IncludeE2E 通过：后端 3,334，前端 1,098，E2E 34 场景及清理；覆盖率、日志散列和修复记录见 [F08 验证](docs/F08_WINDOWS_GATE_20261117.md)，操作与边界见 [方法验证](docs/METHOD_VALIDATION.md)。同步 main 后已逐文件核对：除 PLAN 和 docs 外整个仓库与该已验证候选无差异，复用有效完整门禁证据，不冒充新 head 重跑过完整门禁。

## A/B/E 云端 CI 证据

2026-11-18 已成功恢复云端执行。初次 Full run `44314297025` 后端 3,334 项通过，前端一项测试未等待最近章节存储 effect 完成而失败；原证据保留。

测试修复候选 `78761f6dfe07a2e203dfcbb130bd703bfc7b1b3b` 的 [GitHub run 44318315626](https://github.com/King70404/AI-Writer-project/actions/runs/44318315626) Windows Default/Full 均通过：后端 3,334、前端 1,098、E2E 34 场景和清理。artifact status=passed、blocker=null。已通过 PR #50 合并为 `1cc426d`，后续仅同步状态文档。详细结果、覆盖率、日志散列和失败/修复过程见 [CI 重试记录](docs/CI_RETRY_20261118.md)。不将文档更新 SHA 冒称为另一次 Full 通过。

## 下一步

P0–P4 已按任务书全部交付工程部分。接下来不再新开工程阶段，转为作者参与的验证与授权事项，逐项见[交接清单](docs/product/HANDOFF_AFTER_P4.md)。以下为 P0 时期的原记录，保留备查：

规划分支为 `codex/longform-creation-plan`，实施分支 `codex/p0-writing-reliability` 包含全部规划、实现与验收记录。首次 Windows Default 的测试导入错误已修复，见[验证记录](docs/product/P0_WRITING_RELIABILITY.md)。已按 [P0](docs/product/LONGFORM_CREATION_TASKS.md#p0) 处理旧页面误采纳、分批回执、改稿后续写、来源变化、精修、方法选择与盲评。后续依次交付 P1 人物驱动与长篇记忆、P2 创作团队、P3 系统学习和 P4 百万字工程与作品验收。P4 的对照基线在 P0 开始时保留。审查暴露的缺口见 [A–L](docs/product/LONGFORM_CREATION_ACCEPTANCE.md#cases)，原有工程测试不能证明文学效果。

既有待验项仍包括获准的旧库副本、启动器双击、Edge/Chrome 系统缩放与微软雅黑、真实模型费用和效果。整章用量与升级状态刷新已接入 P0-06。此前 A/B/E 合并和补验见[收尾记录](docs/AB_E_MERGE_COMPLETION_20261118.md)。

## 边界

只用假传输与自有隔离数据；不接触正式创作数据或真实 Key，不调用真实/付费模型；不发布、不打 tag、不 force push。运行时正文、事实和规则仍由作者确认后采用，不改冻结验收文件。工程测试不等同真实模型文学效果评价。
