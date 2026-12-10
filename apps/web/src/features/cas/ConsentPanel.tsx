"use client";

// FN-CAS-04 consent reference panel (TSK-CAS-04-U; SEC-12). Shows the current reference and
// every earlier version, and lets the clinic admin record a new version: the document ID (the
// document stays outside Jude), its date and the scopes it covers. Whether the case may take a
// scan upload is shown from the server's answer (upload_eligible), never decided here.
// Every visible string comes from the message resources or the API (NFR-05, VER-09).
import { useEffect, useRef, useState, type FormEvent } from "react";

import type { JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { GateList } from "../uix/GateList";
import { clinicRefLength, newIdempotencyKey } from "./createCase";
import {
  DOCUMENT_ID_MAX,
  SCOPES,
  fetchConsent,
  recordConsent,
  type ConsentHistory,
  type ConsentVersion,
  type Loaded,
  type Scope,
} from "./consent";

const SCOPE_LABEL: Record<Scope, MessageKey> = {
  care: "cas.consent.scope.care",
  internal_qa: "cas.consent.scope.internal_qa",
  model_development: "cas.consent.scope.model_development",
  external_sharing: "cas.consent.scope.external_sharing",
};

function Version({ v }: { v: ConsentVersion }) {
  return (
    <dl data-version={v.version}>
      <dt>{t("cas.consent.version")}</dt>
      <dd>{v.version}</dd>
      <dt>{t("cas.consent.documentId")}</dt>
      <dd>{v.document_id}</dd>
      <dt>{t("cas.consent.date")}</dt>
      <dd>{v.document_date}</dd>
      <dt>{t("cas.consent.scopes")}</dt>
      <dd>
        {v.scopes.map((s) => t(SCOPE_LABEL[s as Scope] ?? "cas.consent.scope.care")).join(", ")}
      </dd>
    </dl>
  );
}

export function ConsentPanel({ client, caseId }: { client: JudeClient; caseId: string }) {
  const [history, setHistory] = useState<Loaded<ConsentHistory>>({ kind: "loading" });
  const [documentId, setDocumentId] = useState("");
  const [date, setDate] = useState("");
  const [scopes, setScopes] = useState<Scope[]>([]);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Loaded<ConsentVersion> | null>(null);
  const key = useRef(newIdempotencyKey());

  const [reloads, setReloads] = useState(0);
  useEffect(() => {
    let live = true;
    fetchConsent(client, caseId).then((next) => {
      if (live) setHistory(next);
    });
    return () => {
      live = false;
    };
  }, [client, caseId, reloads]);

  const tooLong = clinicRefLength(documentId.trim()) > DOCUMENT_ID_MAX;
  const canSubmit =
    !busy && !tooLong && documentId.trim() !== "" && date !== "" && scopes.length > 0;

  function toggle(scope: Scope) {
    setScopes((now) => (now.includes(scope) ? now.filter((s) => s !== scope) : [...now, scope]));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSubmit) return;
    setBusy(true);
    const result = await recordConsent(client, caseId, { documentId, date, scopes }, key.current);
    setBusy(false);
    setAnswer(result);
    if (result.kind === "ok") {
      key.current = newIdempotencyKey(); // the next submission is a new version
      setDocumentId("");
      setDate("");
      setScopes([]);
      setReloads((n) => n + 1);
    }
    // unavailable: the same key on the next try, so the version is recorded once
  }

  const current = history.kind === "ok" ? history.value.current : null;
  return (
    <section>
      <h2>{t("cas.consent.title")}</h2>
      {history.kind === "refused" && <GateList error={history.error} caseId={caseId} />}
      {history.kind === "unavailable" && <p role="alert">{t("cas.consent.unavailable")}</p>}
      {history.kind === "ok" && current === null && (
        <p role="status" data-eligible="false">
          {t("cas.consent.none")}
        </p>
      )}
      {current !== null && (
        <div>
          <p role="status" data-eligible={String(current.upload_eligible)}>
            {current.upload_eligible ? t("cas.consent.eligible") : t("cas.consent.notEligible")}
          </p>
          <Version v={current} />
        </div>
      )}
      {history.kind === "ok" && history.value.versions.length > 1 && (
        <details>
          <summary>{t("cas.consent.history")}</summary>
          {history.value.versions.slice(1).map((v) => (
            <Version key={v.version} v={v} />
          ))}
        </details>
      )}

      <form onSubmit={submit} noValidate>
        <h3>{current === null ? t("cas.consent.record") : t("cas.consent.recordNew")}</h3>
        <label htmlFor="consent-document">{t("cas.consent.documentId")}</label>
        <input
          id="consent-document"
          name="document_id"
          autoComplete="off"
          value={documentId}
          onChange={(e) => setDocumentId(e.target.value)}
          aria-invalid={tooLong}
        />
        {tooLong && <p role="alert">{t("cas.consent.documentIdTooLong")}</p>}
        <label htmlFor="consent-date">{t("cas.consent.date")}</label>
        <input
          id="consent-date"
          name="date"
          type="date"
          value={date}
          onChange={(e) => setDate(e.target.value)}
        />
        <fieldset>
          <legend>{t("cas.consent.scopes")}</legend>
          {SCOPES.map((scope) => (
            <label key={scope}>
              <input
                type="checkbox"
                name="scopes"
                value={scope}
                checked={scopes.includes(scope)}
                onChange={() => toggle(scope)}
              />
              {t(SCOPE_LABEL[scope])}
            </label>
          ))}
        </fieldset>
        <button type="submit" disabled={!canSubmit}>
          {busy ? t("cas.consent.submitting") : t("cas.consent.submit")}
        </button>
      </form>
      {answer?.kind === "refused" && <GateList error={answer.error} caseId={caseId} />}
      {answer?.kind === "unavailable" && <p role="alert">{t("cas.consent.unavailableSubmit")}</p>}
    </section>
  );
}
