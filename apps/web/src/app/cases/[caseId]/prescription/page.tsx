"use client";

// S2 Prescription (TSK-CAS-06-U): the case's prescription files (FN-CAS-06).
import { useMemo } from "react";
import { useParams } from "next/navigation";

import { createJudeClient } from "@jude/contracts";

import { PrescriptionPanel } from "../../../../features/cas/PrescriptionPanel";

export default function PrescriptionPage() {
  const { caseId } = useParams<{ caseId: string }>();
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <PrescriptionPanel client={client} caseId={caseId} />
    </main>
  );
}
