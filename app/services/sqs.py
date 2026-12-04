import json
import logging
from functools import lru_cache

from app.core.aws import get_sqs_client
from app.core.config import settings
from app.core.observability import correlation_id_ctx

logger = logging.getLogger(__name__)


@lru_cache(maxsize=4)
def get_queue_url(queue_name: str | None = None) -> str:
    """Resolve e cacheia a URL da fila SQS já provisionada via Terraform."""
    sqs_client = get_sqs_client()
    resolved_name = queue_name or settings.SQS_QUEUE_NAME
    return sqs_client.get_queue_url(QueueName=resolved_name)["QueueUrl"]


def send_transaction_to_queue(
    transaction_data: dict,
    correlation_id: str | None = None,
) -> str:
    """Publica transação na fila SQS propagando correlation_id em MessageAttributes."""
    sqs_client = get_sqs_client()
    queue_url = get_queue_url()
    corr_id = correlation_id or correlation_id_ctx.get()

    send_kwargs: dict = {
        "QueueUrl": queue_url,
        "MessageBody": json.dumps(transaction_data, default=str),
    }
    if corr_id and corr_id != "-":
        send_kwargs["MessageAttributes"] = {
            "correlation_id": {"DataType": "String", "StringValue": corr_id}
        }

    response = sqs_client.send_message(**send_kwargs)
    return response.get("MessageId")
