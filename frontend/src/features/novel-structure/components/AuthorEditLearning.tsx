import { useState } from "react";
import {
  authorEditClient,
  type AuthorEdit,
  type AuthorEditClient,
  type AuthorEditList,
  type EditCategory,
  type PreferenceDecision,
  type PreferenceSuggestion,
  type SuggestionExample,
  type SuggestionState,
} from "../api/author-edits";

function message(error: unknown): string {
  return error instanceof Error ? error.message : "操作失败，请稍后重试。";
}

function newKey(): string {
  return `p305-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

function Example({ item }: { readonly item: SuggestionExample }) {
  return (
    <li>
      <span>
        {item.scene}
        {item.character ? ` · ${item.character}` : ""}
      </span>{" "}
      <del>{item.before || "(无)"}</del> → <ins>{item.after || "(删去)"}</ins>
      {item.why ? <small> ({item.why})</small> : null}
    </li>
  );
}

function EditRow({
  edit,
  categories,
  busy,
  onClassify,
}: {
  readonly edit: AuthorEdit;
  readonly categories: AuthorEditList["categories"];
  readonly busy: boolean;
  readonly onClassify: (category: EditCategory, character: string) => void;
}) {
  const [character, setCharacter] = useState(edit.character.name ?? "");
  return (
    <li aria-label={`改稿记录 ${edit.id}`}>
      {edit.mode && (
        <small>
          {edit.mode === "external"
            ? "外部候选"
            : edit.mode === "rewrite"
              ? "选区改写"
              : edit.mode === "continue"
                ? "逐段续写"
                : edit.mode === "unit"
                  ? "行动单元"
                  : "整章候选"}
        </small>
      )}
      <p>
        {edit.scene.label} · 第{edit.location.segment_index + 1}段 · 人物:
        {edit.character.name ?? "未关联"}
      </p>
      <ul>
        {edit.hunks.slice(0, 3).map((hunk, index) => (
          <li key={index}>
            <del>{hunk.before || "(无)"}</del> →{" "}
            <ins>{hunk.after || "(删去)"}</ins>
          </li>
        ))}
      </ul>
      {edit.hunk_count > 3 ? (
        <small>另有 {edit.hunk_count - 3} 处改动</small>
      ) : null}
      <p>
        作者分类:<strong>{edit.category_label}</strong>
        {edit.explained ? null : (
          <span>
            {" "}
            (仅提议:{edit.proposal.label}。{edit.proposal.reason})
          </span>
        )}
      </p>
      {edit.style_exclusion ? <p>{edit.style_exclusion}</p> : null}
      <label>
        关联人物
        <input
          value={character}
          maxLength={60}
          onChange={(event) => setCharacter(event.target.value)}
        />
      </label>
      <div role="group" aria-label="选择分类">
        {categories.map((option) => (
          <button
            key={option.key}
            type="button"
            disabled={busy}
            aria-pressed={edit.category === option.key}
            onClick={() => onClassify(option.key, character)}
          >
            {option.label}
          </button>
        ))}
      </div>
    </li>
  );
}

export function AuthorEditLearning({
  projectId,
  client = authorEditClient,
  makeKey = newKey,
}: {
  readonly projectId: string;
  readonly client?: AuthorEditClient;
  readonly makeKey?: () => string;
}) {
  const [open, setOpen] = useState(false);
  const [edits, setEdits] = useState<AuthorEditList | null>(null);
  const [state, setState] = useState<SuggestionState | null>(null);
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
    const [list, suggestions] = await Promise.all([
      client.list(projectId),
      client.suggestions(projectId),
    ]);
    setEdits(list);
    setState(suggestions);
  };

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next) act(reload);
  };

  const classify = (
    edit: AuthorEdit,
    category: EditCategory,
    character: string,
  ) =>
    act(async () => {
      await client.classify(projectId, edit.id, {
        expected_version: edit.version,
        category,
        character_name: character.trim() || null,
      });
      await reload();
      setStatus("已记录作者分类。");
    });

  const decide = (
    item: PreferenceSuggestion,
    decision: "confirm" | "dismiss",
  ) =>
    act(async () => {
      await client.decide(projectId, {
        pattern: item.pattern,
        scope_kind: item.scope_kind,
        scope_value: item.scope_value,
        decision,
        evidence_fingerprint: item.fingerprint,
        idempotency_key: makeKey(),
      });
      await reload();
      setStatus(
        decision === "confirm"
          ? "已记为候选偏好(尚未生效)。"
          : "已拒绝，同一建议不再提示。",
      );
    });

  const revoke = (item: PreferenceDecision) =>
    act(async () => {
      await client.revoke(projectId, item.id, item.version);
      await reload();
      setStatus(item.status === "confirmed" ? "已撤销确认。" : "已撤销拒绝。");
    });

  return (
    <section aria-label="从作者修改学习">
      <h4>
        <button type="button" aria-expanded={open} onClick={toggle}>
          从我的改稿学习
        </button>
      </h4>
      {open ? (
        <div>
          <p>
            只记录你采用时改过的候选段。分类由你决定，未说明时只显示本地提议；偏好只是建议，确认后也不会自动生效。
          </p>
          {error ? <p role="alert">{error}</p> : null}
          {status ? <p role="status">{status}</p> : null}
          {state ? (
            <section aria-label="可复用偏好建议">
              <h5>可复用偏好建议(至少 {state.min_scenes} 个独立场景)</h5>
              {state.suggestions.length === 0 ? <p>暂无建议。</p> : null}
              {state.suggestions.map((item) => (
                <article
                  key={`${item.pattern}-${item.scope_kind}-${item.scope_value}`}
                  aria-label={`建议 ${item.label}`}
                >
                  <p>
                    <strong>{item.label}</strong> · {item.scope_label} ·{" "}
                    {item.category_label}
                  </p>
                  <p>{item.reason}</p>
                  {item.notes.map((note) => (
                    <p key={note}>{note}</p>
                  ))}
                  <p>支持例({item.support_scenes} 个场景)</p>
                  <ul>
                    {item.support.map((example) => (
                      <Example key={example.record_id} item={example} />
                    ))}
                  </ul>
                  <p>反证({item.counter.length})</p>
                  <ul>
                    {item.counter.map((example) => (
                      <Example key={example.record_id} item={example} />
                    ))}
                  </ul>
                  <p>例外({item.exceptions.length})</p>
                  <ul>
                    {item.exceptions.map((example) => (
                      <Example key={example.record_id} item={example} />
                    ))}
                  </ul>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => decide(item, "confirm")}
                  >
                    确认为候选偏好
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => decide(item, "dismiss")}
                  >
                    不采纳，不再提示
                  </button>
                </article>
              ))}
              {[...state.candidate_preferences, ...state.dismissed].length ? (
                <ul aria-label="我的决定">
                  {[...state.candidate_preferences, ...state.dismissed].map(
                    (item) => (
                      <li key={item.id}>
                        {item.label} · {item.scope_label} · {item.status_label}{" "}
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => revoke(item)}
                        >
                          {item.status === "confirmed"
                            ? "撤销确认"
                            : "撤销拒绝"}
                        </button>
                      </li>
                    ),
                  )}
                </ul>
              ) : null}
            </section>
          ) : null}
          {edits ? (
            <section aria-label="改稿记录">
              <h5>
                改稿记录(共 {edits.total} 条，未说明 {edits.unexplained} 条)
              </h5>
              <ul>
                {edits.items.map((edit) => (
                  <EditRow
                    key={`${edit.id}-${edit.version}`}
                    edit={edit}
                    categories={edits.categories}
                    busy={busy}
                    onClassify={(category, character) =>
                      classify(edit, category, character)
                    }
                  />
                ))}
              </ul>
            </section>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
