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
            """Thread-safe psycopg2 pool that validates and discards stale connections."""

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

            @staticmethod
            def _check_connection(raw_conn: Any) -> None:
                """Run a lightweight query so dead idle SSL sockets are detected on checkout."""
                if raw_conn.closed:
                    raise psycopg.InterfaceError("PostgreSQL connection is already closed")
                cursor = raw_conn.cursor()
                try:
                    cursor.execute("SELECT 1")
                    cursor.fetchone()
                finally:
                    cursor.close()
                # The health-check SELECT starts a transaction with autocommit disabled.
                raw_conn.rollback()

            @staticmethod
            def _is_connection_failure(error: Exception, raw_conn: Any) -> bool:
                if getattr(raw_conn, "closed", 0):
                    return True
                connection_error_types = tuple(
                    error_type
                    for error_type in (
                        getattr(psycopg, "OperationalError", None),
                        getattr(psycopg, "InterfaceError", None),
                    )
                    if isinstance(error_type, type)
                )
                if connection_error_types and isinstance(error, connection_error_types):
                    return True
                try:
                    from psycopg2.extensions import TRANSACTION_STATUS_UNKNOWN
                    return raw_conn.get_transaction_status() == TRANSACTION_STATUS_UNKNOWN
                except Exception:
                    return True

            def _get_healthy_connection(self) -> Any:
                if self._pool is None:
                    self.open()
                assert self._pool is not None

                # One retry is enough to replace a stale connection without hiding
                # persistent authentication, network, or provider-side failures.
                last_error: Exception | None = None
                for attempt in range(2):
                    raw_conn = self._pool.getconn()
                    try:
                        self._check_connection(raw_conn)
                        return raw_conn
                    except Exception as error:
                        last_error = error
                        self._pool.putconn(raw_conn, close=True)
                        if attempt == 1:
                            raise
                assert last_error is not None
                raise last_error

            @contextmanager
            def connection(self) -> Iterator[Psycopg2ConnectionWrapper]:
                if self._pool is None:
                    self.open()
                assert self._pool is not None
                raw_conn = self._get_healthy_connection()
                discard_connection = False
                try:
                    wrapped = Psycopg2ConnectionWrapper(raw_conn)
                    try:
                        yield wrapped
                        wrapped.commit()
                    except Exception as error:
                        discard_connection = self._is_connection_failure(error, raw_conn)
                        try:
                            raw_conn.rollback()
                        except Exception:
                            discard_connection = True
                        raise
                finally:
                    # Never put a broken socket back into the pool.
                    if getattr(raw_conn, "closed", 0):
                        discard_connection = True
                    self._pool.putconn(raw_conn, close=discard_connection)

        ConnectionPool = Psycopg2ConnectionPool  # type: ignore[misc, assignment]
    except ImportError:
        psycopg = None  # type: ignore[assignment]
        ConnectionPool = None  # type: ignore[misc, assignment]
        PoolTimeout = Exception  # type: ignore[misc, assignment]


def _check_psycopg3_connection(connection: Any) -> None:
    """Validate a pooled psycopg 3 connection before it is handed to a request."""
    cursor = connection.execute("SELECT 1")
    cursor.close()
    # Leave the connection idle; don't leak the health-check transaction to the caller.
    connection.rollback()


connection_pool = (
    ConnectionPool(
        conninfo=DATABASE_URL,
        min_size=1 if not USE_PSYCOPG3 else 0,
        max_size=10,
        timeout=10,
        open=False,
        **({"check": _check_psycopg3_connection} if USE_PSYCOPG3 else {}),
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
    connection.execute("""
        CREATE TABLE IF NOT EXISTS timetable_session_locks (
            id BIGSERIAL PRIMARY KEY,
            offering_id BIGINT NOT NULL REFERENCES course_offerings(id) ON DELETE CASCADE,
            academic_term_id BIGINT NOT NULL REFERENCES academic_terms(id) ON DELETE CASCADE,
            activity_type VARCHAR(20) NOT NULL CHECK (activity_type IN ('LECTURE', 'SECTION', 'LAB')),
            session_number INTEGER NOT NULL CHECK (session_number > 0),
            time_slot_id BIGINT NOT NULL REFERENCES time_slots(id) ON DELETE RESTRICT,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE (offering_id, academic_term_id, activity_type, session_number)
        )
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS timetable_session_locks_time_slot_idx
        ON timetable_session_locks (time_slot_id)
    """)
    connection.commit()


@contextmanager
def connect() -> Iterator[Any]:
    if connection_pool is None:
        raise HTTPException(
            status_code=503,
            detail="Set DATABASE_URL in .env so the app can connect to the database.",
        )
    try:
        with connection_pool.connection() as connection:
            yield connection
    except HTTPException:
        raise
    except PoolTimeout as error:
        raise HTTPException(status_code=503, detail="Could not connect to the database.") from error
    except Exception as error:
        raise HTTPException(status_code=503, detail=f"Database connection error: {error}") from error
