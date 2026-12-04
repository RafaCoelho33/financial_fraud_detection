from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    ENVIRONMENT: str = "dev"
    LOG_FORMAT: str = "json"
    LOG_LEVEL: str = "INFO"

    # Chave secreta (pepper) usada no HMAC-SHA256 dos cartoes.
    # Em producao deve vir de um cofre de segredos (ex.: AWS Secrets Manager).
    CARD_HASH_PEPPER: str = "dev-local-pepper-change-in-prod"

    AWS_DEFAULT_REGION: str = "us-east-1"
    AWS_ENDPOINT_URL: str | None = "http://localhost:4566"
    AWS_ACCESS_KEY_ID: str | None = "test"
    AWS_SECRET_ACCESS_KEY: str | None = "test"
    SQS_QUEUE_NAME: str = "financial-transactions-queue"

    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_SOCKET_TIMEOUT: float = 0.3
    REDIS_CONNECT_TIMEOUT: float = 0.3
    REDIS_MAX_CONNECTIONS: int = 50

    DATABASE_URL: str = "postgresql://postgres:postgres@localhost:5432/financial_fraud_db"

    # Politica de falha quando o Redis estiver indisponivel:
    # False -> degrada para REVIEW (mais seguro); True -> aprova (fail-open).
    FRAUD_FAIL_OPEN: bool = False

    # Faixas de decisao do Risk Score (0-100)
    FRAUD_REVIEW_THRESHOLD: int = 40
    FRAUD_REJECT_THRESHOLD: int = 80

    # Parametros das regras antifraude (ajustaveis sem redeploy)
    FRAUD_MAX_TX_PER_MINUTE: int = 3
    FRAUD_FREQUENCY_WINDOW_SECONDS: int = 60
    FRAUD_MAX_TRAVEL_SPEED_KMH: float = 1000.0
    FRAUD_SIMULTANEOUS_WINDOW_SECONDS: float = 10.0
    FRAUD_SIMULTANEOUS_MAX_DISTANCE_KM: float = 1.0
    FRAUD_LAST_TX_TTL_SECONDS: int = 86400
    FRAUD_CARD_STATS_TTL_SECONDS: int = 2592000  # 30 dias
    FRAUD_MAX_CARDS_PER_DEVICE: int = 2
    FRAUD_DEVICE_WINDOW_SECONDS: int = 3600
    FRAUD_HIGH_AMOUNT_THRESHOLD: float = 5000.0
    FRAUD_AMOUNT_MULTIPLIER_THRESHOLD: float = 4.0
    FRAUD_HIGH_RISK_MCCS: str = "6051,7995,4829,6012"
    FRAUD_HIGH_RISK_MCC_MIN_AMOUNT: float = 500.0

    # Janela de cache para respostas idempotentes (header Idempotency-Key)
    IDEMPOTENCY_TTL_SECONDS: int = 300

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def high_risk_mccs_set(self) -> set[int]:
        """Parse comma-separated MCC codes into a set of integers."""
        codes: set[int] = set()
        for raw in self.FRAUD_HIGH_RISK_MCCS.split(","):
            raw = raw.strip()
            if raw.isdigit():
                codes.add(int(raw))
        return codes


settings = Settings()
