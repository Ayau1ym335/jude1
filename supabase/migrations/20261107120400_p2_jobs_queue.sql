-- Миграция P2 (BE-05): устойчивая очередь фоновых задач (проверка сканов).
-- Задачи ставит API, выполняет отдельный worker (python -m app.worker).
-- Доступ только у service role: RLS включён, политик для пользователей нет.

create table if not exists jobs (
  id           uuid primary key default gen_random_uuid(),
  kind         text not null,
  payload      jsonb not null default '{}'::jsonb,
  status       text not null default 'queued'
               check (status in ('queued', 'running', 'done', 'failed')),
  attempts     integer not null default 0,
  max_attempts integer not null default 3,
  run_after    timestamptz not null default now(),
  locked_at    timestamptz,
  last_error   text,
  created_at   timestamptz not null default now(),
  updated_at   timestamptz not null default now()
);

create index if not exists idx_jobs_queue on jobs(status, run_after);

alter table jobs enable row level security;

-- Захват одной задачи: готовой к выполнению или «зависшей» в running дольше
-- 15 минут (worker упал посреди работы). SKIP LOCKED — несколько worker'ов
-- не возьмут одну задачу. attempts увеличивается при захвате.
create or replace function claim_job()
returns setof jobs
language plpgsql
as $$
begin
  return query
  update jobs j
     set status = 'running',
         attempts = j.attempts + 1,
         locked_at = now(),
         updated_at = now()
   where j.id = (
     select q.id from jobs q
      where (q.status = 'queued' and q.run_after <= now())
         or (q.status = 'running' and q.locked_at < now() - interval '15 minutes')
      order by q.run_after
      limit 1
      for update skip locked
   )
  returning j.*;
end;
$$;

revoke execute on function claim_job() from public, anon, authenticated;
