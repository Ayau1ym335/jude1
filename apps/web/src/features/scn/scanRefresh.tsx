"use client";

// The steps of a scan follow one another on the server: the case confirmation allows the unit,
// the mm scan queues the integrity report, the report queues the quality gate, and the gate
// (passed or overridden) allows the cleanup (FN-SCN-03…07, FN-SCN-11). Each panel of the scan
// page shows one step, so when a step ends in one panel the panels of the later steps have to
// load again; otherwise they keep showing the state from when the page opened. A panel reports
// a finished step with `changed()`, and every panel that reads `tick` loads again.
// Without a provider (a panel on its own, e.g. in its tests) `changed()` does nothing.
import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from "react";

type ScanRefresh = { tick: number; changed: () => void };

const NOTHING: ScanRefresh = { tick: 0, changed: () => {} };
const Context = createContext<ScanRefresh>(NOTHING);

export function ScanRefreshProvider({ children }: { children: ReactNode }) {
  const [tick, setTick] = useState(0);
  const changed = useCallback(() => setTick((n) => n + 1), []);
  const value = useMemo(() => ({ tick, changed }), [tick, changed]);
  return <Context.Provider value={value}>{children}</Context.Provider>;
}

export function useScanRefresh(): ScanRefresh {
  return useContext(Context);
}
