"""MWRC Chat Log TUI — Textual implementation with Tokyo Night theme."""

import json
from pathlib import Path
from typing import ClassVar

from loguru import logger
from textual.app import App
from textual.binding import Binding
from textual.containers import Horizontal
from textual.reactive import reactive
from textual.widgets import Footer, Header, Static, Tree

from .db import ChatDB
from .tui_textual_screens import fmt_datetime, fmt_time

# ── Constants ──────────────────────────────────────────────────────────

CHAT_TYPE_NAMES = {
    0: "room",
    1: "friend",
    2: "group",
    3: "team",
    4: "family",
    5: "system",
}
CHAT_TYPE_CYCLE = ["all", "room", "friend", "group", "team", "family", "system"]
SESSION_TYPE_CYCLE = ["all", "room", "team"]
DIRECTION_CYCLE = ["all", "incoming", "outgoing"]
TIME_FILTER_NAMES = ["all", "today", "yesterday", "1d", "3d", "7d", "30d"]

HELP_TEXT = (
    "MWRC Chat Log Viewer \u2014 Key Bindings\n"
    "\n"
    "  q / Ctrl+C    Quit\n"
    "  /             Focus search tab\n"
    "  F1            Help\n"
    "  F4            Stats tab\n"
    "  F5            Export tab\n"
    "  F6            Real-time tab\n"
    "  T             Toggle theme\n"
    "  Ctrl+G        Date jump\n"
    "  Ctrl+S        Save filter preset\n"
    "  Ctrl+L        Load filter preset\n"
    "\n"
    "Quick Filters:\n"
    "  p             Cycle player filter\n"
    "  t             Cycle time filter\n"
    "  c             Cycle chat type filter\n"
    "  r             Cycle room filter\n"
    "  s             Cycle session filter\n"
    "  S             Cycle session type filter\n"
    "  d             Cycle direction filter\n"
    "\n"
    "Esc  Back / Cancel"
)


# ── Helpers ────────────────────────────────────────────────────────────


def _fmt_ts(ts_str):
    return fmt_time(ts_str)


def _fmt_ts_full(ts_str):
    return fmt_datetime(ts_str) or "????-??-?? ??:??:??"


def _format_message_line(msg):
    chat_type = msg.get("chat_type", 0)
    ts = _fmt_ts(msg.get("timestamp", ""))
    player = msg.get("playername", "?")
    uin = msg.get("uin", 0)
    text = msg.get("message", "")
    direction = msg.get("direction", "incoming")

    if chat_type == 0:
        icon = "[Room:{}]".format(msg.get("room_id", 0))
    elif chat_type == 1:
        arrow = "\u2192" if direction == "outgoing" else "\u2190"
        icon = f"[Friend{arrow}]"
        if direction == "outgoing":
            player = f"\u2192 {player}"
            uin = msg.get("des_uin", uin)
    elif chat_type == 2:
        icon = "[Group]"
    elif chat_type == 3:
        icon = "[Team:{}]".format(msg.get("room_id", 0))
    elif chat_type == 4:
        icon = "[Family]"
    elif chat_type == 5:
        icon = "[Sys]"
    else:
        icon = f"[Type{chat_type}]"

    return f"[{ts}] {icon} {player} ({uin}): {text}"


def _bar_chart(value, max_value, width=20):
    if max_value <= 0:
        return ""
    filled = int((value / max_value) * width)
    return "\u2588" * filled + "\u2591" * (width - filled)


def _filter_display(val, default="All"):
    return str(val) if val is not None else default


# ── Tokyo Night Theme ──────────────────────────────────────────────────

