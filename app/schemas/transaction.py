from pydantic import BaseModel, Field, IPvAnyAddress, model_validator
from datetime import datetime
from typing import Optional
import hashlib

class MerchantSchema(BaseModel):
    id: str
    category_code: int
    
class LocationSchema(BaseModel):
    latitude: float
    longitude: float
    city: str
    country: str
    
class DeviceSchema(BaseModel):
    ip_address: IPvAnyAddress
    device_id: str
    location: LocationSchema
    
class PaymentSchema(BaseModel):
    method: str = Field(..., description="Método: credit_card, debit_card, pix, etc.")
    card_number: Optional[str] = Field(None, description="Número bruto recebido (será limpo)")
    card_hash: Optional[str] = Field(None, description="Hash SHA-256 gerada para o cartão")

    @model_validator(mode="after")
    def process_card_security(self) -> "PaymentSchema":
        if self.card_number:
            clean_number = self.card_number.replace(" ", "").replace("-", "")
            self.card_hash = hashlib.sha256(clean_number.encode("utf-8")).hexdigest()
            
            self.card_number = f"****{clean_number[-4:]}"
            
        return self

class TransactionSchema(BaseModel):
    transaction_id: str
    user_id: str
    amount: float = Field(..., gt=0.0, description="O valor deve ser maior que zero")
    currency: str = "BRL"
    timestamp: datetime
    merchant: MerchantSchema
    payment: PaymentSchema
    device: DeviceSchema