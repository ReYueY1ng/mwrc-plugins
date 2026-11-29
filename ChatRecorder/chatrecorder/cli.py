import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from .db import DEFAULT_DB_NAME, ChatDB, db_path_for_uin, list_users, resolve_db_path
from .paths import PLUGIN_DIR

CHAT_TYPE_MAP = {
    "room": 0,
    "friend": 1,
    "group": 2,
    "team": 3,
    "family": 4,
    "system": 5,
}

CHAT_TYPE_NAMES = {v: k for k, v in CHAT_TYPE_MAP.items()}


def parse_chat_type(type_str):
    if not type_str or type_str == "all":
        return None
    return CHAT_TYPE_MAP.get(type_str)


def format_table(rows, columns):
    if not rows:
        print("(no results)")
        return

    # Calculate column widths
    widths = {}
    for col in columns:
        widths[col] = len(str(col))

    for row in rows:
        for col in columns:
            val = row.get(col)
            if val is None:
                val = ""
            widths[col] = max(widths[col], len(str(val)))

    # Header
    header_parts = []
    separator_parts = []
    for col in columns:
        header_parts.append(str(col).ljust(widths[col]))
        separator_parts.append("-" * widths[col])

    print(" | ".join(header_parts))
    print("-+-".join(separator_parts))

    # Rows
    for row in rows:
        parts = []
        for col in columns:
            val = row.get(col)
            if val is None:
                val = ""
            parts.append(str(val).ljust(widths[col]))
        print(" | ".join(parts))


def _build_filter_kwargs(args):
    kwargs = {}
    if hasattr(args, "player") and args.player:
        kwargs["player"] = args.player
    if hasattr(args, "since") and args.since:
        kwargs["since"] = args.since
    if hasattr(args, "until") and args.until:
        kwargs["until"] = args.until
    if hasattr(args, "type") and args.type:
        ct = parse_chat_type(args.type)
        if ct is not None:
            kwargs["chat_type"] = ct
    if hasattr(args, "room") and args.room is not None:
        kwargs["room_id"] = args.room
    if hasattr(args, "session") and args.session is not None:
        kwargs["session_id"] = args.session
    if hasattr(args, "session_type") and args.session_type:
        kwargs["session_type"] = args.session_type
    if hasattr(args, "direction") and args.direction and args.direction != "all":
        kwargs["direction"] = args.direction
    return kwargs


def cmd_history(db, args):
    kwargs = _build_filter_kwargs(args)
    result = db.get_history(limit=args.limit, **kwargs)

    print(f"Total: {result['total']} messages (showing {len(result['messages'])})")
    if not result["messages"]:
        return

    for msg in result["messages"]:
        ts = msg.get("timestamp", "")
        player = msg.get("playername", "")
        direction = msg.get("direction", "")
        ctype = CHAT_TYPE_NAMES.get(msg.get("chat_type", 0), "unknown")
        room = msg.get("room_id", 0)
        message = msg.get("message", "")

        prefix = f"[{ts}]"
        if direction == "outgoing":
            prefix += " ->"
        else:
            prefix += " <-"

        tag = f"({ctype}"
        if room:
            tag += f" room={room}"
        tag += ")"

        print(f"{prefix} {player} {tag}: {message}")


def cmd_search(db, args, keyword):
    kwargs = _build_filter_kwargs(args)
    results = db.search(keyword, limit=args.limit, **kwargs)

    print(f"Found {len(results)} messages matching '{keyword}'")
    if not results:
        return

    for msg in results:
        ts = msg.get("timestamp", "")
        player = msg.get("playername", "")
        message = msg.get("message", "")
        ctype = CHAT_TYPE_NAMES.get(msg.get("chat_type", 0), "unknown")
        print(f"[{ts}] {player} ({ctype}): {message}")


