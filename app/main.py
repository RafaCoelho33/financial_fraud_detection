import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Path, Query, status
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError

from app.core.observability import ObservabilityMiddleware, configure_logging
from app.core.redis import check_redis_connection, close_redis_client
from app.db.connection import DatabasePool, check_db_connection
from app.db.dao.transaction_dao import TransactionDAO
from app.schemas.transaction import (
    BlacklistCreateRequest,
    BlacklistStatusResponse,
    DecisionStatus,
    PaginatedTransactionsResponse,
    TransactionDetailResponse,
    TransactionResponse,
    TransactionSchema,
    TriggeredRuleSchema,
)
from app.services.blacklist import add_to_blacklist, get_blacklist_entry, remove_from_blacklist
from app.services.fraud_detector import evaluate_transaction
from app.services.idempotency import get_idempotent_response, save_idempotent_response
from app.services.sqs import check_sqs_connection, send_transaction_to_queue

configure_logging()
logger = logging.getLogger(__name__)
transaction_dao = TransactionDAO()

_DECISION_MESSAGES: dict[DecisionStatus, str] = {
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


@app.get("/health", tags=["Health"])
def health_check():
    """Verifica conectividade com Redis, SQS e PostgreSQL.

    - 200 healthy: todas as dependências conectadas.
    - 200 degraded: apenas PostgreSQL fora (ingestão Write-Behind via Redis + SQS continua ativa).
    - 503 unhealthy: Redis ou SQS indisponíveis (caminho crítico de ingestão comprometido).
    """
    redis_ok = check_redis_connection()
    sqs_ok = check_sqs_connection()
    db_ok = check_db_connection()

    if redis_ok and sqs_ok and db_ok:
        overall = "healthy"
        http_status = status.HTTP_200_OK
    elif redis_ok and sqs_ok:
        overall = "degraded"
        http_status = status.HTTP_200_OK
    else:
        overall = "unhealthy"
        http_status = status.HTTP_503_SERVICE_UNAVAILABLE

    return JSONResponse(
        status_code=http_status,
        content={
            "status": overall,
            "services": {
                "redis": "connected" if redis_ok else "disconnected",
                "sqs": "connected" if sqs_ok else "disconnected",
                "database": "connected" if db_ok else "disconnected",
            },
        },
    )


@app.post(
    "/v1/transaction",
    response_model=TransactionResponse,
    status_code=status.HTTP_200_OK,
    tags=["Transactions"],
)
def receive_transaction(
    transaction: TransactionSchema,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    """Avalia risco em tempo real (Risk Score 0-100) e enfileira para persistência assíncrona."""
    if idempotency_key:
        cached = get_idempotent_response(idempotency_key)
        if cached is not None:
            return TransactionResponse(**cached)

    try:
        eval_result = evaluate_transaction(transaction)
        triggered_rules = [
            TriggeredRuleSchema(code=hit.code, reason=hit.reason, weight=hit.weight)
            for hit in eval_result.hits
        ]

        if eval_result.blacklisted:
            response = TransactionResponse(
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
                save_idempotent_response(idempotency_key, response.model_dump(mode="json"))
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

        response = TransactionResponse(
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
            save_idempotent_response(idempotency_key, response.model_dump(mode="json"))
        return response
    except Exception as exc:
        logger.exception("Erro interno no processamento da transação")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Erro interno ao processar a transação.",
        ) from exc


@app.get(
    "/v1/transactions/{transaction_id}",
    response_model=TransactionDetailResponse,
    status_code=status.HTTP_200_OK,
    tags=["Transactions"],
)
def get_transaction(transaction_id: uuid.UUID):
    """Consulta uma transação persistida no PostgreSQL com trilha completa de auditoria."""
    record = transaction_dao.get_by_id(str(transaction_id))
    if not record:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Transação não encontrada.",
        )
    return TransactionDetailResponse(**record)


@app.get(
    "/v1/users/{user_id}/transactions",
    response_model=PaginatedTransactionsResponse,
    status_code=status.HTTP_200_OK,
    tags=["Transactions"],
)
def list_user_transactions(
    user_id: uuid.UUID,
    status_filter: DecisionStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    """Lista o histórico paginado de transações de um usuário com filtro opcional por status."""
    total, items = transaction_dao.list_by_user(
        user_id=str(user_id),
        status=status_filter,
        limit=limit,
        offset=offset,
    )
    return PaginatedTransactionsResponse(
        user_id=str(user_id),
        total=total,
        limit=limit,
        offset=offset,
        items=[TransactionDetailResponse(**row) for row in items],
    )


@app.post(
    "/v1/blacklist",
    response_model=BlacklistStatusResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["Blacklist"],
)
def create_blacklist_entry(payload: BlacklistCreateRequest):
    """Adiciona um cartão (por PAN ou HMAC hash) à blacklist preventiva no Redis."""
    try:
        result = add_to_blacklist(
            card_hash=payload.card_hash,
            reason=payload.reason,
            ttl_seconds=payload.ttl_seconds,
        )
        return BlacklistStatusResponse(**result)
    except RedisError as exc:
        logger.error("Erro ao gravar blacklist no Redis: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Serviço de cache antifraude indisponível.",
        ) from exc


@app.get(
    "/v1/blacklist/{card_hash}",
    response_model=BlacklistStatusResponse,
    status_code=status.HTTP_200_OK,
    tags=["Blacklist"],
)
def read_blacklist_entry(card_hash: str = Path(..., min_length=64, max_length=64)):
    """Consulta se um card_hash consta na blacklist preventiva."""
    try:
        result = get_blacklist_entry(card_hash)
        return BlacklistStatusResponse(**result)
    except RedisError as exc:
        logger.error("Erro ao consultar blacklist no Redis: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Serviço de cache antifraude indisponível.",
        ) from exc


@app.delete(
    "/v1/blacklist/{card_hash}",
    status_code=status.HTTP_200_OK,
    tags=["Blacklist"],
)
def delete_blacklist_entry(card_hash: str = Path(..., min_length=64, max_length=64)):
    """Remove um card_hash da blacklist preventiva."""
    try:
        removed = remove_from_blacklist(card_hash)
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
