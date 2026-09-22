import uuid
from typing import Any, Dict, List, Optional
from app.db.dao.base import BaseDAO

class TransactionDAO(BaseDAO):
    """DAO responsável pelo acesso e persistência na tabela 'transactions'."""

    def create(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Insere uma transação financeira no banco de dados.
        Recebe payload validado (direto da tabela ou do schema de transação):
        {
            'transaction_id' / 'id': Optional[str],
            'user_id': str,
            'card_hash': str,
            'amount': float | Decimal,
            'latitude': float,
            'longitude': float,
            'timestamp': Optional[datetime],
        }
        """
        tx_id = str(data.get("transaction_id") or data.get("id") or uuid.uuid4())
        user_id = str(data.get("user_id") or data.get("client_id"))
        card_hash = data.get("card_hash") or data.get("payment", {}).get("card_hash")
        amount = data["amount"]
        latitude = data.get("latitude") if "latitude" in data else data.get("device", {}).get("location", {}).get("latitude")
        longitude = data.get("longitude") if "longitude" in data else data.get("device", {}).get("location", {}).get("longitude")
        timestamp = data.get("timestamp")

        payload = {
            "id": tx_id,
            "user_id": user_id,
            "card_hash": card_hash,
            "amount": amount,
            "latitude": latitude,
            "longitude": longitude,
            "timestamp": timestamp
        }

        cols = ["id", "user_id", "card_hash", "amount", "latitude", "longitude"]
        if payload["timestamp"]:
            cols.append("timestamp")

        fields_sql = ", ".join(cols)
        values_sql = ", ".join(f"%({col})s" for col in cols)

        sql = f"""
            INSERT INTO transactions ({fields_sql})
            VALUES ({values_sql})
            RETURNING id, user_id, card_hash, amount, latitude, longitude, timestamp;
        """
        return self._execute_mutation(sql, payload, returning=True)

    def get_by_id(self, transaction_id: str) -> Optional[Dict[str, Any]]:
        """Busca transação pelo ID (UUID em string)."""
        sql = """
            SELECT id, user_id, card_hash, amount, latitude, longitude, timestamp
            FROM transactions
            WHERE id = %s;
        """
        return self._execute_query(sql, (transaction_id,), fetch_one=True)

    def get_recent_by_card(self, card_hash: str, limit: int = 10) -> List[Dict[str, Any]]:
        """
        Recupera as últimas N transações de um cartão específico.
        Otimizado pelo índice composto idx_transactions_card_timestamp.
        """
        sql = """
            SELECT id, user_id, card_hash, amount, latitude, longitude, timestamp
            FROM transactions
            WHERE card_hash = %s
            ORDER BY timestamp DESC
            LIMIT %s;
        """
        return self._execute_query(sql, (card_hash, limit), fetch_all=True)

    def get_by_timeframe(self, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        """
        Busca transações de um cartão em uma janela de tempo.
        Recebe payload: {'card_hash': str, 'start_time': datetime, 'end_time': datetime}
        """
        sql = """
            SELECT id, user_id, card_hash, amount, latitude, longitude, timestamp
            FROM transactions
            WHERE card_hash = %(card_hash)s
              AND timestamp >= %(start_time)s
              AND timestamp <= %(end_time)s
            ORDER BY timestamp DESC;
        """
        return self._execute_query(sql, params, fetch_all=True)
