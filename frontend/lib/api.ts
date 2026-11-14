/**
 * Centralized API client for Jude Cranial Helmets platform.
 */

import type { components } from "./api-types.gen";

type ApiResponse = Record<string, unknown>;

const getApiUrl = (): string => {
  return process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000";
};

async function handleResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const errorBody = await response.json().catch(() => ({})) as ApiResponse;
    const message =
      (errorBody && (errorBody["detail"] || errorBody["message"])) ||
      `HTTP error ${response.status}: ${response.statusText}`;
    throw new Error(typeof message === "string" ? message : JSON.stringify(message));
  }
  return response.json() as Promise<T>;
}

function authHeaders(token?: string, extraHeaders?: HeadersInit): HeadersInit {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }
  if (extraHeaders) {
    Object.assign(headers, extraHeaders);
  }
  return headers;
}

/** Схемы контракта backend: docs/api/openapi.json → npm run api:types. */
type Schemas = components["schemas"];

export type Point3 = [number, number, number];
export type PatientSide = "left" | "right" | "both";

/** Текущий пользователь (GET /me). clinic_id = null — пользователь не привязан к клинике. */
export type MeRead = Schemas["MeRead"];
export type PatientRead = Schemas["PatientRead"];
export type PatientCreate = Schemas["PatientCreate"];
export type PatientListRead = Schemas["PatientList"];

/** Ошибка или предупреждение проверки скана (UNITS_CONFIRMATION_REQUIRED — не блокирует). */
export interface ScanValidationIssue {
  type: string;
  message: string;
}

export type ScanRead = Omit<Schemas["ScanRead"], "validation_errors"> & {
  validation_errors?: ScanValidationIssue[] | null;
};

type WithPoints<T> = Omit<T, "nasion" | "tragus_left" | "tragus_right"> & {
  nasion: Point3;
  tragus_left: Point3;
  tragus_right: Point3;
};

/** Снимок ориентиров версии проекта (Q7). version_id = null — унаследованная запись скана. */
export type LandmarkRead = WithPoints<Schemas["LandmarkRead"]>;
export type LandmarkUpsert = WithPoints<Schemas["LandmarkUpsert"]>;

export type ProjectRead = Schemas["ProjectRead"];
export type ProjectListRead = Schemas["ProjectList"];
export type ProjectVersionRead = Schemas["ProjectVersionRead"];

/** Подписанная ссылка на mesh версии (GET /projects/{id}/versions/{vid}/mesh). */
export type VersionMeshUrl = Schemas["VersionMeshUrl"];

/** Типы линий обрезки шлема (legacy-типы AFO удалены, решение Q12). */
export type TrimLineType = Schemas["TrimLineRead"]["line_type"];

/** geometry_data в схеме — произвольный JSON; форму задаёт POST /trim-lines. */
export type TrimLineRead = Omit<Schemas["TrimLineRead"], "geometry_data"> & {
  geometry_data: {
    anchor_points: Point3[];
    curve_points: Point3[];
    /** Линия перенесена миграцией из legacy-типа — нарисовать заново. */
    needs_regeneration?: boolean;
    legacy_line_type?: string;
  };
};

export type TrimLineCreate = Omit<Schemas["TrimLineCreate"], "anchor_points" | "curve_points"> & {
  anchor_points: Point3[];
  curve_points: Point3[];
};

/** Ответ POST /geometry/apply-smoothing — новая версия проекта (без response_model). */
export interface SmoothingResult {
  new_mesh_url: string;
  center_vertex_idx: number;
  vertices_moved: number;
}

/** Ответ на проверку перехода между шагами мастера шлема. */
export type WorkflowCheckStepResponse = Schemas["CheckStepResponse"];

/** Признаки готовности шагов — выводятся сервером из фактов (GET /projects/{id}/workflow). */
export type WorkflowFacts = Schemas["WorkflowFacts"];

export type ScanUnits = "mm" | "cm" | "m" | "unknown";

/** Ответ на определение единиц скана. */
export type DetectUnitsResponse = Schemas["DetectUnitsResponse"];

