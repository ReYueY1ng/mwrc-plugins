from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import sys
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import mwrc
import pytest

# Internal-integration harness: mounts the real CommandRegistry that mwrc.api.register_command uses.
from mwrc.commands.base import CommandRegistry

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_NAME = json.loads((PLUGIN_ROOT / "manifest.json").read_text(encoding="utf-8"))["name"]
IGNORE = shutil.ignore_patterns(".venv", "__pycache__", "tests", "uv.lock", "*.egg-info")


def load_entry_module() -> Any:
    """Import the manifest's own ``plugin.py`` the way the core loader does: by path."""
    entry = json.loads((PLUGIN_ROOT / "manifest.json").read_text(encoding="utf-8"))["entry"]
    entry = entry.split(":", 1)[0]
    module_name = f"plugin_entry_{PLUGIN_ROOT.name}"
    spec = importlib.util.spec_from_file_location(module_name, PLUGIN_ROOT / entry)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


@dataclass
class FakeClient:
    frames: list[dict[str, Any]] = field(default_factory=list)

    async def send(self, text: str) -> None:
        self.frames.append(json.loads(text))

    def types(self) -> list[str]:
        return [frame["type"] for frame in self.frames]


@dataclass
class Harness:
    context: Any
    manager: Any
    client: FakeClient

    def load(self) -> Any:
        assert self.manager.load(PLUGIN_NAME) is True
        return self.manager.loaded[PLUGIN_NAME]

    def registry(self) -> Any:
        return self.context.state["registry"]

    def attach_client(self) -> FakeClient:
        self.context.active_client = self.client
        return self.client

    def detach_client(self) -> None:
        self.context.active_client = None


@pytest.fixture(autouse=True)
def _isolate_logs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MWRC_PLUGIN_DIR", raising=False)
    monkeypatch.setenv("MWRC_LOG_DIR", str(tmp_path / "logs"))


@pytest.fixture
async def harness(tmp_path: Path) -> AsyncIterator[Harness]:
    root = tmp_path / "root"
    root.mkdir()
    paths = mwrc.AppPaths(
        root=root,
        config_file=root / "config.json",
        log_dir=root / "logs",
        plugin_dir=root / "plugins",
        state_file=root / "pluginstate.json",
    )
    paths.plugin_dir.mkdir(parents=True)
    copied = paths.plugin_dir / PLUGIN_ROOT.name
    shutil.copytree(PLUGIN_ROOT, copied, ignore=IGNORE)
    manifest_path = copied / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["enabled"] = True
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    context = mwrc.init_context(mwrc.AppConfig(token="plugin-test", port=0), paths)
    context.state["registry"] = CommandRegistry()
    context.host_loop = asyncio.get_running_loop()
    context.bus.bind_loop(context.host_loop)
    manager = mwrc.pluginmgr.PluginManager(context)
    context.plugins = manager

    yield Harness(context=context, manager=manager, client=FakeClient())

    manager.unload_all()
    for task in asyncio.all_tasks():
        if task is not asyncio.current_task():
            task.cancel()
