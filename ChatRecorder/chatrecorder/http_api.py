"""HTTP/Webhook API server (F11).

Runs a ``ThreadingHTTPServer`` on a configurable port (default 8765) serving
read-only JSON endpoints that delegate to :mod:`api`.

Environment variables
---------------------
CHATRECORDER_HTTP_PORT
    Override the listen port (default ``8765``).
CHATRECORDER_HTTP_DISABLE
    Set to ``"1`` to disable the HTTP server entirely.
"""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from loguru import logger

from . import api

# ---------------------------------------------------------------------------
# Request handler
# ---------------------------------------------------------------------------


class _APIHandler(BaseHTTPRequestHandler):
    """Dispatch GET /api/* requests to :mod:`api` functions."""

    # Silence per-request logging (BaseHTTPRequestHandler.log_request by default
    # prints to stderr).  We log at debug level ourselves.
    def log_request(self, code: str | int = "-", size: str | int = "-") -> None:
        logger.debug("HTTP {} {} -> {}", self.command, self.path, code)

    def log_error(self, format: str, *args: object) -> None:
        logger.debug("HTTP error: " + format, *args)

    # ---- helpers ----------------------------------------------------------

    def _send_json(self, data: object, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _ok(self, data: object) -> None:
        self._send_json({"ok": True, "data": data})

    def _error(self, message: str, status: int = 400) -> None:
        self._send_json({"ok": False, "error": message}, status=status)

    def _params(self) -> dict[str, str]:
        """Return query-string parameters as a flat ``{key: value}`` dict.

        Multi-valued keys are collapsed to the *last* value (sufficient for
        our simple use-case).
        """
        qs = parse_qs(urlparse(self.path).query)
        return {k: v[-1] for k, v in qs.items()}

    def _require(self, params: dict[str, str], *keys: str) -> bool:
        """Return True if all *keys* are present; send 400 and return False otherwise."""
        missing = [k for k in keys if not params.get(k)]
        if missing:
            self._error(f"missing required parameter(s): {', '.join(missing)}", 400)
            return False
        return True

    # ---- dispatch ---------------------------------------------------------

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        try:
            match path:
                case "/api/accounts":
                    self._handle_accounts()
                case "/api/messages":
                    self._handle_messages()
                case "/api/search":
                    self._handle_search()
                case "/api/players":
                    self._handle_players()
                case "/api/stats":
                    self._handle_stats()
                case "/api/relationships":
                    self._handle_relationships()
                case "/api/heatmap":
                    self._handle_heatmap()
                case "/api/summary":
                    self._handle_summary()
                case "/api/export":
                    self._handle_export()
                case _:
                    self._error("not found", 404)
        except ValueError as exc:
            self._error(str(exc), 400)
        except Exception:
            logger.exception("HTTP API error for {}", path)
            self._error("internal server error", 500)

    # ---- endpoint handlers ------------------------------------------------

    def _handle_accounts(self) -> None:
        self._ok(api.list_accounts())

    def _handle_messages(self) -> None:
        p = self._params()
        if not self._require(p, "uin"):
            return
        filters: dict = {}
        for key in ("player", "since", "until", "chat_type", "session_type", "direction"):
            if key in p:
                val = p[key]
                if key == "chat_type":
                    val = int(val)
                filters[key] = val
        limit = int(p.get("limit", "50"))
        result = api.get_messages(int(p["uin"]), limit=limit, **filters)
        self._ok(result)

    def _handle_search(self) -> None:
        p = self._params()
        if not self._require(p, "uin", "q"):
            return
        limit = int(p.get("limit", "100"))
        result = api.search(int(p["uin"]), p["q"], limit=limit)
        self._ok(result)

    def _handle_players(self) -> None:
        p = self._params()
        if not self._require(p, "uin"):
            return
        query = p.get("query")
        limit = int(p.get("limit", "100"))
        result = api.get_players(int(p["uin"]), query=query, limit=limit)
        self._ok(result)

    def _handle_stats(self) -> None:
        p = self._params()
        if not self._require(p, "uin"):
            return
        filters: dict = {}
        for key in ("since", "until"):
            if key in p:
                filters[key] = p[key]
        result = api.get_stats(int(p["uin"]), **filters)
        self._ok(result)

    def _handle_relationships(self) -> None:
        p = self._params()
        if not self._require(p, "uin"):
            return
        kwargs: dict = {}
        if "since" in p:
            kwargs["since"] = p["since"]
        if "until" in p:
            kwargs["until"] = p["until"]
        result = api.get_relationships(int(p["uin"]), **kwargs)
        self._ok(result)

    def _handle_heatmap(self) -> None:
        p = self._params()
        if not self._require(p, "uin"):
            return
        filters: dict = {}
        for key in ("since", "until"):
            if key in p:
                filters[key] = p[key]
        result = api.get_heatmap(int(p["uin"]), **filters)
        self._ok(result)

    def _handle_summary(self) -> None:
        p = self._params()
        if not self._require(p, "uin", "session_id"):
            return
        result = api.get_session_summary(int(p["uin"]), int(p["session_id"]))
        self._ok(result)

    def _handle_export(self) -> None:
        p = self._params()
        if not self._require(p, "uin"):
            return
        filters: dict = {}
        for key in ("since", "until", "player", "chat_type", "session_type"):
            if key in p:
                val = p[key]
                if key == "chat_type":
                    val = int(val)
                filters[key] = val
        raw = api.export_messages(int(p["uin"]), **filters)
        # raw is already a JSON string — parse and re-wrap in ok envelope
        self._ok(json.loads(raw))


# ---------------------------------------------------------------------------
# Server lifecycle
# ---------------------------------------------------------------------------


def start_http_api(port: int | None = None) -> ThreadingHTTPServer | None:
    """Start the HTTP API server in a daemon thread.

    Returns the ``ThreadingHTTPServer`` instance, or ``None`` if the server
    is disabled or failed to start.  **Never raises.**
    """
    try:
        if os.environ.get("CHATRECORDER_HTTP_DISABLE", "").strip() == "1":
            logger.info("ChatRecorder HTTP API disabled via CHATRECORDER_HTTP_DISABLE=1")
            return None

        if port is None:
            port = int(os.environ.get("CHATRECORDER_HTTP_PORT", "8765"))

        host = "127.0.0.1"
        server = ThreadingHTTPServer((host, port), _APIHandler)
        actual_port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        logger.info(f"ChatRecorder HTTP API listening on {host}:{actual_port}")
        return server
    except Exception:
        logger.warning("ChatRecorder HTTP API failed to start", exc_info=True)
        return None


def stop_http_api(handle: ThreadingHTTPServer | None) -> None:
    """Stop the HTTP API server.  Safe to call with ``None``."""
    if handle is None:
        return
    try:
        handle.shutdown()
        handle.server_close()
        logger.info("ChatRecorder HTTP API stopped")
    except Exception:
        logger.debug("ChatRecorder HTTP API stop error", exc_info=True)