THEME_CSS = """
Screen { background: #1a1b26; }

Header { background: #1f2335; color: #7dcfff; }

Footer {
    background: #1f2335;
    color: #565f89;
}
Footer > .footer--key { background: #3b4261; color: #7dcfff; }
Footer > .footer--description { color: #c0caf5; }

TabbedContent { width: 1fr; height: 1fr; }
TabbedContent > .tab--button {
    background: #1f2335; color: #565f89; padding: 0 2;
}
TabbedContent > .tab--button:hover { background: #24283b; color: #c0caf5; }
TabbedContent > .tab--button.active {
    background: #24283b; color: #7dcfff; text-style: bold;
}

#sidebar { width: 32; background: #1f2335; border-left: solid #3b4261; padding: 1 1; }
#sidebar-title { text-style: bold; color: #7dcfff; padding: 0 0 1 0; }
#nav-tree { height: 1fr; }
#nav-tree > .tree--label { color: #c0caf5; }
#nav-tree > .tree--label:hover { color: #7dcfff; }
NavSidebar { width: 32; background: #1f2335; border-left: solid #3b4261; padding: 1 1; }

#preset-container {
    width: 50; height: auto; background: #1f2335; border: solid #7dcfff; padding: 1 2;
}
#preset-title { text-style: bold; color: #7dcfff; padding: 0 0 1 0; }

#date-jump-container {
    width: 50; height: auto; background: #1f2335; border: solid #7dcfff; padding: 1 2;
}
#date-jump-title { text-style: bold; color: #7dcfff; padding: 0 0 1 0; }
#date-jump-label { color: #c0caf5; padding: 0 0 1 0; }

#status-bar { height: 1; background: #24283b; color: #565f89; padding: 0 1; }

DataTable {
    height: 1fr; background: #1a1b26; color: #c0caf5;
}
DataTable > .datatable--header { background: #1f2335; color: #7dcfff; text-style: bold; }
DataTable > .datatable--cursor { background: #3b4261; }
DataTable:focus > .datatable--cursor { background: #3b4261; }

.room { color: #7dcfff; }
.friend { color: #9ece6a; }
.group { color: #73daca; }
.team { color: #e0af68; }
.family { color: #bb9af7; }
.system { color: #f7768e; }

Input { background: #1f2335; color: #c0caf5; border: solid #3b4261; padding: 0 1; }
Input:focus { border: solid #7dcfff; }

RichLog { height: 1fr; background: #1a1b26; color: #c0caf5; border: solid #3b4261; }
RichLog:focus { border: solid #7dcfff; }

Button { background: #3b4261; color: #c0caf5; }
Button:hover { background: #565f89; }
Button.primary { background: #7dcfff; color: #1a1b26; }

#detail-container {
    width: 60; height: auto; background: #1f2335;
    border: solid #7dcfff; padding: 1 2;
}
#detail-title { text-style: bold; color: #7dcfff; padding: 0 0 1 0; }
#detail-container Horizontal { height: auto; }
.detail-label { color: #565f89; width: 14; }
.detail-value { color: #c0caf5; }

.stat-title { text-style: bold; color: #7dcfff; padding: 0 0 1 0; }
.stat-section { padding: 0 0 1 0; }

Scrollbar { background: #1f2335; color: #3b4261; }
"""


LIGHT_THEME_CSS = """
Screen { background: #ffffff; }
Header { background: #f0f0f0; color: #333333; }
Footer { background: #f0f0f0; color: #888888; }
Footer > .footer--key { background: #e0e0e0; color: #333333; }
Footer > .footer--description { color: #555555; }
TabbedContent { width: 1fr; height: 1fr; }
TabbedContent > .tab--button { background: #f0f0f0; color: #888888; padding: 0 2; }
TabbedContent > .tab--button:hover { background: #e8e8e8; color: #333333; }
TabbedContent > .tab--button.active { background: #e8e8e8; color: #0066cc; text-style: bold; }
#sidebar-title { text-style: bold; color: #0066cc; padding: 0 0 1 0; }
NavSidebar { width: 32; background: #f5f5f5; border-left: solid #e0e0e0; padding: 1 1; }
#nav-tree { height: 1fr; }
#nav-tree > .tree--label { color: #333333; }
#nav-tree > .tree--label:hover { color: #0066cc; }
#status-bar { height: 1; background: #f0f0f0; color: #888888; padding: 0 1; }
DataTable { height: 1fr; background: #ffffff; color: #333333; }
DataTable > .datatable--header { background: #f0f0f0; color: #0066cc; text-style: bold; }
DataTable > .datatable--cursor { background: #e0e0e0; }
DataTable:focus > .datatable--cursor { background: #e0e0e0; }
.room { color: #0066cc; }
.friend { color: #2d8a4e; }
.group { color: #2d8a6e; }
.team { color: #cc8800; }
.family { color: #8833cc; }
.system { color: #cc3333; }
Input { background: #f5f5f5; color: #333333; border: solid #e0e0e0; padding: 0 1; }
Input:focus { border: solid #0066cc; }
RichLog { height: 1fr; background: #ffffff; color: #333333; border: solid #e0e0e0; }
RichLog:focus { border: solid #0066cc; }
Button { background: #e0e0e0; color: #333333; }
Button:hover { background: #cccccc; }
Button.primary { background: #0066cc; color: #ffffff; }
#detail-container {
    width: 60; height: auto; background: #f5f5f5; border: solid #0066cc; padding: 1 2;
}
#detail-title { text-style: bold; color: #0066cc; padding: 0 0 1 0; }
#detail-container Horizontal { height: auto; }
.detail-label { color: #888888; width: 14; }
.detail-value { color: #333333; }
.stat-title { text-style: bold; color: #0066cc; padding: 0 0 1 0; }
.stat-section { padding: 0 0 1 0; }
Scrollbar { background: #f0f0f0; color: #cccccc; }
#preset-container {
    width: 50; height: auto; background: #f5f5f5; border: solid #0066cc; padding: 1 2;
}
#preset-title { text-style: bold; color: #0066cc; padding: 0 0 1 0; }
#date-jump-container {
    width: 50; height: auto; background: #f5f5f5; border: solid #0066cc; padding: 1 2;
}
#date-jump-title { text-style: bold; color: #0066cc; padding: 0 0 1 0; }
#date-jump-label { color: #333333; padding: 0 0 1 0; }
"""


