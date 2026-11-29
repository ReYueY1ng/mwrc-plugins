"""Read-only SQLite wrapper for GUI access to the ChatRecorder database.

The main ChatDB.__init__ performs write operations (DROP/CREATE/ALTER/UPDATE)
during schema migration.  A GUI must open the DB strictly read-only while the
MWRC server may be concurrently writing (WAL mode).  This module provides a
factory that bypasses __init__ and opens the connection with SQLite's URI-based
read-only mode (``?mode=ro``), which is compatible with WAL databases and
allows concurrent reads from separate connections.
"""

import contextlib
import sqlite3

from ..db import ChatDB, list_users


def open_readonly_db(db_path: str) -> ChatDB:
    """Return a ChatDB instance that opens *db_path* in read-only mode.

    The returned object has a fully functional query layer (all ``get_*``,
    ``search``, ``stream_new``, etc. methods) but any write operation will
    raise ``sqlite3.OperationalError``.

    Args:
        db_path: Absolute path to the SQLite database file.

    Returns:
        A ``ChatDB`` instance backed by a read-only connection.
    """
    db: ChatDB = ChatDB.__new__(ChatDB)
    db.db_path = db_path
    db.conn = sqlite3.connect(
        f"file:{db_path}?mode=ro",
        uri=True,
        check_same_thread=False,
    )
    db.conn.row_factory = sqlite3.Row
    db._closed = False
    return db


def open_writable_db(db_path: str) -> ChatDB:
    """Return a ChatDB instance with write access (for bookmark add/remove).

    Uses a separate connection so the main read-only GUI connection is
    unaffected.  WAL mode allows concurrent reads from the read-only
    connection while this one writes.
    """
    db: ChatDB = ChatDB.__new__(ChatDB)
    db.db_path = db_path
    db.conn = sqlite3.connect(db_path, check_same_thread=False)
    db.conn.row_factory = sqlite3.Row
    db._closed = False
    return db


def open_all_readonly(plugin_dir: str) -> list[tuple[int, str, ChatDB]]:
    """Open a read-only connection to every per-user DB.

    Returns:
        List of ``(uin, db_path, ChatDB)`` tuples, one per user DB found in
        *plugin_dir*.  Each ``ChatDB`` is opened in read-only mode (``?mode=ro``).
    """
    result: list[tuple[int, str, ChatDB]] = []
    for uin, db_path in list_users(plugin_dir):
        try:
            db = open_readonly_db(db_path)
            result.append((uin, db_path, db))
        except Exception:
            from loguru import logger

            logger.exception("open_all_readonly: failed to open {}", db_path)
    return result


def close_all(dbs: list[tuple[int, str, ChatDB]]) -> None:
    """Close every connection opened by :func:`open_all_readonly`."""
    for _uin, _path, db in dbs:
        with contextlib.suppress(Exception):
            db.close()
