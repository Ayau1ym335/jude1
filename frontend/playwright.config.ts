/**
 * Playwright e2e — только сценарии S1 (первичный приём), S2 (проектирование),
 * S3 (повторный визит) (решение по P4).
 *
 * Стек: локальный Supabase (`supabase start` в корне репозитория) + backend
 * (uvicorn) + worker + Next.js. Backend, worker и фронтенд Playwright
 * запускает сам; ключи локального Supabase — из `supabase status -o env`:
 *
 *   E2E_SUPABASE_ANON_KEY=... E2E_SUPABASE_SERVICE_ROLE_KEY=... npm run e2e
 *
 * Тестовые головы — синтетический эталонный набор (backend/tests/golden),
 * выгружается в data/golden перед прогоном (global-setup).
 */
import { defineConfig, devices } from "@playwright/test";

import { E2E } from "./e2e/support/env";

const CI = Boolean(process.env.CI);

const backendEnv = {
  SUPABASE_URL: E2E.supabaseUrl,
  SUPABASE_ANON_KEY: E2E.anonKey,
  SUPABASE_SERVICE_ROLE_KEY: E2E.serviceKey,
  ENVIRONMENT: "development",
  PYTHONIOENCODING: "utf-8",
};

export default defineConfig({
  testDir: "./e2e",
  globalSetup: "./e2e/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  retries: CI ? 1 : 0,
  timeout: 600_000, // локально (Docker Desktop) каждый запрос к Supabase ~0.6 с
  expect: { timeout: 30_000 },
  reporter: CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: E2E.appUrl,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 900 },
    launchOptions: { args: ["--use-angle=swiftshader", "--enable-unsafe-swiftshader"] },
  },
  webServer: [
    {
      command: "python -m uvicorn app.main:app --port 8000",
      cwd: "../backend",
      url: `${E2E.apiUrl}/health`,
      env: backendEnv,
      reuseExistingServer: !CI,
      timeout: 120_000,
    },
    {
      command: "python -m app.worker",
      cwd: "../backend",
      env: backendEnv,
      wait: { stderr: /Worker/ },
      reuseExistingServer: false,
      timeout: 60_000,
    },
    {
      command: CI ? "npm run start" : "npm run dev",
      url: `${E2E.appUrl}/login`,
      env: {
        NEXT_PUBLIC_SUPABASE_URL: E2E.supabaseUrl,
        NEXT_PUBLIC_SUPABASE_ANON_KEY: E2E.anonKey,
        NEXT_PUBLIC_API_URL: E2E.apiUrl,
      },
      reuseExistingServer: !CI,
      timeout: 180_000,
    },
  ],
});
