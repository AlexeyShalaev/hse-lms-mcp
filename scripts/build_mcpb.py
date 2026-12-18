"""Build the Claude Desktop extension (``.mcpb``) of the MCP server.

The bundle holds no code of the server: a ``pyproject.toml`` that pins ``hse-lms-mcp`` to this version, a two-line
entry point and the manifest. Claude Desktop runs it as a ``uv`` server, so ``uv`` installs the package from PyPI on
the user's computer. Description, keywords and settings come from the Claude Code plugin manifest, so the two never
drift apart; the tool list comes from the server itself.

    uv run python scripts/build_mcpb.py            # write dist/mcpb/ and validate it
    uv run python scripts/build_mcpb.py --pack     # also pack dist/hse-lms-<version>.mcpb

Packing needs ``npx`` (Node.js); the CLI version is pinned below.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from hse_lms.mcp_server import build_server

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "plugins" / "hse-lms"
MCPB_CLI = "@anthropic-ai/mcpb@2.1.2"
DOCS = "https://alexeyshalaev.github.io/hse-lms-mcp/"

LONG_DESCRIPTION = """\
Unofficial MCP server for HSE University. It reads and, when you ask, writes your own data in:

- SmartLMS (edu.hse.ru): courses, deadlines, grades, assignment texts, forums, files, submissions;
- the personal cabinet (lk.hse.ru): timetable, notifications, requests, scholarships, the staff directory;
- course selection (courseselect.hse.ru): catalogs, the study plan, applications and group schedules;
- the service desk (pmo.hse.ru), the teaching evaluation survey, the theses catalog and the class timetable.

Every tool is on by default; tools that change something ask for your confirmation in Claude. Switch any of them
off in the settings, or all writes at once with "Read only".

The server runs on your computer. Your login and password are kept in Claude's secure storage and sent only to HSE
sign-in pages. Not affiliated with HSE University.
"""


def version() -> str:
    found = re.search(r'__version__ = "([^"]+)"', (ROOT / "hse_lms" / "__version__.py").read_text())
    if not found:
        raise SystemExit("no __version__ in hse_lms/__version__.py")
    return found.group(1)


def tool_list() -> list[dict[str, str]]:
    server = build_server(allow_submit=True, allow_sop_submit=True, disabled_tools=[], read_only=False)
    found = asyncio.run(server.list_tools())
    return [{"name": t.name, "description": first_sentence(t.description or t.name)} for t in found]


def first_sentence(text: str) -> str:
    line = " ".join(text.split())
    end = line.find(". ")
    return line if end < 0 else line[: end + 1]


def manifest(plugin: dict[str, Any], ver: str) -> dict[str, Any]:
    server = plugin["mcpServers"]["hse-lms"]
    user_config = {
        key: {k: v for k, v in opt.items() if k in ("type", "title", "description", "sensitive", "default", "required")}
        for key, opt in plugin["userConfig"].items()
    }
    return {
        "manifest_version": "0.4",
        "name": plugin["name"],
        "display_name": plugin["displayName"],
        "version": ver,
        "description": "Your HSE deadlines, grades, courses, timetable and requests, from a local MCP server",
        "long_description": LONG_DESCRIPTION,
        "author": plugin["author"],
        "repository": {"type": "git", "url": plugin["repository"]},
        "homepage": plugin["homepage"],
        "documentation": plugin["homepage"],
        "support": plugin["repository"] + "/issues",
        "icon": "icon.png",
        "server": {
            "type": "uv",
            "entry_point": "src/server.py",
            "mcp_config": {
                "command": "uv",
                "args": ["run", "--directory", "${__dirname}", "src/server.py"],
                "env": server["env"],
            },
        },
        "tools": tool_list(),
        "tools_generated": False,
        "keywords": plugin["keywords"],
        "license": plugin["license"],
        "privacy_policies": [DOCS + "privacy/"],
        "compatibility": {"platforms": ["darwin", "win32", "linux"], "runtimes": {"python": ">=3.10"}},
        "user_config": user_config,
    }


def write_bundle(out: Path) -> Path:
    plugin = json.loads((PLUGIN / ".claude-plugin" / "plugin.json").read_text())
    ver = version()
    if plugin["version"] != ver:
        raise SystemExit(f"plugin.json is {plugin['version']}, the package is {ver}")
    if out.exists():
        shutil.rmtree(out)
    (out / "src").mkdir(parents=True)
    (out / "manifest.json").write_text(json.dumps(manifest(plugin, ver), indent=2, ensure_ascii=False) + "\n")
    (out / "pyproject.toml").write_text(
        "[project]\n"
        'name = "hse-lms-desktop"\n'
        f'version = "{ver}"\n'
        'description = "Claude Desktop extension of hse-lms-mcp"\n'
        'requires-python = ">=3.10"\n'
        f'dependencies = ["hse-lms-mcp=={ver}"]\n'
    )
    (out / "src" / "server.py").write_text(
        '"""Entry point of the Claude Desktop extension: the hse-lms-mcp server over stdio."""\n\n'
        "from hse_lms.mcp_server import main\n\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    )
    (out / ".mcpbignore").write_text(".venv/\nuv.lock\n__pycache__/\n")
    shutil.copy(PLUGIN / "assets" / "icon.png", out / "icon.png")
    shutil.copy(ROOT / "LICENSE", out / "LICENSE")
    return out


def mcpb(*args: str) -> None:
    subprocess.run(["npx", "-y", MCPB_CLI, *args], check=True)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=ROOT / "dist" / "mcpb", help="bundle directory")
    ap.add_argument("--pack", action="store_true", help="pack dist/hse-lms-<version>.mcpb")
    ap.add_argument("--no-validate", action="store_true", help="skip `mcpb validate` (no Node.js)")
    a = ap.parse_args(argv)
    out = write_bundle(a.out)
    print(f"bundle: {out}")
    if not a.no_validate:
        mcpb("validate", str(out / "manifest.json"))
    if a.pack:
        target = out.parent / f"hse-lms-{version()}.mcpb"
        mcpb("pack", str(out), str(target))
        print(f"packed: {target}")


if __name__ == "__main__":
    main()
