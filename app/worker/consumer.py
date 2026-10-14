import json
import time
import logging
import uuid
from typing import Dict, Any

from app.core.aws import get_sqs_client
from app.core.config import settings
from app.db.dao.user_dao import UserDAO
from app.db.dao.transaction_dao import TransactionDAO

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

sqs = get_sqs_client()
user_dao = UserDAO()
transaction_dao = TransactionDAO()

QUEUE_NAME = settings.SQS_QUEUE_NAME

def get_queue_url() -> str:
    while True:
        try:
            res = sqs.get_queue_url(QueueName=QUEUE_NAME)
            return res["QueueUrl"]
        except Exception:
            logger.info("Aguardando disponibilidade da fila SQS...")
            time.sleep(2)

def persist_transaction_record(message_body: Dict[str, Any]) -> Dict[str, Any]:
    tx_id = message_body.get("transaction_id") or message_body.get("id") or str(uuid.uuid4())
    user_id = message_body.get("user_id")
    status = message_body.get("status", "APPROVED")
    
    if not user_id:
        raise ValueError(f"user_id ausente na mensagem da transação {tx_id}")

    payment = message_body.get("payment", {})
    card_hash = payment.get("card_hash") or message_body.get("card_hash")
    amount = message_body.get("amount")
    
    device = message_body.get("device", {})
    location = device.get("location", {}) if device else {}
    latitude = location.get("latitude") if location else message_body.get("latitude", 0.0)
    longitude = location.get("longitude") if location else message_body.get("longitude", 0.0)
    timestamp = message_body.get("timestamp")

    user_dao.get_or_create(user_id)

    tx_payload = {
        "transaction_id": tx_id,
        "user_id": user_id,
        "card_hash": card_hash or "N/A",
        "amount": amount,
        "latitude": latitude or 0.0,
        "longitude": longitude or 0.0,
        "status": status,
        "timestamp": timestamp
    }

    saved_tx = transaction_dao.create(tx_payload)
    logger.info(
        f"Transação persistida no PostgreSQL com sucesso [ID: {saved_tx.get('id')}, Status: {status}]"
    )
    return saved_tx

def start_worker():
    queue_url = get_queue_url()
    logger.info(f"Worker de persistência iniciado. Escutando fila SQS: {QUEUE_NAME}")

    while True:
        try:
            response = sqs.receive_message(
                QueueUrl=queue_url,
                MaxNumberOfMessages=5,
                WaitTimeSeconds=5
            )

            messages = response.get("Messages", [])

            for msg in messages:
                receipt_handle = msg["ReceiptHandle"]
                msg_id = msg.get("MessageId")

                try:
                    body = json.loads(msg["Body"])
                    logger.info(f"Processando mensagem SQS [ID: {msg_id}]")
                    persist_transaction_record(body)

                    sqs.delete_message(
                        QueueUrl=queue_url,
                        ReceiptHandle=receipt_handle
                    )
                    logger.info(f"Mensagem SQS [ID: {msg_id}] removida da fila.")

                except Exception as e:
                    logger.error(
                        f"Erro ao persistir mensagem SQS [ID: {msg_id}]: {e}. Mantendo na fila para retentativa."
                    )

        except Exception as e:
            logger.error(f"Erro no ciclo do Worker SQS: {str(e)}")
            time.sleep(2)

if __name__ == "__main__":
    start_worker()
