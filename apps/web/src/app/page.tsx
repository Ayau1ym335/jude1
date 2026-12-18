"use client";

// Start page (FN-UIX-01): the way into the work (the case list, a new case) and sign-out. The
// other screens are in the header.
import { useMemo } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { createJudeClient } from "@jude/contracts";

import { LogoutButton } from "../features/iam/LogoutButton";
import { t } from "../i18n";

export default function HomePage() {
  const router = useRouter();
  const client = useMemo(() => createJudeClient(), []);
  return (
    <main>
      <h1>{t("home.heading")}</h1>
      <ul>
        <li>
          <Link href="/cases">{t("home.cases")}</Link>
        </li>
        <li>
          <Link href="/cases/new">{t("home.newCase")}</Link>
        </li>
      </ul>
      <LogoutButton client={client} onLoggedOut={() => router.push("/login")} />
    </main>
  );
}