def cmd_stats(db, args):
    kwargs = {}
    if hasattr(args, "player") and args.player:
        kwargs["player"] = args.player
    if hasattr(args, "since") and args.since:
        kwargs["since"] = args.since
    if hasattr(args, "until") and args.until:
        kwargs["until"] = args.until
    if hasattr(args, "room") and args.room is not None:
        kwargs["room_id"] = args.room
    if hasattr(args, "session") and args.session is not None:
        kwargs["session_id"] = args.session
    if hasattr(args, "session_type") and args.session_type:
        kwargs["session_type"] = args.session_type

    # Player stats
    player_stats = db.get_player_stats(**kwargs)
    if player_stats:
        print("=== Player Statistics ===")
        format_table(player_stats, ["playername", "uin", "msg_count"])
        print()

    # Time distribution
    time_stats = db.get_time_stats(interval="hour", **kwargs)
    if time_stats:
        print("=== Time Distribution (by hour) ===")
        format_table(time_stats, ["period", "msg_count"])
        print()

    # Total count
    filter_kwargs = _build_filter_kwargs(args) if hasattr(args, "player") else kwargs
    total = db.get_message_count(**filter_kwargs)
    print(f"Total messages: {total}")


def cmd_top(db, args):
    kwargs = {}
    if hasattr(args, "since") and args.since:
        kwargs["since"] = args.since
    if hasattr(args, "until") and args.until:
        kwargs["until"] = args.until
    if hasattr(args, "room") and args.room is not None:
        kwargs["room_id"] = args.room
    if hasattr(args, "session") and args.session is not None:
        kwargs["session_id"] = args.session
    if hasattr(args, "session_type") and args.session_type:
        kwargs["session_type"] = args.session_type

    results = db.get_top_players(limit=args.limit, **kwargs)

    if not results:
        print("(no data)")
        return

    print(f"=== Top {args.limit} Players ===")
    format_table(results, ["playername", "uin", "msg_count"])


def cmd_export(db, args, fmt, output):
    kwargs = _build_filter_kwargs(args)

    count = db.export_csv(output, **kwargs) if fmt == "csv" else db.export_json(output, **kwargs)

    print(f"Exported {count} messages to {output}")


def cmd_count(db, args):
    kwargs = _build_filter_kwargs(args)
    count = db.get_message_count(**kwargs)
    print(f"Message count: {count}")


def cmd_rooms(db, args):
    rooms = db.get_rooms()
    if not rooms:
        print("(no rooms recorded)")
        return

    print(f"=== Rooms ({len(rooms)}) ===")
    format_table(
        rooms, ["room_id", "room_name", "host_uin", "msg_count", "first_seen", "last_seen"]
    )


def cmd_room_info(db, args, room_id):
    info = db.get_room_info(room_id)
    if not info:
        print(f"Room {room_id} not found")
        return

    print(f"=== Room {room_id} ===")
    for key, val in info.items():
        print(f"  {key}: {val}")


def cmd_sessions(db, args):
    kwargs = {}
    if hasattr(args, "room") and args.room is not None:
        kwargs["room_id"] = args.room
    if hasattr(args, "session_type") and args.session_type:
        kwargs["session_type"] = args.session_type

    sessions = db.get_sessions(**kwargs)
    if not sessions:
        print("(no sessions recorded)")
        return

    print(f"=== Sessions ({len(sessions)}) ===")
    columns = [
        "id",
        "session_type",
        "room_id",
        "team_id",
        "room_name",
        "start_time",
        "end_time",
        "status",
    ]
    format_table(sessions, columns)


def cmd_session_info(db, args, session_id):
    info = db.get_session_info(session_id)
    if not info:
        print(f"Session {session_id} not found")
        return

    print(f"=== Session {session_id} ===")
    for key, val in info.items():
        print(f"  {key}: {val}")


def cmd_events(db, args):
    kwargs = {}
    if hasattr(args, "room") and args.room is not None:
        kwargs["room_id"] = args.room
    if hasattr(args, "session") and args.session is not None:
        kwargs["session_id"] = args.session
    if hasattr(args, "session_type") and args.session_type:
        kwargs["session_type"] = args.session_type

    events = db.get_events(**kwargs)
    if not events:
        print("(no events recorded)")
        return

    print(f"=== Events ({len(events)}) ===")
    columns = ["id", "timestamp", "event_type", "room_id", "room_name", "session_id"]
    format_table(events, columns)


WEEKDAY_NAMES = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]


