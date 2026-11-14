-- Миграция P2 (GEO-04 / BL-04, решение Q7): у каждого проекта ровно одна корневая
-- версия — исходный скан. Новые проекты получают её при создании (backend);
-- здесь — бэкфилл существующих проектов и ограничение уникальности.

-- 1. Бэкфилл: проекты без единой версии получают корневую версию из своего скана.
insert into project_versions (project_id, parent_version_id, mesh_url, author_type)
select pr.id, null, s.file_url, 'human'
from projects pr
join scans s on s.id = pr.scan_id
where not exists (
  select 1 from project_versions pv where pv.project_id = pr.id
);

-- 2. Не более одной корневой версии на проект.
--    Если дубликаты уже есть, миграция останавливается с понятным сообщением:
--    автоматически удалять версии нельзя (история не удаляется, Q7).
do $$
declare
  dup_count integer;
begin
  select count(*) into dup_count
  from (
    select project_id from project_versions
    where parent_version_id is null
    group by project_id
    having count(*) > 1
  ) d;

  if dup_count > 0 then
    raise exception
      'У % проект(ов) несколько корневых версий. Проверьте: select project_id, count(*) from project_versions where parent_version_id is null group by project_id having count(*) > 1;',
      dup_count;
  end if;
end $$;

create unique index if not exists uq_project_versions_one_root
  on project_versions(project_id)
  where parent_version_id is null;
