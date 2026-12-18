"use client";

// FN-SCN-11 cleanup of a scan (TSK-SCN-11-U; FR-020, FR-021, FR-022, FR-023, DATA-16; ALG-22,
// ALG-15, ALG-43, ALG-53). Non-destructive and recorded: every cleanup is an op the technician
// added, replayed by the server from the scan in mm into the prepared scan; nothing is repaired
// silently. The technician selects faces on the current mesh (FN-UIX-05, resolved by the server
// on the full-resolution mesh) and removes them as an op; any op can be disabled or enabled
// again, and the last can be undone (it stays recorded). With every op disabled the prepared scan
// is the scan in mm itself. The server's refusals are shown as they are.
import { useEffect, useRef, useState } from "react";

import type { ErrorResponse, JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { GateList } from "../uix/GateList";
import { JobProgress } from "../uix/JobProgress";
import { RegionSelection } from "../uix/RegionSelection";
import { useScanRefresh } from "./scanRefresh";
import {
  fetchCleanup,
  removeFaces,
  setEnabled,
  undoLast,
  type Answer,
  type CleanupOp,
  type CleanupView,
} from "./cleanup";

const TYPE_LABEL: Record<string, MessageKey> = {
  "cleanup.remove_faces": "scn.cleanup.type.remove_faces",
  "cleanup.fill_holes": "scn.cleanup.type.fill_holes",
  "cleanup.decimate": "scn.cleanup.type.decimate",
};
const STATUS_LABEL: Record<string, MessageKey> = {
  pending: "scn.cleanup.status.pending",
  ok: "scn.cleanup.status.ok",
  skipped: "scn.cleanup.status.skipped",
  rejected: "scn.cleanup.status.rejected",
  failed: "scn.cleanup.status.failed",
  not_run: "scn.cleanup.status.not_run",
};

function detail(op: CleanupOp): string {
  const ids = op.params.face_ids;
  return Array.isArray(ids) ? `${t("scn.cleanup.faces")} ${ids.length}` : "";
}

export function CleanupPanel({ client, scanId }: { client: JudeClient; scanId: string }) {
  const [view, setView] = useState<Answer<CleanupView> | null>(null);
  const [reloads, setReloads] = useState(0);
  const { tick, changed } = useScanRefresh();
  const [selected, setSelected] = useState<number[]>([]);
  const [selectionRound, setSelectionRound] = useState(0); // a new mesh: a fresh selection
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState<ErrorResponse | null>(null);
  const [unavailable, setUnavailable] = useState(false);
  const keys = useRef(new Map<string, string>()); // one key per intended change, kept on retry

  useEffect(() => {
    let live = true;
    void fetchCleanup(client, scanId).then((next) => {
      if (live) setView(next);
    });
    return () => {
      live = false;
    };
  }, [client, scanId, reloads, tick]);

  if (view === null) return null;
  if (view.kind === "refused") return <GateList error={view.error} />;
  if (view.kind === "unavailable") return <p role="alert">{t("scn.cleanup.unavailable")}</p>;
  const v = view.value;
  const current = v.prepared_sha ?? v.scan_mm_sha;
  const active = v.ops.filter((o) => !o.undone);
  const pending = v.replay === "pending";
  const chosen = new Set(selected).size;

  async function change(intent: string, call: (key: string) => Promise<Answer<CleanupView>>) {
    if (busy) return;
    const key = keys.current.get(intent) ?? newIdempotencyKey();
    keys.current.set(intent, key);
    setBusy(true);
    setRefused(null);
    setUnavailable(false);
    const result = await call(key);
    setBusy(false);
    if (result.kind === "ok") {
      keys.current.delete(intent);
      setView(result);
      setSelected([]);
      setSelectionRound((n) => n + 1);
    } else if (result.kind === "refused") {
      setRefused(result.error);
    } else {
      setUnavailable(true);
    }
  }

  return (
    <section aria-labelledby="scan-cleanup-title" data-replay={v.replay}>
      <h2 id="scan-cleanup-title">{t("scn.cleanup.title")}</h2>
      <p>{t("scn.cleanup.explain")}</p>
      {v.scan_mm_sha === null ? (
        <p role="status">{t("scn.cleanup.noMm")}</p>
      ) : (
        <>
          <p role="status" data-current={current ?? ""}>
            {current === v.scan_mm_sha
              ? t("scn.cleanup.currentIsMm")
              : t("scn.cleanup.currentIsPrepared")}{" "}
            <code>{current}</code>
          </p>
          {pending && v.job_id !== null && (
            <JobProgress
              client={client}
              jobId={v.job_id}
              caseId={v.case_id}
              onDone={() => {
                setReloads((n) => n + 1);
                changed();
              }}
            />
          )}
          {v.replay === "rejected" && (
            <p role="alert" data-reason={v.reason_code ?? ""}>
              {t("scn.cleanup.replayRejected")} <code>{v.reason_code}</code>
            </p>
          )}
          {v.ops.length === 0 ? (
            <p>{t("scn.cleanup.none")}</p>
          ) : (
            <table>
              <thead>
                <tr>
                  <th scope="col">{t("scn.cleanup.seq")}</th>
                  <th scope="col">{t("scn.cleanup.type")}</th>
                  <th scope="col">{t("scn.cleanup.detail")}</th>
                  <th scope="col">{t("scn.cleanup.status")}</th>
                  <th scope="col">{t("scn.cleanup.enabled")}</th>
                </tr>
              </thead>
              <tbody>
                {v.ops.map((op) => (
                  <tr key={op.seq} data-seq={op.seq} data-undone={op.undone}>
                    <td>{op.seq}</td>
                    <td>{TYPE_LABEL[op.type] ? t(TYPE_LABEL[op.type]!) : op.type}</td>
                    <td>{detail(op)}</td>
                    <td>
                      {op.undone
                        ? t("scn.cleanup.undone")
                        : STATUS_LABEL[op.status]
                          ? t(STATUS_LABEL[op.status]!)
                          : op.status}
                      {op.reason_code && (
                        <>
                          {" "}
                          <code>{op.reason_code}</code>
                        </>
                      )}
                    </td>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`${t("scn.cleanup.enabled")} ${op.seq}`}
                        checked={op.enabled}
                        disabled={op.undone || busy}
                        onChange={(e) =>
                          void change(`${op.seq}:${e.target.checked}`, (key) =>
                            setEnabled(client, scanId, op.seq, e.target.checked, key),
                          )
                        }
                      />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <button
            type="button"
            disabled={busy || active.length === 0}
            onClick={() =>
              void change(`undo:${active.at(-1)?.seq}`, (key) => undoLast(client, scanId, key))
            }
          >
            {t("scn.cleanup.undo")}
          </button>
          {refused !== null && <GateList error={refused} caseId={v.case_id} />}
          {unavailable && <p role="alert">{t("scn.cleanup.unavailable")}</p>}
          <h3>{t("scn.cleanup.removeTitle")}</h3>
          <p>{t("scn.cleanup.removeExplain")}</p>
          <button
            type="button"
            disabled={busy || pending || chosen === 0}
            onClick={() =>
              void change(`remove:${current}:${selected.join(",")}`, (key) =>
                removeFaces(client, scanId, selected, key),
              )
            }
          >
            {t("scn.cleanup.remove")} {chosen}
          </button>
          {current !== null && (
            <RegionSelection
              key={`${current}:${selectionRound}`}
              client={client}
              caseId={v.case_id}
              sha={current}
              onChange={setSelected}
            />
          )}
        </>
      )}
    </section>
  );
}
