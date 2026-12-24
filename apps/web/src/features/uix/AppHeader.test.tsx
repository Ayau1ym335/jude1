// CT-FN-UIX-01 (shell header): every main screen is reachable from every screen; the header
// grants nothing (the server answers for each screen).
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { t } from "../../i18n";
import { AppHeader } from "./AppHeader";

const path = vi.hoisted(() => ({ current: null as string | null }));
vi.mock("next/navigation", () => ({ usePathname: () => path.current }));

afterEach(() => {
  cleanup();
  path.current = null;
});

describe("shell header", () => {
  it("links the start page and every main screen, in order", () => {
    render(<AppHeader />);
    const nav = screen.getByRole("navigation", { name: t("nav.main") });
    const links = within(nav).getAllByRole("link");
    expect(links.map((a) => [a.textContent, a.getAttribute("href")])).toEqual([
      [t("app.title"), "/"],
      [t("nav.cases"), "/cases"],
      [t("nav.users"), "/users"],
      [t("nav.audit"), "/audit"],
      [t("nav.config"), "/config"],
      [t("nav.about"), "/about"],
    ]);
  });

  it("marks the screen in view, and its sub-pages, as the current page", () => {
    path.current = "/cases/J-0000005Q/scans/x";
    render(<AppHeader />);
    const current = screen.getAllByRole("link").filter((a) => a.getAttribute("aria-current"));
    expect(current.map((a) => a.getAttribute("href"))).toEqual(["/cases"]);
    expect(current[0]!.getAttribute("aria-current")).toBe("page");
  });

  it("marks the start page only on the start page, and nothing on an unknown path", () => {
    path.current = "/";
    const { unmount } = render(<AppHeader />);
    let current = screen.getAllByRole("link").filter((a) => a.getAttribute("aria-current"));
    expect(current.map((a) => a.getAttribute("href"))).toEqual(["/"]);
    unmount();
    path.current = "/casesx"; // a prefix of a link is not that link
    render(<AppHeader />);
    current = screen.getAllByRole("link").filter((a) => a.getAttribute("aria-current"));
    expect(current).toHaveLength(0);
  });

  it("shows the mark next to the product name, hidden from assistive technology", () => {
    render(<AppHeader />);
    const home = screen.getByRole("link", { name: t("app.title") });
    const mark = home.querySelector("svg[data-logo]");
    expect(mark?.getAttribute("aria-hidden")).toBe("true");
  });
});
