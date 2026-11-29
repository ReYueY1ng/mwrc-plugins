-- ChatRecorder Client Plugin
-- Hooks game events and sends to MWRC server

local ChatRecorder = {}
local cjson = require("cjson")
local genv = _G

ChatRecorder.name = "ChatRecorder"

function ChatRecorder:OnLoad()
    -- Data initialization only
    self.last_room_id = 0
    self.last_team_id = 0
    self.room_name_cache = {}
    return true
end

function ChatRecorder:OnEnable()
    -- Save original ReqSendChatMessage before replacing
    self._original_req_send = genv.ReqSendChatMessage

    -- Hook ReqSendChatMessage for outgoing friend messages
    if genv.ReqSendChatMessage then
        genv.ReqSendChatMessage = function(src_uin, des_uin, text, showType, extend)
            local friend_name = tostring(des_uin)
            if GetFriendDataByUin then
                local fridData = GetFriendDataByUin(des_uin)
                if fridData and fridData.name and fridData.name ~= "" then
                    friend_name = fridData.name
                end
            end
            -- Send to MWRC server
            if MWRCWebSocket then
                MWRCWebSocket:send(cjson.encode({
                    type = "send_friend_msg",
                    src_uin = src_uin,
                    des_uin = des_uin,
                    message = text,
                    showType = showType,
                    friend_name = friend_name,
                }))
            end
            -- Call original function
            return self._original_req_send(src_uin, des_uin, text, showType, extend)
        end
    end

    -- Hook MiniBase_LeaveGame for room exit events
    if SandboxLua and SandboxLua.eventDispatcher then
        self._exit_room_handle = SandboxLua.eventDispatcher:SubscribeEvent(nil, "MiniBase_PreLeaveGame", nil, function()
            if MWRCWebSocket then
                local room_id = 0
                if CurWorld and CurWorld.getOWID then
                    room_id = CurWorld:getOWID() or 0
                end
                MWRCWebSocket:send(cjson.encode({
                    type = "room_event",
                    action = "exit_room",
                    room_id = room_id
                }))
            end
        end)
    end

    self._original_add_friend = genv.AddOrUpdateMyFriend
    if self._original_add_friend then
        genv.AddOrUpdateMyFriend = function(fridData)
            local result = self._original_add_friend(fridData)
            if MWRCWebSocket and fridData then
                local uin = fridData.uin or 0
                local is_online = fridData.is_online or false
                local prev = self._friend_online_status[uin]

                if prev ~= nil and prev ~= is_online then
                    MWRCWebSocket:send(cjson.encode({
                        type = "friend_status",
                        uin = uin,
                        playername = fridData.name or "",
                        is_online = is_online,
                    }))
                end
                self._friend_online_status[uin] = is_online

                MWRCWebSocket:send(cjson.encode({
                    type = "friend_event",
                    action = "add_or_update",
                    uin = uin,
                    playername = fridData.name or "",
                    is_online = is_online,
                }))
            end
            return result
        end
    end

    self._original_remove_friend = genv.RemoveMyFriend
    if self._original_remove_friend then
        genv.RemoveMyFriend = function(uin)
            local un = tonumber(uin) or 0
            if MWRCWebSocket and un > 0 then
                MWRCWebSocket:send(cjson.encode({
                    type = "friend_event",
                    action = "remove",
                    uin = uin,
                }))
                self._friend_online_status[uin] = nil
            end
            return self._original_remove_friend(uin)
        end
    end

    self._friend_online_status = {}

    -- Track room changes
    self._original_ccfe = genv.ChatContentFrameEvent
    if self._original_ccfe then
        genv.ChatContentFrameEvent = function(...)
            local args = {...}
            -- Check for room change
            if CurWorld and CurWorld.getOWID then
                local current_room_id = CurWorld:getOWID() or 0
                if current_room_id ~= self.last_room_id and current_room_id > 0 then
                    -- Room changed, send enter event
                    if MWRCWebSocket then
                        local room_name = ""
                        if genv.RoomInteractiveData then
                            room_name = genv.RoomInteractiveData.curRoomName
                                or genv.RoomInteractiveData.curInRoomName
                                or ""
                        end
                        MWRCWebSocket:send(cjson.encode({
                            type = "room_event",
                            action = "enter_room",
                            room_id = current_room_id,
                            room_name = room_name,
                        }))
                    end
                    self.last_room_id = current_room_id
                end
            end
            -- Call original function
            return self._original_ccfe(...)
        end
    end

    -- Hook incoming team chat messages
    if SandboxLua and SandboxLua.eventDispatcher then
        self._team_msg_handle = SandboxLua.eventDispatcher:SubscribeEvent(nil, "ON_TEAM_MSG_RECIVE", nil, function(context)
            if not MWRCWebSocket then return end
            local ok, paramData = pcall(function() return context:GetParamData() end)
            if not ok or not paramData then return end
            local strdata = paramData.data
            if not strdata then return end
            local ret, data = pcall(function() return cjson.decode(strdata) end)
            if not ret or not data or not data.msg then return end
            local msg = data.msg
            local team_id = 0
            if GetInst and AccountManager then
                local teamup_service = GetInst("TeamupService")
                if teamup_service and teamup_service.GetTeamID then
                    team_id = teamup_service:GetTeamID() or 0
                end
            end
            MWRCWebSocket:send(cjson.encode({
                type = "chat",
                uin = msg.uin or 0,
                playername = msg.nickName or tostring(msg.uin or 0),
                message = msg.text or "",
                msgtype = 3,
                team_id = team_id,
                time = msg.time or 0,
            }))
        end)
    end

    -- Hook incoming group chat messages
    if SandboxLua and SandboxLua.eventDispatcher then
        self._group_msg_handle = SandboxLua.eventDispatcher:SubscribeEvent(nil, "ON_GROUPCHAT_MSG_RECIVE", nil, function(context)
            if not MWRCWebSocket then return end
            local ok, paramData = pcall(function() return context:GetParamData() end)
            if not ok or not paramData then return end
            local uin = paramData.uin or 0
            local groupid = paramData.groupid
            if not groupid then return end

            -- Read last message from friendservice.groupmsg data
            local message = ""
            local time_val = 0
            local playername = tostring(uin)
            pcall(function()
                if genv.friendservice and genv.friendservice.groupmsg
                    and genv.friendservice.groupmsg.msg
                    and genv.friendservice.groupmsg.msg[groupid] then
                    local msglist = genv.friendservice.groupmsg.msg[groupid].list
                    if msglist and #msglist > 0 then
                        local last = msglist[#msglist]
                        message = last.text or ""
                        time_val = last.time or 0
                        uin = last.uin or uin
                    end
                end
                -- Resolve playername from groupmembers cache
                if genv.friendservice and genv.friendservice.groupmembers
                    and genv.friendservice.groupmembers[uin] then
                    local m = genv.friendservice.groupmembers[uin]
                    if m.name and m.name ~= "" then
                        playername = m.name
                    end
                end
            end)

            if message == "" then return end

            local room_id = 0
            local room_name = ""
            if CurWorld and CurWorld.getOWID then
                room_id = CurWorld:getOWID() or 0
            end
            if genv.RoomInteractiveData then
                room_name = genv.RoomInteractiveData.curRoomName
                    or genv.RoomInteractiveData.curInRoomName
                    or ""
            end

            MWRCWebSocket:send(cjson.encode({
                type = "group_chat",
                uin = uin,
                playername = playername,
                message = message,
                room_id = room_id,
                room_name = room_name,
                time = time_val,
            }))
        end)
    end

    -- Hook outgoing team chat messages (delayed until TeamupChatDataManager is initialized)
    self._hook_team_chat_timer = threadpool:timer(5000, 1, function()
        if not GetInst then return end
        local teamup_chat_dm = GetInst("TeamupChatDataManager")
        if not teamup_chat_dm or self._original_req_team_chat then return end
        self._original_req_team_chat = teamup_chat_dm.reqTeamChat
        teamup_chat_dm.reqTeamChat = function(dm_self, data, call_back)
            if MWRCWebSocket and data and data.message and data.message ~= "" then
                local team_id = 0
                local teamup_service = GetInst("TeamupService")
                if teamup_service and teamup_service.GetTeamID then
                    team_id = teamup_service:GetTeamID() or 0
                end
                MWRCWebSocket:send(cjson.encode({
                    type = "chat",
                    uin = AccountManager and AccountManager:getUin() or 0,
                    playername = "",
                    message = data.message,
                    msgtype = 3,
                    team_id = team_id,
                }))
            end
            return self._original_req_team_chat(dm_self, data, call_back)
        end
        if self._hook_team_chat_timer then
            threadpool:kick(self._hook_team_chat_timer)
            self._hook_team_chat_timer = nil
        end
    end)

    -- Hook outgoing group chat messages (wrap global ReqSendGroupChatMessage)
    self._original_req_group_chat = genv.ReqSendGroupChatMessage
    if genv.ReqSendGroupChatMessage then
        genv.ReqSendGroupChatMessage = function(groupid, text, shareData, extendType, callback, extend)
            if MWRCWebSocket and text and text ~= "" then
                local uin = AccountManager and AccountManager:getUin() or 0
                local playername = ""
                if genv.friendservice and genv.friendservice.groupmembers
                    and genv.friendservice.groupmembers[uin] then
                    local m = genv.friendservice.groupmembers[uin]
                    if m.name and m.name ~= "" then
                        playername = m.name
                    end
                end
                local room_id = 0
                local room_name = ""
                if CurWorld and CurWorld.getOWID then
                    room_id = CurWorld:getOWID() or 0
                end
                if genv.RoomInteractiveData then
                    room_name = genv.RoomInteractiveData.curRoomName
                        or genv.RoomInteractiveData.curInRoomName
                        or ""
                end
                MWRCWebSocket:send(cjson.encode({
                    type = "group_chat",
                    uin = uin,
                    playername = playername,
                    message = text,
                    room_id = room_id,
                    room_name = room_name,
                }))
            end
            return self._original_req_group_chat(groupid, text, shareData, extendType, callback, extend)
        end
    end

    -- Hook room member enter/leave via OnPlayerEnter/OnPlayerLeave globals
    self._original_on_player_enter = genv.OnPlayerEnter
    if genv.OnPlayerEnter then
        genv.OnPlayerEnter = function(uin, nickname, fromSrc)
            if MWRCWebSocket then
                local room_id = 0
                if CurWorld and CurWorld.getOWID then
                    room_id = CurWorld:getOWID() or 0
                end
                local room_name = ""
                if genv.RoomInteractiveData then
                    room_name = genv.RoomInteractiveData.curRoomName
                        or genv.RoomInteractiveData.curInRoomName
                        or ""
                end
                MWRCWebSocket:send(cjson.encode({
                    type = "room_member_join",
                    room_id = room_id,
                    room_name = room_name,
                    uin = tonumber(uin) or 0,
                    playername = tostring(nickname or uin),
                }))
            end
            if self._original_on_player_enter then
                return self._original_on_player_enter(uin, nickname, fromSrc)
            end
        end
    end

    self._original_on_player_leave = genv.OnPlayerLeave
    if genv.OnPlayerLeave then
        genv.OnPlayerLeave = function(uin)
            if MWRCWebSocket then
                local room_id = 0
                if CurWorld and CurWorld.getOWID then
                    room_id = CurWorld:getOWID() or 0
                end
                MWRCWebSocket:send(cjson.encode({
                    type = "room_member_leave",
                    room_id = room_id,
                    uin = tonumber(uin) or 0,
                }))
            end
            if self._original_on_player_leave then
                return self._original_on_player_leave(uin)
            end
        end
    end

    -- Track team state changes
    self._check_timer = threadpool:timer(2147483647, 1, function()
        if not GetInst or not AccountManager then return end

        local current_team_id = 0
        local teamup_service = GetInst("TeamupService")
        if teamup_service and teamup_service.IsInTeam then
            if teamup_service:IsInTeam(AccountManager:getUin()) then
                if teamup_service.GetTeamID then
                    current_team_id = teamup_service:GetTeamID() or 0
                end
            end
        end

        if current_team_id ~= self.last_team_id then
            if MWRCWebSocket then
                if current_team_id > 0 and self.last_team_id == 0 then
                    -- Joined a team
                    MWRCWebSocket:send(cjson.encode({
                        type = "team_event",
                        action = "join_team",
                        team_id = current_team_id
                    }))
                elseif current_team_id == 0 and self.last_team_id > 0 then
                    -- Left a team
                    MWRCWebSocket:send(cjson.encode({
                        type = "team_event",
                        action = "leave_team",
                        team_id = self.last_team_id
                    }))
                end
            end
            self.last_team_id = current_team_id
        end
    end)

    -- Track account switches: the game does not reconnect when the user
    -- switches accounts, so poll the current UIN and re-announce it to the
    -- server (server splits storage per user based on the init event).
    --
    -- IMPORTANT: threadpool:tick() is a PER-FRAME callback in the Mini World
    -- sandbox — its second argument is NOT an interval (decompiled
    -- threadpool.lua stores it in the frame_callback tuple, but update() only
    -- invokes cb[2](env.c) every frame). Using tick(fn, 5000) here made the
    -- UIN poll run every frame and send_friend_list() fire every 60 frames
    -- (~1-3s), which hammered the server with full friend-list syncs and
    -- forced disk writes every ~3 seconds. threadpool:timer() takes
    -- duration/interval in SECONDS: timer(huge, 5, fn) polls every 5s and the
    -- friend list below resyncs every 60*5s = 5 minutes.
    self.last_uin = 0
    if AccountManager and AccountManager.getUin then
        self.last_uin = tonumber(AccountManager:getUin()) or 0
    end
    self._list_ticks = 0
    self._uin_timer = threadpool:timer(2147483647, 5, function()
        if not AccountManager or not AccountManager.getUin then return end
        local cur = tonumber(AccountManager:getUin()) or 0
        if cur ~= 0 and cur ~= 1 and cur ~= self.last_uin then
            self.last_uin = cur
            if MWRCWebSocket then
                MWRCWebSocket:send(cjson.encode({
                    type = "account_switch",
                    uin = cur,
                }))
            end
        end

        -- Resync the friend list periodically so the server can reconcile
        -- friends who disappear from the list (e.g. when they delete us).
        self._list_ticks = self._list_ticks + 1
        if self._list_ticks >= 60 then
            self._list_ticks = 0
            self:send_friend_list()
        end
    end)

    self:send_friend_list()
    self:send_history_messages()

    return true
end

function ChatRecorder:send_friend_list()
    if not genv.friendservice or not genv.friendservice.myfriends then return end
    if not MWRCWebSocket then return end

    local list = {}
    for _, fridData in ipairs(genv.friendservice.myfriends) do
        -- DEBUG: dump all fields of the first friend (remove after inspecting)
        if not self._friend_fields_dumped then
            self._friend_fields_dumped = true
            local fields = {}
            for k, v in pairs(fridData) do
                table.insert(fields, k .. "=" .. tostring(v))
            end
            table.sort(fields)
            print("[ChatRecorder] friend fields: " .. table.concat(fields, ", "))
        end

        local uin = fridData.uin or 0
        local is_online = fridData.is_online or false
        self._friend_online_status[uin] = is_online
        local entry = {
            uin = uin,
            playername = fridData.name or "",
            is_online = is_online,
        }
        -- lastLoginTime is populated by GroupPullFriendInfo after initial load
        if fridData.lastLoginTime and fridData.lastLoginTime > 0 then
            entry.last_login_time = fridData.lastLoginTime
        end
        table.insert(list, entry)
    end

    MWRCWebSocket:send(cjson.encode({
        type = "friend_list",
        friends = list,
    }))
end

function ChatRecorder:send_history_messages()
    if not genv.friendservice or not genv.friendservice.chatMessages then return end
    if not MWRCWebSocket then return end

    local messages = {}
    for friend_uin, msglist in pairs(genv.friendservice.chatMessages) do
        if type(msglist) == "table" then
            for _, msg in ipairs(msglist) do
                if msg and msg.text and msg.text ~= "" then
                    local sender_uin = msg.uin or 0
                    local friend_name = tostring(friend_uin)
                    if GetFriendDataByUin then
                        local fridData = GetFriendDataByUin(tonumber(friend_uin))
                        if fridData and fridData.name and fridData.name ~= "" then
                            friend_name = fridData.name
                        end
                    end
                    table.insert(messages, {
                        uin = sender_uin,
                        friend_uin = tonumber(friend_uin) or 0,
                        friend_name = friend_name,
                        message = msg.text,
                        time = msg.time or 0,
                    })
                end
            end
        end
    end

    if #messages > 0 then
        MWRCWebSocket:send(cjson.encode({
            type = "friend_history",
            messages = messages,
        }))
    end
end

function ChatRecorder:OnDisable()
    if self._original_req_send then
        genv.ReqSendChatMessage = self._original_req_send
        self._original_req_send = nil
    end

    if self._original_add_friend then
        genv.AddOrUpdateMyFriend = self._original_add_friend
        self._original_add_friend = nil
    end

    if self._original_remove_friend then
        genv.RemoveMyFriend = self._original_remove_friend
        self._original_remove_friend = nil
    end

    if self._exit_room_handle then
        SandboxLua.eventDispatcher:UnsubscribeEvent(self._exit_room_handle)
        self._exit_room_handle = nil
    end

    if self._team_msg_handle then
        SandboxLua.eventDispatcher:UnsubscribeEvent(nil, "ON_TEAM_MSG_RECIVE", self._team_msg_handle)
        self._team_msg_handle = nil
    end

    if self._hook_team_chat_timer then
        threadpool:kick(self._hook_team_chat_timer)
        self._hook_team_chat_timer = nil
    end

    if self._original_req_team_chat then
        local teamup_chat_dm = GetInst and GetInst("TeamupChatDataManager")
        if teamup_chat_dm then
            teamup_chat_dm.reqTeamChat = self._original_req_team_chat
        end
        self._original_req_team_chat = nil
    end

    if self._group_msg_handle then
        SandboxLua.eventDispatcher:UnsubscribeEvent(nil, "ON_GROUPCHAT_MSG_RECIVE", self._group_msg_handle)
        self._group_msg_handle = nil
    end

    if self._original_req_group_chat then
        genv.ReqSendGroupChatMessage = self._original_req_group_chat
        self._original_req_group_chat = nil
    end

    if self._original_on_player_enter then
        genv.OnPlayerEnter = self._original_on_player_enter
        self._original_on_player_enter = nil
    end

    if self._original_on_player_leave then
        genv.OnPlayerLeave = self._original_on_player_leave
        self._original_on_player_leave = nil
    end

    if self._check_timer then
        threadpool:kick(self._check_timer)
        self._check_timer = nil
    end

    if self._uin_timer then
        threadpool:kick(self._uin_timer)
        self._uin_timer = nil
    end

    if self._original_ccfe then
        genv.ChatContentFrameEvent = self._original_ccfe
        self._original_ccfe = nil
    end

    return true
end

function ChatRecorder:OnUnload()
    return true
end

return ChatRecorder
