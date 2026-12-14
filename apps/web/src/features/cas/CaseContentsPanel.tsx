"use client";

// FN-CAS-02 case contents (TSK-CAS-02-U). The case header (status, consent-reference status,
// the real-data gate of the active configuration) and every object linked to the case, each with
// its type, version, creator and time (FS: four fields per row). A scan also shows the SHA-256
// of its original file (FN-SCN-12), so a download can be checked against it, and links to its
// page. Values come from the server; nothing is derived here. An active case can be archived
// from its header (FN-CAS-03, TSK-CAS-03-U); an archived one stays here, read-only.
import { useEffect, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { DisplaySettingsNotice, DisplaySettingsProvider, Time } from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import { ArchiveCase } from "./ArchiveCase";
import { fetchContents, type CaseContents, type CaseObject, type Loaded } from "./cases";

const TYPE_LABEL: Record<CaseObject["type"], MessageKey> = {
  scan: "cas.contents.type.scan",
  prescription: "cas.contents.type.prescription",
  landmark_set: "cas.contents.type.landmark_set",
  frame: "cas.contents.type.frame",
  measurement_set: "cas.contents.type.measurement_set",
  design_version: "cas.contents.type.design_version",
  approval: "cas.contents.type.approval",
  export: "cas.contents.type.export",
};

function gateState(value: CaseContents["case"]["real_patient_data_enabled"]): MessageKey {
  if (value === "NOT_SET") return "cas.contents.realData.notSet";
  return value ? "cas.contents.realData.enabled" : "cas.contents.realData.disabled";
}

export function CaseContentsPanel({ client, caseId }: { client: JudeClient; caseId: string }) {
  const [contents, setContents] = useState<Loaded<CaseContents>>({ kind: "loading" });
  const [reloads, setReloads] = useState(0);

  useEffect(() => {
    let live = true;
    fetchContents(client, caseId).then((next) => {
      if (live) setContents(next);
    });
    return () => {
      live = false;
    };
  }, [client, caseId, reloads]);

  if (contents.kind === "loading") return null;
  if (contents.kind === "refused") return <GateList error={contents.error} caseId={caseId} />;
  if (contents.kind === "unavailable") return <p role="alert">{t("cas.contents.unavailable")}</p>;
  const { case: header, objects } = contents.value;
  return (
    <DisplaySettingsProvider client={client}>
      <section>
        <h1>
          {t("cas.contents.title")} {header.case_id}
        </h1>
        <DisplaySettingsNotice />
        <dl>
          <dt>{t("cas.list.clinicRef")}</dt>
          <dd>{header.clinic_ref ?? ""}</dd>
          <dt>{t("cas.list.status")}</dt>
          <dd data-status={header.status}>
            {t(header.status === "active" ? "cas.status.active" : "cas.status.archived")}
            {header.archived_at !== null && (
              <>
                {" "}
                <Time at={header.archived_at} />
              </>
            )}
          </dd>
          <dt>{t("cas.contents.consent")}</dt>
          <dd data-consent={header.consent_references}>
            {header.consent_references === 0
              ? t("cas.contents.consentNone")
              : `${t("cas.contents.consentVersions")} ${header.consent_references}`}
          </dd>
          <dt>{t("cas.contents.realData")}</dt>
          <dd data-real-data={String(header.real_patient_data_enabled)}>
            {t(gateState(header.real_patient_data_enabled))}
          </dd>
        </dl>
        {header.status === "active" ? (
          <ArchiveCase
            client={client}
            caseId={header.case_id}
            onArchived={() => setReloads((n) => n + 1)}
          />
        ) : (
          <p role="status">{t("cas.archive.readOnly")}</p>
        )}
        {objects.length === 0 ? (
          <p role="status">{t("cas.contents.empty")}</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">{t("cas.contents.type")}</th>
                <th scope="col">{t("cas.contents.version")}</th>
                <th scope="col">{t("cas.contents.creator")}</th>
                <th scope="col">{t("cas.contents.time")}</th>
                <th scope="col">{t("cas.contents.sha256")}</th>
              </tr>
            </thead>
            <tbody>
              {objects.map((o) => (
                <tr key={`${o.type}-${o.id}`} data-object={o.id} data-type={o.type}>
                  <td>
                    {o.type === "scan" ? (
                      <a
                        href={`/cases/${encodeURIComponent(header.case_id)}/scans/${encodeURIComponent(o.id)}`}
                      >
                        {t(TYPE_LABEL[o.type])}
                      </a>
                    ) : (
                      t(TYPE_LABEL[o.type])
                    )}
                  </td>
                  <td>{o.version}</td>
                  <td>{o.created_by_name ?? o.created_by}</td>
                  <td>
                    <Time at={o.created_at} />
                  </td>
                  <td>{o.sha256 !== null && <code data-sha256>{o.sha256}</code>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </DisplaySettingsProvider>
  );
}