def cmd_players(db, args):
    players = db.search_players(args.query) if args.query else db.list_players()
    if not players:
        print("(no players)")
        return
    label = f"matching '{args.query}'" if args.query else ""
    print(f"=== Players ({len(players)}) {label} ===")
    for p in players:
        p["UIN"] = p.pop("uin", "")
        p["Name"] = p.pop("current_name", "")
        p["First Seen"] = p.pop("first_seen", "")
        p["Last Seen"] = p.pop("last_seen", "")
    format_table(players, ["UIN", "Name", "First Seen", "Last Seen"])


def cmd_player_info(db, args):
    uin = args.uin
    player = db.get_player(uin)
    if not player:
        print(f"(no data for uin={uin})")
        return

    print(f"=== Player {uin} ===")
    for key, val in player.items():
        print(f"  {key}: {val}")

    history = db.get_player_history(uin)
    if history:
        print(f"\n=== Name History ({len(history)}) ===")
        format_table(history, ["name", "from_ts", "to_ts"])

    detail = db.get_player_detail(uin)
    if detail:
        print("\n=== Detail ===")
        print(f"  Total messages: {detail.get('total_messages', 0)}")
        per_type = detail.get("per_type", {})
        if per_type:
            print(f"  Per type: {', '.join(f'{k}={v}' for k, v in per_type.items())}")
        hours = detail.get("active_hours", {})
        if hours:
            peak = max(hours, key=hours.get)
            print(f"  Peak hour: {peak}:00 ({hours[peak]} messages)")
        rooms = detail.get("rooms", [])
        if rooms:
            print("\n=== Top Rooms ===")
            format_table(rooms, ["room_id", "room_name", "msg_count"])


def cmd_relationships(db, args):
    kwargs = {}
    if args.since:
        kwargs["since"] = args.since
    if args.until:
        kwargs["until"] = args.until
    pairs = db.get_relationship_pairs(limit=args.limit, **kwargs)
    if not pairs:
        print("(no relationship data)")
        return
    print(f"=== Relationship Pairs ({len(pairs)}) ===")
    rows = []
    for p in pairs:
        a = p.get("player_a", {})
        b = p.get("player_b", {})
        rows.append(
            {
                "Player A": f"{a.get('playername', '?')} ({a.get('uin', '?')})",
                "Player B": f"{b.get('playername', '?')} ({b.get('uin', '?')})",
                "Messages": p.get("count", 0),
            }
        )
    format_table(rows, ["Player A", "Player B", "Messages"])


def cmd_vacuum(db, args):
    size_bytes = db.vacuum_db()
    size_kb = size_bytes / 1024
    print(f"VACUUM complete. DB size: {size_kb:.1f} KB")


def cmd_backup(db, args):
    dest = args.dir if hasattr(args, "dir") and args.dir else None
    path = db.backup_db(dest_dir=dest)
    print(f"Backup created: {path}")


def cmd_prune(db, args):
    days = args.days
    if args.dry_run:
        from datetime import timedelta

        cutoff_dt = datetime.now(UTC) - timedelta(days=days)
        cutoff = cutoff_dt.strftime("%Y-%m-%d %H:%M:%S")
        row = db.conn.execute(
            "SELECT COUNT(*) as c FROM messages WHERE timestamp < ?", (cutoff,)
        ).fetchone()
        count = row["c"] if row else 0
        print(f"[dry-run] Would delete {count} messages older than {days} days (before {cutoff})")
    else:
        deleted = db.prune_messages(days)
        print(f"Deleted {deleted} messages older than {days} days")


def cmd_db_stats(db, args):
    stats = db.get_db_stats()
    if not stats:
        print("(no stats available)")
        return
    print("=== Database Statistics ===")
    for key, val in stats.items():
        label = key.replace("_", " ").title()
        if key == "size_bytes":
            print(f"  {label}: {val / 1024:.1f} KB")
        else:
            print(f"  {label}: {val}")


