-- DB-11 (решение Q1): clinic_id на всех таблицах с данными пациентов.
--
-- 1. Колонка, индекс и заполнение существующих строк из родителя.
-- 2. Триггер BEFORE INSERT/UPDATE всегда берёт clinic_id из родительской строки:
--    клиент не может подменить значение, код вставок не меняется.
-- 3. Клиника пациента неизменна, иначе дочерние строки разойдутся с ней.
-- 4. Политики RLS сравнивают одну колонку вместо цепочек JOIN.
--
-- Пациенты с clinic_id = NULL (созданы до P0) и их строки RLS и раньше не
-- показывал никому. Ограничения NOT VALID действуют на новые строки и не
-- блокируют миграцию; после разбора таких строк:
--   select count(*) from patients where clinic_id is null;
--   alter table <t> validate constraint <t>_clinic_id_required;

-- ─── 1. Колонки и заполнение (порядок — от родителей к потомкам) ────────────

alter table scans add column if not exists clinic_id uuid references clinics(id);
alter table projects add column if not exists clinic_id uuid references clinics(id);
alter table project_versions add column if not exists clinic_id uuid references clinics(id);
alter table trim_lines add column if not exists clinic_id uuid references clinics(id);
alter table head_measurements add column if not exists clinic_id uuid references clinics(id);
alter table head_landmarks add column if not exists clinic_id uuid references clinics(id);
alter table head_zones add column if not exists clinic_id uuid references clinics(id);

update scans t set clinic_id = p.clinic_id
  from patients p where p.id = t.patient_id and t.clinic_id is null;
update projects t set clinic_id = p.clinic_id
  from patients p where p.id = t.patient_id and t.clinic_id is null;
update project_versions t set clinic_id = p.clinic_id
  from projects p where p.id = t.project_id and t.clinic_id is null;
update trim_lines t set clinic_id = v.clinic_id
  from project_versions v where v.id = t.version_id and t.clinic_id is null;
update head_measurements t set clinic_id = p.clinic_id
  from patients p where p.id = t.patient_id and t.clinic_id is null;
update head_landmarks t set clinic_id = s.clinic_id
  from scans s where s.id = t.scan_id and t.clinic_id is null;
update head_zones t set clinic_id = p.clinic_id
  from projects p where p.id = t.project_id and t.clinic_id is null;

create index if not exists idx_scans_clinic_id on scans(clinic_id);
create index if not exists idx_projects_clinic_id on projects(clinic_id);
create index if not exists idx_project_versions_clinic_id on project_versions(clinic_id);
create index if not exists idx_trim_lines_clinic_id on trim_lines(clinic_id);
create index if not exists idx_head_measurements_clinic_id on head_measurements(clinic_id);
create index if not exists idx_head_landmarks_clinic_id on head_landmarks(clinic_id);
create index if not exists idx_head_zones_clinic_id on head_zones(clinic_id);

alter table patients add constraint patients_clinic_id_required
  check (clinic_id is not null) not valid;
alter table scans add constraint scans_clinic_id_required
  check (clinic_id is not null) not valid;
alter table projects add constraint projects_clinic_id_required
  check (clinic_id is not null) not valid;
alter table project_versions add constraint project_versions_clinic_id_required
  check (clinic_id is not null) not valid;
alter table trim_lines add constraint trim_lines_clinic_id_required
  check (clinic_id is not null) not valid;
alter table head_measurements add constraint head_measurements_clinic_id_required
  check (clinic_id is not null) not valid;
alter table head_landmarks add constraint head_landmarks_clinic_id_required
  check (clinic_id is not null) not valid;
alter table head_zones add constraint head_zones_clinic_id_required
  check (clinic_id is not null) not valid;

-- ─── 2. Триггер: clinic_id всегда из родительской строки ────────────────────

-- SECURITY DEFINER: родитель чужой клиники скрыт RLS. Триггер должен увидеть его
-- настоящую клинику, чтобы WITH CHECK отклонил запись ошибкой 42501.
-- TG_ARGV[0] — таблица-родитель, TG_ARGV[1] — колонка со ссылкой на неё.
create or replace function public.set_clinic_id_from_parent()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  execute format('select clinic_id from public.%I where id = $1', tg_argv[0])
    into new.clinic_id
    using (to_jsonb(new) ->> tg_argv[1])::uuid;
  return new;
end;
$$;

revoke execute on function public.set_clinic_id_from_parent() from public, anon, authenticated;

create trigger scans_set_clinic_id
  before insert or update of patient_id, clinic_id on scans
  for each row execute function public.set_clinic_id_from_parent('patients', 'patient_id');
