-- Миграция P0 (SEC-03): доступ к бакету scan-files только в пределах своей клиники.
--
-- Новая раскладка путей: clinics/<clinic_id>/patients/<patient_id>/<uuid>.<ext>
-- (storage.foldername(name))[1] = 'clinics', [2] = clinic_id.
--
-- Совместимость: старые объекты лежат по пути <patient_id>/<файл>. Их может читать
-- только пользователь клиники этого пациента; загружать по старой схеме нельзя.
-- Объекты previews/… и processed/… пишет и читает только бэкенд (service role).
-- UPDATE/DELETE для пользователей не разрешены (только service role).

drop policy if exists "Authenticated users can upload scan files" on storage.objects;
drop policy if exists "Authenticated users can read scan files" on storage.objects;

create policy "scan_files_insert_own_clinic"
on storage.objects
for insert
to authenticated
with check (
  bucket_id = 'scan-files'
  and (storage.foldername(name))[1] = 'clinics'
  and (storage.foldername(name))[2] in (
    select clinic_id::text from public.user_profiles
    where user_id = (select auth.uid())
  )
);

create policy "scan_files_select_own_clinic"
on storage.objects
for select
to authenticated
using (
  bucket_id = 'scan-files'
  and (storage.foldername(name))[1] = 'clinics'
  and (storage.foldername(name))[2] in (
    select clinic_id::text from public.user_profiles
    where user_id = (select auth.uid())
  )
);

create policy "scan_files_select_legacy_own_clinic"
on storage.objects
for select
to authenticated
using (
  bucket_id = 'scan-files'
  and (storage.foldername(name))[1] in (
    select p.id::text from public.patients p
    join public.user_profiles up on up.clinic_id = p.clinic_id
    where up.user_id = (select auth.uid())
  )
);
