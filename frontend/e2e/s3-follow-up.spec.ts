/**
 * S3 — повторный визит: у пациента уже есть замер; новый скан того же
 * пациента → новый замер → в карточке пациента динамика CVAI по визитам.
 * Ориентиры ставятся через API (клики проверяет S2).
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
} from "./support/stack";

let account: Account;

test.beforeAll(async () => {
  account = await createAccount("s3");
});

test.afterAll(async () => {
  if (account) await deleteAccount(account);
});

async function visit(page: Page, identifier: string, caseName: string): Promise<string> {
  const projectId = await uploadScan(page, identifier, caseName);
  const token = await accessToken(account);
  await putCorpusLandmarks(token, await workingVersionId(token, projectId), caseName);
  await page.reload();
  await waitForModel(page);
  await goToStep(page, 3, "Анализ");
  await measureAndSave(page);
  return projectId;
}

test("S3: второй визит → динамика CVAI в карточке пациента", async ({ page }) => {
  const identifier = `SYN-S3-${Date.now()}`;
  await login(page, account);
  await createPatient(page, identifier);

  const projectId = await visit(page, identifier, "plagio_right_6mm"); // CVAI 3.06 %
  await visit(page, identifier, "sym_120x150"); // CVAI 0 %

  const token = await accessToken(account);
  const project = await backend<{ patient_id: string }>(token, `/projects/${projectId}`);
  await page.goto(`/patients/${project.patient_id}`);

  await expect(page.getByText("Разница с прошлым визитом")).toBeVisible();
  await expect(page.getByText("(улучшение)").first()).toBeVisible();
  await expect(page.getByText(/3[.,]1% → 0[.,]0%/)).toBeVisible();
  // Без протокола клиники степени не показываются (Q2).
  await expect(page.getByText("Пороги классификации не заданы в протоколе клиники")).toBeVisible();
});