create trigger projects_set_clinic_id
  before insert or update of patient_id, clinic_id on projects
  for each row execute function public.set_clinic_id_from_parent('patients', 'patient_id');
create trigger project_versions_set_clinic_id
  before insert or update of project_id, clinic_id on project_versions
  for each row execute function public.set_clinic_id_from_parent('projects', 'project_id');
create trigger trim_lines_set_clinic_id
  before insert or update of version_id, clinic_id on trim_lines
  for each row execute function public.set_clinic_id_from_parent('project_versions', 'version_id');
create trigger head_measurements_set_clinic_id
  before insert or update of patient_id, clinic_id on head_measurements
  for each row execute function public.set_clinic_id_from_parent('patients', 'patient_id');
create trigger head_landmarks_set_clinic_id
  before insert or update of scan_id, clinic_id on head_landmarks
  for each row execute function public.set_clinic_id_from_parent('scans', 'scan_id');
create trigger head_zones_set_clinic_id
  before insert or update of project_id, clinic_id on head_zones
  for each row execute function public.set_clinic_id_from_parent('projects', 'project_id');

-- ─── 3. Клиника пациента неизменна ──────────────────────────────────────────

create or replace function public.forbid_patient_clinic_change()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if old.clinic_id is not null and new.clinic_id is distinct from old.clinic_id then
    raise exception 'Клинику пациента менять нельзя (patient %)', old.id;
  end if;
  return new;
end;
$$;

revoke execute on function public.forbid_patient_clinic_change() from public, anon, authenticated;

create trigger patients_forbid_clinic_change
  before update of clinic_id on patients
  for each row execute function public.forbid_patient_clinic_change();

-- ─── 4. Политики: одна колонка вместо цепочек JOIN ──────────────────────────

drop policy if exists "scans_select_own_clinic" on scans;
create policy "scans_select_own_clinic" on scans for select to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
drop policy if exists "scans_insert_own_clinic" on scans;
create policy "scans_insert_own_clinic" on scans for insert to authenticated
  with check (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));

drop policy if exists "projects_select_own_clinic" on projects;
create policy "projects_select_own_clinic" on projects for select to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
drop policy if exists "projects_insert_own_clinic" on projects;
create policy "projects_insert_own_clinic" on projects for insert to authenticated
  with check (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
drop policy if exists "projects_update_own_clinic" on projects;
create policy "projects_update_own_clinic" on projects for update to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())))
  with check (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));

drop policy if exists "project_versions_select_own_clinic" on project_versions;
create policy "project_versions_select_own_clinic" on project_versions for select to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
drop policy if exists "project_versions_insert_own_clinic" on project_versions;
create policy "project_versions_insert_own_clinic" on project_versions for insert to authenticated
  with check (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));

drop policy if exists "trim_lines_select_own_clinic" on trim_lines;
create policy "trim_lines_select_own_clinic" on trim_lines for select to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
drop policy if exists "trim_lines_insert_own_clinic" on trim_lines;
create policy "trim_lines_insert_own_clinic" on trim_lines for insert to authenticated
  with check (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));

drop policy if exists "head_measurements_select_own_clinic" on head_measurements;
create policy "head_measurements_select_own_clinic" on head_measurements for select to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
drop policy if exists "head_measurements_insert_own_clinic" on head_measurements;
create policy "head_measurements_insert_own_clinic" on head_measurements for insert to authenticated
  with check (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));

drop policy if exists "head_landmarks_select_own_clinic" on head_landmarks;
create policy "head_landmarks_select_own_clinic" on head_landmarks for select to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
drop policy if exists "head_landmarks_upsert_own_clinic" on head_landmarks;
create policy "head_landmarks_upsert_own_clinic" on head_landmarks for all to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())))
  with check (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));

drop policy if exists "head_zones_select_own_clinic" on head_zones;
create policy "head_zones_select_own_clinic" on head_zones for select to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
drop policy if exists "head_zones_insert_own_clinic" on head_zones;
create policy "head_zones_insert_own_clinic" on head_zones for insert to authenticated
  with check (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
drop policy if exists "head_zones_update_own_clinic" on head_zones;
create policy "head_zones_update_own_clinic" on head_zones for update to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())))
  with check (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
drop policy if exists "head_zones_delete_own_clinic" on head_zones;
create policy "head_zones_delete_own_clinic" on head_zones for delete to authenticated
  using (clinic_id in (select up.clinic_id from public.user_profiles up where up.user_id = (select auth.uid())));
