import { useState } from "react";
import type { ModelProfile } from "../api/ai-workflow";
import {
  CHOICE_LABELS,
  STATUS_LABELS,
  transferTrialClient,
  type TransferTrial,
  type TransferTrialClient,
  type TrialMode,
  type TrialPurpose,
  type ValidationReport,
  type VerdictChoice,
} from "../api/method-transfer-trials";
import {
  transferableMethodClient,
  type TransferableMethod,
  type TransferableMethodClient,
} from "../api/transferable-methods";
import type { ChapterPlan } from "../api/writing-preparation";

function message(error: unknown): string {
  return error instanceof Error ? error.message : "操作失败，请稍后重试。";
}

function splitFeatures(text: string): string[] {
  return text
    .split(/[,，、\n]/u)
    .map((item) => item.trim())
    .filter(Boolean);
}

function refreshUsage() {
  window.dispatchEvent(new Event("aiwebnovel:usage-changed"));
}

const CHOICES: readonly VerdictChoice[] = [
  "A",
  "B",
  "tie",
  "both_bad",
  "cannot_judge",
];

interface Judging {
  readonly choice: VerdictChoice | "";
  readonly reason: string;
  readonly quoteA: string;
  readonly quoteB: string;
}
const emptyJudging: Judging = {
  choice: "",
  reason: "",
  quoteA: "",
  quoteB: "",
};

/**
 * P3-04: blind trials of a confirmed transferable method on scenes that did not
 * produce it. Same plan, characters, model and budget; only the method changes.
 */
