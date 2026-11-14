-- Миграция P2 (DB-13, решение Q7): ориентиры и зоны принадлежат версии проекта.
-- Линии обрезки уже привязаны к версии (trim_lines.version_id).
-- Новая версия наследует снимок родителя (backend, services/versioning.py).

-- ─── head_landmarks: снимок ориентиров версии ────────────────────────────────
alter table head_landmarks
  add column if not exists version_id uuid references project_versions(id) on delete cascade;

-- Было: одна запись на скан. Стало: одна запись на версию; scan_id сохраняется
-- (на нём построены RLS-политики head_landmarks).
alter table head_landmarks drop constraint if exists head_landmarks_scan_id_key;

do $$
begin
  if not exists (
    select 1 from pg_constraint
    where conname = 'head_landmarks_version_id_key'
      and conrelid = 'head_landmarks'::regclass
  ) then
    -- Полное UNIQUE (а не частичный индекс): нужно для upsert on_conflict=version_id.
    -- NULL не конфликтуют, унаследованные строки уровня скана остаются.
    alter table head_landmarks
      add constraint head_landmarks_version_id_key unique (version_id);
  end if;
end $$;

create index if not exists idx_head_landmarks_scan_id on head_landmarks(scan_id);

-- Бэкфилл: унаследованные ориентиры скана копируются во все версии всех проектов
-- этого скана. Исходная строка (version_id IS NULL) остаётся для чтения.
insert into head_landmarks (scan_id, version_id, nasion, tragus_left, tragus_right, source)
select hl.scan_id, pv.id, hl.nasion, hl.tragus_left, hl.tragus_right, hl.source
from head_landmarks hl
join projects pr on pr.scan_id = hl.scan_id
join project_versions pv on pv.project_id = pr.id
where hl.version_id is null
  and not exists (select 1 from head_landmarks x where x.version_id = pv.id);

-- ─── head_zones: зоны версии ─────────────────────────────────────────────────
alter table head_zones
  add column if not exists version_id uuid references project_versions(id) on delete cascade;

-- Бэкфилл: существующие зоны проекта относятся к его последней версии.
update head_zones hz
set version_id = (
  select pv.id from project_versions pv
  where pv.project_id = hz.project_id
  order by pv.created_at desc
  limit 1
)
where hz.version_id is null;

create index if not exists idx_head_zones_version_id on head_zones(version_id);
