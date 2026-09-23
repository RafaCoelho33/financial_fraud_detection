import boto3
import json
from botocore.exceptions import ClientError

sqs = boto3.client(
    "sqs",
    endpoint_url="http://localhost:4566",
    region_name="us-east-1",
    aws_access_key_id="test",
    aws_secret_access_key="test",
)

QUEUE_NAME = "financial-transactions-queue"

try:
    # 1. Obtém a URL da fila e corrige a resolução para a máquina local
    response_url = sqs.get_queue_url(QueueName=QUEUE_NAME)
    queue_url = response_url["QueueUrl"].replace("http://localstack:", "http://localhost:")
    
    # 2. Inspeciona o total de mensagens (Disponíveis vs Invisíveis)
    attrs = sqs.get_queue_attributes(
        QueueUrl=queue_url,
        AttributeNames=["ApproximateNumberOfMessages", "ApproximateNumberOfMessagesNotVisible"]
    )["Attributes"]
    
    visible = attrs.get("ApproximateNumberOfMessages", "0")
    not_visible = attrs.get("ApproximateNumberOfMessagesNotVisible", "0")
    
    print("Estado do SQS no LocalStack:")
    print(f"   • Mensagens disponíveis para leitura: {visible}")
    print(f"   • Mensagens invisíveis (em tempo de espera): {not_visible}\n")

    # 3. Lê usando Long Polling (WaitTimeSeconds=5 força a varredura completa)
    response = sqs.receive_message(
        QueueUrl=queue_url,
        MaxNumberOfMessages=10,
        VisibilityTimeout=0,  # Não esconde a mensagem após ler
        WaitTimeSeconds=5     # Aguarda até 5 segundos para garantir a busca
    )

    messages = response.get("Messages", [])

    if not messages:
        if int(not_visible) > 0:
            print("Mensagem na fila, porém invisível no momento (Visibility Timeout ativo).")
            print("   Aguarde 30 segundos até o Visibility Timeout expirar e rode o script novamente.")
        else:
            print("Nenhuma mensagem encontrada na fila.")
    else:
        print(f"{len(messages)} mensagem(ns) capturada(s):\n")
        for msg in messages:
            print(f"ID do SQS: {msg['MessageId']}")
            body = json.loads(msg['Body'])
            print("Conteúdo da Transação:")
            print(json.dumps(body, indent=2))
            print("-" * 45)

except ClientError as e:
    if e.response["Error"]["Code"] == "AWS.SimpleQueueService.NonExistentQueue":
        print(f"A fila '{QUEUE_NAME}' ainda não foi criada no LocalStack.")
    else:
        raise e