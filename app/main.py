import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Query, status
from redis.exceptions import RedisError

from app.core.observability import ObservabilityMiddleware, configure_logging
from app.core.redis import close_redis_client
from app.db.connection import DatabasePool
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


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    DatabasePool.close_pool()
    close_redis_client()


app = FastAPI(
    title="Financial Fraud Detection Engine API",
    version="2.0.0",
    description=(
        "Motor antifraude em tempo real com Risk Score (0-100), idempotência na borda, "
        "buffer assíncrono via AWS SQS e auditoria durável no PostgreSQL."
    ),
    lifespan=lifespan,
)

app.add_middleware(ObservabilityMiddleware)


@app.get("/health")
def health_check():
    """Endpoint simples de disponibilidade da API."""
    return {"status": "ok"}


@app.post("/v1/transaction")
def receive_transaction(
    transaction: schemas.TransactionSchema,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> schemas.TransactionResponse:
    """Avalia risco em tempo real (Risk Score 0-100) e enfileira para persistência assíncrona."""
    if idempotency_key:
        cached = IdempotencyService.get(idempotency_key)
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
            if idempotency_key:
                IdempotencyService.save(idempotency_key, response.model_dump(mode="json"))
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
        if idempotency_key:
            IdempotencyService.save(idempotency_key, response.model_dump(mode="json"))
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
def list_user_transactions(
    user_id: uuid.UUID,
    status_filter: schemas.DecisionStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> schemas.PaginatedTransactionsResponse:
    """Lista o histórico paginado de transações de um usuário com filtro opcional por status."""
    query = schemas.UserTransactionsQuery(
        user_id=str(user_id),
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    total, items = transaction_dao.list_by_user(query)
    return schemas.PaginatedTransactionsResponse(
        user_id=query.user_id,
        total=total,
        limit=query.limit,
        offset=query.offset,
        items=[schemas.TransactionDetailResponse(**row) for row in items],
    )


@app.post("/v1/blacklist", status_code=status.HTTP_201_CREATED)
def create_blacklist_entry(
    payload: schemas.BlacklistCreateRequest,
) -> schemas.BlacklistStatusResponse:
    """Adiciona um cartão (por PAN ou HMAC hash) à blacklist preventiva no Redis."""
    try:
        return schemas.BlacklistStatusResponse(**BlacklistService.add(payload))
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
