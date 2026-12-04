import json
import logging
import signal
import threading
from typing import Any

from pydantic import ValidationError

from app.core.aws import get_sqs_client
from app.core.config import settings
from app.core.observability import configure_logging, correlation_id_ctx
from app.db.connection import DatabasePool
from app.db.dao.transaction_dao import TransactionDAO
from app.schemas.transaction import TransactionQueueMessage
from app.services.sqs import get_queue_url

configure_logging()
logger = logging.getLogger(__name__)

transaction_dao = TransactionDAO()

MAX_BATCH_SIZE = 10
LONG_POLL_SECONDS = 5


def _extract_correlation_id(msg: dict[str, Any]) -> str:
    attrs = msg.get("MessageAttributes") or {}
    corr_attr = attrs.get("correlation_id") or {}
    return corr_attr.get("StringValue") or "-"


def wait_for_queue_url(queue_name: str, stop_event: threading.Event) -> str | None:
    """Aguarda a fila SQS ficar disponível respeitando sinais de encerramento."""
    while not stop_event.is_set():
        try:
            get_queue_url.cache_clear()
            return get_queue_url(queue_name=queue_name, allow_create=False)
        except Exception:
            logger.info("Aguardando disponibilidade da fila SQS '%s'...", queue_name)
            stop_event.wait(2.0)
    return None


def persist_transaction_record(message_body: dict[str, Any]) -> dict[str, Any]:
    """Valida e persiste uma única mensagem de transação atomicamente (CTE)."""
    tx = TransactionQueueMessage.model_validate(message_body)
    saved_tx = transaction_dao.create(tx)
    logger.info(
        "Transação persistida no PostgreSQL",
        extra={
            "transaction_id": saved_tx.get("id"),
            "status": tx.status,
            "risk_score": tx.risk_score,
            "duplicate": bool(saved_tx.get("duplicate", False)),
        },
    )
    return saved_tx


def _mark_poison_pill(
    sqs_client: Any, queue_url: str, msg: dict[str, Any], error: Exception
) -> None:
    """Acelera o envio de mensagens malformadas para a DLQ sem esperar visibility timeout."""
    msg_id = msg.get("MessageId")
    logger.error(
        "Mensagem malformada (poison pill) — erro permanente: %s",
        error,
        extra={"sqs_message_id": msg_id, "error_type": type(error).__name__},
    )
    try:
        sqs_client.change_message_visibility(
            QueueUrl=queue_url,
            ReceiptHandle=msg["ReceiptHandle"],
            VisibilityTimeout=0,
        )
    except Exception as exc:
        logger.warning("Não foi possível ajustar visibility timeout (msg=%s): %s", msg_id, exc)


def process_message_batch(
    sqs_client: Any,
    queue_url: str,
    messages: list[dict[str, Any]],
) -> dict[str, int]:
    """Valida lote SQS, persiste registros válidos em 1 transação SQL e deleta em batch."""
    valid_records: list[TransactionQueueMessage] = []
    valid_entries: list[dict[str, str]] = []
    poison_count = 0

    for idx, msg in enumerate(messages):
        corr_id = _extract_correlation_id(msg)
        token = correlation_id_ctx.set(corr_id)
        try:
            body = json.loads(msg["Body"])
            tx = TransactionQueueMessage.model_validate(body)
            valid_records.append(tx)
            valid_entries.append({"Id": str(idx), "ReceiptHandle": msg["ReceiptHandle"]})
            logger.info(
                "Mensagem SQS validada para persistência em lote",
                extra={
                    "sqs_message_id": msg.get("MessageId"),
                    "transaction_id": tx.transaction_id,
                    "status": tx.status,
                    "risk_score": tx.risk_score,
                },
            )
        except (json.JSONDecodeError, ValidationError, KeyError, TypeError) as exc:
            poison_count += 1
            _mark_poison_pill(sqs_client, queue_url, msg, exc)
        finally:
            correlation_id_ctx.reset(token)

    persisted_count = 0
    if valid_records:
        try:
            persisted_count = transaction_dao.create_batch(valid_records)
            delete_resp = sqs_client.delete_message_batch(
                QueueUrl=queue_url,
                Entries=valid_entries,
            )
            failed_deletes = delete_resp.get("Failed", [])
            if failed_deletes:
                logger.warning("Falha parcial ao deletar mensagens do SQS: %s", failed_deletes)

            logger.info(
                "Lote persistido no PostgreSQL e confirmado no SQS",
                extra={"batch_size": persisted_count},
            )
        except Exception as exc:
            logger.error(
                "Erro transitório ao persistir lote no PostgreSQL (%d msgs mantidas na fila): %s",
                len(valid_records),
                exc,
            )
            return {"persisted": 0, "poison": poison_count, "transient_errors": len(valid_records)}

    return {"persisted": persisted_count, "poison": poison_count, "transient_errors": 0}


def start_worker() -> None:
    """Consome mensagens SQS em lote até receber SIGINT/SIGTERM."""
    stop_event = threading.Event()

    def _handle_stop(signum, _frame):
        logger.info("Sinal %s recebido. Encerrando worker com segurança...", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)

    sqs_client = get_sqs_client()
    queue_name = settings.SQS_QUEUE_NAME
    queue_url = wait_for_queue_url(queue_name, stop_event)
    if not queue_url:
        logger.info("Worker interrompido antes de conectar à fila SQS.")
        return

    logger.info("Worker de persistência em lote iniciado. Escutando fila SQS: %s", queue_name)

    try:
        while not stop_event.is_set():
            try:
                response = sqs_client.receive_message(
                    QueueUrl=queue_url,
                    MaxNumberOfMessages=MAX_BATCH_SIZE,
                    WaitTimeSeconds=LONG_POLL_SECONDS,
                    MessageAttributeNames=["All"],
                )
                messages = response.get("Messages", [])
                if messages:
                    result = process_message_batch(sqs_client, queue_url, messages)
                    if result["transient_errors"] > 0:
                        stop_event.wait(1.0)
            except Exception as exc:
                logger.error("Erro no ciclo do Worker SQS: %s", exc)
                stop_event.wait(2.0)
    finally:
        DatabasePool.close_pool()


if __name__ == "__main__":
    start_worker()
