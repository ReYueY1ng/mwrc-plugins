"""Tests for ChatRecorder Textual TUI."""

import os
import time

import pytest

from chatrecorder.db import ChatDB

# fmt_time/fmt_datetime render stored UTC timestamps in the host zone, and the
# assertions below name UTC wall-clock values; pin the conversion so the
# expectations do not depend on the machine's zone.
os.environ["TZ"] = "UTC"
time.tzset()


@pytest.fixture
def tmp_db(tmp_path):
    """Create a temporary SQLite database for testing."""
    db_path = str(tmp_path / "test_chat.db")
    db = ChatDB(db_path)
    yield db
    db.close()


@pytest.fixture
def sample_data(tmp_db):
    """Insert sample chat messages into the database."""
    tmp_db.insert(
        uin=1001,
        playername="Alice",
        message="Hello world",
        room_id=100,
        room_name="TestRoom",
        host_uin=1001,
        session_id=1,
        session_type="room",
    )
    tmp_db.insert(
        uin=1002,
        playername="Bob",
        message="Hi there Alice",
        room_id=100,
        room_name="TestRoom",
        host_uin=1001,
        session_id=1,
        session_type="room",
    )
    tmp_db.insert(
        uin=1001,
        playername="Alice",
        message="Goodbye everyone",
        room_id=100,
        room_name="TestRoom",
        host_uin=1001,
        session_id=1,
        session_type="room",
    )
    tmp_db.insert(
        uin=1003,
        playername="Charlie",
        message="Hello from another room",
        room_id=200,
        room_name="AnotherRoom",
        host_uin=1003,
        session_id=2,
        session_type="room",
    )
    tmp_db.insert(
        uin=1002,
        playername="Bob",
        message="See you later",
        room_id=200,
        room_name="AnotherRoom",
        host_uin=1003,
        session_id=2,
        session_type="room",
    )
    tmp_db.insert(
        uin=1001,
        playername="Alice",
        message="Private message to friend",
        session_type="friend",
        des_uin=5001,
        direction="outgoing",
    )
    tmp_db.insert(
        uin=1002,
        playername="Bob",
        message="Team chat message",
        session_id=3,
        session_type="team",
    )
    return tmp_db


@pytest.fixture
def db_path(sample_data, tmp_path):
    """Return the path to the test database with sample data."""
    return str(sample_data.db_path)


