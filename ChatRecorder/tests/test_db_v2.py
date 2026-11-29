"""Tests for ChatDB v2 features: F1 players, F2 room_members, F6 heatmap,
F7 session summaries, F8 maintenance, F9 enriched export, F10 relationships.

Uses a tmp_path ChatDB seeded with messages, friends, sessions, and players.
"""

import json
import os
from pathlib import Path

import pytest

from chatrecorder.db import ChatDB, classify_chat_type

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def db(tmp_path: Path) -> ChatDB:
    """Create a temp ChatDB, seed test data, return it."""
    db_path = str(tmp_path / "test_v2.db")
    d = ChatDB(db_path)

    # Room session (id=1)
    d.conn.execute(
        "INSERT INTO room_sessions (room_id, room_name, host_uin, start_time, end_time, status) "
        "VALUES (100, 'TestRoom', 999, '2025-06-01 10:00:00', '2025-06-01 10:30:00', 'closed')"
    )
    # Room messages in session 1
    d.insert(
        uin=1,
        playername="Alice",
        message="hello room",
        room_id=100,
        room_name="TestRoom",
        host_uin=999,
        session_id=1,
        session_type="room",
        timestamp="2025-06-01 10:01:00",
    )
    d.insert(
        uin=2,
        playername="Bob",
        message="hi there",
        room_id=100,
        room_name="TestRoom",
        host_uin=999,
        session_id=1,
        session_type="room",
        timestamp="2025-06-01 10:02:00",
    )
    d.insert(
        uin=1,
        playername="Alice",
        message="goodbye room",
        room_id=100,
        room_name="TestRoom",
        host_uin=999,
        session_id=1,
        session_type="room",
        timestamp="2025-06-01 10:05:00",
    )
    d.insert(
        uin=3,
        playername="Charlie",
        message="late msg",
        room_id=100,
        room_name="TestRoom",
        host_uin=999,
        session_id=1,
        session_type="room",
        timestamp="2025-06-01 10:20:00",
    )

    # Friend messages (chat_type=1)
    d.insert(
        uin=1,
        playername="Alice",
        message="secret to bob",
        session_type="friend",
        direction="incoming",
        des_uin=2,
        timestamp="2025-06-01 11:00:00",
    )
    d.insert(
        uin=2,
        playername="Bob",
        message="reply to alice",
        session_type="friend",
        direction="incoming",
        des_uin=1,
        timestamp="2025-06-01 11:01:00",
    )
    d.insert(
        uin=2,
        playername="Bob",
        message="msg to charlie",
        session_type="friend",
        direction="incoming",
        des_uin=3,
        timestamp="2025-06-01 11:02:00",
    )

    # Friends
    d.upsert_friend(uin=2, playername="Bob", is_online=True)
    d.upsert_friend(uin=3, playername="Charlie", is_online=False)

    d.conn.commit()
    return d


# ---------------------------------------------------------------------------
# F1 — players
# ---------------------------------------------------------------------------


class TestUpsertPlayer:
    def test_insert_new_player(self, db: ChatDB):
        db.upsert_player(uin=10, playername="NewGuy")
        row = db.conn.execute("SELECT * FROM players WHERE uin = 10").fetchone()
        assert row is not None
        assert row["current_name"] == "NewGuy"

    def test_insert_creates_name_history(self, db: ChatDB):
        db.upsert_player(uin=10, playername="NewGuy")
        rows = db.conn.execute("SELECT * FROM player_name_history WHERE uin = 10").fetchall()
        assert len(rows) == 1
        assert rows[0]["name"] == "NewGuy"

    def test_update_same_name_no_extra_history(self, db: ChatDB):
        db.upsert_player(uin=10, playername="NewGuy")
        db.upsert_player(uin=10, playername="NewGuy")
        rows = db.conn.execute("SELECT * FROM player_name_history WHERE uin = 10").fetchall()
        assert len(rows) == 1

    def test_name_change_creates_new_history_and_closes_old(self, db: ChatDB):
        db.upsert_player(uin=10, playername="OldName")
        db.upsert_player(uin=10, playername="NewName")
        rows = db.conn.execute(
            "SELECT * FROM player_name_history WHERE uin = 10 ORDER BY from_ts"
        ).fetchall()
        assert len(rows) == 2
        assert rows[0]["name"] == "OldName"
        assert rows[0]["to_ts"] is not None
        assert rows[1]["name"] == "NewName"
        assert rows[1]["to_ts"] is None

    def test_updates_last_seen(self, db: ChatDB):
        db.upsert_player(uin=10, playername="P1")
        p = db.get_player(10)
        assert p["last_seen"] is not None

    def test_empty_name_no_history(self, db: ChatDB):
        db.upsert_player(uin=11, playername="")
        rows = db.conn.execute("SELECT * FROM player_name_history WHERE uin = 11").fetchall()
        assert len(rows) == 0


