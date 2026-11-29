"""Relationships view — player-to-player private-chat pair statistics."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import flet as ft
from loguru import logger

from ..state import build_filter_kwargs
from ..types import BaseView

if TYPE_CHECKING:
    from ..app import AppController

_HDR_STYLE: ft.TextStyle = ft.TextStyle(size=12, weight=ft.FontWeight.BOLD)

_PAGE = 200


def _make_table() -> ft.DataTable:
    return ft.DataTable(
        columns=[
            ft.DataColumn(label=ft.Text("Player A", size=12)),
            ft.DataColumn(label=ft.Text("UIN A", size=12)),
            ft.DataColumn(label=ft.Text("Player B", size=12)),
            ft.DataColumn(label=ft.Text("UIN B", size=12)),
            ft.DataColumn(label=ft.Text("Messages", size=12), numeric=True),
        ],
        rows=[],
        expand=True,
        heading_row_color=ft.Colors.with_opacity(0.1, ft.Colors.ON_SURFACE),
        heading_text_style=_HDR_STYLE,
    )


class RelationshipsView(BaseView):
    """Displays private-chat pair statistics (player relationship network)."""

    def __init__(self, app: AppController) -> None:
        super().__init__(app)
        self._table: ft.DataTable = _make_table()
        self._header: ft.Text = ft.Text("")
        self._load_more: ft.OutlinedButton = ft.OutlinedButton(
            content="Load more",
            on_click=self._on_load_more,
        )
        self._gen: int = 0
        self._offset: int = 0
        self._loading: bool = False
        self._built: bool = False

    def build(self) -> ft.Control:
        self._built = True
        scrollable = ft.Container(
            expand=True,
            content=ft.Column([self._table], scroll=ft.ScrollMode.AUTO),
        )
        return ft.Column(
            controls=[
                self._header,
                ft.Divider(height=1),
                scrollable,
                ft.Container(
                    content=self._load_more,
                    alignment=ft.Alignment.CENTER,
                    visible=False,
                ),
            ],
            expand=True,
        )

    def reload(self) -> None:
        if not self._built:
            return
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
        filters = build_filter_kwargs(self.app.state)
        since: str | None = filters.get("since")
        until: str | None = filters.get("until")

        try:
            pairs: list[dict[str, Any]] = await asyncio.to_thread(
                lambda: self.app.db.get_relationship_pairs(
                    since=since,
                    until=until,
                    limit=_PAGE,
                )
            )
        except AttributeError:
            # get_relationship_pairs not yet implemented by the DB agent.
            logger.warning("RelationshipsView: get_relationship_pairs not available yet")
            if gen == self._gen:
                self._header.value = "Relationship data not available yet"
                self._table.rows = []
                self._loading = False
                self.app.page.update()
            return
        except Exception:
            logger.exception("RelationshipsView._load_page failed")
            if gen == self._gen:
                self._header.value = "(load error)"
                self._table.rows = []
                self._loading = False
                self.app.page.update()
            return

        if gen != self._gen:
            return

        self._header.value = f"{len(pairs)} relationship pairs"

        rows: list[ft.DataRow] = []
        for pair in pairs:
            pa: dict[str, Any] = pair.get("player_a", {})
            pb: dict[str, Any] = pair.get("player_b", {})
            count: int = pair.get("count", 0)
            uin_a: int = pa.get("uin", 0)
            uin_b: int = pb.get("uin", 0)
            rows.append(
                ft.DataRow(
                    on_select_change=lambda e, u=uin_b: self.app.open_player(u) if u else None,
                    cells=[
                        ft.DataCell(ft.Text(pa.get("playername", "?"))),
                        ft.DataCell(ft.Text(str(uin_a))),
                        ft.DataCell(ft.Text(pb.get("playername", "?"))),
                        ft.DataCell(ft.Text(str(uin_b))),
                        ft.DataCell(ft.Text(str(count))),
                    ],
                )
            )

        if offset == 0:
            self._table.rows = rows or [
                ft.DataRow(
                    cells=[
                        ft.DataCell(
                            ft.Text(
                                "(no relationship data — check filters or DB state)",
                                italic=True,
                            )
                        ),
                        ft.DataCell(ft.Text("")),
                        ft.DataCell(ft.Text("")),
                        ft.DataCell(ft.Text("")),
                        ft.DataCell(ft.Text("")),
                    ]
                )
            ]
        else:
            self._table.rows += rows

        # The current API returns all results in one batch (no offset param),
        # so "Load more" is hidden after the first page.
        self._offset = offset + len(pairs)
        self._loading = False
        self._load_more.visible = False  # no server-side offset yet
        self.app.page.update()
