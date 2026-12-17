// CT-FN-UIX-05: each lasso or brush stroke is resolved by the server on the full-resolution mesh;
// the selection is the server's face ids combined stroke by stroke (add or remove) in drawing
// order, the preview highlight follows the same strokes, an empty answer changes nothing, a
// failure or refusal is shown and leaves the selection as it was, and clearing ignores strokes
// still in flight. Nothing here writes a coordinate of record.
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { RegionSelection } from "./RegionSelection";
import { lodPayload } from "./viewer/testMesh";
import type { ViewerRenderer } from "./viewer/Viewer";

const CASE = "J-0000AA01";
const SHA = "a".repeat(64);
const JOB = (n: number) => `00000000-0000-4000-8000-00000000000${n}`;

beforeAll(() => {
  Element.prototype.setPointerCapture ??= () => undefined;
  Element.prototype.releasePointerCapture ??= () => undefined;
  Element.prototype.hasPointerCapture ??= () => false;
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const renderer = (): ViewerRenderer => ({
  setSize: () => undefined,
  setPixelRatio: () => undefined,
  render: () => undefined,
  dispose: () => undefined,
});

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function job(n: number, status: string, report: object | null, extra: object = {}) {
  return {
    job_id: JOB(n),
    type: "uix.select.v1",
    status,
    attempts: 1,
    progress: null,
    result:
      report === null
        ? null
        : {
            op_type: "uix.select",
            op_version: 1,
            status: "ok",
            reason_code: null,
            output_names: [],
            report,
          },
    error_code: null,
    message_ru: null,
    step: null,
    correlation_id: "c",
    created_at: "2026-12-17T08:00:00Z",
    finished_at: null,
    ...extra,
  };
}

const ok = (ids: number[]) => ({
  mode: "polygon",
  mesh_faces: 1000,
  selected: ids.length,
  face_ids: ids,
});

type Plan = { post?: () => Response | Promise<Response>; polls: (() => Response)[] };

async function setup(plans: Plan[], onChange?: (ids: number[]) => void) {
  const { meta, bytes } = await lodPayload(3);
  const posts: {
    body: { mode: string; polygon: number[][]; view_projection: number[] };
    key: string | null;
  }[] = [];
  const order: string[] = [];
  let stroke = -1;
  const polled = new Map<string, number>();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (path.endsWith("/display-lod")) return json(meta);
      if (path.startsWith("/api/v1/blobs/")) return new Response(bytes.slice(0));
      if (request.method === "POST") {
        expect(path).toBe(`/api/v1/cases/${CASE}/artifacts/${SHA}/selection`);
        stroke += 1;
        order.push(`post${stroke}`);
        posts.push({
          body: await request.clone().json(),
          key: request.headers.get("Idempotency-Key"),
        });
        const plan = plans[stroke]!;
        return plan.post ? plan.post() : json({ job_id: JOB(stroke), href: "" }, 202);
      }
      const id = path.split("/").at(-1)!;
      const s = Number(id.at(-1));
      const n = polled.get(id) ?? 0;
      polled.set(id, n + 1);
      order.push(`poll${s}`);
      const polls = plans[s]!.polls;
      return polls[Math.min(n, polls.length - 1)]!();
    }),
  );
  render(
    <RegionSelection
      client={createJudeClient("http://jude.test")}
      caseId={CASE}
      sha={SHA}
      onChange={onChange}
      pollMs={1}
      makeRenderer={renderer}
    />,
  );
  await screen.findByLabelText(t("viewer.canvasLabel"));
  return { posts, order, user: userEvent.setup() };
}

function layer(label: string) {
  const el = screen.getByLabelText(label);
  vi.spyOn(el, "getBoundingClientRect").mockReturnValue(
    DOMRect.fromRect({ x: 0, y: 0, width: 200, height: 200 }),
  );
  return el;
}

function lasso() {
  const el = layer(t("viewer.select.lassoLayer"));
  fireEvent.pointerDown(el, { clientX: 50, clientY: 50 });
  fireEvent.pointerMove(el, { clientX: 150, clientY: 50 });
  fireEvent.pointerMove(el, { clientX: 150, clientY: 150 });
  fireEvent.pointerMove(el, { clientX: 50, clientY: 150 });
  fireEvent.pointerUp(el, { clientX: 50, clientY: 150 });
}

const count = () => document.querySelector("[data-selected]")!;