class TestGetPlayer:
    def test_returns_player_dict(self, db: ChatDB):
        db.upsert_player(uin=10, playername="Test")
        p = db.get_player(10)
        assert p["uin"] == 10
        assert p["current_name"] == "Test"

    def test_returns_none_for_missing(self, db: ChatDB):
        assert db.get_player(9999) is None


class TestGetPlayerHistory:
    def test_returns_history_rows(self, db: ChatDB):
        db.upsert_player(uin=10, playername="A")
        db.upsert_player(uin=10, playername="B")
        history = db.get_player_history(10)
        assert len(history) == 2
        assert history[0]["name"] == "A"
        assert history[1]["name"] == "B"

    def test_empty_for_unknown(self, db: ChatDB):
        assert db.get_player_history(9999) == []


class TestListPlayers:
    def test_returns_players(self, db: ChatDB):
        db.upsert_player(uin=10, playername="A")
        db.upsert_player(uin=11, playername="B")
        result = db.list_players()
        assert len(result) >= 2

    def test_respects_limit(self, db: ChatDB):
        for i in range(10):
            db.upsert_player(uin=100 + i, playername=f"P{i}")
        result = db.list_players(limit=3)
        assert len(result) == 3


class TestSearchPlayers:
    def test_finds_by_name(self, db: ChatDB):
        db.upsert_player(uin=10, playername="AliceX")
        result = db.search_players("Alice")
        assert any(p["uin"] == 10 for p in result)

    def test_no_match_returns_empty(self, db: ChatDB):
        db.upsert_player(uin=10, playername="Bob")
        result = db.search_players("zzz_no_match")
        assert result == []


# ---------------------------------------------------------------------------
# F2 — room members
# ---------------------------------------------------------------------------


class TestRecordMemberJoin:
    def test_inserts_member(self, db: ChatDB):
        db.record_member_join(100, "TestRoom", 1, 1, "Alice")
        rows = db.conn.execute("SELECT * FROM room_members WHERE uin = 1").fetchall()
        assert len(rows) == 1
        assert rows[0]["playername"] == "Alice"

    def test_skips_if_open_row_exists(self, db: ChatDB):
        db.record_member_join(100, "TestRoom", 1, 1, "Alice")
        db.record_member_join(100, "TestRoom", 1, 1, "Alice")
        rows = db.conn.execute("SELECT * FROM room_members WHERE uin = 1").fetchall()
        assert len(rows) == 1

    def test_allows_new_join_after_leave(self, db: ChatDB):
        db.record_member_join(100, "TestRoom", 1, 1, "Alice")
        db.record_member_leave(100, 1, 1)
        db.record_member_join(100, "TestRoom", 1, 1, "Alice")
        rows = db.conn.execute("SELECT * FROM room_members WHERE uin = 1").fetchall()
        assert len(rows) == 2


