"use client";

// W02 quality gate of a scan (TSK-SCN-10-U, also the UI of FN-SCN-06 and FN-SCN-07; FR-014,
// SAF-05, DATA-17, DATA-22). Shows the gate's result per configured metric as the server computed
// it; lets the technician override a warning with a recorded reason (every warned metric
// acknowledged, a reason of at least 10 characters, a category from the clinic's list); and
// records the scan's outcome tag (accepted, accepted with override, rescanned with a category and
// the superseding scan). Nothing is preselected and nothing is judged here: the metrics are
// geometry facts, the thresholds and categories are the clinic's configuration, and every rule
// is enforced by the server, whose refusals are shown as they are.
import { useEffect, useRef, useState } from "react";

import type { ErrorResponse, JudeClient } from "@jude/contracts";

import { t, type MessageKey } from "../../i18n";
import { fetchContents, type CaseObject } from "../cas/cases";
import { newIdempotencyKey } from "../cas/createCase";
import { GateList } from "../uix/GateList";
import { JobProgress } from "../uix/JobProgress";
import { useScanRefresh } from "./scanRefresh";
import {
  REASON_MAX_CHARS,
  REASON_MIN_CHARS,
  fetchCategories,
  fetchGate,
  fetchOutcome,
  overrideWarning,
  tagOutcome,
  type Answer,
  type GateView,
  type Outcome,
  type ReasonCategories,
  type Tag,
} from "./gate";

const METRIC: Record<string, MessageKey> = {
  boundary_edges: "scn.gate.metric.boundary_edges",
  boundary_loops: "scn.gate.metric.boundary_loops",
  longest_boundary_perimeter_mm: "scn.gate.metric.longest_boundary_perimeter_mm",
  non_manifold_edges: "scn.gate.metric.non_manifold_edges",
  non_manifold_vertices: "scn.gate.metric.non_manifold_vertices",
  degenerate_faces: "scn.gate.metric.degenerate_faces",
  components: "scn.gate.metric.components",
  inconsistent_edges: "scn.gate.metric.inconsistent_edges",
  self_intersecting_pairs: "scn.gate.metric.self_intersecting_pairs",
};
const RESULT: Record<string, MessageKey> = {
  pass: "scn.gate.result.pass",
  warn: "scn.gate.result.warn",
  block: "scn.gate.result.block",
};
const STATE: Record<string, MessageKey> = {
  none: "scn.gate.state.none",
  pending: "scn.gate.state.pending",
  pass: "scn.gate.state.pass",
  warn: "scn.gate.state.warn",
  block: "scn.gate.state.block",
  failed: "scn.gate.state.failed",
};
const TAG: Record<Tag, MessageKey> = {
  accepted: "scn.outcome.tag.accepted",
  accepted_with_override: "scn.outcome.tag.accepted_with_override",
  rescanned: "scn.outcome.tag.rescanned",
};
const TAGS: readonly Tag[] = ["accepted", "accepted_with_override", "rescanned"];

const metricLabel = (m: string) => (METRIC[m] ? t(METRIC[m]!) : m);
const chars = (s: string) => Array.from(s.trim()).length;

type Failure = { kind: "refused"; error: ErrorResponse } | { kind: "unavailable" } | null;

function FailureNotice({ failure, caseId }: { failure: Failure; caseId?: string }) {
  if (failure?.kind === "refused") return <GateList error={failure.error} caseId={caseId} />;
  if (failure?.kind === "unavailable") return <p role="alert">{t("scn.gate.unavailable")}</p>;
  return null;
}

/** One key per intended write, kept across its retries. */
function useKeys() {
  const keys = useRef(new Map<string, string>());
  return {
    get(intent: string) {
      const key = keys.current.get(intent) ?? newIdempotencyKey();
      keys.current.set(intent, key);
      return key;
    },
    done(intent: string) {
      keys.current.delete(intent);
    },
  };
}

