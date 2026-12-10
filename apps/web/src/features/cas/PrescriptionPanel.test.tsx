// CT-FN-CAS-06: attach the physician's prescription file to the case. The file goes up byte for
// byte (the server stores it unmodified; FN-CAS-07 serves the same bytes back) and is attached
// once; without any file the panel says approval is not possible (PRESCRIPTION_MISSING).
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { PrescriptionPanel } from "./PrescriptionPanel";
import { MAX_BYTES } from "./prescriptions";

const CASE = "J-0000005Q";
const PDF = "%PDF-1.4\n% synthetic\n%%EOF\n";

function item(id: string, name: string, over: Record<string, unknown> = {}) {
  return {
    id,
    file_name: name,
    sha256: "a".repeat(64),
    mime: "application/pdf",
    size_bytes: PDF.length,
    label: null,
    attached_by: "00000000-0000-4000-8000-000000000001",
    attached_at: "2026-12-10T08:00:00Z",
    ...over,
  };
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

type Sent = { url: URL; bytes: string; type: string | null; key: string | null };

function setup(lists: unknown[][], posts: Array<() => Response | Promise<Response>> = []) {
  const sent: Sent[] = [];
  let l = 0;
  let p = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      expect(url.pathname).toBe(`/api/v1/cases/${CASE}/prescriptions`);
      if (request.method === "POST") {
        sent.push({
          url,
          bytes: await request.clone().text(),
          type: request.headers.get("Content-Type"),
          key: request.headers.get("Idempotency-Key"),
        });
        return posts[Math.min(p++, posts.length - 1)]!();
      }
      return json({ case_id: CASE, prescriptions: lists[Math.min(l++, lists.length - 1)] });
    }),
  );
  render(<PrescriptionPanel client={createJudeClient("http://jude.test")} caseId={CASE} />);
  return { sent, user: userEvent.setup() };
}

