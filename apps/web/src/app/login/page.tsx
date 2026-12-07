"use client";

// Sign-in page (FN-IAM-01). After a successful login the user goes to the start page.
import { useMemo } from "react";
import { useRouter } from "next/navigation";

import { createJudeClient } from "@jude/contracts";

import { LoginForm } from "../../features/iam/LoginForm";
import { useAbout } from "../../features/uix/about";
import { IntendedUse } from "../../features/uix/IntendedUse";

export default function LoginPage() {
  const router = useRouter();
  const client = useMemo(() => createJudeClient(), []);
  const about = useAbout(client);
  return (
    <main>
      <LoginForm client={client} onLoggedIn={() => router.push("/")} />
      <IntendedUse view={about} />
    </main>
  );
}
