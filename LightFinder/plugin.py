"""LightFinder server half: the /exportblocks console command and the export sink.

The client half prints ``[LightFinder:EXPORT] ...`` lines with ``sendprint``; this
half subscribes to ``print``, collects those lines between START and END, and
writes them to an export file. Nothing here changes game state.
"""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path
from typing import Any

from mwrc.api import (
    BasePlugin,
    CommandHandle,
    client_connected,
    logger,
    register_command,
    send,
    subscribe,
    unsubscribe,
)

EXPORT_PREFIX = "[LightFinder:EXPORT]"

EXPORT_REQUEST = """
        local plugin = MWRCClient.pluginMgr:getPlugin('LightFinder')
        if plugin and plugin.ExportData then
            plugin:ExportData()
        else
            threadpool.env.sendprint('[LightFinder:EXPORT] ERROR: Plugin not loaded')
        end
        """


class LightFinderPlugin(BasePlugin):
    name = "LightFinderServer"

    def __init__(self) -> None:
        super().__init__()
        self.exporting = False
        self.export_data: list[str] = []
        self.export_filename: str | None = None
        self.command: CommandHandle | None = None

    def on_enable(self) -> None:
        self.command = register_command(
            "exportblocks",
            self.on_export,
            usage="/exportblocks [filename]",
            description="导出附近方块数据到文件",
        )
        subscribe("print", self._on_print)
        logger.info(f"[{self.name}] 启用，使用 /exportblocks 导出方块数据")

    def on_disable(self) -> None:
        if self.command is not None:
            self.command.remove()
            self.command = None
        for handle in list(self.subs):
            unsubscribe(handle)
        logger.info(f"[{self.name}] 已禁用")

    def on_unload(self) -> None:
        self.on_disable()

    async def on_export(self, text: str, context: Any) -> None:
        if not client_connected():
            logger.error("Client was not connected")
            return
        filename = text.strip() or None
        self.start_export(filename)
        logger.info("正在导出方块数据，请等待...")

    def _on_print(self, data: dict[str, Any]) -> None:
        if not self.exporting:
            return

        message = data.get("message", "")
        if not message.startswith(EXPORT_PREFIX):
            return

        content = message[len(EXPORT_PREFIX) :].strip()

        if "START" in content:
            self.export_data = []
            logger.info("[LightFinder] 开始接收数据...")
        elif "END" in content:
            self._save_export()
        else:
            self.export_data.append(content)

    def start_export(self, filename: str | None = None) -> None:
        if self.exporting:
            logger.warning("正在导出中，请等待完成")
            return

        self.exporting = True
        self.export_data = []

        if filename:
            self.export_filename = filename
        else:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            self.export_filename = f"lightfinder_export_{timestamp}.txt"

        if not client_connected():
            logger.error("Client was not connected")
            return
        context = self.context
        if context is None:
            logger.error("LightFinderServer has no context; cannot request the export")
            return
        loop = context.host_loop
        if loop is None:
            logger.error("no host loop bound; cannot request the export")
            return
        loop.create_task(send("loadstring", {"message": EXPORT_REQUEST, "noprint": True}))

    def _export_dir(self) -> Path:
        folder = self.folder
        if folder is None:
            return Path("exports")
        return folder.parent / "exports"

    def _save_export(self) -> None:
        self.exporting = False

        if not self.export_filename:
            self.export_filename = "lightfinder_export.txt"

        export_dir = self._export_dir()
        os.makedirs(export_dir, exist_ok=True)

        filepath = os.path.join(str(export_dir), self.export_filename)

        blocks: list[dict[str, int]] = []
        marks: list[dict[str, int]] = []
        player_pos: dict[str, int] | None = None

        for line in self.export_data:
            if line.startswith("PlayerPos="):
                parts = line[len("PlayerPos=") :].split(",")
                if len(parts) == 3:
                    player_pos = {
                        "x": int(parts[0]),
                        "y": int(parts[1]),
                        "z": int(parts[2]),
                    }
            elif line.startswith("Block="):
                parts = line[len("Block=") :].split(",")
                if len(parts) >= 4:
                    blocks.append(
                        {
                            "x": int(parts[0]),
                            "y": int(parts[1]),
                            "z": int(parts[2]),
                            "light": int(parts[3]),
                            "blockId": int(parts[4]) if len(parts) > 4 else 0,
                        }
                    )
            elif line.startswith("Mark="):
                parts = line[len("Mark=") :].split(",")
                if len(parts) >= 2:
                    marks.append({"index": int(parts[0]), "id": int(parts[1])})

        with open(filepath, "w", encoding="utf-8") as handle:
            handle.write("# LightFinder Export\n")
            handle.write(f"# Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            if player_pos:
                handle.write(
                    f"# Player Position: ({player_pos['x']}, {player_pos['y']}, "
                    f"{player_pos['z']})\n"
                )
            handle.write(f"# Total Blocks: {len(blocks)}\n")
            handle.write(f"# Marked Blocks: {len(marks)}\n")
            handle.write("\n")

            handle.write("[Blocks]\n")
            handle.write("x,y,z,light,blockId\n")
            for block in blocks:
                handle.write(
                    f"{block['x']},{block['y']},{block['z']},{block['light']},{block['blockId']}\n"
                )

            handle.write("\n[Marks]\n")
            handle.write("index,id\n")
            for mark in marks:
                handle.write(f"{mark['index']},{mark['id']}\n")

        logger.info(f"[LightFinder] 数据已导出到: {filepath}")
        logger.info(f"[LightFinder] 共 {len(blocks)} 个方块，{len(marks)} 个标记")

        self.export_data = []
        self.export_filename = None
