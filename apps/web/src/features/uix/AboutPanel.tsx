"use client";

// FN-UIX-01 about screen (TSK-UIX-01-U): the intended-use statement (SAF-01) and the build
// version (NFR-08), both from GET /api/v1/about.
import type { JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { useAbout } from "./about";
import { IntendedUse } from "./IntendedUse";

export function AboutPanel({ client }: { client: JudeClient }) {
  const view = useAbout(client);
  return (
    <div>
      <h1>{t("about.heading")}</h1>
      <IntendedUse view={view} />
      {view.kind === "about" && (
        <dl>
          <dt>{t("about.buildVersion")}</dt>
          <dd data-build>{view.about.build_version}</dd>
          <dt>{t("about.apiVersion")}</dt>
          <dd>{view.about.api_contract_version}</dd>
        </dl>
      )}
    </div>
  );
}
