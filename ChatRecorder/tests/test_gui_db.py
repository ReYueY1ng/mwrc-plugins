"""Tests for gui_db.open_readonly_db — read-only SQLite wrapper for GUI access.

Uses a temporary database seeded via the real ChatDB (R/W), then opens via
open_readonly_db to verify read-only behavior.
"""

import sqlite3
from pathlib import Path
from types import GeneratorType

import pytest

from chatrecorder.db import ChatDB
from chatrecorder.gui.connection import open_readonly_db

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def seeded_db(tmp_path: Path) -> str:
    """Create a temp DB, seed rows, close it, return the path."""
    db_path = str(tmp_path / "test_chat.db")
    db = ChatDB(db_path)

    # Seed 3 room messages
    db.insert(
        uin=1,
        playername="Alice",
        message="hello room",
        room_id=100,
        room_name="TestRoom",
        host_uin=999,
        session_type="room",
        timestamp="2025-01-01 10:00:00",
    )
    db.insert(
        uin=2,
        playername="Bob",
        message="hi there",
        room_id=100,
        room_name="TestRoom",
        host_uin=999,
        session_type="room",
        timestamp="2025-01-01 10:01:00",
    )
    db.insert(
        uin=1,
        playername="Alice",
        message="goodbye room",
        room_id=100,
        room_name="TestRoom",
        host_uin=999,
        session_type="room",
        timestamp="2025-01-01 10:02:00",
    )

    # Seed 1 friend message
    db.insert(
        uin=1,
        playername="Alice",
        message="secret msg",
        room_id=0,
        session_type="friend",
        direction="incoming",
        des_uin=2,
        timestamp="2025-01-01 11:00:00",
    )

    # Seed 1 event
    db.insert_event(room_id=100, room_name="TestRoom", event_type="player_join", session_id=1)

    # Seed 1 friend
    db.upsert_friend(uin=2, playername="Bob", is_online=True)

    # Seed 1 bookmark (on message_id=1, room type)
    db.add_bookmark(
        message_id=1,
        message_type="room",
        playername="Alice",
        message="hello room",
        timestamp="2025-01-01 10:00:00",
    )

    db.close()
    return db_path


@pytest.fixture()
def readonly_db(seeded_db: str):
    """Open the seeded DB in read-only mode and yield it."""
    db = open_readonly_db(seeded_db)
    yield db
    db.close()


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestOpenReadonlyReturnsChatDB:
    def test_isinstance(self, readonly_db):
        """open_readonly_db returns a ChatDB instance."""
        assert isinstance(readonly_db, ChatDB)


class TestQueryMethodsWorkOnReadonly:
    def test_get_history(self, readonly_db):
        result = readonly_db.get_history()
        assert "total" in result
        assert "messages" in result
        assert result["total"] == 4  # 3 room + 1 friend
        assert len(result["messages"]) == 4

    def test_search(self, readonly_db):
        rows = readonly_db.search("hello")
        assert isinstance(rows, list)
        assert len(rows) >= 1
        assert rows[0]["message"] == "hello room"

    def test_get_top_players(self, readonly_db):
        rows = readonly_db.get_top_players()
        assert isinstance(rows, list)
        assert len(rows) == 2  # Alice (3 msgs) + Bob (1 msg)
        assert rows[0]["playername"] == "Alice"

    def test_get_message_count(self, readonly_db):
        count = readonly_db.get_message_count()
        assert count == 4

    def test_get_rooms(self, readonly_db):
        rows = readonly_db.get_rooms()
        assert isinstance(rows, list)
        assert len(rows) == 1
        assert rows[0]["room_id"] == 100
        assert rows[0]["room_name"] == "TestRoom"

    def test_get_sessions(self, readonly_db):
        rows = readonly_db.get_sessions()
        assert isinstance(rows, list)
        # No sessions were created (insert doesn't create sessions)

    def test_get_events(self, readonly_db):
        rows = readonly_db.get_events()
        assert isinstance(rows, list)
        assert len(rows) == 1
        assert rows[0]["event_type"] == "player_join"

    def test_get_bookmarks(self, readonly_db):
        rows = readonly_db.get_bookmarks()
        assert isinstance(rows, list)
        assert len(rows) == 1
        assert rows[0]["message_id"] == 1
        assert rows[0]["message_type"] == "room"

    def test_get_context_messages(self, readonly_db):
        ctx = readonly_db.get_context_messages(2, "room")
        assert "before" in ctx
        assert "after" in ctx
        assert "target" in ctx
        assert ctx["target"] is not None
        assert ctx["target"]["id"] == 2

    def test_get_keyword_trend(self, readonly_db):
        rows = readonly_db.get_keyword_trend("hello")
        assert isinstance(rows, list)
        assert len(rows) >= 1

    def test_get_tree_data(self, readonly_db):
        data = readonly_db.get_tree_data()
        assert isinstance(data, dict)
        assert "rooms" in data
        assert "friends_online" in data
        assert "friends_offline" in data
        assert "teams" in data
        assert len(data["rooms"]) == 1

    def test_get_friends(self, readonly_db):
        rows = readonly_db.get_friends()
        assert isinstance(rows, list)
        assert len(rows) == 1
        assert rows[0]["playername"] == "Bob"

    def test_stream_new_returns_correct_rows(self, readonly_db):
        rows = list(readonly_db.stream_new())
        assert len(rows) == 4
        # Ordered by id ASC
        assert rows[0]["id"] < rows[1]["id"] < rows[2]["id"] < rows[3]["id"]


class TestReadonlyConnectionRejectsWrites:
    def test_raw_insert_raises(self, readonly_db):
        """Direct SQL INSERT on a read-only connection raises OperationalError."""
        with pytest.raises(sqlite3.OperationalError):
            readonly_db.conn.execute(
                "INSERT INTO messages (uin, playername, message, message_type) "
                "VALUES (99, 'Hacker', 'bad', 'room')"
            )

    def test_insert_method_raises(self, readonly_db):
        """Calling ChatDB.insert() on a read-only connection raises OperationalError."""
        with pytest.raises(sqlite3.OperationalError):
            readonly_db.insert(uin=99, playername="Hacker", message="bad")


class TestStreamNewIsGenerator:
    def test_returns_generator_type(self, readonly_db):
        gen = readonly_db.stream_new()
        assert isinstance(gen, GeneratorType)

    def test_yields_seeded_rows_ordered_by_id_asc(self, readonly_db):
        gen = readonly_db.stream_new()
        ids = [row["id"] for row in gen]
        assert ids == sorted(ids)
        assert len(ids) == 4


class TestCloseIdempotent:
    def test_double_close_no_error(self, readonly_db):
        readonly_db.close()
        readonly_db.close()  # Should not raise
