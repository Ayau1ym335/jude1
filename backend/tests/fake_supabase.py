"""
Минимальная in-memory имитация цепочек PostgREST для unit-тестов.

Поддерживает select / insert / upsert / update / delete с фильтрами eq / is_ / in_
и maybe_single, а также storage.from_(...).remove(...). Это не замена
интеграционных тестов на локальном Supabase (RLS и ограничения схемы здесь
не проверяются).
"""

from unittest.mock import MagicMock
from uuid import uuid4


class FakeTable:
    def __init__(self, rows: list[dict], defaults: dict | None = None):
        self.rows = rows
        # Значения DEFAULT колонок, которые в реальной БД подставляет Postgres.
        self.defaults = defaults or {}
        self.inserted: list[dict] = []
        self.updated: list[dict] = []
        self.deleted: list[tuple] = []
        self.fail_insert = False
        self._reset("select")

    def _reset(self, op: str, payload=None):
        self._op, self._payload, self._filters, self._single = op, payload, [], False

    # ─── операции ─────────────────────────────────────────────────────────
    def select(self, *_a, **_k):
        self._reset("select")
        return self

    def insert(self, data):
        self._reset("insert", data)
        return self

    def upsert(self, data, on_conflict: str = "id"):
        self._reset("upsert", data)
        self._conflict = on_conflict
        return self

    def update(self, data):
        self._reset("update", data)
        return self

    def delete(self):
        self._reset("delete")
        return self

    # ─── фильтры ──────────────────────────────────────────────────────────
    def eq(self, col, val):
        self._filters.append(("eq", col, str(val)))
        return self

    def is_(self, col, val):
        self._filters.append(("is", col, val))
        return self

    def in_(self, col, values):
        self._filters.append(("in", col, [str(v) for v in values]))
        return self

    def order(self, *_a, **_k):
        return self

    def limit(self, *_a, **_k):
        return self

    def range(self, *_a, **_k):
        return self

    def maybe_single(self):
        self._single = True
        return self

    def _match(self, row: dict) -> bool:
        for kind, col, val in self._filters:
            cell = row.get(col)
            if kind == "eq" and str(cell) != val:
                return False
            if kind == "is" and val == "null" and cell is not None:
                return False
            if kind == "in" and str(cell) not in val:
                return False
        return True

    def _new_rows(self) -> list[dict]:
        payload = self._payload if isinstance(self._payload, list) else [self._payload]
        return [
            {
                "id": str(uuid4()),
                "created_at": "2026-11-07T10:00:00+00:00",
                **self.defaults,
                **row,
            }
            for row in payload
        ]

    def execute(self):
        op, single = self._op, self._single
        if op in ("insert", "upsert") and self.fail_insert:
            raise RuntimeError("insert failed")
        if op == "insert":
            rows = self._new_rows()
            self.inserted.extend(rows)
            self.rows.extend(rows)
            return MagicMock(data=rows)
        if op == "upsert":
            out = []
            for new in self._new_rows():
                key = new.get(self._conflict)
                existing = next(
                    (
                        r
                        for r in self.rows
                        if key is not None and r.get(self._conflict) == key
                    ),
                    None,
                )
                if existing is not None:
                    keep_id = existing["id"]
                    existing.update(new)
                    existing["id"] = keep_id
                    out.append(existing)
                else:
                    self.rows.append(new)
                    self.inserted.append(new)
                    out.append(new)
            return MagicMock(data=out)
        if op == "update":
            hit = [r for r in self.rows if self._match(r)]
            for r in hit:
                r.update(self._payload)
            self.updated.append(dict(self._payload))
            return MagicMock(data=hit)
        if op == "delete":
            self.deleted.append(tuple(self._filters))
            self.rows[:] = [r for r in self.rows if not self._match(r)]
            return MagicMock(data=[])
        found = [r for r in self.rows if self._match(r)]
        if single:
            return MagicMock(data=found[0]) if found else None
        return MagicMock(data=found)


class FakeDb:
    def __init__(
        self,
        tables: dict[str, list[dict]] | None = None,
        defaults: dict[str, dict] | None = None,
    ):
        defaults = defaults or {}
        self.tables = {
            name: FakeTable(rows, defaults.get(name))
            for name, rows in (tables or {}).items()
        }
        self.storage = MagicMock()

    def table(self, name: str) -> FakeTable:
        return self.tables.setdefault(name, FakeTable([]))

    def rpc(self, name: str, params: dict | None = None):
        """Вызов SQL-функции: обработчики регистрируются в self.rpc_handlers."""
        handler = getattr(self, "rpc_handlers", {}).get(name)
        if handler is None:
            raise RuntimeError(f"rpc {name} не зарегистрирован в FakeDb")
        result = MagicMock()
        result.execute.return_value = MagicMock(data=handler(params or {}))
        return result
