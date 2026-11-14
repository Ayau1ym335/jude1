/**
 * HeadDynamicsChart — динамика CVAI по визитам.
 *
 * CLIN-01 / решение Q2: по умолчанию классификации нет — показываются только
 * числа «не клинический вывод»; полосы и степени — только по порогам из
 * протокола клиники. CLIN-03: записи разных методик (v0.1 — знаменатель
 * min(A,B), head_metrics/1.0.0 — по протоколу) помечаются и не сравниваются.
 */
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import React from "react";
import ReactDOMServer from "react-dom/server";

import HeadDynamicsChart, {
  classifyCvai,
  formatDate,
  formatDateShort,
  measurementMethod,
  type HeadMeasurementItem,
} from "../features/metrics/HeadDynamicsChart";
import HeadMetricsPanel from "../features/helmet/HeadMetricsPanel";

const NEW_METHOD = {
  algorithm_version: "head_metrics/1.0.0",
  params: { diag_angle_deg: 30.0, cvai_denominator: "max" },
};

const VISIT_1: HeadMeasurementItem = {
  id: "cccccccc-0000-0000-0000-000000000001",
  measured_at: "2026-09-01T10:00:00+00:00",
  slice_z: 30.0,
  width_mm: 132.8,
  length_mm: 166.7,
  cephalic_index: 79.6,
  cva_mm: 8.96,
  cvai_percent: 6.83,
  ...NEW_METHOD,
};

const VISIT_2: HeadMeasurementItem = {
  id: "cccccccc-0000-0000-0000-000000000002",
  measured_at: "2026-10-01T10:00:00+00:00",
  slice_z: 30.0,
  width_mm: 133.6,
  length_mm: 167.3,
  cephalic_index: 79.8,
  cva_mm: 3.55,
  cvai_percent: 2.6,
  ...NEW_METHOD,
};

const LEGACY_VISIT: HeadMeasurementItem = {
  ...VISIT_1,
  id: "cccccccc-0000-0000-0000-000000000009",
  measured_at: "2026-08-01T10:00:00+00:00",
  cvai_percent: 7.2,
  algorithm_version: "v0.1",
  params: { diag_angle_deg: 30.0 },
};

// Пороги «протокола клиники» намеренно не совпадают со старыми 3.5/7/10.
const PROTOCOL_THRESHOLDS = { mild: 4, moderate: 8, severe: 12 };

const render = (el: React.ReactElement) => ReactDOMServer.renderToStaticMarkup(el);

describe("Классификация CVAI (Q2)", () => {
  it("без порогов протокола классификации нет", () => {
    assert.equal(classifyCvai(6.83, null), null);
  });

  it("с порогами протокола — степени по ним", () => {
    assert.equal(classifyCvai(2.6, PROTOCOL_THRESHOLDS)?.key, "normal");
    assert.equal(classifyCvai(6.83, PROTOCOL_THRESHOLDS)?.key, "mild");
    assert.equal(classifyCvai(9, PROTOCOL_THRESHOLDS)?.key, "moderate");
    assert.equal(classifyCvai(12.5, PROTOCOL_THRESHOLDS)?.key, "severe");
  });
});

describe("Методика измерения (CLIN-03)", () => {
  it("старые записи v0.1 считались по меньшей диагонали", () => {
    assert.deepEqual(measurementMethod(LEGACY_VISIT), { version: "v0.1", denominator: "min" });
    assert.deepEqual(measurementMethod(VISIT_1), {
      version: "head_metrics/1.0.0",
      denominator: "max",
    });
  });

  it("разница между визитами разной методики не считается", () => {
    const html = render(<HeadDynamicsChart measurements={[LEGACY_VISIT, VISIT_1]} />);
    assert.ok(html.includes("методика изменилась"));
    assert.ok(!html.includes("(улучшение)") && !html.includes("(ухудшение)"));
    assert.ok(html.includes("Записи сделаны разными методиками"));
    assert.ok(html.includes("v0.1 · min"));
  });
});

describe("HeadDynamicsChart — без порогов протокола", () => {
  it("не показывает степени и полосы, только значения", () => {
    const html = render(<HeadDynamicsChart measurements={[VISIT_1, VISIT_2]} />);
    for (const word of ["Норма", "Лёгкая", "Умеренная", "Тяжёлая", "Средняя"]) {
      assert.ok(!html.includes(word), `«${word}» без протокола показываться не должно`);
    }
    assert.ok(html.includes("Пороги классификации не заданы в протоколе клиники"));
    assert.ok(html.includes("6.8%") && html.includes("2.6%"));
    assert.ok(html.includes("01.09.26") && html.includes("01.10.26"));
  });
});

