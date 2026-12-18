"use client";

// FN-IAM-05: user accounts (TSK-IAM-05-U) and their quarterly review (FN-IAM-06, TSK-IAM-06-O).
// Clinic admin only; the server refuses anyone else.
import { useMemo } from "react";

import { createJudeClient } from "@jude/contracts";

import { AccountReview } from "../../features/iam/AccountReview";
import { UserAccounts } from "../../features/iam/UserAccounts";

export default function UsersPage() {
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <AccountReview client={client} />
      <UserAccounts client={client} />
    </main>
  );
}
