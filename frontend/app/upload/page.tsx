"use client";

import { ChangeEvent, FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import type { Session } from "@supabase/supabase-js";

import { supabase } from "@/lib/supabase";
import { api, type ScanValidationIssue } from "@/lib/api";
import { waitForValidation } from "@/lib/scan-validation";
import { ModelViewer } from "@/features/viewer/ModelViewer";
import PatientPicker from "@/features/patients/PatientPicker";
import PageHeader from "@/components/ui/PageHeader";
import Card from "@/components/ui/Card";
import Select from "@/components/ui/Select";
import Button from "@/components/ui/Button";
import Alert from "@/components/ui/Alert";
import Progress from "@/components/ui/Progress";
import Spinner from "@/components/ui/Spinner";

const MAX_FILE_SIZE_BYTES = 100 * 1024 * 1024;
const ALLOWED_EXTENSIONS = new Set(["stl", "obj", "ply"]);
const BUCKET = "scan-files";

type Status =
  | "idle"
  | "uploading"
  | "validating"
  | "success"
  | "invalid"
  | "timeout"
  | "error";
type ScanSource = "patient_direct" | "structured_light" | "photogrammetry";
type FileFormat = "stl" | "obj" | "ply";

function getExtension(filename: string): string {
  const parts = filename.toLowerCase().split(".");
  return parts.length > 1 ? parts[parts.length - 1] : "";
}

function uploadToStorageWithProgress(
  path: string,
  file: File,
  accessToken: string,
  onProgress: (percent: number) => void,
): Promise<string> {
  const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

  if (!supabaseUrl || !anonKey) {
    return Promise.reject(new Error("Supabase не настроен"));
  }

  const encodedPath = path
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open(
      "POST",
      `${supabaseUrl}/storage/v1/object/${BUCKET}/${encodedPath}`,
    );
    xhr.setRequestHeader("Authorization", `Bearer ${accessToken}`);
    xhr.setRequestHeader("apikey", anonKey);
    xhr.setRequestHeader("x-upsert", "false");
    xhr.setRequestHeader(
      "Content-Type",
      file.type || "application/octet-stream",
    );

    xhr.upload.onprogress = (event) => {
      if (!event.lengthComputable || event.total === 0) return;
      onProgress(Math.round((event.loaded / event.total) * 100));
    };

    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        try {
          const body = JSON.parse(xhr.responseText) as { Key?: string };
          const key = body.Key ?? `${BUCKET}/${path}`;
          const storedPath = key.startsWith(`${BUCKET}/`)
            ? key.slice(BUCKET.length + 1)
            : path;
          resolve(storedPath);
        } catch {
          resolve(path);
        }
        return;
      }

      let message = `Ошибка загрузки (${xhr.status})`;
      try {
        const body = JSON.parse(xhr.responseText) as {
          message?: string;
          error?: string;
        };
        message = body.message || body.error || message;
      } catch {
        // keep default
      }
      reject(new Error(message));
    };

    xhr.onerror = () => reject(new Error("Ошибка загрузки"));
    xhr.send(file);
  });
}

