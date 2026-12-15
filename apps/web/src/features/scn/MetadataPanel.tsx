"use client";

// FN-SCN-09 scan metadata (TSK-SCN-09-U; DATA-01, FR-181). Until the scan's first measurement the
// technician records the acquisition record (every field a value or "unknown"); afterwards the
// record is locked and shown with its corrections, and a change is a correction of one field
// with a reason. Every visible string comes from the message resources or the API.
import { useEffect, useRef, useState, type FormEvent } from "react";

import type { JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { DisplaySettingsNotice, DisplaySettingsProvider, Time } from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import {
  FIELDS,
  REASON_MAX,
  UNKNOWN,
  fetchMetadata,
  fieldValue,
  inputsFrom,
  keyKeeper,
  postCorrection,
  putMetadata,
  type Field,
  type FieldInput,
  type Loaded,
  type MetadataValues,
  type ScanMetadata,
} from "./metadata";

const LABEL: Record<Field, MessageKey> = {
  device: "scn.meta.device",
  software: "scn.meta.software",
  software_version: "scn.meta.software_version",
  operator: "scn.meta.operator",
  acquisition_date: "scn.meta.acquisition_date",
  cap: "scn.meta.cap",
  posture: "scn.meta.posture",
  attempts: "scn.meta.attempts",
};

const shown = (v: unknown) => (v === UNKNOWN ? t("scn.meta.unknown") : String(v));

function FieldEditor(props: {
  field: Field;
  input: FieldInput;
  onChange: (next: FieldInput) => void;
  idPrefix: string;
}) {
  const { field, input, onChange, idPrefix } = props;
  const id = `${idPrefix}-${field}`;
  const type = field === "acquisition_date" ? "date" : field === "attempts" ? "number" : "text";
  return (
    <div data-field={field}>
      <label htmlFor={id}>{t(LABEL[field])}</label>
      <input
        id={id}
        type={type}
        min={field === "attempts" ? 1 : undefined}
        value={input.value}
        disabled={input.unknown}
        onChange={(e) => onChange({ unknown: false, value: e.target.value })}
      />
      <label>
        <input
          type="checkbox"
          checked={input.unknown}
          onChange={(e) => onChange({ unknown: e.target.checked, value: "" })}
        />
        {t("scn.meta.unknown")}
      </label>
    </div>
  );
}

export function MetadataPanel({ client, scanId }: { client: JudeClient; scanId: string }) {
  const [view, setView] = useState<Loaded<ScanMetadata>>({ kind: "loading" });
  const [inputs, setInputs] = useState<Record<Field, FieldInput>>(inputsFrom(null));
  const [field, setField] = useState<Field>("device");
  const [correction, setCorrection] = useState<FieldInput>({ unknown: false, value: "" });
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Loaded<ScanMetadata> | null>(null);
  const keyFor = useRef(keyKeeper(newIdempotencyKey));

  useEffect(() => {
    let live = true;
    fetchMetadata(client, scanId).then((next) => {
      if (!live) return;
      setView(next);
      if (next.kind === "ok") setInputs(inputsFrom(next.value.original));
    });
    return () => {
      live = false;
    };
  }, [client, scanId]);

  const values = Object.fromEntries(FIELDS.map((f) => [f, fieldValue(f, inputs[f])]));
  const recordReady = FIELDS.every((f) => values[f] !== null);
  const correctionValue = fieldValue(field, correction);
  const reasonText = reason.trim();
  const correctionReady =
    correctionValue !== null && reasonText !== "" && Array.from(reasonText).length <= REASON_MAX;

  async function send(run: () => Promise<Loaded<ScanMetadata>>, after: () => void) {
    setBusy(true);
    const result = await run();
    setBusy(false);
    setAnswer(result);
    if (result.kind === "ok") {
      setView(result);
      after();
    }
  }

  function record(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !recordReady) return;
    const body = values as MetadataValues;
    void send(
      () => putMetadata(client, scanId, body, keyFor.current(body)),
      () => undefined,
    );
  }

  function correct(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || !correctionReady || correctionValue === null) return;
    const body = { field, value: correctionValue, reason: reasonText };
    void send(
      () => postCorrection(client, scanId, body, keyFor.current(body)),
      () => {
        setCorrection({ unknown: false, value: "" });
        setReason("");
      },
    );
  }

  if (view.kind === "loading") return null;
  if (view.kind === "refused") return <GateList error={view.error} />;
  if (view.kind === "unavailable") return <p role="alert">{t("scn.meta.unavailable")}</p>;
  const m = view.value;
  return (
    <DisplaySettingsProvider client={client}>
      <section>
        <h2>{t("scn.meta.title")}</h2>
        <DisplaySettingsNotice />
        {m.locked ? (
          <div data-locked="true">
            <p role="status">{t("scn.meta.locked")}</p>
            {m.effective !== null && (
              <dl>
                {FIELDS.map((f) => (
                  <div key={f} data-effective={f}>
                    <dt>{t(LABEL[f])}</dt>
                    <dd>{shown(m.effective?.[f])}</dd>
                  </div>
                ))}
              </dl>
            )}
            {m.corrections.length > 0 && (
              <ol aria-label={t("scn.meta.corrections")}>
                {m.corrections.map((c) => (
                  <li key={c.seq} data-correction={c.seq}>
                    {t(LABEL[c.field])}: {shown(c.value_before)} → {shown(c.value_after)} ·{" "}
                    {c.reason} · <Time at={c.corrected_at} />
                  </li>
                ))}
              </ol>
            )}
            {m.recorded && (
              <form onSubmit={correct} noValidate>
                <h3>{t("scn.meta.correctTitle")}</h3>
                <label htmlFor="meta-field">{t("scn.meta.field")}</label>
                <select
                  id="meta-field"
                  value={field}
                  onChange={(e) => {
                    setField(e.target.value as Field);
                    setCorrection({ unknown: false, value: "" });
                  }}
                >
                  {FIELDS.map((f) => (
                    <option key={f} value={f}>
                      {t(LABEL[f])}
                    </option>
                  ))}
                </select>
                <FieldEditor
                  field={field}
                  input={correction}
                  onChange={setCorrection}
                  idPrefix="meta-correction"
                />
                <label htmlFor="meta-reason">{t("scn.meta.reason")}</label>
                <input
                  id="meta-reason"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
                <button type="submit" disabled={busy || !correctionReady}>
                  {t("scn.meta.correct")}
                </button>
              </form>
            )}
          </div>
        ) : (
          <form onSubmit={record} noValidate data-locked="false">
            <p>{t("scn.meta.hint")}</p>
            {FIELDS.map((f) => (
              <FieldEditor
                key={f}
                field={f}
                input={inputs[f]}
                onChange={(next) => setInputs((now) => ({ ...now, [f]: next }))}
                idPrefix="meta"
              />
            ))}
            {m.recorded && m.recorded_at !== null && (
              <p role="status">
                {t("scn.meta.recorded")} <Time at={m.recorded_at} />
              </p>
            )}
            <button type="submit" disabled={busy || !recordReady}>
              {m.recorded ? t("scn.meta.replace") : t("scn.meta.record")}
            </button>
          </form>
        )}
        {answer?.kind === "refused" && <GateList error={answer.error} caseId={m.case_id} />}
        {answer?.kind === "unavailable" && <p role="alert">{t("scn.meta.unavailableSubmit")}</p>}
      </section>
    </DisplaySettingsProvider>
  );
}
