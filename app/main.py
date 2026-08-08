from fastapi import FastAPI, HTTPException, status
from pydantic import ValidationError
from .schemas.transaction import TransactionSchema
from .services.sqs import send_transaction_to_queue

app = FastAPI(
    title="Fraud Detection Ingestion API",
    version="1.0.0",
    description="API de alta vazão para ingestão e análise de transações financeiras"
)

@app.get("/health", status_code=status.HTTP_200_OK)
def health_check():
    return {"status": "healthy"}


@app.post("/v1/transaction", status_code=status.HTTP_202_ACCEPTED)
async def receive_transaction(body: dict):
    try:
        transaction = TransactionSchema(**body)
        message_id = send_transaction_to_queue(transaction.model_dump(mode='json'))
        
        print(f"Transação recebida com sucesso: {message_id} - Usuário: {transaction.user_id}")
        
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
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Erro ao processar a transação: {str(e)}"
        )
        
    
@app.get("/test")
def test():
    return {"message": "Testando successful"}