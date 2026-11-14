-- Миграция P2 (SEC-12, решение Q10): журнал аудита — кто, что и когда читал,
-- выгружал или создавал из данных пациента.
--
-- Append-only: события пишет только backend (service role обходит RLS);
-- у пользователей нет политик INSERT/UPDATE/DELETE. Читать журнал своей клиники
-- может только администратор клиники.

create table if not exists audit_events (
  id          uuid primary key default gen_random_uuid(),
  occurred_at timestamptz not null default now(),
  user_id     uuid not null references auth.users(id),
  clinic_id   uuid references clinics(id),
  action      text not null check (action in ('read', 'download', 'create')),
  entity      text not null,
  entity_id   uuid,
  meta        jsonb not null default '{}'::jsonb
);

create index if not exists idx_audit_events_clinic_time
  on audit_events(clinic_id, occurred_at desc);
create index if not exists idx_audit_events_entity
  on audit_events(entity, entity_id);

alter table audit_events enable row level security;

-- Роль администратора клиники: 'admin' сейчас, 'clinic_admin' после DB-10 (P3).
create policy "audit_events_select_clinic_admin"
  on audit_events for select
  to authenticated
  using (
    clinic_id in (
      select up.clinic_id from user_profiles up
      where up.user_id = (select auth.uid())
        and up.role in ('admin', 'clinic_admin')
    )
  );

comment on table audit_events is
  'Журнал аудита доступа к данным пациентов (Q10). Только добавление; пишет backend.';
