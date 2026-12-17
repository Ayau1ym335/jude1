"use client";

// FN-CAS-05 secondary use of a scan (TSK-CAS-05-U; DATA-14). Shows the current level and its
// history, and lets the clinic admin change it. A level above not_permitted relies on the case's
// current consent reference, which the panel names; the server decides whether its scopes cover
// the level (SCOPE_NOT_COVERED otherwise). Every visible string comes from the message
// resources or the API.
import { useEffect, useRef, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { DisplaySettingsNotice, DisplaySettingsProvider, Time } from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import { newIdempotencyKey } from "./createCase";
import {
  LEVELS,
  currentConsentVersion,
  fetchSecondaryUse,
  setSecondaryUse,
  type Level,
  type Loaded,
  type SecondaryUse,
} from "./secondaryUse";

const LEVEL_LABEL: Record<Level, MessageKey> = {
  not_permitted: "cas.use.not_permitted",
  internal_qa: "cas.use.internal_qa",
  model_development: "cas.use.model_development",
  external_sharing: "cas.use.external_sharing",
};

export function SecondaryUsePanel({ client, scanId }: { client: JudeClient; scanId: string }) {
  const [view, setView] = useState<Loaded<SecondaryUse>>({ kind: "loading" });
  const [consent, setConsent] = useState<number | null>(null);
  const [level, setLevel] = useState<Level | null>(null);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Loaded<SecondaryUse> | null>(null);
  const key = useRef(newIdempotencyKey());

  useEffect(() => {
    let live = true;
    fetchSecondaryUse(client, scanId).then(async (next) => {
      if (!live) return;
      setView(next);
      if (next.kind === "ok") {
        const version = await currentConsentVersion(client, next.value.case_id);
        if (live) setConsent(version);
      }
    });
    return () => {
      live = false;
    };
  }, [client, scanId]);

  function choose(next: Level) {
    setLevel(next);
    setAnswer(null);
    key.current = newIdempotencyKey(); // another level is another change
  }

  async function save() {
    if (busy || level === null) return;
    setBusy(true);
    const result = await setSecondaryUse(client, scanId, level, consent, key.current);
    setBusy(false);
    setAnswer(result);
    if (result.kind === "ok") {
      setView(result);
      setLevel(null);
      key.current = newIdempotencyKey();
    }
  }

  if (view.kind === "loading") return null;
  if (view.kind === "refused") return <GateList error={view.error} />;
  if (view.kind === "unavailable") return <p role="alert">{t("cas.use.unavailable")}</p>;
  const u = view.value;
  const needsConsent = level !== null && level !== "not_permitted";
  return (
    <DisplaySettingsProvider client={client}>
      <section>
        <h2>{t("cas.use.title")}</h2>
        <DisplaySettingsNotice />
        <p role="status" data-level={u.level}>
          {t("cas.use.current")} {t(LEVEL_LABEL[u.level])}
        </p>
        {u.history.length > 0 && (
          <ol aria-label={t("cas.use.history")}>
            {u.history.map((h) => (
              <li key={h.seq} data-change={h.seq}>
                {t(LEVEL_LABEL[h.level])}
                {h.consent_version !== null &&
                  ` · ${t("cas.use.consentVersion")} ${h.consent_version}`}{" "}
                · <Time at={h.changed_at} />
              </li>
            ))}
          </ol>
        )}
        <fieldset>
          <legend>{t("cas.use.change")}</legend>
          {LEVELS.map((l) => (
            <label key={l}>
              <input
                type="radio"
                name="secondary-use"
                value={l}
                checked={level === l}
                onChange={() => choose(l)}
              />
              {t(LEVEL_LABEL[l])}
            </label>
          ))}
          {needsConsent && (
            <p role="status" data-consent={consent ?? "none"}>
              {consent === null ? t("cas.use.noConsent") : `${t("cas.use.relies")} ${consent}`}
            </p>
          )}
          <button type="button" onClick={save} disabled={busy || level === null}>
            {busy ? t("cas.use.submitting") : t("cas.use.submit")}
          </button>
        </fieldset>
        {answer?.kind === "refused" && <GateList error={answer.error} caseId={u.case_id} />}
        {answer?.kind === "unavailable" && <p role="alert">{t("cas.use.unavailableSubmit")}</p>}
      </section>
    </DisplaySettingsProvider>
  );
}
