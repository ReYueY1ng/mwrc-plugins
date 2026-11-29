"""Events view — read-only room event log."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import flet as ft
from loguru import logger

from ..types import BaseView
from . import fmt_datetime

if TYPE_CHECKING:
    from ..app import AppController

_SHOWN = 200


class EventsView(BaseView):
    """DataTable displaying room_events (read-only, no selection)."""

    def __init__(self, app: AppController) -> None:
        super().__init__(app)
        self._count: ft.Text = ft.Text("", size=12, italic=True)
        self._table: ft.DataTable | None = None
        self._empty: ft.Text = ft.Text("(no events)", italic=True, visible=False)
        self._gen: int = 0

    def build(self) -> ft.Control:
        self._table = ft.DataTable(
            columns=[
                ft.DataColumn(label=ft.Text("Timestamp")),
                ft.DataColumn(label=ft.Text("Room")),
                ft.DataColumn(label=ft.Text("Event")),
                ft.DataColumn(label=ft.Text("Session ID")),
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
            room_id = self.app.state.room_id
            session_id = self.app.state.session_id
            events = await asyncio.to_thread(
                lambda: self.app.db.get_events(
                    room_id=room_id if isinstance(room_id, int) else None,
                    session_id=session_id if isinstance(session_id, int) else None,
                )
            )
        except Exception:
            logger.exception("EventsView._reload_async failed")
            return
        if gen != self._gen or self._table is None:
            return
        total: int = len(events)
        rows = [self._make_row(e) for e in events[:_SHOWN]]
        self._table.rows = rows
        self._empty.visible = not rows
        self._count.value = (
            f"{total} events" if total <= _SHOWN else f"Showing {_SHOWN} of {total} events"
        )
        self.app.page.update()

    def _make_row(self, e: dict) -> ft.DataRow:
        ts: str = fmt_datetime(e.get("timestamp")) or (e.get("timestamp") or "")[:19]
        room: str = e.get("room_name") or f"Room {e.get('room_id', 0)}"
        return ft.DataRow(
            cells=[
                ft.DataCell(ft.Text(ts)),
                ft.DataCell(ft.Text(room)),
                ft.DataCell(ft.Text(e.get("event_type", ""))),
                ft.DataCell(ft.Text(str(e.get("session_id", 0)))),
            ],
        )
