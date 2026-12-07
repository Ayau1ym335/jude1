// CT-FN-UIX-01: the shell's intended-use statement, about screen and step navigation.
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { JudeClient } from "@jude/contracts";

import type { About } from "./about";
import { AboutPanel } from "./AboutPanel";
import { IntendedUse } from "./IntendedUse";
import { CASE_STEPS, StepNav } from "./StepNav";

afterEach(cleanup);

// synthetic placeholder text for the test only: the approved statement is the product owner's
const TEXT = "Тестовая формулировка, строка один.\nСтрока два «как есть».";
const APPROVED: About = {
  intended_use: {
    status: "approved",
    version_id: "IU-test-1",
    text_ru: TEXT,
    approval_ref: "test",
  },
  build_version: "1.2.3+test",
  api_contract_version: "1",
};
const NOT_SET: About = {
  intended_use: { status: "NOT_SET", version_id: null, text_ru: null, approval_ref: null },
  build_version: "1.2.3+test",
  api_contract_version: "1",
};

function client(about: About | Error): JudeClient {
  const GET = vi.fn(async () => {
    if (about instanceof Error) throw about;
    return { data: about, error: undefined };
  });
  return { GET } as unknown as JudeClient;
}

describe("IntendedUse (SAF-01)", () => {
  it("shows the approved text verbatim with its version", () => {
    const { container } = render(<IntendedUse view={{ kind: "about", about: APPROVED }} />);
    const text = container.querySelector("p");
    expect(text?.textContent).toBe(TEXT); // line break and quotes untouched
    expect(container.querySelector("[data-version]")?.textContent).toBe("IU-test-1");
    expect(container.querySelector("[data-statement]")?.getAttribute("data-statement")).toBe(
      "IU-test-1",
    );
  });

  it("says the statement is not yet approved, and writes nothing in its place", () => {
    const { container } = render(<IntendedUse view={{ kind: "about", about: NOT_SET }} />);
    expect(screen.getByRole("status").textContent).toMatch(/ещё не добавлен/);
    expect(container.textContent).not.toContain(TEXT);
    expect(container.querySelector("[data-statement]")?.getAttribute("data-statement")).toBe(
      "not-set",
    );
  });

  it("reports an unreachable server", () => {
    render(<IntendedUse view={{ kind: "unavailable" }} />);
    expect(screen.getByRole("status").textContent).toMatch(/Сервер недоступен/);
  });
});

describe("AboutPanel", () => {
  it("shows the statement and the build version from the server", async () => {
    const { container } = render(<AboutPanel client={client(APPROVED)} />);
    expect((await screen.findByText(/Строка два/)).textContent).toBe(TEXT);
    expect(container.querySelector("[data-build]")?.textContent).toBe("1.2.3+test");
  });

  it("stays usable when the server is down", async () => {
    render(<AboutPanel client={client(new TypeError("offline"))} />);
    expect((await screen.findByRole("status")).textContent).toMatch(/Сервер недоступен/);
  });
});

describe("StepNav", () => {
  it("links the twelve workflow steps of the case, in order, with their labels", () => {
    render(<StepNav caseId="J-0000AA01" current="S8" />);
    const nav = screen.getByRole("navigation", { name: "Шаги работы с делом" });
    const links = within(nav).getAllByRole("link");
    expect(links.map((a) => a.getAttribute("data-step"))).toEqual([...CASE_STEPS]);
    expect(links[0]?.getAttribute("href")).toBe("/cases/J-0000AA01/case");
    expect(links[7]?.getAttribute("aria-current")).toBe("step");
    expect(links[7]?.textContent).toBe("Дизайн");
  });
});
