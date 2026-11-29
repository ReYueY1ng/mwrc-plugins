-- CustomUIThrottle — 客机 CustomUI 消息节流插件
--
-- 问题: 主机高频批量下发 SSTASKID.CUSTOMUI_* 任务 (SETTEXT/SETTEXTURE/
--       SETELEMENTPOSITION 等), 客机 Host_MergeMsg 拆包后逐条渲染,
--       一次批量 N 条 = N 次 UI 渲染调用, 主线程卡顿。
--
-- 做法: hook ScriptSupportTask:Host_MergeMsg (客机批量拆包分发处),
--       对同一 (taskid, elementid) 的消息做:
--         1) 去重 — 相同内容直接丢弃
--         2) 限频 — window_ms 窗口内同元素只放行最后一次
--       其余消息原样放行。同时 hook _G.SSTaskReceiveForPlayer 拦单条消息。
--
-- 研究用: 每 stats_report_interval_s 秒上报统计到 MWRC 服务器
--         (消息类型 customui_stats)。

local CustomUIThrottle = {}
local cjson = require("cjson")
local genv = _G

CustomUIThrottle.name = "CustomUIThrottle"

-- 需要节流的消息 ID 范围。
-- 真实 UGC 3.0 路径: DevApiCfg.services.CustomUI (ix=11) → 消息 ID = 11*10000 + 序号
--   = 110000~110999。SSTASKID.CUSTOMUI_SETTEXT=10015 是旧 ScriptSupportTask 路径。
-- 兼容旧路径: 10015/10016/10017/10018/10019/10022/10023/10025/10032/10033。
CustomUIThrottle.CUSTOMUI_ID_BASE = 110000
CustomUIThrottle.CUSTOMUI_ID_MAX = 110999
CustomUIThrottle.THROTTLED_TASKIDS = {
    [10015] = true,  -- CUSTOMUI_SETTEXT (旧路径)
    [10016] = true,  -- CUSTOMUI_SETTEXTURE
    [10017] = true,  -- CUSTOMUI_SETSIZE
    [10018] = true,  -- CUSTOMUI_SETFONTSIZE
    [10019] = true,  -- CUSTOMUI_SETCOLOR
    [10022] = true,  -- CUSTOMUI_ROTATEELEMENT
    [10023] = true,  -- CUSTOMUI_SETELEMENTALPHA
    [10025] = true,  -- CUSTOMUI_SETELEMENTPOSITION
    [10032] = true,  -- CUSTOMUI_SLIDEPOS
    [10033] = true,  -- CUSTOMUI_SLIDEDIR
}

-- 限频窗口 (毫秒)。0 = 只去重不限频。
-- 观测模式: 设 observe_only = true 则只统计不丢弃 (研究主机下发频率用)。
-- 时间来源: 全局环境无 os.timeMs, 用 CommonUtil:getSystemTick() (毫秒)。
CustomUIThrottle.config = {
    window_ms = 100,
    stats_report_interval_s = 5,
    observe_only = true,
}

local function now_ms()
    -- CommonUtil:getSystemTick 是 C++ 全局 (毫秒)。兜底 os.clock (秒级浮点, ×1000)。
    if CommonUtil and CommonUtil.getSystemTick then
        return CommonUtil:getSystemTick()
    end
    if os.clock then
        return math.floor(os.clock() * 1000)
    end
    return os.time() * 1000
end

-- 内部状态
CustomUIThrottle._last_payload = {}
CustomUIThrottle._last_time = {}
CustomUIThrottle._stats = { total = 0, passed = 0, dropped_dup = 0, dropped_rate = 0, by_task = {} }

local function element_key(taskid, tdata)
    -- UGC 3.0 路径 (DataSycMgr): p = {objid, uiid, elementid, ...}
    -- objid=0 广播, >0 定向玩家; elementid 在 p[3] (形如 "uiid_3")。
    -- 旧 ScriptSupportTask 路径: tdata[1]=elementid。
    local el = tdata and (tdata[3] or tdata[1])
    if type(el) == "string" and el ~= "" then
        local owner = tdata[1]
        if type(owner) == "number" and owner ~= 0 then
            return taskid .. "_" .. tostring(owner) .. "_" .. el
        end
        return taskid .. "_" .. el
    end
    return nil
