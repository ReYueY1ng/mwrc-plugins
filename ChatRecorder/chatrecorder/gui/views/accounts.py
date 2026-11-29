"""Accounts view — cross-account unified timeline across all per-user DBs."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Any

import flet as ft
from loguru import logger

from ..connection import close_all, open_all_readonly
from ..state import build_filter_kwargs
from ..types import BaseView
from . import format_message_line

if TYPE_CHECKING:
    from ..app import AppController
    from ..db import ChatDB

_PAGE = 50  # per-DB page size

# Resolve plugin dir once at module level (accounts.py lives in gui_views/).
_PLUGIN_DIR: str = str(Path(__file__).parent.parent)


class AccountsView(BaseView):
    """Unified timeline merging messages from every per-user database."""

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
        self._dbs: list[tuple[int, str, ChatDB]] = []

    # ── Lifecycle ──────────────────────────────────────────────────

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
        # Close previous connections before opening new ones.
        self._close_dbs()
        self._gen += 1
        self._offset = 0
        self._loading = True
        self._load_more.visible = False
        self.app.page.run_task(self._load_page, self._gen, 0)

    def deactivate(self) -> None:
        """Clean up open DB connections when the view is hidden / app exits."""
        self._close_dbs()

    # ── Internal helpers ───────────────────────────────────────────

    def _close_dbs(self) -> None:
        if self._dbs:
            close_all(self._dbs)
            self._dbs = []

    def _on_load_more(self, _: Any) -> None:
        if self._loading:
            return
        self._loading = True
        self._load_more.visible = False
        self.app.page.run_task(self._load_page, self._gen, self._offset)

    async def _load_page(self, gen: int, offset: int) -> None:
        plugin_dir = getattr(self.app, "plugin_dir", _PLUGIN_DIR)

        # Open DB connections on first page load of this cycle.
        if offset == 0 or not self._dbs:
            self._dbs = await asyncio.to_thread(open_all_readonly, plugin_dir)

        dbs = self._dbs
        if not dbs:
            if gen == self._gen:
                self._header.value = "No accounts found"
                self._list.controls = [
                    ft.Text(
                        "No per-user databases found. Log in to Mini World first.",
                        italic=True,
                    )
                ]
                self._loading = False
                self.app.page.update()
            return

        filters = build_filter_kwargs(self.app.state)

        # Fetch one page per DB in parallel threads.
        def _fetch_all() -> list[tuple[int, list[dict[str, Any]], int]]:
            """Return [(uin, messages, total), ...] per account."""
            results: list[tuple[int, list[dict[str, Any]], int]] = []
            for uin, _path, db in dbs:
                try:
                    res = db.get_history(
                        limit=_PAGE,
                        offset=offset,
                        reverse=True,
                        **filters,
                    )
                    results.append((uin, res["messages"], res["total"]))
                except Exception:
                    logger.exception("AccountsView: failed to load uin={}", uin)
                    results.append((uin, [], 0))
            return results

        try:
            per_account = await asyncio.to_thread(_fetch_all)
        except Exception:
            logger.exception("AccountsView._load_page failed")
            if gen == self._gen:
                self._loading = False
                if offset == 0:
                    self._header.value = "(load error)"
                    self._list.controls = []
                    self.app.page.update()
            return

        if gen != self._gen:
            return

        # Build header with per-account counts.
        total_all = sum(t for _, _, t in per_account)
        count_parts = [f"UIN {u}: {t}" for u, _, t in per_account if t > 0]
        self._header.value = f"{total_all} messages across {len(dbs)} accounts" + (
            f"  ({', '.join(count_parts)})" if count_parts else ""
        )

        # Merge messages from all DBs and sort by timestamp descending.
        merged: list[tuple[str, dict[str, Any]]] = []
        for uin, msgs, _total in per_account:
            for m in msgs:
                merged.append((str(uin), m))

        def _ts_key(item: tuple[str, dict[str, Any]]) -> str:
            return str(item[1].get("timestamp", ""))

        merged.sort(key=_ts_key, reverse=True)

        rows: list[ft.Control] = []
        for uin_str, msg in merged:
            rows.append(self._make_row(uin_str, msg))

        if offset == 0:
            self._list.controls = rows or [ft.Text("(no messages)", italic=True)]
        else:
            self._list.controls += rows

        # Determine if there's more to load (any DB returned a full page).
        any_has_more = any(len(msgs) >= _PAGE for _, msgs, _ in per_account)
        self._offset = offset + _PAGE
        self._loading = False
        self._load_more.visible = any_has_more
        self.app.page.update()

    def _make_row(self, uin_str: str, msg: dict[str, Any]) -> ft.Control:
        color, line = format_message_line(msg)
        # Prefix the account UIN so the user knows which DB the message is from.
        label = f"[Acct {uin_str}] {line}"
        return ft.ListTile(
            leading=ft.Container(width=8, height=8, border_radius=4, bgcolor=color),
            title=ft.Text(label, size=13),
            on_click=lambda e, m=msg: self.app.open_detail(m),
        )
