local MotionBoost = {}

local horizontalspeed = 50
local verticalspeed = 0
local xmotion = 1
local ymotion = 0
local zmotion = 0


function MotionBoost:boost()
    local yaw = CurMainPlayer:getFaceYaw()
    local pitch = CurMainPlayer:getFacePitch()
    zmotion = zmotion + (math.abs(yaw / 90) - 1) * horizontalspeed
    if (yaw < 0)
    then
        xmotion = xmotion + (1 - math.abs(yaw + 90) / 90) * horizontalspeed
    else
        xmotion = xmotion + (math.abs(yaw - 90) / 90 - 1) * horizontalspeed
    end
    CurMainPlayer:addMotion(xmotion, ymotion, zmotion)
end

function MotionBoost:OnEnable()
    self.keyHandle = GetInst("UGCCommon"):RegKeyboardEvents(
        {InputKeyCode.SDLK_j},
        function(keyCode, isDown, param)
            self:boost()
            return true
        end
    )
end

function MotionBoost:OnDisable()
    GetInst("UGCCommon"):unRegKeyboradEvent(self.keyHandle)
end

return MotionBoost
