"use client";

// S1 Case (TSK-CAS-04-U): the case's consent reference (FN-CAS-04).
import { useMemo } from "react";
import { useParams } from "next/navigation";

import { createJudeClient } from "@jude/contracts";

import { ConsentPanel } from "../../../../features/cas/ConsentPanel";

export default function CasePage() {
  const { caseId } = useParams<{ caseId: string }>();
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <ConsentPanel client={client} caseId={caseId} />
    </main>
  );
}
