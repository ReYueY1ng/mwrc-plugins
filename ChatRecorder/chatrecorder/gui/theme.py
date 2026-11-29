"""Material-3 theme tokens and theme management for the Flet GUI."""

from __future__ import annotations

import flet as ft

# ── Seed color ──────────────────────────────────────────────────────────

SEED_COLOR = ft.Colors.BLUE

# ── Chat type color maps ────────────────────────────────────────────────

CHAT_TYPE_COLORS: dict[int, str] = {
    0: "#7dcfff",  # room
    1: "#9ece6a",  # friend
    2: "#73daca",  # group
    3: "#e0af68",  # team
    4: "#bb9af7",  # family
    5: "#f7768e",  # system
}

CHAT_TYPE_LIGHT_COLORS: dict[int, str] = {
    0: "#0066cc",  # room
    1: "#2d8a4e",  # friend
    2: "#2d8a6e",  # group
    3: "#cc8800",  # team
    4: "#8833cc",  # family
    5: "#cc3333",  # system
}


def get_chat_color(chat_type: int, dark: bool = True) -> str:
    """Return hex color for a chat type. Falls back to seed-adjacent gray."""
    palette = CHAT_TYPE_COLORS if dark else CHAT_TYPE_LIGHT_COLORS
    return palette.get(chat_type, "#888888")


# ── Theme setup helpers ─────────────────────────────────────────────────


def setup_theme(page: ft.Page) -> None:
    """Apply Material-3 seed-color theme with system dark/light mode."""
    page.theme = ft.Theme(color_scheme_seed=SEED_COLOR)
    page.dark_theme = ft.Theme(color_scheme_seed=SEED_COLOR)
    page.theme_mode = ft.ThemeMode.SYSTEM
