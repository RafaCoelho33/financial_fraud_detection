import os
import json
import urllib.request
import urllib.parse
import logging
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)

class Settings(BaseSettings):
    ENVIRONMENT: str = "local"  # "local", "test", "production", "lambda"
    
    # AWS & LocalStack
    AWS_DEFAULT_REGION: str = "us-east-1"
    AWS_ENDPOINT_URL: Optional[str] = "http://localstack:4566"
    AWS_ACCESS_KEY_ID: Optional[str] = "test"
    AWS_SECRET_ACCESS_KEY: Optional[str] = "test"
    
    # Redis
    REDIS_HOST: str = "redis"
    REDIS_PORT: int = 6379
    
    # SQS
    SQS_QUEUE_NAME: str = "financial-transactions-queue"
    
    # Database (AWS RDS PostgreSQL)
    DATABASE_URL: Optional[str] = "postgresql://postgres:postgres@localhost:5432/financial_fraud_db"
    
    # AWS Lambda Extension (Porta 2773)
    SSM_EXTENSION_URL: str = "http://localhost:2773/systemsmanager/parameters/get"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    def get_parameter(self, param_name: str, default: Optional[str] = None) -> str:
        """
        Retorna o parâmetro dependendo do ambiente:
        - Em lambda: consulta o endpoint da AWS Lambda Extension (localhost:2773).
        - Em produção/ECS ou local/test: busca variável de ambiente ou propriedade da classe.
        """
        if self.ENVIRONMENT == "lambda":
            return self._fetch_from_lambda_extension(param_name, default)
        
        env_val = os.getenv(param_name.upper())
        if env_val:
            return env_val
            
        return getattr(self, param_name.upper(), default)

    def _fetch_from_lambda_extension(self, param_name: str, default: Optional[str] = None) -> str:
        """Consulta a AWS Parameters and Secrets Lambda Extension em localhost:2773."""
        param_path = f"/financial-fraud/production/{param_name.lower()}"
        url = f"{self.SSM_EXTENSION_URL}?name={urllib.parse.quote(param_path)}&withDecryption=true"
        
        token = os.getenv("AWS_SESSION_TOKEN", "")
        req = urllib.request.Request(url, headers={"X-Aws-Parameters-Or-Secrets-Token": token})
        
        try:
            with urllib.request.urlopen(req) as response:
                data = json.loads(response.read().decode())
                return data["Parameter"]["Value"]
        except Exception as e:
            logger.warning(f"Erro ao consultar a Lambda Extension para {param_path}: {e}")
            return getattr(self, param_name.upper(), default)

settings = Settings()
