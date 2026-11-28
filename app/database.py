import os

from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from .config import DATABASE_URL

SQLALCHEMY_DATABASE_URL = DATABASE_URL

# SQLAlchemy exige "postgresql://" au lieu de "postgres://" (format fourni par certains hébergeurs)
if SQLALCHEMY_DATABASE_URL.startswith("postgres://"):
    SQLALCHEMY_DATABASE_URL = SQLALCHEMY_DATABASE_URL.replace("postgres://", "postgresql://", 1)

if SQLALCHEMY_DATABASE_URL.startswith("sqlite"):
    engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False})
elif os.getenv("VERCEL"):
    # Vercel réutilise une même instance pour plusieurs requêtes : garder 1 à 3 connexions ouvertes évite de refaire
    # connexion + TLS + authentification à chaque page (plusieurs centaines de ms). pre_ping écarte une connexion morte.
    engine = create_engine(SQLALCHEMY_DATABASE_URL, pool_size=1, max_overflow=2, pool_recycle=120,
                           pool_pre_ping=True, pool_timeout=10)
else:
    # pool_pre_ping : évite les erreurs « connexion fermée » après une période d'inactivité
    engine = create_engine(SQLALCHEMY_DATABASE_URL, pool_pre_ping=True, pool_recycle=300, pool_size=3, max_overflow=5)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
