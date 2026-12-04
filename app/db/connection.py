import logging
from collections.abc import Generator
from contextlib import contextmanager

import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from app.core.config import settings

logger = logging.getLogger(__name__)


class DatabasePool:
    _pool: ThreadedConnectionPool | None = None

    @classmethod
    def get_pool(cls, minconn: int = 1, maxconn: int = 10) -> ThreadedConnectionPool:
        if cls._pool is None or cls._pool.closed:
            logger.info("Inicializando pool de conexões PostgreSQL (Psycopg2)...")
            cls._pool = ThreadedConnectionPool(minconn, maxconn, dsn=settings.DATABASE_URL)

        return cls._pool

    @classmethod
    def close_pool(cls) -> None:
        if cls._pool and not cls._pool.closed:
            cls._pool.closeall()
            cls._pool = None
            logger.info("Pool de conexões PostgreSQL encerrado.")


@contextmanager
def get_connection() -> Generator[psycopg2.extensions.connection, None, None]:
    pool = DatabasePool.get_pool()
    conn = pool.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)


@contextmanager
def get_cursor(cursor_factory=RealDictCursor) -> Generator[RealDictCursor, None, None]:
    with get_connection() as conn:
        with conn.cursor(cursor_factory=cursor_factory) as cursor:
            yield cursor
