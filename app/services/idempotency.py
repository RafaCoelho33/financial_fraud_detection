import json
import logging
from typing import Any

from redis.exceptions import RedisError

from app.core.config import settings
from app.core.redis import get_redis_client

logger = logging.getLogger(__name__)


class IdempotencyService:
    @staticmethod
    def _key(transaction_id: str) -> str:
        return f"idempotency:tx:{transaction_id}"

    @staticmethod
    def get(transaction_id: str) -> dict[str, Any] | None:
        """Recupera uma resposta previamente processada para o mesmo transaction_id."""
        try:
            cached = get_redis_client().get(IdempotencyService._key(transaction_id))
            return json.loads(cached) if cached else None
        except (RedisError, ValueError) as exc:
            logger.warning("Falha ao ler cache de idempotência (%s): %s", transaction_id, exc)
            return None

    @staticmethod
    def save(transaction_id: str, response_payload: dict[str, Any]) -> None:
        """Armazena resposta no Redis vinculada ao transaction_id para proteger retries."""
        try:
            get_redis_client().set(
                IdempotencyService._key(transaction_id),
                json.dumps(response_payload, default=str),
                ex=settings.IDEMPOTENCY_TTL_SECONDS,
            )
        except RedisError as exc:
            logger.warning("Falha ao salvar cache de idempotência (%s): %s", transaction_id, exc)
