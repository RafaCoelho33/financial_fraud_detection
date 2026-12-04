import json
from datetime import UTC, datetime
from typing import Any

from app.core.redis import get_redis_client


def _blacklist_key(card_hash: str) -> str:
    return f"blacklist:card:{card_hash}"


def add_to_blacklist(
    card_hash: str,
    reason: str = "Bloqueio preventivo manual",
    ttl_seconds: int | None = None,
) -> dict[str, Any]:
    """Insere um card_hash na blacklist do Redis com motivo e TTL opcional."""
    entry = {
        "reason": reason,
        "created_at": datetime.now(UTC).isoformat(),
    }
    client = get_redis_client()
    key = _blacklist_key(card_hash)
    if ttl_seconds is not None:
        client.set(key, json.dumps(entry), ex=ttl_seconds)
    else:
        client.set(key, json.dumps(entry))

    return {
        "card_hash": card_hash,
        "blacklisted": True,
        "reason": entry["reason"],
        "created_at": entry["created_at"],
        "ttl_seconds": ttl_seconds,
    }


def get_blacklist_entry(card_hash: str) -> dict[str, Any]:
    """Consulta o estado de um card_hash na blacklist do Redis."""
    client = get_redis_client()
    key = _blacklist_key(card_hash)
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


def remove_from_blacklist(card_hash: str) -> bool:
    """Remove um card_hash da blacklist do Redis; retorna True se existia."""
    deleted = get_redis_client().delete(_blacklist_key(card_hash))
    return bool(deleted)
