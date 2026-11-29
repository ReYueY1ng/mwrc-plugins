"""Tests for gui_state — shared filter state for the Flet GUI."""

from chatrecorder.gui.state import (
    CHAT_TYPE_CYCLE,
    DIRECTION_CYCLE,
    SESSION_TYPE_CYCLE,
    TIME_FILTERS,
    FilterState,
    build_filter_kwargs,
    cycle_chat_type,
    cycle_direction,
    cycle_session_type,
    cycle_time,
    list_presets,
    load_preset,
    save_preset,
)

# ── Default state ───────────────────────────────────────────────────


class TestDefaults:
    def test_default_all_none(self):
        s = FilterState()
        assert s.player is None
        assert s.since is None
        assert s.until is None
        assert s.chat_type is None
        assert s.room_id is None
        assert s.session_id is None
        assert s.session_type is None
        assert s.direction is None
        assert s.chat_type_idx == 0
        assert s.session_type_idx == 0
        assert s.direction_idx == 0
        assert s.time_filter_idx == 0

    def test_build_filter_kwargs_empty(self):
        s = FilterState()
        assert build_filter_kwargs(s) == {}


# ── build_filter_kwargs ─────────────────────────────────────────────


class TestBuildFilterKwargs:
    def test_build_filter_kwargs_populated(self):
        s = FilterState(
            player="Alice",
            since="1d",
            chat_type=1,
            room_id=5,
            session_id=3,
            session_type="team",
            direction="incoming",
        )
        kw = build_filter_kwargs(s)
        assert kw == {
            "player": "Alice",
            "since": "1d",
            "chat_type": 1,
            "room_id": 5,
            "session_id": 3,
            "session_type": "team",
            "direction": "incoming",
        }

    def test_direction_all_excluded_when_none(self):
        s = FilterState(direction="all")
        kw = build_filter_kwargs(s)
        # "all" is a valid value (not None), so it should be included
        assert kw["direction"] == "all"


# ── Cycle helpers ───────────────────────────────────────────────────


class TestCycleChatType:
    def test_cycle_chat_type_wraps(self):
        s = FilterState()
        seen = []
        for _ in range(len(CHAT_TYPE_CYCLE)):
            s = cycle_chat_type(s)
            seen.append((s.chat_type_idx, s.chat_type))
        # After cycling through all items, idx wraps to 0 and chat_type=None
        assert seen[-1] == (0, None)
        # Verify mapping: room→0, friend→1, ..., system→5
        assert seen[0] == (1, 0)  # room
        assert seen[1] == (2, 1)  # friend
        assert seen[2] == (3, 2)  # group
        assert seen[3] == (4, 3)  # team
        assert seen[4] == (5, 4)  # family
        assert seen[5] == (6, 5)  # system
        assert seen[6] == (0, None)  # all


class TestCycleTime:
    def test_cycle_time_wraps(self):
        s = FilterState()
        seen = []
        for _ in range(len(TIME_FILTERS)):
            s = cycle_time(s)
            seen.append((s.time_filter_idx, s.since))
        assert seen[-1] == (0, None)
        # Verify: today→"today", ..., 30d→"30d"
        assert seen[0] == (1, "today")
        assert seen[1] == (2, "yesterday")
        assert seen[2] == (3, "1d")
        assert seen[3] == (4, "3d")
        assert seen[4] == (5, "7d")
        assert seen[5] == (6, "30d")
        assert seen[6] == (0, None)


class TestCycleDirection:
    def test_cycle_direction_wraps(self):
        s = FilterState()
        seen = []
        for _ in range(len(DIRECTION_CYCLE)):
            s = cycle_direction(s)
            seen.append((s.direction_idx, s.direction))
        assert seen[-1] == (0, None)
        assert seen[0] == (1, "incoming")
        assert seen[1] == (2, "outgoing")
        assert seen[2] == (0, None)


class TestCycleSessionType:
    def test_cycle_session_type_wraps(self):
        s = FilterState()
        seen = []
        for _ in range(len(SESSION_TYPE_CYCLE)):
            s = cycle_session_type(s)
            seen.append((s.session_type_idx, s.session_type))
        assert seen[-1] == (0, None)
        assert seen[0] == (1, "room")
        assert seen[1] == (2, "team")
        assert seen[2] == (0, None)


# ── Presets ─────────────────────────────────────────────────────────


class TestPresets:
    def test_preset_roundtrip(self, tmp_path):
        path = str(tmp_path / "presets.json")
        s = FilterState(
            player="Bob",
            since="7d",
            until="2025-01-01",
            chat_type=3,
            room_id=42,
            session_id=99,
            session_type="room",
            direction="outgoing",
            chat_type_idx=4,
            session_type_idx=1,
            direction_idx=2,
            time_filter_idx=5,
        )
        save_preset(path, "test1", s)
        names = list_presets(path)
        assert "test1" in names

        s2 = FilterState()
        loaded = load_preset(path, "test1", s2)
        assert loaded is True
        assert s2.player == "Bob"
        assert s2.since == "7d"
        assert s2.until == "2025-01-01"
        assert s2.chat_type == 3
        assert s2.room_id == 42
        assert s2.session_id == 99
        assert s2.session_type == "room"
        assert s2.direction == "outgoing"
        assert s2.chat_type_idx == 4
        assert s2.session_type_idx == 1
        assert s2.direction_idx == 2
        assert s2.time_filter_idx == 5

        # load unknown name returns False
        assert load_preset(path, "nonexistent", s2) is False

    def test_presets_file_merge(self, tmp_path):
        path = str(tmp_path / "presets.json")
        s1 = FilterState(player="Alice", chat_type=1)
        save_preset(path, "alpha", s1)
        s2 = FilterState(player="Bob", since="3d")
        save_preset(path, "beta", s2)

        names = list_presets(path)
        assert sorted(names) == ["alpha", "beta"]

        restored = FilterState()
        load_preset(path, "alpha", restored)
        assert restored.player == "Alice"
        assert restored.chat_type == 1

        load_preset(path, "beta", restored)
        assert restored.player == "Bob"
        assert restored.since == "3d"

    def test_list_presets_missing_file(self, tmp_path):
        path = str(tmp_path / "nonexistent.json")
        assert list_presets(path) == []
