/**
 * Типы API генерируются из контракта backend (FE-02, docs/api/openapi.json):
 * `npm run api:types`. Ручное объявление типа, для которого есть схема,
 * снова разойдётся с backend. CI проверяет актуальность сгенерированного файла.
 */
import { describe, it } from "node:test";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

const LIB = join(__dirname, "..", "lib");
const api = readFileSync(join(LIB, "api.ts"), "utf8");
const openapi = JSON.parse(
  readFileSync(join(__dirname, "..", "..", "docs", "api", "openapi.json"), "utf8")
) as { components: { schemas: Record<string, unknown> } };

/** Имя в lib/api.ts → схема OpenAPI. */
const GENERATED: Record<string, string> = {
  MeRead: "MeRead",
  PatientRead: "PatientRead",
  PatientCreate: "PatientCreate",
  PatientListRead: "PatientList",
  ProjectRead: "ProjectRead",
  ProjectListRead: "ProjectList",
  ProjectVersionRead: "ProjectVersionRead",
  VersionMeshUrl: "VersionMeshUrl",
  WorkflowCheckStepResponse: "CheckStepResponse",
  WorkflowFacts: "WorkflowFacts",
  DetectUnitsResponse: "DetectUnitsResponse",
  ConvertUnitsResponse: "ConvertUnitsResponse",
  HeadMetricsRead: "HeadMetricsResponse",
  CvaiThresholds: "CvaiThresholds",
  ClinicProtocol: "ClinicProtocol",
  MeasurementRead: "HeadMeasurementRead",
  MeasurementListRead: "HeadMeasurementList",
  MeasurementParams: "MeasurementRequest",
};

describe("Типы API из контракта", () => {
  it("сгенерированный файл существует и подключён", () => {
    assert.ok(existsSync(join(LIB, "api-types.gen.ts")));
    assert.match(api, /from "\.\/api-types\.gen"/);
  });

  for (const [name, schema] of Object.entries(GENERATED)) {
    it(`${name} берётся из схемы ${schema}`, () => {
      assert.ok(openapi.components.schemas[schema], `нет схемы ${schema}`);
      assert.doesNotMatch(api, new RegExp(`export interface ${name}\\b`));
      assert.match(api, new RegExp(`export type ${name}\\b[^;]*Schemas\\["${schema}"\\]`));
    });
  }

  it("в клиенте API нет any", () => {
    assert.doesNotMatch(api, /no-explicit-any|Record<string, any>/);
  });
});