end

local function payload_json(taskid, tdata)
    -- 比较 payload 关键部分:
    -- UGC 3.0 路径: p[4]=内容 (SETTEXT 的文本); 旧路径: tdata[2]=文本。
    if type(tdata) ~= "table" then
        return taskid .. ":" .. tostring(tdata)
    end
    local a, b = tdata[4] or tdata[2], tdata[5] or tdata[3]
    if type(a) == "table" then
        return taskid .. ":" .. cjson.encode(a)
    end
    return taskid .. ":" .. tostring(a) .. ":" .. tostring(b)
end

function CustomUIThrottle:_should_drop(taskid, tdata)
    if CustomUIThrottle.config.observe_only then
        return false
    end
    if not CustomUIThrottle:_is_customui_id(taskid) then
        return false
    end
    local key = element_key(taskid, tdata)
    if not key then
        return false
    end

    local payload = payload_json(taskid, tdata)
    local now = now_ms()
    --[[
    -- 去重: 相同内容丢弃
    if CustomUIThrottle._last_payload[key] == payload then
        CustomUIThrottle._stats.dropped_dup = CustomUIThrottle._stats.dropped_dup + 1
        MWRCWebSocket:sendPrintWithTag('CustomUIThrottle', 'Drop ' .. key .. ' - ' .. payload .. ' (same content)')
        return true
    end

    -- 限频: 窗口内同元素只放行最后一次
    if CustomUIThrottle.config.window_ms > 0 then
        local last = CustomUIThrottle._last_time[key]
        if last and now - last < CustomUIThrottle.config.window_ms then
            CustomUIThrottle._stats.dropped_rate = CustomUIThrottle._stats.dropped_rate + 1
            CustomUIThrottle._last_payload[key] = payload
            MWRCWebSocket:sendPrintWithTag('CustomUIThrottle', 'Drop ' .. key .. ' - '  .. payload .. ' (time limit)')
            return true
        end
    end
    ]]

    if CustomUIThrottle.config.window_ms > 0 then
        local last = CustomUIThrottle._last_time[key]
        if last and now - last < CustomUIThrottle.config.window_ms and CustomUIThrottle._last_payload[key] == payload then
            CustomUIThrottle._stats.dropped_rate = CustomUIThrottle._stats.dropped_rate + 1
            CustomUIThrottle._stats.dropped_dup = CustomUIThrottle._stats.dropped_dup + 1
            CustomUIThrottle._last_payload[key] = payload
            MWRCWebSocket:sendPrintWithTag('CustomUIThrottle', 'Drop ' .. key .. ' - '  .. payload .. ' (time limit + same content)')
            return true
        end
    end

    CustomUIThrottle._last_payload[key] = payload
    CustomUIThrottle._last_time[key] = now
    return false
end

