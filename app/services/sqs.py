import json
import logging
from typing import Optional
from app.core.aws import get_sqs_client
from app.core.config import settings

logger = logging.getLogger(__name__)

_cached_queue_url: Optional[str] = None

def get_or_create_queue() -> str:
    """Obtém a URL da fila SQS e armazena em cache global (Warm Starts no Lambda)."""
    global _cached_queue_url
    if _cached_queue_url:
        return _cached_queue_url
        
    sqs_client = get_sqs_client()
    queue_name = settings.SQS_QUEUE_NAME
    
    try:
        response = sqs_client.get_queue_url(QueueName=queue_name)
        _cached_queue_url = response["QueueUrl"]
    except Exception:
        logger.info(f"Criando fila SQS '{queue_name}'...")
        response = sqs_client.create_queue(QueueName=queue_name)
        _cached_queue_url = response["QueueUrl"]
        
    return _cached_queue_url

def send_transaction_to_queue(transaction_data: dict) -> str:
    """Publica os dados da transação como JSON na fila do SQS de forma síncrona."""
    sqs_client = get_sqs_client()
    queue_url = get_or_create_queue()
    
    logger.info("Enviando transação para a fila SQS...")
    
    response = sqs_client.send_message(
        QueueUrl=queue_url,
        MessageBody=json.dumps(transaction_data, default=str)
    )
    
    return response.get("MessageId")