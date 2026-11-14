"use client";

/**
 * LineHintOverlay.tsx
 *
 * Визуальная подсказка примерного расположения линий обрезки краниального шлема.
 * Рисуется поверх 3D-вьюера через HTML5 Canvas overlay.
 *
 * Линии шлема (features/trim-lines/line-types.ts):
 *   - forehead (лобный край)
 *   - ear_cutout (вырез под ухо)
 *   - lower_edge (нижний край шлема / затылочно-шейный срез)
 *
 * Overlay перерисовывается каждый requestAnimationFrame, чтобы полоска
 * оставалась корректной при вращении камеры.
 */

import { useEffect, useRef, type RefObject } from "react";
import type { ModelViewerHandle } from "@/features/viewer/ModelViewer";
import type { TrimLineType } from "@/lib/api";
import { TRIM_LINE_LABELS } from "@/features/trim-lines/line-types";

// ─── Типы ────────────────────────────────────────────────────────────────────

interface LineHintOverlayProps {
  viewerRef: RefObject<ModelViewerHandle | null>;
  activeLineType: TrimLineType | null;
}

// ─── Конфигурация ────────────────────────────────────────────────────────────

/**
 * Коэффициенты высоты относительно bounding box модели головы (0 = низ, 1 = верх).
 */
const HINT_Y_RATIOS: Record<TrimLineType, number> = {
  forehead: 0.85,   // лобный край
  ear_cutout: 0.50, // вырез под ухо
  lower_edge: 0.20, // нижний край шлема (затылок/шея)
};

/** Ширина полосы как доля от ширины bounding box */
const BAND_HALF_WIDTH_RATIO = 0.6;

/** Визуальные свойства подсказки */
const HINT_CONFIG: Record<
  TrimLineType,
  { fill: string; stroke: string; label: string }
> = {
  forehead: {
    fill: "rgba(139, 92, 246, 0.12)", // фиолетовый
    stroke: "rgba(139, 92, 246, 0.55)",
    label: TRIM_LINE_LABELS.forehead,
  },
  ear_cutout: {
    fill: "rgba(59, 130, 246, 0.12)", // синий
    stroke: "rgba(59, 130, 246, 0.55)",
    label: TRIM_LINE_LABELS.ear_cutout,
  },
  lower_edge: {
    fill: "rgba(16, 185, 129, 0.12)", // зелёный
    stroke: "rgba(16, 185, 129, 0.55)",
    label: TRIM_LINE_LABELS.lower_edge,
  },
};

/** Количество точек по горизонтали для построения проецируемой полосы */
const BAND_SEGMENTS = 24;
/** Полутолщина полосы в мировых единицах (относительно высоты модели) */
const BAND_HALF_HEIGHT_RATIO = 0.03;

// ─── Компонент ───────────────────────────────────────────────────────────────

