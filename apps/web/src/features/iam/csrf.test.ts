// SEC-20: every state-changing request of every API client carries this tab's CSRF token; safe
// requests do not; without a session nothing is sent; an explicit header is kept.
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { forgetSession, rememberCsrfToken } from "./session";

function capture() {
  const requests: Request[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      requests.push(request);
      return new Response("{}", { headers: { "Content-Type": "application/json" } });
    }),
  );
  return requests;
}

afterEach(() => {
  forgetSession();
  vi.unstubAllGlobals();
});

describe("CSRF token on API requests", () => {
  it("is sent on POST, PUT and PATCH and never on GET", async () => {
    const requests = capture();
    rememberCsrfToken("csrf-123");
    const client = createJudeClient("http://jude.test");
    await client.GET("/api/v1/cases");
    await client.POST("/api/v1/cases", { body: {} });
    await client.PUT("/api/v1/config/draft/sections/{section}", {
      params: { path: { section: "time_zone" } },
      body: { value: "UTC" },
    });
    await client.PATCH("/api/v1/users/{user_id}", {
      params: { path: { user_id: "00000000-0000-4000-8000-000000000001" } },
      body: { active: false },
    });
    expect(requests.map((r) => [r.method, r.headers.get("X-CSRF-Token")])).toEqual([
      ["GET", null],
      ["POST", "csrf-123"],
      ["PUT", "csrf-123"],
      ["PATCH", "csrf-123"],
    ]);
  });

  it("is read when the request is made, so a client made before sign-in sends it", async () => {
    const requests = capture();
    const client = createJudeClient("http://jude.test");
    await client.POST("/api/v1/cases", { body: {} });
    rememberCsrfToken("later");
    await client.POST("/api/v1/cases", { body: {} });
    expect(requests.map((r) => r.headers.get("X-CSRF-Token"))).toEqual([null, "later"]);
  });

  it("keeps a header the caller set", async () => {
    const requests = capture();
    rememberCsrfToken("stored");
    await createJudeClient("http://jude.test").POST("/api/v1/auth/logout", {
      headers: { "X-CSRF-Token": "explicit" },
    });
    expect(requests[0]!.headers.get("X-CSRF-Token")).toBe("explicit");
  });
});
