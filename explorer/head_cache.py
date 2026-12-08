"""Persistent, versioned JSON storage shared by the viewer's independent caches."""

from contextlib import closing, contextmanager
import gzip
import config
import json
from pathlib import Path
import sqlite3
import threading

CACHE_PATH = config.cache_dir() / "bro-heads.sqlite3"
CACHE_VERSION = 1


_SCHEMA_READY: set[str] = set()
_SCHEMA_LOCK = threading.Lock()


def _ensure_schema(path: Path) -> None:
    """Create the tables once per process and database file.

    Doing this on every connection made each cache *lookup* a write transaction (the
    INSERT OR IGNORE below), so parallel lookups queued behind one another: ~0.2-0.3 s each,
    seconds per request even when everything was cached.
    """
    key = str(path)
    if key in _SCHEMA_READY and path.exists():
        return
    with _SCHEMA_LOCK:
        if key in _SCHEMA_READY and path.exists():
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path, timeout=30)) as database, database:
            # Write-ahead logging: readers never wait for a writer (persistent per file).
            database.execute("PRAGMA journal_mode=WAL")
            database.execute(
                "CREATE TABLE IF NOT EXISTS cache_state (id INTEGER PRIMARY KEY CHECK (id=1), generation INTEGER NOT NULL)"
            )
            database.execute("INSERT OR IGNORE INTO cache_state VALUES (1, 0)")
            database.execute(
                "CREATE TABLE IF NOT EXISTS entries (version INTEGER, namespace TEXT, key TEXT, "
                "retrieved TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY (version, namespace, key))"
            )
        _SCHEMA_READY.add(key)


@contextmanager
def connection(path: Path | None = None):
    path = CACHE_PATH if path is None else path
    _ensure_schema(path)
    with closing(sqlite3.connect(path, timeout=30)) as database, database:
        yield database


def load(namespace: str, key: str, *, path: Path | None = None) -> tuple[dict | list | None, str | None, int]:
    with connection(path) as database:
        generation = database.execute("SELECT generation FROM cache_state WHERE id=1").fetchone()[0]
        row = database.execute(
            "SELECT retrieved, data FROM entries WHERE version=? AND namespace=? AND key=?",
            (CACHE_VERSION, namespace, key),
        ).fetchone()
    if row is None:
        return None, None, generation
    data = json.loads(gzip.decompress(row[1]))
    if not isinstance(data, (dict, list)):
        raise ValueError(f"Invalid cache entry: {namespace}/{key}. Refresh the corresponding viewer cache.")
    return data, row[0], generation


def store(namespace: str, key: str, data: dict | list, retrieved: str, generation: int, *, path: Path | None = None) -> None:
    encoded = gzip.compress(json.dumps(data, allow_nan=False).encode("utf-8"))
    with connection(path) as database:
        # A manual refresh invalidates writes from requests already running before it.
        database.execute(
            "INSERT OR REPLACE INTO entries (version, namespace, key, retrieved, data) "
            "SELECT ?, ?, ?, ?, ? WHERE (SELECT generation FROM cache_state WHERE id=1)=?",
            (CACHE_VERSION, namespace, key, retrieved, encoded, generation),
        )


def load_many(namespace: str, keys: list[str], *, path: Path | None = None) -> tuple[dict, int]:
    """Several entries of one namespace in one query: ({key: data}, generation); missing keys omitted."""
    found = {}
    with connection(path) as database:
        generation = database.execute("SELECT generation FROM cache_state WHERE id=1").fetchone()[0]
        for start in range(0, len(keys), 500):  # stay well under SQLite's bound-parameter limit
            chunk = keys[start:start + 500]
            rows = database.execute(
                f"SELECT key, data FROM entries WHERE version=? AND namespace=? AND key IN ({','.join('?' * len(chunk))})",
                (CACHE_VERSION, namespace, *chunk),
            ).fetchall()
            for key, blob in rows:
                data = json.loads(gzip.decompress(blob))
                if not isinstance(data, (dict, list)):
                    raise ValueError(f"Invalid cache entry: {namespace}/{key}. Refresh the corresponding viewer cache.")
                found[key] = data
    return found, generation


def store_many(namespace: str, items: dict, retrieved: str, generation: int, *, path: Path | None = None) -> None:
    """Store several entries in one transaction (skipped as a whole if a refresh intervened)."""
    rows = [(CACHE_VERSION, namespace, key, retrieved, gzip.compress(json.dumps(data, allow_nan=False).encode("utf-8")), generation)
            for key, data in items.items()]
    with connection(path) as database:
        database.executemany(
            "INSERT OR REPLACE INTO entries (version, namespace, key, retrieved, data) "
            "SELECT ?, ?, ?, ?, ? WHERE (SELECT generation FROM cache_state WHERE id=1)=?",
            rows,
        )


def clear(*, path: Path | None = None) -> int:
    with connection(path) as database:
        count = database.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        database.execute("UPDATE cache_state SET generation=generation+1 WHERE id=1")
        database.execute("DELETE FROM entries")
    return count
