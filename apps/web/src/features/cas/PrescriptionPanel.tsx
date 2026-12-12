"use client";

// FN-CAS-06 prescription panel (TSK-CAS-06-U; FR-164, DATA-10). Lists the case's prescription
// files (name, label, type, size; newest first) and attaches a new one. Each file can be viewed
// or downloaded (FN-CAS-07, TSK-CAS-07-U): the server logs every access and serves it under the
// pseudonymous case ID only. Approval needs at least
// one (the server refuses it with PRESCRIPTION_MISSING), so the panel says when there is none.
// Every visible string comes from the message resources or the API (NFR-05, VER-09).
import { useEffect, useRef, useState, type FormEvent } from "react";

import type { JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { GateList } from "../uix/GateList";
import { clinicRefLength, newIdempotencyKey } from "./createCase";
import {
  ACCEPT,
  LABEL_MAX,
  MAX_BYTES,
  attachPrescription,
  fileHref,
  listPrescriptions,
  type Prescription,
  type Prescriptions,
  type Result,
} from "./prescriptions";

type Listing = { kind: "loading" } | Result<Prescriptions>;

const TYPE_LABEL = {
  "application/pdf": "cas.rx.type.pdf",
  "image/jpeg": "cas.rx.type.jpeg",
  "image/png": "cas.rx.type.png",
} as const;

export function PrescriptionPanel({ client, caseId }: { client: JudeClient; caseId: string }) {
  const [listing, setListing] = useState<Listing>({ kind: "loading" });
  const [reloads, setReloads] = useState(0);
  const [file, setFile] = useState<File | null>(null);
  const [label, setLabel] = useState("");
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Result<Prescription> | null>(null);
  const key = useRef(newIdempotencyKey());
  const input = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let live = true;
    listPrescriptions(client, caseId).then((next) => {
      if (live) setListing(next);
    });
    return () => {
      live = false;
    };
  }, [client, caseId, reloads]);

  const problem =
    file === null
      ? null
      : file.size === 0
        ? t("cas.rx.empty")
        : file.size > MAX_BYTES
          ? t("cas.rx.tooLarge")
          : null;
  const labelTooLong = clinicRefLength(label.trim()) > LABEL_MAX;
  const canSubmit = file !== null && problem === null && !labelTooLong && !busy;

  function choose(next: File | null) {
    setFile(next);
    setAnswer(null);
    key.current = newIdempotencyKey(); // a new file is a new attachment
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canSubmit || file === null) return;
    setBusy(true);
    const result = await attachPrescription(client, caseId, file, file.name, label, key.current);
    setBusy(false);
    setAnswer(result);
    if (result.kind === "ok") {
      key.current = newIdempotencyKey();
      setFile(null);
      setLabel("");
      if (input.current) input.current.value = "";
      setReloads((n) => n + 1);
    }
    // unavailable: the same key on the next try, so the file is attached once
  }

  const items = listing.kind === "ok" ? listing.value.prescriptions : [];
  return (
    <section>
      <h2>{t("cas.rx.title")}</h2>
      {listing.kind === "refused" && <GateList error={listing.error} caseId={caseId} />}
      {listing.kind === "unavailable" && <p role="alert">{t("cas.rx.unavailable")}</p>}
      {listing.kind === "ok" && items.length === 0 && <p role="status">{t("cas.rx.none")}</p>}
      {items.length > 0 && (
        <ul>
          {items.map((p) => (
            <li key={p.id} data-prescription={p.id}>
              <span>{p.file_name}</span>
              {p.label !== null && <span> · {p.label}</span>}
              <span>
                {" "}
                · {t(TYPE_LABEL[p.mime])} · {p.size_bytes} {t("cas.rx.bytes")}
              </span>
              <span>
                {" "}
                <a href={fileHref(p.id, "inline")} target="_blank" rel="noopener noreferrer">
                  {t("cas.rx.view")}
                </a>{" "}
                <a href={fileHref(p.id, "attachment")}>{t("cas.rx.download")}</a>
              </span>
            </li>
          ))}
        </ul>
      )}

      <form onSubmit={submit} noValidate>
        <h3>{t("cas.rx.attach")}</h3>
        <label htmlFor="rx-file">{t("cas.rx.file")}</label>
        <input
          id="rx-file"
          ref={input}
          type="file"
          accept={ACCEPT}
          onChange={(e) => choose(e.target.files?.[0] ?? null)}
        />
        <p id="rx-file-hint">{t("cas.rx.fileHint")}</p>
        {problem !== null && <p role="alert">{problem}</p>}
        <label htmlFor="rx-label">{t("cas.rx.label")}</label>
        <input
          id="rx-label"
          name="label"
          autoComplete="off"
          value={label}
          onChange={(e) => setLabel(e.target.value)}
          aria-invalid={labelTooLong}
        />
        {labelTooLong && <p role="alert">{t("cas.rx.labelTooLong")}</p>}
        <button type="submit" disabled={!canSubmit}>
          {busy ? t("cas.rx.submitting") : t("cas.rx.submit")}
        </button>
      </form>
      {answer?.kind === "ok" && <p role="status">{t("cas.rx.attached")}</p>}
      {answer?.kind === "refused" && <GateList error={answer.error} caseId={caseId} />}
      {answer?.kind === "unavailable" && <p role="alert">{t("cas.rx.unavailableSubmit")}</p>}
    </section>
  );
}