def cmd_heatmap(db, args):
    kwargs = _build_filter_kwargs(args)
    data = db.get_activity_heatmap(**kwargs)
    if not data:
        print("(no data)")
        return

    grid = {}
    for entry in data:
        wd = entry["weekday"]
        hr = entry["hour"]
        grid[(wd, hr)] = entry["count"]

    max_count = max((e["count"] for e in data), default=1)

    print("=== Activity Heatmap (Weekday x Hour) ===")
    rows = []
    for wd in range(7):
        for hr in range(24):
            cnt = grid.get((wd, hr), 0)
            if cnt > 0:
                rows.append(
                    {
                        "Weekday": WEEKDAY_NAMES[wd],
                        "Hour": f"{hr:02d}:00",
                        "Count": cnt,
                    }
                )
    format_table(rows, ["Weekday", "Hour", "Count"])

    print(f"\n=== Grid (peak={max_count}) ===")
    for wd in range(7):
        line = f"  {WEEKDAY_NAMES[wd]}: "
        for hr in range(24):
            cnt = grid.get((wd, hr), 0)
            filled = round(cnt / max_count * 2) if max_count else 0
            if filled >= 2:
                line += "█"
            elif filled == 1:
                line += "▓"
            else:
                line += "░"
        line += f"  ({sum(grid.get((wd, h), 0) for h in range(24))})"
        print(line)


def cmd_summary(db, args):
    s = db.build_session_summary(args.session_id)
    if not s:
        print(f"(no data for session {args.session_id})")
        return
    print(f"=== Session Summary: {s.get('session_id')} ===")
    skip_keys = {"top_players"}
    for key, val in s.items():
        if key in skip_keys:
            continue
        label = key.replace("_", " ").title()
        print(f"  {label}: {val}")
    top = s.get("top_players", [])
    if top:
        print("\n=== Top Players ===")
        format_table(top, ["name", "count"])


def cmd_backfill(db, args):
    n_players = db.backfill_players()
    n_summaries = db.backfill_session_summaries()
    print(f"Backfilled {n_players} players, {n_summaries} session summaries")


def cmd_merge(db, args):
    counts = db.merge_from(args.src_db)
    print(f"Merged from {args.src_db}:")
    for k, v in counts.items():
        print(f"  {k}: {v}")