/** Ответ на конвертацию единиц. */
export type ConvertUnitsResponse = Schemas["ConvertUnitsResponse"];

export type HeadZoneType = "angular_sector" | "cap" | "center_radius";

export interface HeadZoneDefinition {
  angle_min_deg?: number;
  angle_max_deg?: number;
  z_min?: number;
  z_max?: number | null;
  center?: [number, number, number];
  radius?: number;
  frame?: {
    origin: [number, number, number];
    R: number[][];
  };
  label?: string;
  name_ru?: string;
}

/** definition в схеме — произвольный JSON; форму задают параметрические зоны. */
export type HeadZone = Omit<Schemas["HeadZoneRead"], "definition"> & {
  definition: HeadZoneDefinition;
};

export type HeadMetricsRead = Schemas["HeadMetricsResponse"];

/** Ответ POST /geometry/asymmetry-map (без response_model). */
export interface AsymmetryRead {
  distances: number[];
  mesh_url?: string | null;
}

/** Нижние границы степеней по CVAI, % (протокол клиники). */
export type CvaiThresholds = Schemas["CvaiThresholds"];

/** Протокол клиники (GET /clinics/me/protocol). Порогов нет — классификации нет (Q2). */
export type ClinicProtocol = Schemas["ClinicProtocol"];

export type MeasurementRead = Schemas["HeadMeasurementRead"];
export type MeasurementListRead = Schemas["HeadMeasurementList"];

/** Параметры серверного расчёта измерения (числа считает сервер, CLIN-02). */
export type MeasurementParams = Schemas["MeasurementRequest"];