export function QualityGatePanel({ client, scanId }: { client: JudeClient; scanId: string }) {
  const [gate, setGate] = useState<Answer<GateView> | null>(null);
  const [outcome, setOutcome] = useState<Answer<Outcome> | null>(null);
  const [categories, setCategories] = useState<Answer<ReasonCategories> | null>(null);
  const [reloads, setReloads] = useState(0);
  const { tick, changed } = useScanRefresh();

  useEffect(() => {
    let live = true;
    void Promise.all([fetchGate(client, scanId), fetchOutcome(client, scanId)]).then(([g, o]) => {
      if (!live) return;
      setGate(g);
      setOutcome(o);
    });
    return () => {
      live = false;
    };
  }, [client, scanId, reloads, tick]);

  useEffect(() => {
    let live = true;
    void fetchCategories(client).then((c) => {
      if (live) setCategories(c);
    });
    return () => {
      live = false;
    };
  }, [client]);

  if (gate === null) return null;
  if (gate.kind !== "ok") return <FailureNotice failure={gate} />;
  const g = gate.value;
  const reload = () => {
    setReloads((n) => n + 1);
    changed();
  };
  const warned = (g.per_metric ?? []).filter((m) => m.result === "warn").map((m) => m.metric);

  return (
    <section aria-labelledby="scan-gate-title" data-state={g.state}>
      <h2 id="scan-gate-title">{t("scn.gate.title")}</h2>
      <p role="status">{t(STATE[g.state]!)}</p>
      {g.state === "pending" && g.job_id !== null && (
        <JobProgress client={client} jobId={g.job_id} caseId={g.case_id} onDone={reload} />
      )}
      {g.state === "failed" && (
        <p role="alert" data-reason={g.reason_code ?? ""}>
          {t(g.reason_code === "CONFIG_NOT_SET" ? "scn.gate.notConfigured" : "scn.gate.failed")}{" "}
          <code>{g.reason_code}</code>
        </p>
      )}
      {g.per_metric && g.per_metric.length > 0 && (
        <table>
          <thead>
            <tr>
              <th scope="col">{t("scn.gate.metric")}</th>
              <th scope="col">{t("scn.gate.value")}</th>
              <th scope="col">{t("scn.gate.threshold")}</th>
              <th scope="col">{t("scn.gate.result")}</th>
            </tr>
          </thead>
          <tbody>
            {g.per_metric.map((m) => (
              <tr key={m.metric} data-metric={m.metric} data-result={m.result}>
                <th scope="row">{metricLabel(m.metric)}</th>
                <td>{m.value}</td>
                <td>{m.threshold}</td>
                <td>{t(RESULT[m.result]!)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p>{t("scn.gate.geometryOnly")}</p>
      {g.state === "warn" && g.override && (
        <p role="status" data-override={g.override.id}>
          {t("scn.gate.overridden")} {g.override.metrics.map(metricLabel).join(", ")} ·{" "}
          {t("scn.gate.category")}: {g.override.category}
        </p>
      )}
      {g.state === "warn" && !g.override && (
        <OverrideForm
          client={client}
          scanId={scanId}
          caseId={g.case_id}
          warned={warned}
          categories={categories}
          onDone={reload}
        />
      )}
      <OutcomeSection
        client={client}
        scanId={scanId}
        gate={g}
        outcome={outcome}
        categories={categories}
        onTagged={(o) => setOutcome({ kind: "ok", value: o })}
      />
    </section>
  );
}

function CategorySelect({
  id,
  categories,
  value,
  onChange,
}: {
  id: string;
  categories: Answer<ReasonCategories> | null;
  value: string;
  onChange: (v: string) => void;
}) {
  if (categories?.kind === "refused") return <GateList error={categories.error} />;
  if (categories?.kind !== "ok") return null;
  return (
    <>
      <label htmlFor={id}>{t("scn.gate.category")}</label>
      <select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{t("scn.gate.chooseCategory")}</option>
        {categories.value.categories.map((c) => (
          <option key={c.code} value={c.code}>
            {c.name_ru}
          </option>
        ))}
      </select>
    </>
  );
}

type OverrideProps = {
  client: JudeClient;
  scanId: string;
  caseId: string;
  warned: string[];
  categories: Answer<ReasonCategories> | null;
  onDone: () => void;
};

function OverrideForm({ client, scanId, caseId, warned, categories, onDone }: OverrideProps) {
  const [acknowledged, setAcknowledged] = useState<string[]>([]);
  const [reason, setReason] = useState("");
  const [category, setCategory] = useState("");
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure>(null);
  const keys = useKeys();

  const ready =
    warned.every((m) => acknowledged.includes(m)) &&
    chars(reason) >= REASON_MIN_CHARS &&
    chars(reason) <= REASON_MAX_CHARS &&
    category !== "";

  async function submit() {
    if (busy || !ready) return;
    const body = { metrics: warned, reason: reason.trim(), category };
    const intent = JSON.stringify(body);
    setBusy(true);
    setFailure(null);
    const result = await overrideWarning(client, scanId, body, keys.get(intent));
    setBusy(false);
    if (result.kind === "ok") {
      keys.done(intent);
      onDone();
    } else {
      setFailure(result);
    }
  }

  return (
    <fieldset>
      <legend>{t("scn.gate.overrideTitle")}</legend>
      <p>{t("scn.gate.overrideExplain")}</p>
      {warned.map((m) => (
        <label key={m}>
          <input
            type="checkbox"
            checked={acknowledged.includes(m)}
            onChange={(e) =>
              setAcknowledged(
                e.target.checked ? [...acknowledged, m] : acknowledged.filter((a) => a !== m),
              )
            }
          />
          {t("scn.gate.acknowledge")} {metricLabel(m)}
        </label>
      ))}
      <label htmlFor="gate-override-reason">{t("scn.gate.reason")}</label>
      <textarea
        id="gate-override-reason"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        aria-describedby="gate-override-reason-hint"
      />
      <p id="gate-override-reason-hint">
        {t("scn.gate.reasonHint")} {REASON_MIN_CHARS} · {chars(reason)}
      </p>
      <CategorySelect
        id="gate-override-category"
        categories={categories}
        value={category}
        onChange={setCategory}
      />
      <button type="button" onClick={submit} disabled={busy || !ready}>
        {t("scn.gate.override")}
      </button>
      <FailureNotice failure={failure} caseId={caseId} />
    </fieldset>
  );
}

type OutcomeProps = {
  client: JudeClient;
  scanId: string;
  gate: GateView;
  outcome: Answer<Outcome> | null;
  categories: Answer<ReasonCategories> | null;
  onTagged: (o: Outcome) => void;
};

function allowed(tag: Tag, gate: GateView): boolean {
  if (tag === "accepted") return gate.state === "pass";
  if (tag === "accepted_with_override") return gate.state === "warn" && gate.override !== null;
  return gate.state === "pass" || gate.state === "warn" || gate.state === "block";
}

function OutcomeSection({ client, scanId, gate, outcome, categories, onTagged }: OutcomeProps) {
  const [tag, setTag] = useState<Tag | null>(null); // nothing preselected
  const [category, setCategory] = useState("");
  const [superseding, setSuperseding] = useState("");
  const [scans, setScans] = useState<CaseObject[]>([]);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure>(null);
  const keys = useKeys();

  useEffect(() => {
    if (tag !== "rescanned") return;
    let live = true;
    void fetchContents(client, gate.case_id).then((c) => {
      if (live && c.kind === "ok") {
        setScans(c.value.objects.filter((o) => o.type === "scan" && o.id !== scanId));
      }
    });
    return () => {
      live = false;
    };
  }, [client, gate.case_id, scanId, tag]);

  if (outcome?.kind !== "ok") return <FailureNotice failure={outcome} />;
  const current = outcome.value;
  const rescanned = tag === "rescanned";
  const ready = tag !== null && (!rescanned || (category !== "" && superseding !== ""));

  async function submit() {
    if (busy || !ready || tag === null) return;
    const body = rescanned ? { tag, category, superseding_scan_id: superseding } : { tag };
    const intent = JSON.stringify(body);
    setBusy(true);
    setFailure(null);
    const result = await tagOutcome(client, scanId, body, keys.get(intent));
    setBusy(false);
    if (result.kind === "ok") {
      keys.done(intent);
      setTag(null);
      onTagged(result.value);
    } else {
      setFailure(result);
    }
  }

  return (
    <fieldset>
      <legend>{t("scn.outcome.title")}</legend>
      <p role="status" data-tag={current.tag ?? ""}>
        {current.tag === null ? t("scn.outcome.none") : t(TAG[current.tag])}
        {current.tag === "rescanned" && (
          <>
            {" "}
            · {t("scn.gate.category")}: {current.category} · {t("scn.outcome.superseding")}:{" "}
            <code>{current.superseding_scan_id}</code>
          </>
        )}
      </p>
      {gate.state === "pass" || gate.state === "warn" || gate.state === "block" ? (
        <>
          {TAGS.map((option) => (
            <label key={option}>
              <input
                type="radio"
                name={`outcome-${scanId}`}
                checked={tag === option}
                disabled={!allowed(option, gate)}
                onChange={() => setTag(option)}
              />
              {t(TAG[option])}
            </label>
          ))}
          {rescanned && (
            <>
              <CategorySelect
                id="outcome-category"
                categories={categories}
                value={category}
                onChange={setCategory}
              />
              <label htmlFor="outcome-superseding">{t("scn.outcome.superseding")}</label>
              <select
                id="outcome-superseding"
                value={superseding}
                onChange={(e) => setSuperseding(e.target.value)}
              >
                <option value="">{t("scn.outcome.chooseScan")}</option>
                {scans.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.id}
                  </option>
                ))}
              </select>
            </>
          )}
          <button type="button" onClick={submit} disabled={busy || !ready}>
            {t("scn.outcome.save")}
          </button>
        </>
      ) : (
        <p>{t("scn.outcome.afterGate")}</p>
      )}
      <FailureNotice failure={failure} caseId={gate.case_id} />
    </fieldset>
  );
}
