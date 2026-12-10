// CT-FN-UIX-06: display decimals and the time zone follow the active configuration; nothing is
// defaulted in the browser.
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { DisplaySettingsNotice, DisplaySettingsProvider, Num, Time } from "./displaySettings";

const SETTINGS = {
  config_version: 4,
  display_decimals: { length_mm: 1, angle_deg: 0, percent: 2 },
  time_zone: "Asia/Almaty",
};

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function show(answer: () => Response | Promise<Response>) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => answer()),
  );
  render(
    <DisplaySettingsProvider client={createJudeClient("http://jude.test")}>
      <DisplaySettingsNotice />
      <p data-testid="length">
        <Num value={123.456789} kind="length_mm" />
      </p>
      <p data-testid="angle">
        <Num value={2.5} kind="angle_deg" />
      </p>
      <p data-testid="percent">
        <Num value={12.345} kind="percent" />
      </p>
      <p data-testid="time">
        <Time at="2026-12-07T09:05:30.123456Z" />
      </p>
    </DisplaySettingsProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("display settings", () => {
  it("formats every kind with its configured places and the clinic zone", async () => {
    show(() => json(SETTINGS));
    expect(await screen.findByText("123.5")).toBeTruthy();
    expect(screen.getByTestId("angle").textContent).toBe("2");
    expect(screen.getByTestId("percent").textContent).toBe("12.34"); // half to even
    expect(screen.getByTestId("time").textContent).toBe("2026-12-07 14:05 (UTC+05:00)");
    // the stored value stays full precision; only the text is rounded
    expect(
      screen.getByTestId("length").querySelector("[data-value]")?.getAttribute("data-value"),
    ).toBe("123.456789");
    expect(screen.getByTestId("time").querySelector("time")?.getAttribute("datetime")).toBe(
      "2026-12-07T09:05:30.123456Z",
    );
  });

  it("shows placeholders and the API's gates while the settings are not set", async () => {
    show(() =>
      json(
        {
          error: "CONFIG_NOT_SET",
          http_status: 409,
          message_ru: "Параметр конфигурации не задан.",
          step: null,
          gates: [
            {
              code: "CONFIG_NOT_SET",
              detail: "display_decimals",
              message_ru: "Не задано: display_decimals",
              step: null,
            },
          ],
          correlation_id: "c",
        },
        409,
      ),
    );
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText("Не задано: display_decimals")).toBeTruthy();
    for (const id of ["length", "angle", "percent", "time"]) {
      expect(screen.getByTestId(id).textContent).toBe(t("format.pending"));
    }
  });

  it("shows placeholders and a notice when the server cannot be reached", async () => {
    show(() => Promise.reject(new TypeError("offline")));
    expect(await screen.findByText(t("format.unavailable"))).toBeTruthy();
    expect(screen.getByTestId("length").textContent).toBe(t("format.pending"));
  });
});
