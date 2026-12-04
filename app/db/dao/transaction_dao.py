from collections.abc import Sequence
from typing import Any, Literal

from psycopg2.extras import Json, execute_values
from pydantic import BaseModel

from app.db.connection import get_cursor
from app.schemas.transaction import (
    TransactionDetailResponse,
    TransactionQueueMessage,
    UserTransactionsQuery,
)

FetchMode = Literal["none", "one", "all"]
TransactionInput = TransactionDetailResponse | TransactionQueueMessage | dict[str, Any]

_COLS = tuple(TransactionDetailResponse.model_fields)
_COLS_SQL = ", ".join(_COLS)
_SELECT_SQL = ", ".join(f"{c}::text AS {c}" if c in ("id", "user_id") else c for c in _COLS)
_VALUES_SQL = ", ".join(f"%({c})s" for c in _COLS)

_CTE_INSERT_SQL = f"""
    WITH ensure_user AS (
        INSERT INTO users (id, name) VALUES (%(user_id)s, %(user_name)s) ON CONFLICT (id) DO NOTHING
    )
    INSERT INTO transactions ({_COLS_SQL}) VALUES ({_VALUES_SQL})
    ON CONFLICT (id) DO NOTHING RETURNING {_SELECT_SQL};
"""
_BATCH_USERS_SQL = "INSERT INTO users (id, name) VALUES %s ON CONFLICT (id) DO NOTHING;"
_BATCH_TX_SQL = f"INSERT INTO transactions ({_COLS_SQL}) VALUES %s ON CONFLICT (id) DO NOTHING;"


def _to_record(data: TransactionInput) -> TransactionDetailResponse:
    if isinstance(data, TransactionDetailResponse):
        return data
    if isinstance(data, TransactionQueueMessage):
        return data.to_record()
    return TransactionDetailResponse.model_validate(data)


class TransactionDAO:
    @staticmethod
    def _adapt_model(model: BaseModel) -> dict[str, Any]:
        """Converte um modelo Pydantic em parâmetros SQL, adaptando list/dict para JSONB."""
        return {
            key: Json(val) if isinstance(val, (list, dict)) else val
            for key, val in model.model_dump().items()
        }

    def _execute(
        self,
        sql: str,
        params: Sequence[Any] | dict[str, Any] | None = None,
        fetch: FetchMode = "none",
    ) -> dict[str, Any] | list[dict[str, Any]] | int | None:
        """Executa SQL parametrizado em uma conexão do pool com commit/rollback automático."""
        with get_cursor() as cursor:
            cursor.execute(sql, params)
            if fetch == "one":
                row = cursor.fetchone()
                return dict(row) if row else None
            if fetch == "all":
                return [dict(row) for row in cursor.fetchall()]
            return cursor.rowcount

    def create(self, data: TransactionInput) -> dict[str, Any]:
        """Persiste usuário (se ausente) e transação atomicamente em 1 única query CTE."""
        record = _to_record(data)
        params = {**self._adapt_model(record), "user_name": f"User {record.user_id[:8]}"}
        saved = self._execute(_CTE_INSERT_SQL, params, fetch="one")
        if saved is None:
            return {"id": record.id, "status": record.status, "duplicate": True}
        return saved

    def create_batch(self, records: Sequence[TransactionInput]) -> int:
        """Persiste um lote de transações e seus usuários em uma única transação ACID."""
        if not records:
            return 0

        normalized = [_to_record(item) for item in records]
        user_rows = list({r.user_id: f"User {r.user_id[:8]}" for r in normalized}.items())
        tx_rows = [
            tuple(adapted[col] for col in _COLS)
            for adapted in (self._adapt_model(r) for r in normalized)
        ]

        with get_cursor() as cursor:
            execute_values(cursor, _BATCH_USERS_SQL, user_rows)
            execute_values(cursor, _BATCH_TX_SQL, tx_rows)
            return len(tx_rows)

    def get_by_id(self, transaction_id: str) -> dict[str, Any] | None:
        sql = f"SELECT {_SELECT_SQL} FROM transactions WHERE id = %s;"
        return self._execute(sql, (str(transaction_id),), fetch="one")

    def list_by_user(self, query: UserTransactionsQuery) -> tuple[int, list[dict[str, Any]]]:
        """Lista transações de um usuário (usa índice parcial em REVIEW/REJECTED)."""
        where_clauses = ["user_id = %(user_id)s"]
        params: dict[str, Any] = {
            "user_id": str(query.user_id),
            "limit": query.limit,
            "offset": query.offset,
        }
        if query.status:
            where_clauses.append("status = %(status)s")
            params["status"] = query.status

        where_sql = " AND ".join(where_clauses)
        count_sql = f"SELECT COUNT(*) AS total FROM transactions WHERE {where_sql};"
        list_sql = (
            f"SELECT {_SELECT_SQL} FROM transactions "
            f"WHERE {where_sql} ORDER BY timestamp DESC LIMIT %(limit)s OFFSET %(offset)s;"
        )

        with get_cursor() as cursor:
            cursor.execute(count_sql, params)
            total_row = cursor.fetchone()
            total = int(total_row["total"]) if total_row else 0

            cursor.execute(list_sql, params)
            return total, [dict(row) for row in cursor.fetchall()]
