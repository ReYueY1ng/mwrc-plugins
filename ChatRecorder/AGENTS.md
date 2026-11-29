# AGENTS.md — ChatRecorder Plugin

## What this is

A MWRC plugin that records Mini World chat messages to per-user SQLite databases. Has four interfaces: **server** (MWRC plugin), **CLI**, **TUI** (Textual), **GUI** (Flet).

## How to run

```bash
# From the plugin directory
uv sync                            # installs mwrc-console from ../mwrc plus the gui/tui extras
uv run pytest -q                   # the full suite
uv run chatrecorder --help         # CLI/TUI/GUI entry point
uv run chatrecorder cli history    # CLI mode
uv run chatrecorder gui            # Flet GUI (opens desktop window)
uv run chatrecorder textual        # Textual TUI
```

`uv sync --no-dev` installs without `flet`/`textual`; the server half and the CLI still work.

## Architecture

```
plugin.py              Manifest entry — re-exports ChatRecorderPlugin so `entry: plugin.py` resolves
chatrecorder/
  plugin.py            MWRC plugin — subscribes through mwrc.api, writes to DB
  db.py                SQLite layer — all queries, schema migration, per-user DBs
  paths.py             PLUGIN_DIR — the folder holding chat_records_*.db
  api.py               Cross-plugin query API (F12) — JSON-safe wrappers over ChatDB
  http_api.py          stdlib HTTP server (F11) — /api/* JSON, loopback only
  cli.py               CLI + `chatrecorder` console script
  tui.py               prompt_toolkit TUI (deprecated)
  tui_textual.py       Textual TUI shell (uses tui_textual_screens)
  tui_textual_screens.py  Tab widgets and modal screens for the Textual TUI
  gui/__init__.py      flet-free package marker
  gui/app.py           Flet GUI shell — AppController, filter panel, layout
  gui/connection.py    Read-only + writable SQLite wrappers (open_all_readonly for cross-account)
  gui/modals.py        Flet dialog modals
  gui/state.py         Filter state dataclass + preset I/O
  gui/theme.py         M3 theme tokens
  gui/types.py         BaseView abstract class
  gui/views/           One module per GUI view (timeline, search, stats, accounts, …)
client.lua             In-game script — hooks game events, sends data to server
```

## Key gotchas

### The manifest entry and the package
`manifest.json` sets `"entry": "plugin.py"`, and that file re-exports the class from
`chatrecorder/plugin.py`. There is no `sys.path` juggling: `uv sync` installs
`mwrc-chatrecorder` in editable mode, so `from chatrecorder.db import …` resolves from
the folder copy the MWRC loader sees.

### Optional dependencies stay lazy
`flet` and `textual` are imported inside the entry points only, never at module scope.
`import chatrecorder.plugin` must not pull either in — the server has no GUI extras.

### Per-user databases
Each game account gets its own DB: `chat_records_{uin}.db`. The server opens the DB on `init` or `account_switch` event. `db_path_for_uin()` and `list_users()` handle discovery.

### Read-only GUI connections
`gui/connection.py`'s `open_readonly_db()` uses `?mode=ro` URI — safe for concurrent reads while the MWRC server writes. `open_writable_db()` is for bookmark add/remove only (separate connection, WAL mode).

### Timestamps are UTC
`db._utc_now()` stores UTC. The `chatrecorder/gui/views/__init__.py` formatters (`fmt_time`, `fmt_datetime`) convert UTC→local via `.astimezone()` for display. The TUI (`tui_textual_screens.py`) has its own identical formatters (not shared). Filter inputs (`since`/`until`) are interpreted as local wall-clock and converted to UTC in `db._build_message_filters` via `db._local_to_utc()`. `tests/test_tui_textual.py` pins `TZ=UTC` because its assertions name UTC wall-clock values.

### Flet GUI: Service controls
`FilePicker` is a **Service** control in Flet ≥0.80. MUST use `page.services.append(fp)` — NOT `page.overlay.append(fp)`. Using overlay causes "Unknown control: FilePicker" error boxes in the UI.