class TestRecordMemberLeave:
    def test_sets_leave_ts(self, db: ChatDB):
        db.record_member_join(100, "TestRoom", 1, 1, "Alice")
        db.record_member_leave(100, 1, 1)
        row = db.conn.execute("SELECT * FROM room_members WHERE uin = 1").fetchone()
        assert row["leave_ts"] is not None

    def test_noop_if_no_open_row(self, db: ChatDB):
        db.record_member_leave(100, 1, 99)
        rows = db.conn.execute("SELECT * FROM room_members").fetchall()
        assert len(rows) == 0


class TestGetRoomMembers:
    def test_returns_all(self, db: ChatDB):
        db.record_member_join(100, "TestRoom", 1, 1, "Alice")
        db.record_member_join(100, "TestRoom", 1, 2, "Bob")
        result = db.get_room_members()
        assert len(result) == 2

    def test_filters_by_room_id(self, db: ChatDB):
        db.record_member_join(100, "R1", 1, 1, "Alice")
        db.record_member_join(200, "R2", 2, 2, "Bob")
        result = db.get_room_members(room_id=100)
        assert len(result) == 1
        assert result[0]["uin"] == 1

    def test_filters_by_session_id(self, db: ChatDB):
        db.record_member_join(100, "R1", 1, 1, "Alice")
        db.record_member_join(100, "R1", 2, 2, "Bob")
        result = db.get_room_members(session_id=1)
        assert len(result) == 1


class TestGetMemberPresence:
    def test_returns_presence(self, db: ChatDB):
        db.record_member_join(100, "TestRoom", 1, 1, "Alice")
        db.record_member_leave(100, 1, 1)
        result = db.get_member_presence(1)
        assert len(result) == 1
        assert result[0]["leave_ts"] is not None

    def test_empty_for_unknown(self, db: ChatDB):
        assert db.get_member_presence(9999) == []


# ---------------------------------------------------------------------------
# F6 — activity heatmap
# ---------------------------------------------------------------------------


class TestGetActivityHeatmap:
    def test_returns_heatmap_data(self, db: ChatDB):
        result = db.get_activity_heatmap()
        assert isinstance(result, list)
        assert len(result) > 0
        assert "weekday" in result[0]
        assert "hour" in result[0]
        assert "count" in result[0]

    def test_filters_by_chat_type(self, db: ChatDB):
        all_hm = db.get_activity_heatmap()
        room_hm = db.get_activity_heatmap(chat_type=0)
        total_all = sum(r["count"] for r in all_hm)
        total_room = sum(r["count"] for r in room_hm)
        assert total_room < total_all


# ---------------------------------------------------------------------------
# F7 — session summaries
# ---------------------------------------------------------------------------


class TestBuildSessionSummary:
    def test_returns_summary_dict(self, db: ChatDB):
        s = db.build_session_summary(1)
        assert s["session_id"] == 1
        assert s["message_count"] == 4
        assert s["player_count"] == 3
        assert s["session_type"] == "room"
        assert s["room_id"] == 100

    def test_top_players_sorted(self, db: ChatDB):
        s = db.build_session_summary(1)
        assert s["top_players"][0]["name"] == "Alice"
        assert s["top_players"][0]["count"] == 2

    def test_longest_silence(self, db: ChatDB):
        s = db.build_session_summary(1)
        assert s["longest_silence"] >= 900

    def test_empty_session_returns_zeros(self, db: ChatDB):
        s = db.build_session_summary(999)
        assert s["message_count"] == 0
        assert s["player_count"] == 0
        assert s["top_players"] == []

    def test_first_and_last_message(self, db: ChatDB):
        s = db.build_session_summary(1)
        assert s["first_message"] == "hello room"
        assert s["last_message"] == "late msg"

    def test_duration_seconds(self, db: ChatDB):
        s = db.build_session_summary(1)
        assert s["duration_seconds"] == 1800


