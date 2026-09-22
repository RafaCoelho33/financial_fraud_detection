import logging
from contextlib import contextmanager
from typing import Generator, Optional
import psycopg2
from psycopg2.pool import ThreadedConnectionPool
from psycopg2.extras import RealDictCursor
from app.core.config import settings

logger = logging.getLogger(__name__)

class DatabasePool:
    """Singleton gerenciador do Pool de Conexões Thread-Safe do Psycopg2."""
    
    _pool: Optional[ThreadedConnectionPool] = None

    @classmethod
    def get_pool(cls, minconn: int = 1, maxconn: int = 10) -> ThreadedConnectionPool:
        """Inicializa ou retorna a instância ativa do pool de conexões."""
        if cls._pool is None or cls._pool.closed:
            url = settings.DATABASE_URL
            if not url:
                raise ValueError("A variável de ambiente DATABASE_URL não foi informada.")

            is_local_host = "localhost" in url or "127.0.0.1" in url or "postgres" in url
            is_local_env = settings.ENVIRONMENT in ("local", "dev")

            if not is_local_env and not is_local_host and "sslmode" not in url:
                separator = "&" if "?" in url else "?"
                url = f"{url}{separator}sslmode=require"

            logger.info("🔌 Inicializando pool de conexões do PostgreSQL (Psycopg2)...")
            cls._pool = ThreadedConnectionPool(minconn, maxconn, dsn=url)
            
        return cls._pool

    @classmethod
    def close_pool(cls) -> None:
        """Fecha todas as conexões abertas no pool."""
        if cls._pool and not cls._pool.closed:
            cls._pool.closeall()
            cls._pool = None
            logger.info("🔒 Pool de conexões do PostgreSQL encerrado.")

@contextmanager
def get_connection() -> Generator[psycopg2.extensions.connection, None, None]:
    """
    Context manager que retira uma conexão do pool, gerencia transação
    (commit em caso de sucesso / rollback em exceção) e devolve a conexão ao pool.
    """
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
    """
    Context manager utilitário que entrega um cursor em formato dicionário (RealDictCursor).
    Garante fechamento do cursor e devolução da conexão associada.
    """
    with get_connection() as conn:
        with conn.cursor(cursor_factory=cursor_factory) as cursor:
            yield cursor

def check_db_connection() -> bool:
    """Executa 'SELECT 1' para validação de saúde do PostgreSQL."""
    try:
        with get_cursor() as cursor:
            cursor.execute("SELECT 1;")
            cursor.fetchone()
        logger.info("✅ Conexão com o PostgreSQL verificada com sucesso via Psycopg2!")
        return True
    except Exception as e:
        logger.error(f"❌ Falha na conexão com o banco de dados via Psycopg2: {e}")
        return False