### Flet GUI: async DB queries
All view `reload()` methods use `asyncio.to_thread()` for DB queries — never block the Flet event loop. Each view has a `_gen` counter to discard stale results. The Realtime view's poller starts only after `_load_recent` completes (prevents full-table scan on startup).

### Filter panel is a collapsible sidebar
Filters are NOT in the top bar. Toggle via AppBar filter icon. Player/Room/Session use `FilterPicker` (searchable picker modal), not Dropdowns. `app._dd` holds a mix of `FilterPicker` and `ft.Dropdown` — both duck-type `.value`/`.options`/`.update()`.

### EventBus events
The plugin subscribes to: `init`, `account_switch`, `chat`, `send_friend_msg`, `room_event`, `team_event`, `friend_list`, `friend_event`, `friend_status`, `friend_history`.

**`init` vs `account_switch`:**
- `init` — fired by **MWRC client** (`MWRCClient_Core.lua:42`) on WebSocket connect. Contains `uin`. One per connection.
- `account_switch` — fired by **ChatRecorder client** (`client.lua:196`) when `AccountManager:getUin()` changes during a session. The game does NOT reconnect on account switch, so the MWRC client's `init` won't fire again. ChatRecorder polls the UIN every tick and sends `account_switch` when it changes.

Both events call the same `switch_user(uin)` handler. They must NOT share the same event type — `init` is MWRC's domain, `account_switch` is ChatRecorder's.

**`friend_list` vs `friend_event` vs `friend_status`:**
- `friend_list` — bulk sync of all friends (periodic, every 60 ticks). Contains `friends` array with `uin`, `playername`, `is_online`, optional `last_login_time`.
- `friend_event` — single friend add/remove (`action` field: `add_or_update` or `remove`). Recorded to `friend_events` table via `insert_friend_event()`.
- `friend_status` — single friend online/offline flip. Updates `friends.is_online` + `last_seen`.

`get_friend_events(uin=None, since=None, until=None, limit=100)` — reads from `friend_events` table. Supports optional `uin`/`since`/`until` filters. Used by the GUI Friends view to show event history. The GUI also passes filter bar's `since`/`until` through for consistency with the rest of the views.

