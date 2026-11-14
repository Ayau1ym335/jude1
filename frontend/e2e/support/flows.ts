/** Шаги пользователя в интерфейсе, общие для сценариев S1–S3. */
import { expect, type Page } from "@playwright/test";

import { corpusFile, type Account } from "./stack";

export async function login(page: Page, account: Account): Promise<void> {
  await page.goto("/login");
  await page.getByLabel("Email").fill(account.email);
  await page.getByLabel("Пароль").fill(account.password);
  await page.getByRole("button", { name: "Войти" }).click();
  await page.waitForURL("**/dashboard");
}

/** Карточка младенца через форму «Добавить пациента». */
export async function createPatient(page: Page, identifier: string): Promise<void> {
  await page.goto("/patients");
  await page.getByRole("button", { name: "Добавить пациента" }).click();
  await page.getByLabel("Идентификатор").fill(identifier);
  await page.getByLabel("Дата рождения младенца").fill("2026-07-01");
  await page.getByRole("button", { name: "Создать пациента" }).click();
  await expect(page.getByText(identifier).first()).toBeVisible();
}

/**
 * Загрузка скана: файл → Storage → проверка worker'ом → проект.
 * Возвращает id созданного проекта.
 */
export async function uploadScan(page: Page, identifier: string, caseName: string): Promise<string> {
  await page.goto("/upload");
  const patientSelect = page.getByLabel("Пациент");
  const option = patientSelect.locator("option", { hasText: identifier });
  await patientSelect.selectOption(await option.getAttribute("value"));
  await page.getByLabel("Технология съёмки").selectOption("structured_light");
  await page.locator('input[type="file"]').setInputFiles(corpusFile(caseName));
  await page.getByRole("button", { name: "Загрузить" }).click();

  await expect(page.getByText("Скан загружен и проверен.")).toBeVisible({ timeout: 120_000 });
  await page.getByRole("button", { name: "Открыть проект" }).click();
  await page.waitForURL(/\/projects\/[0-9a-f-]+\/viewer/);
  return page.url().match(/\/projects\/([0-9a-f-]+)\/viewer/)![1];
}

/** Viewer загрузил 3D-модель. */
export async function waitForModel(page: Page): Promise<void> {
  await expect(page.getByText("Загрузка 3D-модели головы младенца...")).toBeHidden({
    timeout: 180_000,
  });
  await expect(page.locator("canvas").first()).toBeVisible();
}

/** Переход по навигации шагов слева (кнопка «<номер> <название>»). */
export async function goToStep(page: Page, step: number, title: string): Promise<void> {
  await page.getByRole("button", { name: new RegExp(`^${step}\\s*${title}`) }).click();
  await expect(page.getByText(`Шаг ${step} из 6`)).toBeVisible();
}

/** Шаг 3: метрики посчитаны сервером; сохраняем замер в историю визитов. */
export async function measureAndSave(page: Page): Promise<string> {
  await page.getByRole("button", { name: "Метрики (CI, CVAI)" }).click();
  const cvaiRow = page.locator("tr", { hasText: "Индекс асимметрии (CVAI)" });
  await expect(cvaiRow).toContainText("%", { timeout: 60_000 });
  const cvaiText = (await cvaiRow.innerText()).replace(/\s+/g, " ");
  await page.getByRole("button", { name: "Сохранить замер" }).click();
  await expect(page.getByText("Замер сохранён в историю визитов пациента")).toBeVisible();
  return cvaiText;
}
