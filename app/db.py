from pathlib import Path

import psycopg2.extras
from psycopg2.pool import SimpleConnectionPool

from app.config import DATABASE_URL

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"

pool = SimpleConnectionPool(1, 10, dsn=DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)


def init_schema():
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(SCHEMA_PATH.read_text())
        conn.commit()
    finally:
        pool.putconn(conn)


def get_db():
    conn = pool.getconn()
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)
