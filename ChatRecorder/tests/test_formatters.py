"""Tests for gui_theme and gui_views shared formatting helpers."""

from datetime import UTC, datetime


def _local(s: str) -> str:
    """Expected local rendering of a stored UTC timestamp (tz-agnostic)."""
    dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    return dt.astimezone().strftime("%Y-%m-%d %H:%M:%S")


# ── fmt_time ────────────────────────────────────────────────────────────


class TestFmtTime:
    def test_extracts_hhmmss(self):
        from chatrecorder.gui.views import fmt_time

        assert fmt_time("2026-08-08 14:30:45") == _local("2026-08-08 14:30:45")[11:19]

    def test_fallback_short_string(self):
        from chatrecorder.gui.views import fmt_time

        # Original fallback: str(ts)[-8:] — full 8-char string returned
        assert fmt_time("abc12345") == "abc12345"

    def test_empty_returns_placeholder(self):
        from chatrecorder.gui.views import fmt_time

        assert fmt_time("") == "??:??:??"

    def test_none_returns_placeholder(self):
        from chatrecorder.gui.views import fmt_time

        assert fmt_time(None) == "??:??:??"


# ── fmt_datetime ────────────────────────────────────────────────────────


class TestFmtDatetime:
    def test_full_iso(self):
        from chatrecorder.gui.views import fmt_datetime

        assert fmt_datetime("2026-08-08T14:30:45.123") == _local("2026-08-08 14:30:45")

    def test_empty_returns_empty(self):
        from chatrecorder.gui.views import fmt_datetime

        assert fmt_datetime("") == ""


# ── format_message_line ─────────────────────────────────────────────────


class TestFormatMessageLine:
    def test_room_type(self):
        from chatrecorder.gui.views import format_message_line

        msg = {
            "chat_type": 0,
            "timestamp": "2026-08-08 14:30:45",
            "playername": "Alice",
            "uin": 123,
            "message": "hello",
            "room_id": 42,
        }
        color, line = format_message_line(msg)
        assert "[Room:42]" not in line
        assert "Alice" in line
        assert "hello" in line
        assert color.startswith("#")

    def test_friend_outgoing(self):
        from chatrecorder.gui.views import format_message_line

        msg = {
            "chat_type": 1,
            "timestamp": "2026-08-08 14:30:45",
            "playername": "Bob",
            "uin": 100,
            "des_uin": 2,
            "message": "hi",
            "direction": "outgoing",
        }
        _color, line = format_message_line(msg)
        assert "[Friend\u2192]" in line
        assert "Bob" in line
        # direction is encoded once by the icon, not duplicated on the name
        assert "\u2192 Bob" not in line
        # outgoing messages show the destination uin
        assert "(2)" in line

    def test_friend_incoming(self):
        from chatrecorder.gui.views import format_message_line

        msg = {
            "chat_type": 1,
            "timestamp": "2026-08-08 14:30:45",
            "playername": "Bob",
            "uin": 100,
            "message": "hi",
            "direction": "incoming",
        }
        _color, line = format_message_line(msg)
        assert "[Friend\u2190]" in line
        assert "Bob" in line

    def test_system_type(self):
        from chatrecorder.gui.views import format_message_line

        msg = {
            "chat_type": 5,
            "timestamp": "2026-08-08 14:30:45",
            "playername": "System",
            "uin": 0,
            "message": "server restart",
        }
        _color, line = format_message_line(msg)
        assert "[Sys]" in line
        assert "server restart" in line
        # system messages drop the redundant "System (0)" player decoration
        assert "System (0)" not in line


# ── bar_chart_text ──────────────────────────────────────────────────────


class TestBarChartText:
    def test_zero_value_all_empty(self):
        from chatrecorder.gui.views import bar_chart_text

        result = bar_chart_text(0, 100, width=10)
        assert result == "\u2591" * 10

    def test_full_value_all_filled(self):
        from chatrecorder.gui.views import bar_chart_text

        result = bar_chart_text(100, 100, width=10)
        assert result == "\u2588" * 10

    def test_length_matches_width(self):
        from chatrecorder.gui.views import bar_chart_text

        assert len(bar_chart_text(5, 20, width=15)) == 15
        assert len(bar_chart_text(0, 1, width=30)) == 30


# ── get_chat_color ──────────────────────────────────────────────────────


class TestGetChatColor:
    def test_dark_variant(self):
        from chatrecorder.gui.theme import get_chat_color

        assert get_chat_color(0, dark=True) == "#7dcfff"

    def test_light_variant(self):
        from chatrecorder.gui.theme import get_chat_color

        assert get_chat_color(0, dark=False) == "#0066cc"

    def test_all_chat_types_dark(self):
        from chatrecorder.gui.theme import get_chat_color

        expected = {
            0: "#7dcfff",
            1: "#9ece6a",
            2: "#73daca",
            3: "#e0af68",
            4: "#bb9af7",
            5: "#f7768e",
        }
        for ct, color in expected.items():
            assert get_chat_color(ct, dark=True) == color

    def test_unknown_type_falls_back(self):
        from chatrecorder.gui.theme import get_chat_color

        c = get_chat_color(999, dark=True)
        assert isinstance(c, str)
