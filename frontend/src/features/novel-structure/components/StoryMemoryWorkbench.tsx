import { useCallback, useEffect, useRef, useState } from "react";
import { analysisEstimateClient } from "../../usage/api/budget";
import { OperationSendGuard } from "../../usage/components/SendEstimatePanel";
import { Link } from "react-router";
import { RecallExplanation } from "../../story-control/components/ChapterStoryControl";
import type { ModelProfile } from "../api/ai-workflow";
import { sceneTargetLabel, type SceneGoalSelection } from "../api/scene-goal";
import {
  storyMemoryClient,
  memoryError,
  type FactInput,
  type MemoryFact,
  type MemoryReview,
  type MemoryWorkspace,
  type StoryMemoryClient,
  type SuggestedFact,
} from "../api/story-memory";
import {
  REVIEW_TARGET_KIND_LABELS,
  locationLabel,
  reviewTargetClient,
  reviewTargetError,
  type ReviewTargetClient,
  type ReviewTargetOption,
  type ReviewTargetOptions,
} from "../api/review-target";
import { SemanticIndexPanel } from "./SemanticIndexPanel";
import { MaterialSelectionList } from "./MaterialSelectionList";
import { TeamTaskPanel } from "./TeamTaskPanel";
import { teamTaskClient, type TeamTaskClient } from "../api/team-task";

