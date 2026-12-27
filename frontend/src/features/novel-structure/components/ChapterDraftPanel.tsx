import { MaterialSelectionList } from "./MaterialSelectionList";
import { useCallback, useEffect, useRef, useState } from "react";

import { OperationSendGuard } from "../../usage/components/SendEstimatePanel";
import { ActionRecordView, ChapterStatusView } from "./ActionDraftDetails";
import { sceneTargetLabel, type SceneGoalSelection } from "../api/scene-goal";
import {
  chapterDraftClient,
  chapterDraftError,
  ACTION_DEFAULTS,
  DRAFT_MODE_LABELS,
  MAX_ACTION_EDIT_CHARACTERS,
  MAX_SEGMENT_EDIT_CHARACTERS,
  confirmSegments,
  segmentText,
  type ChapterDraft,
  type ChapterDraftClient,
  type DraftMode,
  type DraftSegment,
  type DraftStatus,
  type SegmentAction,
} from "../api/chapter-draft";

const STATUS: Record<DraftStatus, string> = {
  ready: "可以继续生成",
  running: "正在生成",
  failed: "上一段失败，已停止（不会自动重试）",
  exhausted: "额度已用完",
};
const ERRORS: Record<string, string> = {
  ChapterDraftOutputInvalid: "模型返回的字数不在本段范围内",
  ActionDraftOutputInvalid:
    "主笔回复不是约定格式或超过单次上限，原文已保留，未自动重试",
  AIProviderInterrupted: "上次发送时程序退出，结果未知",
  AIProviderUnavailable: "模型服务不可用",
  BudgetRefused: "严格预算拒绝，未发送",
};
const TAIL = 300;

/**
 * 章节候选稿：在作者确认的单章额度内逐段生成（每段一次单独计量的请求），
 * 之前未采用的段落只作为“本次候选稿”给下一段参考。准备、预估、对照都不调用模型；
 * 只有“采用”才写入正文，且正文自基线后被手改时服务端拒绝，候选稿保留供比较。
 */
