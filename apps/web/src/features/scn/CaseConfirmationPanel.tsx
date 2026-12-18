"use client";

// FN-SCN-03 case confirmation (TSK-SCN-03-U; FR-170, R-37). Shows what the technician checks,
// the case and the uploaded file, and records the confirmation. The software cannot check
// identity itself: the confirmation is the technician's statement. Every visible string comes
// from the message resources or the API (NFR-05, VER-09); times are in the clinic's zone.
import { useEffect, useRef, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { DisplaySettingsNotice, DisplaySettingsProvider, Time } from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import { originalHref } from "./original";
import {
  confirmCase,
  fetchConfirmation,
  type CaseConfirmation,
  type Loaded,
} from "./caseConfirmation";
import { useScanRefresh } from "./scanRefresh";

export function CaseConfirmationPanel({ client, scanId }: { client: JudeClient; scanId: string }) {
  const [view, setView] = useState<Loaded<CaseConfirmation>>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Loaded<CaseConfirmation> | null>(null);
  const key = useRef(newIdempotencyKey()); // one statement per scan: kept across retries
  const { changed } = useScanRefresh();

  useEffect(() => {
    let live = true;
    fetchConfirmation(client, scanId).then((next) => {
      if (live) setView(next);
    });
    return () => {
      live = false;
    };
  }, [client, scanId]);

  async function confirm() {
    if (busy) return;
    setBusy(true);
    const result = await confirmCase(client, scanId, key.current);
    setBusy(false);
    setAnswer(result);
    if (result.kind === "ok") {
      setView(result);
      changed();
    }
  }

  if (view.kind === "loading") return null;
  if (view.kind === "refused") return <GateList error={view.error} />;
  if (view.kind === "unavailable") return <p role="alert">{t("scn.confirm.unavailable")}</p>;
  const c = view.value;
  return (
    <DisplaySettingsProvider client={client}>
      <section>
        <h2>{t("scn.confirm.title")}</h2>
        <DisplaySettingsNotice />
        <dl>
          <dt>{t("cas.list.caseId")}</dt>
          <dd>{c.case_id}</dd>
          <dt>{t("cas.list.clinicRef")}</dt>
          <dd>{c.clinic_ref ?? ""}</dd>
          <dt>{t("scn.confirm.fileName")}</dt>
          <dd>{c.file_name}</dd>
          <dt>{t("scn.confirm.uploadedAt")}</dt>
          <dd>
            <Time at={c.uploaded_at} />
          </dd>
        </dl>
        <p>
          <a href={originalHref(c.scan_id)}>{t("scn.original.download")}</a>{" "}
          <span>{t("scn.original.hint")}</span>
        </p>
        {c.case_confirmed ? (
          <p role="status" data-confirmed="true">
            {t("scn.confirm.confirmed")}{" "}
            {c.case_confirmed_at !== null && <Time at={c.case_confirmed_at} />}
          </p>
        ) : c.status !== "parsed" ? (
          <p role="status" data-confirmed="false">
            {t("scn.confirm.notParsed")}
          </p>
        ) : (
          <div>
            <p>{t("scn.confirm.question")}</p>
            <button type="button" onClick={confirm} disabled={busy}>
              {busy ? t("scn.confirm.submitting") : t("scn.confirm.submit")}
            </button>
          </div>
        )}
        {answer?.kind === "refused" && <GateList error={answer.error} caseId={c.case_id} />}
        {answer?.kind === "unavailable" && <p role="alert">{t("scn.confirm.unavailableSubmit")}</p>}
      </section>
    </DisplaySettingsProvider>
  );
}
