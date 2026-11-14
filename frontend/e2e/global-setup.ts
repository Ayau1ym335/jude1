import { spawnSync } from "node:child_process";
import { join } from "node:path";

import { E2E } from "./support/env";

/** Выгружает синтетические головы эталонного набора (STL + ориентиры) в data/golden. */
export default function globalSetup(): void {
  const result = spawnSync("python", ["-m", "tests.golden.corpus", "--export", E2E.corpusDir], {
    cwd: join(__dirname, "..", "..", "backend"),
    stdio: "inherit",
    env: { ...process.env, PYTHONIOENCODING: "utf-8" },
  });
  if (result.status !== 0) {
    throw new Error("Не удалось выгрузить эталонные головы (python -m tests.golden.corpus)");
  }
}
