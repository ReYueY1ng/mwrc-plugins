"""Tests for the HTTP API server (F11) and cross-plugin API (F12).

Seeds a temporary per-user database (chat_records_1.db), monkey-patches
``api._DEFAULT_PLUGIN_DIR`` so the HTTP handlers find it, starts the server
on an ephemeral port (0), and exercises the JSON endpoints via
``urllib.request``.
"""

import json
import urllib.error
import urllib.request
from collections.abc import Generator
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from chatrecorder import api
from chatrecorder.db import ChatDB
from chatrecorder.http_api import start_http_api, stop_http_api

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

UIN = 1


@pytest.fixture()
def plugin_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a temp plugin dir with a seeded per-user DB."""
    # Seed the database via the writable ChatDB
    db_path = tmp_path / f"chat_records_{UIN}.db"
    db = ChatDB(str(db_path))

    # Room messages (chat_type=0) spread across hours
    for i in range(3):
        db.insert(
            uin=UIN,
            playername="Alice",
            message=f"room message {i}",
            room_id=100,
            room_name="TestRoom",
            host_uin=999,
            session_type="room",
            timestamp=f"2025-06-01 {10 + i}:00:00",
        )
    # Second player's room messages
    for i in range(2):
        db.insert(
            uin=2,
            playername="Bob",
            message=f"bob room {i}",
            room_id=100,
            room_name="TestRoom",
            host_uin=999,
            session_type="room",
            timestamp=f"2025-06-01 11:0{i}:00",
        )

    # Friend (chat_type=1) pair — incoming
    db.insert(
        uin=UIN,
        playername="Alice",
        message="hi bob",
        session_type="friend",
        direction="incoming",
        des_uin=2,
        timestamp="2025-06-01 12:00:00",
    )
    # Friend pair — outgoing
    db.insert(
        uin=UIN,
        playername="Bob",
        message="hey alice",
        session_type="friend",
        direction="outgoing",
        des_uin=2,
        timestamp="2025-06-01 12:01:00",
    )

    # Players
    db.upsert_player(UIN, "Alice")
    db.upsert_player(2, "Bob")

    db.close()

    # Patch api module so handlers resolve to our temp dir
    monkeypatch.setattr(api, "_DEFAULT_PLUGIN_DIR", tmp_path)
    return tmp_path


@pytest.fixture()
def server(plugin_dir: Path) -> Generator[ThreadingHTTPServer, None, None]:
    """Start the HTTP API on an ephemeral port and yield the server."""
    srv = start_http_api(port=0)
    assert srv is not None, "start_http_api returned None"
    yield srv
    stop_http_api(srv)


def _get(server: ThreadingHTTPServer, path: str) -> dict:
    """GET *path* from *server* and return the parsed JSON body."""
    port = server.server_address[1]
    url = f"http://127.0.0.1:{port}{path}"
    with urllib.request.urlopen(url, timeout=5) as resp:
        body = resp.read()
    return json.loads(body)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestAccountsEndpoint:
    def test_returns_ok_with_accounts(self, server):
        data = _get(server, "/api/accounts")
        assert data["ok"] is True
        accts = data["data"]
        assert isinstance(accts, list)
        assert len(accts) == 1
        assert accts[0]["uin"] == UIN
        assert "db_path" in accts[0]


class TestMessagesEndpoint:
    def test_returns_total_and_messages(self, server):
        data = _get(server, f"/api/messages?uin={UIN}&limit=50")
        assert data["ok"] is True
        result = data["data"]
        assert "total" in result
        assert "messages" in result
        assert result["total"] >= 5  # 3 room + 2 friend
        assert isinstance(result["messages"], list)

    def test_filter_by_player(self, server):
        data = _get(server, f"/api/messages?uin={UIN}&player=Alice")
        assert data["ok"] is True
        for msg in data["data"]["messages"]:
            assert msg["playername"] == "Alice"

    def test_missing_uin_returns_400(self, server):
        port = server.server_address[1]
        url = f"http://127.0.0.1:{port}/api/messages"
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(url, timeout=5)
        assert exc_info.value.code == 400


class TestSearchEndpoint:
    def test_search_by_keyword(self, server):
        data = _get(server, f"/api/search?uin={UIN}&q=room+message")
        assert data["ok"] is True
        results = data["data"]
        assert isinstance(results, list)
        assert len(results) >= 1
        assert any("room message" in r["message"] for r in results)

    def test_missing_q_returns_400(self, server):
        port = server.server_address[1]
        url = f"http://127.0.0.1:{port}/api/search?uin={UIN}"
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(url, timeout=5)
        assert exc_info.value.code == 400


class TestPlayersEndpoint:
    def test_list_players(self, server):
        data = _get(server, f"/api/players?uin={UIN}")
        assert data["ok"] is True
        players = data["data"]
        assert isinstance(players, list)
        names = {p["current_name"] for p in players}
        assert "Alice" in names

    def test_search_players(self, server):
        data = _get(server, f"/api/players?uin={UIN}&query=Bob")
        assert data["ok"] is True
        players = data["data"]
        assert len(players) >= 1
        assert players[0]["current_name"] == "Bob"


class TestStatsEndpoint:
    def test_returns_stats(self, server):
        data = _get(server, f"/api/stats?uin={UIN}")
        assert data["ok"] is True
        stats = data["data"]
        assert "player_stats" in stats
        assert "time_stats" in stats
        assert "message_count" in stats
        assert stats["message_count"] >= 5


class TestRelationshipsEndpoint:
    def test_returns_pairs(self, server):
        data = _get(server, f"/api/relationships?uin={UIN}")
        assert data["ok"] is True
        pairs = data["data"]
        assert isinstance(pairs, list)
        assert len(pairs) >= 1
        # Each pair has player_a, player_b, count
        p = pairs[0]
        assert "player_a" in p
        assert "player_b" in p
        assert "count" in p


class TestHeatmapEndpoint:
    def test_returns_heatmap(self, server):
        data = _get(server, f"/api/heatmap?uin={UIN}")
        assert data["ok"] is True
        cells = data["data"]
        assert isinstance(cells, list)
        for cell in cells:
            assert "weekday" in cell
            assert "hour" in cell
            assert "count" in cell


class TestSummaryEndpoint:
    def test_build_session_summary(self, server, plugin_dir):
        # We need an actual session_id — create one by opening the DB directly
        db = ChatDB(str(plugin_dir / f"chat_records_{UIN}.db"))
        sid = int(db.get_or_create_session("room", room_id=100, room_name="TestRoom"))  # type: ignore[arg-type]
        # Insert a message tied to the session
        db.insert(
            uin=UIN,
            playername="Alice",
            message="session msg",
            room_id=100,
            room_name="TestRoom",
            session_id=sid,
            session_type="room",
            timestamp="2025-06-01 13:00:00",
        )
        db.close()

        data = _get(server, f"/api/summary?uin={UIN}&session_id={sid}")
        assert data["ok"] is True
        summary = data["data"]
        assert summary["session_id"] == sid
        assert summary["message_count"] >= 1
        assert isinstance(summary["top_players"], list)


class TestExportEndpoint:
    def test_export_json(self, server):
        data = _get(server, f"/api/export?uin={UIN}&fmt=json")
        assert data["ok"] is True
        exported = data["data"]
        assert "messages" in exported
        assert "exported_at" in exported
        assert "count" in exported
        assert exported["count"] >= 5


class TestNotFound:
    def test_unknown_path_returns_404(self, server):
        port = server.server_address[1]
        url = f"http://127.0.0.1:{port}/api/nonexistent"
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(url, timeout=5)
        assert exc_info.value.code == 404


class TestMissingUinParam:
    def test_accounts_works_without_uin(self, server):
        """accounts endpoint doesn't require uin."""
        data = _get(server, "/api/accounts")
        assert data["ok"] is True

    def test_messages_requires_uin(self, server):
        port = server.server_address[1]
        url = f"http://127.0.0.1:{port}/api/messages"
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(url, timeout=5)
        assert exc_info.value.code == 400


