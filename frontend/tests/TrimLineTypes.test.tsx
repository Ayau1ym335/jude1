/**
 * Линии обрезки краниального шлема (решение Q12, DB-08).
 *
 * Типы — только forehead / ear_cutout / lower_edge; наследие AFO
 * (proximal / ankle / distal, afo_type / helmet_type) удалено из кода.
 * Перенесённые миграцией линии помечены needs_regeneration — их нужно
 * перестроить, панель это показывает.
 */
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import React from "react";
import ReactDOMServer from "react-dom/server";

import {
  TRIM_LINE_LABELS,
  TRIM_LINE_TYPES,
  needsRegeneration,
} from "../features/trim-lines/line-types";
import TrimLinesPanel from "../features/trim-lines/TrimLinesPanel";

describe("Типы линий обрезки", () => {
  it("только линии шлема, в порядке разметки", () => {
    assert.deepEqual([...TRIM_LINE_TYPES], ["forehead", "ear_cutout", "lower_edge"]);
    for (const type of TRIM_LINE_TYPES) {
      assert.ok(TRIM_LINE_LABELS[type].length > 0, type);
    }
  });

  it("линия, перенесённая из legacy-типа, требует перестроения", () => {
    const base = { anchor_points: [], curve_points: [] };
    assert.equal(needsRegeneration({ geometry_data: base }), false);
    assert.equal(
      needsRegeneration({ geometry_data: { ...base, needs_regeneration: true } }),
      true
    );
  });

  it("панель показывает подписи линий шлема", () => {
    const html = ReactDOMServer.renderToStaticMarkup(
      <TrimLinesPanel
        viewerRef={{ current: null }}
        scanId="s"
        versionId=""
        accessToken="t"
      />
    );
    for (const type of TRIM_LINE_TYPES) {
      assert.ok(html.includes(TRIM_LINE_LABELS[type]), type);
    }
    assert.ok(!/proximal|ankle|distal/.test(html));
  });
});

describe("Наследие AFO удалено из исходников", () => {
  const LEGACY = /["'](proximal|ankle|distal)["']|\b(proximal|ankle|distal)\s*:|\b(afo_type|helmet_type)\b/;
  const ROOTS = ["app", "features", "components", "lib", "src"];

  function* sources(dir: string): Generator<string> {
    for (const name of readdirSync(dir)) {
      const path = join(dir, name);
      if (statSync(path).isDirectory()) yield* sources(path);
      else if (/\.(ts|tsx|js|jsx)$/.test(name)) yield path;
    }
  }

  it("нет legacy-типов линий и afo_type/helmet_type", () => {
    const offenders: string[] = [];
    for (const root of ROOTS) {
      for (const file of sources(join(__dirname, "..", root))) {
        const lines = readFileSync(file, "utf8").split("\n");
        lines.forEach((line, i) => {
          if (LEGACY.test(line)) offenders.push(`${file}:${i + 1}`);
        });
      }
    }
    assert.deepEqual(offenders, []);
  });
});