export const api = {
  async me(token: string) {
    const res = await fetch(`${getApiUrl()}/me`, { headers: authHeaders(token) });
    return handleResponse<MeRead>(res);
  },

  patients: {
    async list(token: string, limit = 100, offset = 0) {
      const res = await fetch(
        `${getApiUrl()}/patients?limit=${limit}&offset=${offset}`,
        { headers: authHeaders(token) }
      );
      return handleResponse<PatientListRead>(res);
    },

    async get(token: string, id: string) {
      const res = await fetch(`${getApiUrl()}/patients/${id}`, {
        headers: authHeaders(token),
      });
      return handleResponse<PatientRead>(res);
    },

    async create(token: string, payload: PatientCreate) {
      const res = await fetch(`${getApiUrl()}/patients`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<PatientRead>(res);
    },
  },

  scans: {
    async get(token: string, id: string) {
      const res = await fetch(`${getApiUrl()}/scans/${id}`, {
        headers: authHeaders(token),
      });
      return handleResponse<ScanRead>(res);
    },

    async create(
      token: string,
      payload: {
        patient_id: string;
        file_url: string;
        file_format: "stl" | "obj" | "ply";
        scan_source?: "patient_direct" | "structured_light" | "photogrammetry";
      }
    ) {
      const res = await fetch(`${getApiUrl()}/scans`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<ScanRead>(res);
    },

    /** Унаследованные ориентиры уровня скана (только чтение). */
    async getLandmarks(token: string, scanId: string) {
      const res = await fetch(`${getApiUrl()}/scans/${scanId}/landmarks`, {
        headers: authHeaders(token),
      });
      return handleResponse<LandmarkRead>(res);
    },
  },

  /** Снимок версии проекта: ориентиры (Q7). */
  versions: {
    /** Ориентиры версии; null — метки ещё не расставлены (HTTP 404). */
    async getLandmarks(token: string, versionId: string): Promise<LandmarkRead | null> {
      const res = await fetch(`${getApiUrl()}/versions/${versionId}/landmarks`, {
        headers: authHeaders(token),
      });
      if (res.status === 404) return null;
      return handleResponse<LandmarkRead>(res);
    },

    async saveLandmarks(token: string, versionId: string, payload: LandmarkUpsert) {
      const res = await fetch(`${getApiUrl()}/versions/${versionId}/landmarks`, {
        method: "PUT",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<LandmarkRead>(res);
    },
  },

  projects: {
    async list(token: string, patientId?: string) {
      const url = patientId
        ? `${getApiUrl()}/projects?patient_id=${patientId}`
        : `${getApiUrl()}/projects`;
      const res = await fetch(url, {
        headers: authHeaders(token),
      });
      return handleResponse<ProjectListRead>(res);
    },

    async get(token: string, id: string) {
      const res = await fetch(`${getApiUrl()}/projects/${id}`, {
        headers: authHeaders(token),
      });
      return handleResponse<ProjectRead>(res);
    },

    async create(
      token: string,
      payload: {
        patient_id: string;
        scan_id: string;
        product_type?: string;
      }
    ) {
      const res = await fetch(`${getApiUrl()}/projects`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<ProjectRead>(res);
    },

    async versionMeshUrl(token: string, projectId: string, versionId: string) {
      const res = await fetch(
        `${getApiUrl()}/projects/${projectId}/versions/${versionId}/mesh`,
        { headers: authHeaders(token) }
      );
      return handleResponse<VersionMeshUrl>(res);
    },

    async versions(token: string, id: string) {
      const res = await fetch(`${getApiUrl()}/projects/${id}/versions`, {
        headers: authHeaders(token),
      });
      return handleResponse<ProjectVersionRead[]>(res);
    },

    async update(
      token: string,
      id: string,
      payload: { status: ProjectRead["status"] }
    ) {
      const res = await fetch(`${getApiUrl()}/projects/${id}`, {
        method: "PATCH",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<ProjectRead>(res);
    },

    /** Получить список зон головы для проекта */
    async getZones(token: string, projectId: string): Promise<HeadZone[]> {
      const res = await fetch(`${getApiUrl()}/projects/${projectId}/zones`, {
        headers: authHeaders(token),
      });
      return handleResponse<HeadZone[]>(res);
    },

    /** Инициализировать зоны головы по умолчанию для проекта */
    async initDefaultZones(token: string, projectId: string): Promise<HeadZone[]> {
      const res = await fetch(`${getApiUrl()}/projects/${projectId}/zones/default`, {
        method: "POST",
        headers: authHeaders(token),
      });
      return handleResponse<HeadZone[]>(res);
    },
  },

  clinics: {
    async getProtocol(token: string): Promise<ClinicProtocol> {
      const res = await fetch(`${getApiUrl()}/clinics/me/protocol`, {
        headers: authHeaders(token),
      });
      return handleResponse<ClinicProtocol>(res);
    },
  },

  /** Управление переходами между шагами мастера шлема. */
  workflow: {
    /**
     * Проверить и выполнить переход на target_step (шаг сохраняет сервер).
     *
     * - 422 с blocked_by_step → переход заблокирован (нет меток / асимметрии)
     * - 200 + requires_confirmation=true → нужен диалог, шаг не изменён
     * - 200 + allowed=true → шаг сохранён, current_step = target_step
     */
    async checkStep(
      token: string,
      projectId: string,
      targetStep: number,
      confirmed = false,
    ): Promise<WorkflowCheckStepResponse> {
      const res = await fetch(
        `${getApiUrl()}/projects/${projectId}/workflow/check-step`,
        {
          method: "POST",
          headers: authHeaders(token),
          body: JSON.stringify({ target_step: targetStep, confirmed }),
        },
      );
      if (res.status === 422) {
        const body = await res.json() as { detail: unknown };
        const detail = body.detail;
        // Ошибка валидации запроса FastAPI (detail — список) — это не блокировка шага.
        if (!detail || typeof detail !== "object" || Array.isArray(detail)) {
          throw new Error("Некорректный запрос перехода между шагами.");
        }
        return {
          allowed: false,
          target_step: targetStep,
          current_step: 0,
          blocked_by_step: ((detail as Record<string, unknown>)["blocked_by_step"] as number) ?? null,
          message: ((detail as Record<string, unknown>)["message"] as string) ?? "Переход заблокирован.",
          requires_confirmation: false,
          confirmation_message: null,
        };
      }
      return handleResponse<WorkflowCheckStepResponse>(res);
    },

    /** Признаки готовности шагов (из фактов на сервере) и текущий шаг. */
    async getState(token: string, projectId: string): Promise<WorkflowFacts> {
      const res = await fetch(`${getApiUrl()}/projects/${projectId}/workflow`, {
        headers: authHeaders(token),
      });
      return handleResponse<WorkflowFacts>(res);
    },

    /** Подтвердить коррекцию рабочей версии (после расчёта карты асимметрии). */
    async confirmCorrection(token: string, projectId: string): Promise<WorkflowFacts> {
      const res = await fetch(
        `${getApiUrl()}/projects/${projectId}/workflow/confirm-correction`,
        { method: "POST", headers: authHeaders(token) },
      );
      return handleResponse<WorkflowFacts>(res);
    },
  },

  geometry: {
    async computeHeadMetrics(
      token: string | undefined,
      payload: {
        scan_id: string;
        h_slice?: number;
        diag_angle_deg?: number;
        z_min?: number;
        z_max?: number;
        step?: number;
      }
    ) {
      const res = await fetch(`${getApiUrl()}/geometry/head-metrics`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<HeadMetricsRead>(res);
    },

    async computeAsymmetry(
      token: string | undefined,
      payload: { scan_id: string; max_distance_mm?: number }
    ) {
      const res = await fetch(`${getApiUrl()}/geometry/asymmetry`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<AsymmetryRead>(res);
    },

    async applySmoothing(
      token: string,
      payload: {
        scan_id: string;
        version_id: string;
        center_point: Point3;
        radius?: number;
        intensity?: number;
        iterations?: number;
      }
    ) {
      const res = await fetch(`${getApiUrl()}/geometry/apply-smoothing`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<SmoothingResult>(res);
    },

    async computeGeodesicCurve(
      token: string,
      payload: { scan_id: string; click_points: Point3[] }
    ) {
      const res = await fetch(`${getApiUrl()}/geometry/geodesic-curve`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<{ curve_points: Point3[] }>(res);
    },

    /** Определить единицы скана (m/cm/mm) по bbox. Фронтенд показывает результат пользователю. */
    async detectUnits(token: string | undefined, scanId: string) {
      const res = await fetch(`${getApiUrl()}/geometry/detect-units`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify({ scan_id: scanId }),
      });
      return handleResponse<DetectUnitsResponse>(res);
    },

    /**
     * Применить конвертацию единиц и сохранить новую версию mesh в мм.
     * Исходный скан не изменяется.
     */
    async convertUnits(
      token: string | undefined,
      payload: {
        scan_id: string;
        confirmed_units: ScanUnits;
        parent_version_id: string;
      }
    ) {
      const res = await fetch(`${getApiUrl()}/geometry/convert-units`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<ConvertUnitsResponse>(res);
    },
  },

  trimLines: {
    async save(token: string, payload: TrimLineCreate) {
      const res = await fetch(`${getApiUrl()}/trim-lines`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(payload),
      });
      return handleResponse<TrimLineRead>(res);
    },

    async list(token: string, versionId: string) {
      const res = await fetch(`${getApiUrl()}/trim-lines/${versionId}`, {
        headers: authHeaders(token),
      });
      return handleResponse<TrimLineRead[]>(res);
    },
  },

  measurements: {
    async save(token: string, versionId: string, params: MeasurementParams) {
      const res = await fetch(`${getApiUrl()}/versions/${versionId}/measurements`, {
        method: "POST",
        headers: authHeaders(token),
        body: JSON.stringify(params),
      });
      return handleResponse<MeasurementRead>(res);
    },

    async listForPatient(
      token: string | undefined,
      patientId: string,
      limit = 50,
      offset = 0
    ) {
      const res = await fetch(
        `${getApiUrl()}/patients/${patientId}/measurements?limit=${limit}&offset=${offset}`,
        { headers: authHeaders(token) }
      );
      return handleResponse<MeasurementListRead>(res);
    },
  },
};

export default api;
