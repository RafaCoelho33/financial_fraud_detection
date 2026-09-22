import logging
from fastapi import FastAPI, HTTPException, status
from pydantic import ValidationError
from app.schemas.transaction import TransactionSchema
from app.services.sqs import send_transaction_to_queue
from app.db.connection import check_db_connection

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Fraud Detection Ingestion API",
    version="1.0.0",
    description="API Serverless para ingestão e análise de transações financeiras"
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

@app.post("/v1/transaction", status_code=status.HTTP_202_ACCEPTED)
def receive_transaction(body: dict):
    try:
        transaction = TransactionSchema(**body)
        message_id = send_transaction_to_queue(transaction.model_dump(mode='json'))
        
        logger.info(f"Transação recebida com sucesso: {message_id} - Usuário: {transaction.user_id}")
        
        return {
            "message": "Transação recebida e enviada para análise.",
            "message_id": message_id,
            "status": "PROCESSING"
        }
        
    except ValidationError as e:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=e.errors()
        )
        
    except Exception as e:
        logger.error(f"Erro no processamento da transação: {e}")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Erro ao processar a transação: {str(e)}"
        )