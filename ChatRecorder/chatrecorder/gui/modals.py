"""All modal dialogs for the ChatRecorder Flet GUI."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

import flet as ft
from loguru import logger

from .state import CHAT_TYPE_NAMES, list_presets, load_preset, save_preset
from .theme import get_chat_color
from .views import bar_chart_text, fmt_datetime, fmt_time

if TYPE_CHECKING:
    from .app import AppController

_MAX_MS = 60  # truncation limit for message preview


def _trunc(s: str, limit: int = _MAX_MS) -> str:
    return s[:limit] + "…" if len(s) > limit else s


def _row(label: str, value: object) -> ft.Text:
    return ft.Text(f"{label}: {value}" if value is not None else f"{label}: —")


def _close_dialog(dlg: ft.AlertDialog) -> None:
    dlg.open = False
    dlg.update()


# ── 1. Detail modal ────────────────────────────────────────────────


def show_detail_modal(app: AppController, msg: dict[str, Any]) -> None:
    """Show message detail with surrounding context."""
    try:
        mtype: str = msg.get("message_type") or msg.get("session_type") or "room"
        ctx = app.db.get_context_messages(
            msg["id"],
            mtype,
            before=5,
            after=5,
        )
        controls: list[ft.Control] = []

        # Context section
        before = ctx.get("before", [])
        after = ctx.get("after", [])
        target = ctx.get("target")
        has_ctx = before or after or target

        for m in before:
            controls.append(
                ft.Text(
                    f"  {fmt_time(m['timestamp'])} {m['playername']}: {_trunc(m['message'])}",
                    size=12,
                    color=ft.Colors.with_opacity(0.7, ft.Colors.ON_SURFACE),
                )
            )
        if target:
            ct = target.get("chat_type", 0)
            controls.append(
                ft.Text(
                    f"→ {fmt_time(target['timestamp'])} {target['playername']}: "
                    f"{_trunc(target['message'])} ←",
                    size=13,
                    weight=ft.FontWeight.BOLD,
                    color=get_chat_color(ct),
                )
            )
        for m in after:
            controls.append(
                ft.Text(
                    f"  {fmt_time(m['timestamp'])} {m['playername']}: {_trunc(m['message'])}",
                    size=12,
                    color=ft.Colors.with_opacity(0.7, ft.Colors.ON_SURFACE),
                )
            )
        if not has_ctx:
            controls.append(
                ft.Text(
                    "(no context)",
                    italic=True,
                    color=ft.Colors.with_opacity(0.5, ft.Colors.ON_SURFACE),
                )
            )

        controls.append(ft.Divider(height=1))

        # Field rows
        fields = [
            ("ID", msg.get("id")),
            ("Timestamp", fmt_datetime(msg.get("timestamp", ""))),
            ("Player", msg.get("playername")),
            ("UIN", msg.get("uin")),
            ("Message", _trunc(str(msg.get("message", "")), 200)),
            ("Chat Type", CHAT_TYPE_NAMES.get(msg.get("chat_type", 0), "?")),
            ("Chat Channel", msg.get("chat_channel")),
            ("Msg Type", msg.get("msgtype")),
            ("Room ID", msg.get("room_id")),
            ("Room Name", msg.get("room_name")),
            ("Host UIN", msg.get("host_uin")),
            ("Session ID", msg.get("session_id")),
            ("Session Type", msg.get("session_type")),
            ("Direction", msg.get("direction")),
            ("Dest UIN", msg.get("des_uin")),
        ]
        for label, value in fields:
            controls.append(_row(label, value))

        bookmarked = app.is_bookmarked(msg)

        def _on_bookmark(_: Any) -> None:
            app.toggle_bookmark(msg)
            _close_dialog(dlg)

        dlg = ft.AlertDialog(
            title=ft.Text("Message Detail"),
            content=ft.Container(
                content=ft.Column(controls=controls, scroll=ft.ScrollMode.AUTO, width=520),
            ),
            actions=[
                ft.TextButton(
                    "Unbookmark" if bookmarked else "Bookmark",
                    on_click=_on_bookmark,
                ),
                ft.TextButton("Close", on_click=lambda _: _close_dialog(dlg)),
            ],
        )
        app.page.overlay.append(dlg)
        dlg.open = True
        app.page.update()
    except Exception:
        logger.exception("show_detail_modal failed")


# ── 2. Player modal ───────────────────────────────────────────────


def show_player_modal(app: AppController, uin: int) -> None:
    """Show player profile with stats."""
    try:
        d = app.db.get_player_detail(uin)
        controls: list[ft.Control] = []

        if not d or not d.get("total_messages"):
            controls.append(ft.Text("(no data)"))
        else:
            # Summary
            pt = d["per_type"]
            controls.append(ft.Text(f"Player UIN: {uin}", weight=ft.FontWeight.BOLD))
            controls.append(ft.Text(f"Total messages: {d['total_messages']}"))
            controls.append(
                ft.Text(
                    f"By type — Room: {pt.get('room', 0)}  "
                    f"Friend: {pt.get('friend', 0)}  Team: {pt.get('team', 0)}"
                )
            )
            controls.append(ft.Divider(height=1))

            # Active hours
            controls.append(ft.Text("Active Hours:", weight=ft.FontWeight.BOLD))
            hours = d.get("active_hours", {})
            max_h = max(hours.values()) if hours else 1
            for hour in sorted(hours):
                cnt = hours[hour]
                controls.append(
                    ft.Text(
                        f"  {hour:02d}:00  {bar_chart_text(cnt, max_h, 12)}  {cnt}",
                        size=12,
                    )
                )
            controls.append(ft.Divider(height=1))

            # Rooms visited
            rooms = d.get("rooms", [])
            if rooms:
                controls.append(ft.Text("Rooms Visited:", weight=ft.FontWeight.BOLD))
                for r in rooms:
                    name = r.get("room_name") or f"Room {r['room_id']}"
                    controls.append(ft.Text(f"  {name}: {r['msg_count']} messages"))
                controls.append(ft.Divider(height=1))

            # Recent messages
            recent = d.get("recent_messages", [])
            if recent:
                controls.append(ft.Text("Recent Messages:", weight=ft.FontWeight.BOLD))
                for m in recent[:15]:
                    controls.append(
                        ft.Text(
                            f"  [{fmt_datetime(m['timestamp'])}] {m['message_type']}: "
                            f"{_trunc(m['message'])}",
                            size=12,
                        )
                    )
            controls.append(ft.Divider(height=1))

            # Name history
            controls.append(ft.Text("Name History:", weight=ft.FontWeight.BOLD))
            try:
                history = app.db.get_player_history(uin)
            except Exception:
                history = []
            if history:
                for h in history:
                    name = h.get("name", "?")
                    from_ts = fmt_datetime(h.get("from_ts", "")) or "?"
                    to_ts = fmt_datetime(h.get("to_ts")) if h.get("to_ts") else "present"
                    controls.append(ft.Text(f"  {name}  ({from_ts} → {to_ts})", size=12))
            else:
                controls.append(ft.Text("  (no name changes recorded)", italic=True, size=12))

        dlg = ft.AlertDialog(
            title=ft.Text("Player Profile"),
            content=ft.Container(
                content=ft.Column(controls=controls, scroll=ft.ScrollMode.AUTO, width=520),
            ),
            actions=[ft.TextButton("Close", on_click=lambda _: _close_dialog(dlg))],
        )
        app.page.overlay.append(dlg)
        dlg.open = True
        app.page.update()
    except Exception:
        logger.exception("show_player_modal failed")


# ── 3. Session modal ──────────────────────────────────────────────


def show_session_modal(app: AppController, session_id: int, session_type: str) -> None:
    """Show session detail with message list."""
    try:
        info = app.db.get_session_detail(session_id, session_type)
        if not info:
            app.notify(f"Session #{session_id} not found")
            return

        room_name = info.get("room_name") or ""
        start = fmt_datetime(info.get("start_time", ""))
        end = fmt_datetime(info.get("end_time")) if info.get("end_time") else "active"
        msg_count = info.get("msg_count", 0)
        players = info.get("unique_players", 0)

        title = (
            f"Session #{session_id} ({session_type}) — Room: {room_name}"
            f" | {start} → {end} | {msg_count} msgs, {players} players"
        )

        # Fetch raw rows
        rows_data: list[dict[str, Any]] = []
        try:
            cur = app.db.conn.execute(
                "SELECT id, timestamp, uin, playername, message "
                "FROM messages WHERE session_id = ? AND message_type = ? "
                "ORDER BY timestamp ASC",
                (session_id, session_type),
            )
            for r in cur.fetchall():
                rows_data.append(dict(r))
        except Exception:
            logger.exception("Session message query failed")

        dt = ft.DataTable(
            columns=[
                ft.DataColumn(label=ft.Text("Timestamp")),
                ft.DataColumn(label=ft.Text("Player")),
                ft.DataColumn(label=ft.Text("UIN")),
                ft.DataColumn(label=ft.Text("Message")),
            ],
            rows=[
                ft.DataRow(
                    cells=[
                        ft.DataCell(ft.Text(str(r["timestamp"])[:19], size=11)),
                        ft.DataCell(ft.Text(str(r["playername"]), size=11)),
                        ft.DataCell(ft.Text(str(r["uin"]), size=11)),
                        ft.DataCell(ft.Text(_trunc(str(r["message"]), 80), size=11)),
                    ]
                )
                for r in rows_data
            ],
        )

        dlg = ft.AlertDialog(
            title=ft.Text(title, size=14),
            content=ft.Container(
                content=ft.Column(
                    controls=[dt] if rows_data else [ft.Text("(no messages)")],
                    scroll=ft.ScrollMode.AUTO,
                    width=600,
                ),
            ),
            actions=[ft.TextButton("Close", on_click=lambda _: _close_dialog(dlg))],
        )
        app.page.overlay.append(dlg)
        dlg.open = True
        app.page.update()
    except Exception:
        logger.exception("show_session_modal failed")


# ── 3b. Session summary modal ──────────────────────────────────────


def show_session_summary_modal(app: AppController, session_id: int, session_type: str) -> None:
    """Show aggregated summary for a session (no full message list)."""
    try:
        summary = app.db.build_session_summary(session_id)
    except Exception:
        logger.exception("show_session_summary_modal: build_session_summary failed")
        app.notify(f"Could not build summary for session #{session_id}")
        return

    if not summary:
        app.notify(f"Session #{session_id} not found")
        return

    controls: list[ft.Control] = []

    room_name = summary.get("room_name") or ""
    start = fmt_datetime(summary.get("start_time", ""))
    end = fmt_datetime(summary.get("end_time")) if summary.get("end_time") else "active"
    duration_s = summary.get("duration_seconds", 0)
    dur_h, dur_m = divmod(max(duration_s, 0), 3600)
    _, dur_sec = divmod(dur_m, 60)
    duration_fmt = f"{dur_h}h {dur_sec // 60}m" if dur_h else f"{dur_sec // 60}m"
    msg_count = summary.get("message_count", 0)
    player_count = summary.get("player_count", 0)

    controls.append(ft.Text(f"Session #{session_id} ({session_type})", weight=ft.FontWeight.BOLD))
    if room_name:
        controls.append(_row("Room", room_name))
    controls.append(_row("Start", start))
    controls.append(_row("End", end))
    controls.append(_row("Duration", duration_fmt))
    controls.append(_row("Messages", msg_count))
    controls.append(_row("Players", player_count))
    controls.append(ft.Divider(height=1))

    top_players = summary.get("top_players", [])
    if top_players:
        controls.append(ft.Text("Top Players:", weight=ft.FontWeight.BOLD))
        for p in top_players:
            controls.append(
                ft.Text(f"  {p.get('name', '?')}: {p.get('count', 0)} messages", size=12)
            )
        controls.append(ft.Divider(height=1))

    longest = summary.get("longest_silence", 0)
    if longest:
        ls_m, ls_s = divmod(longest, 60)
        controls.append(_row("Longest Silence", f"{ls_m}m {ls_s}s"))

    first_msg = summary.get("first_message", "")
    if first_msg:
        controls.append(_row("First Message", _trunc(first_msg)))

    last_msg = summary.get("last_message", "")
    if last_msg:
        controls.append(_row("Last Message", _trunc(last_msg)))

    dlg = ft.AlertDialog(
        title=ft.Text(f"Session #{session_id} Summary"),
        content=ft.Container(
            content=ft.Column(controls=controls, scroll=ft.ScrollMode.AUTO, width=480),
        ),
        actions=[ft.TextButton("Close", on_click=lambda _: _close_dialog(dlg))],
    )
    app.page.overlay.append(dlg)
    dlg.open = True
    app.page.update()


# ── 4. Filter picker modal (Player/Room/Session) ─────────────────────

_PICKER_CAP = 300


def show_filter_picker_modal(app: AppController, key: str) -> None:
    """Searchable single-select picker for a FilterPicker filter field."""
    try:
        picker = app._dd.get(key)
        if picker is None:
            return
        search = ft.TextField(
            label="Search...",
            width=340,
            dense=True,
            autofocus=True,
        )
        results: ft.ListView = ft.ListView(controls=[], expand=True)
        _mounted: dict[str, bool] = {"attached": False}

        def on_pick(o: Any) -> None:
            picker.value = o.key
            _close_dialog(dlg)
            app.apply_filters_and_reload()

        def render(q: str = "") -> None:
            ql = q.lower()
            matches = [
                o
                for o in picker.options
                if not ql or ql in (o.text or "").lower() or ql in (o.key or "").lower()
            ]
            results.controls = []
            for o in matches[:_PICKER_CAP]:
                text = (o.text or o.key) or ""
                if o.key == str(picker.value):
                    text = "\u2713 " + text
                results.controls.append(
                    ft.ListTile(
                        title=ft.Text(text, size=13),
                        on_click=lambda _, o=o: on_pick(o),
                    )
                )
            if len(matches) > _PICKER_CAP:
                results.controls.append(
                    ft.Text(
                        f"... {len(matches) - _PICKER_CAP} more (refine search)",
                        size=11,
                        italic=True,
                    )
                )
            if not matches:
                results.controls.append(ft.Text("(no matches)", italic=True))
            if _mounted["attached"]:
                results.update()

        search.on_change = lambda _: render(search.value or "")

        def clear(_: Any) -> None:
            picker.value = None
            _close_dialog(dlg)
            app.apply_filters_and_reload()

        render()
        dlg = ft.AlertDialog(
            title=ft.Text(f"Select {picker.label}"),
            content=ft.Container(
                content=ft.Column(
                    controls=[search, results],
                    expand=True,
                ),
                width=380,
                height=460,
            ),
            actions=[
                ft.TextButton("Clear", on_click=clear),
                ft.TextButton("Cancel", on_click=lambda _: _close_dialog(dlg)),
            ],
        )
        app.page.overlay.append(dlg)
        dlg.open = True
        app.page.update()
        _mounted["attached"] = True
    except Exception:
        logger.exception("show_filter_picker_modal failed")


# ── 5. Date jump modal ────────────────────────────────────────────


def show_date_jump_modal(app: AppController) -> None:
    """Jump to a specific date."""
    try:
        tf = ft.TextField(
            label="Enter date (YYYY-MM-DD)",
            hint_text="e.g. 2026-07-26",
            width=280,
        )

        def on_jump(_: Any) -> None:
            val = (tf.value or "").strip()
            if not val:
                app.notify("Please enter a date")
                return
            try:
                datetime.strptime(val, "%Y-%m-%d")
            except ValueError:
                app.notify("Invalid date format — use YYYY-MM-DD")
                return
            app.state.since = val
            app.state.until = val
            app.ensure_time_option(val)
            _close_dialog(dlg)
            app.goto("timeline")
            app.notify(f"Showing messages since {val}")

        dlg = ft.AlertDialog(
            title=ft.Text("Date Jump"),
            content=tf,
            actions=[
                ft.FilledButton("Jump", on_click=on_jump),
                ft.TextButton("Cancel", on_click=lambda _: _close_dialog(dlg)),
            ],
        )
        app.page.overlay.append(dlg)
        dlg.open = True
        app.page.update()
    except Exception:
        logger.exception("show_date_jump_modal failed")


# ── 5. Preset save modal ──────────────────────────────────────────


def show_preset_save_modal(app: AppController) -> None:
    """Save current filter state as a named preset."""
    try:
        tf = ft.TextField(label="Preset name", width=280)

        def on_save(_: Any) -> None:
            name = (tf.value or "").strip()
            if not name:
                app.notify("Please enter a preset name")
                return
            save_preset(app.presets_path, name, app.state)
            _close_dialog(dlg)
            app.notify(f"Preset '{name}' saved")

        dlg = ft.AlertDialog(
            title=ft.Text("Save Filter Preset"),
            content=tf,
            actions=[
                ft.FilledButton("Save", on_click=on_save),
                ft.TextButton("Cancel", on_click=lambda _: _close_dialog(dlg)),
            ],
        )
        app.page.overlay.append(dlg)
        dlg.open = True
        app.page.update()
    except Exception:
        logger.exception("show_preset_save_modal failed")


# ── 6. Preset load modal ──────────────────────────────────────────


def show_preset_load_modal(app: AppController) -> None:
    """Load a saved filter preset."""
    try:
        names = list_presets(app.presets_path)
        controls: list[ft.Control] = []
        if not names:
            controls.append(ft.Text("(no presets saved)", italic=True))
        else:
            for name in names:
                n = name  # capture

                def on_select(_: Any, _name: str = n) -> None:
                    load_preset(app.presets_path, _name, app.state)
                    app.sync_filter_controls()
                    app.page.update()
                    _close_dialog(dlg)
                    app.reload_current()
                    app.notify(f"Preset '{_name}' loaded")

                controls.append(ft.ListTile(title=ft.Text(n), on_click=on_select))

        dlg = ft.AlertDialog(
            title=ft.Text("Load Filter Preset"),
            content=ft.Container(
                content=ft.Column(controls=controls, scroll=ft.ScrollMode.AUTO, width=320),
            ),
            actions=[ft.TextButton("Cancel", on_click=lambda _: _close_dialog(dlg))],
        )
        app.page.overlay.append(dlg)
        dlg.open = True
        app.page.update()
    except Exception:
        logger.exception("show_preset_load_modal failed")


# ── 7. Help modal ─────────────────────────────────────────────────


_HELP_TEXT = (
    "ChatRecorder GUI — Quick Reference\n"
    "\n"
    "  F1          Help (this dialog)\n"
    "  T           Toggle light/dark theme\n"
    "\n"
    "Navigation:\n"
    "  Use the left Navigation Rail to switch between views:\n"
    "  Timeline · Search · Stats · Export · Realtime · Friends · Events · Sessions · Bookmarks\n"
    "\n"
    "Filter Bar:\n"
    "  Player      Filter by player name\n"
    "  Time        Filter by time range (today, 1d, 3d, 7d, 30d)\n"
    "  Chat Type   Filter by chat type (room, friend, group, team, family, system)\n"
    "  Room        Filter by room ID\n"
    "  Session     Filter by session ID\n"
    "  Sess Type   Filter by session type (room, team)\n"
    "  Direction   Filter by direction (incoming, outgoing)\n"
    "\n"
    "  📅 Date Jump    Jump to a specific date\n"
    "  💾 Save Preset  Save current filter state\n"
    "  📂 Load Preset  Load a saved filter preset\n"
    "\n"
    "Realtime View:\n"
    "  Polls the database at regular intervals to show new messages live.\n"
    "\n"
    "Press Esc or click Close to dismiss."
)


def show_help_modal(app: AppController) -> None:
    """Show help dialog with key bindings and usage."""
    try:
        dlg = ft.AlertDialog(
            title=ft.Text("Help"),
            content=ft.Container(
                content=ft.Column(
                    controls=[ft.Text(_HELP_TEXT, size=13)],
                    scroll=ft.ScrollMode.AUTO,
                    width=480,
                ),
            ),
            actions=[ft.TextButton("Close", on_click=lambda _: _close_dialog(dlg))],
        )
        app.page.overlay.append(dlg)
        dlg.open = True
        app.page.update()
    except Exception:
        logger.exception("show_help_modal failed")
