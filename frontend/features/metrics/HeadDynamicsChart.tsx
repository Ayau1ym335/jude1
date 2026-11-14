"use client";

import React, { useEffect, useMemo, useState } from "react";

import { api, type CvaiThresholds, type MeasurementRead } from "@/lib/api";

/**
 * HeadDynamicsChart — динамика CVAI по визитам и таблица изменений формы головы.
 *
 * - Классификация степеней и полосы на графике — только по порогам протокола
 *   клиники (решение Q2). Без порогов показываются только значения.
 * - Записи разных методик (CLIN-03: v0.1 — знаменатель min(A,B);
 *   head_metrics/1.0.0 — по протоколу) помечаются и не сравниваются между собой.
 * - Пометка: «значения ориентировочные, не клинический вывод».
 */

export type HeadMeasurementItem = Pick<MeasurementRead, "id" | "measured_at"> &
  Partial<Omit<MeasurementRead, "id" | "measured_at">>;

export interface HeadDynamicsChartProps {
  measurements?: HeadMeasurementItem[];
  patientId?: string;
  accessToken?: string;
  /**
   * Пороги CVAI протокола клиники. undefined — загрузить протокол (нужен
   * accessToken); null — классификацию не показывать.
   */
  thresholds?: CvaiThresholds | null;
  className?: string;
  onSelectVisit?: ((item: HeadMeasurementItem) => void) | null;
}

// ─── Классификация по протоколу клиники ──────────────────────────────────────

export interface SeverityInfo {
  key: "normal" | "mild" | "moderate" | "severe";
  shortLabel: string;
  color: string;
  bgClass: string;
  textClass: string;
  borderClass: string;
}

const SEVERITY: Record<SeverityInfo["key"], Omit<SeverityInfo, "key">> = {
  normal: {
    shortLabel: "Норма",
    color: "#10b981",
    bgClass: "bg-emerald-50",
    textClass: "text-emerald-700",
    borderClass: "border-emerald-200",
  },
  mild: {
    shortLabel: "Лёгкая",
    color: "#f59e0b",
    bgClass: "bg-amber-50",
    textClass: "text-amber-800",
    borderClass: "border-amber-200",
  },
  moderate: {
    shortLabel: "Умеренная",
    color: "#f97316",
    bgClass: "bg-orange-50",
    textClass: "text-orange-800",
    borderClass: "border-orange-200",
  },
  severe: {
    shortLabel: "Тяжёлая",
    color: "#ef4444",
    bgClass: "bg-rose-50",
    textClass: "text-rose-800",
    borderClass: "border-rose-200",
  },
};

const NEUTRAL_POINT_COLOR = "#0284c7";

/** Степень по порогам протокола; null — порогов нет или значения нет. */
export function classifyCvai(
  cvai: number | null | undefined,
  thresholds: CvaiThresholds | null | undefined,
): SeverityInfo | null {
  if (!thresholds || cvai == null || Number.isNaN(Number(cvai))) return null;
  const v = Number(cvai);
  const key: SeverityInfo["key"] =
    v < thresholds.mild
      ? "normal"
      : v < thresholds.moderate
        ? "mild"
        : v < thresholds.severe
          ? "moderate"
          : "severe";
  return { key, ...SEVERITY[key] };
}

// ─── Методика измерения ───────────────────────────────────────────────────────

export interface MeasurementMethod {
  version: string;
  denominator: string;
}

/** Версия алгоритма и знаменатель CVAI записи (v0.1 всегда считался по min). */
export function measurementMethod(item: HeadMeasurementItem): MeasurementMethod {
  const version = item.algorithm_version ?? "v0.1";
  const fromParams = item.params?.["cvai_denominator"];
  const denominator =
    typeof fromParams === "string" ? fromParams : version === "v0.1" ? "min" : "max";
  return { version, denominator };
}

const methodKey = (item: HeadMeasurementItem) => {
  const m = measurementMethod(item);
  return `${m.version}|${m.denominator}`;
};

// ─── Форматирование ───────────────────────────────────────────────────────────

export function formatDate(isoStr: string | null | undefined): string {
  if (!isoStr) return "—";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return isoStr;
  return d.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric" });
}

