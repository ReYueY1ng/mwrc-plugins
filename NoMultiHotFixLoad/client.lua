local NoMultiHotFixLoad = {}

function NoMultiHotFixLoad:OnEnable()
    self._o = ClassList.LoginManager.LoadLocalFiles
    function ClassList.LoginManager.LoadLocalFiles()
    end
    MWRCWebSocket:sendPrintWithTag('NoMultiHotFixLoad', "Patched")
end

function NoMultiHotFixLoad:OnDisable()
    ClassList.LoginManager.LoadLocalFiles = self._o
    MWRCWebSocket:sendPrintWithTag('NoMultiHotFixLoad', "Reverted")
end

return NoMultiHotFixLoad
