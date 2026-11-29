# Быстрый старт

## 1. Установить

```bash
uv tool install hse-lms-mcp
```

Появятся две команды: `hse-lms` (CLI) и `hse-lms-mcp` (MCP-сервер).

## 2. Войти

```bash
hse-lms login --setup
```

Команда спросит почту и пароль ВШЭ. Пароль сохранится в системную связку ключей (Keychain на macOS, Credential Manager
на Windows, Secret Service на Linux). Если связки нет, он попадёт в `~/.config/hse-lms/credentials.json` с правами 600.

Проверить сессию можно в любой момент:

```bash
hse-lms login
# OK: session is alive; userid 123456
```

## 3. Посмотреть дедлайны и оценки

```bash
hse-lms deadlines --ahead 14
hse-lms courses
hse-lms course 12345 --text
hse-lms grades 12345
hse-lms module 67890 --type assign
```

`--json` перед командой выводит машиночитаемый JSON: `hse-lms --json deadlines`.

## 4. Подключить к ИИ-агенту

Claude Code:

```bash
claude mcp add hse-lms -- uvx hse-lms-mcp
```

Claude Desktop, Cursor и другие клиенты (`mcpServers` в конфиге):

```json
{
  "mcpServers": {
    "hse-lms": {
      "command": "uvx",
      "args": ["hse-lms-mcp"]
    }
  }
}
```

Настройки для Codex, OpenCode, oh-my-pi, Cursor, VS Code, Zed, Gemini CLI и подключение к своему серверу по HTTP: [Подключение к ИИ-клиентам](clients.md).

Теперь можно спросить агента: «какие у меня дедлайны на этой неделе и что уже сдано?»

## 5. Из кода

```python
from hse_lms import Lms

with Lms() as lms:
    for d in lms.deadlines(days_ahead=7):
        print(d.due, d.course, d.name)
```

Дальше: [Настройка](configuration.md), [Свой сервер и сдача заданий](advanced.md).
