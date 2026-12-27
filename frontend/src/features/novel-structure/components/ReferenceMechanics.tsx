import { useState } from "react";
import type { ModelProfile } from "../api/ai-workflow";
import type { ReferenceWork } from "../api/reference-library";
import {
  CONCLUSION_FIELDS,
  referenceMechanicsClient,
  type MechanismAnalysis,
  type MechanismEstimate,
  type MechanismEvidence,
  type MechanismInput,
  type MechanismMode,
  type ReferenceMechanicsClient,
} from "../api/reference-mechanics";
import {
  transferableMethodClient,
  type TransferableMethodClient,
} from "../api/transferable-methods";

const MODE_LABELS: Record<MechanismMode, string> = {
  chain: "沿故事线追踪机制链",
  compare_works: "对照两部作品如何处理同类问题",
  compare_outcomes: "同一作品：成功段落与失效段落对照",
};

function message(error: unknown): string {
  return error instanceof Error ? error.message : "操作失败，请稍后重试。";
}

function chapterNumber(value: string): number | null {
  const parsed = Number.parseInt(value, 10);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

function EvidenceList({
  items,
  label,
}: {
  readonly items: readonly MechanismEvidence[];
  readonly label: string;
}) {
  if (!items.length) return null;
  return (
    <ul aria-label={label}>
      {items.map((item) => (
        <li key={`${item.segment_id}-${item.key}`}>
          第{item.chapter_index}章 第{item.paragraph_index}段 第
          {item.sentence_index}句：<q>{item.text}</q>
        </li>
      ))}
    </ul>
  );
}

export function ReferenceMechanics({
  projectId,
  profile,
  works,
  client = referenceMechanicsClient,
  methodClient = transferableMethodClient,
}: {
  readonly projectId: string;
  readonly profile: ModelProfile | undefined;
  readonly works: readonly ReferenceWork[];
  readonly client?: ReferenceMechanicsClient;
  readonly methodClient?: TransferableMethodClient;
}) {
  const ready = works.filter((work) => work.current_material !== null);
  const [mode, setMode] = useState<MechanismMode>("chain");
  const [question, setQuestion] = useState("");
  const [focus, setFocus] = useState("");
  const [workA, setWorkA] = useState("");
  const [fromA, setFromA] = useState("");
  const [toA, setToA] = useState("");
  const [workB, setWorkB] = useState("");
  const [fromB, setFromB] = useState("");
  const [toB, setToB] = useState("");
  const [analysis, setAnalysis] = useState<MechanismAnalysis | null>(null);
  const [estimate, setEstimate] = useState<MechanismEstimate | null>(null);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [drafted, setDrafted] = useState("");

  const act = (action: () => Promise<void>): void => {
    setBusy(true);
    setError("");
    void action()
      .catch((failure: unknown) => setError(message(failure)))
      .finally(() => setBusy(false));
  };

  const firstWork = workA || ready[0]?.id || "";
  const secondWork =
    mode === "compare_outcomes" ? firstWork : workB || ready[1]?.id || "";

  const create = () =>
    act(async () => {
      if (!profile) throw new Error("请先选择模型。");
      if (question.trim().length < 2) throw new Error("请写下要研究的问题。");
      if (!firstWork) throw new Error("请先在全书范文区导入材料。");
      const scopes: MechanismInput["scopes"][number][] = [
        {
          work_id: firstWork,
          chapter_from: chapterNumber(fromA),
          chapter_to: chapterNumber(toA),
          outcome: mode === "compare_outcomes" ? ("worked" as const) : null,
        },
      ];
      if (mode !== "chain") {
        if (!secondWork) throw new Error("对照需要第二部作品或第二段范围。");
        if (mode === "compare_works" && secondWork === firstWork)
          throw new Error("对照两部作品时请选择不同的作品。");
        scopes.push({
          work_id: secondWork,
          chapter_from: chapterNumber(fromB),
          chapter_to: chapterNumber(toB),
          outcome: mode === "compare_outcomes" ? ("failed" as const) : null,
        });
      }
      setAnalysis(
        await client.create(projectId, {
          question: question.trim(),
          mode,
          profile_id: profile.id,
          focus_chapter: mode === "chain" ? chapterNumber(focus) : null,
          scopes,
        }),
      );
      setEstimate(null);
    });

  const preview = (target: MechanismAnalysis) =>
    act(async () => setEstimate(await client.estimate(projectId, target.id)));

  const run = (target: MechanismAnalysis) =>
    act(async () => {
      setAnalysis(
        await client.run(projectId, target.id, {
          expected_version: target.version,
          cloud_consent: consent,
        }),
      );
      setEstimate(null);
    });

  const draftMethod = (conclusionId: string) =>
    act(async () => {
      await methodClient.draft(projectId, conclusionId);
      setDrafted(
        "已起草候选方法。请在写作台“准备”的“可迁移写作方法”中补全操作、前提、代价、禁用条件与层级，确认后才能使用。",
      );
    });

  const cloud = analysis?.model_snapshot.kind === "cloud";
  const result = analysis?.result ?? null;
  const gaps = analysis?.gaps;
  const workOptions = ready.map((work) => (
    <option key={work.id} value={work.id}>
      {work.title}
    </option>
  ));
  return (
    <section aria-label="长篇写作机制" className="reference-mechanics">
      <h4>长篇写作机制</h4>
      {error ? <p role="alert">{error}</p> : null}
      {drafted ? <p role="status">{drafted}</p> : null}
      {busy ? <p role="status">正在处理，请稍候…</p> : null}
      <fieldset disabled={busy}>
        <legend>新建机制分析</legend>
        <label>
          研究方式
          <select
            value={mode}
            onChange={(event) => setMode(event.target.value as MechanismMode)}
          >
            {(Object.keys(MODE_LABELS) as MechanismMode[]).map((key) => (
              <option key={key} value={key}>
                {MODE_LABELS[key]}
              </option>
            ))}
          </select>
        </label>
        <label>
          机制问题
          <input
            value={question}
            placeholder="如：为什么第 2 章结尾能让人想翻下一章"
            onChange={(event) => setQuestion(event.target.value)}
          />
        </label>
        <label>
          {mode === "compare_outcomes" ? "作品（成功段落范围）" : "作品"}
          <select
            value={firstWork}
            onChange={(event) => setWorkA(event.target.value)}
          >
            {workOptions}
          </select>
        </label>
        <label>
          范围起始章
          <input
            inputMode="numeric"
            value={fromA}
            onChange={(event) => setFromA(event.target.value)}
          />
        </label>
        <label>
          范围结束章
          <input
            inputMode="numeric"
            value={toA}
            onChange={(event) => setToA(event.target.value)}
          />
        </label>
        {mode === "chain" ? (
          <label>
            聚焦章（回答“为何想翻下一章”）
            <input
              inputMode="numeric"
              value={focus}
              onChange={(event) => setFocus(event.target.value)}
            />
          </label>
        ) : (
          <>
            {mode === "compare_works" ? (
              <label>
                对照作品
                <select
                  value={secondWork}
                  onChange={(event) => setWorkB(event.target.value)}
                >
                  {workOptions}
                </select>
              </label>
            ) : (
              <p>第二段范围为同一作品中你认为失效的段落（作者标注）。</p>
            )}
            <label>
              对照起始章
              <input
                inputMode="numeric"
                value={fromB}
                onChange={(event) => setFromB(event.target.value)}
              />
            </label>
            <label>
              对照结束章
              <input
                inputMode="numeric"
                value={toB}
                onChange={(event) => setToB(event.target.value)}
              />
            </label>
          </>
        )}
        <button type="button" onClick={create} disabled={!profile}>
          建立机制分析
        </button>
      </fieldset>
      {analysis ? (
        <section aria-label="机制分析">
          <h5>
            {analysis.question}（{MODE_LABELS[analysis.mode]}）
          </h5>
          <p>{analysis.epistemic_notice}</p>
          {estimate ? (
            <p aria-label="机制分析发送前预估">
              将发送 {estimate.segments_sent} 段
              {estimate.segments_left_out
                ? `，${estimate.segments_left_out} 段超出上限未发送`
                : ""}
              ；预估上限 {estimate.next.estimated_cost_upper ?? "未定价"}
              ，预算：
              {estimate.next.decision === "refused" ? "将被拒绝" : "允许"}
            </p>
          ) : null}
          {cloud ? (
            <label>
              <input
                type="checkbox"
                checked={consent}
                onChange={(event) => setConsent(event.target.checked)}
              />
              我同意向该云端模型发送所选范文段落
            </label>
          ) : null}
          <button
            type="button"
            onClick={() => preview(analysis)}
            disabled={busy}
          >
            机制分析发送前预估
          </button>
          <button
            type="button"
            onClick={() => run(analysis)}
            disabled={
              busy ||
              !estimate ||
              estimate.next.decision === "refused" ||
              (cloud && !consent)
            }
          >
            开始机制分析
          </button>
          {analysis.last_error ? (
            <p role="alert">上次未完成：{analysis.last_error}</p>
          ) : null}
          {analysis.page_turn ? (
            <section aria-label="为何想翻下一章">
              <h6>
                为何第 {analysis.page_turn.focus_chapter} 章能让人想翻下一章
              </h6>
              {analysis.page_turn.missing.length ? (
                <p>证据不足：{analysis.page_turn.missing.join("、")}</p>
              ) : null}
              <EvidenceList items={analysis.page_turn.prior} label="前章证据" />
              <EvidenceList items={analysis.page_turn.focus} label="本章证据" />
              <EvidenceList items={analysis.page_turn.next} label="后章证据" />
            </section>
          ) : null}
          {result ? (
            <>
              <section aria-label="机制链">
                <h6>机制链</h6>
                {result.chains.map((chain) => (
                  <div key={chain.key}>
                    <strong>
                      {chain.label}（
                      {chain.cross_chapter
                        ? `跨第 ${chain.chapters.join("、")} 章`
                        : `第 ${chain.chapters.join("、")} 章`}
                      ）
                    </strong>
                    <ol>
                      {chain.links.map((link) => (
                        <li key={link.ordinal}>
                          {link.stage} · 第{link.chapter_index}章
                          <EvidenceList
                            items={link.evidence}
                            label={`${chain.label}-${link.stage}证据`}
                          />
                        </li>
                      ))}
                    </ol>
                  </div>
                ))}
              </section>
              <section aria-label="机制结论">
                <h6>结论</h6>
                {result.conclusions.map((conclusion) => (
                  <dl key={conclusion.ordinal}>
                    {CONCLUSION_FIELDS.map((field) => (
                      <div key={field}>
                        <dt>
                          {conclusion.parts[field].label}
                          {conclusion.parts[field].kind === "hypothesis"
                            ? " [假设]"
                            : ""}
                        </dt>
                        <dd>{conclusion.parts[field].text}</dd>
                      </div>
                    ))}
                    <EvidenceList
                      items={conclusion.evidence}
                      label={`结论${conclusion.ordinal}证据`}
                    />
                    <EvidenceList
                      items={conclusion.counter_evidence}
                      label={`结论${conclusion.ordinal}反例证据`}
                    />
                    {conclusion.id ? (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => draftMethod(conclusion.id ?? "")}
                      >
                        起草为可迁移方法（候选）
                      </button>
                    ) : null}
                  </dl>
                ))}
              </section>
              {result.comparisons.length ? (
                <section aria-label="对照">
                  <h6>对照</h6>
                  {result.comparisons.map((comparison) => (
                    <div key={comparison.conclusion}>
                      {comparison.sides.map((side) => (
                        <div key={side.scope}>
                          <strong>
                            {side.work_title}
                            {side.outcome_label
                              ? `（${side.outcome_label}）`
                              : ""}
                          </strong>
                          <EvidenceList
                            items={side.evidence}
                            label={`${side.work_title}-${side.scope}对照证据`}
                          />
                        </div>
                      ))}
                    </div>
                  ))}
                </section>
              ) : null}
            </>
          ) : null}
          {gaps ? (
            <details open aria-label="证据缺口">
              <summary>证据缺口</summary>
              <ul>
                {gaps.missing_stages.map((item) => (
                  <li key={`stage-${item.chain}`}>
                    {item.label} 缺少环节：{item.stages.join("、")}
                  </li>
                ))}
                {gaps.missing_neighbour_chapters.map((item) => (
                  <li key={`n-${item.chapter_index}`}>{item.message}</li>
                ))}
                {gaps.unanalyzed_segments.map((item) => (
                  <li key={`u-${item.segment_id}`}>
                    未分析：{item.label}
                    {item.reason ? `（${item.reason}）` : ""}
                  </li>
                ))}
                {gaps.chapters_without_evidence.map((item) => (
                  <li key={`c-${item.scope}-${item.chapter_index}`}>
                    第{item.chapter_index}章没有被引用为证据
                  </li>
                ))}
                {gaps.counterexamples_without_evidence.length ? (
                  <li>
                    结论 {gaps.counterexamples_without_evidence.join("、")}{" "}
                    的反例未引用原文
                  </li>
                ) : null}
                {gaps.failed_attempts.map((item) => (
                  <li key={`f-${item.attempt}`}>
                    第 {item.attempt} 次分析失败：{item.error ?? "未知"}
                    （不会自动重发）
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
        </section>
      ) : null}
    </section>
  );
}
