-- Миграция P3 (DB-12, DB-10; решения Q1, Q2, Q3, Q8).
-- 1. Протокол клиники хранится в clinics.settings (jsonb) — параметры расчёта,
--    пороги классификации (по умолчанию нет), лимиты коррекции.
-- 2. Роли MVP: technician и clinic_admin. Роль admin переименована в clinic_admin
--    (администратор платформы не является ролью клиники).

alter table clinics add column if not exists settings jsonb not null default '{}'::jsonb;

alter table user_profiles drop constraint if exists user_profiles_role_check;
update user_profiles set role = 'clinic_admin' where role = 'admin';
alter table user_profiles
  add constraint user_profiles_role_check check (role in ('technician', 'clinic_admin'));

-- Протокол меняет только администратор своей клиники.
create policy "clinics_update_clinic_admin"
  on clinics for update
  to authenticated
  using (
    id in (
      select up.clinic_id from user_profiles up
      where up.user_id = (select auth.uid()) and up.role = 'clinic_admin'
    )
  )
  with check (
    id in (
      select up.clinic_id from user_profiles up
      where up.user_id = (select auth.uid()) and up.role = 'clinic_admin'
    )
  );
