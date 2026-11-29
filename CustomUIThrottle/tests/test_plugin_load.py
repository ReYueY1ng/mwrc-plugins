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
    assert manifest["name"] == "CustomUIThrottle"
    assert manifest["type"] == "both"
    assert manifest["entry"] == "plugin.py"
    assert manifest["enabled"] is False


def test_class_is_a_facade_plugin() -> None:
    module = load_entry_module()

    assert issubclass(module.CustomUIThrottle, BasePlugin)
    assert module.CustomUIThrottle.name == "CustomUIThrottle"


async def test_on_enable_subscribes_customui_stats(harness) -> None:
    loaded = harness.load()

    assert loaded.enabled is True
    assert len(loaded.subs) == 1
    assert harness.context.bus.subscriber_count("customui_stats") == 1


async def test_stats_accumulate_across_two_reports(harness) -> None:
    loaded = harness.load()

    harness.context.bus.publish(
        "customui_stats",
        {"total": 10, "passed": 6, "dropped_dup": 3, "dropped_rate": 1, "by_task": "110015:10"},
    )
    harness.context.bus.publish(
        "customui_stats",
        {"total": 5, "passed": 5, "dropped_dup": 0, "dropped_rate": 0, "by_task": ""},
    )

    assert loaded.totals == {"total": 15, "passed": 11, "dropped_dup": 3, "dropped_rate": 1}


async def test_a_malformed_report_does_not_escape(harness) -> None:
    loaded = harness.load()

    harness.context.bus.publish("customui_stats", {"total": "not-a-number"})

    assert loaded.totals["total"] == 0


async def test_disable_releases_the_subscription(harness) -> None:
    loaded = harness.load()
    assert harness.manager.disable("CustomUIThrottle") is True

    assert loaded.subs == []
    assert harness.context.bus.subscriber_count("customui_stats") == 0


@pytest.mark.parametrize("field", ["total", "passed", "dropped_dup", "dropped_rate"])
async def test_each_counter_starts_at_zero(harness, field: str) -> None:
    loaded = harness.load()

    assert loaded.totals[field] == 0
