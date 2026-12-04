import argparse
import json

from botocore.exceptions import ClientError

from app.core.aws import get_sqs_client
from app.core.config import settings


def peek_queue(use_dlq: bool = False) -> None:
    sqs = get_sqs_client()
    queue_name = f"{settings.SQS_QUEUE_NAME}-dlq" if use_dlq else settings.SQS_QUEUE_NAME

    try:
        response_url = sqs.get_queue_url(QueueName=queue_name)
        queue_url = response_url["QueueUrl"].replace("http://localstack:", "http://localhost:")

        attrs = sqs.get_queue_attributes(
            QueueUrl=queue_url,
            AttributeNames=[
                "ApproximateNumberOfMessages",
                "ApproximateNumberOfMessagesNotVisible",
            ],
        )["Attributes"]

        visible = attrs.get("ApproximateNumberOfMessages", "0")
        not_visible = attrs.get("ApproximateNumberOfMessagesNotVisible", "0")

        print(f"Estado da fila SQS '{queue_name}':")
        print(f"   • Mensagens disponíveis para leitura: {visible}")
        print(f"   • Mensagens invisíveis (em tempo de espera): {not_visible}\n")

        response = sqs.receive_message(
            QueueUrl=queue_url,
            MaxNumberOfMessages=10,
            VisibilityTimeout=0,
            WaitTimeSeconds=2,
            MessageAttributeNames=["All"],
        )
        messages = response.get("Messages", [])

        if not messages:
            if int(not_visible) > 0:
                print("Mensagem na fila, porém invisível no momento (Visibility Timeout ativo).")
            else:
                print("Nenhuma mensagem encontrada na fila.")
            return

        print(f"{len(messages)} mensagem(ns) capturada(s):\n")
        for msg in messages:
            print(f"ID do SQS: {msg['MessageId']}")
            if msg.get("MessageAttributes"):
                print(f"Attributes: {msg['MessageAttributes']}")
            print("Conteúdo da Transação:")
            try:
                print(json.dumps(json.loads(msg["Body"]), indent=2, ensure_ascii=False))
            except ValueError:
                print(msg["Body"])
            print("-" * 45)
    except ClientError as exc:
        if exc.response["Error"]["Code"] == "AWS.SimpleQueueService.NonExistentQueue":
            print(f"A fila '{queue_name}' ainda não foi criada no LocalStack.")
        else:
            raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Inspeciona mensagens na fila SQS ou DLQ.")
    parser.add_argument("--dlq", action="store_true", help="Inspeciona a Dead Letter Queue (DLQ)")
    args = parser.parse_args()
    peek_queue(use_dlq=args.dlq)
