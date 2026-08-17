"""Database connection and session management."""

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import get_settings

logger = logging.getLogger(__name__)

# Global engine and session factory
_engine = None
_session_factory = None
_initialized = False


def get_database_url() -> str:
    """
    Build the database URL from settings.

    Expects MOTORQ_DATABASE_URL environment variable.
    Falls back to SQLite for development.
    """
    settings = get_settings()

    return settings.database_url


async def init_db() -> None:
    """Initialize the database connection."""
    global _engine, _session_factory, _initialized

    if _initialized:
        return

    database_url = get_database_url()
    logger.info(f"Initializing database: {database_url}")

    _engine = create_async_engine(
        database_url,
        echo=False,
        poolclass=NullPool,  # Use NullPool for SQLite compatibility
    )

    _session_factory = async_sessionmaker(
        _engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    # Create tables
    from app.db.models import Base

    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    logger.info("Database initialized")
    _initialized = True


async def close_db() -> None:
    """Close the database connection."""
    global _engine, _session_factory, _initialized

    if _engine:
        await _engine.dispose()
        logger.info("Database connection closed")
    _engine = None
    _session_factory = None
    _initialized = False


def is_db_initialized() -> bool:
    """Return whether the database engine completed initialization."""
    return _initialized and _engine is not None and _session_factory is not None


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """
    Get a database session.

    Use ``get_session_context`` when an explicit context manager is needed;
    this generator is also suitable for FastAPI dependency injection.
    """
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")

    async with _session_factory() as session:
        yield session


@asynccontextmanager
async def get_session_context() -> AsyncGenerator[AsyncSession, None]:
    """Context manager version of get_session."""
    if _session_factory is None:
        raise RuntimeError("Database not initialized. Call init_db() first.")
    async with _session_factory() as session:
        yield session


# === Batch Insert Functions ===

async def batch_insert_events(session: AsyncSession, events: list[dict]) -> None:
    """Insert multiple telemetry events idempotently in one transaction."""
    if not events:
        return
    from app.db.models import TelemetryEvent

    source_event_ids = {
        event["source_event_id"]
        for event in events
        if event.get("source_event_id") is not None
    }
    existing_ids: set[str] = set()
    if source_event_ids:
        existing_ids = {
            event_id
            for event_id in (
                await session.scalars(
                    select(TelemetryEvent.source_event_id).where(
                        TelemetryEvent.source_event_id.in_(source_event_ids)
                    )
                )
            ).all()
            if event_id is not None
        }

    session.add_all([
        TelemetryEvent(**event)
        for event in events
        if event.get("source_event_id") not in existing_ids
    ])
    await session.flush()


async def batch_insert_alerts(session: AsyncSession, alerts: list[dict]) -> None:
    """Insert multiple alerts in one transaction."""
    if not alerts:
        return
    from app.db.models import Alert
    session.add_all([Alert(**alert) for alert in alerts])
    await session.flush()


async def batch_insert_snapshots(session: AsyncSession, snapshots: list[dict]) -> None:
    """Insert multiple state snapshots in one transaction."""
    if not snapshots:
        return
    from app.db.models import StateSnapshot
    session.add_all([StateSnapshot(**snapshot) for snapshot in snapshots])
    await session.flush()