describe("HeadDynamicsChart — с порогами протокола", () => {
  it("показывает полосы и степени с числами протокола", () => {
    const html = render(
      <HeadDynamicsChart measurements={[VISIT_1, VISIT_2]} thresholds={PROTOCOL_THRESHOLDS} />
    );
    assert.ok(html.includes("4% Лёгкая") && html.includes("8% Умеренная"));
    assert.ok(html.includes("12% Тяжёлая"));
    assert.ok(!html.includes("3.5%"), "старые жёстко заданные пороги не используются");
    assert.ok(html.includes("протокол клиники"));
  });
});

describe("HeadDynamicsChart — таблица и динамика", () => {
  it("дата, CI, CVAI и разница с прошлым визитом", () => {
    const html = render(<HeadDynamicsChart measurements={[VISIT_1, VISIT_2]} />);
    for (const header of ["Дата визита", "CI (%)", "CVAI (%)", "Разница с прошлым визитом"]) {
      assert.ok(html.includes(header), header);
    }
    assert.ok(html.includes("— (базовый)"));
    assert.ok(html.includes("text-emerald-600") && html.includes("↓ 4.2% (улучшение)"));
  });

  it("ухудшение — красным", () => {
    const html = render(
      <HeadDynamicsChart
        measurements={[
          { ...VISIT_2, measured_at: "2026-09-01T10:00:00+00:00" },
          { ...VISIT_1, measured_at: "2026-10-01T10:00:00+00:00" },
        ]}
      />
    );
    assert.ok(html.includes("text-rose-600") && html.includes("↑ +4.2% (ухудшение)"));
  });

  it("сводка динамики при одной методике", () => {
    const html = render(<HeadDynamicsChart measurements={[VISIT_1, VISIT_2]} />);
    assert.ok(html.includes("Положительная динамика (улучшение)"));
    assert.ok(html.includes("6.8% → 2.6%"));
  });

  it("дисклеймер и формулировка без «лечения» (Q10)", () => {
    const html = render(<HeadDynamicsChart measurements={[VISIT_1]} />);
    assert.ok(html.includes("значения ориентировочные, не клинический вывод"));
    assert.ok(!/лечащ|лечени/i.test(html));
  });

  it("пустой список", () => {
    assert.ok(render(<HeadDynamicsChart measurements={[]} />).includes("Замеров пока нет"));
  });

  it("форматирование дат", () => {
    const formatted = formatDate("2026-09-01T10:00:00+00:00");
    assert.ok(formatted.includes("01") && formatted.includes("09") && formatted.includes("2026"));
    assert.ok(formatDateShort("2026-09-01T10:00:00+00:00").includes("01.09"));
  });
});

describe("HeadMetricsPanel — кнопка 'Сохранить замер'", () => {
  it("кнопка есть, когда метрики рассчитаны", () => {
    const metricsMock = {
      slice_height_mm: 30.0,
      width_mm: 132.8,
      length_mm: 166.7,
      cephalic_index: 79.6,
      circumference_mm: 470.9,
      diag_a_mm: 140.28,
      diag_b_mm: 131.32,
      diag_a_label: "Лево-назад ↔ Право-вперёд",
      diag_b_label: "Право-назад ↔ Лево-вперёд",
      diag_angle_deg: 30.0,
      cva_mm: 8.96,
      cvai_percent: 6.83,
      cvai_denominator: "max" as const,
      algorithm_version: "head_metrics/1.0.0",
      longer_diagonal: "A",
      shorter_diagonal: "B",
      asymmetry_direction: "Правая задняя зона уплощена",
      diag_points: {
        center: [0.0, 0.0],
        diag_a: [[-35.08, -60.76], [35.08, 60.76]],
        diag_b: [[35.08, -60.76], [-35.08, 60.76]],
      },
      contour: [[0, 0], [10, 0], [10, 10], [0, 10]],
    };

    const html = render(
      <HeadMetricsPanel scanId="test-scan-uuid" hasLandmarks={true} initialMetrics={metricsMock} />
    );
    assert.ok(html.includes("Сохранить замер"));
  });
});
