"""ChatRecorder — Material-3 chat-log viewer GUI shell."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

import flet as ft
from loguru import logger

from ..db import DEFAULT_DB_NAME, ChatDB, list_users
from ..paths import PLUGIN_DIR
from .connection import open_readonly_db
from .state import (
    CHAT_TYPE_CYCLE,
    CHAT_TYPE_NAMES,
    DIRECTION_CYCLE,
    SESSION_TYPE_CYCLE,
    TIME_FILTERS,
    FilterState,
)
from .theme import setup_theme
from .views import set_dark

if TYPE_CHECKING:
    from .types import BaseView

# ── Navigation config ────────────────────────────────────────────────

_NAV_ITEMS: list[tuple[str, str, Any]] = [
    ("timeline", "Timeline", ft.Icons.HISTORY),
    ("search", "Search", ft.Icons.SEARCH),
    ("stats", "Stats", ft.Icons.BAR_CHART),
    ("export", "Export", ft.Icons.DOWNLOAD),
    ("realtime", "Realtime", ft.Icons.LIVE_TV),
    ("friends", "Friends", ft.Icons.PEOPLE),
    ("events", "Events", ft.Icons.EVENT),
    ("sessions", "Sessions", ft.Icons.LIST_ALT),
    ("bookmarks", "Bookmarks", ft.Icons.BOOKMARK),
    ("accounts", "Accounts", ft.Icons.ACCOUNT_BALANCE),
    ("relationships", "Relationships", ft.Icons.SHARE),
]

_CT_REV: dict[str, int] = {v: k for k, v in CHAT_TYPE_NAMES.items()}
_gui_db_path_override: str | None = None


# ── FilterPicker ─────────────────────────────────────────────────────────


class FilterPicker:
    """Searchable single-select filter backed by a button + picker modal.

    Duck-types ft.Dropdown for the parts AppController touches (.value,
    .options, .update) so filter sync/reset/preset logic stays uniform.
    """

    def __init__(self, label: str, value: str | None = None) -> None:
        self.label = label
        self.options: list[Any] = []
        self._value: str | None = value
        self._btn: ft.OutlinedButton | None = None

    @property
    def value(self) -> str | None:
        return self._value

    @value.setter
    def value(self, v: str | None) -> None:
        self._value = v
        self.update()

    def update(self) -> None:
        if self._btn is not None:
            self._btn.content = ft.Text(self._display(), size=12)

    def _display(self) -> str:
        if not self._value:
            return f"{self.label}: All"
        for o in self.options:
            if getattr(o, "key", None) == str(self._value):
                return f"{self.label}: {getattr(o, 'text', o.key)}"
        return f"{self.label}: {self._value}"

    def control(self, on_click) -> ft.OutlinedButton:
        self._btn = ft.OutlinedButton(
            content=ft.Text(self._display(), size=12),
            width=220,
            on_click=on_click,
        )
        return self._btn


# ── AppController ────────────────────────────────────────────────────


class AppController:
    """Shared context passed to every view."""

    def __init__(self, page: ft.Page, db_path: str) -> None:
        self.page: ft.Page = page
        self.db = open_readonly_db(db_path)
        self.state: FilterState = FilterState()
        self.presets_path: str = str(PLUGIN_DIR / "filter_presets.json")
        self.views: dict[str, BaseView] = {}
        self.content: ft.Container = ft.Container(expand=True)
        self.nav_names: list[str] = [n for n, _, _ in _NAV_ITEMS]
        self._rail: ft.NavigationRail | None = None
        self._dd: dict[str, Any] = {}
        self._snackbar: ft.SnackBar | None = None
        self._reload_gen: int = 0
        self._filter_panel: ft.Container | None = None
        self._picker_btns: dict[str, ft.OutlinedButton] = {}
        self._wdb: ChatDB | None = None

    # ── Writable DB (bookmark ops) ──────────────────────────────────

    def _get_writable_db(self) -> ChatDB:
        from .connection import open_writable_db

        if self._wdb is None:
            self._wdb = open_writable_db(self.db.db_path)
        return self._wdb

    def is_bookmarked(self, msg: dict) -> bool:
        mid = msg.get("id")
        mtype = msg.get("message_type") or msg.get("session_type") or "room"
        return bool(mid and self.db.is_bookmarked(mid, mtype))

    def toggle_bookmark(self, msg: dict) -> None:
        mid = msg.get("id")
        mtype = msg.get("message_type") or msg.get("session_type") or "room"
        if not mid:
            return
        wdb = self._get_writable_db()
        if wdb.is_bookmarked(mid, mtype):
            wdb.remove_bookmark(mid, mtype)
            self.notify("Bookmark removed")
        else:
            wdb.add_bookmark(
                mid,
                mtype,
                msg.get("playername", ""),
                msg.get("message", ""),
                msg.get("timestamp", ""),
            )
            self.notify("Bookmark added")

    # ── Navigation helpers ───────────────────────────────────────

    @property
    def current_view_name(self) -> str:
        idx: int = (self._rail.selected_index or 0) if self._rail else 0
        return self.nav_names[idx] if 0 <= idx < len(self.nav_names) else self.nav_names[0]

    def goto(self, name: str) -> None:
        if name not in self.views:
            return
        cur: str = self.current_view_name
        if cur != name and cur in self.views:
            self.views[cur].deactivate()
        idx: int = self.nav_names.index(name)
        if self._rail is not None:
            self._rail.selected_index = idx
        view = self.views[name]
        self.content.content = view.build()
        self.page.update()  # register new controls with page first
        view.reload()
        self.page.update()  # render reload changes

    def reload_current(self) -> None:
        name: str = self.current_view_name
        if name in self.views:
            self.views[name].reload()
            self.page.update()

    def shutdown(self) -> None:
        """Stop background work and close the DB (app teardown)."""
        name: str = self.current_view_name
        if name in self.views:
            self.views[name].deactivate()
        try:
            self.db.close()
        except Exception:
            logger.exception("Error closing DB")
        if self._wdb is not None:
            try:
                self._wdb.close()
            except Exception:
                logger.exception("Error closing writable DB")

    # ── Notification ─────────────────────────────────────────────

    def notify(self, msg: str) -> None:
        if self._snackbar is None:
            self._snackbar = ft.SnackBar(content=ft.Text(""))
            self.page.overlay.append(self._snackbar)
        self._snackbar.content = ft.Text(msg)
        self._snackbar.open = True
        self.page.update()

    # ── Modal launchers (lazy-import gui_modals) ─────────────────

    def _try_modal(self, func_name: str, *args: object) -> None:
        try:
            from . import modals

            fn = getattr(modals, func_name)
        except (ImportError, AttributeError):
            self.notify("modal not yet available")
            return
        fn(self, *args)

    def open_detail(self, msg: dict) -> None:
        self._try_modal("show_detail_modal", msg)

    def open_player(self, uin: int) -> None:
        self._try_modal("show_player_modal", uin)

    def open_session(self, session_id: int, session_type: str) -> None:
        self._try_modal("show_session_modal", session_id, session_type)

    def open_date_jump(self) -> None:
        self._try_modal("show_date_jump_modal")

    def open_preset_save(self) -> None:
        self._try_modal("show_preset_save_modal")

    def open_preset_load(self) -> None:
        self._try_modal("show_preset_load_modal")

    def open_help(self) -> None:
        self._try_modal("show_help_modal")

    # ── Filter state sync ────────────────────────────────────────

    def apply_filters_and_reload(self) -> None:
        dd: dict[str, ft.Dropdown] = self._dd
        v: str | None = dd["player"].value
        self.state.player = v if v else None
        v = dd["time"].value
        self.state.since = None if not v or v == "all" else v
        v = dd["chat_type"].value
        self.state.chat_type = None if not v or v == "all" else _CT_REV.get(v)
        v = dd["room"].value
        self.state.room_id = int(v) if v else None
        v = dd["session"].value
        self.state.session_id = int(v) if v else None
        v = dd["session_type"].value
        self.state.session_type = None if not v or v == "all" else v
        v = dd["direction"].value
        self.state.direction = None if not v or v == "all" else v
        self._reload_gen += 1
        gen: int = self._reload_gen
        self.page.run_task(self._debounced_reload, gen)

    async def _debounced_reload(self, gen: int) -> None:
        """Coalesce rapid filter changes into a single reload."""
        await asyncio.sleep(0.15)
        if gen != self._reload_gen:
            return
        self.reload_current()

    def ensure_time_option(self, val: str) -> None:
        """Make *val* a selectable option of the Time dropdown if missing."""
        if not val or val == "all":
            return
        dd = self._dd.get("time")
        if dd is None or any(o.key == val for o in dd.options):
            return
        dd.options.append(ft.dropdown.Option(key=val, text=val))

    def ensure_player_option(self, name: str) -> None:
        """Make *name* a selectable option of the Player dropdown if missing."""
        if not name:
            return
        dd = self._dd.get("player")
        if dd is None or any(o.key == name for o in dd.options):
            return
        dd.options.append(ft.dropdown.Option(key=name, text=name))

    def sync_filter_controls(self) -> None:
        """Refresh all filter dropdowns from the current filter state."""
        dd = self._dd
        s = self.state
        dd["player"].value = s.player or None
        if s.player:
            self.ensure_player_option(s.player)
        t: str = s.since or "all"
        self.ensure_time_option(t)
        dd["time"].value = t
        ct: str = CHAT_TYPE_NAMES.get(s.chat_type, "all") if s.chat_type is not None else "all"
        dd["chat_type"].value = ct
        dd["room"].value = str(s.room_id) if s.room_id else None
        dd["session"].value = str(s.session_id) if s.session_id else None
        dd["session_type"].value = s.session_type or "all"
        dd["direction"].value = s.direction or "all"

    # ── Filter panel (collapsible sidebar) ───────────────────────

    def toggle_filter_panel(self) -> None:
        if self._filter_panel is None:
            return
        self._filter_panel.visible = not self._filter_panel.visible
        self._filter_panel.update()

    def open_filter_picker(self, key: str) -> None:
        self._try_modal("show_filter_picker_modal", key)

    def reset_filters(self) -> None:
        self.state = FilterState()
        self.sync_filter_controls()
        self.page.update()
        self.reload_current()

    def build_filter_panel(self) -> ft.Container:
        def on_sel(_event) -> None:
            self.apply_filters_and_reload()

        # Searchable pickers for the long option lists
        dd_p = FilterPicker("Player", value=self.state.player)
        dd_r = FilterPicker(
            "Room",
            value=str(self.state.room_id) if self.state.room_id else None,
        )
        dd_s = FilterPicker(
            "Session",
            value=str(self.state.session_id) if self.state.session_id else None,
        )
        # Compact dropdowns for small option sets
        dd_t = ft.Dropdown(
            label="Time",
            width=220,
            options=[ft.dropdown.Option(key=t, text=t) for t in TIME_FILTERS],
            value=self.state.since or "all",
            on_select=on_sel,
        )
        ct_val: str = (
            "all"
            if self.state.chat_type is None
            else CHAT_TYPE_NAMES.get(self.state.chat_type, "all")
        )
        dd_ct = ft.Dropdown(
            label="Chat Type",
            width=220,
            options=[ft.dropdown.Option(key=t, text=t) for t in CHAT_TYPE_CYCLE],
            value=ct_val,
            on_select=on_sel,
        )
        dd_st = ft.Dropdown(
            label="Session Type",
            width=220,
            options=[ft.dropdown.Option(key=t, text=t) for t in SESSION_TYPE_CYCLE],
            value=self.state.session_type or "all",
            on_select=on_sel,
        )
        dd_d = ft.Dropdown(
            label="Direction",
            width=220,
            options=[ft.dropdown.Option(key=d, text=d) for d in DIRECTION_CYCLE],
            value=self.state.direction or "all",
            on_select=on_sel,
        )
        self._dd = {
            "player": dd_p,
            "time": dd_t,
            "chat_type": dd_ct,
            "room": dd_r,
            "session": dd_s,
            "session_type": dd_st,
            "direction": dd_d,
        }
        self._picker_btns = {
            "player": dd_p.control(lambda _: self.open_filter_picker("player")),
            "room": dd_r.control(lambda _: self.open_filter_picker("room")),
            "session": dd_s.control(lambda _: self.open_filter_picker("session")),
        }
        self.page.run_task(self._load_filter_options)
        panel = ft.Container(
            width=260,
            visible=False,
            padding=12,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            ft.Text("Filters", size=16, weight=ft.FontWeight.BOLD),
                            ft.IconButton(
                                icon=ft.Icons.CLOSE,
                                tooltip="Close filters",
                                on_click=lambda _: self.toggle_filter_panel(),
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    ft.Divider(height=1),
                    self._picker_btns["player"],
                    dd_t,
                    dd_ct,
                    dd_st,
                    dd_d,
                    self._picker_btns["room"],
                    self._picker_btns["session"],
                    ft.Divider(height=1),
                    ft.Row(
                        controls=[
                            ft.FilledTonalButton(
                                content="Reset",
                                icon=ft.Icons.REFRESH,
                                on_click=lambda _: self.reset_filters(),
                            ),
                            ft.IconButton(
                                icon=ft.Icons.EVENT,
                                tooltip="Date Jump",
                                on_click=lambda _: self.open_date_jump(),
                            ),
                            ft.IconButton(
                                icon=ft.Icons.SAVE,
                                tooltip="Save Preset",
                                on_click=lambda _: self.open_preset_save(),
                            ),
                            ft.IconButton(
                                icon=ft.Icons.FOLDER_OPEN,
                                tooltip="Load Preset",
                                on_click=lambda _: self.open_preset_load(),
                            ),
                        ],
                        spacing=4,
                    ),
                ],
                spacing=8,
                scroll=ft.ScrollMode.AUTO,
            ),
        )
        self._filter_panel = panel
        return panel

    async def _load_filter_options(self) -> None:
        """Populate Player/Room/Session picker options off the UI thread."""
        try:
            players, room_opts, sess_opts = await asyncio.to_thread(self._fetch_filter_options)
        except Exception:
            logger.exception("Failed to load filter options")
            self.notify("Filter options failed to load")
            return
        self._dd["player"].options = [ft.dropdown.Option(key=n, text=n) for n in players]
        self._dd["room"].options = [ft.dropdown.Option(key=k, text=t) for k, t in room_opts]
        self._dd["session"].options = [ft.dropdown.Option(key=k, text=t) for k, t in sess_opts]
        self.sync_filter_controls()
        self.page.update()

    def _fetch_filter_options(
        self,
    ) -> tuple[list[str], list[tuple[str, str]], list[tuple[str, str]]]:
        """Run in a worker thread: gather player/room/session option lists."""
        players: list[str] = sorted(
            {p["playername"] for p in self.db.get_top_players(limit=500) if p.get("playername")}
        )
        if self.state.player and self.state.player not in players:
            players.insert(0, self.state.player)
        room_opts: list[tuple[str, str]] = [
            (str(r["room_id"]), f"Room {r['room_id']} ({r['room_name']})")
            for r in self.db.get_rooms()
            if r.get("room_id")
        ]
        sess_opts: list[tuple[str, str]] = []
        for s in self.db.get_sessions():
            label = f"Session {s['id']}"
            if s.get("session_type") == "team":
                label += f" (team {s.get('team_id') or '?'})"
            elif s.get("room_name"):
                label += f" ({s['room_name']})"
            else:
                label += " (room)"
            sess_opts.append((str(s["id"]), label))
        return players, room_opts, sess_opts


# ── DB picker ────────────────────────────────────────────────────────


def _player_name_for_uin(db_path: str, uin: int) -> str:
    """Return the account owner's name for *uin*.

    Prefers names from room/team messages (chat_type 0/3), where playername is
    the speaker themselves. Falls back to the players registry. Friend-message
    rows are skipped because outgoing friend messages store the RECIPIENT's name
    as playername (original design), which would show a friend's name here.
    """
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        row = conn.execute(
            "SELECT playername FROM messages WHERE uin = ? AND chat_type IN (0, 3) "
            "AND playername != '' ORDER BY timestamp DESC LIMIT 1",
            (uin,),
        ).fetchone()
        if row:
            conn.close()
            return row[0]
        row = conn.execute(
            "SELECT current_name FROM players WHERE uin = ? AND current_name != ''",
            (uin,),
        ).fetchone()
        conn.close()
        return row[0] if row else ""
    except Exception:
        return ""


def build_db_picker(page: ft.Page, on_selected: Callable[[str], None]) -> ft.Control | None:
    """Multi-user DB selection UI. Returns None if on_selected was called inline."""
    global _gui_db_path_override
    if _gui_db_path_override:
        on_selected(_gui_db_path_override)
        _gui_db_path_override = None
        return None
    plugin_dir: str = str(PLUGIN_DIR)
    users: list[tuple[int, str]] = list_users(plugin_dir)
    if len(users) == 1:
        on_selected(users[0][1])
        return None
    if not users:
        on_selected(str(Path(plugin_dir) / DEFAULT_DB_NAME))
        return None
    cards: list[ft.Control] = []
    for uin, path in users:
        name = _player_name_for_uin(path, uin)
        title = f"UIN {uin}" + (f" \u2014 {name}" if name else "")
        cards.append(
            ft.Card(
                content=ft.ListTile(
                    leading=ft.Icon(ft.Icons.PERSON),
                    title=ft.Text(title),
                    subtitle=ft.Text(path, size=12),
                    on_click=lambda e, p=path: on_selected(p),
                )
            )
        )
    return ft.Container(
        content=ft.Column(
            controls=[ft.Text("Select a database:", size=20, weight=ft.FontWeight.BOLD), *cards],
            alignment=ft.MainAxisAlignment.CENTER,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        alignment=ft.Alignment.CENTER,
        expand=True,
    )


# ── main ─────────────────────────────────────────────────────────────


def main(page: ft.Page) -> None:
    setup_theme(page)
    page.title = "ChatRecorder — Chat Log Viewer"
    if not page.web:
        page.window.width = 1200
        page.window.height = 800
        page.window.min_width = 800
        page.window.min_height = 600

    def on_selected(db_path: str) -> None:
        page.controls.clear()
        try:
            app = AppController(page, db_path)

            def _on_nav(e) -> None:
                idx: int = e.control.selected_index
                app.goto(app.nav_names[idx])

            destinations = [
                ft.NavigationRailDestination(icon=icon, selected_icon=icon, label=label)
                for _, label, icon in _NAV_ITEMS
            ]
            rail = ft.NavigationRail(
                selected_index=0,
                label_type=ft.NavigationRailLabelType.ALL,
                destinations=destinations,
                on_change=_on_nav,
            )
            app._rail = rail

            # Theme toggle
            theme_btn = ft.IconButton(icon=ft.Icons.DARK_MODE, tooltip="Toggle theme (T)")

            def _toggle_theme() -> None:
                if page.theme_mode == ft.ThemeMode.LIGHT:
                    page.theme_mode = ft.ThemeMode.DARK
                    theme_btn.icon = ft.Icons.LIGHT_MODE
                else:
                    page.theme_mode = ft.ThemeMode.LIGHT
                    theme_btn.icon = ft.Icons.DARK_MODE
                set_dark(page.theme_mode != ft.ThemeMode.LIGHT)
                page.update()

            theme_btn.on_click = lambda _: _toggle_theme()
            set_dark(page.theme_mode != ft.ThemeMode.LIGHT)

            layout = ft.Row(
                controls=[
                    rail,
                    ft.VerticalDivider(width=1),
                    ft.Column(
                        controls=[app.content],
                        expand=True,
                    ),
                    app.build_filter_panel(),
                ],
                expand=True,
            )
            page.appbar = ft.AppBar(
                title=ft.Text("ChatRecorder"),
                bgcolor=ft.Colors.SURFACE_CONTAINER,
                actions=[
                    ft.IconButton(
                        icon=ft.Icons.FILTER_LIST,
                        tooltip="Filters",
                        on_click=lambda _: app.toggle_filter_panel(),
                    ),
                    ft.IconButton(
                        icon=ft.Icons.HELP_OUTLINE,
                        tooltip="Help (F1)",
                        on_click=lambda _: app.open_help(),
                    ),
                    theme_btn,
                ],
            )
            page.add(layout)

            # Instantiate stub views
            from .views.views import VIEW_CLASSES

            for name, cls in VIEW_CLASSES.items():
                app.views[name] = cls(app)
            first: str = app.nav_names[0]
            app.content.content = app.views[first].build()
            app.views[first].reload()
            page.update()

            # Keyboard shortcuts (F1 help, T theme)
            def _on_keyboard(e: ft.KeyboardEvent) -> None:
                key: str = (e.key or "").upper()
                if key == "F1":
                    app.open_help()
                elif key == "T" and not (e.ctrl or e.alt or e.meta):
                    _toggle_theme()

            page.on_keyboard_event = _on_keyboard

            # Window-close cleanup (desktop only)
            if not page.web:

                def _on_close(e: ft.WindowEvent) -> None:
                    if e.type == ft.WindowEventType.CLOSE:
                        app.shutdown()
                        page.run_task(page.window.destroy)

                page.window.prevent_close = True
                page.window.on_event = _on_close
        except Exception as exc:
            logger.exception("Failed to initialize GUI")
            page.controls.clear()
            page.add(ft.Text(f"Failed to open database: {exc}"))

    picker = build_db_picker(page, on_selected)
    if picker is not None:
        page.add(picker)


if __name__ == "__main__":
    ft.run(main)
