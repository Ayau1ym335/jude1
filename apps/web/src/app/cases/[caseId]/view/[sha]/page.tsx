"use client";

// FN-UIX-02: the 3D view of one mesh artifact of a case (its display LOD). The workflow screens
// (TSK-UIX-01-U and the step tasks) link here and add their own overlays and pick handling.
import { useMemo } from "react";
import { useParams } from "next/navigation";

import { createJudeClient } from "@jude/contracts";

import { DisplayLodView } from "../../../../../features/uix/viewer/DisplayLodView";

export default function CaseMeshViewPage() {
  const params = useParams<{ caseId: string; sha: string }>();
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main style={{ height: "100vh" }}>
      <DisplayLodView client={client} caseId={params.caseId} sourceSha={params.sha} />
    </main>
  );
}
