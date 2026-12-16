"""Pool koneksi Postgres (Supabase) menggunakan psycopg_pool."""

from __future__ import annotations

import threading
from typing import Any

from psycopg_pool import ConnectionPool


def build_dsn(db_url: str) -> str:
    """Pastikan sslmode=require terpasang untuk Supabase pooler."""
    url = (db_url or "").strip()
    if not url:
        raise ValueError("DATABASE_URL belum diatur di .env.")
    if "sslmode=" in url:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}sslmode=require"


class Database:
    """Wrapper pool koneksi yang malas dibuka dan aman ditutup saat shutdown."""

    def __init__(self, db_url: str) -> None:
        self._db_url = (db_url or "").strip()
        self._pool: ConnectionPool | None = None
        self._lock = threading.Lock()

    @property
    def configured(self) -> bool:
        return bool(self._db_url)

    def _ensure_pool(self) -> ConnectionPool:
        if self._pool is not None:
            return self._pool
        with self._lock:
            if self._pool is None:
                self._pool = ConnectionPool(
                    build_dsn(self._db_url),
                    min_size=1,
                    max_size=4,
                    timeout=10,
                    open=True,
                    kwargs={"autocommit": True},
                )
        return self._pool

    def open(self) -> None:
        if not self.configured:
            return
        self._ensure_pool().wait(timeout=10)

    def close(self) -> None:
        with self._lock:
            if self._pool is not None:
                self._pool.close()
                self._pool = None

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        with self._ensure_pool().connection() as conn:
            return conn.execute(sql, params).fetchall()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        with self._ensure_pool().connection() as conn:
            conn.execute(sql, params)

    def ping(self) -> bool:
        if not self.configured:
            return False
        try:
            self.query("SELECT 1")
            return True
        except Exception:
            return False
