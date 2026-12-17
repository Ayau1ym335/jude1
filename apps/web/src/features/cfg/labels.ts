// Russian labels of configuration sections and fields (NFR-05). A field without a label shows its
// config/1 key, so nothing is ever hidden.
import { hasMessage, t } from "../../i18n";

export function sectionLabel(name: string): string {
  const key = `cfg.section.${name}`;
  return hasMessage(key) ? t(key) : name;
}

export function fieldLabel(name: string): string {
  const key = `cfg.field.${name}`;
  return hasMessage(key) ? t(key) : name;
}

/** A refused or incomplete place, for people: section › field › item number. */
export function placeLabel(pointer: string): string {
  const [, sections, section, ...rest] = pointer.split("/");
  if (sections !== "sections" || section === undefined) return pointer;
  return [
    sectionLabel(section),
    ...rest.map((p) => (/^\d+$/.test(p) ? `${Number(p) + 1}` : fieldLabel(p))),
  ].join(" › ");
}
