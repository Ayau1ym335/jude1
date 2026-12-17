"use client";

// FN-UIX-02: the 3D view of one mesh artifact of a case (its display LOD). The workflow screens
// (TSK-UIX-01-U and the step tasks) link here and add their own overlays and pick handling.
// The region selection tools (FN-UIX-05, TSK-UIX-05-U) sit above the view; with "rotate" chosen
// it behaves as the plain viewer.
import { useMemo } from "react";
import { useParams } from "next/navigation";

import { createJudeClient } from "@jude/contracts";

import { RegionSelection } from "../../../../../features/uix/RegionSelection";

export default function CaseMeshViewPage() {
  const params = useParams<{ caseId: string; sha: string }>();
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main style={{ height: "100vh" }}>
      <RegionSelection client={client} caseId={params.caseId} sha={params.sha} />
    </main>
  );
}
