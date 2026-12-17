// CT-FN-SCN-01: a mesh file goes into the case unchanged. The request carries the bytes as they
// are (application/octet-stream), the display name, an Idempotency-Key kept across retries of
// the same file and the session's CSRF token; the stored SHA-256 is checked against the file on
// this computer; refusals are the server's and are shown with their gates.
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { createJudeClient } from "@jude/contracts";

import { t } from "../../i18n";
import { forgetSession, rememberCsrfToken } from "../iam/session";
import { UploadScan } from "./UploadScan";

const CASE = "J-0000005Q";
const SCAN = "00000000-0000-4000-8000-0000000000a1";
const JOB = "00000000-0000-4000-8000-0000000000b1";
// synthetic test bytes (ASCII STL header and a non-ASCII byte), never a real scan
const BYTES = new Uint8Array([0x73, 0x6f, 0x6c, 0x69, 0x64, 0x20, 0x74, 0x0a, 0xff, 0x00]);

async function sha256(bytes: Uint8Array<ArrayBuffer>): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function refusal(code: string, status: number, gates: object[] = []) {
  return json(
    {
      error: code,
      http_status: status,
      message_ru: `msg ${code}`,
      step: "CURRENT",
      gates,
      correlation_id: "c",
    },
    status,
  );
}

const JOB_STATUS = {
  job_id: JOB,
  type: "scan.parse.v1",
  status: "queued",
  attempts: 0,
  progress: null,
  result: null,
  error_code: null,
  message_ru: null,
  step: null,
  correlation_id: "c",
  created_at: "2026-12-17T08:00:00Z",
  finished_at: null,
};

type Sent = {
  url: URL;
  type: string | null;
  key: string | null;
  csrf: string | null;
  body: number[];
};
type Reply = () => Response | Promise<Response>;

function setup(uploads: Reply[]) {
  const sent: Sent[] = [];
  let u = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      if (url.pathname.startsWith("/api/v1/jobs/")) return json(JOB_STATUS);
      sent.push({
        url,
        type: request.headers.get("Content-Type"),
        key: request.headers.get("Idempotency-Key"),
        csrf: request.headers.get("X-CSRF-Token"),
        body: Array.from(new Uint8Array(await request.arrayBuffer())),
      });
      return uploads[Math.min(u++, uploads.length - 1)]!();
    }),
  );
  render(<UploadScan client={createJudeClient("http://jude.test")} caseId={CASE} />);
  return { sent, user: userEvent.setup() };
}

const file = (name = "head scan.stl", bytes: Uint8Array<ArrayBuffer> = BYTES, lastModified = 1) =>
  new File([bytes], name, { type: "model/stl", lastModified });
const input = () => screen.getByLabelText(t("scn.upload.file")) as HTMLInputElement;
const send = () => screen.getByRole("button", { name: t("scn.upload.send") }) as HTMLButtonElement;

afterEach(() => {
  cleanup();
  forgetSession();
  vi.unstubAllGlobals();
});

