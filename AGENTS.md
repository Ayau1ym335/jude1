# AGENTS.md — JUDE Cranial Helmet Platform

Правила для людей и AI-агентов, работающих в этом репозитории.

## Продукт

Краниальные шлемы-реформеры для младенцев. Только голова: API, UI и тесты не содержат ничего про стопы и AFO (решение Q12).

До договора с клиникой — только синтетические данные (Q10). В интерфейсе и документации не используем слова «диагностика» и «лечение»; результаты показываем как ориентировочные значения, «не клинический вывод».

## Стек

| Слой | Технология |
|---|---|
| Backend, worker | Python 3.12, FastAPI, Pydantic 2, Trimesh, pygeodesic |
| Frontend | Next.js 16.4 App Router, TypeScript, Three.js |
| БД, файлы, вход | Supabase: PostgreSQL, Storage, Auth, RLS |

Next.js этой версии отличается от прежних: перед изменениями прочитайте `frontend/AGENTS.md` и руководство в `node_modules/next/dist/docs/`.

## Как устроена работа

- Работаем в ветке, в основную не коммитим напрямую. Коммит — только после чтения своего diff.
- Исправление или новое поведение: сначала падающий тест, затем код.
- JSX переводим на TypeScript, когда меняем файл, отдельной задачей не занимаемся.
- Клинические значения не придумываем. Всё, что должна утвердить клиника, помечаем [КЛИНИКА], а юрист — [ЮРИСТ].

## Backend

- **Слои.** `app/api/` — только HTTP: зависимости, вызов сервиса, журнал аудита. Запросы к БД и Storage — в `app/services/`. Роутер с `.table(`, `.storage` или `get_supabase(` не пройдёт `test_structure.py`.
- **Настройки.** `app/core/config.py`: `Settings` на Pydantic `BaseModel` и `get_settings()`. Пакет `pydantic-settings` не используем.
- **Клиенты БД.** Создаются только в `app/core/database.py`:
  - запросы пользователя — `get_user_db` (anon-ключ + JWT, действует RLS);
  - `get_supabase()` (service role, RLS не действует) — только проверка токена, worker, журнал аудита и файлы после проверки доступа через RLS.
- **Авторизация.** `get_current_user` подключается на уровне каждого `APIRouter`; нужна клиника — `require_clinic`, роль — `require_role`. Каждый маршрут, кроме `/health`, должен быть защищён: это проверяет `test_auth_required.py`.
- **Ошибки.** Сервисы бросают классы из `app/core/exceptions.py`: `BadRequestError`, `NotFoundError`, `PermissionDeniedError`, `ValidationError`, `ConflictError`, `UpstreamError`, `UnavailableError`. `HTTPException` в сервисах запрещён.
- **Клинические числа.** Значения по умолчанию — в `app/core/clinical_defaults.py`, настройки клиники — в протоколе. В сервисах числа не хардкодим.
- **Измерения.** Считает только сервер. Изменение результатов требует новой `ALGORITHM_VERSION` и обновления эталона: `python -m tests.golden.corpus --update`.
- **Аудит.** Чтение и выгрузка данных пациента записываются через `record_event`.
- **Файлы.** Ключи файлов пациента — только внутри `clinics/<clinic_id>/`.
- **Тесты.** Новый модуль — новый тест в `backend/tests/`. Тесты на настоящей базе — в `backend/tests/integration/`.

## Frontend

- Запросы к API — только через `lib/api.ts`, не `fetch` в компонентах.
- Типы API берём из `lib/api-types.gen.ts` (не редактировать вручную). Без `any`; при неизвестной схеме — `unknown` или отдельный интерфейс.
- Доменные компоненты — `features/<domain>/`, одна копия на компонент. В `components/` только `ui/` и `AppLayout`.
- Новый файл тестов добавьте в скрипты `test` и `test:coverage` в `package.json`: список файлов задан явно.
- E2E только для сценариев S1, S2, S3.

## База данных

- Миграции — `supabase/migrations/YYYYMMDDHHMMSS_description.sql`. Применённые миграции не меняем.
- Новая таблица должна иметь RLS, индексы на внешние ключи и явные `GRANT`: новые проекты Supabase не выдают права по умолчанию, даже `service_role`.
- Таблица с данными пациента также получает `clinic_id`, триггер `set_clinic_id_from_parent` и политики по этой колонке.
- `anon` доступа не получает. Политики `using (true)` запрещены.
- Тесты с `service_role` обходят RLS намеренно. Проверка изоляции — только от ролей `authenticated`/`anon` в `tests/integration/`.
- Большие бинарные файлы (STL/OBJ/PLY) — в `data/` (в `.gitignore`), не в git.

## Контракт API

После изменения маршрутов или схем:

```bash
cd backend && python scripts/export_openapi.py
cd frontend && npm run api:types
```

## Команды

```bash
supabase start                               # из корня: локальная база и миграции
cd backend && uvicorn app.main:app --reload  # API
cd backend && python -m app.worker           # проверка сканов
cd frontend && npm run dev                   # UI

cd backend && ruff check . && ruff format --check . && pytest tests/ -q
cd frontend && npm run lint && npx tsc --noEmit && npm run test:coverage
```

Запуск интеграционных тестов и e2e — в [README.md](README.md#проверки).

## Куда смотреть

- [README.md](README.md) — обзор и быстрый старт
- [docs/architecture.md](docs/architecture.md) — устройство и известные ограничения
- [docs/specs/](docs/specs/README.md) — спецификации
- [docs/audit/BUGS_AND_RISKS.md](docs/audit/BUGS_AND_RISKS.md) — аудит и решения Q1–Q13
