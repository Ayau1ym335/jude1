"use client";

import { useEffect, useRef, type RefObject } from "react";
import type { ModelViewerHandle } from "@/features/viewer/ModelViewer";
import { projectToScreen, type XYZ } from "@/lib/three-utils";
import type { TrimLineType } from "@/lib/api";
import { TRIM_LINE_COLORS, needsRegeneration } from "@/features/trim-lines/line-types";

export interface SavedLineRecord {
  id: string;
  version_id: string;
  line_type: TrimLineType;
  geometry_data: {
    anchor_points: XYZ[];
    curve_points: XYZ[];
    needs_regeneration?: boolean;
  };
}

interface SavedLinesOverlayProps {
  viewerRef: RefObject<ModelViewerHandle | null>;
  savedLines: SavedLineRecord[];
  activeLineType?: TrimLineType | null;
}

export default function SavedLinesOverlay({
  viewerRef,
  savedLines,
  activeLineType,
}: SavedLinesOverlayProps) {
  const overlayRef = useRef<HTMLCanvasElement | null>(null);
  const threeRef = useRef<typeof import("three") | null>(null);

  useEffect(() => {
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
      if (!canvas || !viewer || savedLines.length === 0) {
        if (canvas) {
          const ctx = canvas.getContext("2d");
          ctx?.clearRect(0, 0, canvas.width, canvas.height);
        }
        rafId = requestAnimationFrame(drawFrame);
        return;
      }

      const camera = viewer.getCamera();
      const renderer = viewer.getRenderer();
      if (!camera || !renderer) {
        rafId = requestAnimationFrame(drawFrame);
        return;
      }


      const THREE = await getThree();

      const domRect = renderer.domElement.getBoundingClientRect();
      // Позиционируем fixed-canvas точно поверх renderer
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


      for (const line of savedLines) {
        // Не рисуем линию, если она сейчас редактируется
        if (line.line_type === activeLineType) continue;

        const curvePts = line.geometry_data.curve_points || [];
        if (curvePts.length < 2) continue;

        const color = TRIM_LINE_COLORS[line.line_type] ?? "#ef4444";

        ctx.beginPath();
        // Пунктир — линия перенесена из legacy-типа и требует перестроения.
        ctx.setLineDash(needsRegeneration(line) ? [6, 4] : []);
        ctx.strokeStyle = color;
        ctx.lineWidth = 3;
        ctx.lineJoin = "round";
        ctx.lineCap = "round";

        for (let i = 0; i < curvePts.length; i++) {
          const { x, y } = projectToScreen(curvePts[i], camera, domRect, THREE);
          if (i === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        ctx.stroke();
      }

      rafId = requestAnimationFrame(drawFrame);
    }

    void drawFrame();

    return () => {
      cancelled = true;
      cancelAnimationFrame(rafId);
      if (overlayCanvas) {
        const ctx = overlayCanvas.getContext("2d");
        ctx?.clearRect(0, 0, overlayCanvas.width, overlayCanvas.height);
      }
    };
  }, [savedLines, activeLineType, viewerRef]);

  return (
    <canvas
      ref={overlayRef}
      style={{
        position: "fixed",
        top: 0,
        left: 0,
        pointerEvents: "none",
        zIndex: 9998, // под TrimLineDrawer (9999)
      }}
    />
  );
}
