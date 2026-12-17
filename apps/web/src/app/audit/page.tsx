"use client";

// FN-AUD-04: audit log (TSK-AUD-04-U). Clinic admin only; the server refuses anyone else.
import { useMemo } from "react";

import { createJudeClient } from "@jude/contracts";

import { AuditLog } from "../../features/aud/AuditLog";

export default function AuditPage() {
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <AuditLog client={client} />
    </main>
  );
}
