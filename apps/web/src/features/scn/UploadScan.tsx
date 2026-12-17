"use client";

// FN-SCN-01 upload a scan into the case (TSK-SCN-01-U; FR-010, FR-011, FR-015, SEC-07, SEC-12,
// SEC-17, NFR-03). The technician picks a mesh file; it is sent unchanged. Afterwards the
// screen shows what the server stored (scan, size, SHA-256), checks that SHA-256 against the
// file on this computer, follows the parse job and links to the scan. Refusals are the server's
// (case archived, no consent reference covering care, real patient data not allowed, file too
// large or empty) and leave the case unchanged. No size limit is assumed in the browser.
import { useRef, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { GateList } from "../uix/GateList";
import { JobProgress } from "../uix/JobProgress";
import { FILE_NAME_MAX, localSha256, nameProblem, uploadScan, type UploadAnswer } from "./upload";

type Check = "pending" | "match" | "mismatch" | "unavailable";

const fileId = (f: File) => `${f.name}\u0000${f.size}\u0000${f.lastModified}`;

export function UploadScan({ client, caseId }: { client: JudeClient; caseId: string }) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<UploadAnswer | null>(null);
  const [check, setCheck] = useState<Check | null>(null);
  const keys = useRef(new Map<string, string>()); // one key per file, kept across retries

  const problem = file === null ? null : nameProblem(file.name);
  const empty = file !== null && file.size === 0;
  const ready = file !== null && problem === null && !empty && !busy;

  async function send() {
    if (!ready || file === null) return;
    const id = fileId(file);
    const key = keys.current.get(id) ?? newIdempotencyKey();
    keys.current.set(id, key);
    setBusy(true);
    setAnswer(null);
    setCheck(null);
    const result = await uploadScan(client, caseId, file, key);
    setBusy(false);
    setAnswer(result);
    if (result.kind !== "ok") return;
    setCheck("pending");
    try {
      const sha = await localSha256(file);
      setCheck(sha === result.value.original_sha ? "match" : "mismatch");
    } catch {
      setCheck("unavailable");
    }
  }

  return (
    <section aria-labelledby="scan-upload-title">
      <h2 id="scan-upload-title">{t("scn.upload.title")}</h2>
      <p>{t("scn.upload.hint")}</p>
      <label htmlFor="scan-file">{t("scn.upload.file")}</label>
      <input
        id="scan-file"
        type="file"
        onChange={(e) => {
          setFile(e.target.files?.[0] ?? null);
          setAnswer(null);
          setCheck(null);
        }}
      />
      {file !== null && (
        <p data-size={file.size}>
          {file.name} · {t("scn.upload.size")} {file.size}
        </p>
      )}
      {problem === "long" && (
        <p role="alert">
          {t("scn.upload.nameTooLong")} {FILE_NAME_MAX}
        </p>
      )}
      {problem === "characters" && <p role="alert">{t("scn.upload.nameCharacters")}</p>}
      {empty && <p role="alert">{t("scn.upload.empty")}</p>}
      <button type="button" onClick={send} disabled={!ready}>
        {busy ? t("scn.upload.sending") : t("scn.upload.send")}
      </button>
      {answer?.kind === "refused" && <GateList error={answer.error} caseId={caseId} />}
      {answer?.kind === "unavailable" && <p role="alert">{t("scn.upload.unavailable")}</p>}
      {answer?.kind === "ok" && (
        <div role="status" data-scan={answer.value.scan_id}>
          <p>{t("scn.upload.stored")}</p>
          <dl>
            <dt>{t("scn.upload.size")}</dt>
            <dd>{answer.value.size_bytes}</dd>
            <dt>{t("scn.upload.sha")}</dt>
            <dd>
              <code>{answer.value.original_sha}</code>
            </dd>
          </dl>
          {check === "pending" && <p>{t("scn.upload.check.pending")}</p>}
          {check === "match" && <p data-check="match">{t("scn.upload.check.match")}</p>}
          {check === "mismatch" && (
            <p role="alert" data-check="mismatch">
              {t("scn.upload.check.mismatch")}
            </p>
          )}
          {check === "unavailable" && <p>{t("scn.upload.check.unavailable")}</p>}
          <JobProgress client={client} jobId={answer.value.job_id} caseId={caseId} />
          <a
            href={`/cases/${encodeURIComponent(caseId)}/scans/${encodeURIComponent(answer.value.scan_id)}`}
          >
            {t("scn.upload.open")}
          </a>
        </div>
      )}
    </section>
  );
}
