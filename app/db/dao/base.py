from typing import Any, Dict, List, Optional, Sequence
from psycopg2.extras import RealDictCursor
from app.db.connection import get_cursor

class BaseDAO:
    """Data Access Object base com métodos utilitários de execução SQL e cursores dicionário."""

    def _execute_query(
        self,
        sql: str,
        params: Optional[Sequence[Any] | Dict[str, Any]] = None,
        fetch_one: bool = False,
        fetch_all: bool = False
    ) -> Optional[Dict[str, Any]] | List[Dict[str, Any]]:
        """Executa consultas SELECT retornando registros em formato de dicionário."""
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
        """Executa comandos INSERT, UPDATE ou DELETE com controle transacional automático."""
        with get_cursor() as cursor:
            cursor.execute(sql, params)
            if returning:
                row = cursor.fetchone()
                return dict(row) if row else None
            return cursor.rowcount
