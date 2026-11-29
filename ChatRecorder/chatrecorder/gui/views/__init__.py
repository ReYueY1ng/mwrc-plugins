"""Shared formatting helpers for the ChatRecorder Flet GUI."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from ..theme import get_chat_color

_TIME_RE = re.compile(r"\d{2}:\d{2}:\d{2}")
_TS_FMTS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")

# Current dark-theme flag; AppController keeps it in sync with page.theme_mode.
_DARK: bool = True


def set_dark(dark: bool) -> None:
    global _DARK
    _DARK = dark


def is_dark() -> bool:
    return _DARK


# ── Timestamp formatters ────────────────────────────────────────────────


def _utc_to_local(ts: object) -> str:
    """Convert a stored UTC timestamp to local 'YYYY-MM-DD HH:MM:SS'.

    Stored timestamps are UTC (db._utc_now + the schema migration), so the
    wall clock must be shifted to the machine's local timezone for display.
    """
    if not ts:
        return ""
    s = str(ts).strip()
    for fmt in _TS_FMTS:
        try:
            dt = datetime.strptime(s[:19], fmt)
        except ValueError:
            continue
        return dt.replace(tzinfo=UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    return ""


def fmt_time(ts: object) -> str:
    """Return local HH:MM:SS for a stored UTC timestamp."""
    if not ts:
        return "??:??:??"
    local = _utc_to_local(str(ts))
    if local:
        return local[11:19]
    m = _TIME_RE.search(str(ts))
    return m.group(0) if m else str(ts)[-8:]


def fmt_datetime(ts: object) -> str:
    """Return local 'YYYY-MM-DD HH:MM:SS' for a stored UTC timestamp."""
    if not ts:
        return ""
    local = _utc_to_local(str(ts))
    if local:
        return local
    return str(ts)[:19]


# ── Message line formatting ─────────────────────────────────────────────


def format_message_line(msg: dict) -> tuple[str, str]:
    """Format a message dict into (color_hex, formatted_line).

    The formatted line follows the pattern:
        [ts] [icon] player (uin): text
    Room messages omit the room-id icon (room events are shown in the Events
    view); system messages omit the player/uin decoration entirely.
    """
    chat_type: int = msg.get("chat_type", 0)
    player = msg.get("playername", "?")
    uin = msg.get("uin", 0)
    text = msg.get("message", "")
    direction = msg.get("direction", "incoming")
    # Use full date+time so multi-day timelines show day boundaries.
    ts = fmt_datetime(msg.get("timestamp", "")) or fmt_time(msg.get("timestamp", ""))

    if chat_type == 5:
        return get_chat_color(5, dark=_DARK), f"[{ts}] [Sys]: {text}"

    if chat_type == 0:
        icon = ""
    elif chat_type == 1:
        arrow = "\u2192" if direction == "outgoing" else "\u2190"
        icon = f"[Friend{arrow}]"
        if direction == "outgoing":
            uin = msg.get("des_uin", uin)
    elif chat_type == 2:
        icon = "[Group]"
    elif chat_type == 3:
        icon = "[Team:{}]".format(msg.get("room_id", 0))
    elif chat_type == 4:
        icon = "[Family]"
    else:
        icon = f"[Type{chat_type}]"

    color = get_chat_color(chat_type, dark=_DARK)
    if icon:
        return color, f"[{ts}] {icon} {player} ({uin}): {text}"
    return color, f"[{ts}] {player} ({uin}): {text}"


# ── Bar chart helper ────────────────────────────────────────────────────


def bar_chart_text(value: int, max_value: int, width: int = 20) -> str:
    """Return a text bar chart: █ filled + ░ empty."""
    if max_value <= 0:
        return ""
    filled = int((value / max_value) * width)
    return "\u2588" * filled + "\u2591" * (width - filled)
