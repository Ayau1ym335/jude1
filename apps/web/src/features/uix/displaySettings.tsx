"use client";

// FN-UIX-06: the display settings of the active configuration (TSK-UIX-06-U) and the components
// that show numbers and times with them.
//
// GET /api/v1/display-settings gives display_decimals per kind and the clinic's time zone, with
// the configuration version they come from. Nothing is defaulted in the browser: while the
// settings are loading, unset (409 CONFIG_NOT_SET, shown with the API's gates) or unreachable,
// a value is shown as a placeholder, never at an invented precision or in the browser's zone.
import { createContext, useContext, useEffect, useState, type ReactNode } from "react";

import type { ErrorResponse, JudeClient, components } from "@jude/contracts";

import { t } from "../../i18n";
import { formatNumber, formatTime } from "./format";
import { GateList } from "./GateList";

export type DisplaySettings = components["schemas"]["DisplaySettings"];
export type Kind = keyof DisplaySettings["display_decimals"];

export type SettingsView =
  | { kind: "loading" }
  | { kind: "ready"; settings: DisplaySettings }
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "unavailable" };

export async function fetchDisplaySettings(client: JudeClient): Promise<SettingsView> {
  try {
    const { data, error } = await client.GET("/api/v1/display-settings");
    if (data) return { kind: "ready", settings: data };
    if (error && typeof error === "object" && "error" in error) {
      return { kind: "refused", error: error as ErrorResponse };
    }
  } catch {
    // network failure or a non-JSON answer from a proxy
  }
  return { kind: "unavailable" };
}

export function useDisplaySettings(client: JudeClient): SettingsView {
  const [view, setView] = useState<SettingsView>({ kind: "loading" });
  useEffect(() => {
    let live = true;
    fetchDisplaySettings(client).then((next) => {
      if (live) setView(next);
    });
    return () => {
      live = false;
    };
  }, [client]);
  return view;
}

const SettingsContext = createContext<SettingsView>({ kind: "loading" });

/** Loads the settings once for a screen; `Num` and `Time` below read them. */
export function DisplaySettingsProvider({
  client,
  children,
}: {
  client: JudeClient;
  children: ReactNode;
}) {
  const view = useDisplaySettings(client);
  return <SettingsContext.Provider value={view}>{children}</SettingsContext.Provider>;
}

/** The settings of the enclosing provider, for a screen that needs the clinic's zone itself. */
export function useSettingsView(): SettingsView {
  return useContext(SettingsContext);
}

/** Why values are shown as placeholders, if they are (nothing when the settings are ready). */
export function DisplaySettingsNotice() {
  const view = useContext(SettingsContext);
  if (view.kind === "refused") return <GateList error={view.error} />;
  if (view.kind === "unavailable") return <p role="status">{t("format.unavailable")}</p>;
  return null;
}

/** A stored number shown at the configured precision for its kind (display only). */
export function Num({ value, kind }: { value: number; kind: Kind }) {
  const view = useContext(SettingsContext);
  if (view.kind !== "ready") return <span data-pending>{t("format.pending")}</span>;
  return (
    <span data-value={value}>{formatNumber(value, view.settings.display_decimals[kind])}</span>
  );
}

/** A stored UTC time shown in the clinic's zone (display only; exports use exportTime). */
export function Time({ at }: { at: string }) {
  const view = useContext(SettingsContext);
  if (view.kind !== "ready") return <span data-pending>{t("format.pending")}</span>;
  return <time dateTime={at}>{formatTime(at, view.settings.time_zone)}</time>;
}
