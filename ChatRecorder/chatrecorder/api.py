"""Cross-plugin query API (F12).

Module-level functions that open their own read-only database connection per
call.  Each function returns plain dicts/lists/str (JSON-safe).  Other MWRC
plugins can import and call these directly.

All functions accept an optional *plugin_dir* parameter that defaults to the
directory containing this file.  This makes the module testable by allowing
callers to point at a temporary directory.
"""

from __future__ import annotations

from pathlib import Path

from .db import ChatDB, db_path_for_uin, list_users
from .gui.connection import open_readonly_db
from .paths import PLUGIN_DIR

# Default plugin directory (this file's parent).
_DEFAULT_PLUGIN_DIR = PLUGIN_DIR


def _resolve_plugin_dir(plugin_dir: Path | str | None = None) -> Path:
    """Return the effective plugin directory."""
    if plugin_dir is None:
        return _DEFAULT_PLUGIN_DIR
    return Path(plugin_dir)


def _open_db(uin: int, plugin_dir: Path) -> ChatDB:
    """Open a read-only ChatDB for *uin*, raising ValueError if missing."""
    db_path = db_path_for_uin(plugin_dir, uin)
    import os

    if not os.path.exists(db_path):
        raise ValueError(f"no database for uin {uin}")
    return open_readonly_db(db_path)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def list_accounts(plugin_dir: Path | str | None = None) -> list[dict]:
    """Return ``[{uin, db_path}, ...]`` for every per-user database."""
    pd = _resolve_plugin_dir(plugin_dir)
    result: list[dict] = []
    for uin, db_path in list_users(pd):
        result.append({"uin": uin, "db_path": db_path})
    return result


def get_messages(
    uin: int,
    plugin_dir: Path | str | None = None,
    limit: int = 50,
    **filters,
) -> dict:
    """Return ``{total, messages}`` for the given *uin*.

    *filters* are forwarded to ``ChatDB.get_history`` (player, since, until,
    chat_type, room_id, session_id, session_type, direction, reverse).
    """
    pd = _resolve_plugin_dir(plugin_dir)
    db = _open_db(uin, pd)
    try:
        return db.get_history(limit=limit, **filters)
    finally:
        db.close()


def search(
    uin: int,
    keyword: str,
    plugin_dir: Path | str | None = None,
    **filters,
) -> list[dict]:
    """Search messages for *keyword* in the given user's database."""
    pd = _resolve_plugin_dir(plugin_dir)
    db = _open_db(uin, pd)
    try:
        return db.search(keyword, **filters)
    finally:
        db.close()


def get_players(
    uin: int,
    plugin_dir: Path | str | None = None,
    query: str | None = None,
    limit: int = 100,
) -> list[dict]:
    """Return players for *uin*, optionally filtered by *query* substring."""
    pd = _resolve_plugin_dir(plugin_dir)
    db = _open_db(uin, pd)
    try:
        if query:
            return db.search_players(query, limit=limit)
        return db.list_players(limit=limit)
    finally:
        db.close()


def get_stats(uin: int, plugin_dir: Path | str | None = None, **filters) -> dict:
    """Return combined stats: player_stats, time_stats, message_count."""
    pd = _resolve_plugin_dir(plugin_dir)
    db = _open_db(uin, pd)
    try:
        return {
            "player_stats": db.get_player_stats(**filters),
            "time_stats": db.get_time_stats(**filters),
            "message_count": db.get_message_count(**filters),
        }
    finally:
        db.close()


def get_relationships(
    uin: int,
    plugin_dir: Path | str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 100,
) -> list[dict]:
    """Return private-chat relationship pairs."""
    pd = _resolve_plugin_dir(plugin_dir)
    db = _open_db(uin, pd)
    try:
        return db.get_relationship_pairs(since=since, until=until, limit=limit)
    finally:
        db.close()


def get_heatmap(
    uin: int,
    plugin_dir: Path | str | None = None,
    **filters,
) -> list[dict]:
    """Return activity heatmap data ``[{weekday, hour, count}]``."""
    pd = _resolve_plugin_dir(plugin_dir)
    db = _open_db(uin, pd)
    try:
        return db.get_activity_heatmap(**filters)
    finally:
        db.close()


def get_session_summary(
    uin: int,
    session_id: int,
    plugin_dir: Path | str | None = None,
) -> dict:
    """Build and return the session summary for *session_id*."""
    pd = _resolve_plugin_dir(plugin_dir)
    db = _open_db(uin, pd)
    try:
        return db.build_session_summary(session_id)
    finally:
        db.close()


def export_messages(
    uin: int,
    plugin_dir: Path | str | None = None,
    **filters,
) -> str:
    """Return the enriched JSON export string (same shape as ``export_json``)."""
    pd = _resolve_plugin_dir(plugin_dir)
    db = _open_db(uin, pd)
    try:
        return db.export_messages_json(**filters)
    finally:
        db.close()
