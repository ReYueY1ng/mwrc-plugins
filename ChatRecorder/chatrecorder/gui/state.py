"""Shared filter state for the ChatRecorder Flet GUI.

Mirrors the Textual TUI filter system (tui_textual.py) but as a
standalone dataclass + pure functions so any GUI can use it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

# ── Constants (verbatim from tui_textual.py) ────────────────────────

CHAT_TYPE_NAMES: dict[int, str] = {
    0: "room",
    1: "friend",
    2: "group",
    3: "team",
    4: "family",
    5: "system",
}
CHAT_TYPE_CYCLE: list[str] = ["all", "room", "friend", "group", "team", "family", "system"]
SESSION_TYPE_CYCLE: list[str] = ["all", "room", "team"]
DIRECTION_CYCLE: list[str] = ["all", "incoming", "outgoing"]
TIME_FILTERS: list[str] = ["all", "today", "yesterday", "1d", "3d", "7d", "30d"]

# Reverse map: name string → int
_NAME_TO_INT: dict[str, int] = {v: k for k, v in CHAT_TYPE_NAMES.items()}


# ── Filter state ────────────────────────────────────────────────────


@dataclass
class FilterState:
    """Mutable filter state shared between GUI views."""

    # Filter fields (None = unfiltered)
    player: str | None = None
    since: str | None = None
    until: str | None = None
    chat_type: int | None = None
    room_id: int | str | None = None
    session_id: int | str | None = None
    session_type: str | None = None
    direction: str | None = None

    # Keyword watcher (realtime view)
    watch_keywords: list[str] = field(default_factory=list)
    watch_enabled: bool = True

    # Cycle cursor indices
    chat_type_idx: int = 0
    session_type_idx: int = 0
    direction_idx: int = 0
    time_filter_idx: int = 0


# ── build_filter_kwargs ─────────────────────────────────────────────


def build_filter_kwargs(state: FilterState) -> dict[str, Any]:
    """Return kwargs dict with only the set (non-None) filter fields."""
    mapping = {
        "player": state.player,
        "since": state.since,
        "until": state.until,
        "chat_type": state.chat_type,
        "room_id": state.room_id,
        "session_id": state.session_id,
        "session_type": state.session_type,
        "direction": state.direction,
    }
    return {k: v for k, v in mapping.items() if v is not None}


# ── Cycle helpers ───────────────────────────────────────────────────


def _advance(idx: int, cycle: list[str]) -> tuple[int, str]:
    """Advance cursor and return (new_idx, cycle_value)."""
    new_idx = (idx + 1) % len(cycle)
    return new_idx, cycle[new_idx]


def cycle_chat_type(state: FilterState) -> FilterState:
    """Advance chat_type cursor and update the chat_type filter."""
    state.chat_type_idx, val = _advance(state.chat_type_idx, CHAT_TYPE_CYCLE)
    state.chat_type = None if val == "all" else _NAME_TO_INT[val]
    return state


def cycle_session_type(state: FilterState) -> FilterState:
    """Advance session_type cursor and update the session_type filter."""
    state.session_type_idx, val = _advance(state.session_type_idx, SESSION_TYPE_CYCLE)
    state.session_type = None if val == "all" else val
    return state


def cycle_direction(state: FilterState) -> FilterState:
    """Advance direction cursor and update the direction filter."""
    state.direction_idx, val = _advance(state.direction_idx, DIRECTION_CYCLE)
    state.direction = None if val == "all" else val
    return state


def cycle_time(state: FilterState) -> FilterState:
    """Advance time cursor and update the since filter."""
    state.time_filter_idx, val = _advance(state.time_filter_idx, TIME_FILTERS)
    state.since = None if val == "all" else val
    return state


# ── Preset helpers ──────────────────────────────────────────────────

_PRESET_FILTER_KEYS = (
    "player",
    "since",
    "until",
    "chat_type",
    "room_id",
    "session_id",
    "session_type",
    "direction",
)
_PRESET_IDX_KEYS = ("chat_type_idx", "session_type_idx", "direction_idx", "time_filter_idx")
_PRESET_WATCH_KEYS = ("watch_keywords", "watch_enabled")


def to_preset_dict(state: FilterState) -> dict[str, Any]:
    """Serialize filter state to a JSON-compatible dict."""
    d: dict[str, Any] = {}
    for k in _PRESET_FILTER_KEYS:
        d[k] = getattr(state, k)
    for k in _PRESET_IDX_KEYS:
        d[k] = getattr(state, k)
    for k in _PRESET_WATCH_KEYS:
        d[k] = getattr(state, k)
    return d


def from_preset_dict(d: dict[str, Any], state: FilterState) -> None:
    """Restore filter state from a preset dict (mutates *state*)."""
    for k in _PRESET_FILTER_KEYS:
        if k in d:
            setattr(state, k, d[k])
    for k in _PRESET_IDX_KEYS:
        if k in d:
            setattr(state, k, d[k])
    for k in _PRESET_WATCH_KEYS:
        if k in d:
            setattr(state, k, d[k])


def save_preset(path: str, name: str, state: FilterState) -> None:
    """Save *state* as *name* into the JSON presets file at *path*."""
    presets: dict[str, Any] = {}
    try:
        with open(path) as f:
            presets = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    presets[name] = to_preset_dict(state)
    with open(path, "w") as f:
        json.dump(presets, f, indent=2)


def list_presets(path: str) -> list[str]:
    """Return preset names from the JSON file, or [] if missing/empty."""
    try:
        with open(path) as f:
            presets = json.load(f)
        return list(presets.keys())
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def load_preset(path: str, name: str, state: FilterState) -> bool:
    """Load preset *name* into *state*. Returns False if not found."""
    try:
        with open(path) as f:
            presets = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return False
    preset = presets.get(name)
    if preset is None:
        return False
    from_preset_dict(preset, state)
    return True
