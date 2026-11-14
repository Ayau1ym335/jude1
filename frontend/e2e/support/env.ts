import { join } from "node:path";

function required(name: string): string {
  const value = process.env[name];
  if (!value) {
    throw new Error(
      `${name} не задан. Запустите \`supabase start\` и возьмите ключ из \`supabase status -o env\`.`
    );
  }
  return value;
}

/** Адреса и ключи локального стека для e2e. */
export const E2E = {
  supabaseUrl: process.env.E2E_SUPABASE_URL ?? "http://127.0.0.1:54321",
  apiUrl: process.env.E2E_API_URL ?? "http://127.0.0.1:8000",
  appUrl: process.env.E2E_APP_URL ?? "http://localhost:3000",
  get anonKey() {
    return required("E2E_SUPABASE_ANON_KEY");
  },
  get serviceKey() {
    return required("E2E_SUPABASE_SERVICE_ROLE_KEY");
  },
  /** Синтетические головы из backend/tests/golden (выгружает global-setup). */
  corpusDir: join(__dirname, "..", "..", "..", "data", "golden"),
};
