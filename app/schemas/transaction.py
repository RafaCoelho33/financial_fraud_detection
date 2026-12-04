import hashlib
import hmac
import uuid
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import (
    BaseModel,
    Field,
    IPvAnyAddress,
    ValidationInfo,
    field_validator,
    model_validator,
)

from app.core.config import settings

DecisionStatus = Literal["APPROVED", "REVIEW", "REJECTED"]


def hash_card_number(raw_card_number: str) -> tuple[str, str]:
    """Valida, mascara (****1234) e gera HMAC-SHA256 do PAN usando pepper secreto."""
    clean_number = raw_card_number.replace(" ", "").replace("-", "")
    if clean_number.startswith("*") or not clean_number.isdigit() or len(clean_number) < 4:
        raise ValueError("Número do cartão inválido.")

    card_hash = hmac.new(
        settings.CARD_HASH_PEPPER.encode("utf-8"),
        clean_number.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    masked = f"****{clean_number[-4:]}"
    return masked, card_hash


class MerchantSchema(BaseModel):
    id: str = Field(..., min_length=1, max_length=100)
    category_code: int = Field(..., ge=0, le=9999)


class LocationSchema(BaseModel):
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    city: str = Field(..., min_length=1, max_length=120)
    country: str = Field(..., min_length=2, max_length=3)


class DeviceSchema(BaseModel):
    ip_address: IPvAnyAddress
    device_id: str = Field(..., min_length=1, max_length=128)
    location: LocationSchema


class PaymentSchema(BaseModel):
    method: str = Field(..., description="Método de pagamento (ex: credit_card, debit_card)")
    card_number: str | None = Field(None, description="Número bruto recebido (será mascarado)")
    card_hash: str | None = Field(None, description="HMAC-SHA256 gerado para o cartão")

    @model_validator(mode="after")
    def process_card_security(self) -> "PaymentSchema":
        if self.card_number and not self.card_hash:
            masked, digest = hash_card_number(self.card_number)
            self.card_number = masked
            self.card_hash = digest

        if not self.card_hash:
            raise ValueError("É necessário informar card_number ou card_hash.")

        return self


class TransactionSchema(BaseModel):
    transaction_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    user_id: str
    amount: Decimal = Field(
        ...,
        gt=Decimal("0"),
        max_digits=12,
        decimal_places=2,
        description="Valor monetário positivo com até 2 casas decimais",
    )
    currency: str = Field("BRL", pattern=r"^[A-Z]{3}$")
    timestamp: datetime
    merchant: MerchantSchema
    payment: PaymentSchema
    device: DeviceSchema

    @field_validator("amount", mode="before")
    @classmethod
    def coerce_amount_decimal(cls, value: Any) -> Any:
        if isinstance(value, float):
            try:
                return Decimal(str(value))
            except InvalidOperation as exc:
                raise ValueError("Valor monetário inválido.") from exc
        return value

    @field_validator("user_id", "transaction_id", mode="before")
    @classmethod
    def validate_uuid_fields(cls, value: Any, info: ValidationInfo) -> str:
        if value is None and info.field_name == "transaction_id":
            return str(uuid.uuid4())
        try:
            return str(uuid.UUID(str(value)))
        except (ValueError, AttributeError) as exc:
            raise ValueError(f"Campo '{info.field_name}' deve ser um UUID válido.") from exc


class TriggeredRuleSchema(BaseModel):
    code: str
    reason: str
    weight: int = Field(..., ge=0, le=100)


class TransactionResponse(BaseModel):
    transaction_id: str
    status: DecisionStatus
    is_valid: bool
    risk_score: int = Field(..., ge=0, le=100)
    message: str
    reasons: list[str] = Field(default_factory=list)
    triggered_rules: list[TriggeredRuleSchema] = Field(default_factory=list)
    queue_message_id: str | None = None
    idempotent_replay: bool = False


class TransactionQueueMessage(TransactionSchema):
    status: DecisionStatus = "APPROVED"
    is_valid: bool = True
    risk_score: int = Field(0, ge=0, le=100)
    reasons: list[str] = Field(default_factory=list)

    def to_record(self) -> "TransactionDetailResponse":
        """Converte a mensagem da fila no modelo plano persistido na tabela transactions."""
        return TransactionDetailResponse(
            id=self.transaction_id,
            user_id=self.user_id,
            card_hash=self.payment.card_hash or "",
            amount=self.amount,
            currency=self.currency,
            latitude=self.device.location.latitude,
            longitude=self.device.location.longitude,
            status=self.status,
            risk_score=self.risk_score,
            reasons=self.reasons,
            merchant_id=self.merchant.id,
            merchant_category_code=self.merchant.category_code,
            device_id=self.device.device_id,
            metadata={
                "payment_method": self.payment.method,
                "card_masked": self.payment.card_number,
                "ip_address": str(self.device.ip_address),
                "city": self.device.location.city,
                "country": self.device.location.country,
            },
            timestamp=self.timestamp,
        )


class TransactionDetailResponse(BaseModel):
    id: str
    user_id: str
    card_hash: str
    amount: Decimal
    currency: str = "BRL"
    latitude: float
    longitude: float
    status: DecisionStatus = "APPROVED"
    risk_score: int = 0
    reasons: list[str] = Field(default_factory=list)
    merchant_id: str | None = None
    merchant_category_code: int | None = None
    device_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class UserTransactionsQuery(BaseModel):
    user_id: str
    status: DecisionStatus | None = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


class PaginatedTransactionsResponse(BaseModel):
    user_id: str
    total: int
    limit: int
    offset: int
    items: list[TransactionDetailResponse]


class BlacklistCreateRequest(BaseModel):
    card_number: str | None = Field(None, description="PAN bruto (será convertido via HMAC-SHA256)")
    card_hash: str | None = Field(None, min_length=64, max_length=64)
    reason: str = Field("Bloqueio preventivo manual", min_length=3, max_length=255)
    ttl_seconds: int | None = Field(None, ge=60, description="TTL opcional em segundos")

    @model_validator(mode="after")
    def resolve_card_hash(self) -> "BlacklistCreateRequest":
        if self.card_number and not self.card_hash:
            masked, digest = hash_card_number(self.card_number)
            self.card_number = masked
            self.card_hash = digest
        if not self.card_hash:
            raise ValueError("Informe card_number ou card_hash.")
        return self


class BlacklistStatusResponse(BaseModel):
    card_hash: str
    blacklisted: bool
    reason: str | None = None
    created_at: str | None = None
    ttl_seconds: int | None = None
