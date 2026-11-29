import csv
import json
import os
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path

from loguru import logger

DEFAULT_DB_NAME = "chat_records.db"


def classify_chat_type(msgtype: int, team_id: int) -> tuple[int, str]:
    """Map a raw chat msgtype + team_id to (chat_type, session_type).

    msgtype=3 is ambiguous: team messages (sent only by the ON_TEAM_MSG_RECIVE /
    reqTeamChat hooks in client.lua) always carry a team_id, while FRIEND
    private chats forwarded by the MWRC core's ChatContentFrameEvent hook are
    also msgtype=3 but WITHOUT team_id. Routing by team_id presence prevents
    friend chats from landing in team sessions.
    """
    if team_id:
        return 3, "team"
    if msgtype == 3:
        return 1, "friend"
    chat_type_map = {0: 0, 1: 5, 2: 5, 5: 0}
    chat_type = chat_type_map.get(msgtype, 0)
    return chat_type, ("room" if chat_type in (0, 5) else "system")


def db_path_for_uin(plugin_dir, uin):
    """Return the per-user DB file path for the given UIN."""
    return str(Path(plugin_dir) / f"chat_records_{uin}.db")


def list_users(plugin_dir):
    """Return [(uin, db_path), ...] for all per-user DBs found in plugin_dir.

    The legacy single-file DB (chat_records.db) is not listed here; it is
    migrated to the first logged-in user on startup.
    """
    users = []
    for p in sorted(Path(plugin_dir).glob("chat_records_*.db")):
        try:
            uin = int(p.stem.rsplit("_", 1)[-1])
        except ValueError:
            continue
        users.append((uin, str(p)))
    return users


def resolve_db_path(plugin_dir, uin=None):
    """Pick the DB file to use.

    - uin given: use the per-user file (returned even if it does not exist yet,
      so callers can create it), falling back to the legacy file if the per-user
      file is missing and the legacy file still exists.
    - uin None: auto-detect — the single per-user DB if exactly one exists,
      the legacy file if present, otherwise None (ambiguous or nothing to use).
    """
    plugin_dir = Path(plugin_dir)
    if uin:
        per_user = plugin_dir / f"chat_records_{uin}.db"
        if per_user.exists():
            return str(per_user)
        legacy = plugin_dir / DEFAULT_DB_NAME
        if legacy.exists():
            return str(legacy)
        return str(per_user)

    per_user_dbs = sorted(plugin_dir.glob("chat_records_*.db"))
    if len(per_user_dbs) == 1:
        return str(per_user_dbs[0])
    if len(per_user_dbs) > 1:
        return None
    legacy = plugin_dir / DEFAULT_DB_NAME
    if legacy.exists():
        return str(legacy)
    return None


def migrate_legacy_single_db(plugin_dir, uin):
    """Rename the legacy chat_records.db to chat_records_<uin>.db.

    Called on the first login when no per-user DB exists yet. Checkpoints the
    WAL before moving so no committed data is left behind in -wal/-shm files.
    Returns the new path, or None if there was nothing to migrate.
    """
    plugin_dir = Path(plugin_dir)
    legacy = plugin_dir / DEFAULT_DB_NAME
    target = plugin_dir / f"chat_records_{uin}.db"
    if not legacy.exists() or target.exists():
        return None
    try:
        conn = sqlite3.connect(str(legacy))
        try:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            conn.close()
        os.replace(str(legacy), str(target))
        for suffix in ("-wal", "-shm"):
            src = Path(str(legacy) + suffix)
            if src.exists():
                os.replace(str(src), str(target) + suffix)
        logger.info(f"ChatDB: migrated legacy {DEFAULT_DB_NAME} -> {target.name} (uin={uin})")
        return str(target)
    except Exception:
        logger.exception("ChatDB: legacy migration failed")
        return None


def _parse_date(date_str):
    """Parse date strings in various formats.

    Supports: YYYY-MM-DD, 'today', 'yesterday', 'Nd' (N days ago),
    'Nw' (N weeks ago), 'Nm' (N months ago).
    Returns a datetime object.
    """
    if isinstance(date_str, datetime):
        return date_str

    if not date_str:
        return None

    s = str(date_str).strip().lower()
    now = datetime.now()

    if s == "today":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if s == "yesterday":
        return (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)

    # Relative: Nd, Nw, Nm
    if s.endswith("d") and s[:-1].isdigit():
        return now - timedelta(days=int(s[:-1]))
    if s.endswith("w") and s[:-1].isdigit():
        return now - timedelta(weeks=int(s[:-1]))
    if s.endswith("m") and s[:-1].isdigit():
        return now - timedelta(days=int(s[:-1]) * 30)

    # Try ISO formats
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue

    raise ValueError(f"Cannot parse date: {date_str!r}")


def _local_to_utc(dt):
    """Format a local (naive or aware) datetime as the UTC storage string."""
    return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _where(conditions):
    """Build a WHERE clause (or '') from a condition list."""
    if not conditions:
        return ""
    return "WHERE " + " AND ".join(conditions)


