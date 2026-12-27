import { useEffect, useRef, useState } from "react";
import {
  REVISION_STATUS_LABELS,
  revisionClient,
  type RevisionClient,
  type RevisionCycle,
  type RevisionLocation,
  type RevisionPatch,
} from "../api/revision";
import { teamTaskError } from "../api/team-task";

function where(locations: readonly RevisionLocation[]): string {
  if (!locations.length) return "未定位";
  return locations
    .map(
      (item) =>
        `${item.piece_label}${item.paragraph === null ? "" : ` 第 ${item.paragraph} 段`}（第 ${item.occurrence}/${item.occurrences} 处）`,
    )
    .join("；");
}

function Diff({ patches }: { readonly patches: readonly RevisionPatch[] }) {
  if (!patches.length) return null;
  return (
    <ul aria-label="差异">
      {patches.map((item, index) => (
        <li key={`${item.issue_id}:${index}`}>
          {item.piece_label}
          {item.paragraph === null ? "" : ` 第 ${item.paragraph} 段`}（问题{" "}
          {item.issue_id}）：<del>{item.find}</del> → <ins>{item.replace}</ins>
          {item.note ? `；说明：${item.note}` : ""}
        </li>
      ))}
    </ul>
  );
}

/**
 * P2-06 定向返修和复核：在完整团队的总编裁决后勾选问题开始一轮返修（只追加岗位，不发送），
 * 显示版本链、每轮补丁差异、独立复核与总编再裁决，以及作者的退回、保留异议、手改与选版本。
 * 每轮三个请求都在上方岗位列表中逐个准备并确认发送；这里不写正文，也不确认事实。
 */