const fileField = () => screen.getByLabelText(t("cas.rx.file")) as HTMLInputElement;
const button = () => screen.getByRole("button", { name: t("cas.rx.submit") }) as HTMLButtonElement;

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("prescription files", () => {
  it("uploads the file's bytes as they are, with its name and label", async () => {
    const { sent, user } = setup(
      [[], [item("p1", "Рецепт.pdf", { label: "Назначение" })]],
      [() => json(item("p1", "Рецепт.pdf", { label: "Назначение" }), 201)],
    );
    expect(await screen.findByText(t("cas.rx.none"))).toBeTruthy();
    await user.upload(fileField(), new File([PDF], "Рецепт.pdf", { type: "application/pdf" }));
    await user.type(screen.getByLabelText(t("cas.rx.label")), " Назначение ");
    await user.click(button());
    expect(await screen.findByText(t("cas.rx.attached"))).toBeTruthy();
    expect(await screen.findByText("Рецепт.pdf")).toBeTruthy();
    expect(sent).toHaveLength(1);
    expect(sent[0]!.bytes).toBe(PDF);
    expect(sent[0]!.type).toBe("application/octet-stream");
    expect(sent[0]!.url.searchParams.get("file_name")).toBe("Рецепт.pdf");
    expect(sent[0]!.url.searchParams.get("label")).toBe("Назначение");
    expect(sent[0]!.key).toMatch(/^[0-9a-f-]{36}$/);
  });

  it("sends no label when none is given", async () => {
    const { sent, user } = setup(
      [[]],
      [() => json(item("p1", "a.png", { mime: "image/png" }), 201)],
    );
    await screen.findByText(t("cas.rx.none"));
    await user.upload(fileField(), new File(["\x89PNG"], "a.png", { type: "image/png" }));
    await user.click(button());
    await screen.findByText(t("cas.rx.attached"));
    expect(sent[0]!.url.searchParams.has("label")).toBe(false);
  });

  it("lists the case's files with their type and size", async () => {
    setup([
      [
        item("p2", "b.png", { mime: "image/png", size_bytes: 9, label: "Новое" }),
        item("p1", "a.pdf"),
      ],
    ]);
    const first = await screen.findByText("b.png");
    expect(first.closest("li")!.textContent).toContain(t("cas.rx.type.png"));
    expect(first.closest("li")!.textContent).toContain("Новое");
    expect(screen.queryByText(t("cas.rx.none"))).toBeNull();
  });

  it("spares an upload the server would refuse: empty or over 20 MiB", async () => {
    const { sent, user } = setup([[]]);
    await screen.findByText(t("cas.rx.none"));
    await user.upload(fileField(), new File([], "empty.pdf", { type: "application/pdf" }));
    expect(screen.getByText(t("cas.rx.empty"))).toBeTruthy();
    expect(button().disabled).toBe(true);
    const big = new File(["x"], "big.pdf", { type: "application/pdf" });
    Object.defineProperty(big, "size", { value: MAX_BYTES + 1 });
    await user.upload(fileField(), big);
    expect(screen.getByText(t("cas.rx.tooLarge"))).toBeTruthy();
    expect(button().disabled).toBe(true);
    const exact = new File(["x"], "ok.pdf", { type: "application/pdf" });
    Object.defineProperty(exact, "size", { value: MAX_BYTES });
    await user.upload(fileField(), exact);
    expect(button().disabled).toBe(false);
    await user.type(screen.getByLabelText(t("cas.rx.label")), "x".repeat(121));
    expect(screen.getByText(t("cas.rx.labelTooLong"))).toBeTruthy();
    expect(button().disabled).toBe(true);
    expect(sent).toHaveLength(0);
  });

  it("shows the API's refusal (the type comes from the content)", async () => {
    const refusal = {
      error: "UNSUPPORTED_TYPE",
      http_status: 415,
      message_ru: "Тип файла не поддерживается.",
      step: "CURRENT",
      gates: [],
      correlation_id: "c",
    };
    const { user } = setup([[]], [() => json(refusal, 415)]);
    await screen.findByText(t("cas.rx.none"));
    await user.upload(fileField(), new File(["GIF89a"], "scan.pdf", { type: "application/pdf" }));
    await user.click(button());
    expect(await screen.findByText("Тип файла не поддерживается.")).toBeTruthy();
  });

  it("attaches a file once: the retry reuses its key, another file gets a new one", async () => {
    const { sent, user } = setup(
      [[], [item("p1", "a.pdf")], [item("p2", "b.pdf"), item("p1", "a.pdf")]],
      [
        () => Promise.reject(new TypeError("offline")),
        () => json(item("p1", "a.pdf"), 201),
        () => json(item("p2", "b.pdf"), 201),
      ],
    );
    await screen.findByText(t("cas.rx.none"));
    await user.upload(fileField(), new File([PDF], "a.pdf", { type: "application/pdf" }));
    await user.click(button());
    expect(await screen.findByText(t("cas.rx.unavailableSubmit"))).toBeTruthy();
    await user.click(button());
    await screen.findByText("a.pdf");
    await user.upload(fileField(), new File([PDF], "b.pdf", { type: "application/pdf" }));
    await user.click(button());
    await screen.findByText("b.pdf");
    expect(sent).toHaveLength(3);
    expect(sent[1]!.key).toBe(sent[0]!.key);
    expect(sent[2]!.key).not.toBe(sent[1]!.key);
  });
});

describe("prescription keys", () => {
  it("another file chosen after a failed upload is a new attachment", async () => {
    const { sent, user } = setup(
      [[], [item("p2", "b.pdf")]],
      [() => Promise.reject(new TypeError("offline")), () => json(item("p2", "b.pdf"), 201)],
    );
    await screen.findByText(t("cas.rx.none"));
    await user.upload(fileField(), new File([PDF], "a.pdf", { type: "application/pdf" }));
    await user.click(button());
    await screen.findByText(t("cas.rx.unavailableSubmit"));
    await user.upload(fileField(), new File([PDF + " "], "b.pdf", { type: "application/pdf" }));
    await user.click(button());
    await screen.findByText("b.pdf");
    expect(sent).toHaveLength(2);
    expect(sent[1]!.key).not.toBe(sent[0]!.key); // the same key with other bytes would be refused
  });
});
