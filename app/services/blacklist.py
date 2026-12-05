import json
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, status

from app.core.redis import get_redis_client
from app.schemas.transaction import BlacklistCreateRequest


class BlacklistService:
    @staticmethod
    def _key(card_hash: str) -> str:
        return f"blacklist:card:{card_hash}"

    @staticmethod
    def validate_hash(card_hash: str) -> str:
        """Valida que card_hash possui exatamente 64 caracteres (HMAC-SHA256 hex)."""
        if len(card_hash) != 64:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="card_hash deve ter exatamente 64 caracteres.",
            )
        return card_hash

    @staticmethod
    def add(payload: BlacklistCreateRequest) -> dict[str, Any]:
        """Insere um card_hash na blacklist do Redis com motivo e TTL opcional."""
        entry = {
            "reason": payload.reason,
            "created_at": datetime.now(UTC).isoformat(),
        }
        client = get_redis_client()
        key = BlacklistService._key(payload.card_hash)
        if payload.ttl_seconds is not None:
            client.set(key, json.dumps(entry), ex=payload.ttl_seconds)
        else:
            client.set(key, json.dumps(entry))

        return {
            "card_hash": payload.card_hash,
            "blacklisted": True,
            "reason": entry["reason"],
            "created_at": entry["created_at"],
            "ttl_seconds": payload.ttl_seconds,
        }

    @staticmethod
    def get(card_hash: str) -> dict[str, Any]:
        """Consulta o estado de um card_hash na blacklist do Redis."""
        client = get_redis_client()
        key = BlacklistService._key(card_hash)
        raw = client.get(key)
        if not raw:
            return {
                "card_hash": card_hash,
                "blacklisted": False,
                "reason": None,
                "created_at": None,
                "ttl_seconds": None,
            }

        ttl = client.ttl(key)
        try:
            parsed = json.loads(raw)
            reason = parsed.get("reason") if isinstance(parsed, dict) else None
            created_at = parsed.get("created_at") if isinstance(parsed, dict) else None
        except ValueError:
            reason = None
            created_at = None

        return {
            "card_hash": card_hash,
            "blacklisted": True,
            "reason": reason,
            "created_at": created_at,
            "ttl_seconds": ttl if ttl and ttl > 0 else None,
        }

    @staticmethod
    def remove(card_hash: str) -> bool:
        """Remove um card_hash da blacklist do Redis; retorna True se existia."""
        deleted = get_redis_client().delete(BlacklistService._key(card_hash))
        return bool(deleted)
