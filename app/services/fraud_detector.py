import json
import logging
from typing import Dict, Any, Union
from app.core.redis import get_redis_client
from app.services.geo import check_impossible_travel
from app.schemas.transaction import TransactionSchema

logger = logging.getLogger(__name__)

def evaluate_transaction(transaction: Union[TransactionSchema, Dict[str, Any]]) -> Dict[str, Any]:
    redis_client = get_redis_client()

    if isinstance(transaction, TransactionSchema):
        tx_data = transaction.model_dump(mode="json")
    else:
        tx_data = transaction

    payment = tx_data.get("payment", {})
    card_number = payment.get("card_number", "N/A")
    card_hash = payment.get("card_hash") or tx_data.get("card_hash")
    amount = tx_data.get("amount", 0.0)
    tx_id = tx_data.get("transaction_id", "N/A")
    
    device = tx_data.get("device", {})
    location = device.get("location", {}) if device else {}
    latitude = location.get("latitude") if location else tx_data.get("latitude")
    longitude = location.get("longitude") if location else tx_data.get("longitude")
    timestamp = tx_data.get("timestamp")

    fraud_reasons = []

    if not card_hash:
        logger.error(f"Transação {tx_id} inválida: card_hash não informado.")
        return {
            "is_valid": False,
            "status": "REJECTED",
            "reasons": ["Identificador de cartão (card_hash) não fornecido."]
        }

    blacklist_key = f"blacklist:card:{card_hash}"
    if redis_client.get(blacklist_key):
        msg = f"Cartão {card_number} bloqueado em blacklist preventiva."
        logger.warning(f"[FRAUD_DETECTED] {msg} (tx_id: {tx_id})")
        fraud_reasons.append(msg)

    freq_key = f"tx_count:{card_hash}"
    try:
        current_count = redis_client.incr(freq_key)
        if current_count == 1:
            redis_client.expire(freq_key, 60)
        
        if current_count > 3:
            msg = f"Alta frequência de transações ({current_count} transações no último minuto)."
            logger.warning(f"[FRAUD_DETECTED] {msg} (tx_id: {tx_id})")
            fraud_reasons.append(msg)
    except Exception as e:
        logger.error(f"Erro ao verificar taxa de frequência no Redis: {e}")

    is_geo_fraud = False
    dist_km = 0.0
    speed_kmh = 0.0

    if latitude is not None and longitude is not None and timestamp is not None:
        last_tx_raw = redis_client.get(f"last_tx:{card_hash}")
        last_tx = None

        if last_tx_raw:
            try:
                last_tx = json.loads(last_tx_raw)
            except Exception as e:
                logger.error(f"Erro ao deserializar last_tx do Redis: {e}")

        if last_tx:
            current_tx_geo = {
                "latitude": latitude,
                "longitude": longitude,
                "timestamp": timestamp
            }
            is_geo_fraud, dist_km, speed_kmh = check_impossible_travel(
                last_tx=last_tx,
                current_tx=current_tx_geo,
                max_kmh=1000.0
            )

            if is_geo_fraud:
                msg = f"Viagem impossível detectada ({dist_km} km a {speed_kmh} km/h)."
                logger.warning(f"[FRAUD_DETECTED] {msg} (tx_id: {tx_id})")
                fraud_reasons.append(msg)

    is_valid = len(fraud_reasons) == 0
    status = "APPROVED" if is_valid else "REJECTED"

    if is_valid and latitude is not None and longitude is not None and timestamp is not None:
        new_last_tx = {
            "latitude": latitude,
            "longitude": longitude,
            "timestamp": timestamp if isinstance(timestamp, str) else timestamp.isoformat()
        }
        try:
            redis_client.set(f"last_tx:{card_hash}", json.dumps(new_last_tx), ex=86400)
        except Exception as e:
            logger.error(f"Erro ao atualizar cache last_tx no Redis: {e}")

    if is_valid:
        logger.info(f"Transação aprovada | Cartão: {card_number} | Valor: R$ {amount:.2f}")
    else:
        logger.warning(
            f"Transação rejeitada | Cartão: {card_number} | Motivos: {'; '.join(fraud_reasons)}"
        )

    return {
        "is_valid": is_valid,
        "status": status,
        "reasons": fraud_reasons
    }
