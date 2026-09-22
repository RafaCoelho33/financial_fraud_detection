import uuid
from typing import Any, Dict, Optional
from psycopg2.extras import Json
from app.db.dao.base import BaseDAO

class UserDAO(BaseDAO):
    """DAO responsável pelo acesso e persistência na tabela 'users'."""

    def create(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Insere um novo usuário no banco de dados.
        Recebe payload: {'id': Optional[str], 'name': Optional[str], 'document': Optional[str], 'metadata': Optional[dict]}
        """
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
        return self._execute_mutation(sql, payload, returning=True)

    def get_by_id(self, user_id: str) -> Optional[Dict[str, Any]]:
        """Busca usuário pelo ID primário (UUID em string)."""
        sql = """
            SELECT id, name, document, metadata, created_at
            FROM users
            WHERE id = %s;
        """
        return self._execute_query(sql, (user_id,), fetch_one=True)

    def get_or_create(self, user_id: str, default_data: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Busca o usuário pelo ID; se não existir, cria um novo registro
        garantindo integridade de chave estrangeira nas transações.
        """
        existing = self.get_by_id(user_id)
        if existing:
            return existing

        payload = default_data or {}
        payload["id"] = user_id
        if "name" not in payload:
            payload["name"] = f"User {user_id[:8]}"
        return self.create(payload)

    def get_by_document(self, document: str) -> Optional[Dict[str, Any]]:
        """Busca usuário pelo CPF/CNPJ único."""
        sql = """
            SELECT id, name, document, metadata, created_at
            FROM users
            WHERE document = %s;
        """
        return self._execute_query(sql, (document,), fetch_one=True)
