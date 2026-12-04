"use client";

// FN-UIX-01 / SAF-01: the intended-use statement, shown verbatim with its approved version ID
// (sign-in and about screens; the report footer is the third location). The text comes only
// from the server's release file; until it is approved the screen says so, and nothing is
// written in its place.
import { t } from "../../i18n";
import type { AboutView } from "./about";

export function IntendedUse({ view }: { view: AboutView }) {
  if (view.kind === "loading") return <p aria-busy="true">{t("about.loading")}</p>;
  if (view.kind === "unavailable") return <p role="status">{t("about.unavailable")}</p>;
  const statement = view.about.intended_use;
  if (statement.status !== "approved" || !statement.text_ru) {
    return (
      <section aria-labelledby="intended-use-title" data-statement="not-set">
        <h2 id="intended-use-title">{t("about.intendedUseTitle")}</h2>
        <p role="status">{t("about.intendedUseNotApproved")}</p>
      </section>
    );
  }
  return (
    <section aria-labelledby="intended-use-title" data-statement={statement.version_id ?? ""}>
      <h2 id="intended-use-title">{t("about.intendedUseTitle")}</h2>
      <p style={{ whiteSpace: "pre-wrap" }}>{statement.text_ru}</p>
      <p>
        {t("about.statementVersion")} <span data-version>{statement.version_id}</span>
      </p>
    </section>
  );
}