class TestStartStopLifecycle:
    def test_start_returns_server(self):
        srv = start_http_api(port=0)
        assert srv is not None
        assert isinstance(srv, ThreadingHTTPServer)
        stop_http_api(srv)

    def test_stop_with_none_is_safe(self):
        stop_http_api(None)  # should not raise

    def test_disabled_via_env(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setenv("CHATRECORDER_HTTP_DISABLE", "1")
        result = start_http_api(port=0)
        assert result is None


class TestApiModuleDirectly:
    """Direct tests of api.py functions (bypass HTTP layer)."""

    def test_list_accounts(self, plugin_dir):
        accts = api.list_accounts(plugin_dir)
        assert len(accts) == 1
        assert accts[0]["uin"] == UIN

    def test_get_messages(self, plugin_dir):
        result = api.get_messages(UIN, plugin_dir=plugin_dir, limit=10)
        assert "total" in result
        assert "messages" in result

    def test_search(self, plugin_dir):
        results = api.search(UIN, "hello", plugin_dir=plugin_dir)
        assert isinstance(results, list)

    def test_get_players(self, plugin_dir):
        players = api.get_players(UIN, plugin_dir=plugin_dir)
        assert isinstance(players, list)

    def test_get_players_with_query(self, plugin_dir):
        players = api.get_players(UIN, plugin_dir=plugin_dir, query="Alice")
        assert any(p["current_name"] == "Alice" for p in players)

    def test_get_stats(self, plugin_dir):
        stats = api.get_stats(UIN, plugin_dir=plugin_dir)
        assert "player_stats" in stats
        assert "time_stats" in stats
        assert "message_count" in stats

    def test_get_relationships(self, plugin_dir):
        pairs = api.get_relationships(UIN, plugin_dir=plugin_dir)
        assert isinstance(pairs, list)

    def test_get_heatmap(self, plugin_dir):
        cells = api.get_heatmap(UIN, plugin_dir=plugin_dir)
        assert isinstance(cells, list)

    def test_get_session_summary(self, plugin_dir):
        db = ChatDB(str(plugin_dir / f"chat_records_{UIN}.db"))
        sid = int(db.get_or_create_session("room", room_id=100, room_name="TestRoom"))  # type: ignore[arg-type]
        db.insert(
            uin=UIN,
            playername="Alice",
            message="x",
            room_id=100,
            session_id=sid,
            session_type="room",
            timestamp="2025-06-01 14:00:00",
        )
        db.close()
        summary = api.get_session_summary(UIN, sid, plugin_dir=plugin_dir)
        assert summary["session_id"] == sid

    def test_export_messages(self, plugin_dir):
        raw = api.export_messages(UIN, plugin_dir=plugin_dir)
        parsed = json.loads(raw)
        assert "messages" in parsed
        assert "count" in parsed

    def test_invalid_uin_raises_value_error(self, plugin_dir):
        with pytest.raises(ValueError, match="no database for uin 999"):
            api.get_messages(999, plugin_dir=plugin_dir)
