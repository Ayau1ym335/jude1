"use client";

// FN-CFG-01 configuration draft (TSK-CFG-01-U; FR-140, DATA-02, DATA-07, FR-054, DATA-22,
// NFR-09; INV-12, DEC-029). The technician enters the clinic's own values, one section at a
// time. A new installation's draft has every section NOT_SET and the screen never proposes a
// value. The draft takes effect only when it is published (FN-CFG-02, TSK-CFG-02-U, below the
// sections).
import { useCallback, useEffect, useRef, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { GateList } from "../uix/GateList";
import {
  createDraft,
  fetchDraft,
  fetchSchema,
  saveSection,
  type Answer,
  type DocumentSchema,
  type Draft,
  type Published,
} from "./config";
import { PublishDraft, PublishedVersion } from "./PublishDraft";
import { NOT_SET } from "./schemaForm";
import { FLAG, RECORDS, RealDataPanel } from "./RealDataPanel";
import { SectionEditor } from "./SectionEditor";

type Loaded = { schema: DocumentSchema; draft: Draft | null };

export function ConfigDraft({ client }: { client: JudeClient }) {
  const [loaded, setLoaded] = useState<Answer<Loaded> | null>(null);
  const keys = useRef(new Map<string, string>()); // one key per intended change, kept on retry
  const [published, setPublished] = useState<Published | null>(null);

  const load = useCallback(async () => {
    const [schema, draft] = await Promise.all([fetchSchema(client), fetchDraft(client)]);
    if (schema.kind !== "ok") return schema;
    if (draft.kind !== "ok") return draft;
    return { kind: "ok" as const, value: { schema: schema.value, draft: draft.value } };
  }, [client]);

  useEffect(() => {
    let live = true;
    void load().then((answer) => {
      if (live) setLoaded(answer);
    });
    return () => {
      live = false;
    };
  }, [load]);

  const reload = () => void load().then(setLoaded);

  if (loaded === null) return null;
  if (loaded.kind === "refused") return <GateList error={loaded.error} />;
  if (loaded.kind === "unavailable") return <p role="alert">{t("cfg.unavailable")}</p>;
  const { schema, draft } = loaded.value;
  const setDraft = (next: Draft) => setLoaded({ kind: "ok", value: { schema, draft: next } });

  if (draft === null) {
    return (
      <>
        {published !== null && <PublishedVersion published={published} />}
        <OpenDraft
          client={client}
          onOpened={(opened) => {
            setPublished(null);
            setDraft(opened);
          }}
        />
      </>
    );
  }

  const sections = schema.properties.sections.properties;
  const values = (draft.document as { sections: Record<string, unknown> }).sections;
  const names = Object.keys(sections);
  const notSet = names.filter((n) => values[n] === NOT_SET).length;

  async function save(name: string, value: unknown): Promise<Answer<Draft>> {
    const intent = `${name}:${JSON.stringify(value)}`;
    const key = keys.current.get(intent) ?? newIdempotencyKey();
    keys.current.set(intent, key);
    const answer = await saveSection(client, name, value, draft!.revision, key);
    if (answer.kind === "ok") {
      keys.current.delete(intent);
      setDraft(answer.value);
    }
    return answer;
  }

  return (
    <section>
      <h1>{t("cfg.title")}</h1>
      <a href="/config/versions">{t("cfg.versions.link")}</a>
      <p data-base={draft.base_version ?? ""}>
        {draft.base_version === null
          ? t("cfg.base.none")
          : `${t("cfg.base.version")} ${draft.base_version}`}
      </p>
      <p data-revision={draft.revision}>
        {t("cfg.revision")} {draft.revision}
      </p>
      {(draft.document as { test_only?: boolean }).test_only === true && (
        <p role="status">{t("cfg.testOnly.notice")}</p>
      )}
      <p role="status" data-not-set={notSet}>
        {t("cfg.notSetCount")} {notSet} / {names.length}
      </p>
      <p>{t("cfg.publishElsewhere")}</p>
      {names.map((name) =>
        name === RECORDS ? null : name === FLAG ? (
          // the gate and its records are one setting (FN-CFG-08)
          <RealDataPanel
            key={name}
            client={client}
            draft={draft}
            changed={draft.changed_sections.some((n) => n === FLAG || n === RECORDS)}
            onSaved={setDraft}
            onReload={reload}
          />
        ) : (
          <SectionEditor
            key={name}
            name={name}
            schema={sections[name]!}
            value={values[name]}
            changed={draft.changed_sections.includes(name)}
            onSave={(value) => save(name, value)}
            onReload={reload}
          />
        ),
      )}
      <PublishDraft
        client={client}
        draft={draft}
        onReload={reload}
        onPublished={(result) => {
          setPublished(result);
          setLoaded({ kind: "ok", value: { schema, draft: null } }); // the draft is gone
        }}
      />
    </section>
  );
}

function OpenDraft({ client, onOpened }: { client: JudeClient; onOpened: (d: Draft) => void }) {
  const [testOnly, setTestOnly] = useState(false);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Answer<Draft> | null>(null);
  const key = useRef(newIdempotencyKey());

  async function open() {
    if (busy) return;
    setBusy(true);
    const result = await createDraft(client, testOnly, key.current);
    setBusy(false);
    setAnswer(result);
    if (result.kind === "ok") onOpened(result.value);
  }

  return (
    <section>
      <h1>{t("cfg.title")}</h1>
      <p>{t("cfg.noDraft")}</p>
      <label>
        <input
          type="checkbox"
          checked={testOnly}
          onChange={(e) => {
            key.current = newIdempotencyKey(); // a different request
            setTestOnly(e.target.checked);
          }}
        />
        {t("cfg.testOnly.label")}
      </label>
      <p>{t("cfg.testOnly.hint")}</p>
      <button type="button" onClick={open} disabled={busy}>
        {t("cfg.open")}
      </button>
      {answer?.kind === "refused" && <GateList error={answer.error} />}
      {answer?.kind === "unavailable" && <p role="alert">{t("cfg.unavailable")}</p>}
    </section>
  );
}
