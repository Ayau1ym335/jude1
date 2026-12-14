"use client";

// A scan of the case: confirm that it belongs to the case (FN-SCN-03, TSK-SCN-03-U), then
// its length unit (FN-SCN-04, TSK-SCN-04-U) and its acquisition metadata (FN-SCN-09, TSK-SCN-09-U).
import { useMemo } from "react";
import { useParams } from "next/navigation";

import { createJudeClient } from "@jude/contracts";

import { CaseConfirmationPanel } from "../../../../../features/scn/CaseConfirmationPanel";
import { MetadataPanel } from "../../../../../features/scn/MetadataPanel";
import { UnitPanel } from "../../../../../features/scn/UnitPanel";

export default function ScanPage() {
  const { scanId } = useParams<{ scanId: string }>();
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <CaseConfirmationPanel client={client} scanId={scanId} />
      <UnitPanel client={client} scanId={scanId} />
      <MetadataPanel client={client} scanId={scanId} />
    </main>
  );
}
