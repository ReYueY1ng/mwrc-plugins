local UIScale = {}

local GameUI = GameUI
local GRoot = GRoot

local DESIGN_W = 1280
local DESIGN_H = 720

-- scale: UI 缩放比例，1 = 原始状态，0.5 = UI 缩小一半
UIScale.config = {
    scale = 0.85
}

local sizeChangeListener = nil

function UIScale:apply()
    local scale = self.config.scale
    if scale <= 0 or scale > 1 then
        threadpool.env.sendprint("[UIScale] Invalid scale, must be (0, 1]")
        return
    end

    local root = GRoot:getInstance()
    self.originsize = root:getSize()

    if scale == 1 then
        return self:restore()
    end

    root:setScale(scale, scale)
    root:setPivot(0, -1 / scale + 1)
    root:setSize(self.originsize.width / scale, self.originsize.height / scale)
    threadpool.env.sendprint(string.format("[UIScale] Applied: scale=%.2f", scale))
end

function UIScale:restore()
    local root = GRoot:getInstance()
    root:setSize(self.originsize.width, self.originsize.height)
    root:setPivot(0, 0)
    root:setScale(1, 1)
    threadpool.env.sendprint("[UIScale] Restored to default")
end

function UIScale:OnEnable()
    self.notset = false
    self:apply()
    self.sizeChangeListener = GetInst("MiniUIEventDispatcher"):addEventListener(
        GRoot:getInstance(),
        UIEventType_SizeChange,
        function()
            if self.notset then
                self.notset = false
                return
            end
            self.notset = true
            self:apply()
        end
    )
end

function UIScale:OnDisable()
    if self.sizeChangeListener then
        GetInst("MiniUIEventDispatcher"):removeEventListener(GRoot:getInstance(), self.sizeChangeListener)
        self.sizeChangeListener = nil
    end
    self:restore()
end

return UIScale
