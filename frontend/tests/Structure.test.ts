/**
 * Структура фронтенда (FE-01, AGENTS.md):
 * доменные компоненты — в features/<domain>/, у каждого одна копия;
 * в components/ — только общие UI (ui/) и AppLayout. Файлов-прокладок
 * (одни re-export) вне index.ts нет.
 */
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { basename, join, relative } from "node:path";

const ROOT = join(__dirname, "..");

function* files(dir: string): Generator<string> {
  for (const name of readdirSync(dir)) {
    if (name === "node_modules" || name.startsWith(".")) continue;
    const path = join(dir, name);
    if (statSync(path).isDirectory()) yield* files(path);
    else if (/\.(ts|tsx|js|jsx)$/.test(name)) yield path;
  }
}

const rel = (p: string) => relative(ROOT, p).replace(/\\/g, "/");

describe("Структура компонентов", () => {
  it("в components/ только ui/ и AppLayout", () => {
    assert.deepEqual(readdirSync(join(ROOT, "components")).sort(), ["AppLayout.tsx", "ui"]);
  });

  it("у каждого компонента в features/ одна копия", () => {
    const seen = new Map<string, string[]>();
    for (const file of files(join(ROOT, "features"))) {
      const name = basename(file).replace(/\.(tsx?|jsx?)$/, "");
      if (name === "index") continue;
      seen.set(name, [...(seen.get(name) ?? []), rel(file)]);
    }
    const duplicates = [...seen.values()].filter((paths) => paths.length > 1);
    assert.deepEqual(duplicates, []);
  });

  it("в features/ нет файлов-прокладок из одних re-export", () => {
    const shims: string[] = [];
    for (const file of files(join(ROOT, "features"))) {
      if (basename(file).startsWith("index.")) continue;
      const code = readFileSync(file, "utf8")
        .split(/\r?\n/)
        .map((l) => l.trim())
        .filter((l) => l && !l.startsWith("//"));
      if (code.length > 0 && code.every((l) => /^export .* from ["']/.test(l))) {
        shims.push(rel(file));
      }
    }
    assert.deepEqual(shims, []);
  });

  it("никто не импортирует удалённые копии из components/", () => {
    const offenders: string[] = [];
    const pattern = /from ["'](?:@\/|(?:\.\.\/)+)components\/(?!ui\/|AppLayout["'])/;
    for (const dir of ["app", "features", "lib", "src", "tests"]) {
      for (const file of files(join(ROOT, dir))) {
        readFileSync(file, "utf8")
          .split(/\r?\n/)
          .forEach((line, i) => {
            if (pattern.test(line)) offenders.push(`${rel(file)}:${i + 1}`);
          });
      }
    }
    assert.deepEqual(offenders, []);
  });
});
