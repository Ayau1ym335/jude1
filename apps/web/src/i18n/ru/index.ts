// All user-facing strings come from these files (DEVELOPMENT_STANDARDS §2.2, NFR-05).
import common from "./common.json";

export type MessageKey = keyof typeof common;

export function t(key: MessageKey): string {
  return common[key];
}
