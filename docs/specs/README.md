# Спецификации JUDE

Требования к системе и их текущее состояние. Основаны на [решениях владельца продукта Q1–Q13](../audit/BUGS_AND_RISKS.md#product-owner-decisions) и пункте DOC-05 [аудита документации](../audit/DOCUMENTATION_AUDIT.md).

| Документ | Область | Состояние |
|---|---|---|
| [coordinates-and-units.md](coordinates-and-units.md) | Системы координат, единицы | Частично реализовано |
| [versioning.md](versioning.md) | Модель версий проекта | Реализовано |
| [clinical-algorithms.md](clinical-algorithms.md) | Формулы, журнал версий алгоритма | Реализовано, не утверждено клиникой |
| [clinic-protocol.md](clinic-protocol.md) | Настройки протокола клиники | API реализован, нет экрана |
| [scan-acceptance.md](scan-acceptance.md) | Правила приёмки скана | Частично реализовано |
| [correction.md](correction.md) | Операция коррекции | Не реализовано |
| [shell-and-export.md](shell-and-export.md) | Оболочка и экспорт | Отложено |
| [tenancy-and-roles.md](tenancy-and-roles.md) | Арендаторы, роли, матрица прав | Реализовано |
| [threat-model.md](threat-model.md) | Угрозы и защита данных | Частично реализовано |
| [api-contract.md](api-contract.md) | Контракт API и правила изменений | Реализовано |
| [erd.md](erd.md) | Модель данных | Реализовано |
| [deployment-runbook.md](deployment-runbook.md) | Развёртывание | Готово к проверке на staging |
| [ofc-pilot-protocol.md](ofc-pilot-protocol.md) | Пилотная проверка окружности | Заблокировано: нет контакта клиники |

**Пометки.** [КЛИНИКА] — ждёт утверждения ведущим специалистом клиники; контакта пока нет (Q13), значения работают как инженерные значения по умолчанию. [ЮРИСТ] — ждёт юридической оценки. Эти пункты нельзя считать решёнными.
