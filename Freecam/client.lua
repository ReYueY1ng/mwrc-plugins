local Freecam = {}

function Freecam:toggleFreecam(stat)
    local isToggled = stat ~= nil and not stat or self.isToggled

    if isToggled then
        CameraMgr:switchCameraControleType(1)
        CurMainPlayer:GetPlayerControl():setViewMode(self.viewMode)
    else
        self.viewMode = CurMainPlayer:GetPlayerControl():getViewMode()
        CameraMgr:switchCameraControleType(8)
        CurMainPlayer:GetPlayerControl():setViewMode(self.viewMode)
    end

    self.isToggled = not isToggled
end

function Freecam:OnEnable()
    self.isToggled = false
    self.viewMode = 0
    self.keyHandle = GetInst("UGCCommon"):RegKeyboardEvents(
    {InputKeyCode.SDLK_n},
    function(keyCode, isDown, param)
        if isDown then
            self:toggleFreecam()
        end
        return true
    end
)
end

function Freecam:OnDisable()
    GetInst("UGCCommon"):unRegKeyboradEvent(self.keyHandle)
end

return Freecam
