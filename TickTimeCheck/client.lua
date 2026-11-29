local TickTimeCheck = {}

function TickTimeCheck:OnEnable()
    --local scheduler = GetInst and GetInst("MiniUIScheduler")
    self.ms = CommonUtil:getSystemTick(dt)
    self.seq = GameTickMgr:RegisterFrameUpdate(function(diff)
        --local nowms = CommonUtil:getSystemTick()
        --local diff = nowms - self.ms
        --local diff = dt
        --MWRCWebSocket:sendPrintWithTag('TickTimeCheck', tostring(diff))
        if diff > 0.01 then
            MWRCWebSocket:sendPrintWithTag('TickTimeCheck', 'Diff > 10 (' .. tostring(diff) .. ')')
        end
        --self.ms = nowms
    end)

end

function TickTimeCheck:OnDisable()
    --local scheduler = GetInst and GetInst("MiniUIScheduler")
    GameTickMgr:UnregisterFrameUpdate(self.seq)
end

return TickTimeCheck
