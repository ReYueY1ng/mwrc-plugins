"""Stats view — keyword trend, top players, messages per hour, rooms, heatmap."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import flet as ft
from loguru import logger

from ..state import build_filter_kwargs
from ..types import BaseView
from . import bar_chart_text, fmt_datetime

if TYPE_CHECKING:
    from ..app import AppController

_HDR_STYLE: ft.TextStyle = ft.TextStyle(size=12, weight=ft.FontWeight.BOLD)

_WEEKDAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


class StatsView(BaseView):
    """Aggregate statistics dashboard."""

    def __init__(self, app: AppController) -> None:
        super().__init__(app)
        self._trend_input: ft.TextField = ft.TextField(
            label="Keyword trend...",
            width=300,
            on_submit=self._on_trend,
        )
        self._trend_col: ft.Column = ft.Column(spacing=2)
        self._players_table: ft.DataTable = self._make_table(
            ["Count", "Player", "UIN"],
        )
        self._time_table: ft.DataTable = self._make_table(
            ["Period", "Count", "Bar"],
        )
        self._rooms_table: ft.DataTable = self._make_table(
            ["Room ID", "Name", "Messages"],
        )
        self._heatmap_table: ft.DataTable = self._make_table(
            ["Weekday", "Hour", "Count"],
        )
        self._heatmap_grid: ft.Column = ft.Column(spacing=1)
        self._built: bool = False
        self._gen: int = 0

    @staticmethod
    def _make_table(headers: list[str]) -> ft.DataTable:
        return ft.DataTable(
            columns=[ft.DataColumn(label=ft.Text(h, size=12)) for h in headers],
            rows=[],
            expand=True,
            heading_row_color=ft.Colors.with_opacity(0.1, ft.Colors.ON_SURFACE),
            heading_text_style=_HDR_STYLE,
        )

    @staticmethod
    def _scroll_table(table: ft.DataTable) -> ft.Container:
        return ft.Container(
            expand=True,
            content=ft.Column([table], scroll=ft.ScrollMode.AUTO),
        )

    def build(self) -> ft.Control:
        self._built = True
        return ft.Column(
            controls=[
                ft.Text("Keyword Trend", size=14, weight=ft.FontWeight.BOLD),
                self._trend_input,
                self._trend_col,
                ft.Divider(height=1),
                ft.Text("Top Players", size=14, weight=ft.FontWeight.BOLD),
                self._scroll_table(self._players_table),
                ft.Divider(height=1),
                ft.Text("Messages per Hour", size=14, weight=ft.FontWeight.BOLD),
                self._scroll_table(self._time_table),
                ft.Divider(height=1),
                ft.Text("Rooms", size=14, weight=ft.FontWeight.BOLD),
                self._scroll_table(self._rooms_table),
                ft.Divider(height=1),
                ft.Text("Activity Heatmap (weekday x hour)", size=14, weight=ft.FontWeight.BOLD),
                self._heatmap_grid,
                self._scroll_table(self._heatmap_table),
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
            players, time_stats, rooms, heatmap = await asyncio.to_thread(
                lambda: (
                    self.app.db.get_top_players(limit=20, **filters),
                    self.app.db.get_time_stats(interval="hour", **filters)[-24:],
                    self.app.db.get_rooms()[:10],
                    self.app.db.get_activity_heatmap(**filters),
                )
            )
        except Exception:
            logger.exception("StatsView._reload_async failed")
            return
        if gen != self._gen:
            return
        self._apply_players(players)
        self._apply_time(time_stats)
        self._apply_rooms(rooms)
        self._apply_heatmap(heatmap)
        self.app.page.update()

    def _apply_players(self, players: list[dict]) -> None:
        data_rows: list[ft.DataRow] = []
        for p in players:
            uin: int = p["uin"]
            if uin == 0:
                continue
            data_rows.append(
                ft.DataRow(
                    on_select_change=lambda e, u=uin: self.app.open_player(u),
                    cells=[
                        ft.DataCell(ft.Text(str(p["msg_count"]))),
                        ft.DataCell(ft.Text(p["playername"])),
                        ft.DataCell(ft.Text(str(uin))),
                    ],
                )
            )
        self._players_table.rows = data_rows

    def _apply_time(self, time_stats: list[dict]) -> None:
        if not time_stats:
            self._time_table.rows = []
            return
        max_count: int = max(s["msg_count"] for s in time_stats) or 1
        data_rows: list[ft.DataRow] = []
        for s in time_stats:
            bar: str = bar_chart_text(s["msg_count"], max_count, 20)
            period: str = fmt_datetime(s["period"]) or str(s["period"])
            data_rows.append(
                ft.DataRow(
                    cells=[
                        ft.DataCell(ft.Text(period, size=12)),
                        ft.DataCell(ft.Text(str(s["msg_count"]), size=12)),
                        ft.DataCell(ft.Text(bar, size=12)),
                    ]
                )
            )
        self._time_table.rows = data_rows

    def _apply_rooms(self, rooms: list[dict]) -> None:
        data_rows: list[ft.DataRow] = []
        for r in rooms:
            data_rows.append(
                ft.DataRow(
                    cells=[
                        ft.DataCell(ft.Text(str(r["room_id"]))),
                        ft.DataCell(ft.Text(r["room_name"])),
                        ft.DataCell(ft.Text(str(r["msg_count"]))),
                    ]
                )
            )
        self._rooms_table.rows = data_rows

    def _apply_heatmap(self, heatmap: list[dict]) -> None:
        if not heatmap:
            self._heatmap_table.rows = []
            self._heatmap_grid.controls.clear()
            return

        sorted_hm = sorted(heatmap, key=lambda h: h["count"], reverse=True)
        data_rows: list[ft.DataRow] = []
        for entry in sorted_hm[:50]:
            wd = _WEEKDAY_NAMES[entry["weekday"] % 7]
            hr = entry["hour"]
            data_rows.append(
                ft.DataRow(
                    cells=[
                        ft.DataCell(ft.Text(wd, size=12)),
                        ft.DataCell(ft.Text(f"{hr:02d}:00", size=12)),
                        ft.DataCell(ft.Text(str(entry["count"]), size=12)),
                    ]
                )
            )
        self._heatmap_table.rows = data_rows

        grid: dict[tuple[int, int], int] = {}
        max_count = 1
        for entry in heatmap:
            key = (entry["weekday"] % 7, entry["hour"])
            grid[key] = entry["count"]
            if entry["count"] > max_count:
                max_count = entry["count"]

        self._heatmap_grid.controls.clear()
        for wd_idx in range(7):
            label = _WEEKDAY_NAMES[wd_idx]
            segments: list[str] = []
            for hr in range(24):
                cnt = grid.get((wd_idx, hr), 0)
                segments.append(bar_chart_text(cnt, max_count, 2))
            self._heatmap_grid.controls.append(
                ft.Text(
                    f"{label} {''.join(segments)}",
                    size=11,
                )
            )

    def _on_trend(self, _: Any) -> None:
        kw: str = (self._trend_input.value or "").strip()
        self._trend_col.controls.clear()
        if not kw:
            self._trend_col.update()
            return
        self._gen += 1
        gen: int = self._gen
        self.app.page.run_task(self._trend_async, gen, kw)

    async def _trend_async(self, gen: int, kw: str) -> None:
        try:
            filters = build_filter_kwargs(self.app.state)
            trend = await asyncio.to_thread(
                lambda: self.app.db.get_keyword_trend(kw, interval="day", **filters)[-30:]
            )
        except Exception:
            logger.exception("StatsView keyword trend failed")
            if gen != self._gen:
                return
            self._trend_col.controls.append(
                ft.Text(f"(no results for '{kw}')", italic=True),
            )
            self._trend_col.update()
            return
        if gen != self._gen:
            return
        if not trend:
            self._trend_col.controls.append(
                ft.Text(f"(no results for '{kw}')", italic=True),
            )
        else:
            max_count: int = max(t["msg_count"] for t in trend) or 1
            for t in trend:
                bar: str = bar_chart_text(t["msg_count"], max_count, 15)
                self._trend_col.controls.append(
                    ft.Text(
                        f"{t['period']}: {bar} {t['msg_count']}",
                        size=12,
                    ),
                )
        self._trend_col.update()