# ── App ────────────────────────────────────────────────────────────────


class ChatRecorderTUI(App[None]):
    """ChatRecorder Textual TUI — Tokyo Night themed chat log viewer."""

    CSS = THEME_CSS

    BINDINGS: ClassVar = [
        Binding("q", "quit", "Quit", priority=True),
        Binding("f1", "show_help", "Help", priority=True),
        Binding("f4", "show_stats", "Stats", priority=True),
        Binding("f5", "show_export", "Export", priority=True),
        Binding("f6", "show_realtime", "Real-time", priority=True),
        Binding("T", "toggle_theme", "Theme"),
        Binding("ctrl+g", "show_date_jump", "Date Jump"),
        Binding("ctrl+s", "save_preset", "Save Preset"),
        Binding("ctrl+l", "load_preset", "Load Preset"),
        Binding("p", "cycle_player", "Player"),
        Binding("t", "cycle_time", "Time"),
        Binding("c", "cycle_chat_type", "Type"),
        Binding("r", "cycle_room", "Room"),
        Binding("s", "cycle_session", "Session"),
        Binding("S", "cycle_session_type", "SessType"),
        Binding("d", "cycle_direction", "Direction"),
    ]

    filter_player = reactive(None)
    filter_since = reactive(None)
    filter_chat_type = reactive(None)
    filter_room_id = reactive(None)
    filter_session_id = reactive(None)
    filter_session_type = reactive(None)
    filter_direction = reactive(None)

    def __init__(self, db_path):
        self.db = ChatDB(db_path)
        self._player_list = []
        self._room_list = []
        self._session_list = []
        self._app_ready = False
        self._theme_is_dark = True
        self._presets_path = str(Path(__file__).parent / "filter_presets.json")
        self._history_scroll_to_bottom = True
        self.chat_type_idx = 0
        self.session_type_idx = 0
        self.direction_idx = 0
        self.time_filter_idx = 0
        super().__init__()

    def compose(self):
        yield Header(show_clock=True)
        yield Static(id="status-bar")
        with Horizontal():
            from .tui_textual_screens import ChatContent

            yield ChatContent()
            yield NavSidebar()
        yield Footer()

    def on_mount(self):
        self._app_ready = True
        self._load_filter_lists()
        self._update_status()
        logger.info("ChatRecorderTUI: mounted")

    def _load_filter_lists(self):
        self._player_list = [p["playername"] for p in self.db.get_top_players(limit=100)]
        self._room_list = [r["room_id"] for r in self.db.get_rooms()]
        self._session_list = [s["id"] for s in self.db.get_sessions()]

    # ── Filter helpers ────────────────────────────────────────────

    def build_filter_kwargs(self):
        kwargs = {}
        if self.filter_player is not None:
            kwargs["player"] = self.filter_player
        if self.filter_since is not None:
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
        return kwargs

    def _cycle_item(self, items, current):
        if not items:
            return None
        if current is None:
            return items[0]
        try:
            idx = items.index(current)
            return items[(idx + 1) % len(items)]
        except ValueError:
            return items[0]

    # ── Sidebar refresh ────────────────────────────────────────────

    def _on_nav_filter_changed(self):
        if not self._app_ready:
            return
        self._update_status()
        tab_content = self.query_one("TabbedContent")
        if tab_content:
            active = tab_content.active
            try:
                tab_pane = tab_content.query_one(f"TabPane#{active}")
            except Exception:
                return
            for child in tab_pane.children:
                if hasattr(child, "reload_data"):
                    child.reload_data()
                    break

    def _update_status(self):
        try:
            total = self.db.get_message_count(**self.build_filter_kwargs())
            self.query_one("#status-bar", Static).update(
                f" Total: {total} messages  "
                f"| Player: {_filter_display(self.filter_player)} "
                f"| Type: {CHAT_TYPE_CYCLE[self.chat_type_idx]} "
                f"| Time: {TIME_FILTER_NAMES[self.time_filter_idx]}"
            )
        except Exception:
            pass

    def _on_filter_changed(self):
        if not self._app_ready:
            return
        self._update_status()

    def on_tabbed_content_tab_activated(self, event):
        self._reload_tab_content()

    def _reload_tab_content(self):
        tab_content = self.query_one("TabbedContent")
        if not tab_content:
            return
        active = tab_content.active
        try:
            tab_pane = tab_content.query_one(f"TabPane#{active}")
        except Exception:
            return
        for child in tab_pane.children:
            if hasattr(child, "reload_data"):
                child.reload_data()
                break

    # ── Reactive watchers ──────────────────────────────────────────

    def watch_filter_player(self, value):
        self._on_nav_filter_changed()

    def watch_filter_since(self, value):
        self._on_nav_filter_changed()

    def watch_filter_chat_type(self, value):
        self._on_nav_filter_changed()

    def watch_filter_room_id(self, value):
        self._on_nav_filter_changed()

    def watch_filter_session_id(self, value):
        self._on_nav_filter_changed()

    def watch_filter_session_type(self, value):
        self._on_nav_filter_changed()

    def watch_filter_direction(self, value):
        self._on_nav_filter_changed()

    # ── Filter actions ─────────────────────────────────────────────

    def action_cycle_chat_type(self):
        self.chat_type_idx = (self.chat_type_idx + 1) % len(CHAT_TYPE_CYCLE)
        val = CHAT_TYPE_CYCLE[self.chat_type_idx]
        self.filter_chat_type = (
            None
            if val == "all"
            else list(CHAT_TYPE_NAMES.keys())[list(CHAT_TYPE_NAMES.values()).index(val)]
        )

    def action_cycle_session_type(self):
        self.session_type_idx = (self.session_type_idx + 1) % len(SESSION_TYPE_CYCLE)
        val = SESSION_TYPE_CYCLE[self.session_type_idx]
        self.filter_session_type = None if val == "all" else val

    def action_cycle_direction(self):
        self.direction_idx = (self.direction_idx + 1) % len(DIRECTION_CYCLE)
        val = DIRECTION_CYCLE[self.direction_idx]
        self.filter_direction = None if val == "all" else val

    def action_cycle_time(self):
        self.time_filter_idx = (self.time_filter_idx + 1) % len(TIME_FILTER_NAMES)
        val = TIME_FILTER_NAMES[self.time_filter_idx]
        self.filter_since = None if val == "all" else val

    def action_cycle_player(self):
        self.filter_player = self._cycle_item(self._player_list, self.filter_player)

    def action_cycle_room(self):
        self.filter_room_id = self._cycle_item(self._room_list, self.filter_room_id)

    def action_cycle_session(self):
        self.filter_session_id = self._cycle_item(self._session_list, self.filter_session_id)

    # ── Navigation actions ─────────────────────────────────────────

    def action_show_help(self):
        from .tui_textual_screens import HelpScreen

        self.push_screen(HelpScreen())

    def action_show_stats(self):
        self.query_one("TabbedContent").active = "stats"

    def action_show_export(self):
        self.query_one("TabbedContent").active = "export"

    def action_show_realtime(self):
        self.query_one("TabbedContent").active = "realtime"

    def action_toggle_theme(self):
        self._theme_is_dark = not self._theme_is_dark
        self.CSS = THEME_CSS if self._theme_is_dark else LIGHT_THEME_CSS
        self.refresh_css()
        self.notify("Switched to {} theme".format("Dark" if self._theme_is_dark else "Light"))

    def action_show_date_jump(self):
        from .tui_textual_screens import DateJumpScreen

        self.push_screen(DateJumpScreen())

    def action_save_preset(self):
        from .tui_textual_screens import PresetSaveScreen

        self.push_screen(PresetSaveScreen())

    def action_load_preset(self):
        from .tui_textual_screens import PresetLoadScreen

        self.push_screen(PresetLoadScreen())

    def _save_preset_to_file(self, name):
        preset = {
            "filter_player": self.filter_player,
            "filter_since": self.filter_since,
            "filter_chat_type": self.filter_chat_type,
            "filter_room_id": self.filter_room_id,
            "filter_session_id": self.filter_session_id,
            "filter_session_type": self.filter_session_type,
            "filter_direction": self.filter_direction,
            "chat_type_idx": self.chat_type_idx,
            "session_type_idx": self.session_type_idx,
            "direction_idx": self.direction_idx,
            "time_filter_idx": self.time_filter_idx,
        }
        presets = {}
        try:
            with open(self._presets_path) as f:
                presets = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            pass
        presets[name] = preset
        with open(self._presets_path, "w") as f:
            json.dump(presets, f, indent=2)

    def _load_preset_from_file(self, name):
        try:
            with open(self._presets_path) as f:
                presets = json.load(f)
        except (FileNotFoundError, json.JSONDecodeError):
            self.notify("No presets found", severity="error")
            return
        preset = presets.get(name)
        if not preset:
            self.notify(f"Preset '{name}' not found", severity="error")
            return
        self.filter_player = preset.get("filter_player")
        self.filter_since = preset.get("filter_since")
        self.filter_chat_type = preset.get("filter_chat_type")
        self.filter_room_id = preset.get("filter_room_id")
        self.filter_session_id = preset.get("filter_session_id")
        self.filter_session_type = preset.get("filter_session_type")
        self.filter_direction = preset.get("filter_direction")
        self.chat_type_idx = preset.get("chat_type_idx", 0)
        self.session_type_idx = preset.get("session_type_idx", 0)
        self.direction_idx = preset.get("direction_idx", 0)
        self.time_filter_idx = preset.get("time_filter_idx", 0)
        self.notify(f"Loaded preset: {name}")

    def _get_preset_names(self):
        try:
            with open(self._presets_path) as f:
                presets = json.load(f)
            return list(presets.keys())
        except (FileNotFoundError, json.JSONDecodeError):
            return []

    # ── Lifecycle ──────────────────────────────────────────────────

    def run(self, **kwargs):
        try:
            super().run(**kwargs)
        finally:
            self.db.close()
            logger.info("ChatRecorderTUI: closed")


