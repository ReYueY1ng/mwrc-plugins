local LightFinder = {}

LightFinder.brushIds = {}
LightFinder.running = false
LightFinder.maxMarkCount = 50

function LightFinder:OnEnable()
    threadpool.env.sendprint('[LightFinder] Enabled, scanning for brightest block...')
    self.running = true

    threadpool:work(function()
        while self.running do
            if CurMainPlayer and CurWorld and GraphicsManager then
                local px, py, pz = CurMainPlayer:getPosition(0, 0, 0)
                if px then
                    px = math.floor(px * 0.01)
                    py = math.floor(py * 0.01)
                    pz = math.floor(pz * 0.01)

                    local range = 8
                    local maxLight = -1
                    local bestBlocks = {}

                    for dx = -range, range do
                        for dy = -range, range do
                            for dz = -range, range do
                                local bx = px + dx
                                local by = py + dy
                                local bz = pz + dz

                                if CurWorld.getBlockLightValue then
                                    local light = CurWorld:getBlockLightValue(bx, by, bz)
                                    if light then
                                        if light > maxLight then
                                            maxLight = light
                                            bestBlocks = {{x = bx, y = by, z = bz}}
                                        elseif light == maxLight then
                                            table.insert(bestBlocks, {x = bx, y = by, z = bz})
                                        end
                                    end
                                end
                            end
                        end
                    end

                    for _, id in ipairs(self.brushIds) do
                        if GraphicsManager.removeGraphicsByID then
                            GraphicsManager:removeGraphicsByID(id)
                        end
                    end
                    self.brushIds = {}

                    if #bestBlocks > 0 and #bestBlocks <= self.maxMarkCount and GraphicsManager.createGraphicsAreaBrushByPos then
                        for _, block in ipairs(bestBlocks) do
                            local id = GraphicsManager:createGraphicsAreaBrushByPos(
                                block.x, block.y, block.z,
                                1, 1, 1, 0xaaeeee, 0, 13
                            )
                            if id then
                                table.insert(self.brushIds, id)
                            end
                        end
                    end
                end
            end

            threadpool:wait(0.5)
        end
    end)
end

function LightFinder:OnDisable()
    self.running = false

    if GraphicsManager and GraphicsManager.removeGraphicsByID then
        for _, id in ipairs(self.brushIds) do
            GraphicsManager:removeGraphicsByID(id)
        end
    end
    self.brushIds = {}

    threadpool.env.sendprint('[LightFinder] Disabled')
end

function LightFinder:ExportData()
    if not CurMainPlayer or not CurWorld then
        threadpool.env.sendprint('[LightFinder:EXPORT] ERROR: Player or World not available')
        return
    end

    local px, py, pz = CurMainPlayer:getPosition(0, 0, 0)
    if not px then
        threadpool.env.sendprint('[LightFinder:EXPORT] ERROR: Cannot get player position')
        return
    end

    px = math.floor(px * 0.01)
    py = math.floor(py * 0.01)
    pz = math.floor(pz * 0.01)

    threadpool.env.sendprint('[LightFinder:EXPORT] START')
    threadpool.env.sendprint('[LightFinder:EXPORT] PlayerPos=' .. px .. ',' .. py .. ',' .. pz)

    local range = 8
    local blockCount = 0

    for dx = -range, range do
        for dy = -range, range do
            for dz = -range, range do
                local bx = px + dx
                local by = py + dy
                local bz = pz + dz

                if CurWorld.getBlockLightValue then
                    local light = CurWorld:getBlockLightValue(bx, by, bz)
                    if light then
                        local blockId = 0
                        if CurWorld.getBlockID then
                            blockId = CurWorld:getBlockID(bx, by, bz) or 0
                        end
                        threadpool.env.sendprint('[LightFinder:EXPORT] Block=' .. bx .. ',' .. by .. ',' .. bz .. ',' .. light .. ',' .. blockId)
                        blockCount = blockCount + 1
                    end
                end
            end
        end
    end

    threadpool.env.sendprint('[LightFinder:EXPORT] MarkedBlocks=' .. #self.brushIds)
    for i, id in ipairs(self.brushIds) do
        threadpool.env.sendprint('[LightFinder:EXPORT] Mark=' .. i .. ',' .. id)
    end

    threadpool.env.sendprint('[LightFinder:EXPORT] END TotalBlocks=' .. blockCount)
end

return LightFinder
