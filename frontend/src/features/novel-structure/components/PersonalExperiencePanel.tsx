import { useState } from "react";
import {
  personalExperienceClient,
  type ApplicablePreview,
  type ExperienceConflict,
  type ExperienceException,
  type ExperienceExport,
  type ExperienceList,
  type ExperienceScope,
  type ExperienceSource,
  type ExperienceStance,
  type Effect,
  type ExperienceUses,
  type HomogeneityReport,
  type PersonalExperience,
  type PersonalExperienceClient,
} from "../api/personal-experiences";

function message(error: unknown): string {
  return error instanceof Error ? error.message : "操作失败，请稍后重试。";
}

const SCOPES: readonly { key: ExperienceScope; label: string }[] = [
  { key: "once", label: "一次(本章)" },
  { key: "character", label: "角色" },
  { key: "book", label: "本书" },
  { key: "genre", label: "题材" },
  { key: "cross_book", label: "跨书(只携带抽象描述)" },
];

function scopeNeedsValue(scope: ExperienceScope): boolean {
  return scope === "character" || scope === "genre";
}

function scopeValue(
  scope: ExperienceScope,
  value: string,
  chapterId: string,
): string {
  if (scope === "once") return chapterId;
  return scopeNeedsValue(scope) ? value.trim() : "";
}

function parseExceptions(text: string): ExperienceException[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const [head, ...rest] = line.split(/[:：]/u);
      const note = rest.join(":").trim();
      const chapter = head.startsWith("章节 ");
      return {
        kind: chapter ? ("chapter" as const) : ("character" as const),
        value: (chapter ? head.slice(3) : head.replace(/^角色 /u, "")).trim(),
        note,
      };
    });
}

function formatExceptions(items: readonly ExperienceException[]): string {
  return items
    .map(
      (rule) =>
        `${rule.kind === "chapter" ? "章节 " : ""}${rule.value}${rule.note ? `:${rule.note}` : ""}`,
    )
    .join("\n");
}

function ScopeFields({
  scope,
  value,
  stance,
  description,
  exceptions,
  onChange,
}: {
  readonly scope: ExperienceScope;
  readonly value: string;
  readonly stance: ExperienceStance;
  readonly description: string;
  readonly exceptions: string;
  readonly onChange: (patch: {
    scope?: ExperienceScope;
    value?: string;
    stance?: ExperienceStance;
    description?: string;
    exceptions?: string;
  }) => void;
}) {
  return (
    <>
      <label>
        范围
        <select
          value={scope}
          onChange={(event) =>
            onChange({ scope: event.target.value as ExperienceScope })
          }
        >
          {SCOPES.map((option) => (
            <option key={option.key} value={option.key}>
              {option.label}
            </option>
          ))}
        </select>
      </label>
      {scopeNeedsValue(scope) ? (
        <label>
          {scope === "character" ? "角色名" : "题材"}
          <input
            value={value}
            maxLength={60}
            onChange={(event) => onChange({ value: event.target.value })}
          />
        </label>
      ) : null}
      <label>
        方向
        <select
          value={stance}
          onChange={(event) =>
            onChange({ stance: event.target.value as ExperienceStance })
          }
        >
          <option value="prefer">遵循</option>
          <option value="avoid">避免</option>
        </select>
      </label>
      <label>
        抽象描述(不要写正文原句)
        <textarea
          value={description}
          maxLength={300}
          onChange={(event) => onChange({ description: event.target.value })}
        />
      </label>
      <label>
        例外(每行一条：角色名，或“章节 章节标识”，冒号后可写说明)
        <textarea
          value={exceptions}
          onChange={(event) => onChange({ exceptions: event.target.value })}
        />
      </label>
    </>
  );
}

interface Draft {
  scope: ExperienceScope;
  value: string;
  stance: ExperienceStance;
  description: string;
  exceptions: string;
}

function draftOf(item: PersonalExperience): Draft {
  const current = item.current;
  return {
    scope: current?.scope_kind ?? "book",
    value: current?.scope_kind === "once" ? "" : (current?.scope_value ?? ""),
    stance: current?.stance ?? "prefer",
    description: current?.description ?? "",
    exceptions: formatExceptions(current?.exceptions ?? []),
  };
}

