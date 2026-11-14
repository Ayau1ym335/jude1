# JUDE — платформа проектирования краниальных шлемов

Веб-приложение для клиник и изготовителей краниальных шлемов-реформеров для младенцев: карточки пациентов, проверка 3D-сканов головы, ориентиры, измерения CI и CVAI, история визитов и подготовка модели для шлема.

> **Статус.** Шаги 1–3 мастера работают сквозным сценарием на синтетических данных. Шаги 4–6 (коррекция, оболочка, экспорт) пока заглушки. Реальные сканы пациентов загружать нельзя до договора с клиникой и ответа юриста (решение Q10). Значения с пометкой [КЛИНИКА] не утверждены клиникой.

Результаты расчётов — ориентировочные значения, а не клинический вывод.

## Что умеет система

| Шаг | Возможности | Состояние |
|---|---|---|
| Пациенты | Карточки с псевдонимами, возраст младенца, изоляция по клиникам | Работает |
| 1. Скан | Загрузка STL/OBJ/PLY, проверка фоновым worker'ом, определение единиц | Работает; замкнутые сканы — см. ограничения |
| 2. Метки | Насион и козелки кликами по 3D-модели, снимок на версию проекта | Работает |
| 3. Анализ | Ширина, длина, CI, окружность, диагонали, CVA, CVAI, карта асимметрии, сохранение замера | Работает |
| История визитов | Динамика CVAI в карточке пациента; записи разных методик не сравниваются | Работает |
| 4. Коррекция | Подтверждение коррекции есть только в API; UI — заглушка | Не готово |
| 5–6. Оболочка, экспорт | — | Отложено (решение Q9) |

Полный список расхождений с решениями владельца продукта — в разделе [«Известные ограничения»](docs/architecture.md#известные-ограничения).

## Стек

| Слой | Технологии |
|---|---|
| Frontend | Next.js 16.4 (App Router), React 19, TypeScript, Three.js |
| Backend | Python 3.12, FastAPI, Pydantic 2, Trimesh, pygeodesic, Shapely |
| Worker | Отдельный процесс `python -m app.worker`, очередь в таблице `jobs` |
| БД, файлы, вход | Supabase: PostgreSQL 17, Storage, Auth, RLS |
| Хостинг | Vercel (frontend), Railway (backend и worker), отдельные проекты Supabase для staging и production |
| Тесты | pytest, node:test через tsx, Playwright |

## Быстрый старт

Нужны Python 3.12, Node.js 22, Docker и [Supabase CLI](https://supabase.com/docs/guides/cli).

```bash
# 1. Локальный Supabase (из корня репозитория): применяет все миграции
supabase start
supabase status -o env        # API_URL, ANON_KEY, SERVICE_ROLE_KEY

# 2. Backend
cd backend
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env          # заполнить значениями из supabase status
uvicorn app.main:app --reload --port 8000

# 3. Worker — в отдельном терминале, из backend/ (без него сканы останутся в pending)
python -m app.worker

# 4. Frontend
cd frontend
npm ci
cp .env.example .env.local    # NEXT_PUBLIC_SUPABASE_URL, NEXT_PUBLIC_SUPABASE_ANON_KEY
npm run dev
```

Приложение: <http://localhost:3000>, документация API: <http://localhost:8000/docs>.

Пользователю нужна запись в `user_profiles` с клиникой, иначе данные будут недоступны. Тестовую клинику, пользователя и синтетический скан создаёт скрипт `backend/scripts/seed_test_scan.py`.

## Переменные окружения

**Backend** (`backend/.env.example`)

| Переменная | Назначение |
|---|---|
| `ENVIRONMENT` | `development`, `staging` или `production`; любой localhost-порт в CORS разрешён только в `development` |
| `CORS_ORIGINS` | Разрешённые адреса фронтенда через запятую |
| `SUPABASE_URL` | URL проекта Supabase |
| `SUPABASE_ANON_KEY` | Публичный ключ; с ним и JWT пользователя идут запросы под RLS |
| `SUPABASE_SERVICE_ROLE_KEY` | Секретный ключ для worker'а, журнала аудита и файлов после проверки доступа |
| `GEODESIC_TIMEOUT_SEC` | Таймаут построения геодезической кривой |

**Frontend** (`frontend/.env.example`): `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `NEXT_PUBLIC_API_URL`.

## Проверки

```bash
# Backend
cd backend
ruff check . && ruff format --check .
pytest tests/ -q                          # интеграционные тесты пропускаются без Supabase

# Интеграционные тесты: RLS, права, API на локальном Supabase
SUPABASE_DB_URL=postgresql://postgres:postgres@127.0.0.1:54322/postgres \
SUPABASE_ANON_KEY=... SUPABASE_SERVICE_ROLE_KEY=... pytest tests/integration -q

# Frontend
cd frontend
npm run lint && npx tsc --noEmit
npm run test:coverage

# E2E: сценарии S1, S2, S3 (backend, worker и Next запускает Playwright)
E2E_SUPABASE_ANON_KEY=... E2E_SUPABASE_SERVICE_ROLE_KEY=... npm run e2e
```

Изменили API? Обновите контракт и типы: `python scripts/export_openapi.py` (из `backend/`), затем `npm run api:types` (из `frontend/`). CI падает, если они устарели.

## Документация

| Документ | О чём |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Устройство системы и известные ограничения |
| [docs/specs/](docs/specs/README.md) | Спецификации: координаты, версии, алгоритмы, роли, угрозы, развёртывание и другие |
| [docs/api/openapi.json](docs/api/openapi.json) | Контракт API |
| [AGENTS.md](AGENTS.md) | Правила работы с кодом для людей и AI-агентов |
| [docs/audit/](docs/audit/BUGS_AND_RISKS.md) | Архитектурный аудит и решения владельца продукта Q1–Q13 |

`docs/fix_report.md`, `docs/cleanup_report.md` и `docs/blockers.md` — исторические отчёты. Часть утверждений в них устарела; см. [DOCUMENTATION_AUDIT](docs/audit/DOCUMENTATION_AUDIT.md).

## Лицензия

Проприетарное программное обеспечение. Все права защищены.
