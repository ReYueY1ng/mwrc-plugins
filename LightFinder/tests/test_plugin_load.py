from __future__ import annotations

import asyncio
import json
from pathlib import Path

from conftest import load_entry_module
from mwrc.api import BasePlugin


def test_manifest_promises_a_plugin_py_entry() -> None:
    manifest = json.loads(
        (Path(__file__).resolve().parents[1] / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["name"] == "LightFinder"
    assert manifest["type"] == "both"
    assert manifest["entry"] == "plugin.py"
    assert manifest["enabled"] is False


def test_class_is_a_facade_plugin() -> None:
    module = load_entry_module()

    assert issubclass(module.LightFinderPlugin, BasePlugin)


async def test_on_enable_registers_exportblocks_and_subscribes_print(harness) -> None:
    loaded = harness.load()

    assert loaded.enabled is True
    assert len(loaded.subs) == 1
    assert harness.context.bus.subscriber_count("print") == 1
    assert "exportblocks" in harness.registry().names()


async def test_exportblocks_is_dispatchable_through_the_registry(harness) -> None:
    loaded = harness.load()
    client = harness.attach_client()

    await harness.registry().dispatch("/exportblocks near.txt", harness.context)
    await asyncio.sleep(0)

    assert loaded.exporting is True
    assert loaded.export_filename == "near.txt"
    assert client.types() == ["loadstring"]
    assert "LightFinder:EXPORT" in client.frames[0]["data"]["message"]


async def test_exportblocks_without_an_argument_uses_a_timestamp(harness) -> None:
    loaded = harness.load()
    harness.attach_client()

    await harness.registry().dispatch("/exportblocks", harness.context)
    await asyncio.sleep(0)

    assert loaded.exporting is True
    assert loaded.export_filename is not None
    assert loaded.export_filename.startswith("lightfinder_export_")


async def test_dispatch_without_a_client_does_not_start_an_export(harness) -> None:
    loaded = harness.load()
    harness.detach_client()

    await harness.registry().dispatch("/exportblocks", harness.context)

    assert loaded.exporting is False
    assert loaded.export_filename is None


async def test_the_print_stream_is_collected_and_written(harness) -> None:
    loaded = harness.load()
    loaded.exporting = True
    loaded.export_filename = "collected.txt"

    for message in (
        "[LightFinder:EXPORT] START",
        "[LightFinder:EXPORT] PlayerPos=1,2,3",
        "[LightFinder:EXPORT] Block=4,5,6,15,100",
        "[LightFinder:EXPORT] Mark=0,100",
        "[LightFinder:EXPORT] END TotalBlocks=1",
    ):
        harness.context.bus.publish("print", {"message": message, "tag": "Print"})

    written = (loaded.folder.parent / "exports" / "collected.txt").read_text(encoding="utf-8")
    assert "# Player Position: (1, 2, 3)" in written
    assert "# Total Blocks: 1" in written
    assert "# Marked Blocks: 1" in written
    assert "4,5,6,15,100" in written
    assert "0,100" in written
    assert loaded.exporting is False


async def test_unrelated_print_lines_are_ignored(harness) -> None:
    loaded = harness.load()
    loaded.exporting = True
    loaded.export_filename = "ignored.txt"

    harness.context.bus.publish("print", {"message": "just a normal log line"})

    assert loaded.export_data == []
    assert loaded.exporting is True


async def test_disable_removes_the_command_and_the_subscription(harness) -> None:
    loaded = harness.load()
    assert harness.manager.disable("LightFinder") is True

    assert loaded.subs == []
    assert loaded.command is None
    assert harness.context.bus.subscriber_count("print") == 0
    assert "exportblocks" not in harness.registry().names()
