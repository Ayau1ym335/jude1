/**
 * Подготовка данных e2e через API локального Supabase и backend:
 * пользователь + клиника (как это делает администратор платформы),
 * удаление всего созданного, вспомогательные вызовы API от имени пользователя.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { randomUUID } from "node:crypto";

import { E2E } from "./env";

export interface Account {
  email: string;
  password: string;
  userId: string;
  clinicId: string;
}

type Point3 = [number, number, number];
export interface Landmarks {
  nasion: Point3;
  tragus_left: Point3;
  tragus_right: Point3;
}

function serviceHeaders(): Record<string, string> {
  return {
    apikey: E2E.serviceKey,
    Authorization: `Bearer ${E2E.serviceKey}`,
    "Content-Type": "application/json",
  };
}

async function ok(res: Response, what: string): Promise<Response> {
  if (!res.ok) throw new Error(`${what}: HTTP ${res.status} ${await res.text()}`);
  return res;
}

async function rest(path: string, init: RequestInit = {}): Promise<unknown> {
  const res = await fetch(`${E2E.supabaseUrl}/rest/v1/${path}`, {
    ...init,
    headers: { ...serviceHeaders(), Prefer: "return=representation", ...init.headers },
  });
  await ok(res, `REST ${path}`);
  const text = await res.text();
  return text ? JSON.parse(text) : null;
}

/** Технолог новой синтетической клиники (Q1: клиника — арендатор). */
export async function createAccount(label: string): Promise<Account> {
  const email = `e2e-${label}-${randomUUID().slice(0, 8)}@example.test`;
  const password = `Synthetic-${randomUUID()}`;
  const res = await fetch(`${E2E.supabaseUrl}/auth/v1/admin/users`, {
    method: "POST",
    headers: serviceHeaders(),
    body: JSON.stringify({ email, password, email_confirm: true }),
  });
  const user = (await (await ok(res, "create user")).json()) as { id: string };
  const [clinic] = (await rest("clinics", {
    method: "POST",
    body: JSON.stringify({ name: `E2E clinic ${label} (synthetic)` }),
  })) as { id: string }[];
  await rest("user_profiles", {
    method: "POST",
    body: JSON.stringify({ user_id: user.id, clinic_id: clinic.id, role: "technician" }),
  });
  return { email, password, userId: user.id, clinicId: clinic.id };
}

/**
 * Удаляет данные пациентов клиники и файлы сканов. Журнал аудита только
 * дополняется (Q10) и ссылается на клинику и пользователя — они остаются
 * (в CI база одноразовая).
 */
export async function deleteAccount(account: Account): Promise<void> {
  const c = account.clinicId;
  const patients = (await rest(`patients?clinic_id=eq.${c}&select=id`)) as { id: string }[];
  const pids = patients.map((p) => p.id).join(",");
  if (pids) {
    const scans = (await rest(`scans?patient_id=in.(${pids})&select=id,file_url,preview_mesh_url`)) as {
      id: string;
      file_url: string;
      preview_mesh_url: string | null;
    }[];
    const projects = (await rest(`projects?patient_id=in.(${pids})&select=id`)) as { id: string }[];
    const prids = projects.map((p) => p.id).join(",");
    const versions = prids
      ? ((await rest(`project_versions?project_id=in.(${prids})&select=id`)) as { id: string }[])
      : [];
    const vids = versions.map((v) => v.id).join(",");
    const sids = scans.map((s) => s.id).join(",");
    const del = (path: string) => rest(path, { method: "DELETE" });
    await del(`head_measurements?patient_id=in.(${pids})`);
    if (vids) await del(`trim_lines?version_id=in.(${vids})`);
    if (sids) await del(`head_landmarks?scan_id=in.(${sids})`);
    if (prids) {
      await del(`head_zones?project_id=in.(${prids})`);
      await rest(`project_versions?project_id=in.(${prids})`, {
        method: "PATCH",
        body: JSON.stringify({ parent_version_id: null }),
      });
      await del(`project_versions?project_id=in.(${prids})`);
      await del(`projects?id=in.(${prids})`);
    }
    for (const s of scans) await del(`jobs?payload->>scan_id=eq.${s.id}`);
    if (sids) await del(`scans?id=in.(${sids})`);
    await del(`patients?clinic_id=eq.${c}`);
    if (scans.length) {
      await fetch(`${E2E.supabaseUrl}/storage/v1/object/scan-files`, {
        method: "DELETE",
        headers: serviceHeaders(),
        body: JSON.stringify({
          prefixes: scans.flatMap((s) =>
            s.preview_mesh_url ? [s.file_url, s.preview_mesh_url] : [s.file_url]
          ),
        }),
      });
    }
  }
}

export async function accessToken(account: Account): Promise<string> {
  const res = await fetch(`${E2E.supabaseUrl}/auth/v1/token?grant_type=password`, {
    method: "POST",
    headers: { apikey: E2E.anonKey, "Content-Type": "application/json" },
    body: JSON.stringify({ email: account.email, password: account.password }),
  });
  return ((await (await ok(res, "sign in")).json()) as { access_token: string }).access_token;
}

/** Вызов backend от имени пользователя. */
export async function backend<T>(
  token: string,
  path: string,
  init: RequestInit = {}
): Promise<T> {
  const res = await fetch(`${E2E.apiUrl}${path}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
      ...init.headers,
    },
  });
  return (await (await ok(res, `${init.method ?? "GET"} ${path}`)).json()) as T;
}

export function corpusFile(caseName: string): string {
  return join(E2E.corpusDir, `${caseName}.stl`);
}

export function corpusLandmarks(caseName: string): Landmarks {
  return JSON.parse(
    readFileSync(join(E2E.corpusDir, `${caseName}.landmarks.json`), "utf8")
  ) as Landmarks;
}

/** Рабочая (последняя) версия проекта. */
export async function workingVersionId(token: string, projectId: string): Promise<string> {
  const versions = await backend<{ id: string; created_at: string }[]>(
    token,
    `/projects/${projectId}/versions`
  );
  return versions.sort((a, b) => a.created_at.localeCompare(b.created_at)).at(-1)!.id;
}

/** Ориентиры эталонного случая — вместо кликов, когда нужны точные числа. */
export async function putCorpusLandmarks(
  token: string,
  versionId: string,
  caseName: string
): Promise<void> {
  await backend(token, `/versions/${versionId}/landmarks`, {
    method: "PUT",
    body: JSON.stringify({ ...corpusLandmarks(caseName), source: "manual" }),
  });
}
