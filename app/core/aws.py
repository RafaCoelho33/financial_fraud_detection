import boto3
from typing import Optional
from app.core.config import settings

class AWSClientFactory:
    """Fábrica centralizada para criação de clientes boto3 com suporte a LocalStack e AWS nativa."""
    
    _session: Optional[boto3.Session] = None

    @classmethod
    def get_session(cls) -> boto3.Session:
        if cls._session is None:
            # Em produção, ausência de keys faz o boto3 utilizar a IAM Role automaticamente
            cls._session = boto3.Session(
                region_name=settings.AWS_DEFAULT_REGION,
                aws_access_key_id=settings.AWS_ACCESS_KEY_ID if settings.ENVIRONMENT in ("local", "test") else None,
                aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY if settings.ENVIRONMENT in ("local", "test") else None,
            )
        return cls._session

    @classmethod
    def get_client(cls, service_name: str):
        session = cls.get_session()
        kwargs = {}
        
        # Redireciona para o LocalStack apenas em ambiente local ou de teste
        if settings.ENVIRONMENT in ("local", "test") and settings.AWS_ENDPOINT_URL:
            kwargs["endpoint_url"] = settings.AWS_ENDPOINT_URL
            
        return session.client(service_name, **kwargs)

def get_sqs_client():
    return AWSClientFactory.get_client("sqs")

def get_ssm_client():
    return AWSClientFactory.get_client("ssm")

def get_rds_client():
    return AWSClientFactory.get_client("rds")