const ORIGIN_LABELS = {
  manuscript: "已保存正文",
  model: "模型原稿",
  author_edit: "作者修改版",
  external: "外部交回",
};
function optionKey(option: ReviewTargetOption): string {
  return `${option.kind}:${option.source_id ?? ""}:${option.item_ids.join(",")}`;
}
const FACT_STATUS = {
  pending: "待确认",
  confirmed: "已确认",
  rejected: "已驳回",
};
export function StoryMemoryWorkbench({
  projectId,
  chapterId,
  sourceRevision,
  profile,
  disabled,
  onRewrite,
  sceneGoal = null,
  client = storyMemoryClient,
  targetClient = reviewTargetClient,
  teamClient = teamTaskClient,
}: {
  readonly projectId: string;
  readonly chapterId: string;
  readonly sourceRevision: string;
  readonly profile: ModelProfile | undefined;
  readonly disabled: boolean;
  readonly onRewrite: (
    quote: string,
    instruction: string,
    revision: string,
  ) => void;
  readonly client?: StoryMemoryClient;
  /** P2-01：审稿对象客户端（读取可审候选、冻结作者看到的那一版）。 */
  readonly targetClient?: ReviewTargetClient;
  /** P2-02：团队任务客户端（岗位、预算与恢复）。 */
  readonly teamClient?: TeamTaskClient;
  /** P1-03：本步目标场景；准备评审时作为评审依据冻结。 */
  readonly sceneGoal?: SceneGoalSelection | null;
}) {
  const [workspace, setWorkspace] = useState<MemoryWorkspace | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [draft, setDraft] = useState<SuggestedFact>({
    title: "",
    text: "",
    quote: "",
  });
  const [editing, setEditing] = useState<MemoryFact | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [consentId, setConsentId] = useState("");
  const [targets, setTargets] = useState<ReviewTargetOptions | null>(null);
  const [targetKey, setTargetKey] = useState("");
  const targetsRequested = useRef(false);
  const lock = useRef(false);
  const alive = useRef(false);
  const blocked =
    disabled || busy || workspace?.source_revision !== sourceRevision;
  const selected =
    workspace?.reviews.find((item) => item.id === selectedId) ??
    workspace?.reviews[0];
  // Candidates that can be reviewed before adoption; the saved text keeps the original path.
  const candidates =
    targets?.items.filter((item) => item.kind !== "manuscript") ?? [];
  const chosen = candidates.find((item) => optionKey(item) === targetKey);
  const loadTargets = useCallback(async () => {
    try {
      const value = await targetClient.options(chapterId);
      if (alive.current) setTargets(value);
    } catch (failure) {
      if (alive.current) {
        setTargets(null);
        setError((previous) => previous || reviewTargetError(failure).message);
      }
    }
  }, [chapterId, targetClient]);
  const candidateTarget =
    !!selected?.target && selected.target.kind !== "manuscript";
  const loadEstimate = useCallback(
    () => analysisEstimateClient.review(chapterId, selected?.id ?? ""),
    [chapterId, selected?.id],
  );
  useEffect(() => {
    alive.current = true;
    void client
      .workspace(projectId, chapterId)
      .then((value) => {
        if (alive.current) setWorkspace(value);
      })
      .catch((failure) => {
        if (alive.current) setError(memoryError(failure).message);
      });
    return () => {
      alive.current = false;
    };
  }, [chapterId, projectId, client]);
  const action = async (run: () => Promise<void>) => {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    setMessage("");
    try {
      await run();
    } catch (failure) {
      if (alive.current) setError(memoryError(failure).message);
    } finally {
      // A read reconciles a lost response without resending the model request.
      try {
        const value = await client.workspace(projectId, chapterId);
        if (alive.current) setWorkspace(value);
      } catch (failure) {
        if (alive.current)
          setError((previous) => previous || memoryError(failure).message);
      }
      lock.current = false;
      if (alive.current) setBusy(false);
      // Candidates are read only after the author asked for them, never on first render.
      if (targetsRequested.current) void loadTargets();
    }
  };
  const save = async (status: FactInput["status"], fact = editing) => {
    const input = fact && fact !== editing ? fact : draft;
    await client.fact(
      projectId,
      chapterId,
      {
        title: input.title,
        text: input.text,
        quote: input.quote,
        status,
        source_revision:
          status === "rejected" && fact ? fact.source_revision : sourceRevision,
        expected_version: fact?.version ?? 0,
      },
      fact?.id,
    );
    if (alive.current) {
      setDraft({ title: "", text: "", quote: "" });
      setEditing(null);
      setMessage(
        status === "confirmed"
          ? "事实已由你确认，可供后文章节召回。"
          : "事实状态已保存。",
      );
    }
  };
  const insert = (suggestion: SuggestedFact) => {
    setEditing(null);
    setDraft(suggestion);
  };
  const prepare = async () => {
    if (!profile) return;
    if (chosen) {
      // P2-01: freeze exactly the candidate version shown here, then review that target.
      let target;
      try {
        target = await targetClient.freeze(chapterId, chosen, sourceRevision);
      } catch (failure) {
        throw reviewTargetError(failure);
      }
      const review = await client.prepare(
        projectId,
        chapterId,
        sourceRevision,
        profile.id,
        sceneGoal,
        target.id,
      );
      if (alive.current) {
        setSelectedId(review.id);
        setConsentId("");
        setMessage(
          `已冻结审稿对象“${target.label}”并准备评审，请查看发送内容后确认。候选尚未采用，此时也未调用模型。`,
        );
      }
      return;
    }
    const review = await (sceneGoal
      ? client.prepare(
          projectId,
          chapterId,
          sourceRevision,
          profile.id,
          sceneGoal,
        )
      : client.prepare(projectId, chapterId, sourceRevision, profile.id));
    if (alive.current) {
      setSelectedId(review.id);
      setConsentId("");
      setMessage("评审已准备，请查看发送内容后确认。此时尚未调用模型。");
    }
  };
  const send = async (review: MemoryReview) => {
    const result = await client.send(
      projectId,
      chapterId,
      review,
      consentId === review.id,
    );
    if (alive.current) {
      setSelectedId(result.id);
      setMessage("评审完成。候选事实需要你逐项确认，修改建议可准备定向改写。");
    }
  };
  return (
    <section aria-label="长篇记忆与评审工作台">
      <h4>长篇记忆与一致性评审</h4>
      <p>
        先从正文提取候选事实，再由你确认。后文章节会召回来源未变化的已确认事实；来源变化后需要复核。
      </p>
      {error ? <p role="alert">{error}</p> : null}
      {message ? <p role="status">{message}</p> : null}
      {busy ? <p role="status">正在处理记忆或评审，请勿重复发送…</p> : null}
      {disabled ? <p>请先保存正文并处理冲突，再使用记忆与评审。</p> : null}
      {workspace && workspace.source_revision !== sourceRevision ? (
        <p>正文已更新，请刷新记忆并核对来源版本。</p>
      ) : null}
      <button
        type="button"
        disabled={busy}
        onClick={() => void action(() => Promise.resolve())}
      >
        刷新记忆与评审
      </button>
      <fieldset disabled={blocked}>
        <legend>{editing ? "编辑事实并核对最新原文" : "添加候选事实"}</legend>
        <label>
          事实标题
          <input
            value={draft.title}
            maxLength={1000}
            onChange={(event) =>
              setDraft({ ...draft, title: event.target.value })
            }
          />
        </label>
        <label>
          事实内容
          <textarea
            value={draft.text}
            maxLength={1000}
            onChange={(event) =>
              setDraft({ ...draft, text: event.target.value })
            }
          />
        </label>
        <label>
          事实原文引文
          <textarea
            value={draft.quote}
            maxLength={2000}
            onChange={(event) =>
              setDraft({ ...draft, quote: event.target.value })
            }
          />
        </label>
        <button
          type="button"
          disabled={
            !draft.title.trim() || !draft.text.trim() || !draft.quote.trim()
          }
          onClick={() => void action(() => save("pending"))}
        >
          保存为待确认事实
        </button>
        {editing ? (
          <>
            <button
              type="button"
              onClick={() => void action(() => save("confirmed"))}
            >
              确认编辑后的事实
            </button>
            <button
              type="button"
              onClick={() => {
                setEditing(null);
                setDraft({ title: "", text: "", quote: "" });
              }}
            >
              取消事实编辑
            </button>
          </>
        ) : null}
      </fieldset>
      <h5>本章事实</h5>
      <ul>
        {workspace?.facts
          .filter((fact) => fact.chapter_id === chapterId)
          .map((fact) => (
            <li key={fact.id}>
              <strong>{fact.title}</strong> · {FACT_STATUS[fact.status]}
              {fact.stale ? " · 来源已变，需要复核" : ""}
              <p>{fact.text}</p>
              <blockquote>{fact.quote}</blockquote>
              <button
                type="button"
                disabled={blocked}
                onClick={() => {
                  setEditing(fact);
                  setDraft({
                    title: fact.title,
                    text: fact.text,
                    quote: fact.quote,
                  });
                }}
              >
                编辑并核对原文
              </button>
              {fact.status !== "confirmed" && !fact.stale ? (
                <button
                  type="button"
                  disabled={blocked}
                  onClick={() => void action(() => save("confirmed", fact))}
                >
                  确认此事实
                </button>
              ) : null}
              {fact.status !== "rejected" ? (
                <button
                  type="button"
                  disabled={blocked}
                  onClick={() => void action(() => save("rejected", fact))}
                >
                  驳回此事实
                </button>
              ) : null}
            </li>
          ))}
      </ul>
      <SemanticIndexPanel projectId={projectId} />
      <details>
        <summary>
          查看本章可召回的前文事实（{workspace?.recalled_facts.length ?? 0}）
        </summary>
        <p>
          最多24项、10000字符；遵循本章召回设置（固定优先、排除不发送），其余按文字关联和前文顺序选择（启用且有有效语义索引时改为语义相似度与文字关联混合排序）；另省略{" "}
          {workspace?.omitted_facts ?? 0}{" "}
          项。准备评审使用同一设置，固定事实失效或超预算时会拒绝准备。
        </p>
        <ul>
          {workspace?.recalled_facts.map((fact) => (
            <li key={fact.id}>
              {fact.title}：{fact.text}
              <blockquote>{fact.quote}</blockquote>
            </li>
          ))}
        </ul>
      </details>
      <h5>一致性评审与候选事实提取</h5>
      <button
        type="button"
        disabled={busy}
        onClick={() => {
          targetsRequested.current = true;
          void loadTargets();
        }}
      >
        {targets ? "刷新待采用候选" : "查找可在采用前审阅的候选"}
      </button>
      <label>
        审稿对象
        <select
          value={chosen ? targetKey : ""}
          disabled={busy}
          onChange={(event) => setTargetKey(event.target.value)}
        >
          <option value="">已保存正文（本章正文末尾，原有评审方式）</option>
          {candidates.map((item) => (
            <option
              key={optionKey(item)}
              value={optionKey(item)}
              disabled={item.problems.length > 0}
            >
              {REVIEW_TARGET_KIND_LABELS[item.kind]}：{item.label} ·{" "}
              {item.characters} 字 · {item.preview}
              {item.problems.length
                ? `（不可审：${item.problems.join("；")}）`
                : ""}
            </option>
          ))}
        </select>
      </label>
      {chosen ? (
        <p>
          将先冻结这一版候选（{chosen.pieces}{" "}
          段，按采用顺序），评审只看它，不写正文、不采用候选。
          {chosen.dependency_note ? ` 注意：${chosen.dependency_note}。` : ""}
        </p>
      ) : (
        <p>
          采用前也可以审阅待采用的逐段候选、整章候选稿、选区新稿或外部交回候选
          {targets && !candidates.length ? "（当前没有待采用的候选）" : ""}。
        </p>
      )}
      <button
        type="button"
        disabled={blocked || !profile}
        onClick={() => void action(prepare)}
      >
        {chosen ? "冻结候选并准备评审" : "准备本章评审"}
      </button>
      {workspace?.reviews.length ? (
        <label>
          已保存的评审
          <select
            value={selected?.id ?? ""}
            disabled={busy}
            onChange={(event) => {
              setSelectedId(event.target.value);
              setConsentId("");
            }}
          >
            {workspace.reviews.map((review, index) => (
              <option key={review.id} value={review.id}>
                {index + 1}.{" "}
                {review.status === "completed"
                  ? "已完成"
                  : review.status === "ready"
                    ? "待发送"
                    : review.status === "running"
                      ? "正在评审"
                      : "失败或中断"}
                {review.stale ? " · 需要复核" : ""}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {selected ? (
        <section aria-label="当前一致性评审">
          <p>
            模型：{selected.model.name}；已尝试 {selected.attempts}/3 次。
          </p>
          <p>
            评审依据：
            {selected.scene_target
              ? sceneTargetLabel(selected.scene_target)
              : "未指定本步目标场景（只查正文与已确认事实）"}
          </p>
          {selected.stale ? (
            <p role="status">
              正文、依据事实或本步目标已变化，此评审仅供追溯。请重新准备评审。
            </p>
          ) : null}
          <section aria-label="评审的审稿对象">
            {selected.target ? (
              <>
                <p>
                  审稿对象：{REVIEW_TARGET_KIND_LABELS[selected.target.kind]}·
                  {selected.target.label}；正文基线{" "}
                  {selected.target.baseline_revision_id}
                  {selected.target.kind === "manuscript"
                    ? ""
                    : "；候选尚未采用"}
                </p>
                <ol>
                  {selected.target.pieces.map((piece) => (
                    <li key={piece.key}>
                      {piece.label}（{ORIGIN_LABELS[piece.origin]}，第{" "}
                      {piece.start + 1}–{piece.end} 字）
                    </li>
                  ))}
                </ol>
                {selected.target.context.original !== null ? (
                  <p>原选区：{selected.target.context.original}</p>
                ) : null}
                {selected.target.protected.length ? (
                  <p>须原样保留：{selected.target.protected.join("、")}</p>
                ) : null}
                {selected.target.protection_note ? (
                  <p>保护范围：{selected.target.protection_note}</p>
                ) : null}
                {selected.target_note ? (
                  <p role="status">
                    审稿对象已改变：{selected.target_note}
                    。此前意见保留供追溯，不再是当前稿的结论；请重新冻结并评审。
                  </p>
                ) : null}
              </>
            ) : (
              <p>审稿对象：已保存正文（本章正文末尾）</p>
            )}
          </section>
          <details>
            <summary>查看评审实际发送内容</summary>
            {selected.target ? (
              <p>
                前文 {selected.target.context.before.length} 字
                {selected.target.context.before_truncated ? "（已截取）" : ""}
                、后文 {selected.target.context.after.length} 字
                {selected.target.context.after_truncated ? "（已截取）" : ""}
                只用于理解衔接，不作为评审对象。
              </p>
            ) : null}
            <textarea
              aria-label="评审发送正文"
              readOnly
              rows={6}
              value={selected.content}
            />
            <p>
              {selected.content_truncated
                ? "只发送正文末尾24000字符。"
                : selected.target
                  ? "审稿对象未截取。"
                  : "正文未截取。"}
              已纳入 {selected.facts.length} 项前文确认事实，另省略{" "}
              {selected.omitted_facts} 项。
            </p>
            {selected.recall ? (
              <section aria-label="评审召回说明">
                <p>
                  {selected.recall.policy_version
                    ? `按准备时的本章召回设置第 ${selected.recall.policy_version} 版冻结：作者固定的事实优先，作者排除的事实不发送。`
                    : selected.recall.mode
                      ? "准备时本章没有召回设置。"
                      : "准备时本章没有召回设置，按文字关联及前文顺序选择。"}
                  之后修改召回设置不会改变这份评审。
                </p>
                <RecallExplanation
                  recall={{ ...selected.recall, blocked: false }}
                  showOmitted
                />
              </section>
            ) : (
              <p>此评审准备于评审使用召回设置之前，没有记录召回说明。</p>
            )}
            <section aria-label="评审选材清单">
              <MaterialSelectionList
                selection={selected.material_selection ?? null}
              />
            </section>
            <pre>{JSON.stringify(selected.facts, null, 2)}</pre>
          </details>
          {selected.model.kind === "cloud" ? (
            <label>
              <input
                type="checkbox"
                checked={consentId === selected.id}
                disabled={busy}
                onChange={(event) =>
                  setConsentId(event.target.checked ? selected.id : "")
                }
              />
              我同意向 {selected.model.base_url}{" "}
              发送上述正文和确认事实以进行评审
            </label>
          ) : null}
          {selected.status === "ready" || selected.status === "failed" ? (
            <OperationSendGuard
              key={`${selected.id}:${selected.version}`}
              loadEstimate={loadEstimate}
              refreshKey={`${selected.id}:${selected.version}`}
            >
              {(allowed) => (
                <button
                  type="button"
                  disabled={
                    !allowed ||
                    blocked ||
                    selected.stale ||
                    selected.attempts >= 3 ||
                    (selected.model.kind === "cloud" &&
                      consentId !== selected.id)
                  }
                  onClick={() => void action(() => send(selected))}
                >
                  确认发送并评审
                </button>
              )}
            </OperationSendGuard>
          ) : null}
          {selected.last_error ? (
            <p role="alert">
              上次评审未完成，请检查模型和输出上限；不会自动重发。可核对服务商状态后手动重试。
            </p>
          ) : null}
          {selected.result ? (
            <>
              <p>{selected.result.summary}</p>
              <h5>提取的候选事实</h5>
              {candidateTarget ? (
                <p>候选尚未采用，不从候选提取事实；采用后再从正文提取。</p>
              ) : null}
              <ul>
                {selected.result.facts.map((fact, index) => (
                  <li key={index}>
                    <p>
                      {fact.title}：{fact.text}
                    </p>
                    <blockquote>{fact.quote}</blockquote>
                    <button
                      type="button"
                      disabled={blocked || selected.stale || candidateTarget}
                      onClick={() => insert(fact)}
                    >
                      编辑这条候选事实
                    </button>
                  </li>
                ))}
              </ul>
              <h5>一致性问题与修改建议</h5>
              {!selected.result.findings.length ? (
                <p>本次没有发现有充分依据的矛盾；这不保证全书没有问题。</p>
              ) : null}
              <ul>
                {selected.result.findings.map((finding, index) => (
                  <li key={index}>
                    <blockquote>{finding.quote}</blockquote>
                    {selected.locations?.[index]?.length ? (
                      <details>
                        <summary>
                          原文位置（共 {selected.locations[index].length} 处）
                        </summary>
                        <ul aria-label="意见位置">
                          {selected.locations[index].map((location) => (
                            <li key={location.occurrence}>
                              {locationLabel(location)}
                            </li>
                          ))}
                        </ul>
                      </details>
                    ) : null}
                    <p>{finding.explanation}</p>
                    <p>{finding.instruction}</p>
                    {candidateTarget ? (
                      <p>候选尚未采用：请在候选处修改后重新冻结并审阅。</p>
                    ) : null}
                    <button
                      type="button"
                      disabled={
                        blocked || selected.stale || !profile || candidateTarget
                      }
                      onClick={() =>
                        onRewrite(
                          finding.quote,
                          finding.instruction,
                          selected.source_revision,
                        )
                      }
                    >
                      按此建议准备改写
                    </button>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </section>
      ) : null}
      <TeamTaskPanel
        chapterId={chapterId}
        profileId={profile?.id}
        disabled={disabled}
        client={teamClient}
        targetClient={targetClient}
      />
      <h5>需要复核的来源与后文章节</h5>
      {!workspace?.impacts.length ? (
        <p>当前没有检测到已记录来源的变化。</p>
      ) : null}
      <ul>
        {workspace?.impacts.map((impact) => (
          <li key={impact.chapter_id}>
            <Link
              to={`/projects/${projectId}/chapters/${impact.chapter_id}/write`}
            >
              {impact.title}
            </Link>
            ：{impact.reason}
          </li>
        ))}
      </ul>
    </section>
  );
}
