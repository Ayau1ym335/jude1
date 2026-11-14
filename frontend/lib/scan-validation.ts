import type { ScanRead } from "./api";

export interface ValidationOutcome {
  /** valid / invalid — проверка завершена; timeout — ещё идёт */
  status: "valid" | "invalid" | "timeout";
  /** Последнее состояние скана (null, если ни один запрос не прошёл) */
  scan: ScanRead | null;
}

export interface WaitOptions {
  intervalMs?: number;
  timeoutMs?: number;
  /** Для тестов: подмена ожидания и часов */
  sleep?: (ms: number) => Promise<void>;
  now?: () => number;
}

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * Ждёт окончания фоновой проверки скана (BL-05): опрашивает fetchScan,
 * пока статус не станет valid или invalid, либо не истечёт timeoutMs.
 */
export async function waitForValidation(
  fetchScan: () => Promise<ScanRead>,
  {
    intervalMs = 2000,
    timeoutMs = 120000,
    sleep = defaultSleep,
    now = Date.now,
  }: WaitOptions = {},
): Promise<ValidationOutcome> {
  const deadline = now() + timeoutMs;
  let scan: ScanRead | null = null;

  for (;;) {
    scan = await fetchScan();
    if (scan.validation_status === "valid" || scan.validation_status === "invalid") {
      return { status: scan.validation_status, scan };
    }
    if (now() + intervalMs > deadline) {
      return { status: "timeout", scan };
    }
    await sleep(intervalMs);
  }
}
