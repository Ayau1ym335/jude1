-- Миграция: таблица head_zones — анатомические и терапевтические зоны головы младенца.
-- Зоны задаются параметрически в системе координат головы (углы и высота, либо центр и радиус),
-- а не списками индексов вершин, что обеспечивает инвариантность к смене разрешения mesh.

create table if not exists head_zones (
  id               uuid primary key default gen_random_uuid(),
  project_id       uuid references projects(id) on delete cascade not null,
  name             text not null,
  type             text not null,
  definition       jsonb not null,
  color            text,
  created_at       timestamptz default now()
);

-- Индекс по проекту для быстрой выборки всех зон проекта
create index if not exists idx_head_zones_project_id on head_zones(project_id);

-- ─── Включение Row Level Security (RLS) ──────────────────────────────────────
alter table head_zones enable row level security;

-- Чтение: пользователи видят зоны только для проектов пациентов своей клиники
create policy "head_zones_select_own_clinic"
  on head_zones for select
  using (
    project_id in (
      select pr.id from projects pr
      join patients p on p.id = pr.patient_id
      join user_profiles up on up.clinic_id = p.clinic_id
      where up.user_id = auth.uid()
    )
  );

-- Вставка: пользователи создают зоны только для проектов своей клиники
create policy "head_zones_insert_own_clinic"
  on head_zones for insert
  with check (
    project_id in (
      select pr.id from projects pr
      join patients p on p.id = pr.patient_id
      join user_profiles up on up.clinic_id = p.clinic_id
      where up.user_id = auth.uid()
    )
  );

-- Обновление: пользователи изменяют зоны только в своей клинике
create policy "head_zones_update_own_clinic"
  on head_zones for update
  using (
    project_id in (
      select pr.id from projects pr
      join patients p on p.id = pr.patient_id
      join user_profiles up on up.clinic_id = p.clinic_id
      where up.user_id = auth.uid()
    )
  );

-- Удаление: пользователи удаляют зоны только в своей клинике
create policy "head_zones_delete_own_clinic"
  on head_zones for delete
  using (
    project_id in (
      select pr.id from projects pr
      join patients p on p.id = pr.patient_id
      join user_profiles up on up.clinic_id = p.clinic_id
      where up.user_id = auth.uid()
    )
  );
