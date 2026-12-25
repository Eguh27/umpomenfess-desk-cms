"""Pool koneksi Postgres (Supabase) menggunakan psycopg_pool."""

from __future__ import annotations

import threading
from typing import Any, Callable, TypeVar

import psycopg
from psycopg_pool import ConnectionPool

T = TypeVar("T")
# Supabase pooler memutus koneksi idle; psycopg_pool diberi umur terbatas supaya
# tidak menyerahkan koneksi yang sudah mati ke request berikutnya.
POOL_MAX_IDLE_S = 120.0
POOL_MAX_LIFETIME_S = 1800.0
# Koneksi yang putus di tengah jalan (psycopg.OperationalError / InterfaceError)
# boleh diulang sekali dengan koneksi baru.
RETRYABLE_DB_ERRORS = (psycopg.OperationalError, psycopg.InterfaceError)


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
                    max_idle=POOL_MAX_IDLE_S,
                    max_lifetime=POOL_MAX_LIFETIME_S,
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

    def _run(self, fn: Callable[[Any], T]) -> T:
        """Jalankan satu operasi; ulangi sekali bila koneksi pool ternyata sudah mati."""
        pool = self._ensure_pool()
        for attempt in (1, 2):
            try:
                with pool.connection() as conn:
                    return fn(conn)
            except RETRYABLE_DB_ERRORS:
                if attempt == 2:
                    raise
                # pool membuang koneksi rusak saat keluar context manager; coba lagi.
                continue
        raise RuntimeError("Operasi database gagal tanpa exception.")

    def query(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        return self._run(lambda conn: conn.execute(sql, params).fetchall())

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self._run(lambda conn: conn.execute(sql, params))

    def ping(self) -> bool:
        if not self.configured:
            return False
        try:
            self.query("SELECT 1")
            return True
        except Exception:
            return False