function CustomUIThrottle:_report_stats()
    local s = CustomUIThrottle._stats
    local by_task = {}
    for tid, n in pairs(s.by_task) do
        by_task[#by_task + 1] = string.format("%d:%d", tid, n)
    end
    table.sort(by_task)
    if MWRCWebSocket then
        MWRCWebSocket:send(cjson.encode({
            type = "customui_stats",
            total = s.total,
            passed = s.passed,
            dropped_dup = s.dropped_dup,
            dropped_rate = s.dropped_rate,
            by_task = table.concat(by_task, " "),
        }))
    end
end

function CustomUIThrottle:_is_customui_id(taskid)
    if CustomUIThrottle.THROTTLED_TASKIDS[taskid] then
        return true
    end
    return taskid >= CustomUIThrottle.CUSTOMUI_ID_BASE and taskid <= CustomUIThrottle.CUSTOMUI_ID_MAX
end

function CustomUIThrottle:OnEnable()
    -- 主路径: UGC 3.0 批量消息 (HOST_UGC_MERGEMSGID=8) 由 DataSycMgr:ReciveMsgForClient
    -- 拆包分发, CustomUI 消息 ID = 11xxxx。这是客机节流的唯一正确 hook 点。
    local dsm = genv.UGCGetInst and genv.UGCGetInst("DataSycMgr")
    local dsm_ok = false
    if dsm and type(dsm.ReciveMsgForClient) == "function" then
        dsm_ok = true
        self._orig_recv_client = dsm.ReciveMsgForClient
        dsm.ReciveMsgForClient = function(self, msgid, paramjson)
            if msgid == genv.SSTASKID.HOST_UGC_MERGEMSGID then
                -- 批量: 拆包后逐条节流 CustomUI 消息, 其余原样处理
                local savedatamgr = self.m_savedatamgr
                local tab = savedatamgr and savedatamgr:__ForMatJson2table(paramjson) or {}
                local len = #tab
                if len == 0 then
                     CustomUIThrottle._orig_recv_client(self, msgid, paramjson)
                end
                local kept = {}
                local n = 0
                for i = 1, len do
                    local item = tab[i]
                    local imsgid = item and item.i
                    local p = item and item.p
                    CustomUIThrottle._stats.total = CustomUIThrottle._stats.total + 1
                    CustomUIThrottle._stats.by_task[imsgid] = (CustomUIThrottle._stats.by_task[imsgid] or 0) + 1
                    if CustomUIThrottle:_is_customui_id(imsgid) then
                        if not CustomUIThrottle:_should_drop(imsgid, p) then
                            CustomUIThrottle._stats.passed = CustomUIThrottle._stats.passed + 1
                            n = n + 1
                            kept[n] = item
                        end
                    else
                        CustomUIThrottle._stats.passed = CustomUIThrottle._stats.passed + 1
                        n = n + 1
                        kept[n] = item
                    end
                end
                --[[
                if n == len then
                    local ms = now_ms()
                    CustomUIThrottle._orig_recv_client(self, msgid, paramjson)
                    local diff = now_ms() - ms
                    if diff > 10 then
                        MWRCWebSocket:sendPrintWithTag('CustomUIThrottle', 'Difftime > 10 (' .. tostring(diff) .. '): '  .. tostring(msgid) .. ' - ' .. paramjson)
                    end
                    return
                end
                ]]
                if n > 0 then
                    -- 重组过滤后的批量, 走原拆包逻辑
                    local service, method, methodtype
                    local beforetime = now_ms()
                    for i = 1, n do
                        local item = kept[i]
                        local imsgid = item.i
                        service, method, methodtype = self:GetMethod(imsgid)
                        if genv.Service and service and method and item.p then
                            if genv.StaticMeathordNum then
                                genv.StaticMeathordNum(imsgid, method, item.p)
                            end
                            local ms = now_ms()
                            if methodtype == genv.DevApiMType.HostAndClient then
                                pcall(genv.Service[service][method], genv.Service[service], false, unpack(item.p))
                            else
                                pcall(genv.Service[service][method], genv.Service[service], unpack(item.p))
                            end
                            local diff = now_ms() - ms
                            if diff > 1 then
                                MWRCWebSocket:sendPrintWithTag('CustomUIThrottle', 'Difftime > 1 (' .. tostring(diff) .. '): '  .. tostring(method) .. ' - ' .. cjson.encode(item.p))
                            end
                        end
                    end
                    local totaldiff = now_ms() - beforetime
                    if totaldiff > 10 then
                        MWRCWebSocket:sendPrintWithTag('CustomUIThrottle', 'TotalDifftime > 10 (' .. tostring(totaldiff) .. ')')
                    end
                end
                return
            end
            -- 单条消息: 节流 CustomUI
            CustomUIThrottle._stats.total = CustomUIThrottle._stats.total + 1
            CustomUIThrottle._stats.by_task[msgid] = (CustomUIThrottle._stats.by_task[msgid] or 0) + 1
            local tab = self.m_savedatamgr and self.m_savedatamgr:__ForMatJson2table(paramjson) or {}
            if CustomUIThrottle:_is_customui_id(msgid) and CustomUIThrottle:_should_drop(msgid, tab) then
                return
            end
            CustomUIThrottle._stats.passed = CustomUIThrottle._stats.passed + 1
            --return CustomUIThrottle._orig_recv_client(self, msgid, paramjson)
            local ms = now_ms()
            CustomUIThrottle._orig_recv_client(self, msgid, paramjson)
            local diff = now_ms() - ms
            if diff > 1 then
                MWRCWebSocket:sendPrintWithTag('CustomUIThrottle', 'Difftime > 1 (' .. tostring(diff) .. '): '  .. tostring(msgid) .. ' - ' .. paramjson)            end
            return
        end
    end

    -- 兼容旧路径: ScriptSupportTask 批量 (HOST_MERGEMSGID=3/4) 和单条入口
    local sst = genv.ScriptSupportTask
    if type(sst) == "table" and type(sst.Host_MergeMsg) == "function" then
        self._orig_merge = sst.Host_MergeMsg
        sst.Host_MergeMsg = function(self, playerid, tdata)
            local key = next(tdata)
            if type(key) == "number" then
                for i = 1, #tdata do
                    local item = tdata[i]
                    local taskid = item and item.i
                    local p = item and item.p
                    CustomUIThrottle._stats.total = CustomUIThrottle._stats.total + 1
                    CustomUIThrottle._stats.by_task[taskid] = (CustomUIThrottle._stats.by_task[taskid] or 0) + 1
                    if CustomUIThrottle:_is_customui_id(taskid) and CustomUIThrottle:_should_drop(taskid, p) then
                    else
                        CustomUIThrottle._stats.passed = CustomUIThrottle._stats.passed + 1
                        local funcname = self.TaskReg[taskid]
                        local func = funcname and self[funcname]
                        if func then
                            pcall(func, self, playerid, p)
                        end
                    end
                end
                return
            end
            CustomUIThrottle._stats.total = CustomUIThrottle._stats.total + 1
            CustomUIThrottle._stats.passed = CustomUIThrottle._stats.passed + 1
            return CustomUIThrottle._orig_merge(self, playerid, tdata)
        end
    end

    if not dsm_ok then
        if threadpool and threadpool.env and threadpool.env.sendprint then
            threadpool.env.sendprint("[CustomUIThrottle] DataSycMgr:ReciveMsgForClient not found")
        end
        return false
    end

    -- 统计上报定时器
    if self._stats_timer then
        local scheduler = GetInst and GetInst("MiniUIScheduler")
        scheduler:unreg(self._stats_timer)
    end
    local interval = CustomUIThrottle.config.stats_report_interval_s or 5
    local scheduler = GetInst and GetInst("MiniUIScheduler")
    if scheduler and scheduler.regGloabel then
        self._stats_timer = scheduler:regGloabel(function()
            CustomUIThrottle:_report_stats()
        end, interval, nil, 0, false, true)
    end

    if threadpool and threadpool.env and threadpool.env.sendprint then
        threadpool.env.sendprint("[CustomUIThrottle] enabled: window=" .. tostring(CustomUIThrottle.config.window_ms) .. "ms")
    end
    return true
end

function CustomUIThrottle:OnDisable()
    local dsm = genv.UGCGetInst and genv.UGCGetInst("DataSycMgr")
    if dsm and self._orig_recv_client then
        dsm.ReciveMsgForClient = self._orig_recv_client
    end
    local sst = genv.ScriptSupportTask
    if sst and self._orig_merge then
        sst.Host_MergeMsg = self._orig_merge
    end
    if self._orig_recv then
        genv.SSTaskReceiveForPlayer = self._orig_recv
    end
    if self._stats_timer then
        local scheduler = GetInst and GetInst("MiniUIScheduler")
        scheduler:unreg(self._stats_timer)
    end
    self._stats_timer = nil
    self._orig_recv_client = nil
    self._orig_merge = nil
    self._orig_recv = nil
    CustomUIThrottle._last_payload = {}
    CustomUIThrottle._last_time = {}
    CustomUIThrottle._stats = { total = 0, passed = 0, dropped_dup = 0, dropped_rate = 0, by_task = {} }

    if threadpool and threadpool.env and threadpool.env.sendprint then
        threadpool.env.sendprint("[CustomUIThrottle] disabled")
    end
end

return CustomUIThrottle
