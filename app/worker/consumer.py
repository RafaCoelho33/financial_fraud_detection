import json
import time
import logging
import uuid
from typing import Dict, Any
import redis

from app.core.aws import get_sqs_client
from app.core.config import settings
from app.db.dao.user_dao import UserDAO
from app.db.dao.transaction_dao import TransactionDAO
from app.services.geo import check_impossible_travel

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

sqs = get_sqs_client()
redis_client = redis.Redis(
    host=settings.REDIS_HOST,
    port=settings.REDIS_PORT,
    db=0,
    decode_responses=True
)

user_dao = UserDAO()
transaction_dao = TransactionDAO()

QUEUE_NAME = settings.SQS_QUEUE_NAME

def get_queue_url() -> str:
    """Garante que a fila existe e obtém a URL."""
    while True:
        try:
            res = sqs.get_queue_url(QueueName=QUEUE_NAME)
            return res["QueueUrl"]
        except Exception:
            logger.info("⏳ Aguardando que a fila SQS esteja disponível...")
            time.sleep(2)

def process_transaction(transaction: Dict[str, Any]):
    payment = transaction.get("payment", {})
    card_number = payment.get("card_number", "N/A")
    card_hash = payment.get("card_hash") or transaction.get("card_hash")
    amount = transaction.get("amount")
    user_id = transaction.get("user_id")
    device = transaction.get("device", {})
    location = device.get("location", {})
    latitude = location.get("latitude") if location else transaction.get("latitude")
    longitude = location.get("longitude") if location else transaction.get("longitude")
    timestamp = transaction.get("timestamp")
    tx_id = transaction.get("transaction_id") or str(uuid.uuid4())

    if not card_hash:
        logger.error(f"❌ Transação {tx_id} rejeitada: card_hash não informado.")
        return

    # -------------------------------------------------------------------------
    # REGRA 0: Fail-Fast Blacklist no Redis
    # -------------------------------------------------------------------------
    blacklist_key = f"blacklist:card:{card_hash}"
    if redis_client.get(blacklist_key):
        logger.warning(f"🚨 [ALERTA DE FRAUDE] O cartão {card_number} está BLOQUEADO na Blacklist!")
        return

    # -------------------------------------------------------------------------
    # REGRA 1: Limite de Frequência / Card Testing (Redis)
    # -------------------------------------------------------------------------
    freq_key = f"tx_count:{card_hash}"
    current_count = redis_client.incr(freq_key)
    if current_count == 1:
        redis_client.expire(freq_key, 60)

    is_freq_fraud = current_count > 3

    # -------------------------------------------------------------------------
    # REGRA 2: Viagem Impossível (Fórmula de Haversine via Redis com Fallback BD)
    # -------------------------------------------------------------------------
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

        # Fallback no PostgreSQL caso não esteja em cache no Redis
        if not last_tx:
            recent = transaction_dao.get_recent_by_card(card_hash, limit=1)
            if recent:
                row = recent[0]
                last_tx = {
                    "latitude": row["latitude"],
                    "longitude": row["longitude"],
                    "timestamp": row["timestamp"].isoformat() if hasattr(row["timestamp"], "isoformat") else str(row["timestamp"])
                }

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

    # -------------------------------------------------------------------------
    # AVALIAÇÃO DE FRAUDE & LOG
    # -------------------------------------------------------------------------
    fraud_reasons = []
    if is_freq_fraud:
        fraud_reasons.append(f"Alta frequência ({current_count} transações no último min)")
    if is_geo_fraud:
        fraud_reasons.append(f"Viagem impossível ({dist_km} km a {speed_kmh} km/h)")

    if fraud_reasons:
        logger.warning(
            f"🚨 [ALERTA DE FRAUDE] Cartão {card_number} (ID: {tx_id}) | Motivos: {'; '.join(fraud_reasons)}"
        )
    else:
        logger.info(
            f"💳 Cartão {card_number} | Valor: R$ {amount} | Freq: {current_count}/min | ✅ APROVADA"
        )

    # -------------------------------------------------------------------------
    # PERSISTÊNCIA NO POSTGRESQL (users & transactions)
    # -------------------------------------------------------------------------
    try:
        # Garante a existência do usuário para respeitar Foreign Key
        user_dao.get_or_create(user_id)

        # Salva a transação no banco durável
        tx_payload = {
            "transaction_id": tx_id,
            "user_id": user_id,
            "card_hash": card_hash,
            "amount": amount,
            "latitude": latitude or 0.0,
            "longitude": longitude or 0.0,
            "timestamp": timestamp
        }
        saved_tx = transaction_dao.create(tx_payload)
        logger.info(f"💾 Transação persistida com sucesso no PostgreSQL [UUID: {saved_tx.get('id')}]")

    except Exception as e:
        logger.error(f"❌ Erro ao persistir transação no PostgreSQL: {e}")

    # -------------------------------------------------------------------------
    # ATUALIZAÇÃO DO CACHE GEOGRÁFICO NO REDIS (last_tx)
    # -------------------------------------------------------------------------
    if latitude is not None and longitude is not None and timestamp is not None:
        new_last_tx = {
            "latitude": latitude,
            "longitude": longitude,
            "timestamp": timestamp if isinstance(timestamp, str) else timestamp.isoformat()
        }
        redis_client.set(f"last_tx:{card_hash}", json.dumps(new_last_tx), ex=86400)

def start_worker():
    """Loop infinito que consome as mensagens da fila SQS."""
    queue_url = get_queue_url()
    logger.info(f"🚀 Worker iniciado! A escutar a fila: {QUEUE_NAME}...\n")
    
    while True:
        try:
            response = sqs.receive_message(
                QueueUrl=queue_url,
                MaxNumberOfMessages=5,
                WaitTimeSeconds=5
            )
            
            messages = response.get("Messages", [])
            
            for msg in messages:
                body = json.loads(msg["Body"])
                receipt_handle = msg["ReceiptHandle"]
                
                logger.info(f"📩 Nova mensagem recebida da fila [ID: {msg['MessageId']}]")
                process_transaction(body)
                
                sqs.delete_message(
                    QueueUrl=queue_url,
                    ReceiptHandle=receipt_handle
                )
                logger.info("🗑️ Mensagem removida da fila com sucesso.\n")
                
        except Exception as e:
            logger.error(f"❌ Erro no processamento do Worker: {str(e)}")
            time.sleep(2)

if __name__ == "__main__":
    start_worker()
