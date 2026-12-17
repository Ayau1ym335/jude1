"use client";

// FN-IAM-05: user accounts (TSK-IAM-05-U). Clinic admin only; the server refuses anyone else.
import { useMemo } from "react";

import { createJudeClient } from "@jude/contracts";

import { UserAccounts } from "../../features/iam/UserAccounts";

export default function UsersPage() {
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <UserAccounts client={client} />
    </main>
  );
}
