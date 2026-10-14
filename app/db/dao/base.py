from typing import Any, Dict, List, Optional, Sequence
from psycopg2.extras import RealDictCursor
from app.db.connection import get_cursor

class BaseDAO:
    def _execute_query(
        self,
        sql: str,
        params: Optional[Sequence[Any] | Dict[str, Any]] = None,
        fetch_one: bool = False,
        fetch_all: bool = False
    ) -> Optional[Dict[str, Any]] | List[Dict[str, Any]]:
        with get_cursor() as cursor:
            cursor.execute(sql, params)
            if fetch_one:
                row = cursor.fetchone()
                return dict(row) if row else None
            if fetch_all:
                rows = cursor.fetchall()
                return [dict(r) for r in rows]
            return None

    def _execute_mutation(
        self,
        sql: str,
        params: Optional[Sequence[Any] | Dict[str, Any]] = None,
        returning: bool = False
    ) -> Optional[Dict[str, Any]] | int:
        with get_cursor() as cursor:
            cursor.execute(sql, params)
            if returning:
                row = cursor.fetchone()
                return dict(row) if row else None
            return cursor.rowcount