class TestSaveAndGetSessionSummary:
    def test_save_and_retrieve(self, db: ChatDB):
        summary = db.build_session_summary(1)
        db.save_session_summary(1, summary)
        loaded = db.get_session_summary(1)
        assert loaded is not None
        assert loaded["session_id"] == 1
        assert loaded["message_count"] == 4
        assert isinstance(loaded["top_players"], list)

    def test_returns_none_for_missing(self, db: ChatDB):
        assert db.get_session_summary(999) is None

    def test_overwrite_on_save(self, db: ChatDB):
        db.save_session_summary(1, {"message_count": 10, "top_players": [{"n": 1}]})
        db.save_session_summary(1, {"message_count": 20, "top_players": [{"n": 2}]})
        loaded = db.get_session_summary(1)
        assert loaded["message_count"] == 20


# ---------------------------------------------------------------------------
# F8 — DB maintenance
# ---------------------------------------------------------------------------


class TestVacuumDb:
    def test_returns_file_size(self, db: ChatDB):
        size = db.vacuum_db()
        assert size > 0
        assert isinstance(size, int)


class TestBackupDb:
    def test_creates_backup_file(self, db: ChatDB, tmp_path: Path):
        backup_path = db.backup_db(str(tmp_path))
        assert os.path.exists(backup_path)
        assert "chat_records_backup_" in backup_path

    def test_backup_has_data(self, db: ChatDB, tmp_path: Path):
        backup_path = db.backup_db(str(tmp_path))
        b = ChatDB(backup_path)
        count = b.get_message_count()
        b.close()
        assert count == 7


class TestPruneMessages:
    def test_prunes_old_messages(self, db: ChatDB):
        deleted = db.prune_messages(retention_days=1)
        assert deleted == 7

    def test_keeps_recent_messages(self, db: ChatDB):
        db.insert(uin=99, playername="Recent", message="fresh", timestamp="2099-01-01 00:00:00")
        db.prune_messages(retention_days=1)
        remaining = db.get_message_count()
        assert remaining == 1

    def test_removes_orphan_bookmarks(self, db: ChatDB):
        db.add_bookmark(
            message_id=1,
            message_type="room",
            playername="Alice",
            message="hello room",
            timestamp="2025-06-01 10:01:00",
        )
        db.prune_messages(retention_days=1)
        bm = db.get_bookmarks()
        assert len(bm) == 0


class TestGetDbStats:
    def test_returns_all_fields(self, db: ChatDB):
        stats = db.get_db_stats()
        assert "path" in stats
        assert "size_bytes" in stats
        assert "message_count" in stats
        assert "player_count" in stats
        assert "friend_count" in stats
        assert "room_session_count" in stats
        assert "team_session_count" in stats
        assert "bookmark_count" in stats
        assert "room_member_count" in stats
        assert "oldest_message" in stats
        assert "newest_message" in stats

    def test_correct_message_count(self, db: ChatDB):
        stats = db.get_db_stats()
        assert stats["message_count"] == 7

    def test_correct_friend_count(self, db: ChatDB):
        stats = db.get_db_stats()
        assert stats["friend_count"] == 2


# ---------------------------------------------------------------------------
# F9 — enriched export
# ---------------------------------------------------------------------------


class TestExportJson:
    def test_writes_enriched_format(self, db: ChatDB, tmp_path: Path):
        fp = str(tmp_path / "export.json")
        count = db.export_json(fp)
        assert count == 7
        with open(fp, encoding="utf-8") as f:
            data = json.load(f)
        assert "exported_at" in data
        assert "filters" in data
        assert "count" in data
        assert "messages" in data
        assert data["count"] == 7
        assert len(data["messages"]) == 7

    def test_respects_filters(self, db: ChatDB, tmp_path: Path):
        fp = str(tmp_path / "export_room.json")
        count = db.export_json(fp, chat_type=0)
        assert count < 7

    def test_return_count(self, db: ChatDB, tmp_path: Path):
        fp = str(tmp_path / "out.json")
        count = db.export_json(fp)
        assert isinstance(count, int)


