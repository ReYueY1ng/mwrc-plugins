local AsyncUIEvent = {}

AsyncUIEvent.events = {}

AsyncUIEvent.CUSTOMUI_ID_BASE = 110000
AsyncUIEvent.CUSTOMUI_ID_MAX = 110999
AsyncUIEvent.THROTTLED_TASKIDS = {
    [10015] = true, -- CUSTOMUI_SETTEXT (旧路径)
    [10016] = true, -- CUSTOMUI_SETTEXTURE
    [10017] = true, -- CUSTOMUI_SETSIZE
    [10018] = true, -- CUSTOMUI_SETFONTSIZE
    [10019] = true, -- CUSTOMUI_SETCOLOR
    [10022] = true, -- CUSTOMUI_ROTATEELEMENT
    [10023] = true, -- CUSTOMUI_SETELEMENTALPHA
    [10025] = true, -- CUSTOMUI_SETELEMENTPOSITION
    [10032] = true, -- CUSTOMUI_SLIDEPOS
    [10033] = true, -- CUSTOMUI_SLIDEDIR
}

function AsyncUIEvent:_is_customui_id(taskid)
    if AsyncUIEvent.THROTTLED_TASKIDS[taskid] then
        return true
    end
    return taskid >= AsyncUIEvent.CUSTOMUI_ID_BASE and taskid <= AsyncUIEvent.CUSTOMUI_ID_MAX
end

function AsyncUIEvent:pushOneEvent(item, dsm)
    -- 重组过滤后的批量, 走原拆包逻辑
    local service, method, methodtype
    local imsgid = item.i
    service, method, methodtype = dsm:GetMethod(imsgid)
    if Service and service and method and item.p then
        if StaticMeathordNum then
            StaticMeathordNum(imsgid, method, item.p)
        end
        if methodtype == DevApiMType.HostAndClient then
            pcall(Service[service][method], Service[service], false, unpack(item.p))
        else
            pcall(Service[service][method], Service[service], unpack(item.p))
        end
    end
end

function AsyncUIEvent:OnEnable()
    -- 主路径: UGC 3.0 批量消息 (HOST_UGC_MERGEMSGID=8) 由 DataSycMgr:ReciveMsgForClient
    -- 拆包分发, CustomUI 消息 ID = 11xxxx。这是客机节流的唯一正确 hook 点。
    local dsm = UGCClassList.DataSycMgr
    local dsm_ok = false
    if dsm and type(dsm.ReciveMsgForClient) == "function" then
        dsm_ok = true
        self.dsm = dsm
        self._orig_recv_client = dsm.ReciveMsgForClient
        dsm.ReciveMsgForClient = function(self, msgid, paramjson)
            if msgid == SSTASKID.HOST_UGC_MERGEMSGID then
                -- 批量: 拆包后逐条节流 CustomUI 消息, 其余原样处理
                local savedatamgr = self.m_savedatamgr
                local tab = savedatamgr and savedatamgr:__ForMatJson2table(paramjson) or {}
                local len = #tab
                if len == 0 then
                    return AsyncUIEvent._orig_recv_client(self, msgid, paramjson)
                end
                for _, v in ipairs(tab) do
                    if AsyncUIEvent:_is_customui_id(v.i) then
                        AsyncUIEvent.events[#AsyncUIEvent.events + 1] = v
                    end
                end
                return
            end
            if AsyncUIEvent:_is_customui_id(msgid) then
                local tab = self.m_savedatamgr and self.m_savedatamgr:__ForMatJson2table(paramjson) or {}
                AsyncUIEvent.events[#AsyncUIEvent.events + 1] = { i = msgid, p = tab }
            else
                return AsyncUIEvent._orig_recv_client(self, msgid, paramjson)
            end
        end
    end

    if not dsm_ok then
        MWRCWebSocket:sendPrintWithTag('AsyncUIEvent', 'DataSycMgr.ReciveMsgForClient not found')
        return false
    end

    -- 统计上报定时器

    local function onUpdate()
        local len = #self.events
        if len > 0 then
            local dsm = UGCGetInst("DataSycMgr")
            local beforetime = CommonUtil:GetTimeStampMS()
            for _ = 1, len do
                self:pushOneEvent(table.remove(self.events, 1), dsm)
                local totaltime = CommonUtil:GetTimeStampMS() - beforetime
                if totaltime > 1 then
                    MWRCWebSocket:sendPrintWithTag('AsyncUIEvent', 'time > 1 (' .. tostring(totaltime) .. ')')
                    break
                end
            end
        end
    end
    self.seq = GameTickMgr:RegisterFrameUpdate(function()
        local ok, ret = pcall(onUpdate)
        if not ok then
            MWRCWebSocket:sendPrintWithTag('AsyncUIEvent', 'Error: ' .. ret)
        end
    end)

    return true
end

function AsyncUIEvent:OnDisable()
    local dsm = UGCClassList.DataSycMgr
    if dsm and self._orig_recv_client then
        dsm.ReciveMsgForClient = self._orig_recv_client
    end
    if self.seq then
        GameTickMgr:UnregisterFrameUpdate(self.seq)
    end
end

return AsyncUIEvent
