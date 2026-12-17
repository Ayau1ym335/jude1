"use client";

// S1 Case: the case contents (FN-CAS-02, TSK-CAS-02-U), its consent reference (FN-CAS-04) and
// scan upload (FN-SCN-01, TSK-SCN-01-U).
import { useMemo } from "react";
import { useParams } from "next/navigation";

import { createJudeClient } from "@jude/contracts";

import { CaseContentsPanel } from "../../../../features/cas/CaseContentsPanel";
import { ConsentPanel } from "../../../../features/cas/ConsentPanel";
import { UploadScan } from "../../../../features/scn/UploadScan";

export default function CasePage() {
  const { caseId } = useParams<{ caseId: string }>();
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <CaseContentsPanel client={client} caseId={caseId} />
      <ConsentPanel client={client} caseId={caseId} />
      <UploadScan client={client} caseId={caseId} />
    </main>
  );
}
