"use client";

// FN-UIX-01 about screen: intended-use statement (SAF-01) and build version (NFR-08).
import { useMemo } from "react";

import { createJudeClient } from "@jude/contracts";

import { AboutPanel } from "../../features/uix/AboutPanel";

export default function AboutPage() {
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <AboutPanel client={client} />
    </main>
  );
}
