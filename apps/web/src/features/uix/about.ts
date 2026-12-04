// FN-UIX-01: the about data of the shell (TSK-UIX-01-U). GET /api/v1/about is public, so the
// sign-in screen can show the intended-use statement (SAF-01) before anyone signs in.
import { useEffect, useState } from "react";

import type { JudeClient, components } from "@jude/contracts";

export type About = components["schemas"]["About"];

export type AboutView =
  { kind: "loading" } | { kind: "about"; about: About } | { kind: "unavailable" };

export async function fetchAbout(client: JudeClient): Promise<About | null> {
  try {
    const { data } = await client.GET("/api/v1/about");
    return data ?? null;
  } catch {
    return null;
  }
}

export function useAbout(client: JudeClient): AboutView {
  const [view, setView] = useState<AboutView>({ kind: "loading" });
  useEffect(() => {
    let live = true;
    fetchAbout(client).then((about) => {
      if (live) setView(about ? { kind: "about", about } : { kind: "unavailable" });
    });
    return () => {
      live = false;
    };
  }, [client]);
  return view;
}
