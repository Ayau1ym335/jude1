"use client";

// FN-CFG-08 real-patient-data gate, in the configuration draft (TSK-CFG-08-U; SEC-17, VER-22,
// STK-06). Real scans may come in only once the privacy approvals exist: the decision record
// and the VER-22 inspection record. The setting is two draft sections edited together here:
// real_patient_data_enabled and privacy_records {decision_record_id, ver22_record_id}.
//
// - The choice starts at what the draft holds (NOT_SET in a new installation); nothing is
//   proposed. Allowing needs both record IDs and an explicit confirmation.
// - Allowing saves the records first, then the flag, each with If-Match on the revision the
//   previous save returned. Disallowing or unsetting saves only the flag.
// - It takes effect only when the draft is published, which is audited and is a controlled
//   change (FN-CFG-02; with second-person approval on, another user must confirm it). The
//   server refuses a publication that allows real data without both records
//   (PRIVACY_RECORD_REQUIRED), and while the flag is not true every upload is refused
//   (REAL_DATA_DISABLED, or CONFIG_NOT_SET while it is unset).
import { useRef, useState } from "react";

import type { ErrorResponse, JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { GateList } from "../uix/GateList";
import { saveSection, type Draft } from "./config";
import { NOT_SET } from "./schemaForm";

export const FLAG = "real_patient_data_enabled";
export const RECORDS = "privacy_records";

type Choice = "not_set" | "disallowed" | "allowed";
const FLAG_VALUE: Record<Choice, unknown> = { not_set: NOT_SET, disallowed: false, allowed: true };
const CHOICE_LABEL: Record<Choice, MessageKey> = {
  not_set: "cfg.realData.notSet",
  disallowed: "cfg.realData.disallowed",
  allowed: "cfg.realData.allowed",
};

type Records = { decision_record_id: string; ver22_record_id: string };

function choiceOf(flag: unknown): Choice {
  return flag === true ? "allowed" : flag === false ? "disallowed" : "not_set";
}

type Props = {
  client: JudeClient;
  draft: Draft;
  changed: boolean;
  onSaved: (draft: Draft) => void;
  onReload: () => void;
};

export function RealDataPanel({ client, draft, changed, onSaved, onReload }: Props) {
  const sections = (draft.document as { sections: Record<string, unknown> }).sections;
  const storedFlag = sections[FLAG];
  const storedRecords = sections[RECORDS] === NOT_SET ? null : (sections[RECORDS] as Records);
  const [choice, setChoice] = useState<Choice>(choiceOf(storedFlag));
  const [decisionId, setDecisionId] = useState(storedRecords?.decision_record_id ?? "");
  const [ver22Id, setVer22Id] = useState(storedRecords?.ver22_record_id ?? "");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<ErrorResponse | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [saved, setSaved] = useState(false);
  const keys = useRef(new Map<string, string>()); // per (section, value), kept on retry

  const records: Records = {
    decision_record_id: decisionId.trim(),
    ver22_record_id: ver22Id.trim(),
  };
  const recordsMissing = records.decision_record_id === "" || records.ver22_record_id === "";
  const unchanged =
    choice === choiceOf(storedFlag) &&
    (choice !== "allowed" || JSON.stringify(records) === JSON.stringify(storedRecords));

  /** One section save; the next one is based on the revision it returns. */
  async function put(section: string, value: unknown, revision: number): Promise<Draft | null> {
    const intent = `${section}:${JSON.stringify(value)}`;
    const key = keys.current.get(intent) ?? newIdempotencyKey();
    keys.current.set(intent, key);
    const answer = await saveSection(client, section, value, revision, key);
    if (answer.kind === "ok") {
      keys.current.delete(intent);
      onSaved(answer.value);
      return answer.value;
    }
    if (answer.kind === "refused") setRefused(answer.error);
    else setUnavailable(true);
    return null;
  }

  // recordsMissing is checked again although the confirmation needs both records: defence in depth
  const canSave = !busy && !unchanged && (choice !== "allowed" || (!recordsMissing && confirming));

  async function save() {
    if (!canSave) return;
    setBusy(true);
    setRefused(null);
    setUnavailable(false);
    setSaved(false);
    let current: Draft | null = draft;
    if (choice === "allowed" && JSON.stringify(records) !== JSON.stringify(storedRecords)) {
      current = await put(RECORDS, records, draft.revision);
    }
    if (current !== null && FLAG_VALUE[choice] !== storedFlag) {
      current = await put(FLAG, FLAG_VALUE[choice], current.revision);
    }
    setBusy(false);
    if (current !== null) {
      setConfirming(false);
      setSaved(true);
    }
  }

  return (
    <section aria-labelledby="cfg-real-data-title" data-section={FLAG}>
      <h2 id="cfg-real-data-title">{t("cfg.section.real_patient_data_enabled")}</h2>
      <p>{t("cfg.realData.explain")}</p>
      <p role="status" data-flag={String(storedFlag)}>
        {t("cfg.realData.inDraft")} {t(CHOICE_LABEL[choiceOf(storedFlag)])}
        {changed && <> · {t("cfg.state.changed")}</>}
      </p>
      <fieldset>
        <legend>{t("cfg.realData.choice")}</legend>
        {(["not_set", "disallowed", "allowed"] as const).map((option) => (
          <label key={option}>
            <input
              type="radio"
              name="real-data"
              checked={choice === option}
              onChange={() => {
                setChoice(option);
                setConfirming(false);
                setSaved(false);
              }}
            />
            {t(CHOICE_LABEL[option])}
          </label>
        ))}
      </fieldset>
      {choice === "allowed" && (
        <div>
          <label htmlFor="cfg-decision-record">{t("cfg.field.decision_record_id")}</label>
          <input
            id="cfg-decision-record"
            autoComplete="off"
            value={decisionId}
            onChange={(e) => {
              setConfirming(false); // a changed record is confirmed again
              setDecisionId(e.target.value);
            }}
            aria-invalid={decisionId.trim() === ""}
          />
          <label htmlFor="cfg-ver22-record">{t("cfg.field.ver22_record_id")}</label>
          <input
            id="cfg-ver22-record"
            autoComplete="off"
            value={ver22Id}
            onChange={(e) => {
              setConfirming(false);
              setVer22Id(e.target.value);
            }}
            aria-invalid={ver22Id.trim() === ""}
          />
          {recordsMissing && <p role="alert">{t("cfg.realData.recordsRequired")}</p>}
          <label>
            <input
              type="checkbox"
              checked={confirming}
              onChange={(e) => setConfirming(e.target.checked)}
              disabled={recordsMissing}
            />
            {t("cfg.realData.confirm")}
          </label>
        </div>
      )}
      <button type="button" onClick={save} disabled={!canSave}>
        {busy ? t("cfg.saving") : t("cfg.realData.save")}
      </button>
      {saved && <p role="status">{t("cfg.realData.saved")}</p>}
      {refused !== null && (
        <>
          <GateList error={refused} />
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