def _add_user_option(parser):
    """Attach --user to every subcommand so it can be given after the command."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for sub in action.choices.values():
                sub.add_argument(
                    "--user",
                    type=int,
                    help="Target user UIN (default: auto-detect)",
                )


def _print_users(plugin_dir):
    users = list_users(plugin_dir)
    if users:
        print("Available user databases:")
        for uin, path in users:
            print(f"  uin={uin}  {path}")
    else:
        print("No per-user databases found.")
        legacy = Path(plugin_dir) / DEFAULT_DB_NAME
        if legacy.exists():
            print(f"Legacy database exists: {legacy}")


def build_parser():
    parser = argparse.ArgumentParser(description="MWRC Chat Log Viewer")
    subparsers = parser.add_subparsers(dest="command", help="Command")

    # history command
    history_parser = subparsers.add_parser("history", help="Show message history")
    history_parser.add_argument("--limit", type=int, default=50)
    history_parser.add_argument("--player", type=str)
    history_parser.add_argument("--since", type=str)
    history_parser.add_argument("--until", type=str)
    history_parser.add_argument("--type", type=str)
    history_parser.add_argument("--room", type=int)
    history_parser.add_argument("--session", type=int)
    history_parser.add_argument("--session-type", type=str, choices=["room", "team"])
    history_parser.add_argument("--direction", type=str, choices=["incoming", "outgoing", "all"])

    # search command
    search_parser = subparsers.add_parser("search", help="Search messages")
    search_parser.add_argument("keyword", type=str)
    search_parser.add_argument("--limit", type=int, default=100)
    search_parser.add_argument("--player", type=str)
    search_parser.add_argument("--since", type=str)
    search_parser.add_argument("--until", type=str)
    search_parser.add_argument("--type", type=str)
    search_parser.add_argument("--room", type=int)
    search_parser.add_argument("--session", type=int)
    search_parser.add_argument("--session-type", type=str, choices=["room", "team"])
    search_parser.add_argument("--direction", type=str, choices=["incoming", "outgoing", "all"])

    # stats command
    stats_parser = subparsers.add_parser("stats", help="Show statistics")
    stats_parser.add_argument("--player", type=str)
    stats_parser.add_argument("--since", type=str)
    stats_parser.add_argument("--until", type=str)
    stats_parser.add_argument("--type", type=str)
    stats_parser.add_argument("--room", type=int)
    stats_parser.add_argument("--session", type=int)
    stats_parser.add_argument("--session-type", type=str, choices=["room", "team"])

    # top command
    top_parser = subparsers.add_parser("top", help="Show top players")
    top_parser.add_argument("--limit", type=int, default=10)
    top_parser.add_argument("--since", type=str)
    top_parser.add_argument("--until", type=str)
    top_parser.add_argument("--type", type=str)
    top_parser.add_argument("--room", type=int)
    top_parser.add_argument("--session", type=int)
    top_parser.add_argument("--session-type", type=str, choices=["room", "team"])

    # export command
    export_parser = subparsers.add_parser("export", help="Export chat logs")
    export_parser.add_argument("--format", type=str, required=True, choices=["csv", "json"])
    export_parser.add_argument("--output", type=str, required=True)
    export_parser.add_argument("--player", type=str)
    export_parser.add_argument("--since", type=str)
    export_parser.add_argument("--until", type=str)
    export_parser.add_argument("--type", type=str)
    export_parser.add_argument("--room", type=int)
    export_parser.add_argument("--session", type=int)
    export_parser.add_argument("--session-type", type=str, choices=["room", "team"])
    export_parser.add_argument("--direction", type=str, choices=["incoming", "outgoing", "all"])

    # count command
    count_parser = subparsers.add_parser("count", help="Count messages")
    count_parser.add_argument("--since", type=str)
    count_parser.add_argument("--until", type=str)
    count_parser.add_argument("--type", type=str)
    count_parser.add_argument("--room", type=int)
    count_parser.add_argument("--session", type=int)
    count_parser.add_argument("--session-type", type=str, choices=["room", "team"])
    count_parser.add_argument("--direction", type=str, choices=["incoming", "outgoing", "all"])

    # rooms command
    subparsers.add_parser("rooms", help="List all rooms")

    # room-info command
    room_info_parser = subparsers.add_parser("room-info", help="Show room details")
    room_info_parser.add_argument("room_id", type=int)

    # sessions command
    sessions_parser = subparsers.add_parser("sessions", help="List all sessions")
    sessions_parser.add_argument("--room", type=int)
    sessions_parser.add_argument("--session-type", type=str, choices=["room", "team"])

    # session-info command
    session_info_parser = subparsers.add_parser("session-info", help="Show session details")
    session_info_parser.add_argument("session_id", type=int)

    # events command
    events_parser = subparsers.add_parser("events", help="List room/team events")
    events_parser.add_argument("--room", type=int)
    events_parser.add_argument("--session", type=int)
    events_parser.add_argument("--session-type", type=str, choices=["room", "team"])

    # players command
    players_parser = subparsers.add_parser("players", help="List or search players")
    players_parser.add_argument("--query", type=str, help="Search by name (LIKE match)")

    # player-info command
    player_info_parser = subparsers.add_parser("player-info", help="Show player details")
    player_info_parser.add_argument("uin", type=int)

    # relationships command
    rel_parser = subparsers.add_parser("relationships", help="Show private-chat pair counts")
    rel_parser.add_argument("--since", type=str)
    rel_parser.add_argument("--until", type=str)
    rel_parser.add_argument("--limit", type=int, default=100)

    # vacuum command
    subparsers.add_parser("vacuum", help="Run VACUUM and show resulting DB size")

    # backup command
    backup_parser = subparsers.add_parser("backup", help="Create a WAL-safe DB backup")
    backup_parser.add_argument("--dir", type=str, help="Destination directory")

    # prune command
    prune_parser = subparsers.add_parser("prune", help="Delete old messages")
    prune_parser.add_argument("days", type=int, help="Retention period in days")
    prune_parser.add_argument("--dry-run", action="store_true", help="Count only, do not delete")

    # db-stats command
    subparsers.add_parser("db-stats", help="Show database statistics")

    # heatmap command
    heatmap_parser = subparsers.add_parser("heatmap", help="Activity heatmap (weekday x hour)")
    heatmap_parser.add_argument("--since", type=str)
    heatmap_parser.add_argument("--until", type=str)
    heatmap_parser.add_argument("--type", type=str)
    heatmap_parser.add_argument("--room", type=int)
    heatmap_parser.add_argument("--session", type=int)
    heatmap_parser.add_argument("--session-type", type=str, choices=["room", "team"])
    heatmap_parser.add_argument("--direction", type=str, choices=["incoming", "outgoing", "all"])
    heatmap_parser.add_argument("--player", type=str)

    # summary command
    summary_parser = subparsers.add_parser("summary", help="Show session summary")
    summary_parser.add_argument("session_id", type=int)

    # backfill command
    subparsers.add_parser("backfill", help="Backfill players/summaries from existing messages")

    # merge command
    merge_parser = subparsers.add_parser(
        "merge", help="Merge messages from another per-user DB into this one"
    )
    merge_parser.add_argument(
        "src_db", help="Path to the source DB file (same account, other device)"
    )

    _add_user_option(parser)
    return parser


def run_cli(args):
    parser = build_parser()

    if not args:
        parser.print_help()
        return

    parsed = parser.parse_args(args)

    if not parsed.command:
        parser.print_help()
        return

    plugin_dir = PLUGIN_DIR

    if parsed.user is not None:
        db_path = db_path_for_uin(plugin_dir, parsed.user)
        if not Path(db_path).exists():
            print(f"No database found for user {parsed.user}.")
            _print_users(plugin_dir)
            return
    else:
        db_path = resolve_db_path(plugin_dir)
        if db_path is None:
            print("Could not determine which user database to use.")
            _print_users(plugin_dir)
            return

    db = ChatDB(db_path)
    try:
        match parsed.command:
            case "history":
                cmd_history(db, parsed)
            case "search":
                cmd_search(db, parsed, parsed.keyword)
            case "stats":
                cmd_stats(db, parsed)
            case "top":
                cmd_top(db, parsed)
            case "export":
                cmd_export(db, parsed, parsed.format, parsed.output)
            case "count":
                cmd_count(db, parsed)
            case "rooms":
                cmd_rooms(db, parsed)
            case "room-info":
                cmd_room_info(db, parsed, parsed.room_id)
            case "sessions":
                cmd_sessions(db, parsed)
            case "session-info":
                cmd_session_info(db, parsed, parsed.session_id)
            case "events":
                cmd_events(db, parsed)
            case "players":
                cmd_players(db, parsed)
            case "player-info":
                cmd_player_info(db, parsed)
            case "relationships":
                cmd_relationships(db, parsed)
            case "vacuum":
                cmd_vacuum(db, parsed)
            case "backup":
                cmd_backup(db, parsed)
            case "prune":
                cmd_prune(db, parsed)
            case "db-stats":
                cmd_db_stats(db, parsed)
            case "heatmap":
                cmd_heatmap(db, parsed)
            case "summary":
                cmd_summary(db, parsed)
            case "backfill":
                cmd_backfill(db, parsed)
            case "merge":
                cmd_merge(db, parsed)
            case _:
                parser.print_help()
    finally:
        db.close()


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="chatrecorder",
        description="Browse a recorded Mini World chat log (CLI, Textual TUI or Flet GUI)",
    )
    parser.add_argument(
        "mode",
        nargs="?",
        choices=["cli", "gui", "tui", "textual"],
        default="cli",
        help="cli (default), tui/textual (Textual viewer) or gui (Flet window)",
    )
    parser.add_argument("--user", type=int, help="Target user UIN (default: auto-detect)")
    parser.add_argument("rest", nargs=argparse.REMAINDER, help="Arguments for the cli subcommand")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)

    if args.mode == "cli":
        run_cli(args.rest)
        return 0

    if args.mode == "gui":
        import flet as ft

        from .gui import app as gui_app

        if args.user is not None:
            gui_app._gui_db_path_override = str(db_path_for_uin(PLUGIN_DIR, args.user))
        ft.run(gui_app.main, view=ft.AppView.FLET_APP)
        return 0

    users = list_users(PLUGIN_DIR)
    if args.user is None and len(users) > 1:
        print("Multiple user databases found, specify one with --user:")
        for uin, path in users:
            print(f"  uin={uin}  {path}")
        return 1

    db_path = resolve_db_path(PLUGIN_DIR, uin=args.user)
    if db_path is None:
        db_path = str(PLUGIN_DIR / DEFAULT_DB_NAME)

    if args.mode == "tui":
        from loguru import logger

        logger.warning("tui mode is deprecated; use 'chatrecorder textual' instead")
        from .tui import ChatLogTUI

        ChatLogTUI(db_path).run()
        return 0

    from .tui_textual import run_tui

    run_tui(db_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
