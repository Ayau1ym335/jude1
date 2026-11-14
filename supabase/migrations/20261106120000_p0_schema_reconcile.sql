-- Миграция P0: согласование схемы с кодом (docs/audit/DATABASE_AND_SECURITY_AUDIT.md).
--   DB-01  scans.preview_mesh_url / preview_face_count — пишутся фоновой валидацией,
--          но не создавались ни одной миграцией → статус скана зависал в 'pending'.
--   DB-02  scans.scan_source: API и UI отправляют structured_light / photogrammetry.
--          'cast_negative' пока оставлен для существующих строк; удаляется в P3 (решение Q12).
--   DB-03  project_versions.author_type: convert-units пишет 'algorithm'.
--   DB-04  head_landmarks.source: API пишет и читает source, миграция его не создавала.
--   SEC-11 удаление разрешающих политик из backend/scripts/migrate_head_landmarks.sql
--          (using (true) объединяется по OR с политиками клиники и отменяет изоляцию).
--   DB-06  индексы для FK и подзапросов RLS.
-- Все шаги идемпотентны: миграцию можно применить к базе, где часть изменений
-- уже сделана вручную через Dashboard.

-- ─── DB-01 ───────────────────────────────────────────────────────────────────
alter table scans
  add column if not exists preview_mesh_url text,
  add column if not exists preview_face_count integer;

-- ─── DB-02 ───────────────────────────────────────────────────────────────────
alter table scans drop constraint if exists scans_scan_source_check;
alter table scans
  add constraint scans_scan_source_check
  check (scan_source in ('patient_direct', 'structured_light', 'photogrammetry', 'cast_negative'));

-- ─── DB-03 ───────────────────────────────────────────────────────────────────
-- 'ai' сохранён: возможны существующие строки.
alter table project_versions drop constraint if exists project_versions_author_type_check;
alter table project_versions
  add constraint project_versions_author_type_check
  check (author_type in ('human', 'algorithm', 'ai'));

-- ─── DB-04 ───────────────────────────────────────────────────────────────────
alter table head_landmarks
  add column if not exists source text not null default 'manual';

alter table head_landmarks
  add column if not exists updated_at timestamptz default now();

do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'head_landmarks_source_check'
      and conrelid = 'head_landmarks'::regclass
  ) then
    alter table head_landmarks
      add constraint head_landmarks_source_check check (source in ('manual', 'auto'));
  end if;
end $$;

-- ─── SEC-11 ──────────────────────────────────────────────────────────────────
drop policy if exists "Authenticated users can read landmarks" on head_landmarks;
drop policy if exists "Authenticated users can upsert landmarks" on head_landmarks;
drop policy if exists "Authenticated users can update landmarks" on head_landmarks;

-- ─── DB-06 ───────────────────────────────────────────────────────────────────
create index if not exists idx_scans_patient_id on scans(patient_id);
create index if not exists idx_projects_patient_id on projects(patient_id);
create index if not exists idx_projects_scan_id on projects(scan_id);
create index if not exists idx_project_versions_project_id on project_versions(project_id);
create index if not exists idx_project_versions_parent_id on project_versions(parent_version_id);
create index if not exists idx_trim_lines_version_id on trim_lines(version_id);
create index if not exists idx_patients_clinic_id on patients(clinic_id);
create index if not exists idx_user_profiles_clinic_id on user_profiles(clinic_id);

-- Проверка после применения (вручную):
--   select count(*) from patients where clinic_id is null;
--   Такие пациенты невидимы для всех пользователей под RLS; назначьте им клинику.
