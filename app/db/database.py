"""
app/db/database.py

This file does three things:
  1. Creates the database engine (the connection to PostgreSQL)
  2. Creates a session factory (each request gets its own DB session)
  3. Provides a Base class that all our models will inherit from

Think of the engine as the road, the session as the car,
and Base as the blueprint for all buildings along the road.
"""

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, DeclarativeBase
from sqlalchemy.pool import NullPool
import os
from dotenv import load_dotenv

load_dotenv()  # reads your .env file into environment variables

# ── Engine ────────────────────────────────────────────────────────────────────
# The engine manages the actual connection to PostgreSQL.
# pool_pre_ping=True: tests the connection before using it (handles restarts)
# NullPool for testing: creates fresh connections each time (avoids state issues)

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./healthcare.db")

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    # For SQLite (development), add this:
    connect_args={"check_same_thread": False} if "sqlite" in DATABASE_URL else {}
)

# ── Session factory ───────────────────────────────────────────────────────────
# SessionLocal creates individual database sessions.
# autocommit=False: we control when to commit (important for transactions)
# autoflush=False:  we control when to flush (prevents premature writes)

SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine
)

# ── Base model ────────────────────────────────────────────────────────────────
# All our models will inherit from this Base class.
# SQLAlchemy uses it to track which classes = which tables.

class Base(DeclarativeBase):
    pass

# ── Dependency for FastAPI ────────────────────────────────────────────────────
# This is a "dependency injection" function.
# FastAPI calls get_db() for each request, gives it a fresh session,
# and automatically closes it when the request is done.
# The 'yield' makes it a generator — code after yield runs on cleanup.

def get_db():
    db = SessionLocal()
    try:
        yield db          # FastAPI uses this session for the request
    finally:
        db.close()        # always closes, even if an error occurred
