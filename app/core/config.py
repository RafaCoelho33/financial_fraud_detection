import logging
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

class Settings(BaseSettings):
    ENVIRONMENT: str = "dev"  # "dev", "local", "test", "prod", "production"
    
    # AWS & LocalStack
    AWS_DEFAULT_REGION: str = "us-east-1"
    AWS_ENDPOINT_URL: Optional[str] = "http://localhost:4566"
    AWS_ACCESS_KEY_ID: Optional[str] = "test"
    AWS_SECRET_ACCESS_KEY: Optional[str] = "test"
    
    # Redis
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    
    # SQS
    SQS_QUEUE_NAME: str = "financial-transactions-queue"
    
    # Database (PostgreSQL)
    DATABASE_URL: Optional[str] = "postgresql://financialfraud:postgres@localhost:5432/postgres"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

settings = Settings()

