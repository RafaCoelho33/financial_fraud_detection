import json
import logging
import uuid

from fastapi import FastAPI, HTTPException, status
from pydantic import ValidationError
from redis.exceptions import RedisError

from app.core.observability import ObservabilityMiddleware, configure_logging
from app.db.dao.transaction_dao import TransactionDAO
from app.schemas import transaction as schemas
from app.services.blacklist import BlacklistService
from app.services.fraud_detector import evaluate_transaction
from app.services.idempotency import IdempotencyService
from app.services.sqs import send_transaction_to_queue

configure_logging()
logger = logging.getLogger(__name__)
transaction_dao = TransactionDAO()

_DECISION_MESSAGES: dict[schemas.DecisionStatus, str] = {
    "APPROVED": "Transação validada e aprovada com sucesso.",
    "REVIEW": "Transação encaminhada para revisão manual de risco.",
    "REJECTED": "Transação rejeitada por suspeita de fraude.",
}


app = FastAPI(
    title="Financial Fraud Detection Engine API",
    version="2.0.0",
    description=(
        "Motor antifraude em tempo real com Risk Score (0-100), idempotência na borda, "
        "buffer assíncrono via AWS SQS e auditoria durável no PostgreSQL."
    ),
)

app.add_middleware(ObservabilityMiddleware)


@app.get("/health")
def health_check():
    """Endpoint simples de disponibilidade da API."""
    return {"status": "ok"}


@app.post("/v1/transaction")
def receive_transaction(payload: dict) -> schemas.TransactionResponse:
    """Avalia risco em tempo real (Risk Score 0-100) e enfileira para persistência assíncrona."""
    try:
        transaction = schemas.TransactionSchema.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=json.loads(exc.json()),
        ) from exc

    cached = IdempotencyService.get(transaction.transaction_id)
    if cached is not None:
        return schemas.TransactionResponse(**cached)

    try:
        eval_result = evaluate_transaction(transaction)
        triggered_rules = [
            schemas.TriggeredRuleSchema(code=hit.code, reason=hit.reason, weight=hit.weight)
            for hit in eval_result.hits
        ]

        if eval_result.blacklisted:
            response = schemas.TransactionResponse(
                transaction_id=transaction.transaction_id,
                status="REJECTED",
                is_valid=False,
                risk_score=eval_result.risk_score,
                message="Transação rejeitada por bloqueio preventivo (blacklist).",
                reasons=eval_result.reasons,
                triggered_rules=triggered_rules,
                queue_message_id=None,
            )
            IdempotencyService.save(transaction.transaction_id, response.model_dump(mode="json"))
            return response

        tx_payload = {
            **transaction.model_dump(mode="json"),
            "status": eval_result.status,
            "is_valid": eval_result.is_valid,
            "risk_score": eval_result.risk_score,
            "reasons": eval_result.reasons,
        }

        message_id = send_transaction_to_queue(tx_payload)
        logger.info(
            "Transação enfileirada no SQS",
            extra={
                "transaction_id": transaction.transaction_id,
                "sqs_message_id": message_id,
                "status": eval_result.status,
                "risk_score": eval_result.risk_score,
            },
        )

        response = schemas.TransactionResponse(
            transaction_id=transaction.transaction_id,
            status=eval_result.status,
            is_valid=eval_result.is_valid,
            risk_score=eval_result.risk_score,
            message=_DECISION_MESSAGES[eval_result.status],
            reasons=eval_result.reasons,
            triggered_rules=triggered_rules,
            queue_message_id=message_id,
        )
        IdempotencyService.save(transaction.transaction_id, response.model_dump(mode="json"))
        return response
    except Exception as exc:
        logger.exception("Erro interno no processamento da transação")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Erro interno ao processar a transação.",
        ) from exc


@app.get("/v1/transactions/{transaction_id}")
def get_transaction(transaction_id: uuid.UUID) -> schemas.TransactionDetailResponse:
    """Consulta uma transação persistida no PostgreSQL com trilha completa de auditoria."""
    record = transaction_dao.get_by_id(str(transaction_id))
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transação não encontrada.",
        )
    return schemas.TransactionDetailResponse(**record)


@app.get("/v1/users/{user_id}/transactions")
def list_user_transactions(user_id: uuid.UUID) -> list[schemas.TransactionDetailResponse]:
    """Lista o histórico de transações de um usuário."""
    items = transaction_dao.list_by_user(str(user_id))
    return [schemas.TransactionDetailResponse(**row) for row in items]


@app.post("/v1/blacklist", status_code=status.HTTP_201_CREATED)
def create_blacklist_entry(payload: dict) -> schemas.BlacklistStatusResponse:
    """Adiciona um cartão (por PAN ou HMAC hash) à blacklist preventiva no Redis."""
    try:
        request_data = schemas.BlacklistCreateRequest.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=json.loads(exc.json()),
        ) from exc

    try:
        return schemas.BlacklistStatusResponse(**BlacklistService.add(request_data))
    except RedisError as exc:
        logger.error("Erro ao gravar blacklist no Redis: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Serviço de cache antifraude indisponível.",
        ) from exc


@app.get("/v1/blacklist/{card_hash}")
def read_blacklist_entry(card_hash: str) -> schemas.BlacklistStatusResponse:
    """Consulta se um card_hash consta na blacklist preventiva."""
    BlacklistService.validate_hash(card_hash)
    try:
        return schemas.BlacklistStatusResponse(**BlacklistService.get(card_hash))
    except RedisError as exc:
        logger.error("Erro ao consultar blacklist no Redis: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Serviço de cache antifraude indisponível.",
        ) from exc


@app.delete("/v1/blacklist/{card_hash}")
def delete_blacklist_entry(card_hash: str):
    """Remove um card_hash da blacklist preventiva."""
    BlacklistService.validate_hash(card_hash)
    try:
        removed = BlacklistService.remove(card_hash)
    except RedisError as exc:
        logger.error("Erro ao remover blacklist no Redis: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Serviço de cache antifraude indisponível.",
        ) from exc

    if not removed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Cartão não encontrado na blacklist.",
        )
    return {"card_hash": card_hash, "removed": True}
