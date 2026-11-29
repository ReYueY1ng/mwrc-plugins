"""Export chat log view — Material-3 Flet GUI."""

from __future__ import annotations

import asyncio
import contextlib
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

import flet as ft
from loguru import logger

from ..state import build_filter_kwargs
from ..types import BaseView

if TYPE_CHECKING:
    from ..app import AppController


class ExportView(BaseView):
    """Export filtered chat log to CSV or JSON."""

    def __init__(self, app: AppController) -> None:
        super().__init__(app)
        self._summary: ft.Text = ft.Text("")
        self._path: ft.TextField = ft.TextField(
            label="Output path",
            read_only=True,
            expand=True,
        )
        self._segments: ft.SegmentedButton = ft.SegmentedButton(
            segments=[
                ft.Segment(value="csv", label=ft.Text("CSV")),
                ft.Segment(value="json", label=ft.Text("JSON (enriched)")),
            ],
            selected=["csv"],
        )
        self._picker: ft.FilePicker | None = None

    # ── Base interface ────────────────────────────────────────────

    def build(self) -> ft.Control:
        if self._picker is None:
            # FilePicker is a Service control in Flet >=0.80: register it on
            # page.services. page.overlay renders an "Unknown control" error box.
            self._picker = ft.FilePicker()
            self.app.page.services = [*self.app.page.services, self._picker]
        self._segments.on_change = self._on_format_change

        choose_btn = ft.FilledTonalButton(
            content="Choose File",
            icon=ft.Icons.FOLDER_OPEN,
            on_click=self._on_choose,
            visible=not self.app.page.web,
        )
        export_btn = ft.FilledButton(
            content="Export",
            icon=ft.Icons.DOWNLOAD,
            on_click=self._on_export,
        )
        hint = ft.Text(
            "Web mode: click Export to download the filtered chat log.",
            size=12,
            italic=True,
            visible=self.app.page.web,
        )
        return ft.Column(
            controls=[
                ft.Text("Export Chat Log", size=20, weight=ft.FontWeight.BOLD),
                self._summary,
                ft.Row(
                    controls=[
                        ft.Text("Format:", weight=ft.FontWeight.W_500),
                        self._segments,
                    ],
                    alignment=ft.MainAxisAlignment.START,
                    spacing=8,
                ),
                ft.Row(
                    controls=[self._path, choose_btn],
                    alignment=ft.MainAxisAlignment.START,
                    spacing=8,
                    visible=not self.app.page.web,
                ),
                hint,
                export_btn,
            ],
            spacing=12,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    def reload(self) -> None:
        filters: dict[str, Any] = build_filter_kwargs(self.app.state)
        if filters:
            parts = [f"{k}={v}" for k, v in filters.items()]
            self._summary.value = "Active filters: " + ", ".join(parts)
        else:
            self._summary.value = "Active filters: None"

    # ── Format selector ──────────────────────────────────────────

    @property
    def _selected_fmt(self) -> str:
        sel: list[str] = self._segments.selected
        return sel[0] if sel else "csv"

    def _on_format_change(self, _: Any) -> None:
        path = self._path.value or ""
        if path:
            base, _, _ = path.rpartition(".")
            if base:
                self._path.value = f"{base}.{self._selected_fmt}"
                self._path.update()

    # ── File picker ──────────────────────────────────────────────

    def _on_choose(self, _: Any) -> None:
        if self._picker is None:
            return
        self.app.page.run_task(self._pick_save_path)

    async def _pick_save_path(self) -> None:
        if self._picker is None:
            return
        try:
            result = await self._picker.save_file(
                dialog_title="Save chat log",
                file_name=f"chatlog.{self._selected_fmt}",
                allowed_extensions=["csv", "json"],
            )
            if result:
                self._path.value = result
                self._path.update()
        except Exception:
            logger.exception("FilePicker.save_file failed")

    # ── Export ───────────────────────────────────────────────────

    def _on_export(self, _: Any) -> None:
        path = self._path.value or ""
        if not path and not self.app.page.web:
            self.app.notify("Choose a file first")
            return
        self.app.page.run_task(self._do_export, path)

    async def _do_export(self, path: str) -> None:
        filters: dict[str, Any] = build_filter_kwargs(self.app.state)
        fmt = self._selected_fmt
        try:
            if self.app.page.web:
                count = await self._export_web(fmt, filters)
            else:
                count = await asyncio.to_thread(lambda: self._export_desktop(path, fmt, filters))
            label = "JSON (enriched: metadata + messages)" if fmt == "json" else "CSV"
            self.app.notify(f"Exported {count} messages ({label})")
        except Exception:
            logger.exception("Export failed")
            self.app.notify("Export error — check logs")

    def _export_desktop(self, path: str, fmt: str, filters: dict[str, Any]) -> int:
        if fmt == "csv":
            return self.app.db.export_csv(path, **filters)
        return self.app.db.export_json(path, **filters)

    async def _export_web(self, fmt: str, filters: dict[str, Any]) -> int:
        """Web export: write to a temp file, then trigger a browser download."""
        with tempfile.NamedTemporaryFile(suffix=f".{fmt}", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            if fmt == "csv":
                count = await asyncio.to_thread(lambda: self.app.db.export_csv(tmp_path, **filters))
            else:
                count = await asyncio.to_thread(
                    lambda: self.app.db.export_json(tmp_path, **filters)
                )
            if self._picker is not None:
                data = await asyncio.to_thread(Path(tmp_path).read_bytes)
                await self._picker.save_file(
                    file_name=f"chatlog.{fmt}",
                    src_bytes=data,
                )
            return count
        finally:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
