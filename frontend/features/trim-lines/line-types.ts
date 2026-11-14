/**
 * Линии обрезки краниального шлема — единый источник для панели и оверлеев.
 *
 * Legacy-типы AFO (proximal / ankle / distal) удалены (решение Q12);
 * линии, перенесённые миграцией, помечены geometry_data.needs_regeneration.
 */
import type { TrimLineRead, TrimLineType } from "@/lib/api";

/** Порядок разметки в панели. */
export const TRIM_LINE_TYPES = ["forehead", "ear_cutout", "lower_edge"] as const satisfies readonly TrimLineType[];

export const TRIM_LINE_LABELS: Record<TrimLineType, string> = {
  forehead: "Лобный край",
  ear_cutout: "Вырез под ухо",
  lower_edge: "Нижний край шлема",
};

/** Классы бейджа в панели. */
export const TRIM_LINE_BADGE_CLASSES: Record<TrimLineType, string> = {
  forehead: "bg-jude-primary-soft text-jude-primary",
  ear_cutout: "bg-jude-accent-soft text-jude-accent",
  lower_edge: "bg-jude-success-soft text-jude-success",
};

/** Цвет сохранённой линии на 3D-оверлее. */
export const TRIM_LINE_COLORS: Record<TrimLineType, string> = {
  forehead: "#8b5cf6", // violet-500
  ear_cutout: "#3b82f6", // blue-500
  lower_edge: "#10b981", // emerald-500
};

export function isTrimLineType(value: unknown): value is TrimLineType {
  return (TRIM_LINE_TYPES as readonly unknown[]).includes(value);
}

/** Линия перенесена из legacy-типа и должна быть нарисована заново. */
export function needsRegeneration(line: Pick<TrimLineRead, "geometry_data">): boolean {
  return line.geometry_data.needs_regeneration === true;
}
