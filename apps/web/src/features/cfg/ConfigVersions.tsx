"use client";

// FN-CFG-03 configuration versions and second-person approval (TSK-CFG-03-U; FR-141, DEC-020).
// Every version with its state; any version's changes can be inspected section by section. A
// version waiting for a second person can be approved or refused by a user other than its
// publisher (the server enforces that and records an attempt). Neither decision is preselected;
// a refusal needs a reason. Nothing here judges the values: the reviewer reads the change.
import { useEffect, useRef, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { DisplaySettingsNotice, DisplaySettingsProvider, Time } from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import type { Answer } from "./config";
import { sectionLabel } from "./labels";
import { NOT_SET } from "./schemaForm";
import {
  REASON_MAX,
  decideVersion,
  getVersion,
  listVersions,
  type Decided,
  type Decision,
  type VersionDetail,
  type VersionSummary,
} from "./versions";

const STATE: Record<string, MessageKey> = {
  active: "cfg.versions.state.active",
  superseded: "cfg.versions.state.superseded",
  pending_approval: "cfg.versions.state.pending",
  refused: "cfg.versions.state.refused",
};

function Failure({ answer }: { answer: Answer<unknown> | null }) {
  if (answer?.kind === "refused") return <GateList error={answer.error} />;
  if (answer?.kind === "unavailable") return <p role="alert">{t("cfg.unavailable")}</p>;
  return null;
}

export function ConfigVersions({ client }: { client: JudeClient }) {
  const [versions, setVersions] = useState<Answer<VersionSummary[]> | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const [decided, setDecided] = useState<Decided | null>(null);
  const [reloads, setReloads] = useState(0);

  useEffect(() => {
    let live = true;
    void listVersions(client).then((answer) => {
      if (live) setVersions(answer);
    });
    return () => {
      live = false;
    };
  }, [client, reloads]);

  if (versions === null) return null;
  if (versions.kind !== "ok") return <Failure answer={versions} />;
  return (
    <DisplaySettingsProvider client={client}>
      <section>
        <h1>{t("cfg.versions.title")}</h1>
        <DisplaySettingsNotice />
        {decided !== null && (
          <p role="status" data-decided={decided.state}>
            {t("cfg.versions.decidedPrefix")} {decided.version}:{" "}
            {t(
              decided.state === "active"
                ? "cfg.versions.decided.active"
                : "cfg.versions.decided.refused",
            )}
            {decided.state === "active" && (
              <>
                {" "}
                {t("cfg.published.reapproval")}: {decided.reapproval_flagged}
              </>
            )}
          </p>
        )}
        {versions.value.length === 0 ? (
          <p role="status">{t("cfg.versions.none")}</p>
        ) : (
          <table>
            <thead>
              <tr>
                <th scope="col">{t("cfg.versions.version")}</th>
                <th scope="col">{t("cfg.versions.state")}</th>
                <th scope="col">{t("cfg.published.controlled")}</th>
                <th scope="col">{t("cfg.publish.changed")}</th>
                <th scope="col">{t("cfg.versions.publishedAt")}</th>
                <th scope="col">{t("cfg.versions.comment")}</th>
                <th scope="col">{t("cfg.versions.decision")}</th>
                <th scope="col" />
              </tr>
            </thead>
            <tbody>
              {versions.value.map((v) => (
                <tr key={v.version} data-version={v.version} data-state={v.state}>
                  <td>
                    {v.version}
                    {v.test_only && <> ({t("cfg.versions.testOnly")})</>}
                  </td>
                  <td>{STATE[v.state] ? t(STATE[v.state]!) : v.state}</td>
                  <td>{t(v.controlled ? "cfg.yes" : "cfg.no")}</td>
                  <td>{v.changed_sections.map(sectionLabel).join(", ")}</td>
                  <td>
                    <Time at={v.published_at} />
                  </td>
                  <td>{v.comment ?? ""}</td>
                  <td>{v.decision_reason ?? ""}</td>
                  <td>
                    <button
                      type="button"
                      onClick={() => setOpen(open === v.version ? null : v.version)}
                    >
                      {t(
                        v.state === "pending_approval"
                          ? "cfg.versions.review"
                          : "cfg.versions.show",
                      )}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {open !== null && (
          <VersionPanel
            key={open}
            client={client}
            version={open}
            onDecided={(result) => {
              setDecided(result);
              setOpen(null);
              setReloads((n) => n + 1);
            }}
          />
        )}
      </section>
    </DisplaySettingsProvider>
  );
}

function Value({ value }: { value: unknown }) {
  return value === NOT_SET ? (
    <em>{t("cfg.state.notSet")}</em>
  ) : (
    <code>{JSON.stringify(value)}</code>
  );
}

type PanelProps = { client: JudeClient; version: number; onDecided: (d: Decided) => void };

function VersionPanel({ client, version, onDecided }: PanelProps) {
  const [detail, setDetail] = useState<Answer<VersionDetail> | null>(null);

  useEffect(() => {
    let live = true;
    void getVersion(client, version).then((answer) => {
      if (live) setDetail(answer);
    });
    return () => {
      live = false;
    };
  }, [client, version]);

  if (detail === null) return null;
  if (detail.kind !== "ok") return <Failure answer={detail} />;
  const v = detail.value;
  const changes = Object.entries((v.diff ?? {}) as Record<string, { from: unknown; to: unknown }>);
  return (
    <section aria-labelledby="cfg-version-title" data-version={v.version}>
      <h2 id="cfg-version-title">
        {t("cfg.versions.version")} {v.version}
      </h2>
      <p>
        {t("cfg.published.diffSha")}: <code>{v.diff_sha ?? ""}</code>
      </p>
      <table>
        <thead>
          <tr>
            <th scope="col">{t("cfg.versions.section")}</th>
            <th scope="col">{t("cfg.versions.from")}</th>
            <th scope="col">{t("cfg.versions.to")}</th>
          </tr>
        </thead>
        <tbody>
          {changes.map(([name, change]) => (
            <tr key={name} data-section={name}>
              <th scope="row">{sectionLabel(name)}</th>
              <td>
                <Value value={change.from} />
              </td>
              <td>
                <Value value={change.to} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {v.state === "pending_approval" && (
        <DecisionForm client={client} version={v.version} onDecided={onDecided} />
      )}
    </section>
  );
}

function DecisionForm({ client, version, onDecided }: PanelProps) {
  const [decision, setDecision] = useState<Decision | null>(null); // nothing preselected
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<Answer<Decided> | null>(null);
  const keys = useRef(new Map<string, string>()); // per (decision, reason), kept on retry

  const length = Array.from(reason.trim()).length;
  const tooLong = length > REASON_MAX;
  const ready = decision !== null && !tooLong && (decision === "approve" || length > 0);

  async function submit() {
    if (busy || !ready || decision === null) return;
    const intent = `${decision}:${reason.trim()}`;
    const key = keys.current.get(intent) ?? newIdempotencyKey();
    keys.current.set(intent, key);
    setBusy(true);
    const result = await decideVersion(client, version, decision, reason, key);
    setBusy(false);
    setAnswer(result);
    if (result.kind === "ok") onDecided(result.value);
  }

  return (
    <fieldset>
      <legend>{t("cfg.versions.decide")}</legend>
      <p>{t("cfg.versions.decideExplain")}</p>
      {(["approve", "refuse"] as const).map((option) => (
        <label key={option}>
          <input
            type="radio"
            name={`decision-${version}`}
            checked={decision === option}
            onChange={() => setDecision(option)}
          />
          {t(option === "approve" ? "cfg.versions.approve" : "cfg.versions.refuse")}
        </label>
      ))}
      <label htmlFor={`reason-${version}`}>
        {t(decision === "refuse" ? "cfg.versions.reasonRequired" : "cfg.versions.reason")}
      </label>
      <textarea
        id={`reason-${version}`}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        aria-invalid={tooLong}
      />
      {tooLong && (
        <p role="alert">
          {t("cfg.versions.reasonTooLong")} {REASON_MAX}
        </p>
      )}
      <button type="button" onClick={submit} disabled={busy || !ready}>
        {busy ? t("cfg.versions.sending") : t("cfg.versions.send")}
      </button>
      <Failure answer={answer} />
    </fieldset>
  );
}
