import contextlib
import os
from datetime import UTC, datetime
from pathlib import Path

from mwrc.api import BasePlugin, logger, subscribe, unsubscribe

from .db import (
    ChatDB,
    _ts_from_unix,
    _utc_now,
    classify_chat_type,
    db_path_for_uin,
    list_users,
    migrate_legacy_single_db,
)
from .paths import PLUGIN_DIR


class ChatRecorderPlugin(BasePlugin):
    name = "ChatRecorder"

    def on_enable(self):
        subscribe("init", self.on_init)
        subscribe("account_switch", self.on_init)
        subscribe("chat", self.on_chat)
        subscribe("send_friend_msg", self.on_send_friend_msg)
        subscribe("room_event", self.on_room_event)
        subscribe("team_event", self.on_team_event)
        subscribe("friend_list", self.on_friend_list)
        subscribe("friend_event", self.on_friend_event)
        subscribe("friend_status", self.on_friend_status)
        subscribe("friend_history", self.on_friend_history)
        subscribe("room_member_join", self.on_room_member_join)
        subscribe("room_member_leave", self.on_room_member_leave)
        subscribe("group_chat", self.on_group_chat)

        self.current_uin: int = 0
        self.chatdb: ChatDB | None = None

        self.last_room_id = 0
        self.last_room_name = ""
        self.last_team_id = 0
        self.last_active_room_session_id = None
        self.last_active_team_session_id = None

        # Hot-reload recovery: if exactly one per-user DB exists, assume the
        # same user is still connected (no new "init" will arrive after a
        # reload). With zero or multiple DBs we wait for the next init event.
        self._reopen_last_user()

        try:
            from .http_api import start_http_api

            self._http_api_handle = start_http_api()
        except Exception:
            logger.exception("ChatRecorder: failed to start http_api")

        logger.info("ChatRecorder enabled")

    def on_disable(self):
        for handle in self.subs:
            unsubscribe(handle)
        self.subs.clear()

        if getattr(self, "_http_api_handle", None):
            try:
                from .http_api import stop_http_api

                stop_http_api(self._http_api_handle)
            except Exception:
                logger.exception("ChatRecorder: failed to stop http_api")

        if self.chatdb:
            self.chatdb.close_active_sessions()
            self.chatdb.close()
            self.chatdb = None

        logger.info("ChatRecorder disabled")

    def on_init(self, data):
        try:
            uin = data.get("uin", 0)
            if not uin:
                return
            self.switch_user(uin)
        except Exception:
            logger.exception("ChatRecorder: error handling init event")

    def switch_user(self, uin):
        if self.chatdb and uin == self.current_uin:
            return
        if self.chatdb:
            self.chatdb.close_active_sessions()
            self.chatdb.close()
            self.chatdb = None
        migrate_legacy_single_db(PLUGIN_DIR, uin)
        db_path = db_path_for_uin(PLUGIN_DIR, uin)
        self.chatdb = ChatDB(db_path)
        self.current_uin = uin
        # Reset in-memory session tracking: the old account's sessions were
        # closed above; the new account's room/team state starts fresh.
        self.last_room_id = 0
        self.last_room_name = ""
        self.last_team_id = 0
        self.last_active_room_session_id = None
        self.last_active_team_session_id = None
        try:
            n_players = self.chatdb.backfill_players()
            n_summaries = self.chatdb.backfill_session_summaries()
            if n_players or n_summaries:
                logger.info(
                    f"ChatRecorder: backfilled {n_players} players, "
                    f"{n_summaries} session summaries for uin {uin}"
                )
        except Exception:
            logger.exception("ChatRecorder: backfill failed")
        logger.info(f"ChatRecorder: switched to user {uin} (db={Path(db_path).name})")

    def _reopen_last_user(self):
        users = list_users(PLUGIN_DIR)
        if len(users) == 1:
            uin, db_path = users[0]
            self.chatdb = ChatDB(db_path)
            self.current_uin = uin
            logger.info(f"ChatRecorder: reopened db for user {uin} after reload")
        elif len(users) > 1:
            # Pick the most recently modified DB — the active user's DB was
            # last written to when they were playing.
            best = max(users, key=lambda u: os.path.getmtime(u[1]))
            uin, db_path = best
            self.chatdb = ChatDB(db_path)
            self.current_uin = uin
            logger.info(
                f"ChatRecorder: {len(users)} user DBs found, "
                f"reopened most recent user {uin} after reload"
            )
        else:
            logger.debug("ChatRecorder: no per-user DB yet, waiting for init event")

    def on_chat(self, data):
        try:
            if not self.chatdb:
                return
            uin = data.get("uin", 0)
            playername = data.get("playername", "")
            message = data.get("message", "")
            msgtype = data.get("msgtype", 0)
            team_id = data.get("team_id", 0)

            # See db.classify_chat_type: msgtype=3 is ambiguous (team vs friend)
            # — team messages always carry team_id, friend chats don't.
            chat_type, session_type = classify_chat_type(msgtype, team_id)

            room_id = 0
            room_name = ""
            host_uin = 0

            if session_type == "team":
                session_id = self.chatdb.get_or_create_session(
                    session_type,
                    team_id=team_id,
                )
            elif session_type == "friend":
                # Friend private chats have no session (session_id=0), matching
                # send_friend_msg / friend_history handling.
                session_id = 0
            elif session_type == "room" and self.last_active_room_session_id:
                session_id = self.last_active_room_session_id
                room_id = self.last_room_id
                room_name = self.last_room_name
            else:
                room_id = data.get("room_id", 0)
                room_name = data.get("room_name", "")
                session_id = self.chatdb.get_or_create_session(
                    session_type,
                    room_id=room_id,
                )

            host_uin = data.get("host_uin", 0)

            timestamp = data.get("time", 0)
            timestamp = _ts_from_unix(timestamp) if timestamp and timestamp > 0 else None

            # Dedup friend chats: ChatContentFrameEvent can fire the same
            # message multiple times, and friend_history re-sync may re-send
            # messages already captured live. 5s window matches the original
            # has_friend_message convention.
            if session_type == "friend" and uin and message:
                ts_check = timestamp or _utc_now()
                if self.chatdb.has_similar_message(
                    uin,
                    message,
                    ts_check,
                    window_seconds=5,
                ):
                    return

            self.chatdb.insert(
                uin=uin,
                playername=playername,
                message=message,
                msgtype=msgtype,
                chat_type=chat_type,
                room_id=room_id,
                room_name=room_name,
                host_uin=host_uin,
                session_id=session_id,
                session_type=session_type,
                direction="incoming",
                # Incoming friend chats are addressed TO the account owner.
                des_uin=self.current_uin if session_type == "friend" else 0,
                timestamp=timestamp,
            )

            if uin and playername:
                with contextlib.suppress(Exception):
                    self.chatdb.upsert_player(uin, playername)
        except Exception:
            logger.exception("ChatRecorder: error handling chat event")

    def on_send_friend_msg(self, data):
        try:
            if not self.chatdb:
                return
            src_uin = data.get("src_uin", 0)
            des_uin = data.get("des_uin", 0)
            message = data.get("message", "")
            friend_name = data.get("friend_name", str(des_uin))

            if not message:
                return

            self.chatdb.insert(
                uin=src_uin,
                playername=friend_name,
                message=message,
                msgtype=1,
                chat_type=1,
                session_id=0,
                session_type="friend",
                direction="outgoing",
                des_uin=des_uin,
            )

            # NOTE: do NOT upsert src_uin here — outgoing friend messages carry
            # the RECIPIENT's name as playername (original message-table design),
            # so upserting src_uin would pollute the player registry with a
            # friend's name. The owner's real name comes from room/team messages.
            if des_uin and friend_name:
                with contextlib.suppress(Exception):
                    self.chatdb.upsert_player(des_uin, friend_name)
        except Exception:
            logger.exception("ChatRecorder: error handling send_friend_msg event")

    def on_room_event(self, data):
        try:
            if not self.chatdb:
                return
            action = data.get("action", "")
            room_id = data.get("room_id", 0)
            room_name = data.get("room_name", "")

            if action not in ("enter_room", "exit_room"):
                return

            if action == "enter_room":
                self.last_room_id = room_id
                self.last_room_name = room_name
                session_id = self.chatdb.get_or_create_session(
                    "room", room_id=room_id, room_name=room_name
                )
                self.last_active_room_session_id = session_id
                self.chatdb.insert_event(
                    room_id=room_id,
                    room_name=room_name,
                    event_type="enter_room",
                    session_id=session_id,
                )
            elif action == "exit_room":
                session_id = self.last_active_room_session_id
                if session_id:
                    self.chatdb.close_session(session_id, session_type="room")
                    self.chatdb.insert_event(
                        room_id=self.last_room_id,
                        room_name=self.last_room_name,
                        event_type="exit_room",
                        session_id=session_id,
                    )
                    try:
                        summary = self.chatdb.build_session_summary(session_id)
                        self.chatdb.save_session_summary(session_id, summary)
                    except Exception:
                        logger.exception("ChatRecorder: error building session summary")
                    self.last_active_room_session_id = None
                self.last_room_id = 0
                self.last_room_name = ""
        except Exception:
            logger.exception("ChatRecorder: error handling room_event")

    def on_team_event(self, data):
        try:
            if not self.chatdb:
                return
            action = data.get("action", "")
            team_id = data.get("team_id", 0)

            if action not in ("join_team", "leave_team"):
                return

            if action == "join_team":
                if (
                    self.last_team_id
                    and self.last_team_id != team_id
                    and self.last_active_team_session_id
                ):
                    self.chatdb.close_session(self.last_active_team_session_id, session_type="team")
                self.last_team_id = team_id
                session_id = self.chatdb.get_or_create_session("team", team_id=team_id)
                self.last_active_team_session_id = session_id
                self.chatdb.insert_event(
                    event_type="join_team",
                    session_id=session_id,
                )
            elif action == "leave_team":
                if self.last_active_team_session_id:
                    self.chatdb.close_session(self.last_active_team_session_id, session_type="team")
                    self.chatdb.insert_event(
                        event_type="leave_team",
                        session_id=self.last_active_team_session_id,
                    )
                    self.last_active_team_session_id = None
                self.last_team_id = 0
        except Exception:
            logger.exception("ChatRecorder: error handling team_event")

    def on_friend_list(self, data):
        try:
            if not self.chatdb:
                return
            friends = data.get("friends", [])
            incoming = []
            for friend in friends:
                uin = friend.get("uin", 0)
                if not uin or uin <= 0:
                    continue
                playername = friend.get("playername", "")
                is_online = friend.get("is_online", False)
                last_login_time = friend.get("last_login_time")
                self.chatdb.upsert_friend(uin, playername, is_online, last_login_time)
                with contextlib.suppress(Exception):
                    self.chatdb.upsert_player(uin, playername)
                incoming.append(uin)
            # Two-phase reconciliation: friends missing from the list across
            # consecutive syncs are treated as removed (covers "friend deleted
            # me", which fires no RemoveMyFriend call).
            self.chatdb.reconcile_friends(incoming)
            logger.debug(f"ChatRecorder: processed friend_list with {len(friends)} friends")
        except Exception:
            logger.exception("ChatRecorder: error handling friend_list event")

    def on_friend_event(self, data):
        try:
            if not self.chatdb:
                return
            action = data.get("action", "")
            uin = data.get("uin", 0)
            playername = data.get("playername", "")
            is_online = data.get("is_online", False)

            if not uin or uin <= 0:
                return

            if action == "add_or_update":
                if self.chatdb.upsert_friend(uin, playername, is_online):
                    self.chatdb.insert_friend_event(uin, playername, "add")
                    logger.debug(f"ChatRecorder: friend add_or_update uin={uin}")
                with contextlib.suppress(Exception):
                    self.chatdb.upsert_player(uin, playername)
            elif action == "remove":
                self.chatdb.insert_friend_event(uin, "", "remove")
                self.chatdb.remove_friend(uin)
                logger.debug(f"ChatRecorder: friend remove uin={uin}")
        except Exception:
            logger.exception("ChatRecorder: error handling friend_event")

    def on_friend_status(self, data):
        try:
            if not self.chatdb:
                return
            uin = data.get("uin", 0)
            playername = data.get("playername", "")
            is_online = data.get("is_online", False)

            if not uin or uin <= 0:
                return

            self.chatdb.update_friend_status(uin, is_online)
            status_str = "online" if is_online else "offline"
            self.chatdb.insert_friend_event(uin, playername, status_str)
            logger.debug(f"ChatRecorder: friend status uin={uin} {status_str}")
        except Exception:
            logger.exception("ChatRecorder: error handling friend_status")

    def on_friend_history(self, data):
        if not self.chatdb:
            return
        try:
            messages = data.get("messages", [])
            count = 0
            for msg in messages:
                uin = msg.get("uin", 0)
                friend_uin = msg.get("friend_uin", 0)
                friend_name = msg.get("friend_name", "")
                message = msg.get("message", "")
                time_val = msg.get("time", 0)

                if not message:
                    continue

                ts = datetime.fromtimestamp(time_val, tz=UTC) if time_val > 0 else datetime.now(UTC)

                if uin == friend_uin:
                    direction = "incoming"
                    # sender == friend: message is addressed TO the account
                    # owner, NOT to the friend themselves. Storing friend_uin
                    # here self-pairs (des_uin == uin) and corrupts the
                    # relationship graph.
                    des_uin = self.current_uin
                else:
                    direction = "outgoing"
                    des_uin = friend_uin
                playername = friend_name

                if self.chatdb.has_similar_message(uin, message, ts, window_seconds=5):
                    continue

                self.chatdb.insert(
                    uin=uin,
                    playername=playername,
                    message=message,
                    msgtype=1,
                    chat_type=1,
                    session_id=0,
                    session_type="friend",
                    direction=direction,
                    des_uin=des_uin,
                    timestamp=ts,
                )
                count += 1

            logger.debug(f"ChatRecorder: processed friend_history with {count} messages")
        except Exception:
            logger.exception("ChatRecorder: error handling friend_history")

    def on_room_member_join(self, data):
        try:
            if not self.chatdb:
                return
            room_id = data.get("room_id", 0)
            room_name = data.get("room_name", "")
            uin = data.get("uin", 0)
            playername = data.get("playername", "")
            session_id = self.last_active_room_session_id or 0
            self.chatdb.record_member_join(room_id, room_name, session_id, uin, playername)
            if uin and playername:
                with contextlib.suppress(Exception):
                    self.chatdb.upsert_player(uin, playername)
        except Exception:
            logger.exception("ChatRecorder: error handling room_member_join event")

    def on_room_member_leave(self, data):
        try:
            if not self.chatdb:
                return
            room_id = data.get("room_id", 0)
            uin = data.get("uin", 0)
            session_id = self.last_active_room_session_id or 0
            self.chatdb.record_member_leave(room_id, session_id, uin)
        except Exception:
            logger.exception("ChatRecorder: error handling room_member_leave event")

    def on_group_chat(self, data):
        try:
            if not self.chatdb:
                return
            uin = data.get("uin", 0)
            playername = data.get("playername", "")
            message = data.get("message", "")
            room_id = data.get("room_id", 0)
            room_name = data.get("room_name", "")
            time_val = data.get("time", 0)

            if not message:
                return

            # Reuse room session if active, otherwise create one
            if self.last_active_room_session_id:
                session_id = self.last_active_room_session_id
            else:
                session_id = self.chatdb.get_or_create_session(
                    "room",
                    room_id=room_id,
                    room_name=room_name,
                    host_uin=self.last_host_uin if hasattr(self, "last_host_uin") else 0,
                )

            timestamp = _ts_from_unix(time_val) if time_val and time_val > 0 else None

            self.chatdb.insert(
                uin=uin,
                playername=playername,
                message=message,
                msgtype=2,
                chat_type=2,
                room_id=room_id,
                room_name=room_name,
                session_id=session_id,
                session_type="room",
                direction="incoming",
                timestamp=timestamp,
            )

            if uin and playername:
                with contextlib.suppress(Exception):
                    self.chatdb.upsert_player(uin, playername)
        except Exception:
            logger.exception("ChatRecorder: error handling group_chat event")
