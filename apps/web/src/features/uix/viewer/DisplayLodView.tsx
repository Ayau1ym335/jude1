"use client";

// FN-UIX-02: load the display LOD of a case mesh and show it (TSK-UIX-02-U).
// Loading, refusals (with the server's Russian message and the step that resolves the code,
// FN-UIX-03), a corrupt or mismatching payload, and an unreachable server each get their own
// view; only a verified payload reaches the canvas.
import { useEffect, useState } from "react";

import type { JudeClient } from "@jude/contracts";

import { t } from "../../../i18n";
import { GateList } from "../GateList";
import { type LodAnswer, loadDisplayLod } from "./lod";
import type { Overlay } from "./overlays";
import type { PickHint } from "./scene";
import { type SelectionTool, type Stroke, Viewer, type ViewerRenderer } from "./Viewer";

type Props = {
  client: JudeClient;
  caseId: string;
  sourceSha: string;
  overlays?: readonly Overlay[];
  onPickHint?: (hint: PickHint) => void;
  makeRenderer?: (canvas: HTMLCanvasElement) => ViewerRenderer | null;
  tool?: SelectionTool | null;
  onStroke?: (stroke: Stroke) => void;
  highlightFaces?: readonly number[];
};

export function DisplayLodView({
  client,
  caseId,
  sourceSha,
  overlays,
  onPickHint,
  makeRenderer,
  tool,
  onStroke,
  highlightFaces,
}: Props) {
  const [answer, setAnswer] = useState<{ key: string; value: LodAnswer } | null>(null);
  const key = `${caseId}/${sourceSha}`;

  useEffect(() => {
    let live = true;
    loadDisplayLod(client, caseId, sourceSha).then((value) => {
      if (live) setAnswer({ key: `${caseId}/${sourceSha}`, value });
    });
    return () => {
      live = false;
    };
  }, [client, caseId, sourceSha]);

  const view = answer?.key === key ? answer.value : null;
  if (view === null) return <p aria-busy="true">{t("viewer.loading")}</p>;
  if (view.kind === "refused") return <GateList error={view.error} caseId={caseId} />;
  if (view.kind === "corrupt") return <p role="alert">{t("viewer.corrupt")}</p>;
  if (view.kind === "unavailable") return <p role="status">{t("viewer.unavailable")}</p>;
  return (
    <Viewer
      lod={view.lod}
      overlays={overlays}
      onPickHint={onPickHint}
      makeRenderer={makeRenderer}
      tool={tool}
      onStroke={onStroke}
      highlightFaces={highlightFaces}
    />
  );
}