describe("scan upload", () => {
  it("sends the bytes unchanged and shows what was stored, checked against this file", async () => {
    rememberCsrfToken("csrf-1");
    const sha = await sha256(BYTES);
    const { sent, user } = setup([
      () => json({ scan_id: SCAN, job_id: JOB, original_sha: sha, size_bytes: BYTES.length }, 202),
    ]);
    expect(send().disabled).toBe(true); // no file yet
    await user.upload(input(), file());
    expect(
      screen.getByText(`head scan.stl · ${t("scn.upload.size")} ${BYTES.length}`),
    ).toBeTruthy();
    await user.click(send());
    expect(await screen.findByText(t("scn.upload.check.match"))).toBeTruthy();
    expect(sent).toHaveLength(1);
    const req = sent[0]!;
    expect(req.url.pathname).toBe(`/api/v1/cases/${CASE}/scans`);
    expect(req.url.searchParams.get("file_name")).toBe("head scan.stl");
    expect(req.type).toBe("application/octet-stream");
    expect(req.body).toEqual(Array.from(BYTES)); // byte for byte
    expect(req.key).toMatch(/.+/);
    expect(req.csrf).toBe("csrf-1");
    expect(screen.getByText(sha)).toBeTruthy();
    expect(screen.getByRole("link", { name: t("scn.upload.open") }).getAttribute("href")).toBe(
      `/cases/${CASE}/scans/${SCAN}`,
    );
    expect(await screen.findByText(t("job.queued"))).toBeTruthy(); // the parse job is followed
  });

  it("says when the stored SHA-256 differs from the file on this computer", async () => {
    const { user } = setup([
      () =>
        json({ scan_id: SCAN, job_id: JOB, original_sha: "00".repeat(32), size_bytes: 10 }, 202),
    ]);
    await user.upload(input(), file());
    await user.click(send());
    expect(await screen.findByText(t("scn.upload.check.mismatch"))).toBeTruthy();
    expect(screen.queryByText(t("scn.upload.check.match"))).toBeNull();
  });

  it("shows the server's refusal with its gates and nothing as stored", async () => {
    const gate = {
      code: "CONSENT_REF_MISSING",
      detail: null,
      message_ru: "Нет ссылки на согласие",
      step: "S1",
    };
    const { user } = setup([() => refusal("CONSENT_REF_MISSING", 409, [gate])]);
    await user.upload(input(), file());
    await user.click(send());
    expect(await screen.findByText("Нет ссылки на согласие")).toBeTruthy();
    expect(screen.queryByText(t("scn.upload.stored"))).toBeNull();
  });

  it("keeps the key for the same file and takes a new one for another file", async () => {
    const sha = await sha256(BYTES);
    const { sent, user } = setup([
      () => Promise.reject(new TypeError("network")),
      () => refusal("REAL_DATA_DISABLED", 409),
      () => json({ scan_id: SCAN, job_id: JOB, original_sha: sha, size_bytes: 10 }, 202),
    ]);
    await user.upload(input(), file());
    await user.click(send());
    expect(await screen.findByText(t("scn.upload.unavailable"))).toBeTruthy();
    await user.click(send());
    expect(await screen.findByText("msg REAL_DATA_DISABLED")).toBeTruthy();
    await user.upload(input(), file("other.stl", BYTES, 2));
    await user.click(send());
    await screen.findByText(t("scn.upload.stored"));
    expect(sent[0]!.key).toBe(sent[1]!.key);
    expect(sent[2]!.key).not.toBe(sent[1]!.key);
  });

  it("does not send an empty file or a name the server cannot keep", async () => {
    const { sent, user } = setup([]);
    await user.upload(input(), file("empty.stl", new Uint8Array([])));
    expect(screen.getByText(t("scn.upload.empty"))).toBeTruthy();
    expect(send().disabled).toBe(true);
    await user.upload(input(), file(`${"я".repeat(252)}.stl`));
    expect(screen.getByText(`${t("scn.upload.nameTooLong")} 255`)).toBeTruthy();
    expect(send().disabled).toBe(true);
    await user.upload(input(), file(`${"я".repeat(251)}.stl`));
    expect(send().disabled).toBe(false);
    // 255 characters as the server counts them (code points), 506 UTF-16 units
    await user.upload(input(), file(`${"\u{1F600}".repeat(251)}.stl`));
    expect(send().disabled).toBe(false);
    await user.upload(input(), file("bad\u0001name.stl"));
    expect(screen.getByText(t("scn.upload.nameCharacters"))).toBeTruthy();
    expect(send().disabled).toBe(true);
    expect(sent).toHaveLength(0);
  });

  it("a new file clears the previous result", async () => {
    const sha = await sha256(BYTES);
    const { user } = setup([
      () => json({ scan_id: SCAN, job_id: JOB, original_sha: sha, size_bytes: 10 }, 202),
    ]);
    await user.upload(input(), file());
    await user.click(send());
    await screen.findByText(t("scn.upload.stored"));
    await user.upload(input(), file("next.stl", BYTES, 3));
    expect(screen.queryByText(t("scn.upload.stored"))).toBeNull();
  });
});
