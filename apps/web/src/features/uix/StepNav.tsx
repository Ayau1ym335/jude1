"use client";

// FN-UIX-01: navigation by the canonical workflow steps S1–S12 of a case (TSK-UIX-01-U).
// Labels come from the message resources and links from steps.ts, the same mapping the gate
// lists use (FN-UIX-03), so a step has one name and one place everywhere.
import Link from "next/link";

import { t } from "../../i18n";
import { STEP_LABEL, type StepTarget, stepPath } from "./steps";

export const CASE_STEPS: readonly StepTarget[] = [
  "S1",
  "S2",
  "S3",
  "S4",
  "S5",
  "S6",
  "S7",
  "S8",
  "S9",
  "S10",
  "S11",
  "S12",
];

export function StepNav({ caseId, current }: { caseId: string; current?: StepTarget }) {
  return (
    <nav aria-label={t("nav.caseSteps")}>
      <ol>
        {CASE_STEPS.map((step) => {
          const href = stepPath(step, caseId);
          return (
            <li key={step}>
              {href === null ? (
                t(STEP_LABEL[step])
              ) : (
                <Link
                  href={href}
                  aria-current={step === current ? "step" : undefined}
                  data-step={step}
                >
                  {t(STEP_LABEL[step])}
                </Link>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
