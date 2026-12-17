"use client";

// FN-UIX-05 region selection tools (TSK-UIX-05-U; FR-020, FR-050, FR-179; ALG-43 (a)). Lasso and
// brush over the 3D view of a full-resolution case mesh. Each stroke is sent to the server, which
// resolves it on the full-resolution mesh; the selection is the union (or, in remove mode, the
// difference) of those server answers, in stroke order. The highlight on the display copy is a
// preview of the same strokes; the face ids of record are the server's. Selecting changes nothing
// and is not audited; a later op (cleanup, zones) uses the ids, and an empty selection adds no op.
import { useCallback, useRef, useState } from "react";

import type { ErrorResponse, JudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { newIdempotencyKey } from "../cas/createCase";
import { GateList } from "./GateList";
import { resolveStroke } from "./selection";
import { DisplayLodView } from "./viewer/DisplayLodView";
import { type Combine, combine } from "./viewer/regionSelect";
import type { SelectionTool, Stroke, ViewerRenderer } from "./viewer/Viewer";

type ToolChoice = "orbit" | "lasso" | "brush";
const BRUSH_MIN_PX = 4;
const BRUSH_MAX_PX = 80;
const BRUSH_START_PX = 20; // the brush's starting size on screen: a drawing setting

type Props = {
  client: JudeClient;
  caseId: string;
  sha: string;
  /** The full-resolution face ids of the selection, after every resolved stroke. */
  onChange?: (faceIds: number[]) => void;
  pollMs?: number;
  makeRenderer?: (canvas: HTMLCanvasElement) => ViewerRenderer | null;
};

type Problem =
  | { kind: "refused"; error: ErrorResponse }
  | { kind: "failed"; code: string | null; message: string | null }
  | { kind: "unavailable" }
  | { kind: "empty" };

export function RegionSelection({ client, caseId, sha, onChange, pollMs, makeRenderer }: Props) {
  const [choice, setChoice] = useState<ToolChoice>("orbit");
  const [how, setHow] = useState<Combine>("add");
  const [radius, setRadius] = useState(BRUSH_START_PX);
  const [selection, setSelection] = useState<number[]>([]);
  const [preview, setPreview] = useState<number[]>([]);
  const [meshFaces, setMeshFaces] = useState<number | null>(null);
  const [pending, setPending] = useState(0);
  const [problem, setProblem] = useState<Problem | null>(null);
  const queue = useRef(Promise.resolve()); // strokes resolve in drawing order
  const state = useRef({ selection: [] as number[], preview: [] as number[] });
  const generation = useRef(0); // a cleared selection ignores strokes still in flight

  const tool: SelectionTool | null =
    choice === "lasso"
      ? { kind: "lasso" }
      : choice === "brush"
        ? { kind: "brush", radiusPx: radius }
        : null;

  const onStroke = useCallback(
    (stroke: Stroke) => {
      const mode = how;
      const gen = generation.current;
      const key = newIdempotencyKey();
      setPending((n) => n + 1);
      queue.current = queue.current.then(async () => {
        const answer = await resolveStroke(client, caseId, sha, stroke, key, pollMs);
        setPending((n) => n - 1);
        if (gen !== generation.current) return;
        if (answer.kind !== "ok") {
          setProblem(answer);
          return;
        }
        if (answer.value.faceIds.length === 0) {
          setProblem({ kind: "empty" });
          return;
        }
        setProblem(null);
        const next = {
          selection: combine(state.current.selection, answer.value.faceIds, mode),
          preview: combine(state.current.preview, stroke.previewFaces, mode),
        };
        state.current = next;
        setSelection(next.selection);
        setPreview(next.preview);
        setMeshFaces(answer.value.meshFaces);
        onChange?.(next.selection);
      });
    },
    [client, caseId, sha, how, pollMs, onChange],
  );

  function clear() {
    generation.current += 1;
    state.current = { selection: [], preview: [] };
    setSelection([]);
    setPreview([]);
    setProblem(null);
    onChange?.([]);
  }

  return (
    <section aria-labelledby="region-selection-title" style={{ height: "100%" }}>
      <h2 id="region-selection-title">{t("uix.select.title")}</h2>
      <fieldset>
        <legend>{t("uix.select.tool")}</legend>
        {(["orbit", "lasso", "brush"] as const).map((c) => (
          <label key={c}>
            <input
              type="radio"
              name="selection-tool"
              checked={choice === c}
              onChange={() => setChoice(c)}
            />
            {t(`uix.select.tool.${c}`)}
          </label>
        ))}
      </fieldset>
      <fieldset>
        <legend>{t("uix.select.how")}</legend>
        {(["add", "remove"] as const).map((c) => (
          <label key={c}>
            <input
              type="radio"
              name="selection-how"
              checked={how === c}
              onChange={() => setHow(c)}
            />
            {t(`uix.select.how.${c}`)}
          </label>
        ))}
      </fieldset>
      {choice === "brush" && (
        <label>
          {t("uix.select.radius")} {radius}
          <input
            type="range"
            min={BRUSH_MIN_PX}
            max={BRUSH_MAX_PX}
            value={radius}
            onChange={(e) => setRadius(Number(e.target.value))}
          />
        </label>
      )}
      <p role="status" data-selected={selection.length}>
        {t("uix.select.count")} {selection.length}
        {meshFaces !== null && ` / ${meshFaces}`}
      </p>
      {pending > 0 && <p aria-busy="true">{t("uix.select.pending")}</p>}
      <p>{t("uix.select.previewNote")}</p>
      <button
        type="button"
        onClick={clear}
        disabled={selection.length === 0 && preview.length === 0}
      >
        {t("uix.select.clear")}
      </button>
      {problem?.kind === "refused" && <GateList error={problem.error} caseId={caseId} />}
      {problem?.kind === "failed" && (
        <p role="alert">
          {problem.message ?? t("uix.select.failed")} {problem.code && <code>{problem.code}</code>}
        </p>
      )}
      {problem?.kind === "unavailable" && <p role="alert">{t("uix.select.unavailable")}</p>}
      {problem?.kind === "empty" && <p role="status">{t("uix.select.empty")}</p>}
      <div style={{ height: "70vh" }}>
        <DisplayLodView
          client={client}
          caseId={caseId}
          sourceSha={sha}
          tool={tool}
          onStroke={onStroke}
          highlightFaces={preview}
          makeRenderer={makeRenderer}
        />
      </div>
    </section>
  );
}
