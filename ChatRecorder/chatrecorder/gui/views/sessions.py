"""Sessions view — browse room/team sessions with stats."""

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


class SessionsView(BaseView):
    """DataTable listing sessions with message/player counts."""

    def __init__(self, app: AppController) -> None:
        super().__init__(app)
        self._count: ft.Text = ft.Text("", size=12, italic=True)
        self._table: ft.DataTable | None = None
        self._empty: ft.Text = ft.Text("(no sessions)", italic=True, visible=False)
        self._gen: int = 0

    def build(self) -> ft.Control:
        self._table = ft.DataTable(
            columns=[
                ft.DataColumn(label=ft.Text("ID")),
                ft.DataColumn(label=ft.Text("Type")),
                ft.DataColumn(label=ft.Text("Room/Team")),
                ft.DataColumn(label=ft.Text("Start")),
                ft.DataColumn(label=ft.Text("End")),
                ft.DataColumn(label=ft.Text("Status")),
                ft.DataColumn(label=ft.Text("Messages")),
                ft.DataColumn(label=ft.Text("Players")),
                ft.DataColumn(label=ft.Text("Actions")),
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
            sessions = await asyncio.to_thread(
                lambda: self.app.db.get_sessions_with_stats(
                    session_type=self.app.state.session_type,
                    room_id=room_id if isinstance(room_id, int) else None,
                )
            )
        except Exception:
            logger.exception("SessionsView._reload_async failed")
            return
        if gen != self._gen or self._table is None:
            return
        total: int = len(sessions)
        rows = [self._make_row(s) for s in sessions[:_SHOWN]]
        self._table.rows = rows
        self._empty.visible = not rows
        self._count.value = (
            f"{total} sessions" if total <= _SHOWN else f"Showing {_SHOWN} of {total} sessions"
        )
        self.app.page.update()

    def _make_row(self, s: dict) -> ft.DataRow:
        sid: int = s["id"]
        stype: str = s["session_type"]
        if s.get("team_id"):
            room_team = f"Team #{s['team_id']}"
        else:
            room_team = f"Room {s['room_id']} ({s.get('room_name') or '?'})"
        start: str = fmt_datetime(s["start_time"]) or (s["start_time"] or "")[:19]
        end: str = fmt_datetime(s["end_time"]) if s.get("end_time") else "active"
        status: str = s.get("status") or "?"
        return ft.DataRow(
            on_select_change=lambda _, sid=sid, stype=stype: self._jump_to_session(sid, stype),
            cells=[
                ft.DataCell(ft.Text(str(sid))),
                ft.DataCell(ft.Text(stype)),
                ft.DataCell(ft.Text(room_team)),
                ft.DataCell(ft.Text(start)),
                ft.DataCell(ft.Text(end)),
                ft.DataCell(ft.Text(status)),
                ft.DataCell(ft.Text(str(s["msg_count"]))),
                ft.DataCell(ft.Text(str(s["unique_players"]))),
                ft.DataCell(self._summary_button(sid, stype)),
            ],
        )

    def _summary_button(self, session_id: int, session_type: str) -> ft.OutlinedButton:
        return ft.OutlinedButton(
            content=ft.Text("Summary", size=11),
            on_click=lambda _, sid=session_id, stype=session_type: self.app._try_modal(
                "show_session_summary_modal", sid, stype
            ),
            height=30,
        )

    def _jump_to_session(self, session_id: int, session_type: str) -> None:
        self.app.state.session_id = session_id
        self.app.state.session_type = session_type
        self.app.sync_filter_controls()
        self.app.goto("timeline")
        self.app.notify(f"Showing session #{session_id} ({session_type})")
