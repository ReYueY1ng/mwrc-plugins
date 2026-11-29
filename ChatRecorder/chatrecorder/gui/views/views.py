"""View registry — maps navigation names to view classes.

Each view lives in its own module (built independently); this file only
wires them together. Import fails until all view modules exist.
"""

from __future__ import annotations

from ..types import BaseView
from .accounts import AccountsView
from .bookmarks import BookmarksView
from .events import EventsView
from .export import ExportView
from .friends import FriendsView
from .realtime import RealtimeView
from .relationships import RelationshipsView
from .search import SearchView
from .sessions import SessionsView
from .stats import StatsView
from .timeline import TimelineView

VIEW_CLASSES: dict[str, type[BaseView]] = {
    "timeline": TimelineView,
    "search": SearchView,
    "stats": StatsView,
    "export": ExportView,
    "realtime": RealtimeView,
    "friends": FriendsView,
    "events": EventsView,
    "sessions": SessionsView,
    "bookmarks": BookmarksView,
    "accounts": AccountsView,
    "relationships": RelationshipsView,
}
