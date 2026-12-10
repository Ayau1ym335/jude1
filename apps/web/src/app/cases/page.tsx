"use client";

// FN-CAS-02: find a case (TSK-CAS-02-U).
import { useMemo } from "react";

import { createJudeClient } from "@jude/contracts";

import { CaseList } from "../../features/cas/CaseList";

export default function CasesPage() {
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <CaseList client={client} />
    </main>
  );
}
