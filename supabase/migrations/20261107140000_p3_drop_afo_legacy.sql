-- P3: удаление наследия AFO (решение Q12, DB-08, BL-07).
--
-- 1. trim_lines: legacy-типы переносятся на линии шлема (решение Q12a):
--      proximal → forehead, ankle → ear_cutout, distal → lower_edge.
--    Геометрия AFO-линии не является линией шлема, поэтому перенесённая
--    строка помечается geometry_data.needs_regeneration = true, а исходный
--    тип сохраняется в geometry_data.legacy_line_type. CHECK — только типы шлема.
-- 2. scans.scan_source: 'cast_negative' (скан негатива гипсового слепка, AFO)
--    больше не поддерживается. На платформе только синтетические данные (Q10),
--    поэтому значение обнуляется, а не переносится.
-- 3. projects.afo_type удаляется; тип продукта — projects.product_type.

-- 1. trim_lines
update trim_lines
set
  line_type = case line_type
    when 'proximal' then 'forehead'
    when 'ankle' then 'ear_cutout'
    when 'distal' then 'lower_edge'
  end,
  geometry_data = coalesce(geometry_data, '{}'::jsonb)
    || jsonb_build_object('needs_regeneration', true, 'legacy_line_type', line_type)
where line_type in ('proximal', 'ankle', 'distal');

alter table trim_lines drop constraint if exists trim_lines_line_type_check;
alter table trim_lines
  add constraint trim_lines_line_type_check
  check (line_type in ('forehead', 'ear_cutout', 'lower_edge'));

-- 2. scans.scan_source
update scans set scan_source = null where scan_source = 'cast_negative';

alter table scans drop constraint if exists scans_scan_source_check;
alter table scans
  add constraint scans_scan_source_check
  check (scan_source in ('patient_direct', 'structured_light', 'photogrammetry'));

-- 3. projects.afo_type
alter table projects drop column if exists afo_type;

update projects set product_type = 'cranial_helmet' where product_type is null;
