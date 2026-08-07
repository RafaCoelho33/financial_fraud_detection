from pydantic import BaseModel, Field, IPvAnyAddress
from datetime import datetime
from typing import Optional
from schemas.transaction import TransactionSchema

class DeviceSchema(BaseModel):
    ip_address: IPvAnyAddress
    device_id: str
    latitude: float
    longitude: float

class MerchantSchema(BaseModel):
    id: str
    category_code: int

class TransactionSchema(BaseModel):
    transaction_id: str
    user_id: str
    amount: float = Field(..., gt=0.0, description="O valor deve ser maior que zero")
    currency: str = "BRL"
    timestamp: datetime
    merchant: MerchantSchema
    device: DeviceSchema