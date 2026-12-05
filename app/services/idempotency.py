import json
import logging
from typing import Any

from redis.exceptions import RedisError

from app.core.config import settings
from app.core.redis import get_redis_client

logger = logging.getLogger(__name__)


class IdempotencyService:
    @staticmethod
    def _key(idempotency_key: str) -> str:
        return f"idempotency:tx:{idempotency_key}"

    @staticmethod
    def get(idempotency_key: str) -> dict[str, Any] | None:
        """Recupera uma resposta previamente processada para o mesmo Idempotency-Key."""
        try:
            cached = get_redis_client().get(IdempotencyService._key(idempotency_key))
            if not cached:
                return None
            payload = json.loads(cached)
            payload["idempotent_replay"] = True
            return payload
        except (RedisError, ValueError) as exc:
            logger.warning("Falha ao ler cache de idempotência (%s): %s", idempotency_key, exc)
            return None

    @staticmethod
    def save(idempotency_key: str, response_payload: dict[str, Any]) -> None:
        """Armazena resposta no Redis para proteger retries contra reavaliação duplicada."""
        try:
            get_redis_client().set(
                IdempotencyService._key(idempotency_key),
                json.dumps(response_payload, default=str),
                ex=settings.IDEMPOTENCY_TTL_SECONDS,
            )
        except RedisError as exc:
            logger.warning("Falha ao salvar cache de idempotência (%s): %s", idempotency_key, exc)
