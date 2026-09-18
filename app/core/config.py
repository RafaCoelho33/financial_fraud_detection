import os
import logging
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

class Settings(BaseSettings):
    ENVIRONMENT: str = "local"  # "local", "test", "production", "lambda"
    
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
    
    # Database (AWS RDS PostgreSQL / SSH Tunnel)
    DATABASE_URL: Optional[str] = "postgresql://financialfraud:postgres@localhost:5432/postgres"
    DB_HOST: Optional[str] = "localhost"
    DB_PORT: int = 5432
    DB_USER: Optional[str] = "financialfraud"
    DB_PASSWORD: Optional[str] = None
    DB_NAME: Optional[str] = "postgres"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    def get_parameter(self, param_name: str, default: Optional[str] = None) -> str:
        """
        Retorna o parâmetro a partir de variáveis de ambiente ou dos valores padrão da classe.
        """
        env_val = os.getenv(param_name.upper())
        if env_val:
            return env_val
            
        return getattr(self, param_name.upper(), default)

settings = Settings()

