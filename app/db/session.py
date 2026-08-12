import sys
import logging
from pathlib import Path
from typing import Generator
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

# Garantir resolução de imports
sys_root = str(Path(__file__).resolve().parent.parent.parent)
if sys_root not in sys.path:
    sys.path.insert(0, sys_root)

from app.core.config import settings

logger = logging.getLogger(__name__)

db_url = settings.get_parameter("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/financial_fraud_db")

# pool_pre_ping=True verifica a viabilidade da conexão antes de usar (ideal para RDS na AWS)
engine = create_engine(
    db_url,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def get_db() -> Generator[Session, None, None]:
    """Injeta a sessão do banco de dados nos endpoints do FastAPI."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
