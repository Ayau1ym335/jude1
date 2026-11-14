"use client";

/**
 * TrimLinesPanel.tsx
 *
 * Панель управления тремя линиями обрезки шлема (line-types.ts):
 *   - forehead (лобный край)
 *   - ear_cutout (вырез под ухо)
 *   - lower_edge (нижний край шлема)
 *
 * Линия, перенесённая миграцией из legacy-типа AFO (needs_regeneration),
 * показывается как «нарисуйте заново» и не считается готовой.
 *
 * Отображается поверх 3D-вьюера как overlay.
 * Загружает сохранённые линии при монтировании,
 * позволяет рисовать/перерисовывать каждую линию независимо.
 */

import {
  useState,
  useEffect,
  useRef,
  useCallback,
  type RefObject,
} from "react";

import TrimLineDrawer, {
  type TrimLineDrawerHandle,
  type SavedLine,
} from "@/features/trim-lines/TrimLineDrawer";
import { api, type TrimLineRead, type TrimLineType } from "@/lib/api";
import TrimLineControls from "@/features/trim-lines/TrimLineControls";
import LineHintOverlay from "@/features/viewer/LineHintOverlay";
import SavedLinesOverlay from "@/features/viewer/SavedLinesOverlay";
import {
  TRIM_LINE_BADGE_CLASSES,
  TRIM_LINE_LABELS,
  TRIM_LINE_TYPES,
  isTrimLineType,
  needsRegeneration,
} from "./line-types";
import type { ModelViewerHandle } from "@/features/viewer/ModelViewer";

// ─── Типы ────────────────────────────────────────────────────────────────────

type LineType = TrimLineType;
type SavedLineRecord = TrimLineRead;

interface TrimLinesPanelProps {
  viewerRef: RefObject<ModelViewerHandle | null>;
  scanId: string;
  versionId: string;
  /** JWT пользователя — все маршруты API требуют авторизации */
  accessToken: string;
  embedded?: boolean;
}

// ─── Компонент ───────────────────────────────────────────────────────────────

