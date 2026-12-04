import logging
from functools import lru_cache

import redis

from app.core.config import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_redis_client() -> redis.Redis:
    """Retorna cliente Redis em pool com timeouts curtos para preservar SLA < 50ms."""
    pool = redis.ConnectionPool(
        host=settings.REDIS_HOST,
        port=settings.REDIS_PORT,
        db=0,
        max_connections=settings.REDIS_MAX_CONNECTIONS,
        socket_timeout=settings.REDIS_SOCKET_TIMEOUT,
        socket_connect_timeout=settings.REDIS_CONNECT_TIMEOUT,
        decode_responses=True,
    )
    return redis.Redis(connection_pool=pool)


def close_redis_client() -> None:
    """Fecha conexoes abertas no pool Redis e limpa o cache do singleton."""
    if get_redis_client.cache_info().currsize > 0:
        client = get_redis_client()
        client.close()
        client.connection_pool.disconnect()
        get_redis_client.cache_clear()
        logger.info("Pool de conexoes Redis encerrado.")


def check_redis_connection() -> bool:
    """Verifica conectividade com o Redis via PING."""
    try:
        return bool(get_redis_client().ping())
    except Exception as exc:
        logger.error("Falha no healthcheck do Redis: %s", exc)
        return False
