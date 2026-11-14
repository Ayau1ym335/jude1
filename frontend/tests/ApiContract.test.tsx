/**
 * Контракт lib/api.ts ↔ backend для инструментов линий обрезки и коррекции
 * (FE-02 / BL-03, docs/audit/FRONTEND_AUDIT.md): правильный путь, тело запроса
 * и токен пользователя в Authorization (после P0 все маршруты требуют токен).
 */
import { afterEach, beforeEach, describe, it } from "node:test";
import assert from "node:assert/strict";

import { api } from "../lib/api";

interface Captured {
  url: string;
  method: string;
  headers: Record<string, string>;
  body: Record<string, unknown> | null;
}

let calls: Captured[] = [];
let responseBody: unknown = {};
let responseStatus = 200;
const realFetch = globalThis.fetch;

beforeEach(() => {
  calls = [];
  responseBody = {};
  responseStatus = 200;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    calls.push({
      url: String(input),
      method: init?.method ?? "GET",
      headers: (init?.headers ?? {}) as Record<string, string>,
      body: init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null,
    });
    return new Response(JSON.stringify(responseBody), { status: responseStatus });
  }) as typeof fetch;
});

afterEach(() => {
  globalThis.fetch = realFetch;
});

const TOKEN = "user-jwt";
const P: [number, number, number] = [1, 2, 3];

function lastCall(): Captured {
  assert.equal(calls.length, 1);
  return calls[0];
}

describe("API client contract — trim lines and correction tools", () => {
  it("geodesic curve: POST /geometry/geodesic-curve с click_points и токеном", async () => {
    responseBody = { curve_points: [P] };
    const res = await api.geometry.computeGeodesicCurve(TOKEN, {
      scan_id: "s1",
      click_points: [P, P],
    });
    const call = lastCall();
    assert.ok(call.url.endsWith("/geometry/geodesic-curve"));
    assert.equal(call.method, "POST");
    assert.equal(call.headers.Authorization, `Bearer ${TOKEN}`);
    assert.deepEqual(call.body, { scan_id: "s1", click_points: [P, P] });
    assert.deepEqual(res.curve_points, [P]);
  });

  it("trim line save: POST /trim-lines с version_id, anchor_points, curve_points", async () => {
    await api.trimLines.save(TOKEN, {
      version_id: "v1",
      line_type: "ear_cutout",
      anchor_points: [P],
      curve_points: [P, P],
    });
    const call = lastCall();
    assert.ok(call.url.endsWith("/trim-lines"));
    assert.equal(call.method, "POST");
    assert.equal(call.headers.Authorization, `Bearer ${TOKEN}`);
    assert.deepEqual(call.body, {
      version_id: "v1",
      line_type: "ear_cutout",
      anchor_points: [P],
      curve_points: [P, P],
    });
  });

  it("trim lines list: GET /trim-lines/{version_id} с токеном", async () => {
    responseBody = [];
    await api.trimLines.list(TOKEN, "v1");
    const call = lastCall();
    assert.ok(call.url.endsWith("/trim-lines/v1"));
    assert.equal(call.method, "GET");
    assert.equal(call.headers.Authorization, `Bearer ${TOKEN}`);
  });

  it("version mesh: GET /projects/{id}/versions/{vid}/mesh с токеном", async () => {
    responseBody = { url: "https://signed", expires_in: 600, file_format: "stl" };
    const res = await api.projects.versionMeshUrl(TOKEN, "p1", "v1");
    const call = lastCall();
    assert.ok(call.url.endsWith("/projects/p1/versions/v1/mesh"));
    assert.equal(call.method, "GET");
    assert.equal(call.headers.Authorization, `Bearer ${TOKEN}`);
    assert.equal(res.url, "https://signed");
  });

  it("version landmarks: PUT /versions/{vid}/landmarks с токеном", async () => {
    responseBody = { id: "l1", scan_id: "s1", version_id: "v1", nasion: P, tragus_left: P, tragus_right: P, source: "manual", created_at: "t" };
    await api.versions.saveLandmarks(TOKEN, "v1", { nasion: P, tragus_left: P, tragus_right: P, source: "manual" });
    const call = lastCall();
    assert.ok(call.url.endsWith("/versions/v1/landmarks"));
    assert.equal(call.method, "PUT");
    assert.equal(call.headers.Authorization, `Bearer ${TOKEN}`);
    assert.deepEqual(call.body, { nasion: P, tragus_left: P, tragus_right: P, source: "manual" });
  });

  it("version landmarks: GET 404 → null (метки ещё не расставлены)", async () => {
    responseStatus = 404;
    responseBody = { detail: "not found" };
    const res = await api.versions.getLandmarks(TOKEN, "v1");
    assert.equal(res, null);
    assert.ok(lastCall().url.endsWith("/versions/v1/landmarks"));
  });

  it("check-step: 422 с blocked_by_step → блокировка; 422 валидации → ошибка", async () => {
    responseStatus = 422;
    responseBody = { detail: { allowed: false, blocked_by_step: 2, message: "Нужны метки" } };
    const blocked = await api.workflow.checkStep(TOKEN, "p1", 3);
    assert.equal(blocked.allowed, false);
    assert.equal(blocked.blocked_by_step, 2);

    responseBody = { detail: [{ loc: ["body", "target_step"], msg: "bad" }] };
    await assert.rejects(api.workflow.checkStep(TOKEN, "p1", 3));
  });

  it("confirm correction: POST …/workflow/confirm-correction с токеном", async () => {
    responseBody = { current_step: 4, working_version_id: "v2", landmarks_confirmed: true,
      asymmetry_calculated: true, correction_done: true, shell_done: false };
    const facts = await api.workflow.confirmCorrection(TOKEN, "p1");
    const call = calls.at(-1)!;
    assert.ok(call.url.endsWith("/projects/p1/workflow/confirm-correction"));
    assert.equal(call.method, "POST");
    assert.equal(call.headers.Authorization, `Bearer ${TOKEN}`);
    assert.equal(facts.correction_done, true);
  });

  it("smoothing: POST /geometry/apply-smoothing с center_point, version_id и токеном", async () => {
    responseBody = { new_mesh_url: "m", center_vertex_idx: 3, vertices_moved: 10 };
    const res = await api.geometry.applySmoothing(TOKEN, {
      scan_id: "s1",
      version_id: "v1",
      center_point: P,
      radius: 15,
      intensity: 0.5,
      iterations: 3,
    });
    const call = lastCall();
    assert.ok(call.url.endsWith("/geometry/apply-smoothing"));
    assert.equal(call.headers.Authorization, `Bearer ${TOKEN}`);
    assert.deepEqual(call.body, {
      scan_id: "s1",
      version_id: "v1",
      center_point: P,
      radius: 15,
      intensity: 0.5,
      iterations: 3,
    });
    assert.equal(res.vertices_moved, 10);
  });
});
