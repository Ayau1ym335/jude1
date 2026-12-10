"use client";

// FN-CAS-01 create-case form (TSK-CAS-01-U; DATA-10). The clinic admin may give a clinic
// reference; the server generates the pseudonymous case ID. There is no field for a name, an
// IIN, an address, a phone number or a date of birth, and none is ever asked (DATA-10).
// Every visible string comes from the message resources or the API (NFR-05, VER-09).
import { useRef, useState, type FormEvent } from "react";

import type { ErrorResponse, JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { GateList } from "../uix/GateList";
import {
  CLINIC_REF_MAX,
  clinicRefLength,
  createCase,
  newIdempotencyKey,
  type CreatedCase,
} from "./createCase";

type Props = {
  client: JudeClient;
  /** Called with the new case; the page moves on to it. */
  onCreated?: (created: CreatedCase) => void;
};

export function CreateCaseForm({ client, onCreated }: Props) {
  const [clinicRef, setClinicRef] = useState("");
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<ErrorResponse | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const [created, setCreated] = useState<CreatedCase | null>(null);
  const key = useRef(newIdempotencyKey()); // kept across retries of the same case

  const tooLong = clinicRefLength(clinicRef.trim()) > CLINIC_REF_MAX;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || tooLong) return;
    setBusy(true);
    setRefused(null);
    setUnavailable(false);
    const result = await createCase(client, clinicRef, key.current);
    setBusy(false);
    if (result.kind === "created") {
      key.current = newIdempotencyKey(); // the next submission is a new case
      setCreated(result.case);
      setClinicRef("");
      onCreated?.(result.case);
    } else if (result.kind === "refused") {
      setRefused(result.error);
    } else {
      setUnavailable(true); // same key on the next try: never a second case
    }
  }

  return (
    <div>
      <form onSubmit={submit} noValidate>
        <h1>{t("cas.create.title")}</h1>
        <label htmlFor="clinic-ref">{t("cas.create.clinicRef")}</label>
        <input
          id="clinic-ref"
          name="clinic_ref"
          autoComplete="off"
          value={clinicRef}
          onChange={(e) => setClinicRef(e.target.value)}
          aria-describedby="clinic-ref-hint"
          aria-invalid={tooLong}
        />
        <p id="clinic-ref-hint">{t("cas.create.clinicRefHint")}</p>
        {tooLong && <p role="alert">{t("cas.create.clinicRefTooLong")}</p>}
        <button type="submit" disabled={busy || tooLong}>
          {busy ? t("cas.create.submitting") : t("cas.create.submit")}
        </button>
      </form>
      {refused !== null && <GateList error={refused} />}
      {unavailable && <p role="alert">{t("cas.create.unavailable")}</p>}
      {created !== null && (
        <section aria-live="polite" data-case={created.case_id}>
          <p>
            {t("cas.create.created")} <strong>{created.case_id}</strong>
          </p>
          {created.warnings.map((w) => (
            <p key={w.code} role="status" data-warning={w.code}>
              {w.message_ru}
            </p>
          ))}
          <a href={`/cases/${encodeURIComponent(created.case_id)}/case`}>{t("cas.create.open")}</a>
        </section>
      )}
    </div>
  );
}
