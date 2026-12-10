"use client";

// FN-CAS-01: the clinic admin opens a new case (TSK-CAS-01-U).
import { useMemo } from "react";

import { createJudeClient } from "@jude/contracts";

import { CreateCaseForm } from "../../../features/cas/CreateCaseForm";

export default function NewCasePage() {
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <CreateCaseForm client={client} />
    </main>
  );
}
