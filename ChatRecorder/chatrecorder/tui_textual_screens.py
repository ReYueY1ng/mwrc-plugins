"""Tab content widgets, modal screens, and helpers for ChatRecorder TUI."""

import asyncio
import contextlib
import re
from datetime import UTC, datetime
from typing import ClassVar

from loguru import logger
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import Button, DataTable, Input, RichLog, Static, TabbedContent, TabPane
from textual.worker import get_current_worker

_TIME_RE = re.compile(r"\d{2}:\d{2}:\d{2}")
_TS_FMTS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")


def _utc_to_local(ts):
    """Convert a stored UTC timestamp to local 'YYYY-MM-DD HH:MM:SS'."""
    if not ts:
        return ""
    s = str(ts).strip()
    for fmt in _TS_FMTS:
        try:
            dt = datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
        return dt.replace(tzinfo=UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    return ""


def fmt_time(ts):
    """Return local HH:MM:SS for a stored UTC timestamp."""
    if not ts:
        return "??:??:??"
    local = _utc_to_local(str(ts))
    if local:
        return local[11:19]
    m = _TIME_RE.search(str(ts))
    return m.group(0) if m else str(ts)[-8:]


def fmt_datetime(ts):
    """Return local 'YYYY-MM-DD HH:MM:SS' for a stored UTC timestamp."""
    if not ts:
        return ""
    local = _utc_to_local(str(ts))
    if local:
        return local
    return str(ts)[:19]


# Additional CSS for profile modal (loaded by app if available)
PROFILE_CSS = """
#profile-container {
    width: 60; height: auto; background: #1f2335; border: solid #7dcfff; padding: 1 2;
}
#profile-title { text-style: bold; color: #7dcfff; padding: 0 0 1 0; }
#profile-container Horizontal { height: auto; }
"""


# ── ChatContent — Tabbed container for all views ───────────────────────


class ChatContent(Static):
    """Tabbed container holding every view as a tab."""

    def compose(self):
        with TabbedContent():
            with TabPane("History", id="history"):
                yield HistoryTab()
            with TabPane("Search", id="search"):
                yield SearchTab()
            with TabPane("Stats", id="stats"):
                yield StatsTab()
            with TabPane("Export", id="export"):
                yield ExportTab()
            with TabPane("Realtime", id="realtime"):
                yield RealtimeTab()
            with TabPane("Friends", id="friends"):
                yield FriendsTab()
            with TabPane("Events", id="events"):
                yield EventsTab()
            with TabPane("Sessions", id="sessions"):
                yield SessionBrowserTab()
            with TabPane("Bookmarks", id="bookmarks"):
                yield BookmarksTab()


CHAT_TYPE_LABELS = {0: "Room", 1: "Friend", 2: "Group", 3: "Team", 4: "Family", 5: "System"}


# ── History Tab ────────────────────────────────────────────────────────


class HistoryTab(Static):
    """Message history displayed as a DataTable."""

    def compose(self):
        yield DataTable(cursor_type="row", id="history-table")

    def on_mount(self):
        self._messages = []
        self.query_one("#history-table", DataTable).add_columns(
            "Timestamp", "Type", "Player", "Message"
        )
        self.reload_data()

    def reload_data(self):
        filters = self.app.build_filter_kwargs()
        result = self.app.db.get_history(limit=500, offset=0, reverse=True, **filters)
        messages = result.get("messages", [])
        self._messages = messages
        table = self.query_one("#history-table", DataTable)
        table.clear()
        for msg in messages:
            chat_type = msg.get("chat_type", 0)
            ctype = CHAT_TYPE_LABELS.get(chat_type, "?")
            ts = fmt_datetime(msg.get("timestamp", "")) or "??:??:??"
            player = msg.get("playername", "?")
            if msg.get("chat_type") == 1 and msg.get("direction") == "outgoing":
                player = f"\u2192 {player}"
            text = msg.get("message", "")
            msg_type = msg.get("message_type", "x")
            table.add_row(ts, ctype, player, text, key="{}-{}".format(msg_type, msg.get("id", 0)))
        if self.app._history_scroll_to_bottom:
            self._scroll_to_bottom()
        else:
            self._scroll_to_top()
            self.app._history_scroll_to_bottom = True

    def _scroll_to_bottom(self):
        with contextlib.suppress(Exception):
            self.query_one("#history-table", DataTable).scroll_end(animate=False)

    def _scroll_to_top(self):
        with contextlib.suppress(Exception):
            self.query_one("#history-table", DataTable).scroll_home(animate=False)

    def on_data_table_row_selected(self, event):
        if event.data_table.id != "history-table":
            return
        row_key = event.row_key.value
        for msg in self._messages:
            msg_type = msg.get("message_type", "x")
            if "{}-{}".format(msg_type, msg.get("id", 0)) == row_key:
                self.app.push_screen(DetailModal(msg))
                return


# ── Search Tab ─────────────────────────────────────────────────────────


class SearchTab(Static):
    """Search with keyword input and results DataTable."""

    def compose(self):
        yield Input(placeholder="Search messages...", id="search-input")
        yield Static("", id="search-count")
        yield DataTable(cursor_type="row", id="search-table")

    def on_mount(self):
        table = self.query_one("#search-table", DataTable)
        table.add_columns("Timestamp", "Type", "Player", "Message")

    def on_input_submitted(self, event):
        if event.input.id == "search-input":
            keyword = event.value.strip()
            if keyword:
                self._run_search(keyword)

    def _run_search(self, keyword):
        filters = self.app.build_filter_kwargs()
        results = self.app.db.search(keyword, limit=200, **filters)
        self.query_one("#search-count", Static).update(f"{len(results)} results for '{keyword}'")
        table = self.query_one("#search-table", DataTable)
        table.clear()
        for msg in results:
            chat_type = msg.get("chat_type", 0)
            ctype = CHAT_TYPE_LABELS.get(chat_type, "?")
            ts = msg.get("timestamp", "")
            ts = fmt_time(ts)
            player = msg.get("playername", "?")
            if msg.get("chat_type") == 1 and msg.get("direction") == "outgoing":
                player = f"\u2192 {player}"
            text = msg.get("message", "")
            msg_type = msg.get("message_type", "x")
            table.add_row(ts, ctype, player, text, key="{}-{}".format(msg_type, msg.get("id", 0)))

    def on_data_table_row_selected(self, event):
        if event.data_table.id != "search-table":
            return
        row_key = event.row_key.value
        filters = self.app.build_filter_kwargs()
        result = self.app.db.search("", limit=500, **filters)
        for msg in result:
            msg_type = msg.get("message_type", "x")
            if "{}-{}".format(msg_type, msg.get("id", 0)) == row_key:
                self.app.push_screen(DetailModal(msg))
                return

    def reload_data(self):
        pass


# ── Stats Tab ──────────────────────────────────────────────────────────


class StatsTab(Static):
    """Statistics view: keyword trends, top players, time distribution, rooms."""

    def compose(self):
        with VerticalScroll():
            yield Input(placeholder="Keyword trend...", id="trend-input")
            yield Static("", id="trend-results")
            yield Static("", classes="stat-title spacer")
            yield Static("Top Players", classes="stat-title")
            yield DataTable(cursor_type="row", id="stats-players-table")
            yield Static("", classes="stat-title spacer")
            yield Static("Messages per Hour", classes="stat-title")
            yield DataTable(cursor_type="row", id="stats-time-table")
            yield Static("", classes="stat-title spacer")
            yield Static("Rooms", classes="stat-title")
            yield DataTable(cursor_type="row", id="stats-rooms-table")

    def on_mount(self):
        self._init_tables()
        self.reload_data()

    def _init_tables(self):
        tbl = self.query_one("#stats-players-table", DataTable)
        if not tbl.columns:
            tbl.add_columns("Count", "Player", "UIN")
        tbl = self.query_one("#stats-time-table", DataTable)
        if not tbl.columns:
            tbl.add_columns("Period", "Count", "Bar")
        tbl = self.query_one("#stats-rooms-table", DataTable)
        if not tbl.columns:
            tbl.add_columns("Room ID", "Name", "Messages")

    def reload_data(self):
        filters = self.app.build_filter_kwargs()
        self._init_tables()

        players = self.app.db.get_top_players(limit=20, **filters)
        players = [p for p in players if p.get("uin", 0) != 0]
        players_table = self.query_one("#stats-players-table", DataTable)
        players_table.clear()
        for p in players:
            players_table.add_row(
                str(p["msg_count"]), p["playername"], str(p["uin"]), key=str(p["uin"])
            )

        time_stats = self.app.db.get_time_stats(interval="hour", **filters)
        time_tbl = self.query_one("#stats-time-table", DataTable)
        time_tbl.clear()
        if time_stats:
            max_count = max(t["msg_count"] for t in time_stats) or 1
            for t in time_stats[-24:]:
                bar = _bar_chart_text(t["msg_count"], max_count, 20)
                time_tbl.add_row(t["period"], str(t["msg_count"]), bar)

        rooms = self.app.db.get_rooms()
        rooms_tbl = self.query_one("#stats-rooms-table", DataTable)
        rooms_tbl.clear()
        for r in rooms[:10]:
            name = r.get("room_name", "") or "(unnamed)"
            rooms_tbl.add_row(str(r["room_id"]), name, str(r["msg_count"]))

    def on_input_submitted(self, event):
        if event.input.id == "trend-input":
            keyword = event.value.strip()
            if keyword:
                self._show_keyword_trend(keyword)

    def _show_keyword_trend(self, keyword):
        filters = self.app.build_filter_kwargs()
        try:
            trend = self.app.db.get_keyword_trend(keyword, interval="day", **filters)
        except Exception:
            trend = []
        lines = []
        if trend:
            max_count = max(t["msg_count"] for t in trend)
            for t in trend[-30:]:
                bar = _bar_chart_text(t["msg_count"], max_count, 30)
                lines.append("{} {}: {}".format(bar, t["period"], t["msg_count"]))
        else:
            lines.append(f"(no results for '{keyword}')")
        self.query_one("#trend-results", Static).update("\n".join(lines))

    def on_data_table_row_selected(self, event):
        if event.data_table.id == "stats-players-table":
            row_key = event.row_key.value
            try:
                uin = int(row_key)
            except ValueError:
                return
            self.app.push_screen(PlayerProfileModal(uin))


def _bar_chart_text(value, max_value, width=20):
    if max_value <= 0:
        return ""
    filled = int((value / max_value) * width)
    return "\u2588" * filled + "\u2591" * (width - filled)


# ── Export Tab ─────────────────────────────────────────────────────────


class ExportTab(Static):
    """Export messages to CSV or JSON."""

    def __init__(self):
        self._export_format = "csv"
        super().__init__()

    def compose(self):
        yield Static("Export Chat Log", classes="stat-title")
        yield Static("", id="export-filter-summary")
        with Horizontal():
            yield Static("Format: ", id="export-format-label")
            yield Button("CSV", id="export-toggle", variant="primary")
        yield Input(placeholder="Output file path...", id="export-path")
        yield Button("Export", id="export-btn", variant="primary")
        yield Static("", id="export-status")

    def on_mount(self):
        self._update_filter_summary()

    def _update_filter_summary(self):
        filters = self.app.build_filter_kwargs()
        parts = [f"{k}={v}" for k, v in filters.items()]
        self.query_one("#export-filter-summary", Static).update(
            "Active filters: {}".format(", ".join(parts) if parts else "None")
        )

    def on_button_pressed(self, event):
        if event.button.id == "export-toggle":
            self._export_format = "json" if self._export_format == "csv" else "csv"
            event.button.label = self._export_format.upper()
        elif event.button.id == "export-btn":
            path_input = self.query_one("#export-path", Input)
            filepath = path_input.value.strip()
            if filepath:
                self._do_export(filepath)

    def on_input_submitted(self, event):
        if event.input.id == "export-path":
            filepath = event.value.strip()
            if filepath:
                self._do_export(filepath)

    def _do_export(self, filepath):
        filters = self.app.build_filter_kwargs()
        try:
            if self._export_format == "csv":
                count = self.app.db.export_csv(filepath, **filters)
            else:
                count = self.app.db.export_json(filepath, **filters)
            self.query_one("#export-status", Static).update(
                f"Exported {count} messages to {filepath}"
            )
            self.app.notify(f"Exported {count} messages", severity="information")
        except Exception as e:
            self.query_one("#export-status", Static).update(f"Export error: {e}")
            self.app.notify(f"Export failed: {e}", severity="error")

    def reload_data(self):
        self._update_filter_summary()


# ── Realtime Tab ───────────────────────────────────────────────────────


class RealtimeTab(Static):
    """Real-time message monitoring with auto-scroll."""

    def compose(self):
        yield Static("Real-time Monitor", classes="stat-title")
        yield Static("0 messages", id="rt-count")
        yield RichLog(id="rt-log", highlight=True, max_lines=1000)
        yield Button("Clear", id="rt-clear", variant="warning")

    def on_mount(self):
        self._since_ids = {}  # max message id seen: {"messages": N}
        self._polling = False
        self._total_count = 0

    def _get_max_ids(self):
        """Get the current max message id."""
        row = self.app.db.conn.execute(
            "SELECT COALESCE(MAX(id), 0) as max_id FROM messages"
        ).fetchone()
        return {"messages": row["max_id"] if row else 0}

    def on_unmount(self):
        self._polling = False

    def on_button_pressed(self, event):
        if event.button.id == "rt-clear":
            self.query_one("#rt-log", RichLog).clear()
            self._since_ids = self._get_max_ids()
            self._total_count = 0
            self.query_one("#rt-count", Static).update("0 messages")

    def reload_data(self):
        """Load recent messages and start polling when tab becomes active."""
        if not self._polling:
            self._load_recent_messages()
            self._start_poller()

    def _load_recent_messages(self):
        """Load the most recent messages - single query by id DESC."""
        try:
            rows = self.app.db.conn.execute(
                "SELECT id, timestamp, uin, playername, message, chat_type, direction "
                "FROM messages ORDER BY id DESC LIMIT 50"
            ).fetchall()

            if not rows:
                self._since_ids = {}
                self._total_count = 0
                return

            all_messages = [dict(r) for r in rows]
            all_messages.sort(key=lambda m: m.get("timestamp", ""), reverse=True)
            recent = all_messages[:50]
            recent.reverse()
            self._since_ids = {"messages": max(m["id"] for m in all_messages)}
            self._total_count = len(recent)
            self._add_messages(recent)
        except Exception as e:
            logger.error(f"Realtime load error: {e}")
            self._since_ids = {}

    def _start_poller(self):
        if self._polling:
            return
        self._polling = True
        self.run_worker(self._poll_loop, exclusive=True)

    async def _poll_loop(self):
        worker = get_current_worker()
        while not worker.is_cancelled:
            try:
                rows = self._fetch_new()
                if rows:
                    for r in rows:
                        rid = r.get("id", 0)
                        if rid > self._since_ids.get("messages", 0):
                            self._since_ids["messages"] = rid
                    self._total_count += len(rows)
                    self._add_messages(rows)
            except Exception as e:
                logger.error(f"Realtime poll error: {e}")
            for _ in range(10):
                if worker.is_cancelled:
                    return
                await asyncio.sleep(0.1)

    def _fetch_new(self):
        return list(self.app.db.stream_new(since_ids=self._since_ids))

    def _add_messages(self, rows):
        log = self.query_one("#rt-log", RichLog)
        for msg in rows:
            chat_type = msg.get("chat_type", 0)
            ts = fmt_time(msg.get("timestamp", ""))
            player = msg.get("playername", "?")
            if chat_type == 1 and msg.get("direction") == "outgoing":
                player = f"\u2192 {player}"
            text = msg.get("message", "")
            log.write(f"[{ts}] {player}: {text}")
        self.query_one("#rt-count", Static).update(f"{self._total_count} messages")


# ── Friends Tab ────────────────────────────────────────────────────────


class FriendsTab(Static):
    """Friends list with online status and friend events."""

    def compose(self):
        with VerticalScroll():
            yield Static("Online Friends", classes="stat-title")
            yield DataTable(cursor_type="row", id="friends-online-table")
            yield Static("", classes="stat-title spacer")
            yield Static("Offline Friends", classes="stat-title")
            yield DataTable(cursor_type="row", id="friends-offline-table")
            yield Static("", classes="stat-title spacer")
            yield Static("Friend Events", classes="stat-title")
            yield DataTable(cursor_type="row", id="friend-events-table")

    def on_mount(self):
        self.reload_data()

    def reload_data(self):
        try:
            online = self.app.db.get_friends(is_online=1)
            offline = self.app.db.get_friends(is_online=0)
            events = self.app.db.get_friend_events(limit=100)
        except Exception:
            online = []
            offline = []
            events = []

        online_tbl = self.query_one("#friends-online-table", DataTable)
        if not online_tbl.columns:
            online_tbl.add_columns("Player", "UIN", "Last Seen")
        online_tbl.clear()
        for f in online:
            last_seen = f.get("last_seen", "")
            if last_seen and len(last_seen) >= 19:
                last_seen = last_seen[:19]
            online_tbl.add_row(f["playername"], str(f["uin"]), last_seen, key=str(f["uin"]))

        offline_tbl = self.query_one("#friends-offline-table", DataTable)
        if not offline_tbl.columns:
            offline_tbl.add_columns("Player", "UIN", "Last Seen")
        offline_tbl.clear()
        for f in offline:
            last_seen = f.get("last_seen", "")
            if last_seen and len(last_seen) >= 19:
                last_seen = last_seen[:19]
            offline_tbl.add_row(f["playername"], str(f["uin"]), last_seen, key=str(f["uin"]))

        events_tbl = self.query_one("#friend-events-table", DataTable)
        if not events_tbl.columns:
            events_tbl.add_columns("Timestamp", "Player", "UIN", "Event")
        events_tbl.clear()
        for e in events[:100]:
            ts = e.get("timestamp", "")
            if ts and len(ts) >= 19:
                ts = ts[:19]
            events_tbl.add_row(
                ts, e.get("playername", ""), str(e.get("uin", "")), e.get("event_type", "")
            )

    def on_data_table_row_selected(self, event):
        tbl_id = event.data_table.id
        if tbl_id in ("friends-online-table", "friends-offline-table"):
            player = event.data_table.get_row(event.row_key)[0]
            self.app.filter_player = player
            self.app.filter_chat_type = 1
            with contextlib.suppress(Exception):
                self.app.query_one("TabbedContent").active = "history"
            self.app.notify(f"Showing messages from {player}")


# ── Events Tab ─────────────────────────────────────────────────────────


class EventsTab(Static):
    """Room events timeline."""

    def compose(self):
        with VerticalScroll():
            yield Static("Room Events", classes="stat-title")
            yield DataTable(cursor_type="row", id="events-table")

    def on_mount(self):
        table = self.query_one("#events-table", DataTable)
        table.add_columns("Timestamp", "Room", "Event", "Session ID")
        self.reload_data()

    def reload_data(self):
        try:
            events = self.app.db.get_events()
        except Exception:
            events = []
        table = self.query_one("#events-table", DataTable)
        table.clear()
        for e in events[:200]:
            ts = e.get("timestamp", "")
            if ts and len(ts) >= 19:
                ts = ts[:19]
            room_name = e.get("room_name", "") or "Room {}".format(e.get("room_id", 0))
            table.add_row(ts, room_name, e.get("event_type", ""), str(e.get("session_id", 0)))


# ── Session Browser Tab ────────────────────────────────────────────────


class SessionBrowserTab(Static):
    """Session browser with stats."""

    def compose(self):
        yield DataTable(cursor_type="row", id="sessions-table")

    def on_mount(self):
        table = self.query_one("#sessions-table", DataTable)
        table.add_columns(
            "ID", "Type", "Room/Team", "Start", "End", "Status", "Messages", "Players"
        )
        self.reload_data()

    def reload_data(self):
        try:
            sessions = self.app.db.get_sessions_with_stats()
        except Exception:
            sessions = []
        table = self.query_one("#sessions-table", DataTable)
        table.clear()
        for s in sessions[:200]:
            sid = s["id"]
            stype = s.get("session_type", "room")
            if stype == "team":
                room_col = "Team #{}".format(s.get("team_id", 0))
            else:
                room_col = "Room {} ({})".format(s.get("room_id", 0), s.get("room_name", "") or "?")
            start = s.get("start_time", "")
            if start and len(start) >= 19:
                start = start[:19]
            end = s.get("end_time", "") or "active"
            if end != "active" and len(end) >= 19:
                end = end[:19]
            msg_count = s.get("msg_count", 0)
            players = s.get("unique_players", 0)
            table.add_row(
                str(sid),
                stype,
                room_col,
                start,
                end,
                s.get("status", "?"),
                str(msg_count),
                str(players),
                key=str(sid),
            )

    def on_data_table_row_selected(self, event):
        if event.data_table.id != "sessions-table":
            return
        row_key = event.row_key.value
        try:
            sid = int(row_key)
        except ValueError:
            return
        try:
            sessions = self.app.db.get_sessions_with_stats()
        except Exception:
            return
        for s in sessions:
            if s["id"] == sid:
                self.app.push_screen(SessionMessagesScreen(sid, s.get("session_type", "room")))
                return


# ── Bookmarks Tab ──────────────────────────────────────────────────────


class BookmarksTab(Static):
    """Bookmarked messages."""

    def compose(self):
        yield Static("", id="bookmarks-count")
        yield DataTable(cursor_type="row", id="bookmarks-table")

    def on_mount(self):
        table = self.query_one("#bookmarks-table", DataTable)
        table.add_columns("Timestamp", "Player", "Message")
        self.reload_data()

    def reload_data(self):
        try:
            bookmarks = self.app.db.get_bookmarks(limit=200)
        except Exception:
            bookmarks = []
        self.query_one("#bookmarks-count", Static).update(f"{len(bookmarks)} bookmarks")
        table = self.query_one("#bookmarks-table", DataTable)
        table.clear()
        for b in bookmarks:
            ts = fmt_datetime(b.get("timestamp", "")) or "??:??:??"
            player = b.get("playername", "?")
            msg = b.get("message", "")
            if len(msg) > 80:
                msg = msg[:77] + "..."
            table.add_row(ts, player, msg, key="{}-{}".format(b["message_type"], b["message_id"]))

    def on_data_table_row_selected(self, event):
        if event.data_table.id != "bookmarks-table":
            return
        row_key = event.row_key.value
        parts = row_key.split("-", 1)
        if len(parts) != 2:
            return
        msg_type, msg_id = parts[0], parts[1]
        with contextlib.suppress(Exception):
            self.app.notify(f"Bookmark: {msg_type} #{msg_id}")


# ── Detail Modal ───────────────────────────────────────────────────────


class DetailModal(ModalScreen):
    """Modal showing full details of a single message with context."""

    BINDINGS: ClassVar = [("escape", "dismiss", "Back")]

    def __init__(self, msg):
        self._msg = msg
        super().__init__()

    def compose(self):
        with Vertical(id="detail-container"):
            yield Static("Message Detail", id="detail-title")
            yield Static("", id="detail-context")
            yield Static("", id="detail-separator")
            fields = [
                ("ID", str(self._msg.get("id", ""))),
                ("Timestamp", self._msg.get("timestamp", "")),
                ("Player", self._msg.get("playername", "")),
                ("UIN", str(self._msg.get("uin", ""))),
                ("Message", self._msg.get("message", "")),
                ("Chat Type", str(self._msg.get("chat_type", ""))),
                ("Chat Channel", str(self._msg.get("chat_channel", ""))),
                ("Msg Type", str(self._msg.get("msgtype", ""))),
                ("Room ID", str(self._msg.get("room_id", ""))),
                ("Room Name", self._msg.get("room_name", "") or ""),
                ("Host UIN", str(self._msg.get("host_uin", ""))),
                ("Session ID", str(self._msg.get("session_id", ""))),
                ("Session Type", self._msg.get("session_type", "") or ""),
                ("Direction", self._msg.get("direction", "")),
                ("Dest UIN", str(self._msg.get("des_uin", ""))),
            ]
            for label, value in fields:
                with Horizontal():
                    yield Static(label + ": ", classes="detail-label")
                    yield Static(value, classes="detail-value")
            yield Static("", id="detail-separator2")
            yield Button("Close", id="detail-close", variant="primary")

    def on_mount(self):
        msg_id = self._msg.get("id", 0)
        msg_type = self._msg.get("message_type", "")
        if msg_id and msg_type:
            try:
                ctx = self.app.db.get_context_messages(msg_id, msg_type, before=5, after=5)
                self._render_context(ctx)
            except Exception:
                pass

    def _render_context(self, ctx):
        lines = []
        for m in ctx.get("before", []):
            ts = fmt_time(m.get("timestamp", ""))
            player = m.get("playername", "?")
            text = m.get("message", "")
            if len(text) > 60:
                text = text[:57] + "..."
            lines.append(f"  {ts} {player}: {text}")
        target = ctx.get("target")
        if target:
            ts = fmt_time(target.get("timestamp", ""))
            player = target.get("playername", "?")
            text = target.get("message", "")
            if len(text) > 60:
                text = text[:57] + "..."
            lines.append(f"\u2192 {ts} {player}: {text} \u2190")
        for m in ctx.get("after", []):
            ts = fmt_time(m.get("timestamp", ""))
            player = m.get("playername", "?")
            text = m.get("message", "")
            if len(text) > 60:
                text = text[:57] + "..."
            lines.append(f"  {ts} {player}: {text}")
        self.query_one("#detail-context", Static).update(
            "\n".join(lines) if lines else "(no context)"
        )

    def on_button_pressed(self, event):
        if event.button.id == "detail-close":
            self.dismiss()

    def key_escape(self):
        self.dismiss()


# ── Player Profile Modal ───────────────────────────────────────────────


class PlayerProfileModal(ModalScreen):
    """Modal showing detailed player statistics."""

    BINDINGS: ClassVar = [("escape", "dismiss", "Back")]

    def __init__(self, uin):
        self._uin = uin
        super().__init__()

    def compose(self):
        with VerticalScroll(id="profile-container"):
            yield Static("Player Profile", id="profile-title")
            yield Static("", id="profile-summary")
            yield Static("", classes="stat-title spacer")
            yield Static("Active Hours", classes="stat-title")
            yield Static("", id="profile-hours")
            yield Static("", classes="stat-title spacer")
            yield Static("Rooms Visited", classes="stat-title")
            yield Static("", id="profile-rooms")
            yield Static("", classes="stat-title spacer")
            yield Static("Recent Messages", classes="stat-title")
            yield Static("", id="profile-recent")
            yield Button("Close", id="profile-close", variant="primary")

    def on_mount(self):
        try:
            detail = self.app.db.get_player_detail(self._uin)
        except Exception:
            detail = {
                "total_messages": 0,
                "per_type": {},
                "active_hours": {},
                "rooms": [],
                "recent_messages": [],
            }

        summary = "Player UIN: {}\nTotal messages: {}".format(self._uin, detail["total_messages"])
        per_type = detail.get("per_type", {})
        if per_type:
            summary += "\n\nBy type:"
            for k, v in sorted(per_type.items()):
                summary += f"\n  {k}: {v}"
        self.query_one("#profile-summary", Static).update(summary)

        hours = detail.get("active_hours", {})
        hour_lines = []
        if hours:
            max_count = max(hours.values())
            for h in range(24):
                if h in hours:
                    bar = _bar_chart_text(hours[h], max_count, 20)
                    hour_lines.append(f"{bar} {h:02d}:00 - {hours[h]}")
            hour_lines.append("\n(only hours with activity shown)")
        else:
            hour_lines.append("(no hourly data)")
        self.query_one("#profile-hours", Static).update("\n".join(hour_lines))

        rooms = detail.get("rooms", [])
        room_lines = []
        for r in rooms:
            name = r.get("room_name", "") or "Room {}".format(r.get("room_id", 0))
            room_lines.append("{}: {} messages".format(name, r["msg_count"]))
        self.query_one("#profile-rooms", Static).update(
            "\n".join(room_lines) if room_lines else "(no rooms)"
        )

        recent = detail.get("recent_messages", [])
        recent_lines = []
        for m in recent[:15]:
            ts = m.get("timestamp", "")
            if ts and len(ts) >= 19:
                ts = ts[:19]
            text = m.get("message", "")
            if len(text) > 60:
                text = text[:57] + "..."
            recent_lines.append("[{}] {}: {}".format(ts, m.get("message_type", "?"), text))
        self.query_one("#profile-recent", Static).update(
            "\n".join(recent_lines) if recent_lines else "(no recent messages)"
        )

    def on_button_pressed(self, event):
        if event.button.id == "profile-close":
            self.dismiss()

    def key_escape(self):
        self.dismiss()


# ── Help Screen ────────────────────────────────────────────────────────


class HelpScreen(Screen):
    """Key bindings reference screen."""

    BINDINGS: ClassVar = [("escape", "dismiss", "Back")]

    def compose(self):
        from .tui_textual import HELP_TEXT

        with Vertical(id="help-container"):
            yield Static("Help", classes="stat-title")
            yield Static(HELP_TEXT, id="help-text")
            yield Button("Close", id="help-close", variant="primary")

    def on_button_pressed(self, event):
        if event.button.id == "help-close":
            self.dismiss()

    def action_close(self):
        self.dismiss()


class DateJumpScreen(ModalScreen):
    BINDINGS: ClassVar = [("escape", "dismiss", "Back")]

    def compose(self):
        with Vertical(id="date-jump-container"):
            yield Static("Jump to Date", id="date-jump-title")
            yield Static("Enter date (YYYY-MM-DD):", id="date-jump-label")
            yield Input(placeholder="e.g. 2026-07-26", id="date-jump-input")
            with Horizontal():
                yield Button("Jump", id="date-jump-btn", variant="primary")
                yield Button("Cancel", id="date-jump-cancel")

    def on_button_pressed(self, event):
        if event.button.id in ("date-jump-btn", "date-jump-cancel"):
            self._do_jump()

    def on_input_submitted(self, event):
        if event.input.id == "date-jump-input":
            self._do_jump()

    def _do_jump(self):
        inp = self.query_one("#date-jump-input", Input)
        date_str = inp.value.strip()
        if date_str:
            self.app.filter_since = date_str
            self.app.filter_until = date_str
            with contextlib.suppress(Exception):
                self.app.query_one("TabbedContent").active = "history"
            self.app.notify(f"Jumped to date: {date_str}")
        self.dismiss()


class PresetSaveScreen(ModalScreen):
    BINDINGS: ClassVar = [("escape", "dismiss", "Back")]

    def compose(self):
        with Vertical(id="preset-container"):
            yield Static("Save Filter Preset", id="preset-title")
            yield Input(placeholder="Preset name...", id="preset-name-input")
            with Horizontal():
                yield Button("Save", id="preset-save-btn", variant="primary")
                yield Button("Cancel", id="preset-cancel-btn")

    def on_button_pressed(self, event):
        if event.button.id == "preset-save-btn":
            self._do_save()
        elif event.button.id == "preset-cancel-btn":
            self.dismiss()

    def on_input_submitted(self, event):
        if event.input.id == "preset-name-input":
            self._do_save()

    def _do_save(self):
        name = self.query_one("#preset-name-input", Input).value.strip()
        if name:
            self.app._save_preset_to_file(name)
            self.app.notify(f"Preset '{name}' saved")
        self.dismiss()


class PresetLoadScreen(ModalScreen):
    BINDINGS: ClassVar = [("escape", "dismiss", "Back")]

    def compose(self):
        with Vertical(id="preset-container"):
            yield Static("Load Filter Preset", id="preset-title")
            yield Static("", id="preset-list")
            with Horizontal():
                yield Button("Close", id="preset-close-btn", variant="primary")

    def on_mount(self):
        names = self.app._get_preset_names()
        if names:
            list_text = "\n".join(f"  {i + 1} - {n}" for i, n in enumerate(names))
            self.query_one("#preset-list", Static).update(list_text)
        else:
            self.query_one("#preset-list", Static).update("  (no presets saved)")

    def on_button_pressed(self, event):
        if event.button.id == "preset-close-btn":
            self.dismiss()


# ── Session Messages Screen ──────────────────────────────────────────────


class SessionMessagesScreen(ModalScreen):
    """Dedicated screen showing all messages from a session."""

    BINDINGS: ClassVar = [("escape", "dismiss", "Back")]

    def __init__(self, session_id, session_type):
        self._session_id = session_id
        self._session_type = session_type
        super().__init__()

    def compose(self):
        with Vertical(id="session-messages-container"):
            yield Static("", id="session-messages-title")
            yield DataTable(cursor_type="row", id="session-messages-table")
            yield Button("Close", id="session-msg-close", variant="primary")

    def on_mount(self):
        info = self.app.db.get_session_detail(self._session_id, self._session_type)
        title = f"Session #{self._session_id} ({self._session_type})"
        if info:
            room_name = info.get("room_name") or info.get("team_id", "")
            start = info.get("start_time", "")
            if start and len(start) >= 19:
                start = start[:19]
            end = info.get("end_time", "") or "active"
            if end != "active" and len(end) >= 19:
                end = end[:19]
            title = "Session #{} ({}) - Room: {} | {} \u2192 {} | {} msgs, {} players".format(
                self._session_id,
                self._session_type,
                room_name,
                start,
                end,
                info.get("msg_count", 0),
                info.get("unique_players", 0),
            )
        self.query_one("#session-messages-title", Static).update(title)

        table = self.query_one("#session-messages-table", DataTable)
        table.add_columns("Timestamp", "Player", "UIN", "Message")

        rows = self.app.db.conn.execute(
            "SELECT id, timestamp, uin, playername, message "
            "FROM messages WHERE session_id = ? AND message_type = ? "
            "ORDER BY timestamp ASC",
            (self._session_id, self._session_type),
        ).fetchall()

        for r in rows:
            ts = r["timestamp"]
            if ts and len(ts) >= 19:
                ts = ts[:19]
            table.add_row(ts, r["playername"], str(r["uin"]), r["message"], key=str(r["id"]))

    def on_button_pressed(self, event):
        if event.button.id == "session-msg-close":
            self.dismiss()

    def key_escape(self):
        self.dismiss()
