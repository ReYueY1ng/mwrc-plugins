"""Realtime view — live message stream with polling and keyword watcher."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

import flet as ft
from loguru import logger

from ..state import build_filter_kwargs
from ..types import BaseView
from . import fmt_time

if TYPE_CHECKING:
    from ..app import AppController

_MAX_MSG = 60


def _trunc(s: str, limit: int = _MAX_MSG) -> str:
    return s[:limit] + "…" if len(s) > limit else s


class RealtimeView(BaseView):
    """Live chat log that polls for new messages (respects filters)."""

    def __init__(self, app: AppController) -> None:
        super().__init__(app)
        self._count: ft.Text = ft.Text("0 messages")
        self._log: ft.Column = ft.Column(
            scroll=ft.ScrollMode.AUTO,
            expand=True,
            spacing=2,
        )
        self._clear: ft.OutlinedButton = ft.OutlinedButton(
            content="Clear",
            on_click=self._on_clear,
        )
        self._since_ids: dict[str, int] = {}
        self._running: bool = False
        self._gen: int = 0
        self._filters: dict[str, Any] = {}
        self._db_lock: asyncio.Lock = asyncio.Lock()

        # Keyword watcher UI
        self._kw_input: ft.TextField = ft.TextField(
            hint_text="keyword",
            width=160,
            dense=True,
            on_submit=self._on_add_keyword,
        )
        self._kw_add: ft.OutlinedButton = ft.OutlinedButton(
            content="Add",
            on_click=self._on_add_keyword,
        )
        self._kw_chips: ft.Row = ft.Row(wrap=True, spacing=4)
        self._kw_enabled: ft.Checkbox = ft.Checkbox(
            label="Watch",
            value=app.state.watch_enabled,
            on_change=self._on_toggle_watch,
        )

    # ── Base interface ────────────────────────────────────────────

    def build(self) -> ft.Control:
        kw_row = ft.Row(
            controls=[
                self._kw_enabled,
                self._kw_input,
                self._kw_add,
                self._kw_chips,
            ],
            alignment=ft.MainAxisAlignment.START,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=6,
        )
        self._refresh_chips()
        header = ft.Row(
            controls=[self._count, self._clear],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )
        return ft.Column(
            controls=[kw_row, ft.Divider(height=1), header, ft.Divider(height=1), self._log],
            expand=True,
        )

    def reload(self) -> None:
        self._filters = build_filter_kwargs(self.app.state)
        self._reload_recent()

    def deactivate(self) -> None:
        self._running = False

    # ── Keyword editor ────────────────────────────────────────────

    def _refresh_chips(self) -> None:
        self._kw_chips.controls.clear()
        for kw in self.app.state.watch_keywords:
            chip = ft.Chip(
                label=ft.Text(kw, size=12),
                on_delete=lambda _, k=kw: self._remove_keyword(k),
            )
            self._kw_chips.controls.append(chip)

    def _on_add_keyword(self, _: Any) -> None:
        kw = (self._kw_input.value or "").strip()
        if not kw:
            return
        kws = self.app.state.watch_keywords
        if kw.lower() not in [k.lower() for k in kws]:
            kws.append(kw)
        self._kw_input.value = ""
        self._refresh_chips()
        self._kw_chips.update()
        self._kw_input.update()

    def _remove_keyword(self, kw: str) -> None:
        kws = self.app.state.watch_keywords
        self.app.state.watch_keywords = [k for k in kws if k.lower() != kw.lower()]
        self._refresh_chips()
        self._kw_chips.update()

    def _on_toggle_watch(self, _: Any) -> None:
        self.app.state.watch_enabled = bool(self._kw_enabled.value)

    def _matches_keyword(self, message: str) -> str | None:
        """Return the first matching keyword (original case) or None."""
        if not self.app.state.watch_enabled or not self.app.state.watch_keywords:
            return None
        msg_lower = message.lower()
        for kw in self.app.state.watch_keywords:
            if kw.lower() in msg_lower:
                return kw
        return None

    # ── Load recent messages ─────────────────────────────────────

    def _reload_recent(self) -> None:
        self._gen += 1
        self.app.page.run_task(self._load_recent, self._gen)

    async def _load_recent(self, gen: int) -> None:
        try:
            filters = build_filter_kwargs(self.app.state)
            async with self._db_lock:
                res = await asyncio.to_thread(
                    lambda: self.app.db.get_history(limit=50, reverse=True, **filters)
                )
        except Exception:
            logger.exception("RealtimeView._load_recent failed")
            return
        if gen != self._gen:
            return
        rows: list[dict[str, Any]] = res["messages"]
        max_id: int = 0
        self._log.controls = []
        for r in rows:
            rid: int = r.get("id", 0)
            if rid > max_id:
                max_id = rid
            self._log.controls.append(self._fmt_row(r))
        self._since_ids = {"messages": max_id}
        self._count.value = f"{len(self._log.controls)} messages"
        self._log.update()
        self._count.update()
        if not self._running:
            self._running = True
            self.app.page.run_task(self._poll_loop)

    # ── Poller ───────────────────────────────────────────────────

    async def _poll_loop(self) -> None:
        while self._running:
            try:
                async with self._db_lock:
                    new_rows: list[dict[str, Any]] = await asyncio.to_thread(
                        lambda: list(
                            self.app.db.stream_new(since_ids=self._since_ids, **self._filters)
                        )
                    )
                if new_rows:
                    for r in new_rows:
                        matched_kw = self._matches_keyword(str(r.get("message", "")))
                        if matched_kw:
                            player = r.get("playername", "?")
                            msg = _trunc(str(r.get("message", "")))
                            self.app.notify(f"⚡ {player}: {msg}")
                            self._log.controls.append(self._fmt_row(r, highlight=True))
                        else:
                            self._log.controls.append(self._fmt_row(r))
                        rid: int = r.get("id", 0)
                        if rid > self._since_ids.get("messages", 0):
                            self._since_ids["messages"] = rid
                    total = len(self._log.controls)
                    self._count.value = f"{total} messages"
                    self._log.update()
                    self._count.update()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("RealtimeView poller error")
            await asyncio.sleep(1)

    # ── Clear ────────────────────────────────────────────────────

    def _on_clear(self, _: Any) -> None:
        try:
            row = self.app.db.conn.execute(
                "SELECT COALESCE(MAX(id),0) AS mx FROM messages",
            ).fetchone()
            max_id: int = row["mx"] if row else 0
        except Exception:
            logger.exception("RealtimeView clear failed")
            max_id = self._since_ids.get("messages", 0)
        self._log.controls = []
        self._since_ids = {"messages": max_id}
        self._count.value = "0 messages"
        self._log.update()
        self._count.update()

    # ── Formatting ───────────────────────────────────────────────

    @staticmethod
    def _fmt_row(r: dict[str, Any], highlight: bool = False) -> ft.Control:
        ts = fmt_time(r.get("timestamp", ""))
        player = r.get("playername", "?")
        msg = r.get("message", "")
        direction = r.get("direction", "incoming")
        if direction == "outgoing":
            player = f"→ {player}"
        prefix = "⚡ " if highlight else ""
        text = ft.Text(f"{prefix}[{ts}] {player}: {msg}", size=13, selectable=True)
        if highlight:
            return ft.Container(
                content=text,
                bgcolor=ft.Colors.with_opacity(0.15, ft.Colors.AMBER),
                border_radius=4,
                padding=4,
            )
        return text