# ── Navigation Sidebar ─────────────────────────────────────────────────


class NavSidebar(Static):
    def compose(self):
        yield Static("Navigation", id="sidebar-title")
        yield Tree("Categories", id="nav-tree")

    def on_mount(self):
        self._rebuild_tree()

    def _rebuild_tree(self):
        tree = self.query_one("#nav-tree", Tree)
        tree.clear()
        data = self.app.db.get_tree_data()
        tree.root.add_leaf("📁 All", data={"type": "all"})
        room_cat = tree.root.add("📁 Room (including system)", data={"type": "category"})
        for r in data["rooms"]:
            name = r.get("room_name", "") or "Room {}".format(r["room_id"])
            room_cat.add_leaf(
                "  {} (uin:{})".format(name, r["host_uin"]),
                data={"type": "room", "room_id": r["room_id"]},
            )
        friend_cat = tree.root.add("📁 Friend", data={"type": "category"})
        for f in data["friends_online"]:
            friend_cat.add_leaf(
                "  {} (uin:{})".format(f["playername"], f["uin"]),
                data={"type": "friend", "player": f["playername"]},
            )
        for f in data["friends_offline"]:
            friend_cat.add_leaf(
                "  {} (uin:{})".format(f["playername"], f["uin"]),
                data={"type": "friend", "player": f["playername"]},
            )
        team_cat = tree.root.add("📁 Team", data={"type": "category"})
        for t in data["teams"]:
            team_cat.add_leaf(
                "  Team #{}".format(t["team_id"]), data={"type": "team", "team_id": t["team_id"]}
            )
        tree.root.expand_all()

    def on_tree_node_selected(self, event):
        node_data = event.node.data
        if not node_data:
            return
        t = node_data.get("type")
        app = self.app
        app.filter_player = None
        app.filter_chat_type = None
        app.filter_room_id = None
        app.filter_session_id = None
        app.filter_session_type = None
        app.filter_direction = None
        if t == "all":
            pass
        elif t == "room":
            app.filter_room_id = node_data["room_id"]
            app._history_scroll_to_bottom = False
        elif t == "friend":
            app.filter_player = node_data["player"]
            app.filter_chat_type = 1
            app._history_scroll_to_bottom = False
        elif t == "team":
            app.filter_session_type = "team"
            app._history_scroll_to_bottom = False
            data = app.db.get_tree_data()
            for team in data["teams"]:
                if team["team_id"] == node_data["team_id"]:
                    app.filter_session_id = team["id"]
                    break


# ── Entry point ────────────────────────────────────────────────────────


def run_tui(db_path):
    """Launch the Textual TUI. Returns when the app exits."""
    app = ChatRecorderTUI(db_path)
    app.run()
