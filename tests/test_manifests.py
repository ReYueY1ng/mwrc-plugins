"""Repo-root contract tests for every plugin folder in this repository.

Three things must hold for a plugin to be loadable by the core:

1. its ``manifest.json`` passes the core's own validator,
2. its ``client.lua`` (when present) compiles under Lua 5.1, the grammar the
   game's LuaJIT accepts, and
3. its ``plugin.py`` imports and yields a ``BasePlugin`` subclass.

The README's plugin table is checked here too, so the documented surface cannot
drift away from the manifests. Run from the repository root:

    uv run pytest -q tests/test_manifests.py
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# Internal contract check: the core's own manifest validator, deliberately not the facade.
from mwrc.manifest import load_manifest

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_DIRS = sorted(
    path for path in REPO_ROOT.iterdir() if path.is_dir() and (path / "manifest.json").is_file()
)

# Entries that modify game behaviour: disabled, and deliberately absent from the
# README so the docs cannot become a switch guide. This set is policy, not a
# description of the code, which is why it is written out instead of derived.
HIDDEN = frozenset(
    {
        "Freecam",
        "LightFinder",
        "MotionBoost",
        "NoFPSLimit",
        "NoMultiHotFixLoad",
    }
)

HIDDEN_WORDS = (
    "freecam",
    "motionboost",
    "fpslimit",
    "hotfixload",
    "lightfinder",
    "airjump",
    "brightness",
    "hookconn",
    "traceset",
    "traceheartbeat",
)


def _plugin_id(path: Path) -> str:
    return path.name


@pytest.mark.parametrize("plugin_dir", PLUGIN_DIRS, ids=_plugin_id)
def test_manifest_validates(plugin_dir: Path) -> None:
    manifest = load_manifest(plugin_dir)
    assert manifest.name.strip()


@pytest.mark.parametrize("plugin_dir", PLUGIN_DIRS, ids=_plugin_id)
def test_client_lua_compiles(plugin_dir: Path) -> None:
    source = plugin_dir / "client.lua"
    if not source.is_file():
        pytest.skip("no client.lua; this plugin has no client half")
    luac = shutil.which("luac5.1")
    if luac is None:
        pytest.skip(
            "luac5.1 not on PATH; plain `luac` here is Lua 5.5 and would accept syntax "
            "the game's LuaJIT rejects, so it is not a substitute"
        )
    result = subprocess.run([luac, "-p", str(source)], capture_output=True, text=True)
    assert result.returncode == 0, f"{source.relative_to(REPO_ROOT)}: {result.stderr.strip()}"


def _venv_python(plugin_dir: Path) -> Path | None:
    for relative in ("bin/python", "Scripts/python.exe"):
        candidate = plugin_dir / ".venv" / relative
        if candidate.is_file():
            return candidate
    return None


PROBE = """
import importlib.util
import sys

path = sys.argv[1]
spec = importlib.util.spec_from_file_location("probe_plugin", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

from mwrc.api import BasePlugin

classes = [
    name
    for name, value in vars(module).items()
    if isinstance(value, type) and issubclass(value, BasePlugin) and value is not BasePlugin
]
if not classes:
    print("no BasePlugin subclass")
    raise SystemExit(2)
print(classes[0])
"""


@pytest.mark.parametrize("plugin_dir", PLUGIN_DIRS, ids=_plugin_id)
def test_plugin_py_imports(plugin_dir: Path) -> None:
    entry = plugin_dir / "plugin.py"
    if not entry.is_file():
        pytest.skip("no plugin.py; this plugin has no server half")

    python = _venv_python(plugin_dir) or Path(sys.executable)
    result = subprocess.run(
        [str(python), "-c", PROBE, str(entry)],
        capture_output=True,
        text=True,
        cwd=plugin_dir,
    )
    if result.returncode != 0 and python == Path(sys.executable):
        missing = re.search(r"ModuleNotFoundError: No module named '([^.']+)", result.stderr)
        if missing is not None:
            pytest.skip(
                f"{plugin_dir.name} needs the third-party module {missing.group(1)!r} and has no "
                f".venv; run `cd {plugin_dir.name} && uv sync` first"
            )
    assert result.returncode == 0, (
        f"{entry.relative_to(REPO_ROOT)} failed to import with {python}:\n"
        f"{result.stdout}{result.stderr}"
    )


def _readme_table() -> list[tuple[str, str, str, str]]:
    text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    rows: list[tuple[str, str, str, str]] = []
    collecting = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            if collecting and rows:
                return rows
            collecting = False
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if not collecting:
            collecting = cells[0] == "插件"
            continue
        if set("".join(cells)) <= set("-: "):
            continue
        assert len(cells) == 4, f"plugin table row has {len(cells)} cells: {line}"
        rows.append((cells[0].strip("`"), cells[1], cells[2], cells[3]))
    return rows


def test_readme_table_covers_every_public_plugin() -> None:
    by_name = {}
    for path in PLUGIN_DIRS:
        manifest = load_manifest(path)
        by_name[manifest.name] = manifest
    rows = _readme_table()
    documented = {name for name, *_ in rows}

    assert len(documented) == len(rows), "README documents the same plugin twice"
    missing = set(by_name) - documented
    assert missing == set(HIDDEN), (
        "README must document every plugin except the hidden set; "
        f"undocumented={sorted(missing)}, hidden={sorted(HIDDEN)}"
    )

    for name, kind, purpose, extra in rows:
        assert name in by_name, f"README row {name!r} names no plugin"
        assert kind == by_name[name].type, (
            f"README says {name} is {kind!r}; its manifest says {by_name[name].type!r}"
        )
        assert purpose, f"README row {name!r} has no purpose"
        assert extra, f"README row {name!r} has no dependency answer"


def test_readme_hides_disabled_behaviour_entries() -> None:
    text = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    lowered = text.lower()
    for word in HIDDEN_WORDS:
        assert word not in lowered, f"README mentions {word!r}"


def test_manifest_json_is_valid_json_object() -> None:
    for plugin_dir in PLUGIN_DIRS:
        raw = json.loads((plugin_dir / "manifest.json").read_text(encoding="utf-8"))
        assert isinstance(raw, dict), f"{plugin_dir.name}/manifest.json is not an object"


def test_no_absolute_paths_in_owned_files() -> None:
    pattern = re.compile(r"/home/|/run/media/|[A-Za-z]:\\\\")
    owned = [REPO_ROOT / "README.md", REPO_ROOT / "pyproject.toml"]
    owned += [path / "manifest.json" for path in PLUGIN_DIRS]
    offenders = [
        str(path.relative_to(REPO_ROOT))
        for path in owned
        if path.is_file() and pattern.search(path.read_text(encoding="utf-8", errors="replace"))
    ]
    assert not offenders, f"absolute paths found in: {offenders}"
