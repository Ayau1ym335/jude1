/**
 * BL-05 (docs/audit/BUSINESS_LOGIC_AUDIT.md): после загрузки скан проверяется
 * в фоне; страница загрузки ждёт результат и создаёт проект только для
 * провалидированного скана.
 */
import { describe, it } from "node:test";
import assert from "node:assert/strict";

import type { ScanRead } from "../lib/api";
import { waitForValidation } from "../lib/scan-validation";

function scan(status: ScanRead["validation_status"]): ScanRead {
  return {
    id: "s1",
    patient_id: "p1",
    file_url: "clinics/c/patients/p1/x.stl",
    file_format: "stl",
    scan_source: "structured_light",
    validation_status: status,
    validation_errors:
      status === "invalid" ? [{ type: "INVALID_SCALE", message: "Недопустимый масштаб" }] : null,
    uploaded_at: "2026-11-07T10:00:00Z",
  };
}

/** Поддельные часы: sleep только двигает время. */
function fakeClock() {
  let t = 0;
  return {
    now: () => t,
    sleep: async (ms: number) => {
      t += ms;
    },
  };
}

describe("waitForValidation", () => {
  it("опрашивает, пока скан не станет valid", async () => {
    const statuses: ScanRead["validation_status"][] = ["pending", "pending", "valid"];
    let calls = 0;
    const clock = fakeClock();
    const outcome = await waitForValidation(async () => scan(statuses[calls++]), {
      intervalMs: 2000,
      timeoutMs: 60000,
      ...clock,
    });
    assert.equal(outcome.status, "valid");
    assert.equal(calls, 3);
  });

  it("возвращает ошибки проверки для invalid", async () => {
    const outcome = await waitForValidation(async () => scan("invalid"), fakeClock());
    assert.equal(outcome.status, "invalid");
    assert.equal(outcome.scan?.validation_errors?.[0].type, "INVALID_SCALE");
  });

  it("сообщает timeout, если проверка не закончилась", async () => {
    let calls = 0;
    const outcome = await waitForValidation(
      async () => {
        calls++;
        return scan("pending");
      },
      { intervalMs: 1000, timeoutMs: 5000, ...fakeClock() },
    );
    assert.equal(outcome.status, "timeout");
    assert.ok(calls >= 5 && calls <= 7);
  });
});
