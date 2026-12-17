"use client";

// FN-CFG-01: configuration draft (TSK-CFG-01-U). The server decides who may edit it.
import { useMemo } from "react";

import { createJudeClient } from "@jude/contracts";

import { ConfigDraft } from "../../features/cfg/ConfigDraft";

export default function ConfigPage() {
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <ConfigDraft client={client} />
    </main>
  );
}
