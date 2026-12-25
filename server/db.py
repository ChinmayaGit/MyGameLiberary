import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

PATH = Path(__file__).parent.parent / "data" / "library.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS games (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, metadata_id TEXT UNIQUE,
  cover_url TEXT, background_url TEXT, description TEXT, release_date TEXT, website TEXT,
  developers TEXT NOT NULL DEFAULT '[]', publishers TEXT NOT NULL DEFAULT '[]',
  genres TEXT NOT NULL DEFAULT '[]', platforms TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'owned', rating INTEGER, hours_played REAL NOT NULL DEFAULT 0,
  favorite INTEGER NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '',
  added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ')));
CREATE TABLE IF NOT EXISTS ownerships (
  id TEXT PRIMARY KEY, game_id TEXT NOT NULL REFERENCES games(id) ON DELETE CASCADE,
  store TEXT NOT NULL DEFAULT '', edition TEXT NOT NULL DEFAULT '', platform TEXT NOT NULL DEFAULT '',
  purchase_date TEXT, purchase_price REAL, currency TEXT,
  ownership_type TEXT NOT NULL DEFAULT 'purchased', source TEXT NOT NULL DEFAULT 'manual');
CREATE INDEX IF NOT EXISTS ownerships_game ON ownerships(game_id);
CREATE TABLE IF NOT EXISTS imports (
  id TEXT PRIMARY KEY, name TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ')));
CREATE TABLE IF NOT EXISTS import_rows (
  id TEXT PRIMARY KEY, import_id TEXT NOT NULL REFERENCES imports(id) ON DELETE CASCADE,
  pos INTEGER NOT NULL, title TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
  metadata_id TEXT, candidates TEXT NOT NULL DEFAULT '[]', note TEXT NOT NULL DEFAULT '',
  keep_duplicate INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS import_rows_import ON import_rows(import_id, pos);
CREATE TABLE IF NOT EXISTS metadata (id TEXT PRIMARY KEY, json TEXT NOT NULL);
"""


def init():
    PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(PATH)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    c.close()


@contextmanager
def db(write=False):
    c = sqlite3.connect(PATH, isolation_level=None, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield c
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise
    finally:
        c.close()


def insert(c, table, row):
    values = [json.dumps(v) if isinstance(v, (list, dict)) else v for v in row.values()]
    c.execute(f"INSERT INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", values)


def update(c, table, id, row):
    """Returns False when the row does not exist. Column names must come from code, never from a request."""
    if not row:
        return c.execute(f"SELECT 1 FROM {table} WHERE id=?", (id,)).fetchone() is not None
    values = [json.dumps(v) if isinstance(v, (list, dict)) else v for v in row.values()]
    sets = ",".join(f"{k}=?" for k in row)
    return c.execute(f"UPDATE {table} SET {sets} WHERE id=?", (*values, id)).rowcount > 0
