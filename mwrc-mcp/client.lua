local mwrc_mcp = {}
local event_id = nil

local cjson = require('cjson')

function mwrc_mcp:OnLoad()
    -- nothing to do at load time
end

function mwrc_mcp:OnEnable()
    event_id = MWRCClient.eventMgr:addEvent("mwrc_mcp_exec", function(data)
        if not data or not data.code then
            return
        end
        local ok, result = pcall(loadstring, data.code)
        if ok then
            local r = {pcall(result)}
            MWRCWebSocket:send(cjson.encode({
                type = "mwrc_mcp_response",
                tag = data.tag or "",
                success = true,
                result = threadpool.env.dumptable(r, true, true),
            }))
        else
            MWRCWebSocket:send(cjson.encode({
                type = "mwrc_mcp_response",
                tag = data.tag or "",
                success = false,
                error = tostring(result),
            }))
        end
    end)
end

function mwrc_mcp:OnDisable()
    if event_id then
        MWRCClient.eventMgr:removeEvent("mwrc_mcp_exec", event_id)
        event_id = nil
    end
end

function mwrc_mcp:OnUnload()
    self:OnDisable()
end

return mwrc_mcp