export function MethodTransferTrials({
  projectId,
  chapterId,
  manuscriptRevision,
  plan,
  profile,
  methods = transferableMethodClient,
  client = transferTrialClient,
}: {
  readonly projectId: string;
  readonly chapterId: string;
  readonly manuscriptRevision: string | undefined;
  readonly plan: ChapterPlan | null;
  readonly profile: ModelProfile | undefined;
  readonly methods?: Pick<TransferableMethodClient, "list">;
  readonly client?: TransferTrialClient;
}) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<readonly TransferableMethod[]>([]);
  const [method, setMethod] = useState<TransferableMethod | null>(null);
  const [trials, setTrials] = useState<readonly TransferTrial[]>([]);
  const [report, setReport] = useState<ValidationReport | null>(null);
  const [mode, setMode] = useState<TrialMode>("presence");
  const [layer, setLayer] = useState<"drafting" | "planning" | "review">(
    "drafting",
  );
  const [purpose, setPurpose] = useState<TrialPurpose>("transfer");
  const [withVersion, setWithVersion] = useState("");
  const [withoutVersion, setWithoutVersion] = useState("");
  const [sceneId, setSceneId] = useState("");
  const [goal, setGoal] = useState("");
  const [genre, setGenre] = useState("");
  const [sourceGenre, setSourceGenre] = useState("");
  const [features, setFeatures] = useState("");
  const [consent, setConsent] = useState(false);
  const [judging, setJudging] = useState<Record<string, Judging>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const act = (action: () => Promise<void>) => {
    setBusy(true);
    setError("");
    void action()
      .catch((failure: unknown) => setError(message(failure)))
      .finally(() => setBusy(false));
  };

  const load = async (target: TransferableMethod) => {
    const [list, summary] = await Promise.all([
      client.list(projectId, target.id),
      client.report(projectId, target.id),
    ]);
    setTrials(list);
    setReport(summary);
  };

  const show = () => {
    setOpen(true);
    act(async () => {
      setItems((await methods.list(projectId)).filter((m) => m.usable));
    });
  };

  const choose = (target: TransferableMethod) => {
    setMethod(target);
    setWithVersion(target.current?.id ?? "");
    setWithoutVersion("");
    act(() => load(target));
  };

  const replace = (updated: TransferTrial) =>
    setTrials((current) =>
      current.map((item) => (item.id === updated.id ? updated : item)),
    );

  const canPrepare =
    method !== null &&
    plan !== null &&
    manuscriptRevision !== undefined &&
    profile !== undefined &&
    sceneId !== "" &&
    withVersion !== "" &&
    (mode === "presence" || withoutVersion !== "") &&
    goal.trim().length >= 2 &&
    genre.trim() !== "" &&
    sourceGenre.trim() !== "";

  const prepare = () =>
    act(async () => {
      if (
        !method ||
        !plan ||
        manuscriptRevision === undefined ||
        profile === undefined
      )
        return;
      await client.prepare(projectId, method.id, {
        chapter_id: chapterId,
        manuscript_revision_id: manuscriptRevision,
        plan_revision_id: plan.revision_id,
        scene_id: sceneId,
        profile_id: profile.id,
        mode,
        with_version_id: withVersion,
        without_version_id: mode === "versions" ? withoutVersion : null,
        ...(layer === "drafting" ? {} : { layer }),
        purpose,
        goal: goal.trim(),
        genre: genre.trim(),
        source_genre: sourceGenre.trim(),
        features: splitFeatures(features),
      });
      await load(method);
    });

  const send = (trial: TransferTrial, slot: "A" | "B") =>
    act(async () => {
      await client.estimate(projectId, trial.id, slot);
      try {
        replace(
          await client.send(projectId, trial.id, slot, trial.version, consent),
        );
      } finally {
        refreshUsage();
        if (method) await load(method);
      }
    });

  const judge = (trial: TransferTrial) =>
    act(async () => {
      const value = judging[trial.id] ?? emptyJudging;
      if (!value.choice || !method) return;
      const evidence = [
        ...(value.quoteA.trim()
          ? [{ slot: "A" as const, quote: value.quoteA.trim() }]
          : []),
        ...(value.quoteB.trim()
          ? [{ slot: "B" as const, quote: value.quoteB.trim() }]
          : []),
      ];
      await client.verdict(projectId, trial.id, {
        expected_version: trial.version,
        choice: value.choice,
        reason: value.reason.trim(),
        evidence,
      });
      await load(method);
    });

  const abstain = (trial: TransferTrial) =>
    act(async () => {
      if (!method) return;
      await client.abstain(projectId, trial.id, trial.version, "");
      await load(method);
    });

  const reveal = (trial: TransferTrial) =>
    act(async () => {
      if (!method) return;
      await client.unblind(projectId, trial.id, trial.version);
      await load(method);
    });

  const edit = (trial: string, change: Partial<Judging>) =>
    setJudging((current) => ({
      ...current,
      [trial]: { ...(current[trial] ?? emptyJudging), ...change },
    }));

  if (!open)
    return (
      <section className="reference-section" aria-label="方法验证">
        <h3>在未参与提炼的场景上验证方法</h3>
        <button type="button" onClick={show}>
          展开方法验证
        </button>
      </section>
    );

  return (
    <section className="reference-section" aria-label="方法验证">
      <h3>在未参与提炼的场景上验证方法</h3>
      <p>
        同一规划、人物、模型与预算，只改变一项方法；场景不能含有该方法的来源原句。
        盲评顺序随机，判定后才揭晓哪一版用了方法。一次胜出不会改变方法。
      </p>
      {error ? <p role="alert">{error}</p> : null}
      {items.length === 0 ? (
        <p>还没有已确认且启用的可迁移方法。</p>
      ) : (
        <ul aria-label="可验证的方法">
          {items.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                disabled={busy}
                aria-pressed={method?.id === item.id}
                onClick={() => choose(item)}
              >
                {item.current?.fields.name ?? "(未命名)"}（第
                {item.current_number}版）
              </button>
            </li>
          ))}
        </ul>
      )}
      {method && report ? (
        <div role="group" aria-label="验证报告">
          <h4>验证报告</h4>
          {report.versions.map((version) => (
            <div key={version.version_id + version.layer}>
              <p>
                {version.layer === "planning"
                  ? "情节规划"
                  : version.layer === "review"
                    ? "正文审稿"
                    : "主笔起草"}{" "}
                · 第{version.number}版：<strong>{version.label}</strong>
                （共 {version.trials} 次试验）
              </p>
              {version.gaps.length ? (
                <ul aria-label={`第${version.number}版尚缺`}>
                  {version.gaps.map((gap) => (
                    <li key={gap}>{gap}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          ))}
          <p>{report.versions[0]?.rules.text}</p>
          <p>{report.note}</p>
          {report.total_cost ? (
            <p>
              已计费用上限：{report.total_cost.upper}{" "}
              {report.total_cost.currency ?? "（未定价）"}，
              {report.total_cost.attempts} 次请求
            </p>
          ) : null}
        </div>
      ) : null}
      {method ? (
        <div role="group" aria-label="新建试验">
          <h4>新建试验</h4>
          {plan === null ? <p>请先保存本章规划，试验会冻结它。</p> : null}
          <label>
            对照方式
            <select
              value={mode}
              onChange={(event) => setMode(event.target.value as TrialMode)}
            >
              <option value="presence">有/无该方法</option>
              <option value="versions">同一方法的两版</option>
            </select>
          </label>
          <label>
            {mode === "versions" ? "新版" : "方法版本"}
            <select
              value={withVersion}
              onChange={(event) => setWithVersion(event.target.value)}
            >
              {method.versions.map((version) => (
                <option key={version.id} value={version.id}>
                  第{version.number}版
                </option>
              ))}
            </select>
          </label>
          {mode === "versions" ? (
            <label>
              对照版
              <select
                value={withoutVersion}
                onChange={(event) => setWithoutVersion(event.target.value)}
              >
                <option value="">请选择</option>
                {method.versions
                  .filter((version) => version.id !== withVersion)
                  .map((version) => (
                    <option key={version.id} value={version.id}>
                      第{version.number}版
                    </option>
                  ))}
              </select>
            </label>
          ) : null}
          <label>
            试验岗位
            <select
              value={layer}
              onChange={(e) => setLayer(e.target.value as typeof layer)}
            >
              <option value="drafting">主笔起草</option>
              <option value="planning">情节规划</option>
              <option value="review">正文审稿</option>
            </select>
          </label>
          <p>
            {layer === "planning"
              ? "比较行动选择、代价和后续影响"
              : layer === "review"
                ? "比较原文证据、问题判断和返修建议，须已有正文"
                : "比较同场景下的正文表现"}
            。请选择适用于该岗位的方法版本。
          </p>
          <label>
            试验目的
            <select
              value={purpose}
              onChange={(event) =>
                setPurpose(event.target.value as TrialPurpose)
              }
            >
              <option value="transfer">换场景验证（须满足前提）</option>
              <option value="counterexample">
                不适用反例（须触发禁用条件）
              </option>
            </select>
          </label>
          <label>
            场景
            <select
              value={sceneId}
              onChange={(event) => setSceneId(event.target.value)}
            >
              <option value="">请选择</option>
              {(plan?.scenes ?? []).map((scene) => (
                <option key={scene.id} value={scene.id}>
                  {scene.title}
                </option>
              ))}
            </select>
          </label>
          <label>
            效果目标
            <input
              value={goal}
              onChange={(event) => setGoal(event.target.value)}
            />
          </label>
          <label>
            本场景题材
            <input
              value={genre}
              onChange={(event) => setGenre(event.target.value)}
            />
          </label>
          <label>
            方法来源题材
            <input
              value={sourceGenre}
              onChange={(event) => setSourceGenre(event.target.value)}
            />
          </label>
          <label>
            本场景情境（关键词，逗号分隔）
            <input
              value={features}
              onChange={(event) => setFeatures(event.target.value)}
            />
          </label>
          <button
            type="button"
            disabled={busy || !canPrepare}
            onClick={prepare}
          >
            冻结基线并创建试验
          </button>
        </div>
      ) : null}
      {method ? (
        <div role="group" aria-label="试验记录">
          <h4>试验记录（失败、弃权与已揭晓的都保留）</h4>
          {profile?.kind === "cloud" ? (
            <label>
              <input
                type="checkbox"
                checked={consent}
                onChange={(event) => setConsent(event.target.checked)}
              />
              同意把本试验资料发送到云端模型
            </label>
          ) : null}
          {trials.length === 0 ? <p>还没有试验。</p> : null}
          {trials.map((trial) => {
            const value = judging[trial.id] ?? emptyJudging;
            const info = trial.transfer;
            const waiting = info.status === "awaiting_verdict";
            return (
              <article key={trial.id} aria-label={`试验 ${trial.id}`}>
                <p>
                  {info.layer === "planning"
                    ? "情节规划"
                    : info.layer === "review"
                      ? "正文审稿"
                      : "主笔起草"}{" "}
                  ·{" "}
                  {info.purpose === "counterexample"
                    ? "不适用反例"
                    : "换场景验证"}
                  ·{info.genre}
                  {info.genre_changed ? "（换题材）" : ""}·目标：{info.goal}·
                  <strong>{STATUS_LABELS[info.status]}</strong>
                </p>
                {(["A", "B"] as const).map((slot) => {
                  const side = slot === "A" ? trial.a : trial.b;
                  return (
                    <div key={slot}>
                      <h5>候选 {slot}</h5>
                      {side.text ? <p>{side.text}</p> : null}
                      {side.status === "ready" && info.status === "pending" ? (
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => send(trial, slot)}
                        >
                          预估并发送 {slot}
                        </button>
                      ) : null}
                      {side.status === "failed" ? (
                        <p>请求失败：{side.error}</p>
                      ) : null}
                    </div>
                  );
                })}
                {waiting ? (
                  <div role="group" aria-label="盲评判定">
                    {CHOICES.map((choice) => (
                      <label key={choice}>
                        <input
                          type="radio"
                          name={`choice-${trial.id}`}
                          checked={value.choice === choice}
                          onChange={() => edit(trial.id, { choice })}
                        />
                        {CHOICE_LABELS[choice]}
                      </label>
                    ))}
                    <label>
                      判定理由
                      <input
                        value={value.reason}
                        onChange={(event) =>
                          edit(trial.id, { reason: event.target.value })
                        }
                      />
                    </label>
                    <label>
                      A 原文依据
                      <input
                        value={value.quoteA}
                        onChange={(event) =>
                          edit(trial.id, { quoteA: event.target.value })
                        }
                      />
                    </label>
                    <label>
                      B 原文依据
                      <input
                        value={value.quoteB}
                        onChange={(event) =>
                          edit(trial.id, { quoteB: event.target.value })
                        }
                      />
                    </label>
                    <button
                      type="button"
                      disabled={
                        busy ||
                        !value.choice ||
                        !value.reason.trim() ||
                        (value.choice !== "cannot_judge" &&
                          !value.quoteA.trim() &&
                          !value.quoteB.trim())
                      }
                      onClick={() => judge(trial)}
                    >
                      记录判定
                    </button>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => reveal(trial)}
                    >
                      不判定，直接揭晓
                    </button>
                  </div>
                ) : null}
                {info.status === "pending" ||
                info.status === "failed" ||
                waiting ? (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => abstain(trial)}
                  >
                    弃权
                  </button>
                ) : null}
                {info.verdict ? (
                  <p>
                    判定：{CHOICE_LABELS[info.verdict.choice]}（
                    {info.verdict.outcome_label}）· 理由：{info.verdict.reason}·{" "}
                    {info.verdict.at}
                  </p>
                ) : null}
                {info.a_uses_rule !== undefined ? (
                  <p>
                    揭晓：候选 {info.a_uses_rule ? "A" : "B"}{" "}
                    {info.mode === "versions"
                      ? `用第${info.with_number}版`
                      : "用了方法"}
                  </p>
                ) : null}
                {trial.cost ? (
                  <p>
                    费用上限：{trial.cost.upper}{" "}
                    {trial.cost.currency ?? "（未定价）"}
                  </p>
                ) : null}
              </article>
            );
          })}
        </div>
      ) : null}
    </section>
  );
}
