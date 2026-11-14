/**
 * S1 — первичный приём: технолог входит, заводит карточку младенца,
 * загружает скан головы; worker проверяет скан, создаётся проект,
 * viewer показывает модель.
 */
import { expect, test } from "@playwright/test";

import { createPatient, login, uploadScan, waitForModel } from "./support/flows";
import { createAccount, deleteAccount, type Account } from "./support/stack";

let account: Account;

test.beforeAll(async () => {
  account = await createAccount("s1");
});

test.afterAll(async () => {
  if (account) await deleteAccount(account);
});

test("S1: пациент → скан → проверка → проект", async ({ page }) => {
  const identifier = `SYN-S1-${Date.now()}`;

  await login(page, account);
  await createPatient(page, identifier);
  const projectId = await uploadScan(page, identifier, "plagio_right_6mm");

  await waitForModel(page);
  await expect(page.getByText("Шаг 1 из 6")).toBeVisible();
  await expect(page.getByText("Статус валидации:")).toBeVisible();

  // Проект виден в карточке пациента.
  await page.getByRole("button", { name: "← К карточке пациента" }).click();
  await expect(page.getByText(identifier).first()).toBeVisible();
  await expect(page.getByText("Краниальный шлем").first()).toBeVisible();
  expect(projectId).toMatch(/^[0-9a-f-]{36}$/);
});
