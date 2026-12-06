"""
Async SQLAlchemy database engine and session management.
Uses SQLite for development; swap DATABASE_URL for PostgreSQL in production.
"""
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings

settings = get_settings()

engine = create_async_engine(
    settings.database_url,
    echo=settings.app_env == "development",
    future=True,
)

AsyncSessionLocal = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncSession:
    """FastAPI dependency that yields a database session."""
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db() -> None:
    """Create all tables on startup, then apply any missing schema migrations."""
    # Phase 1: create all tables (commits its own DDL transaction)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    if engine.dialect.name != "sqlite":
        return

    # Phase 2: apply migrations in a fresh connection so the newly created
    # tables are visible (SQLite DDL is committed per-statement, but opening
    # a new connection guarantees schema visibility).
    async with engine.begin() as conn:
        result = await conn.exec_driver_sql("PRAGMA table_info(signal_records)")
        columns = {row[1] for row in result.all()}
        additions = {
            "inputs_json": "TEXT NOT NULL DEFAULT '{}'",
            "model_id": "VARCHAR(100)",
            "model_version": "VARCHAR(50)",
            "data_as_of": "VARCHAR(40)",
            "validation_status": "VARCHAR(50) NOT NULL DEFAULT 'UNVALIDATED - research only'",
            "sample_size": "INTEGER NOT NULL DEFAULT 0",
        }
        for name, definition in additions.items():
            if name not in columns:
                await conn.exec_driver_sql(
                    f"ALTER TABLE signal_records ADD COLUMN {name} {definition}"
                )
        await conn.exec_driver_sql(
            "CREATE TRIGGER IF NOT EXISTS signal_records_no_update "
            "BEFORE UPDATE ON signal_records BEGIN "
            "SELECT RAISE(ABORT, 'signal journal is append-only'); END"
        )
        await conn.exec_driver_sql(
            "CREATE TRIGGER IF NOT EXISTS signal_records_no_delete "
            "BEFORE DELETE ON signal_records BEGIN "
            "SELECT RAISE(ABORT, 'signal journal is append-only'); END"
        )
        for table in ("paper_session_trades", "paper_session_events", "paper_equity_curve"):
            await conn.exec_driver_sql(
                f"CREATE TRIGGER IF NOT EXISTS {table}_no_update "
                f"BEFORE UPDATE ON {table} BEGIN "
                f"SELECT RAISE(ABORT, 'paper session records are append-only'); END"
            )
            await conn.exec_driver_sql(
                f"CREATE TRIGGER IF NOT EXISTS {table}_no_delete "
                f"BEFORE DELETE ON {table} BEGIN "
                f"SELECT RAISE(ABORT, 'paper session records are append-only'); END"
            )
