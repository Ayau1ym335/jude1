# Развёртывание

Закрывает находку CI-02, решения Q11, Q11a. Порядок проверен на локальном Supabase; **на staging и production ещё не выполнялся**.

## Окружения

| Компонент | Хостинг | Окружения |
|---|---|---|
| Frontend | Vercel | staging, production |
| Backend API | Railway, сервис `api` | staging, production |
| Worker | Railway, сервис `worker` | staging, production |
| БД, файлы, вход | Supabase | отдельный проект на окружение |

Сервисы Railway используют корневую папку `backend/` и Python 3.12.

| Сервис | Команда запуска |
|---|---|
| `api` | `uvicorn app.main:app --host 0.0.0.0 --port $PORT` |
| `worker` | `python -m app.worker` |

## Переменные

**Railway, оба сервиса:** `ENVIRONMENT` (`staging` или `production`), `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `CORS_ORIGINS` (адрес фронтенда своего окружения), при необходимости `GEODESIC_TIMEOUT_SEC`.

**Vercel:** `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_API_URL`.

`SUPABASE_SERVICE_ROLE_KEY` никогда не задаётся на Vercel.

## Порядок релиза

1. Убедиться, что CI зелёный.
2. Сделать резервную копию базы. Миграции идут только вперёд.
3. Проверить старые строки:
   ```sql
   select count(*) from patients where clinic_id is null;
   select count(*) from scans where preview_mesh_url not like 'clinics/%';
   ```
4. Применить миграции:
   ```bash
   supabase link --project-ref <ref>
   supabase db push
   ```
   Миграции применяются **до** backend: без `audit_events` чтение данных отвечает 503, без явных прав любой запрос падает с 42501.
5. Развернуть `api`, затем `worker`.
6. Развернуть frontend.
7. Выполнить проверки ниже.

## Проверка после релиза

- [ ] `GET /health` отвечает `{"status":"ok"}`.
- [ ] Вход работает, `GET /me` возвращает клинику.
- [ ] Загрузка синтетического скана доходит до статуса «Провалидирован»: это проверяет worker и `claim_job`.
- [ ] Viewer показывает модель, ориентиры сохраняются.
- [ ] Измерение сохраняется, строка появляется в `audit_events`.
- [ ] Пользователь второй клиники получает 404 на данные первой.

## Клиника и первый пользователь

Интерфейса приглашений нет.

1. Создать пользователя в Supabase Auth.
2. Выполнить в SQL-редакторе:
   ```sql
   insert into clinics (name) values ('Название') returning id;
   insert into user_profiles (user_id, clinic_id, role)
   values ('<user_id>', '<clinic_id>', 'clinic_admin');
   ```

## Откат

- **Код:** вернуть предыдущий деплой в Railway или Vercel.
- **База:** автоматического отката нет. Обратная совместимость проверяется до релиза; при необходимости — восстановление из копии или новая исправляющая миграция.

## Ротация ключей

Заменить ключ в Supabase, обновить переменные Railway и Vercel, перезапустить сервисы. Обязательно при подозрении на утечку `service_role`.

## После первого релиза

Превью в старой папке `previews/` остаются в Storage: ссылки на них миграция сбрасывает, сами объекты удаляются через Storage API. На проектах только с синтетическими данными это можно пропустить.
