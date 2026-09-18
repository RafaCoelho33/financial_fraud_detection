import sys
import logging
from pathlib import Path
from typing import Generator
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, Session

# Garantir resolução de imports
sys_root = str(Path(__file__).resolve().parent.parent.parent)
if sys_root not in sys.path:
    sys.path.insert(0, sys_root)

from app.core.config import settings

logger = logging.getLogger(__name__)

def build_database_url() -> str:
    """
    Constrói e formata a URL de conexão com o PostgreSQL.
    - Local: conecta via Túnel SSH (ex: localhost:5432).
    - Produção/EC2: conecta diretamente ao endpoint do AWS RDS (com SSL obrigatório).
    """
    url = settings.DATABASE_URL or "postgresql://financialfraud:postgres@localhost:5432/postgres"
    
    # Se estiver rodando na nuvem e apontando diretamente para o RDS, assegura SSL
    is_local_host = "localhost" in url or "127.0.0.1" in url
    if settings.ENVIRONMENT != "local" and not is_local_host and "sslmode" not in url:
        separator = "&" if "?" in url else "?"
        url = f"{url}{separator}sslmode=require"
        
    return url

db_url = build_database_url()

# Configuração do Engine SQLAlchemy com Pool Resiliente
engine = create_engine(
    db_url,
    pool_pre_ping=True,                     # Valida a conexão antes de executar cada query
    pool_recycle=1800,                      # Recicla conexões a cada 30 min (evita timeouts de rede)
    pool_size=10,                           # Tamanho base do pool de conexões
    max_overflow=20,                        # Conexões adicionais permitidas durante picos
    connect_args={"connect_timeout": 10}    # Timeout para estabelecimento de conexão física
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db() -> Generator[Session, None, None]:
    """Injeta a sessão do banco de dados nos endpoints e serviços com fechamento garantido."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def check_db_connection() -> bool:
    """Executa um teste de conectividade (SELECT 1) com o PostgreSQL."""
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        logger.info("✅ Conexão com o PostgreSQL (AWS RDS / Túnel SSH) estabelecida com sucesso!")
        return True
    except Exception as e:
        logger.error(f"❌ Falha de conexão com o banco de dados: {e}")
        return False

