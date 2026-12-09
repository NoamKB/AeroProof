"""Alembic environment: connects to the database and runs the migrations.

URL: the one set on the Alembic config (tests do that), else DATABASE_URL from the app settings.
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from app.config import get_settings
from app.models import Base

config = context.config
if config.config_file_name:  # log levels from alembic.ini; keep the app's own loggers
    fileConfig(config.config_file_name, disable_existing_loggers=False)
target_metadata = Base.metadata  # what `alembic revision --autogenerate` compares the DB with


def run_migrations() -> None:
    url = config.get_main_option("sqlalchemy.url") or get_settings().database_url
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) mode is not used in AeroProof")
run_migrations()
