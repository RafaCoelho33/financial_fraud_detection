import json
import logging
import uuid
from typing import Any, Dict, Optional
from psycopg2.extras import Json
from app.core.redis import get_redis_client
from app.db.dao.base import BaseDAO

logger = logging.getLogger(__name__)

CACHE_TTL = 86400

class UserDAO(BaseDAO):
    def _get_cache_key(self, user_id: str) -> str:
        return f"user:cache:{user_id}"

    def create(self, data: Dict[str, Any]) -> Dict[str, Any]:
        user_id = str(data.get("id") or data.get("user_id") or uuid.uuid4())
        sql = """
            INSERT INTO users (id, name, document, metadata)
            VALUES (%(id)s, %(name)s, %(document)s, %(metadata)s)
            ON CONFLICT (id) DO UPDATE SET
                name = COALESCE(EXCLUDED.name, users.name),
                document = COALESCE(EXCLUDED.document, users.document),
                metadata = COALESCE(EXCLUDED.metadata, users.metadata)
            RETURNING id, name, document, metadata, created_at;
        """
        payload = {
            "id": user_id,
            "name": data.get("name"),
            "document": data.get("document"),
            "metadata": Json(data.get("metadata")) if data.get("metadata") is not None else None
        }
        user = self._execute_mutation(sql, payload, returning=True)

        if user:
            try:
                redis_client = get_redis_client()
                redis_client.set(self._get_cache_key(user_id), json.dumps(user, default=str), ex=CACHE_TTL)
            except Exception as e:
                logger.warning(f"Erro ao salvar cache do usuario no Redis: {e}")

        return user

    def get_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        cache_key = self._get_cache_key(user_id)
        redis_client = get_redis_client()

        try:
            cached = redis_client.get(cache_key)
            if cached:
                return json.loads(cached)
        except Exception as e:
            logger.warning(f"Erro ao consultar cache do usuario no Redis: {e}")

        sql = """
            SELECT id, name, document, metadata, created_at
            FROM users
            WHERE id = %s;
        """
        user = self._execute_query(sql, (user_id,), fetch_one=True)

        if user:
            try:
                redis_client.set(cache_key, json.dumps(user, default=str), ex=CACHE_TTL)
            except Exception as e:
                logger.warning(f"Erro ao popular cache do usuario no Redis: {e}")

        return user

    def get_or_create(self, user_id: str, default_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        existing = self.get_by_id(user_id)
        if existing:
            return existing

        payload = default_data or {}
        payload["id"] = user_id
        if "name" not in payload:
            payload["name"] = f"User {user_id[:8]}"
        return self.create(payload)

    def get_by_document(self, document: str) -> Optional[Dict[str, Any]]:
        sql = """
            SELECT id, name, document, metadata, created_at
            FROM users
            WHERE document = %s;
        """
        return self._execute_query(sql, (document,), fetch_one=True)
