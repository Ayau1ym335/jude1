-- P4: явные права на таблицы (найдено интеграционными тестами на локальном Supabase).
--
-- В новых проектах Supabase таблицы, созданные миграциями, НЕ получают
-- SELECT/INSERT/UPDATE/DELETE для anon/authenticated/service_role
-- (default privileges: только TRUNCATE/REFERENCES/TRIGGER/MAINTAIN).
-- service_role обходит RLS, но не GRANT, — без этой миграции на новом проекте
-- (staging/production, решение Q11) любой запрос backend получает 42501.
--
-- Принцип: права — только на операции, которые выполняет приложение;
-- RLS дополнительно ограничивает строки клиникой пользователя (Q1).
--   anon          — ничего.
--   authenticated — запросы backend от имени пользователя (get_user_db).
--   service_role  — проверка авторизации, worker, журнал аудита, Storage.

-- anon: доступа к данным нет.
revoke all on
  clinics, user_profiles, patients, scans, projects, project_versions,
  trim_lines, head_measurements, head_landmarks, head_zones, audit_events, jobs
from anon;

-- authenticated
grant select on clinics to authenticated;
grant update (settings) on clinics to authenticated;          -- протокол, только clinic_admin (RLS)
grant select on user_profiles to authenticated;               -- свой профиль; менять — нельзя
grant select, insert, update on patients to authenticated;
grant select, insert on scans to authenticated;
grant select, insert, update on projects to authenticated;
grant select, insert on project_versions to authenticated;
grant select, insert on trim_lines to authenticated;
grant select, insert on head_measurements to authenticated;
grant select, insert, update on head_landmarks to authenticated;  -- upsert ориентиров версии
grant select, insert, update, delete on head_zones to authenticated;
grant select on audit_events to authenticated;                -- только clinic_admin (RLS)
-- jobs: только service_role.

-- Пользователь не меняет свою роль и клинику (эскалация привилегий):
-- профили создаёт и меняет администратор через service_role.
drop policy if exists "user_profiles_update_self" on user_profiles;

-- service_role (backend: авторизация, worker, аудит, компенсации)
grant select, insert, update, delete on
  clinics, user_profiles, patients, scans, projects, project_versions,
  trim_lines, head_measurements, head_landmarks, head_zones, jobs
to service_role;
grant select, insert on audit_events to service_role;         -- журнал только дополняется
grant execute on function claim_job() to service_role;
