"use client";

// FN-SCN-04 length unit (TSK-SCN-04-U; FR-012, SAF-04; IDR-24). Shows the scan's extents under
// all four units side by side, none chosen in advance, and records the technician's statement.
// While the mm scan is being made the job's progress is shown; then the panel reloads. Every
// visible string comes from the message resources or the API; lengths use the configured
// display precision (FN-UIX-06).
import { useEffect, useRef, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { DisplaySettingsNotice, DisplaySettingsProvider, Num, Time } from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import { JobProgress } from "../uix/JobProgress";
import { UNITS, confirmUnit, fetchUnit, type Loaded, type ScanUnit, type Unit } from "./unit";
import { useScanRefresh } from "./scanRefresh";

const UNIT_LABEL: Record<Unit, MessageKey> = {
  mm: "scn.unit.mm",
  cm: "scn.unit.cm",
  m: "scn.unit.m",
  inch: "scn.unit.inch",
};

export function UnitPanel({ client, scanId }: { client: JudeClient; scanId: string }) {
  const [view, setView] = useState<Loaded<ScanUnit>>({ kind: "loading" });
  const [reloads, setReloads] = useState(0);
  const [chosen, setChosen] = useState<Unit | null>(null); // nothing preselected (IDR-24)
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Loaded<ScanUnit> | null>(null);
  const key = useRef(newIdempotencyKey());
  const { tick, changed } = useScanRefresh();

  useEffect(() => {
    let live = true;
    fetchUnit(client, scanId).then((next) => {
      if (live) setView(next);
    });
    return () => {
      live = false;
    };
  }, [client, scanId, reloads, tick]);

  function choose(unit: Unit) {
    setChosen(unit);
    setAnswer(null);
    key.current = newIdempotencyKey(); // another unit is another statement
  }

  async function confirm() {
    if (busy || chosen === null) return;
    setBusy(true);
    const result = await confirmUnit(client, scanId, chosen, key.current);
    setBusy(false);
    setAnswer(result);
    if (result.kind === "ok") setView(result);
  }

  if (view.kind === "loading") return null;
  if (view.kind === "refused") return <GateList error={view.error} />;
  if (view.kind === "unavailable") return <p role="alert">{t("scn.unit.unavailable")}</p>;
  const u = view.value;
  return (
    <DisplaySettingsProvider client={client}>
      <section>
        <h2>{t("scn.unit.title")}</h2>
        <DisplaySettingsNotice />
        {u.unit_confirmed && u.unit !== null ? (
          <p role="status" data-unit={u.unit}>
            {t("scn.unit.confirmed")} {t(UNIT_LABEL[u.unit])}{" "}
            {u.unit_confirmed_at !== null && <Time at={u.unit_confirmed_at} />}
          </p>
        ) : u.unit_pending && u.job_id !== null ? (
          <div data-pending>
            <p role="status">
              {t("scn.unit.pending")} {u.unit !== null && t(UNIT_LABEL[u.unit])}
            </p>
            <JobProgress
              client={client}
              jobId={u.job_id}
              caseId={u.case_id}
              onDone={() => {
                setReloads((n) => n + 1);
                changed();
              }}
            />
          </div>
        ) : !u.case_confirmed ? (
          <p role="status">{t("scn.unit.caseFirst")}</p>
        ) : u.candidates.length === 0 ? (
          <p role="status">{t("scn.unit.noExtents")}</p>
        ) : (
          <fieldset>
            <legend>{t("scn.unit.question")}</legend>
            <table>
              <thead>
                <tr>
                  <th scope="col">{t("scn.unit.unit")}</th>
                  <th scope="col">{t("scn.unit.extents")}</th>
                </tr>
              </thead>
              <tbody>
                {UNITS.map((unit) => {
                  const c = u.candidates.find((x) => x.unit === unit);
                  return (
                    <tr key={unit} data-candidate={unit}>
                      <td>
                        <label>
                          <input
                            type="radio"
                            name="unit"
                            value={unit}
                            checked={chosen === unit}
                            onChange={() => choose(unit)}
                          />
                          {t(UNIT_LABEL[unit])}
                        </label>
                      </td>
                      <td>
                        {c?.extents_mm.map((e, i) => (
                          <span key={i}>
                            {i > 0 && " × "}
                            <Num value={e} kind="length_mm" />
                          </span>
                        ))}{" "}
                        {t("scn.unit.mmSuffix")}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <button type="button" onClick={confirm} disabled={busy || chosen === null}>
              {busy ? t("scn.unit.submitting") : t("scn.unit.submit")}
            </button>
          </fieldset>
        )}
        {answer?.kind === "refused" && <GateList error={answer.error} caseId={u.case_id} />}
        {answer?.kind === "unavailable" && <p role="alert">{t("scn.unit.unavailableSubmit")}</p>}
      </section>
    </DisplaySettingsProvider>
  );
}