export function formatDateShort(isoStr: string | null | undefined): string {
  if (!isoStr) return "";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return "";
  const day = String(d.getDate()).padStart(2, "0");
  const month = String(d.getMonth() + 1).padStart(2, "0");
  return `${day}.${month}.${String(d.getFullYear()).slice(-2)}`;
}

const pct = (n: number) => (Number.isInteger(n) ? `${n}` : n.toFixed(1));

// ─── SVG-график ───────────────────────────────────────────────────────────────

interface CvaiDynamicsSvgProps {
  items: HeadMeasurementItem[];
  thresholds: CvaiThresholds | null;
  latestMethod: string | null;
  activeId: string | null;
  onSelectPoint: (item: HeadMeasurementItem) => void;
  width?: number;
  height?: number;
}

export function CvaiDynamicsSvg({
  items,
  thresholds,
  latestMethod,
  activeId,
  onSelectPoint,
  width = 620,
  height = 240,
}: CvaiDynamicsSvgProps) {
  if (items.length === 0) return null;

  const padLeft = 46;
  const padRight = thresholds ? 110 : 24;
  const padTop = 26;
  const padBottom = 34;
  const chartW = width - padLeft - padRight;
  const chartH = height - padTop - padBottom;

  const values = items
    .map((it) => (it.cvai_percent != null ? Number(it.cvai_percent) : null))
    .filter((v): v is number => v != null && !Number.isNaN(v));
  const rawMax = values.length > 0 ? Math.max(...values) : 0;
  const maxVal = Math.max(12, rawMax + 1.5, thresholds ? thresholds.severe + 2 : 0);

  const toY = (val: number) => padTop + chartH - (val / maxVal) * chartH;
  const toX = (idx: number) =>
    items.length <= 1 ? padLeft + chartW / 2 : padLeft + (idx / (items.length - 1)) * chartW;

  const yBottom = toY(0);

  const points = items
    .map((item, idx) => ({
      item,
      idx,
      x: toX(idx),
      val: item.cvai_percent != null ? Number(item.cvai_percent) : null,
      dateLabel: formatDateShort(item.measured_at),
    }))
    .filter((p): p is typeof p & { val: number } => p.val != null)
    .map((p) => ({ ...p, y: toY(p.val) }));

  // Линия тренда — только по точкам методики последнего замера.
  const trend = points.filter((p) => methodKey(p.item) === latestMethod);
  const pathData = trend
    .map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)},${p.y.toFixed(1)}`)
    .join(" ");

  const bands = thresholds
    ? [
        { from: 0, to: thresholds.mild, key: "normal" as const },
        { from: thresholds.mild, to: thresholds.moderate, key: "mild" as const },
        { from: thresholds.moderate, to: thresholds.severe, key: "moderate" as const },
        { from: thresholds.severe, to: maxVal, key: "severe" as const },
      ]
    : [];

  return (
    <svg
      viewBox={`0 0 ${width} ${height}`}
      className="w-full h-auto select-none"
      style={{ maxHeight: `${height}px` }}
    >
      {bands.map((b) => (
        <rect
          key={b.key}
          x={padLeft}
          y={toY(b.to)}
          width={chartW}
          height={Math.max(0, toY(b.from) - toY(b.to))}
          fill={SEVERITY[b.key].color}
          fillOpacity="0.06"
        />
      ))}

      {thresholds &&
        (
          [
            [thresholds.mild, "mild"],
            [thresholds.moderate, "moderate"],
            [thresholds.severe, "severe"],
          ] as const
        ).map(([value, key]) => (
          <g key={key}>
            <line
              x1={padLeft}
              y1={toY(value)}
              x2={padLeft + chartW}
              y2={toY(value)}
              stroke={SEVERITY[key].color}
              strokeWidth="1.2"
              strokeDasharray="4 3"
            />
            <text
              x={padLeft + chartW + 6}
              y={toY(value) + 3.5}
              fill={SEVERITY[key].color}
              fontSize="10"
              fontWeight="600"
            >
              {`${pct(value)}% ${SEVERITY[key].shortLabel}`}
            </text>
          </g>
        ))}

      {[0, 2, 4, 6, 8, 10, 12, 14, 16].map((tick) =>
        tick > maxVal ? null : (
          <g key={tick}>
            <line
              x1={padLeft}
              y1={toY(tick)}
              x2={padLeft + chartW}
              y2={toY(tick)}
              stroke="#e2e8f0"
              strokeWidth="0.7"
            />
            <text
              x={padLeft - 6}
              y={toY(tick) + 3.5}
              textAnchor="end"
              fontSize="9"
              fill="#94a3b8"
              fontFamily="monospace"
            >
              {tick}%
            </text>
          </g>
        ),
      )}

      <line x1={padLeft} y1={padTop} x2={padLeft} y2={yBottom} stroke="#cbd5e1" strokeWidth="1.2" />
      <line
        x1={padLeft}
        y1={yBottom}
        x2={padLeft + chartW}
        y2={yBottom}
        stroke="#cbd5e1"
        strokeWidth="1.2"
      />
      <text
        x={padLeft - 26}
        y={padTop + chartH / 2}
        textAnchor="middle"
        fontSize="10"
        fontWeight="600"
        fill="#64748b"
        transform={`rotate(-90, ${padLeft - 26}, ${padTop + chartH / 2})`}
      >
        CVAI (%)
      </text>

      {trend.length > 1 && (
        <path
          d={pathData}
          fill="none"
          stroke={NEUTRAL_POINT_COLOR}
          strokeWidth="2.5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      )}

      {points.map((p) => {
        const isSelected = activeId != null && p.item.id === activeId;
        const severity = classifyCvai(p.val, thresholds);
        const color = severity?.color ?? NEUTRAL_POINT_COLOR;
        // Точки другой методики — полые: сравнивать их с остальными нельзя.
        const otherMethod = methodKey(p.item) !== latestMethod;
        return (
          <g
            key={p.item.id || p.idx}
            className="cursor-pointer"
            onClick={() => onSelectPoint(p.item)}
          >
            <line
              x1={p.x}
              y1={p.y}
              x2={p.x}
              y2={yBottom}
              stroke="#cbd5e1"
              strokeWidth="1"
              strokeDasharray="2 2"
            />
            <text
              x={p.x}
              y={yBottom + 16}
              textAnchor="middle"
              fontSize="9.5"
              fill={isSelected ? "#0f172a" : "#64748b"}
              fontWeight={isSelected ? "700" : "500"}
              fontFamily="monospace"
            >
              {p.dateLabel}
            </text>
            <circle
              cx={p.x}
              cy={p.y}
              r={isSelected ? 6 : 4.5}
              fill={otherMethod ? "#ffffff" : color}
              stroke={otherMethod ? color : "#ffffff"}
              strokeWidth="2"
            />
            <g transform={`translate(${p.x}, ${p.y - 9})`}>
              <rect x="-16" y="-13" width="32" height="14" rx="3" fill="#0f172a" fillOpacity="0.85" />
              <text
                x="0"
                y="-3"
                textAnchor="middle"
                fontSize="9"
                fontWeight="700"
                fill="#ffffff"
                fontFamily="monospace"
              >
                {p.val.toFixed(1)}%
              </text>
            </g>
          </g>
        );
      })}
    </svg>
  );
}

// ─── Загрузка данных (без состояния React) ────────────────────────────────────

interface HistoryData {
  thresholds?: CvaiThresholds | null;
  items?: HeadMeasurementItem[];
}

async function fetchHistory(
  token: string,
  patientId: string | undefined,
  needProtocol: boolean,
  needHistory: boolean,
): Promise<HistoryData> {
  const result: HistoryData = {};
  if (needProtocol) result.thresholds = (await api.clinics.getProtocol(token)).cvai_thresholds;
  if (needHistory && patientId) {
    result.items = (await api.measurements.listForPatient(token, patientId)).items;
  }
  return result;
}

// ─── Компонент ────────────────────────────────────────────────────────────────

export default function HeadDynamicsChart({
  measurements,
  patientId,
  accessToken = "",
  thresholds: thresholdsProp,
  className = "",
  onSelectVisit = null,
}: HeadDynamicsChartProps) {
  const [loaded, setLoaded] = useState<HeadMeasurementItem[]>([]);
  const [loadedThresholds, setLoadedThresholds] = useState<CvaiThresholds | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  const needProtocol = thresholdsProp === undefined;
  const needHistory = measurements === undefined && Boolean(patientId);

  const apply = (result: HistoryData) => {
    if (result.thresholds !== undefined) setLoadedThresholds(result.thresholds);
    if (result.items !== undefined) setLoaded(result.items);
    setError(null);
  };

  useEffect(() => {
    if (!accessToken) return;
    let ignore = false;
    async function run() {
      try {
        const result = await fetchHistory(accessToken, patientId, needProtocol, needHistory);
        if (!ignore) apply(result);
      } catch (err) {
        if (!ignore) setError(err instanceof Error ? err.message : "Не удалось загрузить историю");
      }
    }
    void run();
    return () => {
      ignore = true;
    };
  }, [accessToken, patientId, needProtocol, needHistory]);

  const load = async () => {
    setLoading(true);
    try {
      apply(await fetchHistory(accessToken, patientId, needProtocol, needHistory));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Не удалось загрузить историю");
    } finally {
      setLoading(false);
    }
  };

  const thresholds = thresholdsProp === undefined ? loadedThresholds : thresholdsProp;
  const rawList = measurements ?? loaded;

  const chronoList = useMemo(
    () =>
      [...rawList].sort(
        (a, b) =>
          (new Date(a.measured_at).getTime() || 0) - (new Date(b.measured_at).getTime() || 0),
      ),
    [rawList],
  );

  const latestMethod = chronoList.length > 0 ? methodKey(chronoList[chronoList.length - 1]) : null;
  const mixedMethods = new Set(chronoList.map(methodKey)).size > 1;

  const tableRows = useMemo(
    () =>
      chronoList
        .map((item, idx) => {
          const prev = idx > 0 ? chronoList[idx - 1] : null;
          const sameMethod = prev != null && methodKey(prev) === methodKey(item);
          const cvaiDelta =
            sameMethod && item.cvai_percent != null && prev?.cvai_percent != null
              ? Number(item.cvai_percent) - Number(prev.cvai_percent)
              : null;
          return { ...item, cvaiDelta, methodChanged: prev != null && !sameMethod };
        })
        .reverse(),
    [chronoList],
  );

  // Сводка — по последним визитам одной методики с последним замером.
  const summary = useMemo(() => {
    const sameMethod = chronoList.filter((m) => methodKey(m) === latestMethod);
    if (sameMethod.length < 2) return null;
    const first = sameMethod[0];
    const last = sameMethod[sameMethod.length - 1];
    if (first.cvai_percent == null || last.cvai_percent == null) return null;
    const diff = Number(last.cvai_percent) - Number(first.cvai_percent);
    return {
      firstCvai: Number(first.cvai_percent),
      lastCvai: Number(last.cvai_percent),
      diff,
      count: sameMethod.length,
      isImproving: diff < -0.05,
      isWorsening: diff > 0.05,
      severity: classifyCvai(last.cvai_percent, thresholds),
    };
  }, [chronoList, latestMethod, thresholds]);

  const handleSelect = (item: HeadMeasurementItem) => {
    setSelectedId(item.id);
    onSelectVisit?.(item);
  };

  return (
    <div
      className={`flex flex-col gap-4 rounded-xl border border-jude-border bg-jude-surface p-4 shadow-jude ${className}`}
    >
      <div className="flex items-center justify-between">
        <div>
          <h3 className="font-heading text-base font-semibold text-jude-ink">
            Динамика асимметрии головы (CVAI)
          </h3>
          <p className="text-xs text-jude-muted">Хронология визитов и изменение индекса асимметрии</p>
        </div>
        {patientId && accessToken && (
          <button
            type="button"
            onClick={() => void load()}
            disabled={loading}
            className="rounded-lg border border-jude-border px-2.5 py-1 text-xs font-medium text-jude-ink hover:bg-jude-surface-muted transition-colors disabled:opacity-50"
          >
            {loading ? "Загрузка..." : "Обновить"}
          </button>
        )}
      </div>

      {error && (
        <div className="rounded-lg border border-rose-500/20 bg-rose-500/10 p-3 text-xs text-rose-700">
          {error}
        </div>
      )}

      {!loading && chronoList.length === 0 && !error && (
        <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-jude-border py-8 text-center">
          <p className="text-sm font-medium text-jude-ink">Замеров пока нет</p>
          <p className="mt-1 text-xs text-jude-muted max-w-sm">
            Расставьте ориентиры и нажмите «Сохранить замер» в панели метрик скана,
            чтобы отслеживать динамику формы головы по визитам.
          </p>
        </div>
      )}

      {mixedMethods && (
        <div className="rounded-lg border border-amber-400/30 bg-amber-400/10 p-2.5 text-[11px] text-amber-800">
          Записи сделаны разными методиками расчёта CVAI (версия алгоритма или знаменатель).
          Значения разных методик не сравниваются; полые точки — методика, отличная от
          последнего замера.
        </div>
      )}

      {summary && (
        <div
          className={`flex flex-wrap items-center justify-between gap-3 rounded-lg border p-3 ${
            summary.isImproving
              ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-900"
              : summary.isWorsening
                ? "border-rose-500/30 bg-rose-500/10 text-rose-900"
                : "border-sky-500/30 bg-sky-500/10 text-sky-900"
          }`}
        >
          <div>
            <p className="text-xs font-semibold">
              {summary.isImproving
                ? "Положительная динамика (улучшение)"
                : summary.isWorsening
                  ? "Отрицательная динамика (увеличение асимметрии)"
                  : "Стабильное состояние"}
            </p>
            <p className="text-[11px] opacity-80">
              CVAI: {summary.firstCvai.toFixed(1)}% → {summary.lastCvai.toFixed(1)}% (
              {summary.diff > 0 ? "+" : ""}
              {summary.diff.toFixed(2)}%) за {summary.count} визита(-ов)
            </p>
          </div>
          {summary.severity && (
            <span
              className={`rounded-full px-2.5 py-0.5 text-xs font-semibold border ${summary.severity.bgClass} ${summary.severity.textClass} ${summary.severity.borderClass}`}
            >
              {summary.severity.shortLabel} — протокол клиники
            </span>
          )}
        </div>
      )}

      {chronoList.length > 0 && (
        <div className="flex flex-col gap-2 rounded-lg border border-jude-border bg-white p-3">
          <span className="px-1 text-xs font-semibold text-jude-ink">
            {thresholds ? "График CVAI с порогами (протокол клиники)" : "График CVAI"}
          </span>
          {!thresholds && (
            <p className="px-1 text-[11px] text-jude-muted">
              Пороги классификации не заданы в протоколе клиники — показаны только значения.
            </p>
          )}
          <CvaiDynamicsSvg
            items={chronoList}
            thresholds={thresholds}
            latestMethod={latestMethod}
            activeId={selectedId}
            onSelectPoint={handleSelect}
          />
        </div>
      )}

      {tableRows.length > 0 && (
        <div className="flex flex-col gap-1.5">
          <div className="flex items-center justify-between">
            <span className="text-xs font-semibold text-jude-ink">
              История измерений по визитам ({tableRows.length})
            </span>
            <span className="text-[11px] text-jude-subtle">Новые визиты сверху</span>
          </div>
          <div className="overflow-x-auto rounded-lg border border-jude-border">
            <table className="w-full text-left text-xs border-collapse">
              <thead>
                <tr className="border-b border-jude-border bg-jude-surface-muted/70 text-jude-muted">
                  <th className="px-3 py-2 font-semibold">Дата визита</th>
                  <th className="px-3 py-2 font-semibold text-right">CI (%)</th>
                  <th className="px-3 py-2 font-semibold text-right">CVAI (%)</th>
                  {thresholds && <th className="px-3 py-2 font-semibold text-center">Степень</th>}
                  <th className="px-3 py-2 font-semibold text-right">Разница с прошлым визитом</th>
                  <th className="px-3 py-2 font-semibold">Методика</th>
                  <th className="px-3 py-2 font-semibold text-right">CVA</th>
                  <th className="px-3 py-2 font-semibold text-right">Ш / Д</th>
                  <th className="px-3 py-2 font-semibold text-right">Срез z</th>
                </tr>
              </thead>
              <tbody>
                {tableRows.map((row, idx) => {
                  const severity = classifyCvai(row.cvai_percent, thresholds);
                  const method = measurementMethod(row);
                  const delta = row.cvaiDelta;
                  return (
                    <tr
                      key={row.id || idx}
                      onClick={() => handleSelect(row)}
                      className={`border-b border-jude-border/60 cursor-pointer transition-colors ${
                        selectedId === row.id ? "bg-sky-50 font-medium" : "hover:bg-jude-surface-muted/50"
                      }`}
                    >
                      <td className="px-3 py-2 font-mono whitespace-nowrap text-jude-ink">
                        {formatDate(row.measured_at)}
                        {idx === 0 && (
                          <span className="ml-1.5 rounded bg-sky-100 px-1 py-0.5 text-[9px] font-semibold text-sky-700">
                            последний
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-2 text-right font-mono text-jude-ink">
                        {row.cephalic_index != null ? `${Number(row.cephalic_index).toFixed(1)}%` : "—"}
                      </td>
                      <td className="px-3 py-2 text-right font-mono font-bold text-jude-ink">
                        {row.cvai_percent != null ? `${Number(row.cvai_percent).toFixed(1)}%` : "—"}
                      </td>
                      {thresholds && (
                        <td className="px-3 py-2 text-center whitespace-nowrap">
                          {severity ? (
                            <span
                              className={`inline-block rounded-full px-2 py-0.5 text-[10px] font-semibold border ${severity.bgClass} ${severity.textClass} ${severity.borderClass}`}
                            >
                              {severity.shortLabel}
                            </span>
                          ) : (
                            "—"
                          )}
                        </td>
                      )}
                      <td className="px-3 py-2 text-right font-mono whitespace-nowrap">
                        {row.methodChanged ? (
                          <span className="text-amber-700 text-[11px]">— (методика изменилась)</span>
                        ) : delta == null ? (
                          <span className="text-jude-subtle text-[11px]">— (базовый)</span>
                        ) : delta < -0.05 ? (
                          <span className="font-semibold text-emerald-600 bg-emerald-50 px-1.5 py-0.5 rounded border border-emerald-200">
                            ↓ {Math.abs(delta).toFixed(1)}% (улучшение)
                          </span>
                        ) : delta > 0.05 ? (
                          <span className="font-semibold text-rose-600 bg-rose-50 px-1.5 py-0.5 rounded border border-rose-200">
                            ↑ +{delta.toFixed(1)}% (ухудшение)
                          </span>
                        ) : (
                          <span className="text-jude-muted">±0.0% (без изм.)</span>
                        )}
                      </td>
                      <td className="px-3 py-2 font-mono text-[10px] text-jude-muted whitespace-nowrap">
                        {`${method.version} · ${method.denominator}`}
                      </td>
                      <td className="px-3 py-2 text-right font-mono text-jude-muted">
                        {row.cva_mm != null ? `${Number(row.cva_mm).toFixed(1)} мм` : "—"}
                      </td>
                      <td className="px-3 py-2 text-right font-mono text-jude-muted whitespace-nowrap">
                        {row.width_mm != null && row.length_mm != null
                          ? `${Number(row.width_mm).toFixed(0)} / ${Number(row.length_mm).toFixed(0)}`
                          : "—"}
                      </td>
                      <td className="px-3 py-2 text-right font-mono text-jude-subtle">
                        {row.slice_z != null ? `${Number(row.slice_z).toFixed(0)} мм` : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="flex flex-col gap-1 rounded-lg border border-amber-400/25 bg-amber-400/10 p-2.5 text-[11px] text-amber-800">
        <p className="font-semibold">⚠ Примечание: значения ориентировочные, не клинический вывод</p>
        <p className="text-amber-700/90 text-[10.5px] leading-relaxed">
          Расчёт CI и CVAI основан на геометрическом сечении модели. Сравнение между визитами
          корректно только при воспроизводимой расстановке ориентиров и одной методике расчёта.
          Клиническое решение принимает специалист клиники.
        </p>
      </div>
    </div>
  );
}
