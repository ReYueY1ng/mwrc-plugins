"""Bookmarks view — saved message bookmarks."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import flet as ft
from loguru import logger

from ..state import CHAT_TYPE_NAMES
from ..types import BaseView
from . import fmt_datetime

if TYPE_CHECKING:
    from ..app import AppController

_SHOWN = 200
# bookmark.message_type (string) → messages.chat_type (int)
_MSG_TYPE_TO_CT: dict[str, int] = {"room": 0, "friend": 1, "team": 3}


class BookmarksView(BaseView):
    """DataTable showing bookmarked messages, clickable for details."""

    def __init__(self, app: AppController) -> None:
        super().__init__(app)
        self._table: ft.DataTable | None = None
        self._count: ft.Text = ft.Text("")
        self._empty: ft.Text = ft.Text("(no bookmarks)", italic=True, visible=False)
        self._gen: int = 0

    def build(self) -> ft.Control:
        self._table = ft.DataTable(
            columns=[
                ft.DataColumn(label=ft.Text("Timestamp")),
                ft.DataColumn(label=ft.Text("Player")),
                ft.DataColumn(label=ft.Text("Message")),
            ],
            border=ft.border.Border(
                left=ft.BorderSide(1, ft.Colors.OUTLINE),
                top=ft.BorderSide(1, ft.Colors.OUTLINE),
                right=ft.BorderSide(1, ft.Colors.OUTLINE),
                bottom=ft.BorderSide(1, ft.Colors.OUTLINE),
            ),
            border_radius=8,
            expand=True,
            horizontal_lines=ft.BorderSide(1, ft.Colors.OUTLINE_VARIANT),
            column_spacing=12,
        )
        return ft.Column(
            controls=[self._count, self._table, self._empty],
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    def reload(self) -> None:
        if self._table is None:
            return
        self._gen += 1
        self.app.page.run_task(self._reload_async, self._gen)

    async def _reload_async(self, gen: int) -> None:
        try:
            bms, total = await asyncio.to_thread(self._query)
        except Exception:
            logger.exception("BookmarksView._reload_async failed")
            return
        if gen != self._gen or self._table is None:
            return
        shown: list[dict] = bms[:_SHOWN]
        rows = [self._make_row(b) for b in shown]
        self._table.rows = rows
        self._empty.visible = not rows
        self._count.value = (
            f"{total} bookmarks" if total <= _SHOWN else f"Showing {_SHOWN} of {total} bookmarks"
        )
        self.app.page.update()

    def _query(self) -> tuple[list[dict], int]:
        bms: list[dict] = self.app.db.get_bookmarks(limit=100000)
        total: int = len(bms)
        s = self.app.state
        if s.player:
            bms = [b for b in bms if b.get("playername") == s.player]
        if s.chat_type is not None:
            mtype = CHAT_TYPE_NAMES.get(s.chat_type)
            if mtype:
                bms = [b for b in bms if b.get("message_type") == mtype]
        return bms, total

    def _make_row(self, b: dict) -> ft.DataRow:
        ts: str = fmt_datetime(b.get("timestamp")) or "??:??:??"
        player: str = b.get("playername") or "?"
        msg: str = b.get("message", "")
        if len(msg) > 80:
            msg = msg[:77] + "..."
        mtype = b.get("message_type")
        ct = _MSG_TYPE_TO_CT.get(mtype, 0) if isinstance(mtype, str) else 0
        return ft.DataRow(
            on_select_change=lambda _, bm=b: self._open_bookmark(bm, ct),
            cells=[
                ft.DataCell(ft.Text(ts)),
                ft.DataCell(ft.Text(player)),
                ft.DataCell(ft.Text(msg)),
            ],
        )

    def _open_bookmark(self, b: dict, chat_type: int) -> None:
        msg = {
            "id": b.get("message_id"),
            "message_type": b.get("message_type"),
            "session_type": b.get("message_type"),
            "timestamp": b.get("timestamp"),
            "playername": b.get("playername"),
            "message": b.get("message"),
            "chat_type": chat_type,
        }
        self.app.open_detail(msg)