def _utc_now():
    """Current time as the canonical UTC string 'YYYY-MM-DD HH:MM:SS'."""
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _ts_from_unix(ts):
    """Convert a Unix timestamp (seconds) to the canonical UTC string."""
    return datetime.fromtimestamp(ts, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")


class ChatDB:
    conn: sqlite3.Connection

    def __init__(self, db_path):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._closed = False
        self._create_tables()
        logger.info(f"ChatDB opened: {db_path}")

    def _table_exists(self, name):
        row = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (name,),
        ).fetchone()
        return row is not None

    def _create_tables(self):
        c = self.conn
        # Drop pre-schema tables from the very first versions
        c.executescript("""
            DROP TABLE IF EXISTS chat_messages;
            DROP TABLE IF EXISTS sessions;
        """)

        # Migration: the old schema split messages across room_messages,
        # friend_messages and team_messages. Merge them into one `messages`
        # table (the query layer already synthesized that shape via UNION ALL).
        legacy = [
            t
            for t in ("room_messages", "friend_messages", "team_messages")
            if self._table_exists(t)
        ]
        has_messages = self._table_exists("messages")
        if legacy and not has_messages:
            self._migrate_message_tables(legacy)
        elif has_messages and legacy:
            for t in legacy:
                c.execute(f"DROP TABLE IF EXISTS {t}")

        c.executescript("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                uin INTEGER NOT NULL,
                playername TEXT NOT NULL,
                message TEXT NOT NULL,
                message_type TEXT NOT NULL DEFAULT 'room',
                session_id INTEGER DEFAULT 0,
                chat_type INTEGER DEFAULT 0,
                msgtype INTEGER DEFAULT 0,
                room_id INTEGER DEFAULT 0,
                room_name TEXT DEFAULT '',
                host_uin INTEGER DEFAULT 0,
                des_uin INTEGER DEFAULT 0,
                direction TEXT DEFAULT 'incoming'
            );

            CREATE TABLE IF NOT EXISTS room_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER DEFAULT 0,
                room_name TEXT DEFAULT '',
                host_uin INTEGER DEFAULT 0,
                start_time DATETIME DEFAULT CURRENT_TIMESTAMP,
                end_time DATETIME,
                status TEXT DEFAULT 'active'
            );

            CREATE TABLE IF NOT EXISTS team_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                team_id INTEGER DEFAULT 0,
                start_time DATETIME DEFAULT CURRENT_TIMESTAMP,
                end_time DATETIME,
                status TEXT DEFAULT 'active'
            );

            CREATE TABLE IF NOT EXISTS room_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                room_id INTEGER DEFAULT 0,
                room_name TEXT DEFAULT '',
                event_type TEXT NOT NULL,
                session_id INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS friends (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uin INTEGER NOT NULL UNIQUE,
                playername TEXT NOT NULL,
                is_online BOOLEAN DEFAULT 0,
                first_seen DATETIME DEFAULT CURRENT_TIMESTAMP,
                last_seen DATETIME DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS friend_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                uin INTEGER NOT NULL,
                playername TEXT DEFAULT '',
                event_type TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_messages_timestamp ON messages(timestamp);
            CREATE INDEX IF NOT EXISTS idx_messages_playername ON messages(playername);
            CREATE INDEX IF NOT EXISTS idx_messages_uin ON messages(uin);
            CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);
            CREATE INDEX IF NOT EXISTS idx_messages_type ON messages(message_type);
            CREATE INDEX IF NOT EXISTS idx_messages_room ON messages(room_id);
            CREATE INDEX IF NOT EXISTS idx_messages_type_ts ON messages(message_type, timestamp);
            CREATE INDEX IF NOT EXISTS idx_friends_uin ON friends(uin);
            CREATE INDEX IF NOT EXISTS idx_friend_events_timestamp ON friend_events(timestamp);
            CREATE INDEX IF NOT EXISTS idx_friend_events_uin ON friend_events(uin);

            CREATE TABLE IF NOT EXISTS bookmarks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL,
                message_type TEXT NOT NULL,
                playername TEXT DEFAULT '',
                message TEXT DEFAULT '',
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(message_id, message_type)
            );

            CREATE TABLE IF NOT EXISTS players (
                uin INTEGER PRIMARY KEY,
                current_name TEXT NOT NULL DEFAULT '',
                first_seen DATETIME DEFAULT CURRENT_TIMESTAMP,
                last_seen DATETIME DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS player_name_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                uin INTEGER NOT NULL,
                name TEXT NOT NULL,
                from_ts DATETIME,
                to_ts DATETIME
            );
            CREATE INDEX IF NOT EXISTS idx_pnh_uin ON player_name_history(uin);

            CREATE TABLE IF NOT EXISTS room_members (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                room_id INTEGER DEFAULT 0,
                room_name TEXT DEFAULT '',
                session_id INTEGER DEFAULT 0,
                uin INTEGER NOT NULL,
                playername TEXT NOT NULL,
                enter_ts DATETIME DEFAULT CURRENT_TIMESTAMP,
                leave_ts DATETIME
            );
            CREATE INDEX IF NOT EXISTS idx_rm_room ON room_members(room_id, session_id);
            CREATE INDEX IF NOT EXISTS idx_rm_uin ON room_members(uin);

            CREATE TABLE IF NOT EXISTS session_summaries (
                session_id INTEGER PRIMARY KEY,
                session_type TEXT NOT NULL DEFAULT 'room',
                room_id INTEGER DEFAULT 0,
                room_name TEXT DEFAULT '',
                start_time DATETIME,
                end_time DATETIME,
                message_count INTEGER DEFAULT 0,
                player_count INTEGER DEFAULT 0,
                top_players TEXT DEFAULT '[]',
                longest_silence INTEGER DEFAULT 0,
                first_message TEXT DEFAULT '',
                last_message TEXT DEFAULT '',
                summary TEXT DEFAULT ''
            );
        """)

        # Migration: friends.removed_at supports two-phase list reconciliation
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(friends)").fetchall()}
        if "removed_at" not in cols:
            self.conn.execute("ALTER TABLE friends ADD COLUMN removed_at DATETIME")
            self.conn.commit()

        self._normalize_timestamps()

    def _normalize_timestamps(self):
        """Unify every timestamp column to 'YYYY-MM-DD HH:MM:SS' (UTC).

        Historical rows were written in several formats (with microseconds,
        timezone offsets, or a 'T' separator); all are UTC, so stripping the
        suffix with substr is lossless. The value-comparison guard makes the
        migration idempotent. Runs on every open, costs ~nothing once done.
        """
        columns = {
            "messages": ("timestamp",),
            "room_sessions": ("start_time", "end_time"),
            "team_sessions": ("start_time", "end_time"),
            "room_events": ("timestamp",),
            "friends": ("first_seen", "last_seen", "removed_at"),
            "friend_events": ("timestamp",),
            "bookmarks": ("timestamp", "created_at"),
            "players": ("first_seen", "last_seen"),
            "player_name_history": ("from_ts", "to_ts"),
            "room_members": ("enter_ts", "leave_ts"),
            "session_summaries": ("start_time", "end_time"),
        }
        for table, table_cols in columns.items():
            if not self._table_exists(table):
                continue
            for col in table_cols:
                self.conn.execute(
                    f"UPDATE {table} SET {col} = "
                    f"substr({col}, 1, 10) || ' ' || substr({col}, 12, 8) "
                    f"WHERE {col} GLOB '????-??-??[ T]*' "
                    f"AND substr({col}, 1, 10) || ' ' || substr({col}, 12, 8) != {col}"
                )
        self.conn.commit()

    def _migrate_message_tables(self, legacy):
        """Copy room/friend/team_messages into the unified `messages` table.

        Rows are copied in id order so the new globally-unique ids keep the
        same relative order within each type (used to remap bookmarks).
        """
        c = self.conn
        c.executescript("""
            CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
                uin INTEGER NOT NULL,
                playername TEXT NOT NULL,
                message TEXT NOT NULL,
                message_type TEXT NOT NULL DEFAULT 'room',
                session_id INTEGER DEFAULT 0,
                chat_type INTEGER DEFAULT 0,
                msgtype INTEGER DEFAULT 0,
                room_id INTEGER DEFAULT 0,
                room_name TEXT DEFAULT '',
                host_uin INTEGER DEFAULT 0,
                des_uin INTEGER DEFAULT 0,
                direction TEXT DEFAULT 'incoming'
            );
        """)
        counts = {}
        if "room_messages" in legacy:
            cur = c.execute("""
                INSERT INTO messages
                    (timestamp, uin, playername, message, message_type, session_id,
                     chat_type, msgtype, room_id, room_name, host_uin)
                SELECT timestamp, uin, playername, message, 'room', session_id,
                       chat_type, msgtype, room_id, room_name, host_uin
                FROM room_messages ORDER BY id
            """)
            counts["room"] = cur.rowcount
        if "friend_messages" in legacy:
            cur = c.execute("""
                INSERT INTO messages
                    (timestamp, uin, playername, message, message_type, session_id,
                     chat_type, msgtype, room_id, room_name, host_uin, des_uin, direction)
                SELECT timestamp, uin, playername, message, 'friend', 0,
                       1, 0, 0, '', 0, des_uin, direction
                FROM friend_messages ORDER BY id
            """)
            counts["friend"] = cur.rowcount
        if "team_messages" in legacy:
            cur = c.execute("""
                INSERT INTO messages
                    (timestamp, uin, playername, message, message_type, session_id,
                     chat_type, msgtype, room_id, room_name, host_uin)
                SELECT timestamp, uin, playername, message, 'team', session_id,
                       3, msgtype, 0, '', 0
                FROM team_messages ORDER BY id
            """)
            counts["team"] = cur.rowcount
        self._remap_bookmarks(counts)
        for t in legacy:
            c.execute(f"DROP TABLE IF EXISTS {t}")
        c.commit()
        logger.info(
            f"ChatDB: migrated message tables -> messages "
            f"(room={counts.get('room', 0)}, friend={counts.get('friend', 0)}, "
            f"team={counts.get('team', 0)})"
        )

    def _remap_bookmarks(self, counts):
        """Rewrite bookmark message_ids from old per-table ids to merged ids.

        Insertion order within each type is preserved, so old id k of type t
        maps to (sum of row counts of earlier types) + k.
        """
        if not self._table_exists("bookmarks"):
            return
        offsets = {"room": 0}
        offset = counts.get("room", 0)
        offsets["friend"] = offset
        offset += counts.get("friend", 0)
        offsets["team"] = offset
        rows = self.conn.execute("SELECT id, message_id, message_type FROM bookmarks").fetchall()
        if not rows:
            return
        for row in rows:
            off = offsets.get(row["message_type"])
            if off is None:
                continue
            new_id = off + row["message_id"]
            self.conn.execute(
                "UPDATE bookmarks SET message_id = ? WHERE id = ?",
                (new_id, row["id"]),
            )
        logger.info(f"ChatDB: remapped {len(rows)} bookmarks to merged message ids")

    def _row_to_dict(self, row):
        """Convert a sqlite3.Row to dict, keeping the legacy row contract.

        The old UNION ALL queries exposed both `message_type` and `session_type`
        (same value); the merged table stores only message_type, so re-add
        session_type for consumers that still read it.
        """
        d = dict(row)
        d.setdefault("session_type", d.get("message_type", ""))
        return d

    def close(self):
        if self._closed:
            return
        self._closed = True
        self.conn.close()
        logger.info("ChatDB closed")

    def insert(
        self,
        uin,
        playername,
        message,
        msgtype=0,
        chat_type=None,
        room_id=0,
        room_name="",
        host_uin=0,
        session_id=0,
        session_type="room",
        direction="incoming",
        des_uin=0,
        timestamp=None,
    ):
        if timestamp is None:
            timestamp = _utc_now()
        elif isinstance(timestamp, datetime):
            timestamp = timestamp.strftime("%Y-%m-%d %H:%M:%S")

        if session_type == "friend":
            ct = chat_type if chat_type is not None else 1
        elif session_type == "team":
            ct = chat_type if chat_type is not None else 3
        else:
            session_type = "room"
            ct = chat_type if chat_type is not None else (5 if msgtype in (1, 2) else 0)

        cur = self.conn.execute(
            """INSERT INTO messages
               (uin, playername, message, message_type, session_id, chat_type,
                msgtype, room_id, room_name, host_uin, des_uin, direction, timestamp)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                uin,
                playername,
                message,
                session_type,
                session_id,
                ct,
                msgtype,
                room_id,
                room_name,
                host_uin,
                des_uin,
                direction,
                timestamp,
            ),
        )
        self.conn.commit()
        msg_id = cur.lastrowid
        logger.debug(f"ChatDB: inserted message id={msg_id} player={playername!r} room={room_id}")
        return msg_id

    def insert_event(
        self,
        room_id=0,
        room_name="",
        event_type="",
        session_id=0,
    ):
        cur = self.conn.execute(
            """INSERT INTO room_events
               (room_id, room_name, event_type, session_id)
               VALUES (?, ?, ?, ?)""",
            (room_id, room_name, event_type, session_id),
        )
        self.conn.commit()
        event_id = cur.lastrowid
        logger.debug(f"ChatDB: inserted event id={event_id} type={event_type!r} room={room_id}")
        return event_id

    def get_or_create_session(
        self, session_type, room_id=0, team_id=0, des_uin=0, room_name="", host_uin=0
    ):
        if session_type == "team":
            row = self.conn.execute(
                """SELECT id FROM team_sessions
                   WHERE team_id = ?
                     AND end_time IS NULL
                   ORDER BY id DESC LIMIT 1""",
                (team_id,),
            ).fetchone()
            if row:
                logger.debug(f"ChatDB: found active session id={row['id']}")
                return row["id"]
            cur = self.conn.execute(
                "INSERT INTO team_sessions (team_id) VALUES (?)",
                (team_id,),
            )
        else:
            row = self.conn.execute(
                """SELECT id FROM room_sessions
                   WHERE room_id = ?
                     AND end_time IS NULL
                   ORDER BY id DESC LIMIT 1""",
                (room_id,),
            ).fetchone()
            if row:
                logger.debug(f"ChatDB: found active session id={row['id']}")
                return row["id"]
            cur = self.conn.execute(
                "INSERT INTO room_sessions (room_id, room_name, host_uin) VALUES (?, ?, ?)",
                (room_id, room_name, host_uin),
            )
        self.conn.commit()
        session_id = cur.lastrowid
        logger.debug(f"ChatDB: created session id={session_id} type={session_type!r}")
        return session_id

    def close_session(self, session_id, session_type="room"):
        now = _utc_now()
        if session_type == "team":
            self.conn.execute(
                "UPDATE team_sessions SET end_time = ?, status = 'closed' "
                "WHERE id = ? AND end_time IS NULL",
                (now, session_id),
            )
        else:
            self.conn.execute(
                "UPDATE room_sessions SET end_time = ?, status = 'closed' "
                "WHERE id = ? AND end_time IS NULL",
                (now, session_id),
            )
        self.conn.commit()
        logger.debug(f"ChatDB: closed session id={session_id}")

    def close_active_sessions(self):
        now = _utc_now()
        self.conn.execute(
            "UPDATE room_sessions SET end_time = ?, status = 'closed' WHERE end_time IS NULL",
            (now,),
        )
        self.conn.execute(
            "UPDATE team_sessions SET end_time = ?, status = 'closed' WHERE end_time IS NULL",
            (now,),
        )
        self.conn.commit()
        logger.debug("ChatDB: closed all active sessions")

    def _build_filters(
        self,
        since=None,
        until=None,
        room_id=None,
        session_id=None,
        session_type=None,
        direction=None,
        player=None,
        chat_type=None,
    ):
        """Build filter dict from common filter arguments."""
        filters = {}
        if player:
            filters["player"] = player
        if chat_type is not None:
            filters["chat_type"] = chat_type
        if since:
            filters["since"] = since
        if until:
            filters["until"] = until
        if room_id is not None:
            filters["room_id"] = room_id
        if session_id is not None:
            filters["session_id"] = session_id
        if session_type is not None:
            filters["session_type"] = session_type
        if direction is not None:
            filters["direction"] = direction
        return filters

    def _build_message_filters(self, filters):
        """Build WHERE conditions for the unified messages table.

        Keeps the legacy direction semantics: room/team messages are always
        incoming, so 'outgoing' and 'all' only apply to friend messages.
        """
        conditions = []
        params = []
        if filters.get("player"):
            conditions.append("playername = ?")
            params.append(filters["player"])
        if filters.get("chat_type") is not None:
            conditions.append("chat_type = ?")
            params.append(filters["chat_type"])
        if filters.get("since"):
            dt = _parse_date(filters["since"])
            if dt:
                conditions.append("timestamp >= ?")
                params.append(_local_to_utc(dt))
        if filters.get("until"):
            dt = _parse_date(filters["until"])
            if dt:
                # Date-only until covers the whole local day (exclusive end).
                if isinstance(filters["until"], str) and len(filters["until"].strip()) == 10:
                    conditions.append("timestamp < ?")
                    dt = dt + timedelta(days=1)
                else:
                    conditions.append("timestamp <= ?")
                params.append(_local_to_utc(dt))
        if filters.get("room_id") is not None:
            conditions.append("room_id = ?")
            params.append(filters["room_id"])
        if filters.get("session_id") is not None:
            conditions.append("session_id = ?")
            params.append(filters["session_id"])
        if filters.get("session_type") is not None:
            conditions.append("message_type = ?")
            params.append(filters["session_type"])

        direction = filters.get("direction")
        if direction == "incoming":
            conditions.append("direction = 'incoming'")
        elif direction == "outgoing":
            conditions.append("message_type = 'friend'")
            conditions.append("direction = 'outgoing'")
        elif direction == "all":
            conditions.append("message_type = 'friend'")

        return conditions, params

    def _build_message_query(self, filters=None, order_by="timestamp ASC", limit=None, offset=None):
        if filters is None:
            filters = {}
        conditions, params = self._build_message_filters(filters)
        sql = f"SELECT * FROM messages {_where(conditions)}"
        if order_by:
            sql += f" ORDER BY {order_by}"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        if offset is not None:
            sql += " OFFSET ?"
            params.append(offset)
        return sql, params

    def search(
        self,
        keyword,
        player=None,
        since=None,
        until=None,
        chat_type=None,
        room_id=None,
        session_id=None,
        session_type=None,
        direction=None,
        limit=100,
        offset=0,
    ):
        filters = self._build_filters(
            since=since,
            until=until,
            room_id=room_id,
            session_id=session_id,
            session_type=session_type,
            direction=direction,
            player=player,
            chat_type=chat_type,
        )
        conditions, params = self._build_message_filters(filters)
        conditions.append("message LIKE ?")
        params.append(f"%{keyword}%")
        sql = f"SELECT * FROM messages {_where(conditions)} ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)
        if offset:
            sql += " OFFSET ?"
            params.append(offset)
        rows = self.conn.execute(sql, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def search_count(
        self,
        keyword,
        player=None,
        since=None,
        until=None,
        chat_type=None,
        room_id=None,
        session_id=None,
        session_type=None,
        direction=None,
    ):
        """Return the total number of messages matching *keyword* + filters."""
        filters = self._build_filters(
            since=since,
            until=until,
            room_id=room_id,
            session_id=session_id,
            session_type=session_type,
            direction=direction,
            player=player,
            chat_type=chat_type,
        )
        conditions, params = self._build_message_filters(filters)
        conditions.append("message LIKE ?")
        params.append(f"%{keyword}%")
        row = self.conn.execute(
            f"SELECT COUNT(*) as cnt FROM messages {_where(conditions)}", params
        ).fetchone()
        return row["cnt"]

    def get_history(
        self,
        limit=50,
        offset=0,
        player=None,
        since=None,
        until=None,
        chat_type=None,
        room_id=None,
        session_id=None,
        session_type=None,
        direction=None,
        reverse=False,
    ):
        filters = self._build_filters(
            since=since,
            until=until,
            room_id=room_id,
            session_id=session_id,
            session_type=session_type,
            direction=direction,
            player=player,
            chat_type=chat_type,
        )
        conditions, params = self._build_message_filters(filters)
        where = _where(conditions)
        count_sql = f"SELECT COUNT(*) as cnt FROM messages {where}"
        total = self.conn.execute(count_sql, params).fetchone()["cnt"]
        order_by = "timestamp DESC" if reverse else "timestamp ASC"
        sql, params = self._build_message_query(
            filters=filters, order_by=order_by, limit=limit, offset=offset
        )
        rows = self.conn.execute(sql, params).fetchall()
        messages = [self._row_to_dict(r) for r in rows]
        if reverse:
            messages.reverse()
        return {"total": total, "messages": messages}

    def get_player_stats(
        self,
        since=None,
        until=None,
        chat_type=None,
        room_id=None,
        session_id=None,
        session_type=None,
        player=None,
        direction=None,
    ):
        filters = self._build_filters(
            since=since,
            until=until,
            room_id=room_id,
            session_id=session_id,
            session_type=session_type,
            chat_type=chat_type,
            player=player,
            direction=direction,
        )
        conditions, params = self._build_message_filters(filters)
        agg_sql = (
            f"SELECT playername, uin, COUNT(*) as msg_count "
            f"FROM messages {_where(conditions)} "
            f"GROUP BY playername, uin ORDER BY msg_count DESC"
        )
        rows = self.conn.execute(agg_sql, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_time_stats(
        self,
        interval="hour",
        since=None,
        until=None,
        chat_type=None,
        room_id=None,
        session_id=None,
        session_type=None,
        player=None,
        direction=None,
    ):
        filters = self._build_filters(
            since=since,
            until=until,
            room_id=room_id,
            session_id=session_id,
            session_type=session_type,
            chat_type=chat_type,
            player=player,
            direction=direction,
        )
        conditions, params = self._build_message_filters(filters)

        match interval:
            case "hour":
                fmt = "%Y-%m-%d %H:00:00"
            case "day":
                fmt = "%Y-%m-%d"
            case "week":
                fmt = "%Y-%W"
            case "month":
                fmt = "%Y-%m"
            case _:
                fmt = "%Y-%m-%d %H:00:00"

        agg_sql = (
            f"SELECT strftime('{fmt}', timestamp) as period, "
            f"COUNT(*) as msg_count FROM messages {_where(conditions)} "
            f"GROUP BY period ORDER BY period"
        )
        rows = self.conn.execute(agg_sql, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_top_players(
        self,
        limit=10,
        since=None,
        until=None,
        chat_type=None,
        room_id=None,
        session_id=None,
        session_type=None,
        player=None,
        direction=None,
    ):
        filters = self._build_filters(
            since=since,
            until=until,
            room_id=room_id,
            session_id=session_id,
            session_type=session_type,
            chat_type=chat_type,
            player=player,
            direction=direction,
        )
        conditions, params = self._build_message_filters(filters)
        agg_sql = (
            f"WITH all_msgs AS (SELECT uin, playername, message_type, timestamp "
            f"FROM messages {_where(conditions)}), "
            f"ranked AS ("
            f"  SELECT uin, playername, "
            f"         ROW_NUMBER() OVER ("
            f"             PARTITION BY uin "
            f"             ORDER BY CASE WHEN message_type = 'room' THEN 0 ELSE 1 END, "
            f"                      timestamp DESC"
            f"         ) rn "
            f"  FROM all_msgs"
            f") "
            f"SELECT m.uin, m.msg_count, COALESCE(n.playername, '') as playername "
            f"FROM (SELECT uin, COUNT(*) as msg_count FROM all_msgs GROUP BY uin) m "
            f"LEFT JOIN ranked n ON n.uin = m.uin AND n.rn = 1 "
            f"ORDER BY m.msg_count DESC LIMIT ?"
        )
        params.append(limit)
        rows = self.conn.execute(agg_sql, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_message_count(
        self,
        since=None,
        until=None,
        chat_type=None,
        room_id=None,
        session_id=None,
        session_type=None,
        direction=None,
        player=None,
    ):
        filters = self._build_filters(
            since=since,
            until=until,
            chat_type=chat_type,
            room_id=room_id,
            session_id=session_id,
            session_type=session_type,
            direction=direction,
            player=player,
        )
        conditions, params = self._build_message_filters(filters)
        count_sql = f"SELECT COUNT(*) as cnt FROM messages {_where(conditions)}"
        row = self.conn.execute(count_sql, params).fetchone()
        return row["cnt"]

    def get_rooms(self):
        rows = self.conn.execute(
            """SELECT room_id, room_name, host_uin,
                      COUNT(*) as msg_count,
                      MIN(timestamp) as first_seen,
                      MAX(timestamp) as last_seen
               FROM messages
               WHERE message_type = 'room' AND room_id != 0
               GROUP BY room_id
               ORDER BY msg_count DESC"""
        ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_room_info(self, room_id):
        row = self.conn.execute(
            """SELECT room_id, room_name, host_uin,
                      COUNT(*) as msg_count,
                      COUNT(DISTINCT playername) as unique_players,
                      MIN(timestamp) as first_seen,
                      MAX(timestamp) as last_seen
               FROM messages
               WHERE message_type = 'room' AND room_id = ?""",
            (room_id,),
        ).fetchone()
        if row:
            return self._row_to_dict(row)
        return None

    def get_sessions(self, session_type=None, room_id=None, team_id=None):
        queries = []
        params = []
        if session_type is None or session_type == "room":
            q = (
                "SELECT id, room_id, room_name, host_uin, 0 as team_id, start_time, "
                "end_time, status, 'room' as session_type FROM room_sessions"
            )
            conds = []
            if room_id is not None:
                conds.append("room_id = ?")
                params.append(room_id)
            if conds:
                q += " WHERE " + " AND ".join(conds)
            queries.append(q)
        if session_type is None or session_type == "team":
            q = (
                "SELECT id, 0 as room_id, '' as room_name, 0 as host_uin, team_id, "
                "start_time, end_time, status, 'team' as session_type FROM team_sessions"
            )
            conds = []
            if team_id is not None:
                conds.append("team_id = ?")
                params.append(team_id)
            if conds:
                q += " WHERE " + " AND ".join(conds)
            queries.append(q)
        if not queries:
            return []
        sql = " UNION ALL ".join(queries) + " ORDER BY start_time DESC"
        rows = self.conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def get_session_info(self, session_id):
        row = self.conn.execute(
            "SELECT *, 'room' as session_type FROM room_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if row:
            return dict(row)
        row = self.conn.execute(
            "SELECT *, 'team' as session_type FROM team_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
        if row:
            return dict(row)
        return None

    def get_events(self, room_id=None, session_id=None):
        conditions = []
        params = []
        if room_id is not None:
            conditions.append("room_id = ?")
            params.append(room_id)
        if session_id is not None:
            conditions.append("session_id = ?")
            params.append(session_id)
        where = ""
        if conditions:
            where = "WHERE " + " AND ".join(conditions)
        rows = self.conn.execute(
            f"SELECT * FROM room_events {where} ORDER BY timestamp DESC", params
        ).fetchall()
        return [dict(r) for r in rows]

    def _export_query(self, filters):
        """Build an export query with the legacy column order/shape."""
        conditions, params = self._build_message_filters(filters)
        cols = (
            "id, timestamp, uin, playername, message, session_id, chat_type, "
            "msgtype, room_id, room_name, host_uin, des_uin, direction, "
            "message_type as session_type, message_type"
        )
        sql = f"SELECT {cols} FROM messages {_where(conditions)} ORDER BY timestamp ASC"
        return sql, params

    def export_csv(self, filepath, **filters):
        filter_dict = self._build_filters(**filters)
        sql, params = self._export_query(filter_dict)
        rows = self.conn.execute(sql, params).fetchall()
        if not rows:
            logger.warning("ChatDB export_csv: no rows to export")
            return 0
        fieldnames = rows[0].keys()
        with open(filepath, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for row in rows:
                writer.writerow(dict(row))
        count = len(rows)
        logger.info(f"ChatDB: exported {count} rows to {filepath}")
        return count

    def stream_new(self, since_ids=None, **filters):
        """Generator that yields messages with id greater than the tracked id.

        Optional filter kwargs (player/since/until/chat_type/room_id/
        session_id/session_type/direction) restrict the streamed rows.
        """
        if since_ids is None:
            since_ids = {}
        sid = since_ids.get("messages", 0)
        allowed = {
            "player",
            "since",
            "until",
            "chat_type",
            "room_id",
            "session_id",
            "session_type",
            "direction",
        }
        filter_dict = self._build_filters(**{k: v for k, v in filters.items() if k in allowed})
        conditions, params = self._build_message_filters(filter_dict)
        conditions.append("id > ?")
        params.append(sid)
        rows = self.conn.execute(
            f"SELECT * FROM messages {_where(conditions)} ORDER BY id ASC",
            params,
        ).fetchall()
        for row in rows:
            yield self._row_to_dict(row)

    def _within_seconds(self, ts: str | None, now: str, seconds: int) -> bool:
        """True if *ts* is present and within *seconds* of *now* (both UTC strings)."""
        if not ts:
            return False
        try:
            a = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
            b = datetime.strptime(now, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            return False
        return 0 <= (b - a).total_seconds() <= seconds

    def upsert_friend(self, uin, playername, is_online=False, last_login_time=None):
        """Insert or update a friend record.

        Returns True only when the friend is new or the playername changed.
        Pure online/offline flips return False: they are already logged
        separately via friend_status events, so callers should not emit an
        'add' event for them.

        Dirty-checked: unchanged rows skip the UPDATE + commit entirely, so a
        periodic friend_list sync no longer forces a disk write per friend when
        nothing about them changed.

        last_seen priority:
        1. If last_login_time is provided (from game profile data), use it.
        2. Otherwise, only update last_seen when is_online is True so that
           offline friends retain the timestamp of when they were last online.
           Online heartbeats without profile data update at most once per
           60 seconds.
        """
        now = _utc_now()
        existing = self.conn.execute(
            "SELECT playername, is_online, last_seen, removed_at FROM friends WHERE uin = ?",
            (uin,),
        ).fetchone()
        if existing:
            changed = existing["playername"] != playername
            same_state = bool(existing["is_online"]) == bool(is_online)
            pending_removal = existing["removed_at"] is not None

            if last_login_time and last_login_time > 0:
                new_last_seen = _ts_from_unix(last_login_time)
                dirty = (
                    changed
                    or not same_state
                    or pending_removal
                    or existing["last_seen"] != new_last_seen
                )
                if dirty:
                    self.conn.execute(
                        "UPDATE friends SET playername = ?, is_online = ?, last_seen = ?, "
                        "removed_at = NULL WHERE uin = ?",
                        (playername, is_online, new_last_seen, uin),
                    )
            elif is_online:
                heartbeated = self._within_seconds(existing["last_seen"], now, 60)
                dirty = changed or not same_state or pending_removal or not heartbeated
                if dirty:
                    self.conn.execute(
                        "UPDATE friends SET playername = ?, is_online = ?, last_seen = ?, "
                        "removed_at = NULL WHERE uin = ?",
                        (playername, is_online, now, uin),
                    )
            else:
                dirty = changed or not same_state or pending_removal
                if dirty:
                    self.conn.execute(
                        "UPDATE friends SET playername = ?, is_online = ?, "
                        "removed_at = NULL WHERE uin = ?",
                        (playername, is_online, uin),
                    )
            if dirty:
                self.conn.commit()
        else:
            changed = True
            ls = (
                _ts_from_unix(last_login_time)
                if last_login_time and last_login_time > 0
                else (now if is_online else None)
            )
            self.conn.execute(
                "INSERT INTO friends (uin, playername, is_online, first_seen, last_seen) "
                "VALUES (?, ?, ?, ?, ?)",
                (uin, playername, is_online, now, ls),
            )
            self.conn.commit()
        return changed

    def update_friend_status(self, uin, is_online):
        now = _utc_now()
        if is_online:
            self.conn.execute(
                "UPDATE friends SET is_online = ?, last_seen = ?, removed_at = NULL WHERE uin = ?",
                (is_online, now, uin),
            )
        else:
            self.conn.execute(
                "UPDATE friends SET is_online = ?, removed_at = NULL WHERE uin = ?",
                (is_online, uin),
            )
        self.conn.commit()

    def remove_friend(self, uin):
        self.conn.execute("DELETE FROM friends WHERE uin = ?", (uin,))
        self.conn.commit()

    def insert_friend_event(self, uin, playername, event_type):
        cur = self.conn.execute(
            "INSERT INTO friend_events (uin, playername, event_type) VALUES (?, ?, ?)",
            (uin, playername, event_type),
        )
        self.conn.commit()
        return cur.lastrowid

    def has_friend_message(self, uin, des_uin, message, timestamp, window_seconds=5):
        row = self.conn.execute(
            """SELECT id FROM messages
               WHERE message_type = 'friend'
                 AND (uin = ? AND des_uin = ? AND message = ?)
                 AND ABS(strftime('%s', timestamp) - strftime('%s', ?)) < ?""",
            (uin, des_uin, message, timestamp, window_seconds),
        ).fetchone()
        return row is not None

    def has_similar_message(self, uin, message, timestamp, window_seconds=5):
        """True if a friend chat with the same uin+message exists within the
        time window, ignoring direction/des_uin.

        ChatContentFrameEvent can re-fire the same message multiple times and
        friend_history sync can re-send messages already captured live, so
        on_chat / on_friend_history dedup against this wider match.
        """
        row = self.conn.execute(
            """SELECT id FROM messages
               WHERE chat_type = 1
                 AND uin = ? AND message = ?
                 AND ABS(strftime('%s', timestamp) - strftime('%s', ?)) < ?""",
            (uin, message, timestamp, window_seconds),
        ).fetchone()
        return row is not None

    def get_friends(self, is_online=None):
        if is_online is not None:
            rows = self.conn.execute(
                "SELECT * FROM friends WHERE is_online = ? ORDER BY playername",
                (is_online,),
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM friends ORDER BY playername").fetchall()
        return [dict(r) for r in rows]

    def reconcile_friends(self, uins):
        """Two-phase removal of friends missing from a synced friend list.

        A known friend absent from the incoming list is first marked pending
        (removed_at set). If still absent on a later sync they are deleted and
        a 'remove' event is recorded. Friends who reappear have their pending
        flag cleared. Empty lists are ignored (the list may still be loading).
        Returns the number of friends removed.
        """
        if not uins:
            return 0
        now = _utc_now()
        placeholders = ",".join("?" * len(uins))
        self.conn.execute(
            f"UPDATE friends SET removed_at = NULL "
            f"WHERE removed_at IS NOT NULL AND uin IN ({placeholders})",
            uins,
        )
        rows = self.conn.execute(
            f"SELECT uin, playername, removed_at FROM friends WHERE uin NOT IN ({placeholders})",
            uins,
        ).fetchall()
        removed = 0
        for row in rows:
            if row["removed_at"] is None:
                self.conn.execute(
                    "UPDATE friends SET removed_at = ? WHERE uin = ?",
                    (now, row["uin"]),
                )
            else:
                self.conn.execute("DELETE FROM friends WHERE uin = ?", (row["uin"],))
                self.conn.execute(
                    "INSERT INTO friend_events (uin, playername, event_type) "
                    "VALUES (?, ?, 'remove')",
                    (row["uin"], row["playername"]),
                )
                removed += 1
        self.conn.commit()
        if removed:
            logger.info(f"ChatDB: reconciled {removed} removed friends via list sync")
        return removed

    def get_tree_data(self):
        rooms = self.get_rooms()
        friends_online = self.get_friends(is_online=1)
        friends_offline = self.get_friends(is_online=0)
        team_rows = self.conn.execute(
            """SELECT ts.id, ts.team_id, ts.start_time, ts.end_time, ts.status,
                      COUNT(tm.id) as msg_count
               FROM team_sessions ts
               LEFT JOIN messages tm ON tm.session_id = ts.id AND tm.message_type = 'team'
               GROUP BY ts.id
               ORDER BY ts.start_time DESC"""
        ).fetchall()
        teams = [dict(r) for r in team_rows]
        return {
            "rooms": rooms,
            "friends_online": friends_online,
            "friends_offline": friends_offline,
            "teams": teams,
        }

    def get_context_messages(self, message_id, message_type, before=5, after=5):
        table_map = {"room": "room", "friend": "friend", "team": "team"}
        mtype = table_map.get(message_type)
        if not mtype:
            return {"before": [], "after": [], "target": None}
        target = self.conn.execute(
            "SELECT * FROM messages WHERE id = ? AND message_type = ?",
            (message_id, mtype),
        ).fetchone()
        if not target:
            return {"before": [], "after": [], "target": None}
        before_rows = self.conn.execute(
            "SELECT * FROM messages WHERE id < ? AND message_type = ? ORDER BY id DESC LIMIT ?",
            (message_id, mtype, before),
        ).fetchall()
        before_rows.reverse()
        after_rows = self.conn.execute(
            "SELECT * FROM messages WHERE id > ? AND message_type = ? ORDER BY id ASC LIMIT ?",
            (message_id, mtype, after),
        ).fetchall()
        return {
            "before": [self._row_to_dict(r) for r in before_rows],
            "target": self._row_to_dict(target),
            "after": [self._row_to_dict(r) for r in after_rows],
        }

    def get_keyword_trend(self, keyword, interval="day", **filters):
        filter_dict = self._build_filters(**filters)
        conditions, params = self._build_message_filters(filter_dict)
        conditions.append("message LIKE ?")
        params.append(f"%{keyword}%")
        fmt_map = {
            "hour": "%Y-%m-%d %H:00:00",
            "day": "%Y-%m-%d",
            "week": "%Y-%W",
            "month": "%Y-%m",
        }
        fmt = fmt_map.get(interval, "%Y-%m-%d")
        agg_sql = (
            f"SELECT strftime('{fmt}', timestamp) as period, COUNT(*) as msg_count "
            f"FROM messages {_where(conditions)} GROUP BY period ORDER BY period"
        )
        rows = self.conn.execute(agg_sql, params).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_player_detail(self, uin):
        total = self.conn.execute(
            "SELECT COUNT(*) as cnt FROM messages WHERE uin = ?", (uin,)
        ).fetchone()["cnt"]
        per_type = {"room": 0, "friend": 0, "team": 0}
        type_rows = self.conn.execute(
            "SELECT message_type, COUNT(*) as cnt FROM messages "
            "WHERE uin = ? GROUP BY message_type",
            (uin,),
        ).fetchall()
        for r in type_rows:
            if r["message_type"] in per_type:
                per_type[r["message_type"]] = r["cnt"]
        hour_rows = self.conn.execute(
            """SELECT CAST(strftime('%H', timestamp) AS INTEGER) as hour, COUNT(*) as cnt
               FROM messages WHERE uin = ?
               GROUP BY hour ORDER BY hour""",
            (uin,),
        ).fetchall()
        hours = {r["hour"]: r["cnt"] for r in hour_rows}
        rooms = self.conn.execute(
            """SELECT room_id, room_name, COUNT(*) as msg_count
               FROM messages WHERE uin = ? AND room_id != 0 AND message_type = 'room'
               GROUP BY room_id ORDER BY msg_count DESC LIMIT 10""",
            (uin,),
        ).fetchall()
        recent = self.conn.execute(
            """SELECT id, timestamp, message, message_type
               FROM messages WHERE uin = ?
               ORDER BY timestamp DESC LIMIT 20""",
            (uin,),
        ).fetchall()
        return {
            "total_messages": total,
            "per_type": per_type,
            "active_hours": hours,
            "rooms": [self._row_to_dict(r) for r in rooms],
            "recent_messages": [self._row_to_dict(r) for r in recent],
        }

    def get_session_detail(self, session_id, session_type):
        if session_type == "team":
            info = self.conn.execute(
                "SELECT * FROM team_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if info:
                info = dict(info)
                count = self.conn.execute(
                    "SELECT COUNT(*) as cnt FROM messages "
                    "WHERE session_id = ? AND message_type = 'team'",
                    (session_id,),
                ).fetchone()
                info["msg_count"] = count["cnt"] if count else 0
                players = self.conn.execute(
                    "SELECT COUNT(DISTINCT uin) as cnt FROM messages "
                    "WHERE session_id = ? AND message_type = 'team'",
                    (session_id,),
                ).fetchone()
                info["unique_players"] = players["cnt"] if players else 0
                return info
        else:
            info = self.conn.execute(
                "SELECT * FROM room_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            if info:
                info = dict(info)
                count = self.conn.execute(
                    "SELECT COUNT(*) as cnt FROM messages "
                    "WHERE session_id = ? AND message_type = 'room'",
                    (session_id,),
                ).fetchone()
                info["msg_count"] = count["cnt"] if count else 0
                players = self.conn.execute(
                    "SELECT COUNT(DISTINCT uin) as cnt FROM messages "
                    "WHERE session_id = ? AND message_type = 'room'",
                    (session_id,),
                ).fetchone()
                info["unique_players"] = players["cnt"] if players else 0
                return info
        return None

    def get_sessions_with_stats(self, session_type=None, room_id=None, team_id=None):
        sessions = self.get_sessions(session_type=session_type, room_id=room_id, team_id=team_id)
        if not sessions:
            return sessions
        # Single GROUP BY pass instead of N+1 COUNT queries per session
        stats = {}
        for r in self.conn.execute(
            "SELECT session_id, message_type, COUNT(*) as cnt, "
            "COUNT(DISTINCT uin) as players "
            "FROM messages WHERE session_id != 0 "
            "GROUP BY session_id, message_type"
        ).fetchall():
            stats[(r["session_id"], r["message_type"])] = (r["cnt"], r["players"])
        for s in sessions:
            s["msg_count"], s["unique_players"] = stats.get((s["id"], s["session_type"]), (0, 0))
        return sessions

    def add_bookmark(self, message_id, message_type, playername, message, timestamp):
        self.conn.execute(
            "INSERT OR IGNORE INTO bookmarks "
            "(message_id, message_type, playername, message, timestamp) "
            "VALUES (?, ?, ?, ?, ?)",
            (message_id, message_type, playername, message, timestamp),
        )
        self.conn.commit()

    def remove_bookmark(self, message_id, message_type):
        self.conn.execute(
            "DELETE FROM bookmarks WHERE message_id = ? AND message_type = ?",
            (message_id, message_type),
        )
        self.conn.commit()

    def get_bookmarks(self, limit=100):
        rows = self.conn.execute(
            "SELECT * FROM bookmarks ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

    def is_bookmarked(self, message_id, message_type):
        row = self.conn.execute(
            "SELECT id FROM bookmarks WHERE message_id = ? AND message_type = ?",
            (message_id, message_type),
        ).fetchone()
        return row is not None

    def get_friend_events(self, uin=None, since=None, until=None, limit=100):
        conditions = []
        params = []
        if uin is not None:
            conditions.append("uin = ?")
            params.append(uin)
        if since:
            dt = _parse_date(since)
            if dt:
                conditions.append("timestamp >= ?")
                params.append(_local_to_utc(dt))
        if until:
            dt = _parse_date(until)
            if dt:
                # Date-only until covers the whole local day (exclusive end).
                if isinstance(until, str) and len(until.strip()) == 10:
                    conditions.append("timestamp < ?")
                    dt = dt + timedelta(days=1)
                else:
                    conditions.append("timestamp <= ?")
                params.append(_local_to_utc(dt))
        where = ""
        if conditions:
            where = "WHERE " + " AND ".join(conditions)
        rows = self.conn.execute(
            f"SELECT * FROM friend_events {where} ORDER BY timestamp DESC LIMIT ?",
            [*params, limit],
        ).fetchall()
        return [dict(r) for r in rows]

    # -----------------------------------------------------------------------
    # F1 — players
    # -----------------------------------------------------------------------

    def upsert_player(self, uin: int, playername: str) -> None:
        """Insert or update a player record.

        INSERT OR IGNORE; if current_name differs from playername (both
        non-empty), close the open player_name_history row and open a new one.

        Dirty-checked: when the name is unchanged and last_seen was already
        refreshed within the last 60 seconds the UPDATE + commit are skipped,
        so high-frequency events (chat burst, friend_list sync) stop forcing a
        disk write per player per event.
        """
        now = _utc_now()
        existing = self.conn.execute(
            "SELECT current_name, last_seen FROM players WHERE uin = ?", (uin,)
        ).fetchone()
        if existing is None:
            self.conn.execute(
                "INSERT OR IGNORE INTO players (uin, current_name, first_seen, last_seen) "
                "VALUES (?, ?, ?, ?)",
                (uin, playername, now, now),
            )
            if playername:
                self.conn.execute(
                    "INSERT INTO player_name_history (uin, name, from_ts) VALUES (?, ?, ?)",
                    (uin, playername, now),
                )
            self.conn.commit()
            return

        old_name = existing["current_name"]
        name_changed = old_name != playername
        fresh = self._within_seconds(existing["last_seen"], now, 60)
        if not name_changed and fresh:
            return
        if old_name and playername and name_changed:
            self.conn.execute(
                "UPDATE player_name_history SET to_ts = ? WHERE uin = ? AND to_ts IS NULL",
                (now, uin),
            )
            self.conn.execute(
                "INSERT INTO player_name_history (uin, name, from_ts) VALUES (?, ?, ?)",
                (uin, playername, now),
            )
        self.conn.execute(
            "UPDATE players SET current_name = ?, last_seen = ? WHERE uin = ?",
            (playername, now, uin),
        )
        self.conn.commit()

    def get_player(self, uin: int) -> dict | None:
        """Return player dict or None."""
        row = self.conn.execute("SELECT * FROM players WHERE uin = ?", (uin,)).fetchone()
        return dict(row) if row else None

    def get_player_history(self, uin: int) -> list[dict]:
        """Return name change history for a player."""
        rows = self.conn.execute(
            "SELECT uin, name, from_ts, to_ts FROM player_name_history "
            "WHERE uin = ? ORDER BY from_ts ASC",
            (uin,),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_players(self, limit: int = 500) -> list[dict]:
        """Return all players ordered by last_seen DESC."""
        rows = self.conn.execute(
            "SELECT * FROM players ORDER BY last_seen DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    def search_players(self, query: str, limit: int = 100) -> list[dict]:
        """Search players by current_name (LIKE match)."""
        rows = self.conn.execute(
            "SELECT * FROM players WHERE current_name LIKE ? ORDER BY last_seen DESC LIMIT ?",
            (f"%{query}%", limit),
        ).fetchall()
        return [dict(r) for r in rows]

    # -----------------------------------------------------------------------
    # F2 — room members
    # -----------------------------------------------------------------------

    def record_member_join(
        self, room_id: int, room_name: str, session_id: int, uin: int, playername: str
    ) -> None:
        """Record a player joining a room. Skips if an open row exists."""
        existing = self.conn.execute(
            "SELECT id FROM room_members "
            "WHERE room_id = ? AND session_id = ? AND uin = ? AND leave_ts IS NULL",
            (room_id, session_id, uin),
        ).fetchone()
        if existing:
            return
        self.conn.execute(
            "INSERT INTO room_members (room_id, room_name, session_id, uin, playername, enter_ts) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (room_id, room_name, session_id, uin, playername, _utc_now()),
        )
        self.conn.commit()

    def record_member_leave(self, room_id: int, session_id: int, uin: int) -> None:
        """Record a player leaving a room (set leave_ts on open row)."""
        self.conn.execute(
            "UPDATE room_members SET leave_ts = ? "
            "WHERE room_id = ? AND session_id = ? AND uin = ? AND leave_ts IS NULL",
            (_utc_now(), room_id, session_id, uin),
        )
        self.conn.commit()

    def get_room_members(
        self,
        room_id: int | None = None,
        session_id: int | None = None,
        since: str | None = None,
        until: str | None = None,
    ) -> list[dict]:
        """Query room_members with optional filters."""
        conditions = []
        params = []
        if room_id is not None:
            conditions.append("room_id = ?")
            params.append(room_id)
        if session_id is not None:
            conditions.append("session_id = ?")
            params.append(session_id)
        if since:
            dt = _parse_date(since)
            if dt:
                conditions.append("enter_ts >= ?")
                params.append(_local_to_utc(dt))
        if until:
            dt = _parse_date(until)
            if dt:
                conditions.append("enter_ts <= ?")
                params.append(_local_to_utc(dt))
        where = _where(conditions)
        rows = self.conn.execute(
            f"SELECT * FROM room_members {where} ORDER BY enter_ts DESC", params
        ).fetchall()
        return [dict(r) for r in rows]

    def get_member_presence(self, uin: int) -> list[dict]:
        """Return room presence history for a player."""
        rows = self.conn.execute(
            "SELECT room_id, room_name, enter_ts, leave_ts FROM room_members "
            "WHERE uin = ? ORDER BY enter_ts DESC",
            (uin,),
        ).fetchall()
        return [dict(r) for r in rows]

    # -----------------------------------------------------------------------
    # F6 — activity heatmap
    # -----------------------------------------------------------------------

    def get_activity_heatmap(
        self,
        since=None,
        until=None,
        chat_type=None,
        room_id=None,
        session_id=None,
        session_type=None,
        direction=None,
        player=None,
    ) -> list[dict]:
        """Return [{weekday: 0-6, hour: 0-23, count: int}].

        weekday 0 = Sunday (SQLite strftime('%w') convention).
        """
        filters = self._build_filters(
            since=since,
            until=until,
            room_id=room_id,
            session_id=session_id,
            session_type=session_type,
            direction=direction,
            player=player,
            chat_type=chat_type,
        )
        conditions, params = self._build_message_filters(filters)
        agg_sql = (
            f"SELECT CAST(strftime('%w', timestamp) AS INTEGER) as weekday, "
            f"CAST(strftime('%H', timestamp) AS INTEGER) as hour, "
            f"COUNT(*) as count "
            f"FROM messages {_where(conditions)} "
            f"GROUP BY weekday, hour ORDER BY weekday, hour"
        )
        rows = self.conn.execute(agg_sql, params).fetchall()
        return [dict(r) for r in rows]

    # -----------------------------------------------------------------------
    # F7 — session summaries
    # -----------------------------------------------------------------------

    def build_session_summary(self, session_id: int) -> dict:
        """Compute a session summary on demand from the messages table.

        Returns a dict with session_id, session_type, room_id, room_name,
        start_time, end_time, duration_seconds, message_count, player_count,
        top_players (top 5), longest_silence (seconds), first_message, last_message.
        """
        info = self.get_session_info(session_id)
        session_type = info["session_type"] if info else "room"
        room_id = info.get("room_id", 0) if info else 0
        room_name = info.get("room_name", "") if info else ""
        start_time = info.get("start_time", "") if info else ""
        end_time = info.get("end_time", "") if info else ""

        # Duration
        duration_seconds = 0
        if start_time and end_time:
            try:
                st = datetime.strptime(start_time, "%Y-%m-%d %H:%M:%S")
                et = datetime.strptime(end_time, "%Y-%m-%d %H:%M:%S")
                duration_seconds = int((et - st).total_seconds())
            except (ValueError, TypeError):
                pass

        # Messages for this session
        rows = self.conn.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY timestamp ASC",
            (session_id,),
        ).fetchall()

        message_count = len(rows)
        if message_count == 0:
            return {
                "session_id": session_id,
                "session_type": session_type,
                "room_id": room_id,
                "room_name": room_name,
                "start_time": start_time,
                "end_time": end_time,
                "duration_seconds": duration_seconds,
                "message_count": 0,
                "player_count": 0,
                "top_players": [],
                "longest_silence": 0,
                "first_message": "",
                "last_message": "",
            }

        # Player count and top players
        player_counts: dict[str, int] = {}
        for r in rows:
            pname = r["playername"]
            player_counts[pname] = player_counts.get(pname, 0) + 1
        player_count = len(player_counts)
        top_sorted = sorted(player_counts.items(), key=lambda x: x[1], reverse=True)[:5]
        top_players = [{"name": name, "count": cnt} for name, cnt in top_sorted]

        # Longest silence (max gap between consecutive messages in seconds)
        longest_silence = 0
        for i in range(1, message_count):
            try:
                t1 = datetime.strptime(rows[i - 1]["timestamp"], "%Y-%m-%d %H:%M:%S")
                t2 = datetime.strptime(rows[i]["timestamp"], "%Y-%m-%d %H:%M:%S")
                gap = int((t2 - t1).total_seconds())
                if gap > longest_silence:
                    longest_silence = gap
            except (ValueError, TypeError):
                pass

        first_message = rows[0]["message"] if rows else ""
        last_message = rows[-1]["message"] if rows else ""

        return {
            "session_id": session_id,
            "session_type": session_type,
            "room_id": room_id,
            "room_name": room_name,
            "start_time": start_time,
            "end_time": end_time,
            "duration_seconds": duration_seconds,
            "message_count": message_count,
            "player_count": player_count,
            "top_players": top_players,
            "longest_silence": longest_silence,
            "first_message": first_message,
            "last_message": last_message,
        }

    def save_session_summary(self, session_id: int, summary: dict) -> None:
        """INSERT OR REPLACE into session_summaries."""
        self.conn.execute(
            """INSERT OR REPLACE INTO session_summaries
               (session_id, session_type, room_id, room_name, start_time, end_time,
                message_count, player_count, top_players, longest_silence,
                first_message, last_message, summary)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                session_id,
                summary.get("session_type", "room"),
                summary.get("room_id", 0),
                summary.get("room_name", ""),
                summary.get("start_time", ""),
                summary.get("end_time", ""),
                summary.get("message_count", 0),
                summary.get("player_count", 0),
                json.dumps(summary.get("top_players", []), ensure_ascii=False),
                summary.get("longest_silence", 0),
                summary.get("first_message", ""),
                summary.get("last_message", ""),
                summary.get("summary", ""),
            ),
        )
        self.conn.commit()

    def get_session_summary(self, session_id: int) -> dict | None:
        """Return saved session summary or None."""
        row = self.conn.execute(
            "SELECT * FROM session_summaries WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        if not row:
            return None
        d = dict(row)
        # Parse top_players JSON back to list
        try:
            d["top_players"] = json.loads(d.get("top_players", "[]"))
        except (json.JSONDecodeError, TypeError):
            d["top_players"] = []
        return d

    # -----------------------------------------------------------------------
    # F8 — DB maintenance
    # -----------------------------------------------------------------------

    def vacuum_db(self) -> int:
        """Run VACUUM and return the DB file size after (bytes)."""
        self.conn.execute("VACUUM")
        return os.path.getsize(self.db_path)

    def backup_db(self, dest_dir: str | None = None) -> str:
        """WAL-safe backup using sqlite3 backup API.

        Returns the backup file path.
        """
        if dest_dir is None:
            dest_dir = str(Path(self.db_path).parent)
        ts = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
        backup_path = str(Path(dest_dir) / f"chat_records_backup_{ts}.db")

        # WAL checkpoint before backup
        self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

        src = self.conn
        dest = sqlite3.connect(backup_path)
        try:
            src.backup(dest)
        finally:
            dest.close()
        logger.info(f"ChatDB: backed up to {backup_path}")
        return backup_path

    def prune_messages(self, retention_days: int) -> int:
        """Delete messages older than retention_days and orphaned bookmarks.

        Returns the number of deleted messages.
        """
        cutoff_dt = datetime.now(UTC) - timedelta(days=retention_days)
        cutoff = cutoff_dt.strftime("%Y-%m-%d %H:%M:%S")
        cur = self.conn.execute("DELETE FROM messages WHERE timestamp < ?", (cutoff,))
        deleted = cur.rowcount
        # Clean up bookmarks pointing to removed messages
        self.conn.execute("DELETE FROM bookmarks WHERE message_id NOT IN (SELECT id FROM messages)")
        self.conn.commit()
        if deleted:
            logger.info(f"ChatDB: pruned {deleted} messages older than {retention_days} days")
        return deleted

    def get_db_stats(self) -> dict:
        """Return database statistics."""
        size = os.path.getsize(self.db_path)
        msg_count = self.conn.execute("SELECT COUNT(*) as c FROM messages").fetchone()["c"]
        player_count = self.conn.execute("SELECT COUNT(*) as c FROM players").fetchone()["c"]
        friend_count = self.conn.execute("SELECT COUNT(*) as c FROM friends").fetchone()["c"]
        room_session_count = self.conn.execute(
            "SELECT COUNT(*) as c FROM room_sessions"
        ).fetchone()["c"]
        team_session_count = self.conn.execute(
            "SELECT COUNT(*) as c FROM team_sessions"
        ).fetchone()["c"]
        bookmark_count = self.conn.execute("SELECT COUNT(*) as c FROM bookmarks").fetchone()["c"]
        room_member_count = self.conn.execute("SELECT COUNT(*) as c FROM room_members").fetchone()[
            "c"
        ]
        oldest = self.conn.execute("SELECT MIN(timestamp) as t FROM messages").fetchone()["t"]
        newest = self.conn.execute("SELECT MAX(timestamp) as t FROM messages").fetchone()["t"]
        return {
            "path": self.db_path,
            "size_bytes": size,
            "message_count": msg_count,
            "player_count": player_count,
            "friend_count": friend_count,
            "room_session_count": room_session_count,
            "team_session_count": team_session_count,
            "bookmark_count": bookmark_count,
            "room_member_count": room_member_count,
            "oldest_message": oldest,
            "newest_message": newest,
        }

    # -----------------------------------------------------------------------
    # F9 — export enhancement
    # -----------------------------------------------------------------------

    def export_json(self, filepath: str, **filters) -> int:
        """Write enriched JSON: {"exported_at", "filters", "count", "messages": [...]}.

        Returns the message count.
        """
        filter_dict = self._build_filters(**filters)
        sql, params = self._export_query(filter_dict)
        rows = self.conn.execute(sql, params).fetchall()
        data = [dict(r) for r in rows]
        envelope = {
            "exported_at": _utc_now(),
            "filters": {k: v for k, v in filter_dict.items() if v is not None},
            "count": len(data),
            "messages": data,
        }
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(envelope, f, ensure_ascii=False, indent=2, default=str)
        count = len(data)
        logger.info(f"ChatDB: exported {count} rows to {filepath}")
        return count

    def export_messages_json(self, **filters) -> str:
        """Return enriched JSON string (same shape as export_json, no file I/O)."""
        filter_dict = self._build_filters(**filters)
        sql, params = self._export_query(filter_dict)
        rows = self.conn.execute(sql, params).fetchall()
        data = [dict(r) for r in rows]
        envelope = {
            "exported_at": _utc_now(),
            "filters": {k: v for k, v in filter_dict.items() if v is not None},
            "count": len(data),
            "messages": data,
        }
        return json.dumps(envelope, ensure_ascii=False, indent=2, default=str)

    # -----------------------------------------------------------------------
    # F10 — relationships
    # -----------------------------------------------------------------------

    def get_relationship_pairs(self, since=None, until=None, limit: int = 100) -> list[dict]:
        """Return friend-chat pair counts.

        Only chat_type=1 (friend messages). Pairs by (min(uin,des_uin), max(uin,des_uin)),
        with the account owner always placed in player_a for consistent display.
        Returns [{player_a:{uin,playername}, player_b:{uin,playername}, count}]
        ordered by count DESC.
        """
        filters = self._build_filters(since=since, until=until, chat_type=1)
        conditions, params = self._build_message_filters(filters)
        where = _where(conditions)
        sql = (
            f"SELECT "
            f"  MIN(uin, des_uin) as uin_a, "
            f"  MAX(uin, des_uin) as uin_b, "
            f"  COUNT(*) as cnt "
            f"FROM messages {where} "
            f"GROUP BY uin_a, uin_b ORDER BY cnt DESC LIMIT ?"
        )
        params.append(limit)
        rows = self.conn.execute(sql, params).fetchall()

        owner_uin = self._owner_uin()
        # Resolve player names from players table (fallback to messages)
        result = []
        for r in rows:
            a_uin = r["uin_a"]
            b_uin = r["uin_b"]
            # Keep the account owner in player_a so rows read "me <-> friend",
            # regardless of which uin is numerically smaller.
            if owner_uin and a_uin != owner_uin and b_uin == owner_uin:
                a_uin, b_uin = b_uin, a_uin
            a_name = self._resolve_player_name(a_uin)
            b_name = self._resolve_player_name(b_uin)
            result.append(
                {
                    "player_a": {"uin": a_uin, "playername": a_name},
                    "player_b": {"uin": b_uin, "playername": b_name},
                    "count": r["cnt"],
                }
            )
        return result

    def _owner_uin(self) -> int:
        stem = Path(self.db_path or "").stem
        if stem.startswith("chat_records_"):
            try:
                return int(stem.rsplit("_", 1)[-1])
            except ValueError:
                return 0
        return 0

    def get_relationship_with(self, uin: int, since=None, until=None) -> list[dict]:
        """Return one player's private-chat counts with each other party.

        Returns [{other:{uin,playername}, count}].
        """
        filters = self._build_filters(since=since, until=until, chat_type=1)
        conditions, params = self._build_message_filters(filters)
        conditions.append("(uin = ? OR des_uin = ?)")
        params.append(uin)
        params.append(uin)
        where = _where(conditions)
        sql = (
            f"SELECT "
            f"  CASE WHEN uin = ? THEN des_uin ELSE uin END as other_uin, "
            f"  COUNT(*) as cnt "
            f"FROM messages {where} "
            f"GROUP BY other_uin ORDER BY cnt DESC"
        )
        params.insert(0, uin)  # for the CASE WHEN
        rows = self.conn.execute(sql, params).fetchall()

        result = []
        for r in rows:
            other_uin = r["other_uin"]
            other_name = self._resolve_player_name(other_uin)
            result.append(
                {
                    "other": {"uin": other_uin, "playername": other_name},
                    "count": r["cnt"],
                }
            )
        return result

    def _resolve_player_name(self, uin: int) -> str:
        """Resolve player name from players table, fallback to messages."""
        row = self.conn.execute("SELECT current_name FROM players WHERE uin = ?", (uin,)).fetchone()
        if row and row["current_name"]:
            return row["current_name"]
        row = self.conn.execute(
            "SELECT playername FROM messages WHERE uin = ? ORDER BY timestamp DESC LIMIT 1",
            (uin,),
        ).fetchone()
        return row["playername"] if row else ""

    # -----------------------------------------------------------------------
    # DB merge — consolidate a source per-user DB into this one
    # -----------------------------------------------------------------------

    def merge_from(self, src_path: str) -> dict:
        """Merge messages and related records from *src_path* into this DB.

        The game does NOT sync chat history across devices, so a player using
        two devices ends up with two DBs each missing the other's records.
        This method consolidates a source DB into the current (destination)
        DB, deduplicating by (uin, message, timestamp, message_type) and
        remapping session IDs to matching (or newly created) destination
        sessions.

        Bookmarks are remapped to the merged message IDs in the destination.
        session_summaries are NOT copied — they are regenerable via
        backfill_session_summaries().

        Returns a counts dict: messages, players, name_history, room_members,
        friend_events, room_events, bookmarks, sessions.
        """
        src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
        src.row_factory = sqlite3.Row
        counts = {
            "messages": 0,
            "players": 0,
            "name_history": 0,
            "room_members": 0,
            "friend_events": 0,
            "room_events": 0,
            "bookmarks": 0,
            "sessions": 0,
        }
        try:
            session_map: dict[int, int] = {}

            src_msgs = src.execute(
                "SELECT id, timestamp, uin, playername, message, message_type, "
                "session_id, chat_type, msgtype, room_id, room_name, host_uin, "
                "des_uin, direction FROM messages ORDER BY id"
            ).fetchall()

            for row in src_msgs:
                dup = self.conn.execute(
                    "SELECT 1 FROM messages "
                    "WHERE uin=? AND message=? AND timestamp=? AND message_type=?",
                    (row["uin"], row["message"], row["timestamp"], row["message_type"]),
                ).fetchone()
                if dup:
                    continue

                new_session_id = 0
                if row["session_id"] and row["session_id"] != 0:
                    src_sid = row["session_id"]
                    if src_sid in session_map:
                        new_session_id = session_map[src_sid]
                    else:
                        new_session_id = self._merge_session(src, src_sid, counts)

                self.insert(
                    uin=row["uin"],
                    playername=row["playername"],
                    message=row["message"],
                    msgtype=row["msgtype"],
                    chat_type=row["chat_type"],
                    room_id=row["room_id"],
                    room_name=row["room_name"],
                    host_uin=row["host_uin"],
                    session_id=new_session_id,
                    session_type=row["message_type"],
                    direction=row["direction"],
                    des_uin=row["des_uin"],
                    timestamp=row["timestamp"],
                )
                counts["messages"] += 1

            dst_players = {
                r["uin"]: r["current_name"]
                for r in self.conn.execute("SELECT uin, current_name FROM players").fetchall()
            }
            src_players = src.execute("SELECT * FROM players").fetchall()
            for row in src_players:
                uin = row["uin"]
                if uin not in dst_players:
                    self.conn.execute(
                        "INSERT OR IGNORE INTO players "
                        "(uin, current_name, first_seen, last_seen) VALUES (?, ?, ?, ?)",
                        (uin, row["current_name"], row["first_seen"], row["last_seen"]),
                    )
                    counts["players"] += 1
                elif not dst_players[uin] and row["current_name"]:
                    self.conn.execute(
                        "UPDATE players SET current_name = ? WHERE uin = ? AND current_name = ''",
                        (row["current_name"], uin),
                    )

            dst_pnh = {
                (r["uin"], r["name"], r["from_ts"])
                for r in self.conn.execute(
                    "SELECT uin, name, from_ts FROM player_name_history"
                ).fetchall()
            }
            for row in src.execute("SELECT * FROM player_name_history").fetchall():
                key = (row["uin"], row["name"], row["from_ts"])
                if key not in dst_pnh:
                    self.conn.execute(
                        "INSERT INTO player_name_history "
                        "(uin, name, from_ts, to_ts) VALUES (?, ?, ?, ?)",
                        (row["uin"], row["name"], row["from_ts"], row["to_ts"]),
                    )
                    counts["name_history"] += 1

            dst_rm = {
                (r["room_id"], r["session_id"], r["uin"], r["enter_ts"])
                for r in self.conn.execute(
                    "SELECT room_id, session_id, uin, enter_ts FROM room_members"
                ).fetchall()
            }
            for row in src.execute("SELECT * FROM room_members").fetchall():
                new_sid = 0
                if row["session_id"] and row["session_id"] != 0:
                    if row["session_id"] in session_map:
                        new_sid = session_map[row["session_id"]]
                    else:
                        new_sid = self._merge_session(src, row["session_id"], counts)
                key = (row["room_id"], new_sid, row["uin"], row["enter_ts"])
                if key not in dst_rm:
                    self.conn.execute(
                        "INSERT INTO room_members "
                        "(room_id, room_name, session_id, uin, playername, "
                        "enter_ts, leave_ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            row["room_id"],
                            row["room_name"],
                            new_sid,
                            row["uin"],
                            row["playername"],
                            row["enter_ts"],
                            row["leave_ts"],
                        ),
                    )
                    counts["room_members"] += 1

            dst_fe = {
                (r["timestamp"], r["uin"], r["event_type"], r["playername"])
                for r in self.conn.execute(
                    "SELECT timestamp, uin, event_type, playername FROM friend_events"
                ).fetchall()
            }
            for row in src.execute("SELECT * FROM friend_events").fetchall():
                key = (row["timestamp"], row["uin"], row["event_type"], row["playername"])
                if key not in dst_fe:
                    self.conn.execute(
                        "INSERT INTO friend_events "
                        "(timestamp, uin, playername, event_type) VALUES (?, ?, ?, ?)",
                        (row["timestamp"], row["uin"], row["playername"], row["event_type"]),
                    )
                    counts["friend_events"] += 1

            dst_re = {
                (r["timestamp"], r["room_id"], r["event_type"])
                for r in self.conn.execute(
                    "SELECT timestamp, room_id, event_type FROM room_events"
                ).fetchall()
            }
            for row in src.execute("SELECT * FROM room_events").fetchall():
                key = (row["timestamp"], row["room_id"], row["event_type"])
                if key not in dst_re:
                    new_sid = 0
                    if row["session_id"] and row["session_id"] != 0:
                        if row["session_id"] in session_map:
                            new_sid = session_map[row["session_id"]]
                        else:
                            new_sid = self._merge_session(src, row["session_id"], counts)
                    self.conn.execute(
                        "INSERT INTO room_events "
                        "(timestamp, room_id, room_name, event_type, session_id) "
                        "VALUES (?, ?, ?, ?, ?)",
                        (
                            row["timestamp"],
                            row["room_id"],
                            row["room_name"],
                            row["event_type"],
                            new_sid,
                        ),
                    )
                    counts["room_events"] += 1

            # --- bookmarks (remap to destination message IDs) ---
            dst_bm = {
                (r["message_id"], r["message_type"])
                for r in self.conn.execute(
                    "SELECT message_id, message_type FROM bookmarks"
                ).fetchall()
            }
            for row in src.execute("SELECT * FROM bookmarks").fetchall():
                dst_msg = self.conn.execute(
                    "SELECT id FROM messages "
                    "WHERE message_type=? AND timestamp=? AND message=? LIMIT 1",
                    (row["message_type"], row["timestamp"], row["message"]),
                ).fetchone()
                if not dst_msg:
                    continue
                new_mid = dst_msg["id"]
                if (new_mid, row["message_type"]) in dst_bm:
                    continue
                self.conn.execute(
                    "INSERT INTO bookmarks "
                    "(message_id, message_type, playername, message, timestamp) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        new_mid,
                        row["message_type"],
                        row["playername"],
                        row["message"],
                        row["timestamp"],
                    ),
                )
                counts["bookmarks"] += 1

            self.conn.commit()
            logger.info(
                f"ChatDB: merged from {src_path} — "
                + ", ".join(f"{k}={v}" for k, v in counts.items())
            )
        except Exception:
            self.conn.rollback()
            logger.exception(f"ChatDB: merge from {src_path} failed")
            raise
        finally:
            src.close()

        return counts

    def _merge_session(self, src: sqlite3.Connection, src_sid: int, counts: dict) -> int:
        """Look up a source session and find/create the matching destination session.

        Updates *counts*["sessions"] if a new session is created.
        Returns the destination session id.
        """
        # Try room session
        src_sess = src.execute("SELECT * FROM room_sessions WHERE id = ?", (src_sid,)).fetchone()
        if src_sess:
            dst_sess = self.conn.execute(
                "SELECT id FROM room_sessions "
                "WHERE room_id=? AND room_name=? AND start_time=? LIMIT 1",
                (src_sess["room_id"], src_sess["room_name"], src_sess["start_time"]),
            ).fetchone()
            if dst_sess:
                return dst_sess["id"]
            cur = self.conn.execute(
                "INSERT INTO room_sessions "
                "(room_id, room_name, host_uin, start_time, end_time, status) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    src_sess["room_id"],
                    src_sess["room_name"],
                    src_sess["host_uin"],
                    src_sess["start_time"],
                    src_sess["end_time"],
                    src_sess["status"],
                ),
            )
            counts["sessions"] += 1
            return cur.lastrowid or 0

        # Try team session
        src_sess = src.execute("SELECT * FROM team_sessions WHERE id = ?", (src_sid,)).fetchone()
        if src_sess:
            dst_sess = self.conn.execute(
                "SELECT id FROM team_sessions WHERE team_id=? AND start_time=? LIMIT 1",
                (src_sess["team_id"], src_sess["start_time"]),
            ).fetchone()
            if dst_sess:
                return dst_sess["id"]
            cur = self.conn.execute(
                "INSERT INTO team_sessions "
                "(team_id, start_time, end_time, status) VALUES (?, ?, ?, ?)",
                (
                    src_sess["team_id"],
                    src_sess["start_time"],
                    src_sess["end_time"],
                    src_sess["status"],
                ),
            )
            counts["sessions"] += 1
            return cur.lastrowid or 0

        return 0

    # -----------------------------------------------------------------------
    # F11 — backfill
    # -----------------------------------------------------------------------

    def backfill_players(self) -> int:
        """Rebuild players + player_name_history from historical messages.

        Idempotent: skips uins already present in the players table.
        Uses actual message timestamps for from/to ranges (not the current time).
        Returns the number of player rows inserted.
        """
        rows = self.conn.execute(
            "SELECT uin, playername, MIN(timestamp) AS first_ts, "
            "MAX(timestamp) AS last_ts, COUNT(*) AS cnt "
            "FROM messages WHERE uin > 0 AND playername != '' "
            "GROUP BY uin, playername ORDER BY uin, first_ts"
        ).fetchall()

        if not rows:
            return 0

        segments_by_uin: dict[int, list] = defaultdict(list)
        for r in rows:
            segments_by_uin[r["uin"]].append(
                {
                    "playername": r["playername"],
                    "first_ts": r["first_ts"],
                    "last_ts": r["last_ts"],
                }
            )

        existing = {r["uin"] for r in self.conn.execute("SELECT uin FROM players").fetchall()}

        count = 0
        for uin, segments in segments_by_uin.items():
            if uin in existing:
                continue
            current_name = segments[-1]["playername"]
            first_seen = segments[0]["first_ts"]
            last_seen = segments[-1]["last_ts"]

            self.conn.execute(
                "INSERT INTO players (uin, current_name, first_seen, last_seen) "
                "VALUES (?, ?, ?, ?)",
                (uin, current_name, first_seen, last_seen),
            )

            for i, seg in enumerate(segments):
                to_ts = segments[i + 1]["first_ts"] if i + 1 < len(segments) else None
                self.conn.execute(
                    "INSERT INTO player_name_history (uin, name, from_ts, to_ts) "
                    "VALUES (?, ?, ?, ?)",
                    (uin, seg["playername"], seg["first_ts"], to_ts),
                )

            count += 1

        self.conn.commit()
        return count

    def backfill_session_summaries(self) -> int:
        """Generate and store summaries for closed sessions missing from session_summaries.

        Idempotent: only processes sessions without an existing summary.
        Returns the number of summaries stored.
        """
        room_ids = [
            r["id"]
            for r in self.conn.execute(
                "SELECT id FROM room_sessions WHERE status = 'closed' "
                "AND id NOT IN (SELECT session_id FROM session_summaries)"
            ).fetchall()
        ]

        team_ids = [
            r["id"]
            for r in self.conn.execute(
                "SELECT id FROM team_sessions WHERE status = 'closed' "
                "AND id NOT IN (SELECT session_id FROM session_summaries)"
            ).fetchall()
        ]

        count = 0
        for session_id in room_ids + team_ids:
            summary = self.build_session_summary(session_id)
            self.save_session_summary(session_id, summary)
            count += 1

        return count