**`last_login_time` in friend_list:**
- Populated asynchronously by `GroupPullFriendInfo` in `newfrienddata.lua:365` — fetches `profileItem.profile.last_login_time` for each friend.
- May be absent or 0 on first sync (profile data hasn't loaded yet). On subsequent syncs, the actual Unix timestamp is sent.

**`last_seen` priority in `upsert_friend(uin, playername, is_online, last_login_time)`:**

1. **`last_login_time` provided and > 0** → use it (from game's `GroupPullFriendInfo` profile data). Converted via `db._ts_from_unix()` to UTC string.
2. **`last_login_time` not provided + `is_online=True`** → use `db._utc_now()` (friend is currently online).
3. **`last_login_time` not provided + `is_online=False`** → do NOT update `last_seen` (retain previous value).

`update_friend_status(uin, is_online)`:
- `is_online=True` → `last_seen = _utc_now()` (friend just came online).
- `is_online=False` → do NOT update `last_seen` (preserve when they were last online).

New friend INSERT: always sets `first_seen = _utc_now()`. `last_seen` follows the same priority logic above.

**Known limitation:** On the first sync after login, `last_login_time` may be 0 (profile data hasn't loaded yet) — so offline friends get `last_seen = NULL`. On subsequent syncs (every 60 ticks), the actual timestamp is available.

### Hot-reload + _reopen_last_user
On hot-reload, `on_enable` calls `_reopen_last_user()`. With multiple user DBs, it picks the most recently modified one (by mtime). The game client doesn't re-send `init` after a plugin reload.

## Testing

```bash
# From the plugin directory
uv run pytest -q
```

Plugin tests: `test_formatters.py` (format_message_line, fmt_time, fmt_datetime, bar_chart_text, get_chat_color), `test_gui_state.py` (FilterState, presets, cycle helpers), `test_gui_db.py` (read-only DB wrapper), `test_db_v2.py` (players, room_members, heatmap, summaries, maintenance, enriched export, relationships), `test_http_api.py` (api.py + http_api.py), `test_tui_textual.py` (Textual viewer; pins `TZ=UTC`).

No `sys.path` setup is needed: the package is installed in editable mode by `uv sync`.

The old repo-root `tests/plugins/test_chatlog.py` is not migrated — `test_db_v2.py` covers the shipped unified schema.

## v2 features (players / room members / summaries / maintenance / export / relationships / HTTP)

### New tables (db.py migration block)
| Table | Purpose |
|---|---|
| `players` | Player registry — `uin` PK, `current_name`, `first_seen`, `last_seen`. Populated by `upsert_player()` called from every chat/friend/room-member handler. |
| `player_name_history` | Name-change audit trail — `(uin, name, from_ts, to_ts)`. `upsert_player()` closes the open row and opens a new one when the name changes. |
| `room_members` | Room presence — `(room_id, room_name, session_id, uin, playername, enter_ts, leave_ts)`. Join is idempotent (skips if an open row exists); leave sets `leave_ts`. |
| `session_summaries` | Cached per-session summaries (`session_id` PK, `top_players` JSON, `longest_silence` seconds, first/last message, human-readable `summary`). |

### New EventBus events (client.lua → chatrecorder/plugin.py)
- `room_member_join` / `room_member_leave` — client wraps the **global functions** `OnPlayerEnter(uin, nickname, fromSrc)` and `OnPlayerLeave(uin)` (called by C++ for every player). Payload: `{room_id, room_name, uin, playername}` / `{room_id, uin}`. Server resolves `session_id` from `self.last_active_room_session_id` (fallback 0).
- `group_chat` — incoming via `SandboxLua.eventDispatcher:SubscribeEvent(nil, "ON_GROUPCHAT_MSG_RECIVE", ...)` (reads last msg from `friendservice.groupmsg.msg[groupid].list`, name from `friendservice.groupmembers[uin].name`); outgoing via wrapping global `ReqSendGroupChatMessage`. Server inserts with `chat_type=2, msgtype=2, message_type='group'`, reusing the active room session if present.

### Server behaviors
- Every chat / friend / group / room-member event also calls `upsert_player(uin, playername)` (guarded, silent on failure).
- On `room_event` exit: after `close_session()`, `build_session_summary(session_id)` + `save_session_summary(session_id, summary)` are stored.
- `on_enable` guards `from .http_api import start_http_api, stop_http_api; self._http_api_handle = start_http_api()` in try/except (module may be absent); `on_disable` stops it.

### HTTP API (F11) + cross-plugin API (F12)
- `api.py` — module-level JSON-safe wrappers over ChatDB; each call opens its own read-only connection (`gui.connection.open_readonly_db`) and closes it. Functions: `list_accounts()`, `get_messages(uin, ...)`, `search(uin, keyword, ...)`, `get_players(uin, query=...)`, `get_stats(uin, ...)`, `get_relationships(uin, ...)`, `get_heatmap(uin, ...)`, `get_session_summary(uin, session_id)`, `export_messages(uin, ...)`. All accept optional `plugin_dir` (defaults to the plugin folder).
- `http_api.py` — stdlib `ThreadingHTTPServer` on `127.0.0.1`, port from `CHATRECORDER_HTTP_PORT` (default 8765), disabled by `CHATRECORDER_HTTP_DISABLE=1`. Endpoints: `/api/accounts`, `/api/messages`, `/api/search`, `/api/players`, `/api/stats`, `/api/relationships`, `/api/heatmap`, `/api/summary`, `/api/export`. Responses `{"ok": true, "data": ...}` / `{"ok": false, "error": ...}` (400/404/500).

### GUI
- **Accounts view** (`gui/views/accounts.py`) — cross-account unified timeline; opens every per-user DB via `gui.connection.open_all_readonly()`, merges `get_history` results sorted by timestamp desc, prefixed `[Acct {uin}]`. Closes all connections on reload/deactivate.
- **Relationships view** (`gui/views/relationships.py`) — `get_relationship_pairs()` in a DataTable; row click → `open_player(uin_a)`.
- **Keyword watcher** (realtime view) — `FilterState.watch_keywords` / `watch_enabled` (round-trip through presets); matches new streamed rows, fires `app.notify()` snackbar + amber highlight. Watch fields are NOT passed to DB queries.
- **Activity heatmap** (stats view) — `get_activity_heatmap()` → DataTable (top 50) + 7-row weekday text grid.
- **Session summaries** (sessions view) — "Summary" button per row → `show_session_summary_modal()` (gui_modals.py) via `app._try_modal`.
- **Player modal** — now shows Name History from `get_player_history(uin)`.
- Export label: "JSON (enriched: metadata + messages)".

### CLI additions
`players [--query Q]`, `player-info <uin>`, `relationships [--since --until --limit]`, `vacuum`, `backup [--dir D]`, `prune <days> [--dry-run]`, `db-stats`, `heatmap [...filters]`, `summary <session_id>`, `backfill`.

### Backfill (existing data → new tables)
`players`/`player_name_history`/`session_summaries` are populated from live events — historical messages predate the tables. `ChatDB.backfill_players()` rebuilds players + name history from `messages` (name-history time ranges derived from actual message timestamps, idempotent — skips existing uins); `ChatDB.backfill_session_summaries()` stores summaries for closed sessions missing from `session_summaries`. Run automatically on `switch_user` (guarded, silent on failure) or manually via CLI `backfill`. `room_members` is NOT backfilled (join/leave times can't be reconstructed from messages).

## Code conventions

- **Type annotations** — `mwrc/` and plugin Python files use type hints.
- **Logging** — `from loguru import logger` — never `print()` or `logging`.
- **Lua** — client.lua runs in Mini World's LuaJIT sandbox. `require`, `io`, `debug` are disabled. `print()` sends to server via WebSocket.
- **SQLite** — WAL mode, `check_same_thread=False`. Concurrent reads OK. Single write connection per user DB.

## External references

Decompiled Mini World scripts (for understanding game internals like friend data structures, event formats, service APIs):

```
script_decompiled/   # from the analyzer checkout, outside this repo
  luascript/ui/friendservice.lua          # Friend list, chat messages (older)
  miniui/module/newfriend/newfrienddata.lua  # GroupPullFriendInfo, lastLoginTime
  miniui/module/newfriend/newfriendmgr.lua   # Friend status, online/offline
  miniui/module/friend/friendoldrely/friendservice.lua  # ParseFriendData
```

Key discovery: `friendservice.myfriends[i].lastLoginTime` is populated asynchronously by `GroupPullFriendInfo` from `profileItem.profile.last_login_time` — this is the source of the `last_login_time` field in the friend sync payload.

Key `fridData` fields (from `ParseFriendData` + `friendservice.lua`):

| Field | Source | Notes |
|---|---|---|
| `uin` | `data.baseinfo.Uin` | Player ID |
| `name` | `data.baseinfo.RoleInfo.NickName` | Display name |
| `is_online` | `data.online` | Boolean |
| `clt_ver` | `data.baseinfo.CltVersion` | Client version |
| `headskin` | `data.baseinfo.RoleInfo.SkinID` | Head skin |
| `headmodel` | `data.baseinfo.RoleInfo.Model` | Head model |
| `gender` | `data.profile.gender` | Gender |
| `headframe` | `data.profile.head_frame_id` | Avatar frame |
| `headurl` | `data.profile.header.url` | Avatar URL |
| `headmd5` | `data.profile.header.md5` | Avatar MD5 |
| `lastLoginTime` | `profileItem.profile.last_login_time` | Unix timestamp, set by `GroupPullFriendInfo` (async, may be 0 on first sync) |
| `relation` | `DecodeRelation(data.relation)` | Table with `is_myfriend`, `is_eachother`, `is_black` |

Key message fields (from `messages` table, used by `format_message_line` and detail modal):

| Field | Notes |
|---|---|
| `chat_type` | 0=room, 1=friend, 2=group, 3=team, 4=family, 5=system |
| `direction` | `incoming` or `outgoing` (friend messages only) |
| `des_uin` | Destination UIN for outgoing friend messages — `format_message_line` swaps `uin` with `des_uin` when `direction=outgoing` so the displayed UIN matches the recipient |
| `session_id` | Links to `room_sessions.id` or `team_sessions.id` |
| `message_type` | Session type string: `room`, `friend`, `team` |