export function RevisionPanel({
  chapterId,
  taskId,
  disabled,
  client = revisionClient,
  onTaskChanged,
}: {
  readonly chapterId: string;
  readonly taskId: string;
  readonly disabled: boolean;
  readonly client?: RevisionClient;
  readonly onTaskChanged?: () => Promise<void> | void;
}) {
  const [cycle, setCycle] = useState<RevisionCycle | null>(null);
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const alive = useRef(true);
  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const run = async (action: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await action();
    } catch (failure) {
      if (alive.current) setError(teamTaskError(failure).message);
    } finally {
      if (alive.current) setBusy(false);
    }
  };
  const load = () =>
    run(async () => {
      const next = await client.get(chapterId, taskId);
      if (alive.current) setCycle(next);
    });
  const apply = async (next: RevisionCycle, note: string) => {
    if (!alive.current) return;
    setCycle(next);
    setPicked({});
    setMessage(note);
    await onTaskChanged?.();
  };

  const chosenIds = cycle
    ? cycle.issues
        .filter((item) => item.selectable && picked[item.id])
        .map((item) => item.id)
    : [];
  const nextRound = (cycle?.rounds_used ?? 0) + 1;

  return (
    <section aria-label="定向返修">
      <button type="button" disabled={busy} onClick={() => void load()}>
        {cycle ? "刷新定向返修" : "打开定向返修"}
      </button>
      {error ? <p role="alert">{error}</p> : null}
      {message ? <p role="status">{message}</p> : null}
      {cycle ? (
        <div>
          <p>
            {REVISION_STATUS_LABELS[cycle.status]}：{cycle.status_note}
            （已用 {cycle.rounds_used}/{cycle.max_rounds} 轮；返修轮次已发送{" "}
            {cycle.requests_sent} 次 / 计划 {cycle.planned_requests} 次）
          </p>
          <p>{cycle.note}</p>
          <p>{cycle.cost_note}</p>
          <p>{cycle.model_note}</p>
          {cycle.blockers.length ? (
            <p>暂不能开始新一轮：{cycle.blockers.join("；")}</p>
          ) : null}
          {cycle.issues.length ? (
            <fieldset>
              <legend>可返修的问题（来自最近一次裁决）</legend>
              <p>{cycle.soft_note}</p>
              <ul>
                {cycle.issues.map((issue) => (
                  <li key={issue.id} aria-label={`问题 ${issue.id}`}>
                    <label>
                      <input
                        type="checkbox"
                        disabled={!issue.selectable || busy || disabled}
                        checked={issue.selectable && picked[issue.id] === true}
                        onChange={(event) =>
                          setPicked((value) => ({
                            ...value,
                            [issue.id]: event.target.checked,
                          }))
                        }
                      />
                      {issue.id} · {issue.category_label} ·{" "}
                      {issue.decision_label}
                      {issue.hard ? " · 硬伤（确定冲突）" : " · 软性"}
                      {issue.introduced_by_revision
                        ? " · 返修引入的新问题"
                        : ""}
                    </label>
                    <p>
                      原句：{issue.quote}；{issue.aspect}：{issue.problem}
                      {issue.suggestion ? `；建议：${issue.suggestion}` : ""}
                      {issue.note ? `（${issue.note}）` : ""}
                    </p>
                    {issue.author_action_label === null ? (
                      <>
                        <button
                          type="button"
                          disabled={busy || disabled}
                          onClick={() =>
                            void run(async () =>
                              apply(
                                await client.decide(chapterId, cycle, {
                                  action: "keep_objection",
                                  issue_id: issue.id,
                                }),
                                `已记录对 ${issue.id} 保留异议；之后不会再选它返修。`,
                              ),
                            )
                          }
                        >
                          保留异议
                        </button>
                        <button
                          type="button"
                          disabled={busy || disabled}
                          onClick={() =>
                            void run(async () =>
                              apply(
                                await client.decide(chapterId, cycle, {
                                  action: "manual_edit",
                                  issue_id: issue.id,
                                }),
                                `已记录 ${issue.id} 由你手改；请在原候选或正文中修改。`,
                              ),
                            )
                          }
                        >
                          我来手改
                        </button>
                      </>
                    ) : (
                      <p>作者：{issue.author_action_label}</p>
                    )}
                  </li>
                ))}
              </ul>
              <button
                type="button"
                disabled={
                  !cycle.can_start || !chosenIds.length || busy || disabled
                }
                onClick={() =>
                  void run(async () =>
                    apply(
                      await client.start(chapterId, cycle, {
                        issue_ids: chosenIds,
                        auto_hard: false,
                      }),
                      `已开始第 ${nextRound} 轮（未发送）；请在岗位列表中逐个准备并确认发送返修、复核与再裁决。`,
                    ),
                  )
                }
              >
                为勾选的 {chosenIds.length} 个问题开始第 {nextRound}{" "}
                轮返修（不发送）
              </button>
              <button
                type="button"
                disabled={
                  !cycle.can_start ||
                  !cycle.issues.some((item) => item.selectable && item.hard) ||
                  busy ||
                  disabled
                }
                onClick={() =>
                  void run(async () =>
                    apply(
                      await client.start(chapterId, cycle, {
                        issue_ids: [],
                        auto_hard: true,
                      }),
                      `已按许可选入确定冲突开始第 ${nextRound} 轮（未发送）；软性问题仍留给你决定。`,
                    ),
                  )
                }
              >
                按许可只返修确定冲突（硬伤，不发送）
              </button>
            </fieldset>
          ) : null}
          {cycle.versions.length ? (
            <section aria-label="版本链">
              <p>版本链（原稿与每轮新版本都保留）：</p>
              <ol>
                {cycle.versions.map((version) => (
                  <li
                    key={version.target_id}
                    aria-label={`版本 ${version.number}`}
                  >
                    <p>
                      {version.label}（{version.characters} 字
                      {version.status === "current"
                        ? ""
                        : `；已不是当前稿：${version.reasons.join("；")}`}
                      {version.rejected ? "；作者已退回" : ""}
                      {version.chosen ? "；作者已选定" : ""}）
                    </p>
                    <Diff patches={version.patches} />
                    <details>
                      <summary>查看全文</summary>
                      <pre>{version.text}</pre>
                    </details>
                    {!version.rejected ? (
                      <button
                        type="button"
                        disabled={busy || disabled || version.chosen}
                        onClick={() =>
                          void run(async () =>
                            apply(
                              await client.decide(chapterId, cycle, {
                                action: "choose_version",
                                version_number: version.number,
                              }),
                              `已记录选定“${version.label}”。正文采用与事实确认仍需你在原候选或正文中分别确认；这里不写正文。`,
                            ),
                          )
                        }
                      >
                        选定此版本去采用
                      </button>
                    ) : null}
                    {version.number > 0 && !version.rejected ? (
                      <button
                        type="button"
                        disabled={busy || disabled}
                        onClick={() =>
                          void run(async () =>
                            apply(
                              await client.decide(chapterId, cycle, {
                                action: "reject_version",
                                version_number: version.number,
                              }),
                              `已退回“${version.label}”；其他版本仍保留。`,
                            ),
                          )
                        }
                      >
                        退回此版本
                      </button>
                    ) : null}
                  </li>
                ))}
              </ol>
            </section>
          ) : null}
          {cycle.rounds.map((round) => (
            <section key={round.round} aria-label={`第 ${round.round} 轮`}>
              <p>
                第 {round.round} 轮：问题 {round.issue_ids.join("、")}
                {round.auto_hard
                  ? `（按许可只选硬伤；未自动选入的软性问题 ${round.skipped_soft.length} 个）`
                  : ""}
                ——{round.outcome_note}
              </p>
              <ul>
                {round.roles.map((role) => (
                  <li key={role.key}>
                    {role.label}：{role.state}
                    {role.reason ? `（${role.reason}）` : ""}
                    {role.model
                      ? ` · ${role.model.name} · ${role.model.model}`
                      : ""}
                    {role.failure_reason
                      ? ` · 失败原因：${role.failure_reason}`
                      : ""}
                    {role.raw_reply ? (
                      <details>
                        <summary>原始回复（未自动重试）</summary>
                        <pre>{role.raw_reply}</pre>
                      </details>
                    ) : null}
                  </li>
                ))}
              </ul>
              {round.revision_summary !== null ? (
                <p>
                  返修：{round.revision_summary}
                  （返修者不判断是否解决）
                </p>
              ) : null}
              <Diff patches={round.patches} />
              {round.unaddressed.map((item) => (
                <p key={item.issue_id}>
                  未处理 {item.issue_id}：{item.reason}
                </p>
              ))}
              {round.recheck_summary !== null ? (
                <div aria-label={`第 ${round.round} 轮复核`}>
                  <p>独立复核：{round.recheck_summary}</p>
                  <ul>
                    {round.recheck_items.map((item) => (
                      <li key={item.issue_id}>
                        {item.issue_id}：{item.status_label}
                        {item.quote
                          ? `；仍在：${item.quote}（${where(item.locations)}）`
                          : ""}
                        ；{item.note}
                      </li>
                    ))}
                    {round.new_issues.map((item) => (
                      <li key={item.id}>
                        新问题 {item.id}（{item.aspect} · {item.category_label}
                        {item.introduced_by_revision ? " · 返修引入" : ""}）：
                        {item.problem}；原句 {item.quote}（
                        {where(item.locations)}）；证据 {item.evidence_quote}
                        {item.note ? `；${item.note}` : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
              {round.rerule_summary !== null ? (
                <div aria-label={`第 ${round.round} 轮再裁决`}>
                  <p>总编再裁决：{round.rerule_summary}</p>
                  <ul>
                    {round.rulings.map((item) => (
                      <li key={item.issue_id}>
                        {item.issue_id}：{item.decision_label} ·{" "}
                        {item.category_label}；{item.reason}
                        {item.evidence_request
                          ? `；补证：${item.evidence_request}`
                          : ""}
                        {item.notes.length
                          ? `（${item.notes.join("；")}）`
                          : ""}
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </section>
          ))}
          {cycle.decisions.length ? (
            <section aria-label="作者决定">
              <p>作者决定：</p>
              <ul>
                {cycle.decisions.map((item, index) => (
                  <li key={`${item.at}:${index}`}>
                    {item.action_label}
                    {item.version_number === null
                      ? ""
                      : ` · 版本 ${item.version_number}`}
                    {item.issue_id ? ` · 问题 ${item.issue_id}` : ""}
                    {item.note ? ` · ${item.note}` : ""}
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