export default function TrimLinesPanel({
  viewerRef,
  scanId,
  versionId,
  accessToken,
  embedded = false,
}: TrimLinesPanelProps) {

  // Сохранённые линии по типу
  const [savedLines, setSavedLines] = useState<
    Partial<Record<LineType, SavedLineRecord>>
  >({});
  // Какая линия сейчас рисуется
  const [activeLineType, setActiveLineType] = useState<LineType | null>(null);
  // Состояние TrimLineDrawer (синхронизируется через onStateChange)
  const [drawerState, setDrawerState] = useState({
    isDrawing: true,
    pointsCount: 0,
    loading: false,
  });

  const drawerRef = useRef<TrimLineDrawerHandle>(null);

  // ─── Загрузка сохранённых линий ──────────────────────────────────────────

  useEffect(() => {
    if (!versionId) return;

    async function loadLines() {
      try {
        const lines = await api.trimLines.list(accessToken, versionId);
        const byType: Partial<Record<LineType, SavedLineRecord>> = {};
        for (const line of lines) {
          byType[line.line_type] = line;
        }
        setSavedLines(byType);
      } catch (e) {
        console.error("[TrimLinesPanel] Ошибка загрузки линий:", e);
      }
    }

    void loadLines();
  }, [versionId, accessToken]);

  // ─── Сохранение линии ────────────────────────────────────────────────────

  const handleSaveLine = useCallback(
    async (data: SavedLine) => {
      const lineType = data.lineType;
      if (!isTrimLineType(lineType)) {
        console.error("[TrimLinesPanel] Неизвестный тип линии:", lineType);
        return;
      }
      try {
        const saved = await api.trimLines.save(accessToken, {
          version_id: versionId,
          line_type: lineType,
          anchor_points: data.anchorPoints,
          curve_points: data.curvePoints,
        });
        setSavedLines((prev) => ({ ...prev, [lineType]: saved }));
        console.log("[TrimLinesPanel] Линия сохранена:", data.lineType, saved.id);
      } catch (e) {
        console.error("[TrimLinesPanel] fetch error:", e);
      } finally {
        setActiveLineType(null);
        drawerRef.current?.reset();
      }
    },
    [versionId, accessToken]
  );

  // ─── Отмена рисования ────────────────────────────────────────────────────

  const handleCancel = useCallback(() => {
    drawerRef.current?.reset();
    setActiveLineType(null);
  }, []);

  // ─── Синхронизация состояния Drawer ──────────────────────────────────────

  const handleDrawerStateChange = useCallback(
    (state: { isDrawing: boolean; pointsCount: number; loading: boolean }) => {
      setDrawerState(state);
    },
    []
  );

  // ─── Render ──────────────────────────────────────────────────────────────

  const isDone = (t: LineType) => {
    const line = savedLines[t];
    return !!line && !needsRegeneration(line);
  };
  const completedCount = TRIM_LINE_TYPES.filter(isDone).length;

  return (
    <>
      {/* Панель списка линий */}
      <div
        className={
          embedded
            ? "w-full rounded-xl border border-jude-border bg-jude-surface p-3 shadow-jude"
            : "absolute right-4 top-4 z-20 w-72 rounded-xl border border-jude-border bg-jude-surface/95 p-3 shadow-jude-lg backdrop-blur-md"
        }
        style={{ pointerEvents: "auto" }}
      >
        {/* Заголовок */}
        <div className="mb-2.5 flex items-center justify-between">
          <h3 className="text-sm font-semibold text-jude-ink">
            Линии обрезки шлема
          </h3>
          <span className="text-xs font-medium text-jude-subtle">
            {completedCount}/{TRIM_LINE_TYPES.length}
          </span>
        </div>

        {/* Прогресс-бар */}
        <div className="mb-3 h-1 w-full overflow-hidden rounded-full bg-jude-bg">
          <div
            className="h-full rounded-full bg-jude-accent transition-all duration-500"
            style={{ width: `${(completedCount / TRIM_LINE_TYPES.length) * 100}%` }}
          />
        </div>

        {/* Список линий */}
        <div className="space-y-1.5">
          {TRIM_LINE_TYPES.map((lineType) => {
            const saved = savedLines[lineType];
            const isSaved = isDone(lineType);
            const isStale = !!saved && needsRegeneration(saved);
            const isActive = activeLineType === lineType;

            return (
              <div
                key={lineType}
                className={`flex items-center justify-between rounded-lg px-2.5 py-2 transition-colors ${
                  isActive
                    ? "bg-jude-accent-soft"
                    : "hover:bg-jude-primary-soft"
                }`}
              >
                {/* Тип + метка */}
                <div className="flex items-center gap-2 min-w-0">
                  {/* Статус-индикатор */}
                  <span
                    className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-xs ${
                      isSaved
                        ? "bg-jude-success-soft text-jude-success"
                        : isStale
                        ? "bg-jude-warning-soft text-jude-warning"
                        : "bg-jude-bg text-jude-subtle"
                    }`}
                  >
                    {isSaved ? "✓" : isStale ? "!" : "○"}
                  </span>

                  <div className="min-w-0">
                    {/* Badge типа */}
                    <span
                      className={`inline-block rounded px-1.5 py-0.5 text-[10px] font-mono font-medium ${TRIM_LINE_BADGE_CLASSES[lineType]}`}
                    >
                      {lineType}
                    </span>
                    {/* Человекочитаемая метка */}
                    <p className="mt-0.5 truncate text-xs text-jude-muted">
                      {TRIM_LINE_LABELS[lineType]}
                    </p>
                    {isStale && (
                      <p className="text-[10px] text-jude-warning">
                        Перенесена из старого формата — нарисуйте заново
                      </p>
                    )}
                  </div>
                </div>

                {/* Кнопка */}
                <button
                  type="button"
                  onClick={() => {
                    if (isActive) {
                      handleCancel();
                    } else {
                      drawerRef.current?.reset();
                      setActiveLineType(lineType);
                    }
                  }}
                  className={`ml-2 shrink-0 rounded-lg px-2.5 py-1 text-xs font-medium transition-colors ${
                    isActive
                      ? "bg-jude-border text-jude-ink hover:bg-jude-border-strong"
                      : isSaved
                      ? "border border-jude-border bg-jude-surface text-jude-muted hover:bg-jude-surface-muted"
                      : "bg-jude-accent text-white hover:bg-jude-accent-hover"
                  }`}
                >
                  {isActive ? "Отменить" : isSaved ? "Перерисовать" : "Нарисовать"}
                </button>
              </div>
            );
          })}
        </div>

        {/* Подсказка — когда ничего не активно */}
        {!activeLineType && completedCount < TRIM_LINE_TYPES.length && (
          <p className="mt-2.5 text-center text-[11px] text-jude-subtle">
            Нажмите «Нарисовать» и кликайте на поверхность меша
          </p>
        )}

        {/* Все готово */}
        {completedCount === TRIM_LINE_TYPES.length && !activeLineType && (
          <p className="mt-2.5 text-center text-xs font-medium text-jude-success">
            ✓ Все линии размечены
          </p>
        )}
      </div>

      {/* LineHintOverlay — голубая/цветная полоска-подсказка на уровне активной линии */}
      <LineHintOverlay viewerRef={viewerRef} activeLineType={activeLineType} />

      {/* SavedLinesOverlay — отрисовка уже сохранённых линий */}
      <SavedLinesOverlay
        viewerRef={viewerRef}
        savedLines={Object.values(savedLines).filter(
          (line): line is SavedLineRecord => !!line
        )}
        activeLineType={activeLineType}
      />

      {/* TrimLineDrawer — canvas overlay, рисует кривую поверх 3D */}
      {activeLineType && (
        <TrimLineDrawer
          ref={drawerRef}
          viewerRef={viewerRef}
          scanId={scanId}
          accessToken={accessToken}
          lineType={activeLineType}
          onSave={handleSaveLine}
          onStateChange={handleDrawerStateChange}
        />
      )}

      {/* TrimLineControls — панель управления рисованием (внизу по центру) */}
      {activeLineType && (
        <TrimLineControls
          isDrawing={drawerState.isDrawing}
          pointsCount={drawerState.pointsCount}
          loading={drawerState.loading}
          lineType={TRIM_LINE_LABELS[activeLineType]}
          onUndo={() => drawerRef.current?.removeLastPoint()}
          onFinish={() => drawerRef.current?.finishDrawing()}
          onCancel={handleCancel}
        />
      )}
    </>
  );
}
