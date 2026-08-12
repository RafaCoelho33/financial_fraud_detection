from app.core.aws import get_sqs_client
from app.core.config import settings
import json
import time
import logging
import redis

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

sqs = get_sqs_client()
redis_client = redis.Redis(
    host=settings.REDIS_HOST,
    port=settings.REDIS_PORT,
    db=0,
    decode_responses=True
)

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

def process_transaction(transaction: dict):
    payment = transaction.get("payment", {})
    card_number = payment.get("card_number", "N/A")
    card_hash = payment.get("card_hash")
    amount = transaction.get("amount")
    
    # Usa card_hash para identificar o cartão no Redis
    tracking_identifier = card_hash or card_number
    redis_key = f"tx_count:{tracking_identifier}"
    current_count = redis_client.incr(redis_key)
    
    if current_count == 1:
        redis_client.expire(redis_key, 60)
        
    logger.info(f"💳 Cartão {card_number} | Valor: R$ {amount} | Transações no último min: {current_count}")
    
    if current_count > 3:
        logger.warning(f"🚨 [ALERTA DE FRAUDE] O cartão {card_number} ultrapassou o limite de frequência!")
    else:
        logger.info(f"✅ Transação {transaction.get('transaction_id', 'N/A')} APROVADA.")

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