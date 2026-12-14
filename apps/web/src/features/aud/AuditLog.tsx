"use client";

// FN-AUD-04 audit log view (TSK-AUD-04-U; FR-122, NFR-08). The clinic admin inspects who did
// what: events newest first, filtered by case, user, event type and a range of days in the
// clinic's time zone, with the total that match. Values are the server's and are shown as
// stored (times in the clinic's zone, summaries as recorded); nothing is interpreted here. The
// same filter downloads as CSV (FN-AUD-05, TSK-AUD-05-U).
import { useEffect, useState, type FormEvent } from "react";

import type { JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import {
  DisplaySettingsNotice,
  DisplaySettingsProvider,
  Time,
  useSettingsView,
} from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import {
  PAGE_SIZE,
  fetchAccounts,
  fetchAuditPage,
  type Account,
  type Answer,
  type AuditFilter,
  type AuditPage,
  type AuditRow,
} from "./log";
import { ExportCsv } from "./ExportCsv";
import { dayEndUtc, dayStartUtc } from "./range";

type Draft = { caseId: string; userId: string; type: string; from: string; to: string };
const EMPTY: Draft = { caseId: "", userId: "", type: "", from: "", to: "" };

export function AuditLog({ client }: { client: JudeClient }) {
  return (
    <DisplaySettingsProvider client={client}>
      <AuditLogView client={client} />
    </DisplaySettingsProvider>
  );
}

function toFilter(draft: Draft, timeZone: string | null): AuditFilter {
  const filter: AuditFilter = {};
  if (draft.caseId.trim() !== "") filter.case_id = draft.caseId.trim().toUpperCase();
  if (draft.userId !== "") filter.user_id = draft.userId;
  if (draft.type.trim() !== "") filter.type = draft.type.trim();
  if (timeZone !== null && draft.from !== "") filter.at_from = dayStartUtc(draft.from, timeZone);
  if (timeZone !== null && draft.to !== "") filter.at_to = dayEndUtc(draft.to, timeZone);
  return filter;
}

function AuditLogView({ client }: { client: JudeClient }) {
  const settings = useSettingsView();
  const timeZone = settings.kind === "ready" ? settings.settings.time_zone : null;
  const [draft, setDraft] = useState<Draft>(EMPTY);
  const [filter, setFilter] = useState<AuditFilter>({});
  const [page, setPage] = useState(1);
  const [answer, setAnswer] = useState<Answer<AuditPage> | null>(null);
  const [accounts, setAccounts] = useState<Account[]>([]);

  useEffect(() => {
    let live = true;
    void fetchAccounts(client).then((list) => {
      if (live) setAccounts(list);
    });
    return () => {
      live = false;
    };
  }, [client]);

  useEffect(() => {
    let live = true;
    void fetchAuditPage(client, filter, page).then((next) => {
      if (live) setAnswer(next);
    });
    return () => {
      live = false;
    };
  }, [client, filter, page]);

  // A day range needs the clinic's zone; without it the range is not sent (never the browser's).
  const needsZone = draft.from !== "" || draft.to !== "";
  const canApply = !needsZone || timeZone !== null;

  function apply(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!canApply) return;
    setFilter(toFilter(draft, timeZone));
    setPage(1);
  }

  function reset() {
    setDraft(EMPTY);
    setFilter({});
    setPage(1);
  }

  const field = (name: keyof Draft) => ({
    value: draft[name],
    onChange: (e: { target: { value: string } }) => setDraft({ ...draft, [name]: e.target.value }),
  });
  const names = new Map(accounts.map((a) => [a.id, `${a.display_name} (${a.login})`]));
  const page_ = answer?.kind === "ok" ? answer.value : null;
  const pages = page_ === null ? 0 : Math.max(1, Math.ceil(page_.total / PAGE_SIZE));
  const seenTypes = [...new Set(page_?.items.map((row) => row.type) ?? [])].sort();

  return (
    <section>
      <h1>{t("aud.log.title")}</h1>
      <DisplaySettingsNotice />
      <form onSubmit={apply} noValidate aria-label={t("aud.log.filters")}>
        <label htmlFor="aud-case">{t("aud.log.case")}</label>
        <input id="aud-case" autoComplete="off" {...field("caseId")} />
        <label htmlFor="aud-user">{t("aud.log.user")}</label>
        <select id="aud-user" {...field("userId")}>
          <option value="">{t("aud.log.anyUser")}</option>
          {accounts.map((a) => (
            <option key={a.id} value={a.id}>
              {names.get(a.id)}
            </option>
          ))}
        </select>
        <label htmlFor="aud-type">{t("aud.log.type")}</label>
        <input id="aud-type" autoComplete="off" list="aud-types" {...field("type")} />
        <datalist id="aud-types">
          {seenTypes.map((type) => (
            <option key={type} value={type} />
          ))}
        </datalist>
        <label htmlFor="aud-from">{t("aud.log.from")}</label>
        <input id="aud-from" type="date" {...field("from")} />
        <label htmlFor="aud-to">{t("aud.log.to")}</label>
        <input id="aud-to" type="date" {...field("to")} />
        {!canApply && <p role="status">{t("aud.log.zonePending")}</p>}
        <button type="submit" disabled={!canApply}>
          {t("aud.log.apply")}
        </button>{" "}
        <button type="button" onClick={reset}>
          {t("aud.log.reset")}
        </button>
      </form>
      {answer?.kind === "refused" && <GateList error={answer.error} />}
      {answer?.kind === "unavailable" && <p role="alert">{t("aud.log.unavailable")}</p>}
      {page_ !== null && (
        <>
          <p role="status" data-total={page_.total}>
            {t("aud.log.total")} {page_.total}
          </p>
          <ExportCsv
            key={JSON.stringify(filter)}
            client={client}
            filter={filter}
            total={page_.total}
          />
          {page_.items.length > 0 && (
            <table>
              <thead>
                <tr>
                  <th scope="col">{t("aud.log.seq")}</th>
                  <th scope="col">{t("aud.log.at")}</th>
                  <th scope="col">{t("aud.log.type")}</th>
                  <th scope="col">{t("aud.log.user")}</th>
                  <th scope="col">{t("aud.log.role")}</th>
                  <th scope="col">{t("aud.log.object")}</th>
                  <th scope="col">{t("aud.log.case")}</th>
                  <th scope="col">{t("aud.log.before")}</th>
                  <th scope="col">{t("aud.log.after")}</th>
                </tr>
              </thead>
              <tbody>
                {page_.items.map((row) => (
                  <Row key={row.seq} row={row} names={names} />
                ))}
              </tbody>
            </table>
          )}
          <nav aria-label={t("aud.log.pages")}>
            <button type="button" onClick={() => setPage(page - 1)} disabled={page <= 1}>
              {t("aud.log.newer")}
            </button>{" "}
            <span>
              {t("aud.log.page")} {page} / {pages}
            </span>{" "}
            <button type="button" onClick={() => setPage(page + 1)} disabled={page >= pages}>
              {t("aud.log.older")}
            </button>
          </nav>
        </>
      )}
    </section>
  );
}

function Summary({ value }: { value: AuditRow["summary_after"] }) {
  return value === null ? null : <code>{JSON.stringify(value)}</code>;
}

function Row({ row, names }: { row: AuditRow; names: Map<string, string> }) {
  const object =
    row.object_type === null
      ? ""
      : [
          row.object_type,
          row.object_id ?? "",
          row.object_version === null ? "" : `v${row.object_version}`,
        ]
          .filter((part) => part !== "")
          .join(" ");
  return (
    <tr data-seq={row.seq}>
      <td>{row.seq}</td>
      <td>
        <Time at={row.at_utc} />
      </td>
      <td>{row.type}</td>
      <td>
        {row.user_id === null ? t("aud.log.system") : (names.get(row.user_id) ?? row.user_id)}
      </td>
      <td>{row.role ?? ""}</td>
      <td>{object}</td>
      <td>
        {row.case_id !== null && (
          <a href={`/cases/${encodeURIComponent(row.case_id)}/case`}>{row.case_id}</a>
        )}
      </td>
      <td>
        <Summary value={row.summary_before} />
      </td>
      <td>
        <Summary value={row.summary_after} />
      </td>
    </tr>
  );
}