export default function LineHintOverlay({
  viewerRef,
  activeLineType,
}: LineHintOverlayProps) {
  const overlayRef = useRef<HTMLCanvasElement | null>(null);
  // Кэш модуля three (загружается один раз)
  const threeRef = useRef<typeof import("three") | null>(null);

  useEffect(() => {
    if (!activeLineType) return;

    // Захватываем тип в замыкании — activeLineType гарантированно не null здесь,
    // т.к. useEffect зависит от него и мы проверили !activeLineType выше.
    const lineType = activeLineType; // LineType (not null)
    const overlayCanvas = overlayRef.current;

    let rafId: number;
    let cancelled = false;

    async function getThree() {
      if (!threeRef.current) {
        threeRef.current = await import("three");
      }
      return threeRef.current;
    }

    async function drawFrame() {
      if (cancelled) return;

      const canvas = overlayRef.current;
      const viewer = viewerRef.current;
      if (!canvas || !viewer) {
        rafId = requestAnimationFrame(drawFrame);
        return;
      }

      const camera = viewer.getCamera();
      const renderer = viewer.getRenderer();
      const box = viewer.getBoundingBox();
      if (!camera || !renderer || !box) {
        rafId = requestAnimationFrame(drawFrame);
        return;
      }

      const THREE = await getThree();

      const domRect = renderer.domElement.getBoundingClientRect();
      // Позиционируем fixed-canvas точно поверх renderer (независимо от места монтирования в DOM)
      canvas.style.top = `${domRect.top + window.scrollY}px`;
      canvas.style.left = `${domRect.left + window.scrollX}px`;
      canvas.style.width = `${domRect.width}px`;
      canvas.style.height = `${domRect.height}px`;
      canvas.width = domRect.width * window.devicePixelRatio;
      canvas.height = domRect.height * window.devicePixelRatio;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.scale(window.devicePixelRatio, window.devicePixelRatio);
      ctx.clearRect(0, 0, domRect.width, domRect.height);


      // ── Вычисляем Y в мировых координатах ─────────────────────────────
      const { min, max } = box;
      const height = max.y - min.y;
      const centerY = min.y + height * HINT_Y_RATIOS[lineType];
      const halfH = height * BAND_HALF_HEIGHT_RATIO;
      const halfW = (max.x - min.x) * BAND_HALF_WIDTH_RATIO;

      // ── Проецируем горизонтальную полосу ──────────────────────────────
      // Строим две горизонтальные линии (верхнюю и нижнюю кромку полосы)
      // из набора 3D-точек, проецируем каждую в 2D.
      function project(x: number, y: number, z: number): { x: number; y: number } {
        const v = new THREE.Vector3(x, y, z);
        v.project(camera!);
        return {
          x: ((v.x + 1) / 2) * domRect.width,
          y: ((-v.y + 1) / 2) * domRect.height,
        };
      }

      // Точки нижней и верхней кромки полосы
      const topPts: { x: number; y: number }[] = [];
      const botPts: { x: number; y: number }[] = [];

      // Используем среднюю Z модели для плоской полосы
      const midZ = (min.z + max.z) / 2;

      for (let i = 0; i <= BAND_SEGMENTS; i++) {
        // Равномерно от -halfW до +halfW в мировом X
        const wx = -halfW + (2 * halfW * i) / BAND_SEGMENTS;
        topPts.push(project(wx, centerY + halfH, midZ));
        botPts.push(project(wx, centerY - halfH, midZ));
      }

      const config = HINT_CONFIG[lineType];

      // Рисуем закрашенную полосу (top → bottom по периметру)
      ctx.beginPath();
      topPts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
      // bottom в обратном порядке, чтобы замкнуть контур
      for (let i = botPts.length - 1; i >= 0; i--) {
        ctx.lineTo(botPts[i].x, botPts[i].y);
      }
      ctx.closePath();
      ctx.fillStyle = config.fill;
      ctx.fill();

      // Центральная линия
      const midPts = topPts.map((t, i) => ({
        x: (t.x + botPts[i].x) / 2,
        y: (t.y + botPts[i].y) / 2,
      }));
      ctx.beginPath();
      midPts.forEach((p, i) => (i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y)));
      ctx.strokeStyle = config.stroke;
      ctx.lineWidth = 2;
      ctx.setLineDash([6, 4]);
      ctx.stroke();
      ctx.setLineDash([]);

      // Метка (по центру экрана на уровне линии)
      const midIdx = Math.floor(midPts.length / 2);
      const labelPt = midPts[midIdx];
      if (labelPt) {
        const text = config.label;
        ctx.font = "bold 11px -apple-system, system-ui, sans-serif";
        const tw = ctx.measureText(text).width;
        const px = Math.min(Math.max(labelPt.x, tw / 2 + 8), domRect.width - tw / 2 - 8);
        const py = Math.max(labelPt.y - 10, 16);

        // Фон метки
        ctx.fillStyle = "rgba(0,0,0,0.45)";
        ctx.beginPath();
        ctx.roundRect(px - tw / 2 - 6, py - 9, tw + 12, 18, 4);
        ctx.fill();

        ctx.fillStyle = "white";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(text, px, py);
      }

      rafId = requestAnimationFrame(drawFrame);
    }

    void drawFrame();

    return () => {
      cancelled = true;
      cancelAnimationFrame(rafId);
      // Очищаем canvas при смене активной линии или размонтировании
      if (overlayCanvas) {
        const ctx = overlayCanvas.getContext("2d");
        ctx?.clearRect(0, 0, overlayCanvas.width, overlayCanvas.height);
      }
    };
  }, [activeLineType, viewerRef]);

  // Когда нет активной линии — очищаем canvas
  useEffect(() => {
    if (activeLineType) return;
    const canvas = overlayRef.current;
    if (canvas) {
      const ctx = canvas.getContext("2d");
      ctx?.clearRect(0, 0, canvas.width, canvas.height);
    }
  }, [activeLineType]);

  return (
    <canvas
      ref={overlayRef}
      style={{
        position: "fixed",
        top: 0,
        left: 0,
        pointerEvents: "none",
        zIndex: 9997, // под SavedLinesOverlay (9998) и TrimLineDrawer (9999)
      }}
    />
  );
}
