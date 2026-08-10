import os
import json
import time
import boto3
import redis

# Configurações de ambiente
AWS_ENDPOINT_URL = os.getenv("AWS_ENDPOINT_URL", "http://localstack:4566")
AWS_REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", 6379))

sqs = boto3.client(
    "sqs",
    endpoint_url=AWS_ENDPOINT_URL,
    region_name=AWS_REGION,
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "test"),
    aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "test"),
)

redis_client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=0, decode_responses=True)

QUEUE_NAME = "financial-transactions-queue"

def get_queue_url() -> str:
    """Garante que a fila existe e obtém a URL."""
    while True:
        try:
            res = sqs.get_queue_url(QueueName=QUEUE_NAME)
            return res["QueueUrl"]
        except Exception:
            print("⏳ A aguardar que a fila SQS esteja disponível...")
            time.sleep(2)

def process_transaction(transaction: dict):
    card_number = transaction.get("card_number")
    amount = transaction.get("amount")
    
    redis_key = f"tx_count:{card_number}"
    current_count = redis_client.incr(redis_key)
    
    #TODO Card number not being pulled
    
    if current_count == 1:
        redis_client.expire(redis_key, 60)
        
    print(f"💳 Cartão {card_number} | Valor: R$ {amount} | Transações no último min: {current_count}")
    
    if current_count > 3:
        print(f"🚨 [ALERTA DE FRAUDE] O cartão {card_number} ultrapassou o limite de frequência!")
    else:
        print(f"✅ Transação {transaction.get('transaction_id', 'N/A')} APROVADA.")

def start_worker():
    """Loop infinito que consome as mensagens da fila SQS."""
    queue_url = get_queue_url()
    print(f"🚀 Worker iniciado! A escutar a fila: {QUEUE_NAME}...\n")
    
    while True:
        print("💓 Worker vivo: A procurar novas mensagens no SQS...")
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
                
                print(f"📩 Nova mensagem recebida da fila [ID: {msg['MessageId']}]")
                process_transaction(body)
                
                sqs.delete_message(
                    QueueUrl=queue_url,
                    ReceiptHandle=receipt_handle
                )
                print("🗑️ Mensagem removida da fila com sucesso.\n")
                
        except Exception as e:
            print(f"❌ Erro no processamento do Worker: {str(e)}")
            time.sleep(2)

if __name__ == "__main__":
    start_worker()