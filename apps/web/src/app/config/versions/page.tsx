"use client";

// FN-CFG-03: configuration versions and second-person approval (TSK-CFG-03-U).
import { useMemo } from "react";

import { createJudeClient } from "@jude/contracts";

import { ConfigVersions } from "../../../features/cfg/ConfigVersions";

export default function ConfigVersionsPage() {
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <ConfigVersions client={client} />
    </main>
  );
}
