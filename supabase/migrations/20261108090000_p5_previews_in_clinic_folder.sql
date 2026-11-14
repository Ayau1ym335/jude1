-- SEC-03: превью сканов лежат в папке клиники (clinics/<clinic_id>/…/previews/).
-- Старые превью в общей папке previews/ не подпадают под политики бакета;
-- ссылки на них сбрасываются, новые создаёт worker при следующей проверке.
-- Сами объекты удаляются через Storage API (SQL-удаление запрещено Supabase).
update scans
set preview_mesh_url = null, preview_face_count = null
where preview_mesh_url not like 'clinics/%';
