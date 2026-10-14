import logging
from fastapi import FastAPI, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.schemas.transaction import TransactionSchema
from app.services.fraud_detector import evaluate_transaction
from app.services.sqs import send_transaction_to_queue
from app.db.connection import check_db_connection

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Fraud Detection Ingestion API",
    version="1.0.0",
    description="API para análise imediata em cache e ingestão assíncrona de transações financeiras"
)

@app.get("/health", status_code=status.HTTP_200_OK)
def health_check():
    db_healthy = check_db_connection()
    return {
        "status": "healthy" if db_healthy else "degraded",
        "services": {
            "database": "connected" if db_healthy else "disconnected"
        }
    }

@app.post("/v1/transaction")
def receive_transaction(body: dict):
    try:
        transaction = TransactionSchema(**body)
        eval_result = evaluate_transaction(transaction)

        tx_payload = transaction.model_dump(mode="json")
        tx_payload["status"] = eval_result["status"]
        tx_payload["is_valid"] = eval_result["is_valid"]
        tx_payload["reasons"] = eval_result["reasons"]

        message_id = send_transaction_to_queue(tx_payload)
        logger.info(
            f"Transação {transaction.transaction_id} enfileirada no SQS (ID: {message_id}) com status {eval_result['status']}"
        )

        if eval_result["is_valid"]:
            return {
                "transaction_id": transaction.transaction_id,
                "status": "APPROVED",
                "is_valid": True,
                "message": "Transação validada e aprovada com sucesso.",
                "queue_message_id": message_id
            }
        else:
            return JSONResponse(
                status_code=status.HTTP_400_BAD_REQUEST,
                content={
                    "transaction_id": transaction.transaction_id,
                    "status": "REJECTED",
                    "is_valid": False,
                    "message": "Transação rejeitada por suspeita de fraude.",
                    "reasons": eval_result["reasons"],
                    "queue_message_id": message_id
                }
            )

    except ValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=e.errors()
        )
    except Exception as e:
        logger.error(f"Erro no processamento da transação: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro interno ao processar a transação: {str(e)}"
        )