"""Plugin packaging: Claude Code and Codex manifests, marketplaces and the Claude Desktop bundle agree."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from hse_lms.__version__ import __version__

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins" / "hse-lms"


def load(path: Path) -> Any:
    return json.loads(path.read_text())


def build_mcpb() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_mcpb", ROOT / "scripts" / "build_mcpb.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test__manifests__version__matches_package() -> None:
    # Act
    versions = {
        "claude": load(PLUGIN / ".claude-plugin" / "plugin.json")["version"],
        "codex": load(PLUGIN / "plugin.json")["version"],
    }

    # Assert
    assert versions == {"claude": __version__, "codex": __version__}


def test__release_please__bumps_plugin_versions() -> None:
    # Act
    extra = load(ROOT / "release-please-config.json")["packages"]["."]["extra-files"]

    # Assert
    paths = {e["path"] for e in extra if e.get("jsonpath") == "$.version"}
    assert paths == {"plugins/hse-lms/.claude-plugin/plugin.json", "plugins/hse-lms/plugin.json"}


def test__claude_plugin__every_setting_reaches_the_server() -> None:
    # Arrange
    plugin = load(PLUGIN / ".claude-plugin" / "plugin.json")

    # Act
    used = set(re.findall(r"\$\{user_config\.(\w+)\}", json.dumps(plugin["mcpServers"])))

    # Assert
    assert used == set(plugin["userConfig"])
    assert plugin["userConfig"]["password"]["sensitive"] is True
    assert all(o["title"] and o["description"] for o in plugin["userConfig"].values())


def test__codex_and_claude__launch_the_same_server() -> None:
    # Arrange
    claude = load(PLUGIN / ".claude-plugin" / "plugin.json")["mcpServers"]["hse-lms"]
    codex = load(PLUGIN / "mcp.json")["mcpServers"]["hse-lms"]

    # Assert
    assert codex["type"] == "stdio"
    assert (codex["command"], codex["args"]) == (claude["command"], claude["args"]) == ("uvx", ["hse-lms-mcp@latest"])


def test__marketplaces__point_at_the_plugin() -> None:
    # Arrange
    claude = load(ROOT / ".claude-plugin" / "marketplace.json")
    codex = load(ROOT / ".agents" / "plugins" / "marketplace.json")

    # Act
    paths = [claude["plugins"][0]["source"], codex["plugins"][0]["source"]["path"]]

    # Assert
    assert [p["name"] for p in claude["plugins"]] == [p["name"] for p in codex["plugins"]] == ["hse-lms"]
    assert all((ROOT / p).resolve() == PLUGIN for p in paths)
    assert (PLUGIN / load(PLUGIN / "plugin.json")["extensions"]["com.openai"]["interface"]["logo"]).is_file()


def test__mcpb__bundle__pins_this_version_and_lists_every_tool(tmp_path: Path) -> None:
    # Arrange
    mod = build_mcpb()

    # Act
    out = mod.write_bundle(tmp_path / "mcpb")

    # Assert
    manifest = load(out / "manifest.json")
    assert manifest["version"] == __version__
    assert manifest["server"]["type"] == "uv"
    assert f'"hse-lms-mcp=={__version__}"' in (out / "pyproject.toml").read_text()
    assert "from hse_lms.mcp_server import main" in (out / "src" / "server.py").read_text()
    assert len(manifest["tools"]) >= 70
    assert {"submit_assignment", "electives_apply", "vkr_search"} <= {t["name"] for t in manifest["tools"]}
    assert manifest["user_config"]["password"]["sensitive"] is True
    assert set(manifest["server"]["mcp_config"]["env"]) == {
        "HSE_LMS_USERNAME",
        "HSE_LMS_PASSWORD",
        "HSE_LMS_READ_ONLY",
        "HSE_LMS_DISABLED_TOOLS",
    }
    assert (out / "icon.png").is_file()


def test__mcpb__plugin_version_mismatch__refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    mod = build_mcpb()
    monkeypatch.setattr(mod, "version", lambda: "0.0.1")

    # Act / Assert
    with pytest.raises(SystemExit, match=r"plugin\.json is"):
        mod.write_bundle(tmp_path / "mcpb")


def test__mcpb__first_sentence() -> None:
    # Act
    got = build_mcpb().first_sentence("Courses of the user.\n Second sentence. Third.")

    # Assert
    assert got == "Courses of the user."
