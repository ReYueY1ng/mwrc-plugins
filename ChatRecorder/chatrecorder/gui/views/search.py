"""Search view — keyword search across chat messages."""

from __future__ import annotations

import asyncio
from typing import Any

import flet as ft
from loguru import logger

from ..state import build_filter_kwargs
from ..types import BaseView
from . import format_message_line

_PAGE = 200


class SearchView(BaseView):
    """Search messages by keyword with active filter support."""

    def __init__(self, app: Any) -> None:
        super().__init__(app)
        self._input: ft.TextField = ft.TextField(
            label="Search messages...",
            height=44,
            on_submit=self._on_submit,
        )
        self._count: ft.Text = ft.Text("")
        self._list: ft.ListView = ft.ListView(controls=[], expand=True)
        self._load_more: ft.OutlinedButton = ft.OutlinedButton(
            content="Load more",
            on_click=self._on_load_more,
        )
        self._last_keyword: str = ""
        self._gen: int = 0
        self._offset: int = 0
        self._total: int = 0
        self._loading: bool = False

    def build(self) -> ft.Control:
        return ft.Column(
            controls=[
                self._input,
                self._count,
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

    def _on_submit(self, _: Any) -> None:
        keyword = (self._input.value or "").strip()
        if not keyword:
            return
        self._last_keyword = keyword
        self._run_search(keyword)

    def _run_search(self, keyword: str) -> None:
        self._gen += 1
        self._offset = 0
        self._loading = True
        self._load_more.visible = False
        self.app.page.run_task(self._load_page, self._gen, keyword, 0)

    def _on_load_more(self, _: Any) -> None:
        if self._loading or not self._last_keyword:
            return
        self._loading = True
        self._load_more.visible = False
        self.app.page.run_task(self._load_page, self._gen, self._last_keyword, self._offset)

    async def _load_page(self, gen: int, keyword: str, offset: int) -> None:
        try:
            filters = build_filter_kwargs(self.app.state)
            results, total = await asyncio.to_thread(
                lambda: (
                    self.app.db.search(keyword, limit=_PAGE, offset=offset, **filters),
                    self.app.db.search_count(keyword, **filters),
                )
            )
        except Exception:
            logger.exception("SearchView._load_page failed")
            if gen == self._gen:
                self._loading = False
                if offset == 0:
                    self._count.value = "(search error)"
                    self._list.controls = []
                    self.app.page.update()
            return
        if gen != self._gen:
            return
        rows = [self._make_row(m) for m in results]
        if offset == 0:
            self._list.controls = rows or [ft.Text("(no results)", italic=True)]
            self._count.value = f"{total} results for '{keyword}'"
        else:
            self._list.controls += rows
        self._offset = offset + len(results)
        self._total = total
        self._loading = False
        self._load_more.visible = self._offset < self._total
        self.app.page.update()

    def _make_row(self, msg: dict[str, Any]) -> ft.Control:
        color, line = format_message_line(msg)
        return ft.ListTile(
            leading=ft.Container(width=8, height=8, border_radius=4, bgcolor=color),
            # selectable text swallows clicks; keep the whole tile clickable
            title=ft.Text(line, size=13),
            on_click=lambda e, m=msg: self.app.open_detail(m),
        )

    def reload(self) -> None:
        if not self._last_keyword:
            return
        self._run_search(self._last_keyword)
