"""MWRC Chat Log TUI — htop-style terminal viewer for chat history.

DEPRECATED: This prompt_toolkit-based TUI is deprecated.
Use 'chatlog.py textual' (tui_textual.py) instead, which uses the Textual framework.
"""

import threading
import time

from loguru import logger
from prompt_toolkit import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.formatted_text import (
    to_formatted_text,
)
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import (
    HSplit,
    Layout,
    Window,
)
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.styles import Style

from .db import ChatDB
from .tui_textual_screens import fmt_datetime, fmt_time

# ── Constants ──────────────────────────────────────────────────────────

CHAT_TYPE_NAMES = {0: "room", 1: "friend", 2: "group", 3: "team", 4: "family", 5: "system"}
CHAT_TYPE_ICONS = {
    0: "[Room:{room_id}]",
    1: "[Friend{arrow}]",
    2: "[Group]",
    3: "[Team:{room_id}]",
    4: "[Family]",
    5: "[Sys]",
}
CHAT_TYPE_COLORS = {
    0: "white",
    1: "green",
    2: "blue",
    3: "yellow",
    4: "magenta",
    5: "red",
}
CHAT_TYPE_CYCLE = ["all", "room", "friend", "group", "team", "family", "system"]
SESSION_TYPE_CYCLE = ["all", "room", "team"]
DIRECTION_CYCLE = ["all", "incoming", "outgoing"]
TIME_FILTERS = ["all", "today", "yesterday", "1d", "3d", "7d", "30d"]

VIEW_HISTORY = "history"
VIEW_SEARCH = "search"
VIEW_STATS = "stats"
VIEW_ROOMS = "rooms"
VIEW_SESSIONS = "sessions"
VIEW_EVENTS = "events"
VIEW_REALTIME = "realtime"
VIEW_EXPORT = "export"
VIEW_HELP = "help"
VIEW_DETAIL = "detail"

HELP_TEXT = """\
MWRC Chat Log Viewer — Key Bindings
────────────────────────────────────
  q / Ctrl+C    Quit
  / or F2       Search
  F1            This help
  F3            Filter dialog
  F4            Statistics view
  F5            Export dialog
  F6            Real-time monitoring

Navigation:
  j / ↓         Scroll down
  k / ↑         Scroll up
  g             Go to top
  G             Go to bottom
  Enter         View message details

Quick Filters:
  p             Cycle player filter
  t             Cycle time filter
  c             Cycle chat type filter
  r             Select room filter
  s             Select session filter
  S             Cycle session type filter
  d             Cycle direction filter

  Esc           Back / Cancel
"""


# ── Style ──────────────────────────────────────────────────────────────

STYLE = Style.from_dict(
    {
        "header": "reverse",
        "status": "reverse",
        "footer": "bold",
        "message": "",
        "help": "",
        "search-highlight": "reverse",
        "stat-header": "bold",
        "stat-bar": "blue",
        "room": "white",
        "friend": "green",
        "group": "blue",
        "team": "yellow",
        "family": "magenta",
        "system": "red",
        "dim": "ansidarkgray",
    }
)


# ── Helpers ────────────────────────────────────────────────────────────


def _fmt_ts(ts_str):
    return fmt_time(ts_str)


def _fmt_ts_full(ts_str):
    return fmt_datetime(ts_str) or str(ts_str)


def _format_message_line(msg):
    chat_type = msg.get("chat_type", 0)
    room_id = msg.get("room_id", 0)
    player = msg.get("playername", "?")
    uin = msg.get("uin", 0)
    text = msg.get("message", "")
    direction = msg.get("direction", "incoming")
    ts = _fmt_ts(msg.get("timestamp", ""))

    color = CHAT_TYPE_COLORS.get(chat_type, "white")

    # Build icon
    if chat_type == 0:
        icon = f"[Room:{room_id}]"
    elif chat_type == 1:
        arrow = "→" if direction == "outgoing" else "←"
        icon = f"[Friend{arrow}]"
    elif chat_type == 2:
        icon = "[Group]"
    elif chat_type == 3:
        icon = f"[Team:{room_id}]"
    elif chat_type == 4:
        icon = "[Family]"
    elif chat_type == 5:
        icon = "[Sys]"
    else:
        icon = f"[Type{chat_type}]"

    fragments = [
        (f"class:{color}", f"[{ts}] "),
        (f"class:{color}", f"{icon} "),
        ("", f"{player} ({uin}): "),
        ("", text),
    ]
    return fragments


