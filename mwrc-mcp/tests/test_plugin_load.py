from __future__ import annotations

import json
from pathlib import Path

import pytest
from conftest import load_entry_module
from mwrc.api import BasePlugin


def test_manifest_promises_a_plugin_py_entry() -> None:
    manifest = json.loads(
        (Path(__file__).resolve().parents[1] / "manifest.json").read_text(encoding="utf-8")
    )
    assert manifest["name"] == "mwrc-mcp"
    assert manifest["type"] == "both"
    assert manifest["entry"] == "plugin.py"
    assert manifest["enabled"] is False


def test_class_instantiates_through_the_facade() -> None:
    module = load_entry_module()

    assert issubclass(module.MwrcMcpPlugin, BasePlugin)
    assert module.MwrcMcpPlugin.name == "MwrcMcp"


async def test_on_enable_registers_the_mcp_tools(harness) -> None:
    loaded = harness.load()

    assert loaded.enabled is True
    assert len(loaded.subs) == 1
    assert harness.context.bus.subscriber_count("mwrc_mcp_response") == 1
    assert sorted(await loaded.tools()) == ["execute_lua", "get_state"]


async def test_default_bind_is_loopback(harness) -> None:
    loaded = harness.load()

    assert loaded.host == "127.0.0.1"
    assert loaded.port == 11456


async def test_env_overrides_reach_the_server(harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MWRC_MCP_HOST", "127.0.0.2")
    monkeypatch.setenv("MWRC_MCP_PORT", "11460")

    loaded = harness.load()

    assert loaded.host == "127.0.0.2"
    assert loaded.port == 11460


async def test_non_loopback_without_a_token_is_refused(
    harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MWRC_MCP_HOST", "192.0.2.10")

    assert harness.manager.load("mwrc-mcp") is False
    assert "mwrc-mcp" not in harness.manager.loaded
    reason = harness.manager.refused["mwrc-mcp"]
    assert "non-loopback" in reason
    assert "MWRC_MCP_TOKEN" in reason


async def test_non_loopback_with_a_token_starts(harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MWRC_MCP_HOST", "192.0.2.10")
    monkeypatch.setenv("MWRC_MCP_TOKEN", "s3cret")

    loaded = harness.load()

    assert loaded.enabled is True
    assert len(loaded.subs) == 1


async def test_disable_drops_the_response_subscription_and_the_task(harness) -> None:
    loaded = harness.load()
    assert harness.manager.disable("mwrc-mcp") is True

    assert loaded.subs == []
    assert harness.context.bus.subscriber_count("mwrc_mcp_response") == 0
    assert loaded._task is None


async def test_execute_without_a_client_reports_it_instead_of_raising(harness) -> None:
    loaded = harness.load()

    result = await loaded.pending.execute("return 1")

    assert result == {"success": False, "result": None, "error": "No client connected"}
