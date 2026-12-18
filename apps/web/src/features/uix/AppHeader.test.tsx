// CT-FN-UIX-01 (shell header): every main screen is reachable from every screen; the header
// grants nothing (the server answers for each screen).
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import { t } from "../../i18n";
import { AppHeader } from "./AppHeader";

afterEach(cleanup);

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
});
