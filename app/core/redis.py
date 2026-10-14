from typing import Optional
import redis
from app.core.config import settings

_redis_client: Optional[redis.Redis] = None

def get_redis_client() -> redis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.Redis(
            host=settings.REDIS_HOST,
            port=settings.REDIS_PORT,
            db=0,
            decode_responses=True
        )
    return _redis_client

def set_redis_client(client: Optional[redis.Redis]) -> None:
    global _redis_client
    _redis_client = client