class TestExportMessagesJson:
    def test_returns_json_string(self, db: ChatDB):
        result = db.export_messages_json()
        data = json.loads(result)
        assert "exported_at" in data
        assert "count" in data
        assert "messages" in data
        assert data["count"] == 7

    def test_respects_filters(self, db: ChatDB):
        result = db.export_messages_json(chat_type=1)
        data = json.loads(result)
        assert data["count"] == 3


# ---------------------------------------------------------------------------
# F10 — relationships
# ---------------------------------------------------------------------------


class TestGetRelationshipPairs:
    def test_returns_pairs(self, db: ChatDB):
        pairs = db.get_relationship_pairs()
        assert len(pairs) > 0
        assert "player_a" in pairs[0]
        assert "player_b" in pairs[0]
        assert "count" in pairs[0]

    def test_pair_structure(self, db: ChatDB):
        pairs = db.get_relationship_pairs()
        p = pairs[0]
        assert "uin" in p["player_a"]
        assert "playername" in p["player_a"]
        assert "uin" in p["player_b"]
        assert "playername" in p["player_b"]

    def test_ordered_by_count_desc(self, db: ChatDB):
        pairs = db.get_relationship_pairs()
        counts = [p["count"] for p in pairs]
        assert counts == sorted(counts, reverse=True)

    def test_respects_limit(self, db: ChatDB):
        pairs = db.get_relationship_pairs(limit=1)
        assert len(pairs) == 1

    def test_resolves_player_names(self, db: ChatDB):
        db.upsert_player(uin=1, playername="Alice")
        db.upsert_player(uin=2, playername="Bob")
        pairs = db.get_relationship_pairs()
        pair = next(p for p in pairs if p["player_a"]["uin"] == 1 and p["player_b"]["uin"] == 2)
        assert pair["player_a"]["playername"] == "Alice"
        assert pair["player_b"]["playername"] == "Bob"


class TestGetRelationshipWith:
    def test_returns_other_parties(self, db: ChatDB):
        result = db.get_relationship_with(1)
        assert len(result) >= 1
        assert "other" in result[0]
        assert "count" in result[0]

    def test_other_has_uin_and_name(self, db: ChatDB):
        result = db.get_relationship_with(1)
        assert "uin" in result[0]["other"]
        assert "playername" in result[0]["other"]

    def test_counts_only_friend_messages(self, db: ChatDB):
        result = db.get_relationship_with(1)
        total = sum(r["count"] for r in result)
        assert total == 2


# ---------------------------------------------------------------------------
# F11 — backfill
# ---------------------------------------------------------------------------


