"""
Database connection for the ML code.

Uses the same environment variables and defaults as the backend
(backend/extended_api.py), so the whole project is configured once:
    DB_HOST (127.0.0.1)  DB_PORT (3306)  DB_USER (root)  DB_PASSWORD ("")  DB_NAME (makerspace)
DB_URL, if set, overrides them (any SQLAlchemy URL).
"""

import os

from sqlalchemy import create_engine
from sqlalchemy.engine import URL


def db_url():
    if os.getenv("DB_URL"):
        return os.environ["DB_URL"]
    return URL.create(
        "mysql+pymysql",
        username=os.getenv("DB_USER", "root"),
        password=os.getenv("DB_PASSWORD", ""),
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=int(os.getenv("DB_PORT", "3306")),
        database=os.getenv("DB_NAME", "makerspace"),
    )


def get_engine():
    return create_engine(db_url(), pool_pre_ping=True)
