from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from fastapi import HTTPException

from core.config import DATABASE_URL

# Dual-driver support: Try psycopg 3 first; if blocked by Windows policy, fallback to psycopg2
USE_PSYCOPG3 = False
try:
    import psycopg
    from psycopg import errors as db_errors
    from psycopg import sql as db_sql
    from psycopg_pool import ConnectionPool, PoolTimeout
    USE_PSYCOPG3 = True
except (ImportError, Exception):
    try:
        import psycopg2 as psycopg
        from psycopg2 import errors as db_errors
        from psycopg2 import sql as db_sql
        from psycopg2.pool import ThreadedConnectionPool

        # Alias sys.modules for any module that imports psycopg or psycopg.sql
        sys.modules.setdefault("psycopg", psycopg)
        sys.modules.setdefault("psycopg.sql", db_sql)
        sys.modules.setdefault("psycopg.errors", db_errors)

        class PoolTimeout(Exception):
            pass

        class Psycopg2ConnectionWrapper:
            """Adapter wrapping a psycopg2 connection to provide psycopg3-compatible methods."""

            def __init__(self, conn: Any):
                self._conn = conn
                self._conn.autocommit = False

            def execute(self, query: Any, params: Any = None) -> Any:
                cur = self._conn.cursor()
                if hasattr(query, "as_string"):
                    query = query.as_string(self._conn)
                cur.execute(query, params)
                return cur

            def cursor(self) -> Any:
                return self._conn.cursor()

            def commit(self) -> None:
                self._conn.commit()

            def rollback(self) -> None:
                self._conn.rollback()

            def close(self) -> None:
                self._conn.close()

            def __enter__(self) -> Psycopg2ConnectionWrapper:
                return self

            def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
                if exc_type is not None:
                    self._conn.rollback()
                else:
                    self._conn.commit()

            def __getattr__(self, name: str) -> Any:
                return getattr(self._conn, name)

        class Psycopg2ConnectionPool:
            """Thread-safe pool adapter for psycopg2."""

            def __init__(self, conninfo: str, min_size: int = 1, max_size: int = 10, **kwargs: Any):
                self.conninfo = conninfo
                self.min_size = max(1, min_size)
                self.max_size = max_size
                self._pool: ThreadedConnectionPool | None = None

            def open(self) -> None:
                if self._pool is None:
                    self._pool = ThreadedConnectionPool(
                        minconn=self.min_size,
                        maxconn=self.max_size,
                        dsn=self.conninfo,
                    )

            def close(self) -> None:
                if self._pool is not None:
                    self._pool.closeall()
                    self._pool = None

            @contextmanager
            def connection(self) -> Iterator[Psycopg2ConnectionWrapper]:
                if self._pool is None:
                    self.open()
                assert self._pool is not None
                raw_conn = self._pool.getconn()
                try:
                    wrapped = Psycopg2ConnectionWrapper(raw_conn)
                    yield wrapped
                    wrapped.commit()
                except Exception:
                    raw_conn.rollback()
                    raise
                finally:
                    self._pool.putconn(raw_conn)

        ConnectionPool = Psycopg2ConnectionPool  # type: ignore[misc, assignment]
    except ImportError:
        psycopg = None  # type: ignore[assignment]
        ConnectionPool = None  # type: ignore[misc, assignment]
        PoolTimeout = Exception  # type: ignore[misc, assignment]


connection_pool = (
    ConnectionPool(
        conninfo=DATABASE_URL,
        min_size=1 if not USE_PSYCOPG3 else 0,
        max_size=10,
        timeout=10,
        open=False,
    )
    if (DATABASE_URL and ConnectionPool is not None and not DATABASE_URL.startswith("paste_"))
    else None
)


def apply_schema_migrations(connection: Any) -> None:
    """Apply database schema and pending migrations automatically on startup."""
    # 1. Check if tables exist; if not, execute 02_timetable_schema.sql
    try:
        table_exists = connection.execute("""
            SELECT EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = current_schema() AND table_name = 'departments'
            )
        """).fetchone()
        if not table_exists or not table_exists[0]:
            schema_file = Path(__file__).resolve().parent.parent / "02_timetable_schema.sql"
            if schema_file.exists():
                with open(schema_file, "r", encoding="utf-8") as f:
                    connection.execute(f.read())
                connection.commit()
    except Exception:
        pass

    # 2. Apply iterative incremental updates
    connection.execute("""
        ALTER TABLE student_groups
        DROP COLUMN IF EXISTS offering_id CASCADE
    """)
    connection.execute("""
        ALTER TABLE student_groups
        DROP COLUMN IF EXISTS cohort_id CASCADE
    """)
    connection.execute("""
        ALTER TABLE student_groups
        ADD COLUMN IF NOT EXISTS course_id BIGINT
            REFERENCES courses(id) ON DELETE CASCADE
    """)
    connection.execute("""
        ALTER TABLE student_groups
        ADD COLUMN IF NOT EXISTS academic_term_id BIGINT
            REFERENCES academic_terms(id) ON DELETE CASCADE
    """)
    connection.execute("""
        ALTER TABLE course_offerings
        ADD COLUMN IF NOT EXISTS has_lab BOOLEAN NOT NULL DEFAULT FALSE
    """)
    connection.execute("""
        ALTER TABLE course_offerings
        ADD COLUMN IF NOT EXISTS lecture_online BOOLEAN NOT NULL DEFAULT FALSE
    """)
    connection.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS student_groups_course_term_group_number_key
        ON student_groups (course_id, academic_term_id, group_number)
        WHERE course_id IS NOT NULL AND academic_term_id IS NOT NULL
    """)
    connection.commit()


@contextmanager
def connect() -> Iterator[Any]:
    if connection_pool is None:
        raise HTTPException(
            status_code=503,
            detail="Set DATABASE_URL in .env to connect the app to PostgreSQL.",
        )
    try:
        with connection_pool.connection() as connection:
            yield connection
    except PoolTimeout as error:
        raise HTTPException(status_code=503, detail="Could not connect to PostgreSQL.") from error
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Database connection error: {error}") from error
