"use client";

// FN-CAS-02 case list (TSK-CAS-02-U). Search by the start of a case ID or clinic reference;
// archived cases only on request. Every visible string comes from the message resources or the
// API (NFR-05, VER-09); times are shown in the clinic's zone (FN-UIX-06).
import { useEffect, useState, type FormEvent } from "react";

import type { JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { DisplaySettingsNotice, DisplaySettingsProvider, Time } from "../uix/displaySettings";
import { GateList } from "../uix/GateList";
import { clinicRefLength } from "./createCase";
import { QUERY_MAX, listCases, type CaseRow, type Loaded } from "./cases";

export function CaseList({ client }: { client: JudeClient }) {
  const [text, setText] = useState("");
  const [query, setQuery] = useState({ q: "", archived: false });
  const [rows, setRows] = useState<Loaded<CaseRow[]>>({ kind: "loading" });

  useEffect(() => {
    let live = true;
    listCases(client, query.q, query.archived).then((next) => {
      if (live) setRows(next);
    });
    return () => {
      live = false;
    };
  }, [client, query]);

  const tooLong = clinicRefLength(text.trim()) > QUERY_MAX;

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!tooLong) setQuery((now) => ({ ...now, q: text }));
  }

  return (
    <DisplaySettingsProvider client={client}>
      <section>
        <h1>{t("cas.list.title")}</h1>
        <form onSubmit={search} role="search" noValidate>
          <label htmlFor="case-search">{t("cas.list.search")}</label>
          <input
            id="case-search"
            name="q"
            autoComplete="off"
            value={text}
            onChange={(e) => setText(e.target.value)}
            aria-invalid={tooLong}
          />
          <button type="submit" disabled={tooLong}>
            {t("cas.list.find")}
          </button>
          <label>
            <input
              type="checkbox"
              checked={query.archived}
              onChange={(e) => setQuery((now) => ({ ...now, archived: e.target.checked }))}
            />
            {t("cas.list.includeArchived")}
          </label>
        </form>
        {tooLong && <p role="alert">{t("cas.list.searchTooLong")}</p>}
        <DisplaySettingsNotice />
        {rows.kind === "refused" && <GateList error={rows.error} />}
        {rows.kind === "unavailable" && <p role="alert">{t("cas.list.unavailable")}</p>}
        {rows.kind === "ok" && rows.value.length === 0 && <p role="status">{t("cas.list.none")}</p>}
        {rows.kind === "ok" && rows.value.length > 0 && (
          <table>
            <thead>
              <tr>
                <th scope="col">{t("cas.list.caseId")}</th>
                <th scope="col">{t("cas.list.clinicRef")}</th>
                <th scope="col">{t("cas.list.status")}</th>
                <th scope="col">{t("cas.list.created")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.value.map((row) => (
                <tr key={row.case_id} data-case={row.case_id}>
                  <td>
                    <a href={`/cases/${encodeURIComponent(row.case_id)}/case`}>{row.case_id}</a>
                  </td>
                  <td>{row.clinic_ref ?? ""}</td>
                  <td>
                    {t(row.status === "active" ? "cas.status.active" : "cas.status.archived")}
                  </td>
                  <td>
                    <Time at={row.created_at} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </DisplaySettingsProvider>
  );
}