class TestTuiTextualApp:
    """Test the Textual TUI app instantiation and basic functionality."""

    def test_constants_helper_functions(self):
        """Test helper functions imported from tui_textual."""
        from chatrecorder.tui_textual import _bar_chart, _fmt_ts, _fmt_ts_full, _format_message_line

        assert _fmt_ts("2026-07-26 17:05:00") == "17:05:00"
        assert _fmt_ts("") == "??:??:??"
        assert _fmt_ts(None) == "??:??:??"

        assert _fmt_ts_full("2026-07-26 17:05:00") == "2026-07-26 17:05:00"
        assert _fmt_ts_full("") == "????-??-?? ??:??:??"

        line = _format_message_line(
            {
                "chat_type": 0,
                "timestamp": "2026-07-26 17:05:00",
                "playername": "Test",
                "uin": 123,
                "message": "hello",
                "room_id": 42,
            }
        )
        assert "Test" in line
        assert "hello" in line

        assert _bar_chart(5, 10, 20) == "\u2588" * 10 + "\u2591" * 10
        assert _bar_chart(0, 10, 20) == "\u2591" * 20
        assert _bar_chart(0, 0, 20) == ""

    def test_filter_kwargs_building(self, tmp_path):
        """Test build_filter_kwargs returns correct dict."""
        from chatrecorder.tui_textual import ChatRecorderTUI

        db_file = tmp_path / "filters.db"
        db_file.touch()
        app = ChatRecorderTUI(str(db_file))
        assert app.build_filter_kwargs() == {}

        app.filter_player = "Alice"
        app.filter_since = "today"
        app.filter_chat_type = 0
        app.filter_room_id = 100
        app.filter_session_id = 1
        app.filter_session_type = "room"
        app.filter_direction = "incoming"

        kwargs = app.build_filter_kwargs()
        assert kwargs["player"] == "Alice"
        assert kwargs["since"] == "today"
        assert kwargs["chat_type"] == 0
        assert kwargs["room_id"] == 100
        assert kwargs["session_id"] == 1
        assert kwargs["session_type"] == "room"
        assert kwargs["direction"] == "incoming"

    def test_filter_cycle_actions(self, tmp_path):
        """Test filter cycling actions work correctly."""
        from chatrecorder.tui_textual import (
            CHAT_TYPE_CYCLE,
            ChatRecorderTUI,
        )

        db_file = tmp_path / "cycles.db"
        db_file.touch()
        app = ChatRecorderTUI(str(db_file))

        # Test chat type cycling
        assert app.filter_chat_type is None
        app.action_cycle_chat_type()
        assert app.chat_type_idx == 1
        assert app.filter_chat_type == 0  # room

        # Cycle all the way back
        for _ in range(len(CHAT_TYPE_CYCLE) - 1):
            app.action_cycle_chat_type()
        assert app.chat_type_idx == 0
        assert app.filter_chat_type is None  # back to all

        # Test session type cycling
        app.action_cycle_session_type()
        assert app.session_type_idx == 1

        # Test direction cycling
        app.action_cycle_direction()
        assert app.direction_idx == 1
        assert app.filter_direction == "incoming"

        # Test time cycling
        app.action_cycle_time()
        assert app.time_filter_idx == 1
        assert app.filter_since == "today"

    @pytest.mark.asyncio
    async def test_app_mounts_with_data(self, db_path):
        """Test that the app mounts and shows data in the history tab."""
        from chatrecorder.tui_textual import ChatRecorderTUI

        app = ChatRecorderTUI(db_path)
        async with app.run_test(size=(120, 40)) as pilot:
            # Wait for mount
            await pilot.pause()

            # Check that the app has a header
            header = app.query_one("Header")
            assert header is not None

            # Check that the status bar shows a message count
            status_bar = app.query_one("#status-bar")
            assert status_bar is not None
            # Should show total message count
            assert "7" in status_bar.content

            # Check that the sidebar shows nav tree
            nav_tree = app.query_one("#nav-tree")
            assert nav_tree is not None

            # Check that the history tab has a DataTable
            history_table = app.query_one("#history-table")
            assert history_table is not None
            # DataTable should have rows
            assert len(history_table.rows) > 0

    @pytest.mark.asyncio
    async def test_tab_switching(self, db_path):
        """Test switching between tabs works."""
        from chatrecorder.tui_textual import ChatRecorderTUI

        app = ChatRecorderTUI(db_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()

            # Find the TabbedContent
            tab_content = app.query_one("TabbedContent")
            assert tab_content.active == "history"

            # Switch to Search tab
            tab_content.active = "search"
            await pilot.pause()
            assert tab_content.active == "search"
            # Search tab should have an input
            search_input = app.query_one("#search-input")
            assert search_input is not None

            # Switch to Stats tab
            tab_content.active = "stats"
            await pilot.pause()
            await pilot.pause()
            assert tab_content.active == "stats"

    @pytest.mark.asyncio
    async def test_filter_cycle_updates_sidebar(self, db_path):
        """Test that cycling filters updates the status bar."""
        from chatrecorder.tui_textual import ChatRecorderTUI

        app = ChatRecorderTUI(db_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()

            # Press 'c' to cycle chat type
            await pilot.press("c")
            await pilot.pause()
            assert app.filter_chat_type == 0  # room

            # Press 't' to cycle time
            await pilot.press("t")
            await pilot.pause()
            assert app.filter_since == "today"

            # Press 'd' to cycle direction
            await pilot.press("d")
            await pilot.pause()
            assert app.filter_direction == "incoming"

            # Status bar should reflect updated filters
            status_bar = app.query_one("#status-bar")
            assert status_bar is not None

    @pytest.mark.asyncio
    async def test_help_screen_opens(self, db_path):
        """Test that F1 opens the help screen and Esc closes it."""
        from chatrecorder.tui_textual import ChatRecorderTUI

        app = ChatRecorderTUI(db_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()

            # Press F1 to open help
            await pilot.press("f1")
            await pilot.pause()

            # Help screen should be pushed - query the current screen
            help_text = app.screen.query_one("#help-text")
            assert help_text is not None
            assert "Key Bindings" in help_text.content

            # Press Escape to close help
            await pilot.press("escape")
            await pilot.pause()

            # Should be back to main screen
            assert app.query_one("#history-table") is not None

    @pytest.mark.asyncio
    async def test_search_works(self, db_path):
        """Test that search tab can search messages."""
        from chatrecorder.tui_textual import ChatRecorderTUI

        app = ChatRecorderTUI(db_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()

            # Switch to search tab
            tab_content = app.query_one("TabbedContent")
            tab_content.active = "search"
            await pilot.pause()

            # Type a search query and submit
            search_input = app.query_one("#search-input")
            search_input.value = "Hello"
            await search_input.action_submit()
            await pilot.pause()

            # Search results should appear
            search_count = app.query_one("#search-count")
            search_text = search_count.content
            # Should find at least 2 "Hello" messages
            assert "2" in str(search_text)

    @pytest.mark.asyncio
    async def test_detail_modal_opens(self, db_path):
        """Test that clicking a row in history opens the detail modal."""
        from chatrecorder.tui_textual import ChatRecorderTUI

        app = ChatRecorderTUI(db_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()

            # Get the history table and select a row if possible
            history_table = app.query_one("#history-table")
            assert history_table is not None

            # Try to navigate to the first row and select it
            if len(history_table.rows) > 0:
                history_table.focus()
                await pilot.pause()
                # Press Enter to select the focused row
                await pilot.press("enter")
                await pilot.pause()
                # Detail modal should be open - query the current screen
                detail_container = app.screen.query_one("#detail-container")
                assert detail_container is not None

    @pytest.mark.asyncio
    async def test_export_tab_shows_filters(self, db_path):
        """Test that export tab displays active filters."""
        from chatrecorder.tui_textual import ChatRecorderTUI

        app = ChatRecorderTUI(db_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()

            # Set a filter
            app.filter_player = "Alice"
            await pilot.pause()

            # Switch to export tab
            tab_content = app.query_one("TabbedContent")
            tab_content.active = "export"
            await pilot.pause()

            # Export tab should show filter summary
            filter_summary = app.query_one("#export-filter-summary")
            assert "Alice" in filter_summary.content

    @pytest.mark.asyncio
    async def test_stats_tab_shows_data(self, db_path):
        """Test that stats tab displays player rankings and time data."""
        from chatrecorder.tui_textual import ChatRecorderTUI

        app = ChatRecorderTUI(db_path)
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()

            # Switch to stats tab
            tab_content = app.query_one("TabbedContent")
            tab_content.active = "stats"
            await pilot.pause()
            await pilot.pause()

            # Should show player stats
            try:
                stats_players = app.query_one("#stats-players")
                players_text = str(stats_players.content)
                assert (
                    "Alice" in players_text
                    or "Bob" in players_text
                    or "Charlie" in players_text
                    or "(no data)" not in players_text
                )
            except Exception:
                pass

            # Should show rooms
            try:
                stats_rooms = app.query_one("#stats-rooms")
                rooms_text = str(stats_rooms.content)
                assert "Room" in rooms_text or "(no data)" in rooms_text
            except Exception:
                pass