function ExperienceRow({
  ratings,
  item,
  busy,
  onSave,
  onRollback,
  onToggle,
  onDelete,
}: {
  readonly ratings: ExperienceUses | null;
  readonly item: PersonalExperience;
  readonly busy: boolean;
  readonly onSave: (draft: Draft) => void;
  readonly onRollback: (number: number) => void;
  readonly onToggle: () => void;
  readonly onDelete: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Draft>(() => draftOf(item));
  const [confirmDelete, setConfirmDelete] = useState(false);
  const current = item.current;
  const deleted = item.status === "deleted";
  return (
    <li aria-label={`个人经验 ${current?.label ?? item.id}`}>
      <p>
        <strong>{current?.label ?? "(已删除)"}</strong> · {item.status_label} ·{" "}
        {item.origin} · 第{item.current_number}版 · 准备 {item.uses ?? 0} 次
      </p>
      {ratings &&
        !deleted &&
        effectSummary({
          ...ratings,
          items: ratings.items.filter((use) => use.experience_id === item.id),
        })}
      {current ? (
        <p>
          {current.stance_label} · {current.scope_label} · {current.description}
        </p>
      ) : null}
      {current?.exceptions.length ? (
        <ul aria-label="例外">
          {current.exceptions.map((rule) => (
            <li key={`${rule.kind}-${rule.value}`}>
              例外:{rule.kind === "chapter" ? "章节" : "角色"} {rule.value}
              {rule.note ? `(${rule.note})` : ""}
            </li>
          ))}
        </ul>
      ) : null}
      {deleted ? null : (
        <div role="group" aria-label="操作">
          <button
            type="button"
            disabled={busy}
            onClick={() => setEditing(!editing)}
          >
            {editing ? "收起修改" : "修改范围与例外"}
          </button>
          {item.status === "spent" ? null : (
            <button type="button" disabled={busy} onClick={onToggle}>
              {item.status === "active" ? "停用" : "重新启用"}
            </button>
          )}
          {item.carried_in ? (
            <small>跨书经验只能在所属作品删除</small>
          ) : confirmDelete ? (
            <>
              <button type="button" disabled={busy} onClick={onDelete}>
                确认删除(清除内容，仅留版本信息)
              </button>
              <button type="button" onClick={() => setConfirmDelete(false)}>
                取消
              </button>
            </>
          ) : (
            <button type="button" onClick={() => setConfirmDelete(true)}>
              删除
            </button>
          )}
        </div>
      )}
      {editing && !deleted ? (
        <form
          aria-label="修改个人经验"
          onSubmit={(event) => {
            event.preventDefault();
            onSave(draft);
          }}
        >
          <ScopeFields
            scope={draft.scope}
            value={draft.value}
            stance={draft.stance}
            description={draft.description}
            exceptions={draft.exceptions}
            onChange={(patch) => setDraft({ ...draft, ...patch })}
          />
          <button type="submit" disabled={busy}>
            保存为新版本
          </button>
        </form>
      ) : null}
      {item.versions.length > 1 ? (
        <ul aria-label="版本">
          {item.versions.map((version) => (
            <li key={version.number}>
              第{version.number}版
              {version.redacted
                ? "(内容已清除)"
                : ` · ${version.scope_label ?? ""} · ${version.description ?? ""}`}
              {!deleted &&
              !version.redacted &&
              version.number !== item.current_number ? (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => onRollback(version.number)}
                >
                  回滚到第{version.number}版
                </button>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}

function ConflictCard({
  conflict,
  busy,
  onKeep,
}: {
  readonly conflict: ExperienceConflict;
  readonly busy: boolean;
  readonly onKeep: (id: string) => void;
}) {
  return (
    <article aria-label={`冲突 ${conflict.level}`}>
      <p>{conflict.message}</p>
      {conflict.items.map((entry) => (
        <button
          key={entry.id}
          type="button"
          disabled={busy}
          onClick={() => onKeep(entry.id)}
        >
          保留「{entry.label}」({entry.stance_label} · {entry.scope_label})
        </button>
      ))}
    </article>
  );
}

const HINT_GROUPS: Readonly<Record<string, string>> = {
  repeated_phrases: "反复出现的说法",
  sentence_templates: "固定句式",
  chapter_endings: "章尾套路",
  voice_blends: "角色声音混同",
};

export function PersonalExperiencePanel({
  projectId,
  chapterId,
  client = personalExperienceClient,
}: {
  readonly projectId: string;
  readonly chapterId: string;
  readonly client?: PersonalExperienceClient;
}) {
  const [open, setOpen] = useState(false);
  const [list, setList] = useState<ExperienceList | null>(null);
  const [preview, setPreview] = useState<ApplicablePreview | null>(null);
  const [sources, setSources] = useState<readonly ExperienceSource[]>([]);
  const [uses, setUses] = useState<ExperienceUses | null>(null);
  const [report, setReport] = useState<HomogeneityReport | null>(null);
  const [exported, setExported] = useState<ExperienceExport | null>(null);
  const [source, setSource] = useState("");
  const [draft, setDraft] = useState<Draft>({
    scope: "book",
    value: "",
    stance: "prefer",
    description: "",
    exceptions: "",
  });
  const [genres, setGenres] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");

  const act = (action: () => Promise<void>): void => {
    setBusy(true);
    setError("");
    void action()
      .catch((failure: unknown) => setError(message(failure)))
      .finally(() => setBusy(false));
  };

  const reload = async () => {
    const [nextList, nextPreview, nextSources] = await Promise.all([
      client.list(projectId),
      client.applicable(projectId, chapterId),
      client.sources(projectId),
    ]);
    setList(nextList);
    setPreview(nextPreview);
    setSources(nextSources);
    setGenres(nextList.profile.genres.join("、"));
  };

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next && list === null) act(reload);
  };

  const changesOf = (value: Draft) => ({
    scope_kind: value.scope,
    scope_value: scopeValue(value.scope, value.value, chapterId),
    stance: value.stance,
    ...(value.description.trim()
      ? { description: value.description.trim() }
      : {}),
    exceptions: parseExceptions(value.exceptions),
  });

  const create = () =>
    act(async () => {
      const [kind, id] = source.split(":");
      if (!id) throw new Error("请先选择来源。");
      await client.create(projectId, {
        source_kind: kind as "author_edit" | "method",
        source_id: id,
        confirmed: true,
        ...changesOf(draft),
      });
      await reload();
      setStatus("已确认生效。之后的新请求按所选范围使用。");
    });

  const save = (item: PersonalExperience, value: Draft) =>
    act(async () => {
      await client.revise(projectId, item.id, {
        expected_version: item.version,
        ...changesOf(value),
      });
      await reload();
      setStatus("已保存为新版本。");
    });

  const rollback = (item: PersonalExperience, number: number) =>
    act(async () => {
      await client.rollback(projectId, item.id, {
        expected_version: item.version,
        to_number: number,
      });
      await reload();
      setStatus(`已回滚到第${number}版(另存为新版本)。`);
    });

  const toggleItem = (item: PersonalExperience) =>
    act(async () => {
      const enabling = item.status !== "active";
      await client.setEnabled(projectId, item.id, item.version, enabling);
      await reload();
      setStatus(enabling ? "已重新启用。" : "已停用，新请求不再使用。");
    });

  const remove = (item: PersonalExperience) =>
    act(async () => {
      await client.remove(projectId, item.id, item.version);
      await reload();
      setStatus("已删除，只保留版本编号、时间与校验值。");
    });

  const keep = (conflict: ExperienceConflict, id: string) =>
    act(async () => {
      if (!list) return;
      await client.resolve(projectId, {
        expected_version: list.profile.version,
        chapter_id: chapterId,
        conflict_key: conflict.key,
        keep_id: id,
      });
      await reload();
      setStatus("已记录你的取舍。");
    });

  const saveGenres = () =>
    act(async () => {
      if (!list) return;
      const names = genres
        .split(/[、,，\s]+/u)
        .map((name) => name.trim())
        .filter(Boolean);
      await client.saveGenres(projectId, list.profile.version, names);
      await reload();
      setStatus("已保存本书题材。");
    });

  return (
    <section aria-label="个人经验">
      <h4>
        <button type="button" aria-expanded={open} onClick={toggle}>
          我的个人经验(范围、例外与冲突)
        </button>
      </h4>
      {open ? (
        <div>
          <p>
            只有你确认的经验才会生效；事实边界与本次要求优先，局部例外优先于宽泛偏好，冲突不会自动裁决。跨书只携带抽象描述，不带原文。
          </p>
          {error ? <p role="alert">{error}</p> : null}
          {status ? <p role="status">{status}</p> : null}
          {list ? (
            <>
              <section aria-label="本书题材">
                <label>
                  本书题材(用于“题材”范围)
                  <input
                    value={genres}
                    onChange={(event) => setGenres(event.target.value)}
                  />
                </label>
                <button type="button" disabled={busy} onClick={saveGenres}>
                  保存题材
                </button>
              </section>
              <section aria-label="确认新的个人经验">
                <h5>让一条已确认的偏好或方法生效</h5>
                {sources.length === 0 ? (
                  <p>
                    暂无可用来源：先在“从我的改稿学习”确认候选偏好，或启用一条写作方法。
                  </p>
                ) : (
                  <form
                    aria-label="新建个人经验"
                    onSubmit={(event) => {
                      event.preventDefault();
                      create();
                    }}
                  >
                    <label>
                      来源
                      <select
                        value={source}
                        onChange={(event) => setSource(event.target.value)}
                      >
                        <option value="">请选择</option>
                        {sources.map((entry) => (
                          <option
                            key={`${entry.kind}:${entry.id}`}
                            value={`${entry.kind}:${entry.id}`}
                          >
                            {entry.label}
                          </option>
                        ))}
                      </select>
                    </label>
                    <ScopeFields
                      scope={draft.scope}
                      value={draft.value}
                      stance={draft.stance}
                      description={draft.description}
                      exceptions={draft.exceptions}
                      onChange={(patch) => setDraft({ ...draft, ...patch })}
                    />
                    <button type="submit" disabled={busy || !source}>
                      确认生效
                    </button>
                  </form>
                )}
              </section>
              {preview ? (
                <section aria-label="本章将使用">
                  <h5>本章新请求将使用</h5>
                  {preview.conflicts.map((conflict) => (
                    <ConflictCard
                      key={conflict.key}
                      conflict={conflict}
                      busy={busy}
                      onKeep={(id) => keep(conflict, id)}
                    />
                  ))}
                  {preview.included.length === 0 ? (
                    <p>本章不会带入个人经验。</p>
                  ) : (
                    <ul>
                      {preview.included.map((entry) => (
                        <li key={entry.id}>
                          {entry.label} · 第{entry.number}版 ·{" "}
                          {entry.stance_label} · {entry.scope_label}
                          {entry.notes.length
                            ? `(${entry.notes.join("；")})`
                            : ""}
                        </li>
                      ))}
                    </ul>
                  )}
                  {preview.excluded.length ? (
                    <ul aria-label="本章不使用">
                      {preview.excluded.map((entry) => (
                        <li key={entry.id}>
                          {entry.label}:{entry.excluded}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </section>
              ) : null}
              <section aria-label="个人经验列表">
                <h5>全部个人经验</h5>
                {list.items.length === 0 ? <p>还没有个人经验。</p> : null}
                <ul>
                  {list.items.map((item) => (
                    <ExperienceRow
                      ratings={uses}
                      key={`${item.id}-${item.version}`}
                      item={item}
                      busy={busy}
                      onSave={(value) => save(item, value)}
                      onRollback={(number) => rollback(item, number)}
                      onToggle={() => toggleItem(item)}
                      onDelete={() => remove(item)}
                    />
                  ))}
                </ul>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    act(async () =>
                      setExported(await client.exportAll(projectId)),
                    )
                  }
                >
                  导出个人经验
                </button>
                {exported ? (
                  <div aria-label="导出结果">
                    <p>
                      {exported.note}(共 {exported.items.length} 条)
                    </p>
                    <textarea
                      readOnly
                      aria-label="导出内容"
                      value={JSON.stringify(exported, null, 2)}
                    />
                  </div>
                ) : null}
              </section>
              <section aria-label="使用记录">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    act(async () => setUses(await client.uses(projectId)))
                  }
                >
                  查看使用记录
                </button>
                {uses ? (
                  <>
                    <p>
                      共 {uses.total} 条(准备请求时记录，准备后未发送也会计入)
                    </p>
                    <p>
                      请按实际使用情况反馈。反馈按偏好版本汇总，修改或停用仍须你决定。
                    </p>
                    <p>按版本整理的反馈显示在上方对应的个人经验下。</p>
                    <ul>
                      {uses.items.map((use) => (
                        <li key={use.id}>
                          {use.label} · 第{use.version_number}版 · 章节{" "}
                          {use.chapter_id} · {use.created_at}
                          <form
                            key={uses.profile_version}
                            onSubmit={(e) => {
                              e.preventDefault();
                              const form = new FormData(e.currentTarget);
                              const effect = {
                                outcome: form.get(
                                  "effect",
                                ) as Effect["outcome"],
                                reason: form.get("reason") as Effect["reason"],
                              };
                              act(async () => {
                                setUses(
                                  await client.feedback(
                                    projectId,
                                    use.id,
                                    uses.profile_version ?? 0,
                                    effect,
                                  ),
                                );
                                await reload();
                              });
                            }}
                          >
                            <label>
                              应用结果
                              <select
                                name="effect"
                                defaultValue={use.feedback?.outcome ?? "clear"}
                              >
                                <option value="clear">未评价 / 撤回</option>
                                <option value="unused">未实际使用</option>
                                <option value="helpful">有帮助</option>
                                <option value="neutral">无明显变化</option>
                                <option value="harmful">适得其反</option>
                              </select>
                            </label>
                            <label>
                              影响方面
                              <select
                                name="reason"
                                defaultValue={use.feedback?.reason ?? "other"}
                              >
                                {Object.entries(aspects).map(([k, v]) => (
                                  <option key={k} value={k}>
                                    {v}
                                  </option>
                                ))}
                              </select>
                            </label>
                            <button disabled={busy}>保存反馈</button>
                          </form>
                        </li>
                      ))}
                    </ul>
                  </>
                ) : null}
              </section>
              <section aria-label="同质化提示">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() =>
                    act(async () =>
                      setReport(await client.homogeneity(projectId)),
                    )
                  }
                >
                  检查同质化
                </button>
                {report ? (
                  <>
                    <p>
                      {report.note}(已统计 {report.chapters} 章，提示{" "}
                      {report.total} 条)
                    </p>
                    {Object.entries(report.hints).map(([group, hints]) =>
                      hints.length ? (
                        <div key={group}>
                          <h6>{HINT_GROUPS[group] ?? group}</h6>
                          <ul>
                            {hints.map((hint, index) => (
                              <li key={index}>
                                {hint.phrase ? `「${hint.phrase}」 ` : ""}
                                {hint.message}
                              </li>
                            ))}
                          </ul>
                        </div>
                      ) : null,
                    )}
                  </>
                ) : null}
              </section>
            </>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

const aspects = {
  voice: "文风",
  pacing: "节奏",
  character: "人物",
  plot: "剧情",
  repetition: "重复",
  other: "其他",
};
function effectSummary(uses: ExperienceUses) {
  const groups = new Map<
    string,
    {
      title: string;
      helpful: number;
      neutral: number;
      harmful: number;
      unused: number;
      issues: Set<string>;
    }
  >();
  for (const use of uses.items) {
    const vote = use.feedback;
    if (!vote || vote.outcome === "clear") continue;
    const id = use.experience_id + "@" + use.version_number;
    const g = groups.get(id) ?? {
      title: use.label + " · 第" + use.version_number + "版",
      helpful: 0,
      neutral: 0,
      harmful: 0,
      unused: 0,
      issues: new Set<string>(),
    };
    g[vote.outcome]++;
    if (vote.outcome === "harmful") g.issues.add(aspects[vote.reason]);
    groups.set(id, g);
  }
  return Array.from(groups, ([id, g]) => (
    <p key={id}>
      {g.title} · 实际使用 {g.helpful + g.neutral + g.harmful} 次，有帮助{" "}
      {g.helpful}，无明显变化 {g.neutral}，反效果 {g.harmful}，未使用 {g.unused}
      。
      {g.harmful > 0 &&
        "建议复核" +
          Array.from(g.issues).join("、") +
          "，可在偏好中调整范围或停用。"}
    </p>
  ));
}