class TestBackfill:
    @pytest.fixture()
    def bdb(self, tmp_path: Path) -> ChatDB:
        """Fresh DB seeded with messages (same uin, two names) and sessions."""
        db_path = str(tmp_path / "test_backfill.db")
        d = ChatDB(db_path)

        # Same uin=50 with name "OldName" then "NewName" (name change)
        d.insert(
            uin=50,
            playername="OldName",
            message="early msg",
            session_type="friend",
            direction="incoming",
            des_uin=1,
            timestamp="2025-01-01 08:00:00",
        )
        d.insert(
            uin=50,
            playername="OldName",
            message="still old",
            session_type="friend",
            direction="incoming",
            des_uin=1,
            timestamp="2025-01-01 09:00:00",
        )
        d.insert(
            uin=50,
            playername="NewName",
            message="renamed!",
            session_type="friend",
            direction="incoming",
            des_uin=1,
            timestamp="2025-01-02 10:00:00",
        )
        d.insert(
            uin=50,
            playername="NewName",
            message="latest msg",
            session_type="friend",
            direction="incoming",
            des_uin=1,
            timestamp="2025-01-02 11:00:00",
        )

        # Closed room session (id=1) with messages
        d.conn.execute(
            "INSERT INTO room_sessions "
            "(id, room_id, room_name, host_uin, start_time, end_time, status) "
            "VALUES (1, 200, 'BackfillRoom', 999, "
            "'2025-03-01 12:00:00', '2025-03-01 12:30:00', 'closed')"
        )
        d.insert(
            uin=50,
            playername="NewName",
            message="room hello",
            room_id=200,
            room_name="BackfillRoom",
            host_uin=999,
            session_id=1,
            session_type="room",
            timestamp="2025-03-01 12:05:00",
        )

        # Closed room session (id=2) already summarized
        d.conn.execute(
            "INSERT INTO room_sessions "
            "(id, room_id, room_name, host_uin, start_time, end_time, status) "
            "VALUES (2, 300, 'AlreadySummarized', 888, "
            "'2025-04-01 09:00:00', '2025-04-01 09:15:00', 'closed')"
        )
        d.insert(
            uin=50,
            playername="NewName",
            message="old room msg",
            room_id=300,
            room_name="AlreadySummarized",
            host_uin=888,
            session_id=2,
            session_type="room",
            timestamp="2025-04-01 09:05:00",
        )
        d.save_session_summary(2, {"session_type": "room", "message_count": 1})

        d.conn.commit()
        return d

    def test_returns_correct_count(self, bdb: ChatDB):
        assert bdb.backfill_players() == 1

    def test_current_name_is_latest(self, bdb: ChatDB):
        bdb.backfill_players()
        p = bdb.get_player(50)
        assert p["current_name"] == "NewName"

    def test_first_and_last_seen_from_messages(self, bdb: ChatDB):
        bdb.backfill_players()
        p = bdb.get_player(50)
        assert p["first_seen"] == "2025-01-01 08:00:00"
        assert p["last_seen"] == "2025-04-01 09:05:00"

    def test_name_history_has_two_rows(self, bdb: ChatDB):
        bdb.backfill_players()
        hist = bdb.get_player_history(50)
        assert len(hist) == 2

    def test_name_history_old_name_closed(self, bdb: ChatDB):
        bdb.backfill_players()
        hist = bdb.get_player_history(50)
        old = next(h for h in hist if h["name"] == "OldName")
        assert old["from_ts"] == "2025-01-01 08:00:00"
        assert old["to_ts"] == "2025-01-02 10:00:00"

    def test_name_history_new_name_open(self, bdb: ChatDB):
        bdb.backfill_players()
        hist = bdb.get_player_history(50)
        new = next(h for h in hist if h["name"] == "NewName")
        assert new["from_ts"] == "2025-01-02 10:00:00"
        assert new["to_ts"] is None

    def test_idempotent_second_run_returns_zero(self, bdb: ChatDB):
        bdb.backfill_players()
        assert bdb.backfill_players() == 0

    def test_idempotent_second_run_no_duplicate_rows(self, bdb: ChatDB):
        bdb.backfill_players()
        bdb.backfill_players()
        p = bdb.get_player(50)
        assert p is not None
        hist = bdb.get_player_history(50)
        assert len(hist) == 2

    def test_session_summaries_stores_closed_session(self, bdb: ChatDB):
        n = bdb.backfill_session_summaries()
        assert n >= 1
        s = bdb.get_session_summary(1)
        assert s is not None
        assert s["message_count"] >= 1

    def test_session_summaries_skips_existing(self, bdb: ChatDB):
        bdb.backfill_session_summaries()
        s = bdb.get_session_summary(2)
        assert s is not None
        assert s["message_count"] == 1

    def test_session_summaries_idempotent(self, bdb: ChatDB):
        bdb.backfill_session_summaries()
        n2 = bdb.backfill_session_summaries()
        assert n2 == 0


