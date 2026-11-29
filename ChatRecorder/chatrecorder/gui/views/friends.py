"""Friends view — online/offline friends and friend events."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import flet as ft
from loguru import logger

from ..state import build_filter_kwargs
from ..types import BaseView
from . import fmt_datetime, is_dark

if TYPE_CHECKING:
    from ..app import AppController

_HDR_STYLE: ft.TextStyle = ft.TextStyle(size=12, weight=ft.FontWeight.BOLD)
_DOT_ONLINE_DARK: str = "#66bb6a"
_DOT_ONLINE_LIGHT: str = "#2e7d32"
_DOT_OFFLINE: str = "#9e9e9e"


def _make_dot(online: bool) -> ft.Container:
    color = (
        _DOT_ONLINE_DARK
        if online and is_dark()
        else (_DOT_ONLINE_LIGHT if online else _DOT_OFFLINE)
    )
    return ft.Container(width=8, height=8, border_radius=4, bgcolor=color)


def _make_table(headers: list[str]) -> ft.DataTable:
    return ft.DataTable(
        columns=[ft.DataColumn(label=ft.Text(h, size=12)) for h in headers],
        rows=[],
        expand=True,
        heading_row_color=ft.Colors.with_opacity(0.1, ft.Colors.ON_SURFACE),
        heading_text_style=_HDR_STYLE,
    )


def _scroll_table(table: ft.DataTable) -> ft.Container:
    """Give each table its own scroll region so long lists stay usable."""
    return ft.Container(
        expand=True,
        content=ft.Column([table], scroll=ft.ScrollMode.AUTO),
    )


class FriendsView(BaseView):
    """Online/offline friends list and friend events."""

    def __init__(self, app: AppController) -> None:
        super().__init__(app)
        self._online: ft.DataTable = _make_table(["Player", "UIN", "Last Seen"])
        self._offline: ft.DataTable = _make_table(["Player", "UIN", "Last Seen"])
        self._events: ft.DataTable = _make_table(["Timestamp", "Player", "UIN", "Event"])
        self._built: bool = False
        self._gen: int = 0

    def build(self) -> ft.Control:
        self._built = True
        return ft.Column(
            controls=[
                ft.Text("Online Friends", size=14, weight=ft.FontWeight.BOLD),
                _scroll_table(self._online),
                ft.Divider(height=1),
                ft.Text("Offline Friends", size=14, weight=ft.FontWeight.BOLD),
                _scroll_table(self._offline),
                ft.Divider(height=1),
                ft.Text("Friend Events", size=14, weight=ft.FontWeight.BOLD),
                _scroll_table(self._events),
            ],
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    def reload(self) -> None:
        if not self._built:
            return
        self._gen += 1
        self.app.page.run_task(self._reload_async, self._gen)

    async def _reload_async(self, gen: int) -> None:
        try:
            filters = build_filter_kwargs(self.app.state)
            online, offline, events = await asyncio.to_thread(
                lambda: (
                    self.app.db.get_friends(is_online=1),
                    self.app.db.get_friends(is_online=0),
                    self.app.db.get_friend_events(
                        limit=100,
                        since=filters.get("since"),
                        until=filters.get("until"),
                    ),
                )
            )
        except Exception:
            logger.exception("FriendsView._reload_async failed")
            return
        if gen != self._gen:
            return
        self._apply_friends(self._online, online, online=True)
        self._apply_friends(self._offline, offline, online=False)
        self._apply_events(events)
        self.app.page.update()

    def _apply_friends(
        self,
        table: ft.DataTable,
        friends: list[dict],
        *,
        online: bool,
    ) -> None:
        data_rows: list[ft.DataRow] = []
        for f in friends:
            uin: int = f["uin"]
            name: str = f["playername"]
            last_seen: str = fmt_datetime(f.get("last_seen")) or str(f.get("last_seen", ""))[:19]
            data_rows.append(
                ft.DataRow(
                    on_select_change=lambda e, n=name: self._navigate_to_player(n),
                    data=str(uin),
                    cells=[
                        ft.DataCell(ft.Row([_make_dot(online), ft.Text(name)])),
                        ft.DataCell(ft.Text(str(uin))),
                        ft.DataCell(ft.Text(last_seen)),
                    ],
                )
            )
        table.rows = data_rows

    def _apply_events(self, events: list[dict]) -> None:
        data_rows: list[ft.DataRow] = []
        for ev in events:
            ts: str = str(ev.get("timestamp", ""))[:19]
            data_rows.append(
                ft.DataRow(
                    cells=[
                        ft.DataCell(ft.Text(ts)),
                        ft.DataCell(ft.Text(ev.get("playername", ""))),
                        ft.DataCell(ft.Text(str(ev.get("uin", "")))),
                        ft.DataCell(ft.Text(ev.get("event_type", ""))),
                    ]
                )
            )
        self._events.rows = data_rows

    def _navigate_to_player(self, playername: str) -> None:
        self.app.state.player = playername
        self.app.state.chat_type = 1
        self.app.goto("timeline")
        self.app.notify(f"Filtering to {playername}")
