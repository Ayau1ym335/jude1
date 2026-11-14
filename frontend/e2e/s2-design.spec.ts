/**
 * S2 — проектирование: ориентиры кликами по 3D-модели → анализ (CI/CVAI,
 * карта асимметрии) → переход к коррекции.
 *
 * Скан смещён и повёрнут относительно начала координат: точки, поставленные
 * во viewer, должны прийти на backend в координатах файла (GEO-01).
 * Для проверки чисел ориентиры затем заменяются точными ориентирами эталона
 * через API — клики мышью не дают воспроизводимых координат.
 */
import { expect, test, type Page } from "@playwright/test";

import { createPatient, goToStep, login, measureAndSave, uploadScan, waitForModel } from "./support/flows";
import {
  accessToken,
  backend,
  createAccount,
  deleteAccount,
  putCorpusLandmarks,
  workingVersionId,
  type Account,
  type Landmarks,
} from "./support/stack";

const CASE = "plagio_right_6mm_posed";
// Поза случая — как в backend/tests/golden/corpus.py.
const POSE = { translate: [-120, 300, 15], rotateZ: -50, rotateX: -8 };
const HEAD = { a: 60, b: 75, c: 65, zc: 30 };

/** Точка файла → координаты эллипсоида до позы; 1 — на поверхности. */
function ellipsoidLevel(p: number[]): number {
  const [tx, ty, tz] = POSE.translate;
  const q = [p[0] - tx, p[1] - ty, p[2] - tz];
  const az = (POSE.rotateZ * Math.PI) / 180;
  const ax = (POSE.rotateX * Math.PI) / 180;
  // p = Rz·Rx·v + t  ⇒  v = Rxᵀ·Rzᵀ·(p − t)
  const r = [
    Math.cos(az) * q[0] + Math.sin(az) * q[1],
    -Math.sin(az) * q[0] + Math.cos(az) * q[1],
    q[2],
  ];
  const v = [r[0], Math.cos(ax) * r[1] + Math.sin(ax) * r[2], -Math.sin(ax) * r[1] + Math.cos(ax) * r[2]];
  return (v[0] / HEAD.a) ** 2 + (v[1] / HEAD.b) ** 2 + ((v[2] - HEAD.zc) / HEAD.c) ** 2;
}

async function pickOnModel(page: Page, dx: number, done: number): Promise<void> {
  const canvas = page.locator("canvas").first();
  const box = (await canvas.boundingBox())!;
  await page.mouse.click(box.x + box.width * (0.5 + dx), box.y + box.height * 0.5);
  await expect(page.getByTitle("Переставить точку")).toHaveCount(done);
}

let account: Account;

test.beforeAll(async () => {
  account = await createAccount("s2");
});

test.afterAll(async () => {
  if (account) await deleteAccount(account);
});

test("S2: ориентиры → анализ → коррекция", async ({ page }) => {
  const identifier = `SYN-S2-${Date.now()}`;
  await login(page, account);
  await createPatient(page, identifier);
  const projectId = await uploadScan(page, identifier, CASE);
  await waitForModel(page);

  // ── Шаг 2: ориентиры кликами по модели ───────────────────────────────────
  await goToStep(page, 2, "Метки");
  await page.getByRole("button", { name: "Начать расстановку" }).click();
  await pickOnModel(page, 0, 1);
  await pickOnModel(page, -0.08, 2);
  await pickOnModel(page, 0.08, 3);
  await page.getByRole("button", { name: "Сохранить ориентиры" }).click();
  await expect(page.getByText("Ориентиры головы зафиксированы")).toBeVisible();

  const token = await accessToken(account);
  const versionId = await workingVersionId(token, projectId);
  const saved = await backend<Landmarks>(token, `/versions/${versionId}/landmarks`);
  for (const point of [saved.nasion, saved.tragus_left, saved.tragus_right]) {
    // На поверхности головы в координатах файла (не центрированных viewer'ом).
    expect(ellipsoidLevel(point)).toBeGreaterThan(0.8);
    expect(ellipsoidLevel(point)).toBeLessThan(1.05);
  }

  // ── Шаг 3: анализ по точным ориентирам эталона ───────────────────────────
  await putCorpusLandmarks(token, versionId, CASE);
  await page.reload();
  await waitForModel(page);
  await expect(page.getByText("Ориентиры головы зафиксированы")).toBeVisible();
  await page.getByRole("button", { name: "К анализу асимметрии →" }).click();
  await expect(page.getByText("Шаг 3 из 6")).toBeVisible();

  const cvai = await measureAndSave(page);
  expect(cvai).toMatch(/3[.,]0[56]|3[.,]1\b/); // эталон: 3.06 %

  await page.getByRole("button", { name: "Карта асимметрии", exact: true }).click();
  await page.getByRole("button", { name: "Показать карту асимметрии" }).click();
  await expect(page.getByText("Легенда асимметрии")).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText("Модель была изменена, пересчитайте.")).toHaveCount(0);

  // ── Шаг 4: доступен после серверного факта «асимметрия рассчитана» ──────
  await page.getByRole("button", { name: "К коррекции (Шаг 4) →" }).click();
  await expect(page.getByText("Шаг 4 из 6")).toBeVisible();
});
