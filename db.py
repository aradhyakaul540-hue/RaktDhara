"""
Portable database adapter for RaktDhara.

Supports:
- MySQL 8.0+ via mysql-connector-python (hospital deployment)
- SQLite 3 via Python stdlib (zero-setup local demo & pytest acceptance tests)

Backend selection:
  DB_BACKEND=mysql  -> force MySQL
  DB_BACKEND=sqlite -> force SQLite
  (unset)           -> use MySQL only if mysql.connector is installed and MYSQL_PASSWORD is set,
                       otherwise fall back to SQLite for demo mode.
"""

from datetime import date, datetime
import os
import re
import sqlite3
import threading

import config

try:
    import mysql.connector  # type: ignore
    _HAS_MYSQL = True
except ImportError:
    mysql = None
    _HAS_MYSQL = False

_SQLITE_LOCK = threading.RLock()
_INITIALIZED_PATHS = set()


def get_backend() -> str:
    if config.DB_BACKEND in ("mysql", "sqlite"):
        return config.DB_BACKEND
    if _HAS_MYSQL and config.MYSQL_CONFIG.get("password"):
        return "mysql"
    return "sqlite"


def parse_dt(value):
    """Parse DATETIME/TIMESTAMP string or passthrough datetime object."""
    if value is None or isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip()
    if not text:
        return None
    text = text.replace("T", " ").replace("Z", "")
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def parse_date(value):
    """Parse DATE string or passthrough date object."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    dt = parse_dt(value)
    return dt.date() if dt else None


def fmt_dt(dt: datetime | None) -> str | None:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else None


def fmt_date(d: date | datetime | None) -> str | None:
    if d is None:
        return None
    if isinstance(d, datetime):
        return d.date().isoformat()
    return d.isoformat()


class _SQLiteCursorWrapper:
    def __init__(self, raw_cursor, dictionary=False):
        self._cur = raw_cursor
        self._dictionary = dictionary
        self.lastrowid = None

    @staticmethod
    def _adapt_sql(sql: str) -> str:
        # Convert MySQL %s placeholders and NOW() to SQLite equivalents
        adapted = sql.replace("%s", "?")
        adapted = re.sub(r"\bNOW\(\)", "datetime('now', 'localtime')", adapted, flags=re.IGNORECASE)
        adapted = re.sub(r"\bTRUE\b", "1", adapted)
        adapted = re.sub(r"\bFALSE\b", "0", adapted)
        return adapted

    @staticmethod
    def _adapt_params(params):
        if params is None:
            return ()
        out = []
        for p in params:
            if isinstance(p, datetime):
                out.append(p.strftime("%Y-%m-%d %H:%M:%S"))
            elif isinstance(p, date):
                out.append(p.isoformat())
            elif isinstance(p, bool):
                out.append(1 if p else 0)
            else:
                out.append(p)
        return tuple(out)

    def execute(self, sql, params=None):
        sql_s = self._adapt_sql(sql)
        par = self._adapt_params(params)
        self._cur.execute(sql_s, par)
        self.lastrowid = self._cur.lastrowid
        return self

    def executemany(self, sql, seq_of_params):
        sql_s = self._adapt_sql(sql)
        adapted_seq = [self._adapt_params(p) for p in seq_of_params]
        self._cur.executemany(sql_s, adapted_seq)
        self.lastrowid = self._cur.lastrowid
        return self

    def _convert_row(self, row):
        if row is None:
            return None
        if self._dictionary:
            return dict(row)
        return tuple(row)

    def fetchone(self):
        return self._convert_row(self._cur.fetchone())

    def fetchall(self):
        return [self._convert_row(r) for r in self._cur.fetchall()]

    @property
    def rowcount(self):
        return self._cur.rowcount

    def close(self):
        self._cur.close()


class _SQLiteConnWrapper:
    def __init__(self, path: str):
        self.backend = "sqlite"
        self.path = path
        self._conn = sqlite3.connect(path, timeout=30.0, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON;")
        self._conn.execute("PRAGMA journal_mode = WAL;")
        self._in_tx = False

    def cursor(self, dictionary=False):
        return _SQLiteCursorWrapper(self._conn.cursor(), dictionary=dictionary)

    def begin_immediate(self):
        """Acquire a write lock immediately so concurrent bookings cannot race."""
        if not self._in_tx:
            self._conn.execute("BEGIN IMMEDIATE")
            self._in_tx = True

    def commit(self):
        if self._in_tx:
            self._conn.execute("COMMIT")
            self._in_tx = False
        else:
            self._conn.commit()

    def rollback(self):
        if self._in_tx:
            self._conn.execute("ROLLBACK")
            self._in_tx = False
        else:
            self._conn.rollback()

    def close(self):
        if self._in_tx:
            try:
                self._conn.execute("ROLLBACK")
            except Exception:
                pass
            self._in_tx = False
        self._conn.close()


class _MySQLConnWrapper:
    def __init__(self, raw_conn):
        self.backend = "mysql"
        self._conn = raw_conn

    def cursor(self, dictionary=False):
        return self._conn.cursor(dictionary=dictionary)

    def begin_immediate(self):
        self._conn.start_transaction()

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def init_sqlite_schema(path: str | None = None):
    target = path or config.SQLITE_PATH
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    schema_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema_sqlite.sql")
    with _SQLITE_LOCK:
        conn = sqlite3.connect(target, timeout=30.0)
        try:
            with open(schema_file, "r", encoding="utf-8") as fh:
                conn.executescript(fh.read())
            conn.commit()
            _INITIALIZED_PATHS.add(os.path.abspath(target))
        finally:
            conn.close()


def get_db():
    backend = get_backend()
    if backend == "mysql":
        if not _HAS_MYSQL:
            raise RuntimeError("DB_BACKEND=mysql requires mysql-connector-python.")
        raw = mysql.connector.connect(**config.MYSQL_CONFIG)
        return _MySQLConnWrapper(raw)

    target = os.path.abspath(config.SQLITE_PATH)
    if target not in _INITIALIZED_PATHS or not os.path.exists(target):
        init_sqlite_schema(target)
    return _SQLiteConnWrapper(target)


def for_update_clause(db) -> str:
    """Return FOR UPDATE for MySQL (SQLite uses BEGIN IMMEDIATE instead)."""
    return "FOR UPDATE" if getattr(db, "backend", "sqlite") == "mysql" else ""