def _format_session_marker(session):
    stype = session.get("session_type", "room")
    sid = session.get("id", 0)
    start = _fmt_ts_full(session.get("start_time", ""))
    name = session.get("room_name", "")
    label = stype.capitalize()
    if name:
        label += f" ({name})"
    return [("class:dim", f"─── {label} Session #{sid} started at {start} ───")]


def _bar_chart(value, max_value, width=20):
    if max_value <= 0:
        return ""
    filled = int((value / max_value) * width)
    return "█" * filled + "░" * (width - filled)


# ── Main TUI Class ─────────────────────────────────────────────────────


class ChatLogTUI:
    def __init__(self, db_path):
        self.db = ChatDB(db_path)
        self.current_view = VIEW_HISTORY
        self.scroll_offset = 0
        self.page_size = 50
        self.messages = []
        self.total_messages = 0
        self._rt_since_ids = {}

        # Filters
        self.filter_player = None
        self.filter_since = None
        self.filter_chat_type = None
        self.filter_room_id = None
        self.filter_session_id = None
        self.filter_session_type = None
        self.filter_direction = None

        # Filter index cursors
        self.chat_type_idx = 0
        self.session_type_idx = 0
        self.direction_idx = 0
        self.time_filter_idx = 0

        # Search state
        self.search_keyword = ""
        self.search_results = []
        self.search_offset = 0

        # Real-time state
        self.rt_running = False
        self.rt_thread = None
        self.rt_new_messages = []
        self.rt_lock = threading.Lock()

        # Export state
        self.export_format = "csv"
        self.export_path = ""

        # Detail view
        self.detail_msg = None

        # Stats data
        self.stats_player = []
        self.stats_time = []

        # Rooms / Sessions / Events
        self.rooms_list = []
        self.sessions_list = []
        self.events_list = []

        # Build prompt_toolkit components
        self.kb = KeyBindings()
        self._build_key_bindings()
        self.buffer = Buffer(name="search_buffer")
        self.export_buffer = Buffer(name="export_buffer")
        self.ui_buffer = Buffer(name="ui_buffer", read_only=True)

        self.header_window = Window(
            content=FormattedTextControl(self._get_header),
            height=1,
            style="class:header",
        )
        self.status_window = Window(
            content=FormattedTextControl(self._get_status),
            height=2,
            style="class:status",
        )
        self.message_window = Window(
            content=FormattedTextControl(self._get_messages),
            height=Dimension(weight=1),
            wrap_lines=True,
        )
        self.footer_window = Window(
            content=FormattedTextControl(self._get_footer),
            height=1,
            style="class:footer",
        )

        root = HSplit(
            [
                self.header_window,
                self.status_window,
                self.message_window,
                self.footer_window,
            ]
        )

        self.app = Application(
            layout=Layout(root),
            key_bindings=self.kb,
            style=STYLE,
            full_screen=True,
            mouse_support=True,
        )

        # Load initial data
        self._load_messages()

    # ── Key Bindings ───────────────────────────────────────────────

    def _build_key_bindings(self):
        kb = self.kb

        @kb.add("q")
        @kb.add("c-c")
        def quit_handler(event):
            self._stop_realtime()
            event.app.exit()

        @kb.add("/")
        @kb.add("f2")
        def search_handler(event):
            self.current_view = VIEW_SEARCH
            self.search_keyword = ""
            self.buffer.text = ""
            self._focus_buffer(event)

        @kb.add("f1")
        def help_handler(event):
            self.current_view = VIEW_HELP

        @kb.add("f3")
        def filter_handler(event):
            self._cycle_chat_type()

        @kb.add("f4")
        def stats_handler(event):
            self.current_view = VIEW_STATS
            self._load_stats()

        @kb.add("f5")
        def export_handler(event):
            self.current_view = VIEW_EXPORT
            self.export_buffer.text = ""
            self._focus_export_buffer(event)

        @kb.add("f6")
        def realtime_handler(event):
            if self.current_view == VIEW_REALTIME:
                self._stop_realtime()
                self.current_view = VIEW_HISTORY
                self._load_messages()
            else:
                self.current_view = VIEW_REALTIME
                self.rt_new_messages = []
                self.scroll_offset = 0
                self._start_realtime()

        @kb.add("j")
        @kb.add("down")
        def scroll_down(event):
            if self.current_view == VIEW_HISTORY:
                max_off = max(0, self.total_messages - self.page_size)
                self.scroll_offset = min(self.scroll_offset + 1, max_off)
            elif self.current_view == VIEW_REALTIME:
                pass  # auto-scroll in realtime
            elif self.current_view == VIEW_STATS:
                self.scroll_offset = min(
                    self.scroll_offset + 1,
                    max(0, len(self.stats_player) + len(self.stats_time) - self.page_size),
                )

        @kb.add("k")
        @kb.add("up")
        def scroll_up(event):
            self.scroll_offset = max(0, self.scroll_offset - 1)

        @kb.add("g")
        def go_top(event):
            self.scroll_offset = 0

        @kb.add("G")
        def go_bottom(event):
            if self.current_view == VIEW_HISTORY:
                self.scroll_offset = max(0, self.total_messages - self.page_size)
            elif self.current_view == VIEW_REALTIME:
                self.scroll_offset = max(0, len(self.rt_new_messages) - self.page_size)

        @kb.add("enter")
        def enter_handler(event):
            self._show_detail()

        @kb.add("p")
        def player_filter(event):
            self._cycle_player_filter()

        @kb.add("t")
        def time_filter(event):
            self._cycle_time_filter()

        @kb.add("c")
        def chat_type_filter(event):
            self._cycle_chat_type()

        @kb.add("r")
        def room_filter(event):
            self._select_room_filter()

        @kb.add("s")
        def session_filter(event):
            self._select_session_filter()

        @kb.add("S")
        def session_type_filter(event):
            self._cycle_session_type()

        @kb.add("d")
        def direction_filter(event):
            self._cycle_direction()

        @kb.add("escape")
        def escape_handler(event):
            if self.current_view in (VIEW_HELP, VIEW_DETAIL):
                self.current_view = VIEW_HISTORY
            elif self.current_view == VIEW_REALTIME:
                self._stop_realtime()
                self.current_view = VIEW_HISTORY
                self._load_messages()
            elif self.current_view == VIEW_EXPORT or self.current_view == VIEW_SEARCH:
                self.current_view = VIEW_HISTORY
                self._load_messages()
            else:
                self.current_view = VIEW_HISTORY
                self.scroll_offset = 0
                self._load_messages()

    def _focus_buffer(self, event):
        """Switch input focus to the search buffer."""
        event.app.layout.focus(self.buffer)

    def _focus_export_buffer(self, event):
        event.app.layout.focus(self.export_buffer)

    # ── Filter Cycling ─────────────────────────────────────────────

    def _cycle_chat_type(self):
        self.chat_type_idx = (self.chat_type_idx + 1) % len(CHAT_TYPE_CYCLE)
        val = CHAT_TYPE_CYCLE[self.chat_type_idx]
        if val == "all":
            self.filter_chat_type = None
        else:
            for k, v in CHAT_TYPE_NAMES.items():
                if v == val:
                    self.filter_chat_type = k
                    break
            else:
                self.filter_chat_type = None
        self.scroll_offset = 0
        self._load_messages()

    def _cycle_session_type(self):
        self.session_type_idx = (self.session_type_idx + 1) % len(SESSION_TYPE_CYCLE)
        val = SESSION_TYPE_CYCLE[self.session_type_idx]
        self.filter_session_type = None if val == "all" else val
        self.scroll_offset = 0
        self._load_messages()

    def _cycle_direction(self):
        self.direction_idx = (self.direction_idx + 1) % len(DIRECTION_CYCLE)
        val = DIRECTION_CYCLE[self.direction_idx]
        self.filter_direction = None if val == "all" else val
        self.scroll_offset = 0
        self._load_messages()

    def _cycle_time_filter(self):
        self.time_filter_idx = (self.time_filter_idx + 1) % len(TIME_FILTERS)
        val = TIME_FILTERS[self.time_filter_idx]
        self.filter_since = None if val == "all" else val
        self.scroll_offset = 0
        self._load_messages()

    def _cycle_player_filter(self):
        players = self.db.get_top_players(limit=100)
        if not players:
            return
        names = [p["playername"] for p in players]
        if self.filter_player is None:
            self.filter_player = names[0]
        else:
            try:
                idx = names.index(self.filter_player)
                next_idx = (idx + 1) % len(names)
                self.filter_player = names[next_idx]
            except ValueError:
                self.filter_player = names[0]
        self.scroll_offset = 0
        self._load_messages()

    def _select_room_filter(self):
        rooms = self.db.get_rooms()
        if not rooms:
            return
        room_ids = [r["room_id"] for r in rooms]
        if self.filter_room_id is None:
            self.filter_room_id = room_ids[0]
        else:
            try:
                idx = room_ids.index(self.filter_room_id)
                next_idx = (idx + 1) % len(room_ids)
                self.filter_room_id = room_ids[next_idx]
            except ValueError:
                self.filter_room_id = room_ids[0]
        self.scroll_offset = 0
        self._load_messages()

    def _select_session_filter(self):
        sessions = self.db.get_sessions()
        if not sessions:
            return
        sids = [s["id"] for s in sessions]
        if self.filter_session_id is None:
            self.filter_session_id = sids[0]
        else:
            try:
                idx = sids.index(self.filter_session_id)
                next_idx = (idx + 1) % len(sids)
                self.filter_session_id = sids[next_idx]
            except ValueError:
                self.filter_session_id = sids[0]
        self.scroll_offset = 0
        self._load_messages()

    # ── Data Loading ───────────────────────────────────────────────

    def _load_messages(self):
        kwargs = {}
        if self.filter_player:
            kwargs["player"] = self.filter_player
        if self.filter_since:
            kwargs["since"] = self.filter_since
        if self.filter_chat_type is not None:
            kwargs["chat_type"] = self.filter_chat_type
        if self.filter_room_id is not None:
            kwargs["room_id"] = self.filter_room_id
        if self.filter_session_id is not None:
            kwargs["session_id"] = self.filter_session_id
        if self.filter_session_type is not None:
            kwargs["session_type"] = self.filter_session_type
        if self.filter_direction is not None:
            kwargs["direction"] = self.filter_direction

        result = self.db.get_history(
            limit=500,
            offset=0,
            **kwargs,
        )
        self.messages = result.get("messages", [])
        self.total_messages = result.get("total", 0)
        if self.messages:
            for m in self.messages:
                table = {
                    "room": "room_messages",
                    "friend": "friend_messages",
                    "team": "team_messages",
                }.get(m.get("message_type", ""), "")
                rid = m.get("id", 0)
                if table and rid > self._rt_since_ids.get(table, 0):
                    self._rt_since_ids[table] = rid

    def _load_stats(self):
        kwargs = {}
        if self.filter_since:
            kwargs["since"] = self.filter_since
        if self.filter_chat_type is not None:
            kwargs["chat_type"] = self.filter_chat_type
        if self.filter_room_id is not None:
            kwargs["room_id"] = self.filter_room_id
        if self.filter_session_id is not None:
            kwargs["session_id"] = self.filter_session_id
        if self.filter_session_type is not None:
            kwargs["session_type"] = self.filter_session_type

        self.stats_player = self.db.get_top_players(limit=20, **kwargs)
        self.stats_time = self.db.get_time_stats(interval="hour", **kwargs)
        self.rooms_list = self.db.get_rooms()
        self.sessions_list = self.db.get_sessions()
        self.events_list = self.db.get_events()
        self.scroll_offset = 0

    def _run_search(self, keyword):
        if not keyword.strip():
            return
        self.search_keyword = keyword
        kwargs = {}
        if self.filter_player:
            kwargs["player"] = self.filter_player
        if self.filter_since:
            kwargs["since"] = self.filter_since
        if self.filter_chat_type is not None:
            kwargs["chat_type"] = self.filter_chat_type
        if self.filter_room_id is not None:
            kwargs["room_id"] = self.filter_room_id
        if self.filter_session_id is not None:
            kwargs["session_id"] = self.filter_session_id
        if self.filter_session_type is not None:
            kwargs["session_type"] = self.filter_session_type
        if self.filter_direction is not None:
            kwargs["direction"] = self.filter_direction

        self.search_results = self.db.search(keyword, limit=200, **kwargs)
        self.search_offset = 0
        self.scroll_offset = 0

    def _show_detail(self):
        items = self._get_visible_items()
        if not items:
            return
        idx = min(self.scroll_offset, len(items) - 1)
        if idx < len(items):
            self.detail_msg = items[idx]
            self.current_view = VIEW_DETAIL

    def _get_visible_items(self):
        if self.current_view == VIEW_REALTIME:
            return list(self.rt_new_messages)
        return list(self.messages)

    # ── Layout Content Builders ────────────────────────────────────

    def _get_header(self):
        title = "MWRC Chat Log Viewer"
        q_hint = "[q] Quit"
        # Pad to fill the line (approx 80 cols)
        pad = " " * max(1, 50 - len(title) - len(q_hint))
        return [("class:header", f" {title}{pad}{q_hint} ")]

    def _get_status(self):
        lines = []
        mode = self.current_view.upper()
        lines.append(f"Mode: {mode}")

        # Filters
        player = self.filter_player or "All"
        chat_type = "all"
        if self.filter_chat_type is not None:
            chat_type = CHAT_TYPE_NAMES.get(self.filter_chat_type, str(self.filter_chat_type))
        time_f = TIME_FILTERS[self.time_filter_idx]
        room = str(self.filter_room_id) if self.filter_room_id is not None else "All"
        sess_type = SESSION_TYPE_CYCLE[self.session_type_idx]
        direction = DIRECTION_CYCLE[self.direction_idx]
        count = self.total_messages

        line1 = f"  Player: {player}  |  Type: {chat_type}  |  Time: {time_f}"
        line2 = (
            f"  Room: {room}  |  SessionType: {sess_type}  |  "
            f"Dir: {direction}  |  Messages: {count}"
        )

        return [("class:stat-header", f" {line1}\n {line2}")]

    def _get_messages(self):
        if self.current_view == VIEW_HELP:
            return to_formatted_text(HELP_TEXT, style="class:help")

        if self.current_view == VIEW_DETAIL:
            return self._render_detail()

        if self.current_view == VIEW_STATS:
            return self._render_stats()

        if self.current_view == VIEW_SEARCH:
            return self._render_search()

        if self.current_view == VIEW_EXPORT:
            return self._render_export()

        if self.current_view == VIEW_REALTIME:
            return self._render_realtime()

        # Default: history view
        return self._render_history()

    def _render_history(self):
        if not self.messages:
            return to_formatted_text("  (no messages)", style="class:dim")

        # Build list with session markers interleaved
        items = self._interleave_session_markers(self.messages)

        # Slice for viewport
        start = max(0, self.scroll_offset)
        end = min(start + self.page_size, len(items))
        visible = items[start:end]

        fragments = []
        for _i, item in enumerate(visible):
            if isinstance(item, dict) and "session_type" in item and "start_time" in item:
                # Session marker
                fragments.extend(_format_session_marker(item))
            else:
                # Message
                fragments.extend(_format_message_line(item))
            fragments.append(("", "\n"))

        if not fragments:
            return to_formatted_text("  (no messages)", style="class:dim")

        return fragments

    def _interleave_session_markers(self, messages):
        if not messages:
            return []
        items = []
        seen_sessions = set()
        # Messages are oldest-first (ASC order)
        for msg in messages:
            sid = msg.get("session_id", 0)
            if sid and sid not in seen_sessions:
                sess_info = self.db.get_session_info(sid)
                if sess_info:
                    items.append(sess_info)
                seen_sessions.add(sid)
            items.append(msg)
        return items

    def _render_search(self):
        fragments = []
        if self.search_keyword:
            fragments.append(("class:stat-header", f'  Search: "{self.search_keyword}"\n'))
            if not self.search_results:
                fragments.append(("class:dim", "  (no results)\n"))
            else:
                fragments.append(("class:dim", f"  {len(self.search_results)} results\n\n"))
                start = self.scroll_offset
                end = min(start + self.page_size, len(self.search_results))
                for msg in self.search_results[start:end]:
                    line_frags = _format_message_line(msg)
                    # Highlight search keyword in message text
                    text = msg.get("message", "")
                    if self.search_keyword.lower() in text.lower():
                        # Rebuild with highlight
                        highlighted = []
                        kw_lower = self.search_keyword.lower()
                        text_lower = text.lower()
                        pos = 0
                        while True:
                            idx = text_lower.find(kw_lower, pos)
                            if idx == -1:
                                if pos < len(text):
                                    highlighted.append(("", text[pos:]))
                                break
                            if idx > pos:
                                highlighted.append(("", text[pos:idx]))
                            highlighted.append(
                                (
                                    "class:search-highlight",
                                    text[idx : idx + len(self.search_keyword)],
                                )
                            )
                            pos = idx + len(self.search_keyword)
                        # Replace last fragment (the message text) with highlighted version
                        line_frags = line_frags[:-1] + highlighted
                    fragments.extend(line_frags)
                    fragments.append(("", "\n"))
        else:
            fragments.append(("class:stat-header", "  Press / or type to search\n"))
            fragments.append(("class:dim", "  Search box below — type query and press Enter\n"))
            fragments.append(("", "\n"))
            # Show search input buffer
            buf_text = self.buffer.text
            fragments.append(("class:stat-header", f"  > {buf_text}_\n"))

        return fragments

    def _render_stats(self):
        fragments = []
        fragments.append(("class:stat-header", "  ═══ Statistics ═══\n\n"))

        # Player rankings
        fragments.append(("class:stat-header", "  Top Players:\n"))
        if self.stats_player:
            max_count = self.stats_player[0]["msg_count"] if self.stats_player else 1
            for p in self.stats_player[:15]:
                name = p["playername"]
                count = p["msg_count"]
                bar = _bar_chart(count, max_count, 20)
                fragments.append(("class:stat-bar", f"    {bar} "))
                fragments.append(("", f"{name}: {count}\n"))
        else:
            fragments.append(("class:dim", "    (no data)\n"))

        fragments.append(("", "\n"))

        # Time distribution
        fragments.append(("class:stat-header", "  Messages per Hour:\n"))
        if self.stats_time:
            max_count = max(t["msg_count"] for t in self.stats_time) if self.stats_time else 1
            for t in self.stats_time[-24:]:  # Last 24 entries
                period = t["period"]
                count = t["msg_count"]
                bar = _bar_chart(count, max_count, 30)
                fragments.append(("class:stat-bar", f"    {bar} "))
                fragments.append(("", f"{period}: {count}\n"))
        else:
            fragments.append(("class:dim", "    (no data)\n"))

        fragments.append(("", "\n"))

        # Rooms
        fragments.append(("class:stat-header", "  Rooms:\n"))
        if self.rooms_list:
            for r in self.rooms_list[:10]:
                rid = r["room_id"]
                name = r.get("room_name", "") or "(unnamed)"
                count = r["msg_count"]
                fragments.append(("", f"    Room {rid} ({name}): {count} messages\n"))
        else:
            fragments.append(("class:dim", "    (no rooms)\n"))

        return fragments

    def _render_realtime(self):
        fragments = []
        rt_count = len(self.rt_new_messages)
        fragments.append(
            ("class:stat-header", f"  ═══ Real-time Monitor ═══  ({rt_count} messages) ═══\n")
        )

        if not self.rt_new_messages:
            fragments.append(("class:dim", "  Waiting for new messages...\n"))
        else:
            # Show latest messages
            start = max(0, len(self.rt_new_messages) - self.page_size)
            for msg in self.rt_new_messages[start:]:
                fragments.extend(_format_message_line(msg))
                fragments.append(("", "\n"))

        return fragments

    def _render_detail(self):
        if not self.detail_msg:
            return to_formatted_text("  (no message selected)", style="class:dim")

        msg = self.detail_msg
        fragments = []
        fragments.append(("class:stat-header", "  ═══ Message Detail ═══\n\n"))

        fields = [
            ("ID", str(msg.get("id", ""))),
            ("Timestamp", _fmt_ts_full(msg.get("timestamp", ""))),
            ("Player", msg.get("playername", "")),
            ("UIN", str(msg.get("uin", ""))),
            ("Message", msg.get("message", "")),
            (
                "Chat Type",
                CHAT_TYPE_NAMES.get(msg.get("chat_type", 0), str(msg.get("chat_type", ""))),
            ),
            ("Chat Channel", str(msg.get("chat_channel", ""))),
            ("Msg Type", str(msg.get("msgtype", ""))),
            ("Room ID", str(msg.get("room_id", ""))),
            ("Room Name", msg.get("room_name", "")),
            ("Host UIN", str(msg.get("host_uin", ""))),
            ("Session ID", str(msg.get("session_id", ""))),
            ("Session Type", msg.get("session_type", "")),
            ("Direction", msg.get("direction", "")),
            ("Dest UIN", str(msg.get("des_uin", ""))),
        ]

        for label, value in fields:
            fragments.append(("class:stat-header", f"  {label:12s}: "))
            fragments.append(("", f"{value}\n"))

        fragments.append(("", "\n  Press Esc to go back\n"))
        return fragments

    def _render_export(self):
        fragments = []
        fragments.append(("class:stat-header", "  ═══ Export Chat Log ═══\n\n"))

        fragments.append(("", f"  Format: {'CSV' if self.export_format == 'csv' else 'JSON'}\n"))
        fragments.append(("class:dim", "  Press F to toggle format (CSV/JSON)\n\n"))

        # Show current filters that will be applied
        fragments.append(("class:stat-header", "  Active Filters:\n"))
        fragments.append(("", f"    Player: {self.filter_player or 'All'}\n"))
        chat_type = "all"
        if self.filter_chat_type is not None:
            chat_type = CHAT_TYPE_NAMES.get(self.filter_chat_type, str(self.filter_chat_type))
        fragments.append(("", f"    Type: {chat_type}\n"))
        fragments.append(("", f"    Time: {TIME_FILTERS[self.time_filter_idx]}\n"))
        fragments.append(("", f"    Room: {self.filter_room_id or 'All'}\n"))
        fragments.append(("", f"    Session: {self.filter_session_id or 'All'}\n"))
        fragments.append(("", f"    SessionType: {SESSION_TYPE_CYCLE[self.session_type_idx]}\n"))
        fragments.append(("", f"    Direction: {DIRECTION_CYCLE[self.direction_idx]}\n\n"))

        fragments.append(("class:stat-header", "  Output file:\n"))
        buf_text = self.export_buffer.text or "(type path below)"
        fragments.append(("", f"  > {buf_text}_\n\n"))
        fragments.append(("class:dim", "  Type file path and press Enter to export\n"))
        fragments.append(("class:dim", "  Press Esc to cancel\n"))

        return fragments

    def _get_footer(self):
        return [("class:footer", " [F1]Help [F2]Search [F3]Filter [F4]Stats [F5]Export [F6]RT ")]

    # ── Real-time Monitoring ───────────────────────────────────────

    def _start_realtime(self):
        if self.rt_running:
            return
        self.rt_running = True
        self.rt_thread = threading.Thread(target=self._rt_poll_loop, daemon=True)
        self.rt_thread.start()
        logger.debug("TUI: real-time monitor started")

    def _stop_realtime(self):
        self.rt_running = False
        if self.rt_thread and self.rt_thread.is_alive():
            self.rt_thread.join(timeout=2)
        self.rt_thread = None
        logger.debug("TUI: real-time monitor stopped")

    def _rt_poll_loop(self):
        while self.rt_running:
            try:
                rows = list(self.db.stream_new(since_ids=self._rt_since_ids))
                if rows:
                    with self.rt_lock:
                        self.rt_new_messages.extend(rows)
                        for r in rows:
                            table = {
                                "room": "room_messages",
                                "friend": "friend_messages",
                                "team": "team_messages",
                            }.get(r.get("message_type", ""), "")
                            rid = r.get("id", 0)
                            if table and rid > self._rt_since_ids.get(table, 0):
                                self._rt_since_ids[table] = rid
                    self.app.invalidate()
            except Exception as e:
                logger.error(f"TUI rt poll error: {e}")
            time.sleep(1)

    # ── Export ─────────────────────────────────────────────────────

    def _do_export(self, filepath):
        if not filepath.strip():
            return

        kwargs = {}
        if self.filter_player:
            kwargs["player"] = self.filter_player
        if self.filter_since:
            kwargs["since"] = self.filter_since
        if self.filter_chat_type is not None:
            kwargs["chat_type"] = self.filter_chat_type
        if self.filter_room_id is not None:
            kwargs["room_id"] = self.filter_room_id
        if self.filter_session_id is not None:
            kwargs["session_id"] = self.filter_session_id
        if self.filter_session_type is not None:
            kwargs["session_type"] = self.filter_session_type
        if self.filter_direction is not None:
            kwargs["direction"] = self.filter_direction

        try:
            if self.export_format == "csv":
                count = self.db.export_csv(filepath, **kwargs)
            else:
                count = self.db.export_json(filepath, **kwargs)
            logger.info(f"TUI: exported {count} messages to {filepath}")
        except Exception as e:
            logger.error(f"TUI export error: {e}")

    # ── Buffer Callbacks ───────────────────────────────────────────

    def _on_search_accept(self, buffer):
        keyword = buffer.text.strip()
        if keyword:
            self._run_search(keyword)
            self.current_view = VIEW_SEARCH
        else:
            self.current_view = VIEW_HISTORY
            self._load_messages()
        self.app.layout.focus(self.message_window)

    def _on_export_accept(self, buffer):
        filepath = buffer.text.strip()
        if filepath:
            self._do_export(filepath)
        self.current_view = VIEW_HISTORY
        self._load_messages()
        self.app.layout.focus(self.message_window)

    # ── Entry Point ────────────────────────────────────────────────

    def run(self):
        self.buffer.accept_handler = lambda b: self._on_search_accept(b) or True
        self.export_buffer.accept_handler = lambda b: self._on_export_accept(b) or True
        try:
            self.app.run()
        finally:
            self._stop_realtime()
            self.db.close()
            logger.info("TUI: closed")
