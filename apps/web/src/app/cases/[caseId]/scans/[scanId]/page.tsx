"use client";

// A scan of the case: confirm that it belongs to the case (FN-SCN-03, TSK-SCN-03-U), then
// its length unit (FN-SCN-04, TSK-SCN-04-U), its integrity report (FN-SCN-05, TSK-SCN-05-U),
// its cleanup (FN-SCN-11, TSK-SCN-11-U), its quality gate and outcome (FN-SCN-06/07/10),
// its acquisition metadata (FN-SCN-09, TSK-SCN-09-U)
// and its secondary-use permission (FN-CAS-05, TSK-CAS-05-U). A finished step makes the panels
// of the later steps load again (scanRefresh).
import { useMemo } from "react";
import { useParams } from "next/navigation";

import { createJudeClient } from "@jude/contracts";

import { SecondaryUsePanel } from "../../../../../features/cas/SecondaryUsePanel";
import { CaseConfirmationPanel } from "../../../../../features/scn/CaseConfirmationPanel";
import { CleanupPanel } from "../../../../../features/scn/CleanupPanel";
import { IntegrityPanel } from "../../../../../features/scn/IntegrityPanel";
import { MetadataPanel } from "../../../../../features/scn/MetadataPanel";
import { QualityGatePanel } from "../../../../../features/scn/QualityGatePanel";
import { UnitPanel } from "../../../../../features/scn/UnitPanel";
import { ScanRefreshProvider } from "../../../../../features/scn/scanRefresh";

export default function ScanPage() {
  const { scanId } = useParams<{ scanId: string }>();
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <ScanRefreshProvider>
        <CaseConfirmationPanel client={client} scanId={scanId} />
        <UnitPanel client={client} scanId={scanId} />
        <IntegrityPanel client={client} scanId={scanId} />
        <CleanupPanel client={client} scanId={scanId} />
        <QualityGatePanel client={client} scanId={scanId} />
        <MetadataPanel client={client} scanId={scanId} />
        <SecondaryUsePanel client={client} scanId={scanId} />
      </ScanRefreshProvider>
    </main>
  );
}
