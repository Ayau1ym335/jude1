"use client";

// FN-AUD-05 audit log CSV download (TSK-AUD-05-U; FR-122, INT-07, SEC-15). Exports exactly the
// filter the view shows. After the download it states how many events the file holds; the
// server answers both from one query, so a difference only means the log grew in between and
// is said as such.
import { useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { GateList } from "../uix/GateList";
import { FILE_NAME, fetchAuditCsv, type CsvAnswer } from "./csv";
import type { AuditFilter } from "./log";
import { saveFile } from "./save";

type Props = { client: JudeClient; filter: AuditFilter; total: number };

export function ExportCsv({ client, filter, total }: Props) {
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<CsvAnswer | null>(null);

  async function download() {
    if (busy) return;
    setBusy(true);
    setAnswer(null);
    const result = await fetchAuditCsv(client, filter);
    setBusy(false);
    setAnswer(result);
    if (result.kind === "ok") saveFile(result.bytes, FILE_NAME, "text/csv");
  }

  return (
    <div>
      <button type="button" onClick={download} disabled={busy}>
        {busy ? t("aud.csv.downloading") : t("aud.csv.download")}
      </button>
      {answer?.kind === "ok" && (
        <p role="status" data-events={answer.events}>
          {t("aud.csv.saved")} {answer.events}
          {answer.events !== total && <> {t("aud.csv.changed")}</>}
        </p>
      )}
      {answer?.kind === "refused" && <GateList error={answer.error} />}
      {answer?.kind === "unavailable" && <p role="alert">{t("aud.csv.unavailable")}</p>}
      {answer?.kind === "malformed" && <p role="alert">{t("aud.csv.malformed")}</p>}
    </div>
  );
}
