"""Abstract base types shared between gui.py and gui_views/."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

import flet as ft

if TYPE_CHECKING:
    from .app import AppController


class BaseView(ABC):
    """Abstract base class every GUI view subclasses."""

    def __init__(self, app: AppController) -> None:
        self.app = app

    @abstractmethod
    def build(self) -> ft.Control:
        """Create and return the control tree (called once per view)."""
        ...

    @abstractmethod
    def reload(self) -> None:
        """Refresh data from the database (called on filter/nav changes)."""
        ...

    def deactivate(self) -> None:
        """Clean up when the view is no longer shown or the app shuts down.

        Subclasses with background work (e.g. timers, pollers) must override.
        """
        return None