class TestClassifyChatType:
    """classify_chat_type(msgtype, team_id) — msgtype=3 ambiguity resolution."""

    def test_room_chat(self):
        assert classify_chat_type(0, 0) == (0, "room")

    def test_room_tips_system(self):
        assert classify_chat_type(1, 0) == (5, "room")

    def test_system_tips(self):
        assert classify_chat_type(2, 0) == (5, "room")

    def test_friend_chat_without_team_id(self):
        # Friend private chat forwarded by MWRC core ChatContentFrameEvent.
        assert classify_chat_type(3, 0) == (1, "friend")

    def test_team_chat_with_team_id(self):
        # Team message from ON_TEAM_MSG_RECIVE / reqTeamChat hooks.
        assert classify_chat_type(3, 123) == (3, "team")

    def test_in_room_tips(self):
        assert classify_chat_type(5, 0) == (0, "room")

    def test_unknown_msgtype_defaults_room(self):
        assert classify_chat_type(99, 0) == (0, "room")


class TestHasSimilarMessage:
    """has_similar_message dedup: same uin+message within window, any direction."""

    @pytest.fixture()
    def dedup_db(self, tmp_path):
        db = ChatDB(str(tmp_path / "dedup.db"))
        db.insert(
            uin=555,
            playername="Fri",
            message="hi there",
            chat_type=1,
            session_type="friend",
            des_uin=0,
            timestamp="2026-08-16 10:00:00",
        )
        # outgoing record, same uin, different des_uin
        db.insert(
            uin=555,
            playername="Fri",
            message="hi there",
            chat_type=1,
            session_type="friend",
            des_uin=999,
            direction="outgoing",
            timestamp="2026-08-16 10:00:03",
        )
        yield db
        db.close()

    def test_detects_same_message_within_window(self, dedup_db):
        assert dedup_db.has_similar_message(555, "hi there", "2026-08-16 10:00:05")

    def test_detects_across_direction_and_des_uin(self, dedup_db):
        # outgoing record has des_uin=999; has_friend_message(555, 0, ...) misses it
        assert not dedup_db.has_friend_message(555, 0, "hi there", "2026-08-16 10:00:05")
        assert dedup_db.has_similar_message(555, "hi there", "2026-08-16 10:00:05")

    def test_no_match_outside_window(self, dedup_db):
        assert not dedup_db.has_similar_message(555, "hi there", "2026-08-16 10:05:00")

    def test_no_match_different_message(self, dedup_db):
        assert not dedup_db.has_similar_message(555, "different", "2026-08-16 10:00:05")

    def test_ignores_other_uin(self, dedup_db):
        assert not dedup_db.has_similar_message(777, "hi there", "2026-08-16 10:00:05")


