-- Миграция P2 (CLIN-02 / CLIN-03, решение Q3): измерение считается сервером по
-- версии проекта. Происхождение (снимок ориентиров, хэш mesh, параметры, включая
-- знаменатель CVAI, версии библиотек) хранится в params, версия алгоритма —
-- в algorithm_version. Старые записи (algorithm_version 'v0.1', знаменатель
-- min(A,B), числа от клиента) не пересчитываются и остаются как есть.

alter table head_measurements
  add column if not exists version_id uuid references project_versions(id);

create index if not exists idx_head_measurements_version_id
  on head_measurements(version_id);

comment on column head_measurements.version_id is
  'Версия проекта, по mesh и ориентирам которой сервер рассчитал измерение (NULL — записи до P2, числа от клиента).';