export default function UploadScanPage() {
  const router = useRouter();
  const [session, setSession] = useState<Session | null>(null);
  const [authLoading, setAuthLoading] = useState(true);

  const [patientId, setPatientId] = useState("");
  const [scanSource, setScanSource] = useState<ScanSource>("patient_direct");
  const [file, setFile] = useState<File | null>(null);
  const [status, setStatus] = useState<Status>("idle");
  const [progress, setProgress] = useState(0);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [uploadedPath, setUploadedPath] = useState<string | null>(null);
  const [createdProjectId, setCreatedProjectId] = useState<string | null>(null);
  const [scanId, setScanId] = useState<string | null>(null);
  const [issues, setIssues] = useState<ScanValidationIssue[]>([]);

  useEffect(() => {
    async function loadSession() {
      const { data } = await supabase.auth.getSession();
      if (!data.session) {
        router.push("/login");
        return;
      }
      setSession(data.session);
      setAuthLoading(false);
    }

    loadSession();
  }, [router]);

  function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const selected = event.target.files?.[0] ?? null;
    setUploadedPath(null);
    setCreatedProjectId(null);
    setScanId(null);
    setIssues([]);

    if (!selected) {
      setFile(null);
      setStatus("idle");
      setErrorMessage(null);
      return;
    }

    const extension = getExtension(selected.name);
    if (!ALLOWED_EXTENSIONS.has(extension)) {
      setFile(null);
      setStatus("error");
      setErrorMessage("Неподдерживаемый формат файла");
      event.target.value = "";
      return;
    }

    if (selected.size > MAX_FILE_SIZE_BYTES) {
      setFile(null);
      setStatus("error");
      setErrorMessage("Файл слишком большой (макс. 100 МБ)");
      event.target.value = "";
      return;
    }

    setFile(selected);
    setStatus("idle");
    setErrorMessage(null);
    setProgress(0);
  }

  async function runUpload() {
    if (!file || !session || !patientId.trim()) return;

    const extension = getExtension(file.name) as FileFormat;

    setStatus("uploading");
    setProgress(0);
    setErrorMessage(null);
    setUploadedPath(null);
    setCreatedProjectId(null);
    setScanId(null);
    setIssues([]);

    try {
      // Хранилище принимает файлы только в папке клиники пользователя.
      // Имя файла заменяется на UUID: исходное имя может содержать данные пациента.
      const me = await api.me(session.access_token);
      if (!me.clinic_id) {
        throw new Error(
          "Пользователь не привязан к клинике. Обратитесь к администратору клиники.",
        );
      }
      const path = `clinics/${me.clinic_id}/patients/${patientId.trim()}/${crypto.randomUUID()}.${extension}`;

      const storedPath = await uploadToStorageWithProgress(
        path,
        file,
        session.access_token,
        setProgress,
      );

      const scan = await api.scans.create(session.access_token, {
        patient_id: patientId.trim(),
        file_url: storedPath,
        file_format: extension,
        scan_source: scanSource,
      });

      setUploadedPath(storedPath);
      setProgress(100);
      setScanId(scan.id);
      await validateAndCreateProject(scan.id);
    } catch (err) {
      setStatus("error");
      setErrorMessage(
        err instanceof Error ? err.message : "Ошибка загрузки",
      );
    }
  }

  /**
   * Ждёт окончания фоновой проверки скана и создаёт проект только для
   * провалидированного скана (BL-05). Повторный вызов — кнопка «Проверить снова».
   */
  async function validateAndCreateProject(id: string) {
    if (!session) return;
    setStatus("validating");
    setErrorMessage(null);
    setIssues([]);

    try {
      const outcome = await waitForValidation(() =>
        api.scans.get(session.access_token, id),
      );
      setIssues(outcome.scan?.validation_errors ?? []);

      if (outcome.status === "timeout") {
        setStatus("timeout");
        return;
      }
      if (outcome.status === "invalid") {
        setStatus("invalid");
        return;
      }

      const project = await api.projects.create(session.access_token, {
        patient_id: patientId.trim(),
        scan_id: id,
      });
      setCreatedProjectId(project.id);
      setStatus("success");
    } catch (err) {
      setStatus("error");
      setErrorMessage(
        err instanceof Error ? err.message : "Ошибка проверки скана",
      );
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void runUpload();
  }

  if (authLoading) {
    return <Spinner className="flex-1 py-24" />;
  }

  const busy = status === "uploading" || status === "validating";
  const canUpload =
    Boolean(file) &&
    Boolean(patientId.trim()) &&
    !busy &&
    status !== "success" &&
    status !== "timeout";

  // Повторная загрузка — только если скан ещё не зарегистрирован.
  const showRetry = status === "error" && Boolean(file) && !scanId;
  const showRecheck = (status === "timeout" || status === "error") && Boolean(scanId);
  const buttonDisabled = busy || (!showRetry && !canUpload);

  return (
    <div className="flex flex-1 flex-col">
      <PageHeader
        title="Загрузка скана"
        description="STL, OBJ или PLY — до 100 МБ"
      />

      <div className="mx-auto w-full max-w-lg">
        <Card>
          <form onSubmit={handleSubmit} className="flex flex-col gap-4">
            {session ? (
              <PatientPicker
                accessToken={session.access_token}
                value={patientId}
                onChange={setPatientId}
              />
            ) : null}

            <Select
              label="Технология съёмки"
              value={scanSource}
              onChange={(event) =>
                setScanSource(event.target.value as ScanSource)
              }
            >
              <option value="patient_direct">Прямой скан головы</option>
              <option value="structured_light">Структурированный свет</option>
              <option value="photogrammetry">Фотограмметрия</option>
            </Select>

            <label className="flex flex-col gap-1.5">
              <span className="text-sm font-medium text-jude-ink">Файл скана</span>
              <input
                type="file"
                accept=".stl,.obj,.ply"
                onChange={handleFileChange}
                className="text-sm text-jude-muted file:mr-3 file:rounded-lg file:border-0 file:bg-jude-primary-soft file:px-4 file:py-2 file:text-sm file:font-medium file:text-jude-primary"
              />
            </label>

            {file ? (
              <div className="flex flex-col gap-2">
                <p className="text-sm text-jude-muted">Выбран: {file.name}</p>
                <div className="overflow-hidden rounded-xl border border-jude-border bg-jude-canvas">
                  <ModelViewer file={file} />
                </div>
              </div>
            ) : null}

            {status === "uploading" ? (
              <Progress value={progress} label="Загрузка..." />
            ) : null}

            {status === "validating" ? (
              <Spinner label="Проверка скана: целостность, разрешение, единицы измерения..." />
            ) : null}

            {status === "invalid" ? (
              <Alert variant="error">
                <p className="font-medium">Скан не прошёл проверку — проект не создан.</p>
                <ul className="mt-2 list-disc pl-4">
                  {issues.map((issue) => (
                    <li key={issue.type}>{issue.message}</li>
                  ))}
                </ul>
              </Alert>
            ) : null}

            {status === "timeout" ? (
              <Alert variant="info">
                Скан загружен, проверка ещё идёт. Проект будет создан после её
                завершения — нажмите «Проверить снова» через минуту.
              </Alert>
            ) : null}

            {status === "success" && issues.length > 0 ? (
              <Alert variant="warning">
                <ul className="list-disc pl-4">
                  {issues.map((issue) => (
                    <li key={issue.type}>{issue.message}</li>
                  ))}
                </ul>
              </Alert>
            ) : null}

            {status === "success" && uploadedPath ? (
              <Alert variant="success">
                <p>Скан загружен и проверен.</p>
                {createdProjectId ? (
                  <Button
                    type="button"
                    variant="secondary"
                    size="sm"
                    className="mt-3"
                    onClick={() =>
                      router.push(`/projects/${createdProjectId}/viewer`)
                    }
                  >
                    Открыть проект
                  </Button>
                ) : null}
              </Alert>
            ) : null}

            {errorMessage ? <Alert variant="error">{errorMessage}</Alert> : null}

            {showRecheck && scanId ? (
              <Button
                type="button"
                variant="accent"
                onClick={() => void validateAndCreateProject(scanId)}
                className="w-full"
              >
                Проверить снова
              </Button>
            ) : showRetry ? (
              <Button
                type="button"
                variant="accent"
                onClick={() => void runUpload()}
                disabled={!patientId.trim()}
                className="w-full"
              >
                Повторить
              </Button>
            ) : (
              <Button
                type="submit"
                variant="accent"
                disabled={buttonDisabled}
                className="w-full"
              >
                Загрузить
              </Button>
            )}
          </form>
        </Card>
      </div>
    </div>
  );
}