describe("region selection", () => {
  it("starts in plain viewing with no selection layer", async () => {
    await setup([]);
    expect(screen.queryByLabelText(t("viewer.select.lassoLayer"))).toBeNull();
    expect(count().getAttribute("data-selected")).toBe("0");
  });

  it("sends a lasso stroke and shows the server's full-resolution selection", async () => {
    const changes: number[][] = [];
    const { posts, user } = await setup(
      [
        {
          polls: [
            () => json(job(0, "queued", null)),
            () => json(job(0, "succeeded", ok([7, 3, 11]))),
          ],
        },
      ],
      (ids) => changes.push(ids),
    );
    await user.click(screen.getByLabelText(t("uix.select.tool.lasso")));
    lasso();
    await waitFor(() => expect(count().getAttribute("data-selected")).toBe("3"));
    expect(count().textContent).toBe(`${t("uix.select.count")} 3 / 1000`);
    expect(posts).toHaveLength(1);
    expect(posts[0]!.body.mode).toBe("polygon");
    expect(posts[0]!.body.polygon).toEqual([
      [-0.5, 0.5],
      [0.5, 0.5],
      [0.5, -0.5],
      [-0.5, -0.5],
    ]);
    expect(posts[0]!.body.view_projection).toHaveLength(16);
    expect(posts[0]!.key).toMatch(/.+/);
    expect(changes).toEqual([[3, 7, 11]]);
  });

  it("adds and removes strokes in drawing order, one at a time", async () => {
    const changes: number[][] = [];
    let slow = true; // the first stroke's job stays queued until the second stroke is drawn
    const { order, user } = await setup(
      [
        {
          polls: [
            () => json(slow ? job(0, "queued", null) : job(0, "succeeded", ok([1, 2, 3, 4]))),
          ],
        },
        { polls: [() => json(job(1, "succeeded", ok([2, 3, 9])))] },
      ],
      (ids) => changes.push(ids),
    );
    await user.click(screen.getByLabelText(t("uix.select.tool.lasso")));
    lasso();
    await user.click(screen.getByLabelText(t("uix.select.how.remove")));
    lasso();
    await waitFor(() => expect(order.filter((o) => o === "poll0").length).toBeGreaterThan(2));
    expect(order).not.toContain("post1"); // waits for the first stroke
    slow = false;
    await waitFor(() => expect(changes).toHaveLength(2));
    expect(changes).toEqual([
      [1, 2, 3, 4],
      [1, 4],
    ]);
    expect(order.indexOf("post1")).toBeGreaterThan(order.lastIndexOf("poll0"));
  });

  it("brush dabs are strokes too", async () => {
    const changes: number[][] = [];
    const { posts, user } = await setup(
      [{ polls: [() => json(job(0, "succeeded", ok([5])))] }],
      (ids) => changes.push(ids),
    );
    await user.click(screen.getByLabelText(t("uix.select.tool.brush")));
    expect(screen.getByText(`${t("uix.select.radius")} 20`)).toBeTruthy();
    const el = layer(t("viewer.select.brushLayer"));
    fireEvent.pointerDown(el, { clientX: 100, clientY: 100 });
    fireEvent.pointerUp(el, { clientX: 100, clientY: 100 });
    await waitFor(() => expect(changes).toEqual([[5]]));
    expect(posts[0]!.body.polygon).toHaveLength(24);
  });

  it("an empty answer changes nothing", async () => {
    const changes: number[][] = [];
    const { user } = await setup([{ polls: [() => json(job(0, "succeeded", ok([])))] }], (ids) =>
      changes.push(ids),
    );
    await user.click(screen.getByLabelText(t("uix.select.tool.lasso")));
    lasso();
    expect(await screen.findByText(t("uix.select.empty"))).toBeTruthy();
    expect(changes).toHaveLength(0);
    expect(count().getAttribute("data-selected")).toBe("0");
  });

  it("shows a failed job, a refusal and an unreachable server, keeping the selection", async () => {
    const refusal = {
      error: "NOT_FOUND",
      http_status: 404,
      message_ru: "Сетка не найдена.",
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    };
    const { user } = await setup([
      { polls: [() => json(job(0, "succeeded", ok([1, 2])))] },
      {
        polls: [
          () =>
            json(
              job(1, "failed", null, {
                error_code: "PARAM_INVALID",
                message_ru: "Неверный штрих.",
              }),
            ),
        ],
      },
      { post: () => json(refusal, 404), polls: [] },
      { post: () => Promise.reject(new TypeError("network")), polls: [] },
    ]);
    await user.click(screen.getByLabelText(t("uix.select.tool.lasso")));
    lasso();
    await waitFor(() => expect(count().getAttribute("data-selected")).toBe("2"));
    lasso();
    expect(await screen.findByText("Неверный штрих.", { exact: false })).toBeTruthy();
    expect(screen.getByText("PARAM_INVALID")).toBeTruthy();
    lasso();
    expect(await screen.findByText("Сетка не найдена.")).toBeTruthy();
    lasso();
    expect(await screen.findByText(t("uix.select.unavailable"))).toBeTruthy();
    expect(count().getAttribute("data-selected")).toBe("2");
  });

  it("clearing empties the selection and ignores a stroke still in flight", async () => {
    const changes: number[][] = [];
    let release: () => void = () => undefined;
    const gate = new Promise<void>((done) => (release = done));
    const { user } = await setup(
      [
        { polls: [() => json(job(0, "succeeded", ok([1, 2])))] },
        {
          post: async () => (await gate, json({ job_id: JOB(1), href: "" }, 202)),
          polls: [() => json(job(1, "succeeded", ok([8])))],
        },
      ],
      (ids) => changes.push(ids),
    );
    await user.click(screen.getByLabelText(t("uix.select.tool.lasso")));
    lasso();
    await waitFor(() => expect(changes).toEqual([[1, 2]]));
    lasso();
    await user.click(screen.getByRole("button", { name: t("uix.select.clear") }));
    release();
    await waitFor(() => expect(screen.queryByText(t("uix.select.pending"))).toBeNull());
    expect(changes).toEqual([[1, 2], []]);
    expect(count().getAttribute("data-selected")).toBe("0");
  });
});
