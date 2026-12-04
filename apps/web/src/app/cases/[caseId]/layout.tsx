"use client";

// FN-UIX-01: every case screen sits under the S1–S12 step navigation.
import type { ReactNode } from "react";
import { useParams } from "next/navigation";

import { StepNav } from "../../../features/uix/StepNav";

export default function CaseLayout({ children }: { children: ReactNode }) {
  const { caseId } = useParams<{ caseId: string }>();
  return (
    <div>
      <StepNav caseId={caseId} />
      {children}
    </div>
  );
}
