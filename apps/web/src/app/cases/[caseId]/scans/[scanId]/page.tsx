"use client";

// A scan of the case (TSK-SCN-03-U): confirm that it belongs to the case (FN-SCN-03).
import { useMemo } from "react";
import { useParams } from "next/navigation";

import { createJudeClient } from "@jude/contracts";

import { CaseConfirmationPanel } from "../../../../../features/scn/CaseConfirmationPanel";

export default function ScanPage() {
  const { scanId } = useParams<{ scanId: string }>();
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <CaseConfirmationPanel client={client} scanId={scanId} />
    </main>
  );
}