class TestMergeFrom:
    """merge_from: consolidate another per-user DB (same account, other device)."""

    @pytest.fixture()
    def merge_dbs(self, tmp_path):
        dst = ChatDB(str(tmp_path / "dst.db"))
        src = ChatDB(str(tmp_path / "src.db"))
        # dst: room session S1 + 2 room msgs + 1 friend msg
        s1 = dst.get_or_create_session("room", room_id=100, room_name="RoomA")
        dst.insert(
            uin=555,
            playername="Fri",
            message="dst room 1",
            chat_type=0,
            room_id=100,
            room_name="RoomA",
            session_id=s1,
            timestamp="2026-08-01 10:00:00",
        )
        dst.insert(
            uin=555,
            playername="Fri",
            message="dst room 2",
            chat_type=0,
            room_id=100,
            room_name="RoomA",
            session_id=s1,
            timestamp="2026-08-01 10:01:00",
        )
        dst.insert(
            uin=555,
            playername="Fri",
            message="shared friend msg",
            chat_type=1,
            session_type="friend",
            des_uin=666,
            timestamp="2026-08-01 11:00:00",
        )
        dst.close_session(s1)
        # src: same friend msg (dup), 2 msgs in a session matching dst S1 (remap),
        # 1 msg in a brand-new session (create), 1 bookmark on the new-session msg
        s_same = src.get_or_create_session("room", room_id=100, room_name="RoomA")
        src.insert(
            uin=555,
            playername="Fri",
            message="shared friend msg",
            chat_type=1,
            session_type="friend",
            des_uin=666,
            timestamp="2026-08-01 11:00:00",
        )
        src.insert(
            uin=555,
            playername="Fri",
            message="src room 1",
            chat_type=0,
            room_id=100,
            room_name="RoomA",
            session_id=s_same,
            timestamp="2026-08-01 10:02:00",
        )
        src.insert(
            uin=555,
            playername="Fri",
            message="src room 2",
            chat_type=0,
            room_id=100,
            room_name="RoomA",
            session_id=s_same,
            timestamp="2026-08-01 10:03:00",
        )
        src.close_session(s_same)
        s_new = src.get_or_create_session("room", room_id=200, room_name="RoomB")
        src.insert(
            uin=777,
            playername="Other",
            message="new session msg",
            chat_type=0,
            room_id=200,
            room_name="RoomB",
            session_id=s_new,
            timestamp="2026-08-02 09:00:00",
        )
        src.close_session(s_new)
        new_msg_id = src.conn.execute(
            "SELECT id FROM messages WHERE message='new session msg'"
        ).fetchone()[0]
        src.add_bookmark(new_msg_id, "room", "Other", "new session msg", "2026-08-02 09:00:00")
        dst.close()
        src.close()
        return str(tmp_path / "dst.db"), str(tmp_path / "src.db")

    def test_merge_counts(self, merge_dbs):
        dst_path, src_path = merge_dbs
        db = ChatDB(dst_path)
        try:
            c = db.merge_from(src_path)
            assert c["messages"] == 3, c  # dup friend msg skipped
            assert c["sessions"] == 1, c  # only the new RoomB session
        finally:
            db.close()

    def test_dedup_skips_existing_message(self, merge_dbs):
        dst_path, _src_path = merge_dbs
        db = ChatDB(dst_path)
        try:
            n = db.conn.execute(
                "SELECT COUNT(*) FROM messages WHERE message='shared friend msg'"
            ).fetchone()[0]
            assert n == 1
        finally:
            db.close()

    def test_session_remap_reuses_dst_session(self, merge_dbs):
        dst_path, src_path = merge_dbs
        db = ChatDB(dst_path)
        try:
            db.merge_from(src_path)
            dst_s1 = db.conn.execute(
                "SELECT id FROM room_sessions WHERE room_id=100 AND room_name='RoomA'"
            ).fetchone()[0]
            sids = [
                r["session_id"]
                for r in db.conn.execute(
                    "SELECT session_id FROM messages WHERE message IN ('src room 1','src room 2')"
                ).fetchall()
            ]
            assert sids == [dst_s1, dst_s1], sids
        finally:
            db.close()

    def test_new_session_created_for_unmatched(self, merge_dbs):
        dst_path, src_path = merge_dbs
        db = ChatDB(dst_path)
        try:
            db.merge_from(src_path)
            row = db.conn.execute(
                "SELECT m.session_id, s.room_name FROM messages m "
                "LEFT JOIN room_sessions s ON m.session_id = s.id "
                "WHERE m.message='new session msg'"
            ).fetchone()
            assert row["room_name"] == "RoomB"
        finally:
            db.close()

    def test_bookmark_remapped_to_merged_message(self, merge_dbs):
        dst_path, src_path = merge_dbs
        db = ChatDB(dst_path)
        try:
            db.merge_from(src_path)
            bm = db.get_bookmarks(limit=10)
            assert any(b["message"] == "new session msg" for b in bm)
            mid = db.conn.execute(
                "SELECT id FROM messages WHERE message='new session msg'"
            ).fetchone()[0]
            assert any(b["message_id"] == mid for b in bm)
        finally:
            db.close()

    def test_merge_idempotent(self, merge_dbs):
        dst_path, src_path = merge_dbs
        db = ChatDB(dst_path)
        try:
            db.merge_from(src_path)
            c2 = db.merge_from(src_path)
            assert c2["messages"] == 0 and c2["sessions"] == 0 and c2["bookmarks"] == 0, c2
        finally:
            db.close()
