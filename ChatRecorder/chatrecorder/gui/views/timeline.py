"""Timeline view — chronological message list with filters."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import flet as ft
from loguru import logger

from ..state import build_filter_kwargs
from ..types import BaseView
from . import format_message_line

if TYPE_CHECKING:
    from ..app import AppController

_PAGE = 500


class TimelineView(BaseView):
    """Displays messages in chronological order, oldest → newest."""

    def __init__(self, app: AppController) -> None:
        super().__init__(app)
        self._list: ft.ListView = ft.ListView(controls=[], expand=True)
        self._header: ft.Text = ft.Text("")
        self._load_more: ft.OutlinedButton = ft.OutlinedButton(
            content="Load more",
            on_click=self._on_load_more,
        )
        self._gen: int = 0
        self._offset: int = 0
        self._loading: bool = False

    def build(self) -> ft.Control:
        return ft.Column(
            controls=[
                self._header,
                ft.Divider(height=1),
                self._list,
                ft.Container(
                    content=self._load_more,
                    alignment=ft.Alignment.CENTER,
                    visible=False,
                ),
            ],
            expand=True,
        )

    def reload(self) -> None:
        self._gen += 1
        self._offset = 0
        self._loading = True
        self._load_more.visible = False
        self.app.page.run_task(self._load_page, self._gen, 0)

    def _on_load_more(self, _: Any) -> None:
        if self._loading:
            return
        self._loading = True
        self._load_more.visible = False
        self.app.page.run_task(self._load_page, self._gen, self._offset)

    async def _load_page(self, gen: int, offset: int) -> None:
        try:
            res = await asyncio.to_thread(
                lambda: self.app.db.get_history(
                    limit=_PAGE,
                    offset=offset,
                    reverse=True,
                    **build_filter_kwargs(self.app.state),
                )
            )
        except Exception:
            logger.exception("TimelineView._load_page failed")
            if gen == self._gen:
                self._loading = False
                if offset == 0:
                    self._header.value = "(load error)"
                    self._list.controls = []
                    self.app.page.update()
            return
        if gen != self._gen:
            return
        total: int = res["total"]
        messages: list[dict[str, Any]] = res["messages"]
        rows = [self._make_row(m) for m in messages]
        if offset == 0:
            self._list.controls = rows or [ft.Text("(no messages)", italic=True)]
            self._header.value = f"{total} messages"
        else:
            self._list.controls += rows
        self._offset = offset + len(messages)
        self._loading = False
        self._load_more.visible = self._offset < total
        self.app.page.update()

    def _make_row(self, msg: dict[str, Any]) -> ft.Control:
        color, line = format_message_line(msg)
        return ft.ListTile(
            leading=ft.Container(width=8, height=8, border_radius=4, bgcolor=color),
            # selectable text swallows clicks; keep the whole tile clickable
            title=ft.Text(line, size=13),
            on_click=lambda e, m=msg: self.app.open_detail(m),
        )
