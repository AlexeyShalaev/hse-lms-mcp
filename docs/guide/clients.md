# Подключение к ИИ-клиентам

MCP-сервер `hse-lms-mcp` подключается к любому клиенту с поддержкой MCP. Ниже готовые настройки для популярных
клиентов: локальный запуск через stdio и подключение к своему серверу по HTTP.

!!! tip "Проще: плагин"
    В Claude Code, Claude Desktop и Codex сервер ставится плагином в один шаг, без ручных конфигов:
    [Плагины для Claude и Codex](plugins.md).

## Перед подключением

1. Поставьте [uv](https://docs.astral.sh/uv/): через него клиент запускает сервер командой `uvx hse-lms-mcp`.
2. Один раз сохраните логин и пароль, тогда в конфигах клиентов не будет секретов:

    ```bash
    uvx --from hse-lms-mcp hse-lms login --setup
    ```

    Пароль уйдёт в системную связку ключей (или в `~/.config/hse-lms/credentials.json` с правами 600).
    Сервер, запущенный клиентом от вашего пользователя, найдёт его сам.

3. Если связку ключей использовать нельзя, передайте учётные данные переменными окружения сервера:
   `HSE_LMS_USERNAME` и `HSE_LMS_PASSWORD` (или `HSE_LMS_PASSWORD_FILE`). Примеры ниже показывают, куда их писать.
   Полный список переменных в разделе [Настройка](configuration.md).

!!! warning "Инструменты, которые меняют данные"
    Все инструменты включены по умолчанию, в том числе меняющие данные: сдача задания (`submit_assignment`),
    прохождение тестов (`start_quiz_attempt`, `set_quiz_answer`, `finish_quiz_attempt` и др.), отправка анкеты СОП (`sop_submit`), подача, выбор расписания и отзыв заявок на курсы (`electives_apply`,
    `electives_choose_schedule`, `electives_withdraw`), обращения в сервис-деск: подача, комментарий, файлы,
    отмена и согласование (`servicedesk_create_request`, `servicedesk_add_comment`, `servicedesk_add_attachments`,
    `servicedesk_transition_request`, `servicedesk_answer_approval`). Клиент спрашивает разрешение на каждый
    такой вызов.
    Отключить можно любой инструмент: `HSE_LMS_DISABLED_TOOLS=electives_apply,sop_*` (имена или шаблоны через
    запятую) или все меняющие сразу: `HSE_LMS_READ_ONLY=1`. Подробно в разделе [Настройка](configuration.md).

!!! tip "Приложения с графическим интерфейсом не видят `uvx`"
    Claude Desktop, Cursor и другие программы, запущенные из Dock, часто не знают ваш `PATH`. Если сервер
    не стартует, укажите полный путь: узнайте его командой `which uvx` (macOS, Linux) или `where uvx` (Windows)
    и подставьте вместо `"uvx"`.

Проверка после подключения: попросите агента вызвать инструмент `whoami` или спросите «какие у меня дедлайны
на неделе?».

## Claude Code

Одной командой, для всех проектов:

```bash
claude mcp add --scope user --transport stdio hse-lms -- uvx hse-lms-mcp
```

С учётными данными в окружении сервера (между `--env` и именем сервера должна стоять другая опция):

```bash
claude mcp add --scope user --env HSE_LMS_USERNAME=you@edu.hse.ru --env HSE_LMS_PASSWORD=... \
  --transport stdio hse-lms -- uvx hse-lms-mcp
```

Для команды проекта настройку можно положить в `.mcp.json` в корне репозитория. `${VAR}` подставляется
из окружения, поэтому секрет в файл не попадает:

```json
{
  "mcpServers": {
    "hse-lms": {
      "type": "stdio",
      "command": "uvx",
      "args": ["hse-lms-mcp"],
      "env": {
        "HSE_LMS_USERNAME": "${HSE_LMS_USERNAME}",
        "HSE_LMS_PASSWORD": "${HSE_LMS_PASSWORD}"
      }
    }
  }
}
```

Свой сервер по HTTP:

```bash
claude mcp add --scope user --transport http hse-lms https://lms.example.com/mcp \
  --header "Authorization: Bearer <токен>"
```

Проверить: `claude mcp list`, внутри сессии `/mcp`.

## Claude Desktop

Файл `claude_desktop_config.json`:

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- Linux: `~/.config/Claude/claude_desktop_config.json`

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

Учётные данные, если не делали `login --setup`, добавьте ключом `"env": {"HSE_LMS_USERNAME": "...", "HSE_LMS_PASSWORD": "..."}`.
После правки перезапустите Claude Desktop полностью.

## Codex (OpenAI)

Codex CLI, приложение и расширение для IDE читают общий `~/.codex/config.toml` (или `.codex/config.toml` в доверенном
проекте).

```bash
codex mcp add hse-lms -- uvx hse-lms-mcp
```

То же вручную:

```toml
[mcp_servers.hse-lms]
command = "uvx"
args = ["hse-lms-mcp"]
# передать переменные из вашего окружения, не записывая значения в файл
env_vars = ["HSE_LMS_USERNAME", "HSE_LMS_PASSWORD"]
# первый запуск uvx скачивает пакет, дайте ему время
startup_timeout_sec = 60
```

Свой сервер по HTTP: токен Codex возьмёт из переменной окружения и отправит как `Authorization: Bearer`.

```toml
[mcp_servers.hse-lms]
url = "https://lms.example.com/mcp"
bearer_token_env_var = "HSE_LMS_MCP_TOKEN"
```

Проверить: `codex mcp list`, внутри сессии `/mcp`.

## OpenCode

Проще всего добавить командой, она сама запишет настройку в нужном формате:

```bash
opencode mcp add hse-lms --global -- uvx hse-lms-mcp
```

Вручную в `opencode.json` (формат текущей документации, ключ `mcp.servers`; старые версии OpenCode держат серверы
прямо под `mcp`). Секреты подставляются через `{env:NAME}`, ключ окружения называется `environment`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "hse-lms": {
        "type": "local",
        "command": ["uvx", "hse-lms-mcp"],
        "environment": {
          "HSE_LMS_USERNAME": "{env:HSE_LMS_USERNAME}",
          "HSE_LMS_PASSWORD": "{env:HSE_LMS_PASSWORD}"
        }
      }
    }
  }
}
```

Свой сервер по HTTP (`oauth: false` обязателен: по умолчанию OpenCode ждёт OAuth):

```json
{
  "mcp": {
    "servers": {
      "hse-lms": {
        "type": "remote",
        "url": "https://lms.example.com/mcp",
        "oauth": false,
        "headers": { "Authorization": "Bearer {env:HSE_LMS_MCP_TOKEN}" }
      }
    }
  }
}
```

Проверить: `opencode mcp list`.

## oh-my-pi (omp)

Файл `~/.omp/agent/mcp.json` (для всех проектов) или `.omp/mcp.json` в проекте. `${VAR}` и `${VAR:-default}`
подставляются из окружения. Внутри сессии можно запустить мастер `/mcp add`.

```json
{
  "mcpServers": {
    "hse-lms": {
      "type": "stdio",
      "command": "uvx",
      "args": ["hse-lms-mcp"],
      "env": {
        "HSE_LMS_USERNAME": "${HSE_LMS_USERNAME}",
        "HSE_LMS_PASSWORD": "${HSE_LMS_PASSWORD}"
      }
    }
  }
}
```

Свой сервер по HTTP:

```json
{
  "mcpServers": {
    "hse-lms": {
      "type": "http",
      "url": "https://lms.example.com/mcp",
      "headers": { "Authorization": "Bearer ${HSE_LMS_MCP_TOKEN}" }
    }
  }
}
```

Проверить: `/mcp list`, `/mcp test hse-lms`; после правки файла `/mcp reload`.

## Cursor

Файл `~/.cursor/mcp.json` (для всех проектов) или `.cursor/mcp.json` в проекте. Переменные окружения
подставляются как `${env:NAME}`.

```json
{
  "mcpServers": {
    "hse-lms": {
      "type": "stdio",
      "command": "uvx",
      "args": ["hse-lms-mcp"],
      "env": {
        "HSE_LMS_USERNAME": "${env:HSE_LMS_USERNAME}",
        "HSE_LMS_PASSWORD": "${env:HSE_LMS_PASSWORD}"
      }
    }
  }
}
```

Свой сервер по HTTP:

```json
{
  "mcpServers": {
    "hse-lms": {
      "url": "https://lms.example.com/mcp",
      "headers": { "Authorization": "Bearer ${env:HSE_LMS_MCP_TOKEN}" }
    }
  }
}
```

## VS Code (GitHub Copilot)

Команда добавит сервер в профиль VS Code:

```bash
code --add-mcp '{"name":"hse-lms","type":"stdio","command":"uvx","args":["hse-lms-mcp"]}'
```

Для проекта: файл `.mcp.json` в корне рабочей папки, тот же формат `mcpServers`, что у Claude Code выше
(`${NAME}` подставляется из окружения). Старый формат `.vscode/mcp.json` с ключом `servers` ещё читается,
но для новых настроек VS Code рекомендует `.mcp.json`.

## Zed

В настройках (`zed: open settings file`), ключ `context_servers`:

```json
{
  "context_servers": {
    "hse-lms": {
      "command": "uvx",
      "args": ["hse-lms-mcp"],
      "env": {}
    }
  }
}
```

Свой сервер по HTTP: `"hse-lms": {"url": "https://lms.example.com/mcp", "headers": {"Authorization": "Bearer <токен>"}}`.

## Gemini CLI

Файл `~/.gemini/settings.json`, ключ `mcpServers`. Для Streamable HTTP используется `httpUrl`, не `url`.

```bash
gemini mcp add --scope user hse-lms uvx hse-lms-mcp
```

```json
{
  "mcpServers": {
    "hse-lms": {
      "command": "uvx",
      "args": ["hse-lms-mcp"],
      "env": { "HSE_LMS_USERNAME": "$HSE_LMS_USERNAME", "HSE_LMS_PASSWORD": "$HSE_LMS_PASSWORD" }
    }
  }
}
```

## Другие клиенты

Подойдёт любой клиент, который умеет запускать MCP-сервер командой:

- команда `uvx`, аргументы `["hse-lms-mcp"]` (или `hse-lms-mcp` без аргументов, если пакет установлен через
  `uv tool install hse-lms-mcp` или `pip`);
- переменные окружения, если нужны: `HSE_LMS_USERNAME`, `HSE_LMS_PASSWORD`, `HSE_LMS_DISABLED_TOOLS`,
  `HSE_LMS_READ_ONLY`.

Для удалённого сервера: адрес `https://<ваш-хост>/mcp`, транспорт Streamable HTTP, заголовок
`Authorization: Bearer <токен>`. Как поднять такой сервер, описано в разделе [Свой сервер и сдача заданий](advanced.md).

## Если не работает

| Симптом | Что делать |
|---|---|
| Сервер не стартует, `uvx: command not found` | укажите полный путь к `uvx` (`which uvx`) |
| Таймаут при первом запуске | `uvx` скачивает пакет; увеличьте таймаут старта клиента или один раз выполните `uvx hse-lms-mcp --help` |
| `SessionExpiredError: ... no credentials` | выполните `hse-lms login --setup` или передайте `HSE_LMS_USERNAME`/`HSE_LMS_PASSWORD` |
| `LoginError: Keycloak rejected the password` | проверьте пароль; сервер больше не пробует его до перезапуска, чтобы не заблокировать аккаунт |
| Нет инструмента, например `submit_assignment` | уберите его из `HSE_LMS_DISABLED_TOOLS`, снимите `HSE_LMS_READ_ONLY` и `HSE_LMS_ALLOW_SUBMIT=0`, перезапустите клиент |
| `401 unauthorized` от своего сервера | клиент не передал `Authorization: Bearer` или токен не совпадает с `HSE_LMS_MCP_TOKEN` |
