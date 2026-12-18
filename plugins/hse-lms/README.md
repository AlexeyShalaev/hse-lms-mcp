# hse-lms plugin

Unofficial plugin for HSE University study systems: SmartLMS (edu.hse.ru) courses, deadlines, grades and submissions,
the personal cabinet (lk.hse.ru), course selection, the service desk, teaching evaluation, the theses catalog and the
class timetable. It runs the [hse-lms-mcp](https://github.com/AlexeyShalaev/hse-lms-mcp) MCP server on your computer
with `uvx hse-lms-mcp@latest`; nothing is hosted. Needs [uv](https://docs.astral.sh/uv/).

- Claude Code: `/plugin marketplace add AlexeyShalaev/hse-lms-mcp`, then `/plugin install hse-lms@hse-lms-mcp`.
- Codex: `codex plugin marketplace add AlexeyShalaev/hse-lms-mcp`, then enable `hse-lms`; save the login once with
  `uvx --from hse-lms-mcp hse-lms login --setup`.
- Claude Desktop: install `hse-lms.mcpb` from the [latest release](https://github.com/AlexeyShalaev/hse-lms-mcp/releases/latest).

Files: `.claude-plugin/plugin.json` (Claude Code), `plugin.json` and `mcp.json` (Codex, Agent Plugins format),
`assets/icon.png`. The Claude Desktop bundle is built from the Claude Code manifest by `scripts/build_mcpb.py`.

Guide (in Russian): https://alexeyshalaev.github.io/hse-lms-mcp/guide/plugins/ ·
Privacy: https://alexeyshalaev.github.io/hse-lms-mcp/privacy/