export function ChapterDraftPanel({
  chapterId,
  profileId,
  jobId,
  draftId,
  savedContent,
  savedRevisionId,
  saved,
  acceptExternal,
  client = chapterDraftClient,
  sceneGoal = null,
}: {
  readonly chapterId: string;
  /** 作者在助手里选定的模型；为空时不能准备。 */
  readonly profileId: string;
  readonly jobId?: string;
  /** 从写作任务进入时优先显示该任务为本章产出的候选稿；否则显示本章最新的候选稿。 */
  readonly draftId?: string | null;
  readonly savedContent: string;
  readonly savedRevisionId: string;
  readonly saved: boolean;
  /** 锁定编辑器、执行写入并重新读取已保存正文；未保存或冲突时返回 false。 */
  readonly acceptExternal: (commit: () => Promise<void>) => Promise<boolean>;
  readonly client?: ChapterDraftClient;
  /** P1-03：本步目标场景；准备时随候选稿冻结。 */
  readonly sceneGoal?: SceneGoalSelection | null;
}) {
  const [draft, setDraft] = useState<ChapterDraft | null>(null);
  const [instruction, setInstruction] = useState("");
  const [maxSegments, setMaxSegments] = useState("10");
  const [maxCharacters, setMaxCharacters] = useState("3000");
  const [mode, setMode] = useState<DraftMode>("segment");
  const [lengthMin, setLengthMin] = useState("");
  const [lengthMax, setLengthMax] = useState("");
  const [lengthCap, setLengthCap] = useState("");
  const [chapterMin, setChapterMin] = useState("");
  const [chapterMax, setChapterMax] = useState("");
  const [count, setCount] = useState("1");
  const [consent, setConsent] = useState(false);
  const [bindJob, setBindJob] = useState(false);
  const [selected, setSelected] = useState<readonly number[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<{
    readonly index: number;
    readonly text: string;
  } | null>(null);
  const keys = useRef(new Map<string, string>());

  useEffect(() => {
    let cancelled = false;
    void client
      .list(chapterId)
      .then(async (items) => {
        const chosen =
          items.find((item) => draftId && item.id === draftId) ?? items[0];
        if (!chosen || cancelled) return;
        const loaded = await client.get(chapterId, chosen.id);
        if (!cancelled) setDraft(loaded);
      })
      .catch(() => {
        // 读取失败不影响写作；作者仍可重新准备。
      });
    return () => {
      cancelled = true;
    };
  }, [chapterId, client, draftId]);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await action();
    } catch (failure) {
      setError(chapterDraftError(failure).message);
    } finally {
      setBusy(false);
    }
  };

  const prepare = () =>
    run(async () => {
      const segments = Number(maxSegments);
      const characters = Number(maxCharacters);
      const action = mode !== "segment";
      const optional = (value: string) =>
        value.trim() === "" ? undefined : Number(value);
      const lengths = {
        lengthMin: optional(lengthMin),
        lengthMax: optional(lengthMax),
        lengthCap: optional(lengthCap),
        chapterMin: optional(chapterMin),
        chapterMax: optional(chapterMax),
      };
      if (
        !Number.isInteger(segments) ||
        segments < 1 ||
        segments > 10 ||
        (!action &&
          (!Number.isInteger(characters) ||
            characters < 200 ||
            characters > 3000)) ||
        (action &&
          Object.values(lengths).some(
            (value) =>
              value !== undefined && (!Number.isInteger(value) || value < 1),
          ))
      ) {
        setError(
          action
            ? "请求次数须为 1–10，各长度须为正整数。"
            : "段数须为 1–10，总字数须为 200–3000。",
        );
        return;
      }
      if (!saved) {
        setError("正文有未保存修改，请先保存，再为最新正文准备候选稿。");
        return;
      }
      setSelected([]);
      setDraft(
        await client.prepare(chapterId, {
          profileId,
          instruction,
          maxSegments: segments,
          ...(action
            ? { mode, ...lengths }
            : { maxOutputCharacters: characters }),
          ...(bindJob && jobId ? { writingJobId: jobId } : {}),
          ...(sceneGoal ? { sceneGoal } : {}),
        }),
      );
    });

  const send = (current: ChapterDraft) =>
    run(async () => {
      const segments = Number(count);
      if (
        !Number.isInteger(segments) ||
        segments < 1 ||
        segments > current.remaining_requests
      ) {
        setError("本次段数须在剩余请求次数之内。");
        return;
      }
      try {
        setDraft(await client.send(chapterId, current, segments, consent));
      } finally {
        window.dispatchEvent(new Event("aiwebnovel:usage-changed"));
        // 无论成功、失败或被拒，都以服务端记录为准。
        setDraft(await client.get(chapterId, current.id).catch(() => current));
      }
    });

  const adopt = (current: ChapterDraft, indexes: readonly number[] | null) =>
    run(async () => {
      const receipt = `${current.id}:${current.version}:${indexes === null ? "all" : indexes.join(",")}`;
      const key = keys.current.get(receipt) ?? crypto.randomUUID();
      keys.current.set(receipt, key);
      let result: ChapterDraft | null = null;
      let failure: Error | null = null;
      const accepted = await acceptExternal(async () => {
        try {
          const confirmation = confirmSegments(
            current,
            key,
            indexes ??
              current.segment_order.filter(
                (i) => current.segments[i].status === "pending",
              ),
          );
          const updated = await client.adopt(chapterId, confirmation);
          const proof = updated.receipts.find((r) => r.idempotency_key === key);
          if (
            !proof ||
            JSON.stringify(proof.confirmation) !==
              JSON.stringify(confirmation) ||
            JSON.stringify(proof.segment_indexes) !==
              JSON.stringify(confirmation.segment_indexes) ||
            proof.segment_indexes.some(
              (i) =>
                updated.segments[i]?.adopted_revision_id !==
                  proof.revision_id ||
                segmentText(updated.segments[i]) !==
                  segmentText(current.segments[i]),
            )
          )
            throw new Error("无法核实采用回执，请刷新正文核对。");
          result = updated;
        } catch (caught) {
          failure = chapterDraftError(caught);
        }
      });
      const refused = failure as Error | null;
      if (refused !== null) {
        setDraft(await client.get(chapterId, current.id).catch(() => current));
        throw refused;
      }
      if (!accepted) throw new Error("请先保存或处理正文冲突，再确认采用。");
      const adopted = result as ChapterDraft | null;
      if (adopted) setDraft(adopted);
      setSelected([]);
      setNotice("已采用，正文已更新。");
    });

  const change = (
    current: ChapterDraft,
    segment: DraftSegment,
    action: SegmentAction,
    text?: string,
    splitAt?: number,
  ) =>
    run(async () => {
      if (action === "edit") {
        if (!text?.trim()) {
          setError("编辑后的段落不能为空；不想要这段可以丢弃。");
          return;
        }
        if (text.length > MAX_SEGMENT_EDIT_CHARACTERS) {
          setError(`编辑后的段落最多 ${MAX_SEGMENT_EDIT_CHARACTERS} 字。`);
          return;
        }
      }
      try {
        setDraft(
          await client.changeSegment(
            chapterId,
            current,
            segment.index,
            action,
            text,
            ...(splitAt === undefined ? [] : [splitAt]),
          ),
        );
      } catch (failure) {
        // 以服务端记录为准（可能已在其他窗口变化）。
        setDraft(await client.get(chapterId, current.id).catch(() => current));
        throw failure;
      }
      setEditing(null);
      if (action !== "edit")
        setSelected((indexes) => indexes.filter((i) => i !== segment.index));
      setNotice(
        action === "edit"
          ? text === segment.text
            ? `第 ${segment.index + 1} 段已恢复为模型原文。`
            : `第 ${segment.index + 1} 段的修改已保存（正文未改变，采用时使用修改后的文本）。`
          : action === "discard"
            ? `第 ${segment.index + 1} 段已丢弃：不会再发送给模型，也不能采用；已用额度不退还。`
            : action === "restore"
              ? `第 ${segment.index + 1} 段已恢复为待采用。`
              : "候选稿已更新，请核对段落和发送预览。",
      );
    });

  const loadEstimate = useCallback(
    () =>
      draft
        ? client.estimate(chapterId, draft.id)
        : Promise.reject(new Error("no draft")),
    [chapterId, client, draft],
  );

  const pending = draft?.segment_order
    .map((i) => draft.segments[i])
    .filter((item) => item.status === "pending");
  const discarded = draft?.segments.filter(
    (item) => item.status === "discarded",
  );
  const stale =
    !!draft &&
    (!!draft.source_warning || draft.current_revision_id !== savedRevisionId);
  return (
    <section aria-label="章节候选稿" data-feature-id="ai.chapter-draft">
      <h4>章节候选稿（单章，多段）</h4>
      <p>
        在你确认的额度内逐段生成本章候选稿（最多 10 次请求、合计不超过 3000
        字，每段 200–300
        字）。每段单独预估、单独计费；失败即停止，不自动重试。之前未采用的段落只作为“本次候选稿”给下一段参考，不会成为事实，也不进入其他任务。
      </p>
      <fieldset disabled={busy}>
        <legend>准备（不调用模型）</legend>
        <label>
          额外要求
          <textarea
            value={instruction}
            maxLength={4000}
            onChange={(event) => setInstruction(event.target.value)}
          />
        </label>
        <label>
          最多请求次数
          <input
            type="number"
            min={1}
            max={10}
            value={maxSegments}
            onChange={(event) => setMaxSegments(event.target.value)}
          />
        </label>
        <label>
          写法
          <select
            value={mode}
            onChange={(event) => setMode(event.target.value as DraftMode)}
          >
            {(Object.keys(DRAFT_MODE_LABELS) as DraftMode[]).map((key) => (
              <option key={key} value={key}>
                {DRAFT_MODE_LABELS[key]}
              </option>
            ))}
          </select>
        </label>
        {mode === "segment" ? (
          <label>
            总字数上限
            <input
              type="number"
              min={200}
              max={3000}
              value={maxCharacters}
              onChange={(event) => setMaxCharacters(event.target.value)}
            />
          </label>
        ) : (
          <div aria-label="行动写作长度">
            <p>
              主笔按行动写作：每次请求写
              {mode === "unit" ? "一个完整行动单元" : "本章剩余部分"}
              ，到自然停顿处停下。建议 {ACTION_DEFAULTS[mode][0]}–
              {ACTION_DEFAULTS[mode][1]} 字、单次上限 {ACTION_DEFAULTS[mode][2]}{" "}
              字（留空用默认值）；短对话不需凑字，偏短时主笔需说明原因。
            </p>
            <label>
              建议下限
              <input
                type="number"
                min={1}
                value={lengthMin}
                onChange={(event) => setLengthMin(event.target.value)}
              />
            </label>
            <label>
              建议上限
              <input
                type="number"
                min={1}
                value={lengthMax}
                onChange={(event) => setLengthMax(event.target.value)}
              />
            </label>
            <label>
              单次上限
              <input
                type="number"
                min={1}
                max={ACTION_DEFAULTS[mode][2]}
                value={lengthCap}
                onChange={(event) => setLengthCap(event.target.value)}
              />
            </label>
            <label>
              章节目标下限
              <input
                type="number"
                min={1}
                value={chapterMin}
                onChange={(event) => setChapterMin(event.target.value)}
              />
            </label>
            <label>
              章节目标上限
              <input
                type="number"
                min={1}
                value={chapterMax}
                onChange={(event) => setChapterMax(event.target.value)}
              />
            </label>
          </div>
        )}
        {jobId ? (
          <label>
            <input
              type="checkbox"
              checked={bindJob}
              onChange={(event) => setBindJob(event.target.checked)}
            />
            计入当前跨章任务的额度（占用本章任务步骤）
          </label>
        ) : null}
        <button
          type="button"
          disabled={!profileId}
          onClick={() => void prepare()}
        >
          准备候选稿
        </button>
        {profileId ? null : <p>请先在上方选择模型。</p>}
      </fieldset>
      {error ? <p role="alert">{error}</p> : null}
      {notice ? <p role="status">{notice}</p> : null}
      {draft ? (
        <div>
          <p>
            状态：{STATUS[draft.status]} · 模型 {draft.model_name} · 已请求{" "}
            {draft.attempts}/{draft.max_segments} 次 · 已生成{" "}
            {draft.generated_characters}/{draft.max_output_characters} 字 · 剩余{" "}
            {draft.remaining_requests} 次 / {draft.remaining_characters} 字
          </p>
          <p>
            写法：{DRAFT_MODE_LABELS[draft.mode]}
            {draft.mode !== "segment"
              ? ` · 建议 ${draft.length_min ?? "?"}–${draft.length_max ?? "?"} 字，单次上限 ${draft.length_cap ?? "?"} 字`
              : ""}
            {draft.team_task_id ? " · 来自团队任务（主笔）" : ""}
          </p>
          {draft.chapter_status ? (
            <ChapterStatusView status={draft.chapter_status} />
          ) : null}
          <p>{sceneTargetLabel(draft.scene_target ?? null)}</p>
          <details>
            <summary>下一段将发送的内容</summary>
            <p>来源：{draft.included_sources.join("、") || "无"}</p>
            <MaterialSelectionList selection={draft.selection ?? null} />
            {draft.method_notes?.map((note, index) => (
              <p key={index}>{note}</p>
            ))}
            <pre>{draft.next_request_preview}</pre>
            {draft.requests.map((request) => (
              <details key={request.attempt}>
                <summary>第 {request.attempt} 次实际请求与回复</summary>
                <pre>{request.preview}</pre>
                <pre>{request.reply ?? "未收到有效回复"}</pre>
              </details>
            ))}
          </details>
          {draft.failures.length ? (
            <ul aria-label="失败记录">
              {draft.failures.map((item) => (
                <li key={`${item.attempt}:${item.error}`}>
                  第 {item.attempt} 次请求：{ERRORS[item.error] ?? item.error}
                  {item.evidence ? (
                    <q>
                      {item.evidence}
                      {item.evidence_truncated ? "…" : ""}
                    </q>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
          {draft.can_send && !stale ? (
            <OperationSendGuard
              loadEstimate={loadEstimate}
              refreshKey={`${draft.id}:${draft.version}`}
            >
              {(allowed) => (
                <div>
                  <label>
                    本次生成段数
                    <input
                      type="number"
                      min={1}
                      max={draft.remaining_requests}
                      value={count}
                      onChange={(event) => setCount(event.target.value)}
                    />
                  </label>
                  {draft.model_kind === "cloud" ? (
                    <label>
                      <input
                        type="checkbox"
                        checked={consent}
                        onChange={(event) => setConsent(event.target.checked)}
                      />
                      同意把本章上下文与候选稿发送给云端模型
                    </label>
                  ) : null}
                  <button
                    type="button"
                    disabled={
                      busy ||
                      !allowed ||
                      (draft.model_kind === "cloud" && !consent)
                    }
                    onClick={() => void send(draft)}
                  >
                    {draft.status === "failed"
                      ? "确认重试（新的计费请求）"
                      : "确认发送"}
                  </button>
                  <p>预估针对下一段；多段时每段发送前都会再按预算检查。</p>
                </div>
              )}
            </OperationSendGuard>
          ) : null}
          <h5>整章对照</h5>
          {stale ? (
            <p role="alert">
              {draft.source_warning ??
                "正文在候选稿基线之后已被修改，不能采用；候选稿保留供比较，可重新准备。"}
            </p>
          ) : null}
          <div aria-label="整章候选稿对照">
            {stale ? null : (
              <p>
                <span>
                  {savedContent.length > TAIL ? "…" : ""}
                  {savedContent.slice(-TAIL)}
                </span>
              </p>
            )}
            {pending?.map((item) => (
              <div key={item.index} className="chapter-draft__segment">
                <p>
                  <label>
                    <input
                      type="checkbox"
                      aria-label={`选择第 ${item.index + 1} 段`}
                      disabled={stale || busy}
                      checked={selected.includes(item.index)}
                      onChange={(event) =>
                        setSelected((current) =>
                          event.target.checked
                            ? [...current, item.index].sort((a, b) => a - b)
                            : current.filter((index) => index !== item.index),
                        )
                      }
                    />
                    第 {item.index + 1} 段（
                    {item.edited_characters ?? item.characters} 字
                    {item.edited_text !== null
                      ? `，已编辑；模型原文 ${item.characters} 字`
                      : ""}
                    ）
                  </label>
                </p>
                {editing?.index === item.index ? (
                  <div>
                    <label>
                      编辑第 {item.index + 1} 段
                      <textarea
                        value={editing.text}
                        maxLength={
                          draft.mode === "segment"
                            ? MAX_SEGMENT_EDIT_CHARACTERS
                            : MAX_ACTION_EDIT_CHARACTERS
                        }
                        onChange={(event) =>
                          setEditing({
                            index: item.index,
                            text: event.target.value,
                          })
                        }
                      />
                    </label>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() =>
                        void change(draft, item, "edit", editing.text)
                      }
                    >
                      保存第 {item.index + 1} 段修改
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => setEditing(null)}
                    >
                      取消编辑
                    </button>
                  </div>
                ) : (
                  <>
                    <ins>{segmentText(item)}</ins>
                    {item.action ? (
                      <ActionRecordView record={item.action} />
                    ) : null}
                    {item.needs_review && (
                      <p>
                        前文已调整，请检查本段衔接。
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void change(draft, item, "reviewed")}
                        >
                          已核对衔接
                        </button>
                      </p>
                    )}
                    {item.suggestion && (
                      <div>
                        <p>{item.suggestion}</p>
                        {(
                          ["use_suggestion", "dismiss_suggestion"] as const
                        ).map((action) => (
                          <button
                            type="button"
                            key={action}
                            disabled={busy}
                            onClick={() => void change(draft, item, action)}
                          >
                            {action === "use_suggestion"
                              ? "使用改写"
                              : "放弃改写"}
                          </button>
                        ))}
                      </div>
                    )}
                    {draft.rewrite_index === item.index ? (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() =>
                          void change(draft, item, "cancel_rewrite")
                        }
                      >
                        取消重写
                      </button>
                    ) : (
                      <details>
                        <summary>调整段落</summary>
                        {(["move_up", "move_down", "merge_next"] as const).map(
                          (action, i) => (
                            <button
                              type="button"
                              key={action}
                              disabled={busy || draft.rewrite_index !== null}
                              onClick={() => void change(draft, item, action)}
                            >
                              {["上移", "下移", "合并下一段"][i]}
                            </button>
                          ),
                        )}
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => {
                            const at = window.prompt("在第几个字符之后拆分？");
                            if (
                              at &&
                              Number.isInteger(Number(at)) &&
                              Number(at) > 0 &&
                              Number(at) < Array.from(segmentText(item)).length
                            )
                              void change(
                                draft,
                                item,
                                "split",
                                undefined,
                                Number(at),
                              );
                          }}
                        >
                          拆分
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => {
                            const instruction = window.prompt(
                              "本段重写要求（可留空，确认后预览，再单独发送）",
                            );
                            if (instruction !== null)
                              void change(
                                draft,
                                item,
                                "rewrite",
                                instruction || undefined,
                              );
                          }}
                        >
                          准备重写本段
                        </button>
                      </details>
                    )}
                    {item.edited_text !== null ? (
                      <details>
                        <summary>查看第 {item.index + 1} 段模型原文</summary>
                        <del>{item.text}</del>
                      </details>
                    ) : null}
                    <p>
                      <button
                        type="button"
                        disabled={busy || draft.status === "running"}
                        onClick={() =>
                          setEditing({
                            index: item.index,
                            text: segmentText(item),
                          })
                        }
                      >
                        编辑第 {item.index + 1} 段
                      </button>
                      {item.edited_text !== null ? (
                        <button
                          type="button"
                          disabled={busy || draft.status === "running"}
                          onClick={() =>
                            void change(draft, item, "edit", item.text)
                          }
                        >
                          恢复第 {item.index + 1} 段模型原文
                        </button>
                      ) : null}
                      <button
                        type="button"
                        disabled={busy || draft.status === "running"}
                        onClick={() => void change(draft, item, "discard")}
                      >
                        丢弃第 {item.index + 1} 段
                      </button>
                    </p>
                  </>
                )}
              </div>
            ))}
            {discarded?.length ? (
              <ul aria-label="已丢弃的段落">
                {discarded.map((item) => (
                  <li key={item.index}>
                    第 {item.index + 1} 段已丢弃（不会再发送，也不能采用）
                    <details>
                      <summary>查看第 {item.index + 1} 段</summary>
                      <del>{segmentText(item)}</del>
                    </details>
                    <button
                      type="button"
                      disabled={busy || draft.status === "running"}
                      onClick={() => void change(draft, item, "restore")}
                    >
                      恢复第 {item.index + 1} 段
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
          <p>
            已采用{" "}
            {draft.segments.filter((item) => item.status === "adopted").length}{" "}
            段，未采用 {pending?.length ?? 0} 段
            {discarded?.length ? `，已丢弃 ${discarded.length} 段` : ""}。
            采用前可逐段编辑或丢弃；编辑与丢弃不调用模型、不改正文，已用额度不退还。
          </p>
          <button
            type="button"
            disabled={busy || stale || !selected.length}
            onClick={() => void adopt(draft, selected)}
          >
            采用所选段落
          </button>
          <button
            type="button"
            disabled={busy || stale || !pending?.length}
            onClick={() => void adopt(draft, null)}
          >
            采用全部未采用段落
          </button>
        </div>
      ) : null}
    </section>
  );
}
