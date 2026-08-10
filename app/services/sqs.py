import os
import json
import boto3

AWS_ENDPOINT_URL = os.getenv("AWS_ENDPOINT_URL", "http://localstack:4566")
AWS_REGION = os.getenv("AWS_DEFAULT_REGION", "us-east-1")

sqs_client = boto3.client(
    "sqs",
    endpoint_url=AWS_ENDPOINT_URL,
    region_name=AWS_REGION,
    aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID", "test"),
    aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY", "test"),
)


QUEUE_NAME = "financial-transactions-queue"

def get_or_create_queue() -> str:
    """Garante que a fila existe e retorna a sua URL."""
    response = sqs_client.create_queue(QueueName=QUEUE_NAME)
    return response["QueueUrl"]

def send_transaction_to_queue(transaction_data: dict) -> str:
    """Publica os dados da transação como JSON na fila do SQS."""
    queue_url = get_or_create_queue()
    
    print(">>> Tentando enviar para o SQS")
    
    response = sqs_client.send_message(
        QueueUrl=queue_url,
        MessageBody=json.dumps(transaction_data, default=str) 
    )
    
    return response.get("MessageId")