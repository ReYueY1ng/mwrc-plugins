local NoFPSLimit = {}

function NoFPSLimit:OnEnable()
    GetClientApp():SetLimitFPSFromLua(false, 1000)
end

function NoFPSLimit:OnDisable()
    GetClientApp():SetLimitFPSFromLua(false, 240)
end

return NoFPSLimit
