-- XC-FND-08 (IDR-07, X-07): Storage policies for the application's storage account.
--
-- The account (app_metadata.jude_role = 'blob_writer', set only with the project's secret key)
-- may INSERT into and SELECT from the five Jude buckets, and nothing else. There is no UPDATE
-- and no DELETE policy for it, so a stored object cannot be replaced, moved or removed with the
-- application's credential (X-07 run 2: 140/140 originals intact). Erasure (FN-BLB-04) is the
-- operator procedure with the secret key.
--
-- Run once per project (SQL editor, or psql against the project's database). Re-running is safe.

begin;

drop policy if exists "jude blob insert" on storage.objects;
drop policy if exists "jude blob select" on storage.objects;

create policy "jude blob insert" on storage.objects
  for insert to authenticated
  with check (
    bucket_id in ('scans', 'artifacts', 'exports', 'reports', 'prescriptions')
    and (select auth.jwt() -> 'app_metadata' ->> 'jude_role') = 'blob_writer'
  );

create policy "jude blob select" on storage.objects
  for select to authenticated
  using (
    bucket_id in ('scans', 'artifacts', 'exports', 'reports', 'prescriptions')
    and (select auth.jwt() -> 'app_metadata' ->> 'jude_role') = 'blob_writer'
  );

commit;

-- Check: the only policies on storage.objects that name the Jude buckets are the two above.
select policyname, cmd, roles
  from pg_policies
 where schemaname = 'storage' and tablename = 'objects'
 order by policyname;
