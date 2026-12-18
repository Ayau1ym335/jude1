"use client";

// FN-SCN-05 integrity report panel W02 (TSK-SCN-05-U; FR-013, FR-171, UR-08; IDR-22). Shows the
// scan's integrity metrics as the worker measured them, before landmarks or measurements are
// possible: the counts, the closure and orientation facts, the bounding box and the longest
// boundary loop (lengths at the configured display precision), with the kernel version. While
// the report is being made the job's progress is shown, then the panel reloads. A report that
// could not be made shows its reason, never zeros. The panel states facts about the geometry
// only; it does not judge them (FR-082).
import { useEffect, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { DisplaySettingsNotice, DisplaySettingsProvider, Num } from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import { JobProgress } from "../uix/JobProgress";
import { COUNTS, FLAGS, fetchIntegrity, type Loaded } from "./integrity";
import { useScanRefresh } from "./scanRefresh";

type Shown =
  | (typeof COUNTS)[number]
  | (typeof FLAGS)[number]
  | "longest_loop_mm"
  | "bbox_mm"
  | "kernel_version";

const LABEL: Record<Shown, MessageKey> = {
  triangles: "scn.integrity.metric.triangles",
  vertices: "scn.integrity.metric.vertices",
  components: "scn.integrity.metric.components",
  boundary_loops: "scn.integrity.metric.boundary_loops",
  non_manifold_edges: "scn.integrity.metric.non_manifold_edges",
  non_manifold_vertices: "scn.integrity.metric.non_manifold_vertices",
  isolated_vertices: "scn.integrity.metric.isolated_vertices",
  degenerate_faces: "scn.integrity.metric.degenerate_faces",
  inconsistent_edges: "scn.integrity.metric.inconsistent_edges",
  self_intersecting_pairs: "scn.integrity.metric.self_intersecting_pairs",
  euler_characteristic: "scn.integrity.metric.euler_characteristic",
  watertight: "scn.integrity.metric.watertight",
  orientation_consistent: "scn.integrity.metric.orientation_consistent",
  longest_loop_mm: "scn.integrity.metric.longest_loop_mm",
  bbox_mm: "scn.integrity.metric.bbox_mm",
  kernel_version: "scn.integrity.metric.kernel_version",
};
const label = (name: Shown): string => t(LABEL[name]);

const REASON: Record<string, MessageKey> = {
  SELF_INTERSECTION_TIMEOUT: "scn.integrity.reason.SELF_INTERSECTION_TIMEOUT",
  PARAM_NOT_SET: "scn.integrity.reason.PARAM_NOT_SET",
};

function reasonText(code: string): string {
  return t(REASON[code] ?? "scn.integrity.reason.other");
}

export function IntegrityPanel({ client, scanId }: { client: JudeClient; scanId: string }) {
  const [view, setView] = useState<Loaded>({ kind: "loading" });
  const [reloads, setReloads] = useState(0);
  const { tick, changed } = useScanRefresh();

  useEffect(() => {
    let live = true;
    void fetchIntegrity(client, scanId).then((next) => {
      if (live) setView(next);
    });
    return () => {
      live = false;
    };
  }, [client, scanId, reloads, tick]);

  if (view.kind === "loading") return null;
  if (view.kind === "refused") return <GateList error={view.error} />;
  if (view.kind === "unavailable") return <p role="alert">{t("scn.integrity.unavailable")}</p>;
  const v = view.value;
  const report = (v.report ?? {}) as Record<string, unknown>;
  const num = (name: string) =>
    typeof report[name] === "number" ? (report[name] as number) : null;
  const bbox = Array.isArray(report.bbox_mm) ? (report.bbox_mm as number[]) : null;
  const longest = num("longest_loop_mm");

  return (
    <DisplaySettingsProvider client={client}>
      <section aria-labelledby="scan-integrity-title" data-state={v.state}>
        <h2 id="scan-integrity-title">{t("scn.integrity.title")}</h2>
        {v.state === "none" && <p role="status">{t("scn.integrity.none")}</p>}
        {v.state === "pending" && v.job_id !== null && (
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
        {v.state === "failed" && (
          <div role="alert" data-reason={v.reason_code ?? ""}>
            <p>{t("scn.integrity.failed")}</p>
            <p>
              {reasonText(v.reason_code ?? "")} <code>{v.reason_code ?? ""}</code>
            </p>
          </div>
        )}
        {v.state === "reported" && (
          <>
            <DisplaySettingsNotice />
            <p>{t("scn.integrity.geometryOnly")}</p>
            <table>
              <tbody>
                {COUNTS.map((name) => (
                  <tr key={name} data-metric={name}>
                    <th scope="row">{label(name)}</th>
                    <td>{num(name) ?? t("scn.integrity.absent")}</td>
                  </tr>
                ))}
                {FLAGS.map((name) => (
                  <tr key={name} data-metric={name}>
                    <th scope="row">{label(name)}</th>
                    <td>
                      {typeof report[name] === "boolean"
                        ? t(report[name] ? "scn.integrity.yes" : "scn.integrity.no")
                        : t("scn.integrity.absent")}
                    </td>
                  </tr>
                ))}
                <tr data-metric="longest_loop_mm">
                  <th scope="row">{label("longest_loop_mm")}</th>
                  <td>
                    {longest === null ? (
                      t("scn.integrity.absent")
                    ) : (
                      <Num value={longest} kind="length_mm" />
                    )}
                  </td>
                </tr>
                <tr data-metric="bbox_mm">
                  <th scope="row">{label("bbox_mm")}</th>
                  <td>
                    {bbox === null
                      ? t("scn.integrity.absent")
                      : bbox.map((e, i) => (
                          <span key={i}>
                            {i > 0 && " × "}
                            <Num value={e} kind="length_mm" />
                          </span>
                        ))}
                  </td>
                </tr>
                <tr data-metric="kernel_version">
                  <th scope="row">{label("kernel_version")}</th>
                  <td>
                    <code>{String(report.kernel_version ?? "")}</code>
                  </td>
                </tr>
              </tbody>
            </table>
          </>
        )}
      </section>
    </DisplaySettingsProvider>
  );
}
