import { useState } from "react";
import type { ModelProfile } from "../api/ai-workflow";
import {
  referenceLibraryClient,
  sha256Hex,
  splitChunks,
  type Evidence,
  type ReferenceLibraryClient,
  type ReferenceWork,
  type SegmentView,
  type Study,
  type StudyEstimate,
} from "../api/reference-library";
import type { ReferenceMechanicsClient } from "../api/reference-mechanics";
import { ReferenceMechanics } from "./ReferenceMechanics";

const STATUS_LABELS: Record<Study["status"], string> = {
  ready: "待分析",
  running: "分析中",
  paused: "已暂停",
  partial: "有漏读",
  complete: "已完成所选范围",
};

function message(error: unknown): string {
  return error instanceof Error ? error.message : "操作失败，请稍后重试。";
}

function evidenceLabel(evidence: Evidence): string {
  return `第${evidence.chapter_index}章 第${evidence.paragraph_index}段 第${evidence.sentence_index}句`;
}

export function ReferenceLibrary({
  projectId,
  profile,
  client = referenceLibraryClient,
  hash = sha256Hex,
  mechanicsClient,
}: {
  readonly projectId: string;
  readonly profile: ModelProfile | undefined;
  readonly client?: ReferenceLibraryClient;
  readonly hash?: (text: string) => Promise<string>;
  readonly mechanicsClient?: ReferenceMechanicsClient;
}) {
  const [open, setOpen] = useState(false);
  const [works, setWorks] = useState<readonly ReferenceWork[]>([]);
  const [work, setWork] = useState<ReferenceWork | null>(null);
  const [studies, setStudies] = useState<readonly Study[]>([]);
  const [study, setStudy] = useState<Study | null>(null);
  const [estimate, setEstimate] = useState<StudyEstimate | null>(null);
  const [segment, setSegment] = useState<{
    view: SegmentView;
    key: string;
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [title, setTitle] = useState("");
  const [rights, setRights] = useState(false);
  const [basis, setBasis] = useState("");
  const [material, setMaterial] = useState("");
  const [terms, setTerms] = useState("");
  const [question, setQuestion] = useState("");
  const [chapterFrom, setChapterFrom] = useState("");
  const [chapterTo, setChapterTo] = useState("");
  const [keywords, setKeywords] = useState("");
  const [consent, setConsent] = useState(false);

  const act = (action: () => Promise<void>): void => {
    setBusy(true);
    setError("");
    void action()
      .catch((failure: unknown) => setError(message(failure)))
      .finally(() => setBusy(false));
  };

  const selectWork = async (next: ReferenceWork) => {
    const full = await client.getWork(projectId, next.id);
    setWork(full);
    setTerms(full.protected_terms.join("、"));
    setStudies(await client.listStudies(projectId, full.id));
    setStudy(null);
    setEstimate(null);
    setSegment(null);
  };

  const load = () =>
    act(async () => {
      const listed = await client.listWorks(projectId);
      setWorks(listed);
      setOpen(true);
      if (listed[0]) await selectWork(listed[0]);
    });

  const create = () =>
    act(async () => {
      if (!rights) throw new Error("请先声明你有权使用这份材料。");
      if (!title.trim() || basis.trim().length < 2)
        throw new Error("请填写作品名和使用依据。");
      const created = await client.createWork(projectId, {
        title: title.trim(),
        rights_declared: true,
        rights_basis: basis.trim(),
      });
      setWorks((current) => [...current, created]);
      await selectWork(created);
      setStatus("已建立范文作品。请导入材料。");
    });

  const importMaterial = () =>
    act(async () => {
      if (!work || !material) throw new Error("请先选择作品并粘贴材料。");
      const chunks = splitChunks(material);
      let current = work;
      let upload = current.upload;
      if (!upload) {
        current = await client.startMaterial(projectId, work.id, {
          expected_version: work.version,
          chunk_count: chunks.length,
          sha256: await hash(material),
          characters: material.length,
        });
        upload = current.upload;
      }
      if (!upload) throw new Error("导入未能开始，请刷新后重试。");
      if (upload.chunk_count !== chunks.length)
        throw new Error(
          "上次导入的分块数与本次材料不一致，请粘贴同一份材料续传。",
        );
      const received = new Set(upload.received);
      for (let index = 0; index < chunks.length; index += 1) {
        const ordinal = index + 1;
        if (received.has(ordinal)) continue;
        await client.putChunk(
          projectId,
          work.id,
          upload.material_number,
          ordinal,
          chunks[index] ?? "",
        );
        received.add(ordinal);
        setStatus(`已上传 ${received.size}/${chunks.length} 块`);
      }
      const done = await client.finalize(
        projectId,
        work.id,
        upload.material_number,
        current.version,
      );
      setWork(done);
      setMaterial("");
      const changes = done.materials.at(-1)?.changes;
      setStatus(
        changes
          ? `材料第 ${done.current_material} 版已导入：未变 ${changes.unchanged} 段，新增或改动 ${changes.new_or_changed} 段。`
          : `材料第 ${done.current_material} 版已导入。`,
      );
    });

  const saveTerms = () =>
    act(async () => {
      if (!work) return;
      const values = terms
        .split(/[、,，\s]+/u)
        .map((term) => term.trim())
        .filter(Boolean);
      setWork(
        await client.setTerms(projectId, work.id, {
          expected_version: work.version,
          terms: values,
        }),
      );
      setStatus("受保护名称已保存，原创请求中出现时会在发送前被拒绝。");
    });

  const createStudy = () =>
    act(async () => {
      if (!work || !profile) throw new Error("请先选择作品和模型。");
      const created = await client.createStudy(projectId, work.id, {
        question: question.trim(),
        profile_id: profile.id,
        chapter_from: chapterFrom ? Number(chapterFrom) : null,
        chapter_to: chapterTo ? Number(chapterTo) : null,
        keywords: keywords
          .split(/[、,，\s]+/u)
          .map((word) => word.trim())
          .filter(Boolean),
      });
      setStudies((current) => [...current, created]);
      setStudy(created);
      setEstimate(null);
    });

  const refreshEstimate = (target: Study, retry = false) =>
    act(async () => {
      setEstimate(await client.estimate(projectId, target.id, retry));
    });

  const runBatch = (target: Study, retry = false) =>
    act(async () => {
      const next = await client.run(projectId, target.id, {
        expected_version: target.version,
        cloud_consent: consent,
        max_segments: 5,
        retry_failed: retry,
      });
      setStudy(next);
      setEstimate(null);
    });

  const pause = (target: Study) =>
    act(async () => {
      setStudy(await client.pause(projectId, target.id, target.version));
    });

  const rebase = (target: Study) =>
    act(async () => {
      setStudy(await client.rebase(projectId, target.id, target.version));
    });

  const jump = (evidence: Evidence) =>
    act(async () => {
      if (!work) return;
      setSegment({
        view: await client.segment(projectId, work.id, evidence.segment_id),
        key: evidence.key,
      });
    });

  if (!open)
    return (
      <section aria-label="全书范文区" className="reference-library">
        <h4>全书范文区</h4>
        <p>
          独立于正文：导入你有权使用的整本材料，按问题分段分析并回到原句。范文原句与受保护名称默认不会进入原创写作请求。
        </p>
        <button type="button" onClick={load} disabled={busy}>
          打开全书范文区
        </button>
        {error ? <p role="alert">{error}</p> : null}
      </section>
    );

  const cloud = study?.model.kind === "cloud";
  const stale =
    study &&
    work?.current_material &&
    study.material_number < work.current_material;
  return (
    <section aria-label="全书范文区" className="reference-library">
      <h4>全书范文区</h4>
      {error ? <p role="alert">{error}</p> : null}
      {status ? <p role="status">{status}</p> : null}
      {busy ? <p role="status">正在处理，请稍候…</p> : null}
      <fieldset disabled={busy}>
        <legend>范文作品</legend>
        {works.length ? (
          <label>
            选择作品
            <select
              value={work?.id ?? ""}
              onChange={(event) => {
                const next = works.find(
                  (item) => item.id === event.target.value,
                );
                if (next) act(() => selectWork(next));
              }}
            >
              {works.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.title}
                </option>
              ))}
            </select>
          </label>
        ) : (
          <p>还没有范文作品。</p>
        )}
        <label>
          作品名
          <input
            value={title}
            onChange={(event) => setTitle(event.target.value)}
          />
        </label>
        <label>
          使用依据
          <input
            value={basis}
            placeholder="如：公版作品、已获授权、自有作品"
            onChange={(event) => setBasis(event.target.value)}
          />
        </label>
        <label>
          <input
            type="checkbox"
            checked={rights}
            onChange={(event) => setRights(event.target.checked)}
          />
          我声明有权使用这份材料，仅用于学习写法
        </label>
        <button type="button" onClick={create}>
          新建范文作品
        </button>
      </fieldset>
      {work ? (
        <fieldset disabled={busy} aria-label="导入材料">
          <legend>导入材料（{work.title}）</legend>
          {work.upload ? (
            <p>
              上次导入未完成：已收到 {work.upload.received.length}/
              {work.upload.chunk_count} 块，粘贴同一份材料可续传。
            </p>
          ) : null}
          <label>
            整本材料
            <textarea
              value={material}
              rows={6}
              onChange={(event) => setMaterial(event.target.value)}
            />
          </label>
          <button type="button" onClick={importMaterial}>
            {work.current_material ? "导入新版本" : "导入材料"}
          </button>
          {work.current_material ? (
            <p>
              当前第 {work.current_material} 版：
              {(() => {
                const counts = work.materials.find(
                  (item) => item.number === work.current_material,
                )?.counts;
                return counts
                  ? `${counts.volumes} 卷 ${counts.chapters} 章 ${counts.scenes} 场景 ${counts.segments} 段落组 ${counts.sentences} 句`
                  : "未知";
              })()}
            </p>
          ) : null}
          <label>
            受保护名称（人名、独有地名或情节词，用顿号分隔）
            <input
              value={terms}
              onChange={(event) => setTerms(event.target.value)}
            />
          </label>
          {work.suggested_terms.length ? (
            <p>
              可能的人名（需你确认后才生效）：
              {work.suggested_terms.map((term) => (
                <button
                  type="button"
                  key={term}
                  onClick={() =>
                    setTerms((current) =>
                      current ? `${current}、${term}` : term,
                    )
                  }
                >
                  {term}
                </button>
              ))}
            </p>
          ) : null}
          <button type="button" onClick={saveTerms}>
            保存受保护名称
          </button>
        </fieldset>
      ) : null}
      {work?.current_material ? (
        <fieldset disabled={busy} aria-label="按问题研究">
          <legend>按问题研究</legend>
          <label>
            问题
            <input
              value={question}
              placeholder="如：为什么读者会想翻下一章"
              onChange={(event) => setQuestion(event.target.value)}
            />
          </label>
          <label>
            从第几章
            <input
              inputMode="numeric"
              value={chapterFrom}
              onChange={(event) => setChapterFrom(event.target.value)}
            />
          </label>
          <label>
            到第几章
            <input
              inputMode="numeric"
              value={chapterTo}
              onChange={(event) => setChapterTo(event.target.value)}
            />
          </label>
          <label>
            关键词（可选）
            <input
              value={keywords}
              onChange={(event) => setKeywords(event.target.value)}
            />
          </label>
          <button type="button" onClick={createStudy} disabled={!profile}>
            按问题选材料
          </button>
          {studies.length ? (
            <label>
              已有研究
              <select
                value={study?.id ?? ""}
                onChange={(event) =>
                  setStudy(
                    studies.find((item) => item.id === event.target.value) ??
                      null,
                  )
                }
              >
                <option value="">选择研究</option>
                {studies.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.question}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
        </fieldset>
      ) : null}
      {study ? (
        <section aria-label="研究进度">
          <h5>{study.question}</h5>
          <p>
            状态：{STATUS_LABELS[study.status]}；已分析{" "}
            {study.progress.analyzed}/{study.progress.selected}（复用{" "}
            {study.progress.reused}），失败 {study.progress.failed}，待分析{" "}
            {study.progress.pending}
          </p>
          <p aria-label="覆盖范围">
            <strong>{study.coverage.label}</strong>（全书{" "}
            {study.coverage.book_segments} 段，未选入{" "}
            {study.coverage.not_selected_segments} 段）
          </p>
          <p aria-label="费用">
            费用：{study.cost.attempts} 次请求，上限{" "}
            {study.cost.currency
              ? `${study.cost.upper} ${study.cost.currency}`
              : "未定价"}
            {study.cost.unpriced_attempts
              ? `，${study.cost.unpriced_attempts} 次未定价`
              : ""}
            {study.cost.unsettled_attempts
              ? `，${study.cost.unsettled_attempts} 次待结算`
              : ""}
          </p>
          {study.last_error ? (
            <p role="alert">上次停止原因：{study.last_error}</p>
          ) : null}
          {stale ? (
            <button type="button" onClick={() => rebase(study)} disabled={busy}>
              材料已更新：只重算受影响段落
            </button>
          ) : null}
          {estimate ? (
            <p aria-label="发送前预估">
              剩余 {estimate.remaining_requests} 次请求；下一段
              {estimate.next
                ? `预估上限 ${estimate.next.estimated_cost_upper ?? "未定价"}，预算：${estimate.next.decision === "refused" ? "将被拒绝" : "允许"}`
                : "无"}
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
            onClick={() => refreshEstimate(study)}
            disabled={busy}
          >
            发送前预估
          </button>
          <button
            type="button"
            onClick={() => runBatch(study)}
            disabled={busy || !estimate || (cloud && !consent)}
          >
            继续分析下一批（最多 5 段）
          </button>
          <button type="button" onClick={() => pause(study)} disabled={busy}>
            暂停
          </button>
          {study.progress.failed ? (
            <button
              type="button"
              onClick={() => runBatch(study, true)}
              disabled={busy || (cloud && !consent)}
            >
              重试失败段落
            </button>
          ) : null}
          {study.missed.length ? (
            <details>
              <summary>漏读与待分析（{study.missed.length}）</summary>
              <ul>
                {study.missed.map((item) => (
                  <li key={item.segment_id}>
                    {item.label}：
                    {item.status === "failed"
                      ? `失败（${item.error ?? "未知"}）`
                      : "待分析"}
                  </li>
                ))}
              </ul>
            </details>
          ) : null}
          <section aria-label="全书汇总">
            <h5>汇总（{study.summary.book.label}）</h5>
            {Object.entries(study.summary.book.aspects).map(
              ([aspect, value]) => (
                <div key={aspect}>
                  <strong>
                    {aspect}：{value.count} 条，见第 {value.chapters.join("、")}{" "}
                    章
                  </strong>
                  <ul>
                    {value.items.map((item) => (
                      <li key={item.ref}>
                        {item.kind === "hypothesis" ? "[推测] " : ""}
                        {item.claim}
                        {item.evidence.map((evidence) => (
                          <button
                            type="button"
                            key={`${item.ref}-${evidence.key}`}
                            onClick={() => jump(evidence)}
                          >
                            {evidenceLabel(evidence)}
                          </button>
                        ))}
                      </li>
                    ))}
                  </ul>
                </div>
              ),
            )}
            <details>
              <summary>按章查看</summary>
              {study.summary.chapters.map((chapter) => (
                <p key={chapter.chapter_index}>
                  第{chapter.volume_index}卷 {chapter.chapter_title}：
                  {chapter.coverage}，{chapter.observations.length} 条结论
                </p>
              ))}
            </details>
          </section>
          {segment ? (
            <section aria-label="原文证据">
              <h5>{segment.view.label}</h5>
              <ol>
                {segment.view.sentences.map((sentence) => (
                  <li key={sentence.key}>
                    {sentence.key === segment.key ? (
                      <mark>{sentence.text}</mark>
                    ) : (
                      sentence.text
                    )}
                  </li>
                ))}
              </ol>
            </section>
          ) : null}
        </section>
      ) : null}
      <ReferenceMechanics
        projectId={projectId}
        profile={profile}
        works={works}
        {...(mechanicsClient ? { client: mechanicsClient } : {})}
      />
    </section>
  );
}
