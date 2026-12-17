"use client";

// FN-CAS-03 archive a case (TSK-CAS-03-U; FR-003). Two steps: the clinic admin asks to archive,
// reads what it means (read-only, kept, no way back in this version) and confirms. There is no
// delete anywhere in the UI. The server's refusal (work still in use) is shown with its gates.
import { useRef, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { GateList } from "../uix/GateList";
import { archiveCase, type ArchiveResult } from "./archive";
import { newIdempotencyKey } from "./createCase";

type Props = { client: JudeClient; caseId: string; onArchived: () => void };

export function ArchiveCase({ client, caseId, onArchived }: Props) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<ArchiveResult | null>(null);
  const key = useRef(newIdempotencyKey()); // one archiving of this case, kept across retries

  async function confirm() {
    if (busy) return;
    setBusy(true);
    const result = await archiveCase(client, caseId, key.current);
    setBusy(false);
    setAnswer(result);
    if (result.kind === "archived") {
      setAsking(false);
      onArchived();
    }
  }

  return (
    <div>
      {!asking ? (
        <button type="button" onClick={() => setAsking(true)}>
          {t("cas.archive.ask")}
        </button>
      ) : (
        <div role="group" aria-label={t("cas.archive.ask")}>
          <p>{t("cas.archive.explain")}</p>
          <button type="button" onClick={confirm} disabled={busy}>
            {busy ? t("cas.archive.submitting") : t("cas.archive.confirm")}
          </button>{" "}
          <button type="button" onClick={() => setAsking(false)} disabled={busy}>
            {t("cas.archive.cancel")}
          </button>
        </div>
      )}
      {answer?.kind === "refused" && <GateList error={answer.error} caseId={caseId} />}
      {answer?.kind === "unavailable" && <p role="alert">{t("cas.archive.unavailable")}</p>}
    </div>
  );
}
