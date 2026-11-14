# Модель данных

Источник истины — `supabase/migrations/`. Здесь показаны связи и основные колонки.

```mermaid
erDiagram
    clinics ||--o{ user_profiles : "сотрудники"
    clinics ||--o{ patients : "пациенты"
    auth_users ||--|| user_profiles : "профиль"
    patients ||--o{ scans : "сканы"
    patients ||--o{ projects : "проекты"
    scans ||--o{ projects : "основа"
    projects ||--o{ project_versions : "версии"
    project_versions ||--o{ project_versions : "родитель"
    project_versions ||--o{ trim_lines : "снимок"
    project_versions ||--o| head_landmarks : "снимок"
    project_versions ||--o{ head_zones : "снимок"
    project_versions ||--o{ head_measurements : "расчёт"
    patients ||--o{ head_measurements : "история"
    scans ||--o{ head_landmarks : "скан"
    clinics ||--o{ audit_events : "журнал"

    clinics {
        uuid id PK
        text name
        jsonb settings "protocol"
    }
    user_profiles {
        uuid user_id PK
        uuid clinic_id FK
        text role "technician, clinic_admin"
    }
    patients {
        uuid id PK
        uuid clinic_id FK
        text anonymized_identifier UK
        date birth_date
        text side
        text notes
    }
    scans {
        uuid id PK
        uuid clinic_id FK
        uuid patient_id FK
        text file_url
        text file_format
        text scan_source
        text validation_status
        jsonb validation_errors
        text preview_mesh_url
    }
    projects {
        uuid id PK
        uuid clinic_id FK
        uuid patient_id FK
        uuid scan_id FK
        text product_type
        text status
        int current_step
        jsonb workflow_state
    }
    project_versions {
        uuid id PK
        uuid clinic_id FK
        uuid project_id FK
        uuid parent_version_id FK
        text mesh_url
        text author_type
    }
    trim_lines {
        uuid id PK
        uuid clinic_id FK
        uuid version_id FK
        text line_type
        jsonb geometry_data
    }
    head_landmarks {
        uuid id PK
        uuid clinic_id FK
        uuid scan_id FK
        uuid version_id FK "UK"
        jsonb nasion
        jsonb tragus_left
        jsonb tragus_right
        text source
    }
    head_zones {
        uuid id PK
        uuid clinic_id FK
        uuid project_id FK
        uuid version_id FK
        text name
        text type
        jsonb definition
    }
    head_measurements {
        uuid id PK
        uuid clinic_id FK
        uuid scan_id FK
        uuid patient_id FK
        uuid version_id FK
        numeric cvai_percent
        numeric cephalic_index
        jsonb params
        text algorithm_version
    }
    audit_events {
        uuid id PK
        uuid user_id FK
        uuid clinic_id FK
        text action "read, download, create"
        text entity
        uuid entity_id
        jsonb meta
    }
    jobs {
        uuid id PK
        text kind
        jsonb payload
        text status
        int attempts
        timestamptz run_after
    }
```

## Правила

- `clinic_id` в дочерних таблицах проставляет триггер из родителя: `patients` → `scans`, `projects`, `head_measurements`; `projects` → `project_versions`, `head_zones`; `project_versions` → `trim_lines`; `scans` → `head_landmarks`.
- На проект одна корневая версия. На версию одна запись ориентиров.
- `line_type`: `forehead`, `ear_cutout`, `lower_edge`.
- `scan_source`: `patient_direct`, `structured_light`, `photogrammetry`.
- `anonymized_identifier` уникален глобально (BL-06): совпадение между клиниками даёт ошибку.
- `jobs` не связана с клиникой: доступна только backend'у.
