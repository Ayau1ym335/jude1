"use client";

// One section of the configuration draft (TSK-CFG-01-U). Shown as NOT_SET or with its value,
// and whether it differs from the active version. Editing a NOT_SET section starts from empty
// fields (no value is proposed); a section is sent only when every field is filled in, and the
// server's verdict on the whole document is shown on the fields it names.
import { useState } from "react";

import type { ErrorResponse } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { GateList } from "../uix/GateList";
import type { Answer, Draft } from "./config";
import { FieldEditor } from "./FieldEditor";
import { placeLabel, sectionLabel } from "./labels";
import {
  NOT_SET,
  blank,
  build,
  fromValue,
  typedBranch,
  type Edit,
  type Problem,
  type Schema,
} from "./schemaForm";

const REASON: Record<Problem["reason"], MessageKey> = {
  missing: "cfg.problem.missing",
  number: "cfg.problem.number",
  integer: "cfg.problem.integer",
};

type Props = {
  name: string;
  schema: Schema;
  value: unknown;
  changed: boolean;
  /** Sections owned by another screen are shown, not edited here. */
  readOnlyNote?: MessageKey;
  onSave: (value: unknown) => Promise<Answer<Draft>>;
  onReload: () => void;
};

export function SectionEditor({
  name,
  schema,
  value,
  changed,
  readOnlyNote,
  onSave,
  onReload,
}: Props) {
  const typed = typedBranch(schema);
  const root = `/sections/${name}`;
  const [edit, setEdit] = useState<Edit | null>(null);
  const [problems, setProblems] = useState<Problem[]>([]);
  const [refused, setRefused] = useState<ErrorResponse | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [busy, setBusy] = useState(false);
  const isSet = value !== NOT_SET;
  const refusedPointers = refused?.gates.map((g) => g.detail).filter((d): d is string => !!d) ?? [];
  const marked = (pointer: string) =>
    problems.some((p) => p.pointer === pointer) || refusedPointers.includes(pointer);

  function open() {
    setEdit(isSet ? fromValue(typed, value) : blank(typed));
    setProblems([]);
    setRefused(null);
    setUnavailable(false);
  }

  async function send(next: unknown) {
    if (busy) return;
    setBusy(true);
    setRefused(null);
    setUnavailable(false);
    const answer = await onSave(next);
    setBusy(false);
    if (answer.kind === "ok") {
      setEdit(null);
      setProblems([]);
    } else if (answer.kind === "refused") {
      setRefused(answer.error);
    } else {
      setUnavailable(true);
    }
  }

  function save() {
    if (edit === null) return;
    const built = build(typed, edit, root);
    if (!built.ok) {
      setProblems(built.problems);
      return;
    }
    setProblems([]);
    void send(built.value);
  }

  return (
    <section aria-labelledby={`cfg-title-${name}`} data-section={name} data-set={isSet}>
      <h2 id={`cfg-title-${name}`}>{sectionLabel(name)}</h2>
      <p>
        {t(isSet ? "cfg.state.set" : "cfg.state.notSet")}
        {changed && <> · {t("cfg.state.changed")}</>}
      </p>
      {isSet && edit === null && <code>{JSON.stringify(value)}</code>}
      {readOnlyNote !== undefined ? (
        <p>{t(readOnlyNote)}</p>
      ) : edit === null ? (
        <div>
          <button type="button" onClick={open}>
            {t(isSet ? "cfg.edit" : "cfg.fill")}
          </button>{" "}
          {isSet && (
            <button type="button" onClick={() => void send(NOT_SET)} disabled={busy}>
              {t("cfg.unset")}
            </button>
          )}
        </div>
      ) : (
        <div>
          <FieldEditor
            schema={typed}
            edit={edit}
            onChange={setEdit}
            pointer={root}
            label={sectionLabel(name)}
            marked={marked}
          />
          {problems.length > 0 && (
            <ul role="alert" aria-label={t("cfg.problems")}>
              {problems.map((p) => (
                <li key={p.pointer} data-problem={p.pointer}>
                  {placeLabel(p.pointer)}: {t(REASON[p.reason])}
                </li>
              ))}
            </ul>
          )}
          <button type="button" onClick={save} disabled={busy}>
            {busy ? t("cfg.saving") : t("cfg.save")}
          </button>{" "}
          <button type="button" onClick={() => setEdit(null)} disabled={busy}>
            {t("cfg.cancel")}
          </button>
        </div>
      )}
      {refused !== null && (
        <>
          <GateList error={refused} />
          {refusedPointers.length > 0 && (
            <ul aria-label={t("cfg.refusedPlaces")}>
              {refusedPointers.map((p) => (
                <li key={p} data-refused={p}>
                  {placeLabel(p)}
                </li>
              ))}
            </ul>
          )}
          {refused.error === "VERSION_CONFLICT" && (
            <button type="button" onClick={onReload}>
              {t("cfg.reload")}
            </button>
          )}
        </>
      )}
      {unavailable && <p role="alert">{t("cfg.unavailable")}</p>}
    </section>
  );
}
