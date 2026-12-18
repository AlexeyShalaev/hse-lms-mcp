# Плагины для Claude и Codex

Плагин ставит MCP-сервер `hse-lms-mcp` в приложение одним шагом. Сервер работает на вашем компьютере: хостить ничего
не нужно, данные идут только между вашим компьютером и сайтами ВШЭ (см. [Конфиденциальность](../privacy.md)).

| Приложение | Что ставится | Где взять |
|---|---|---|
| Claude Code (терминал, VS Code, JetBrains) | плагин `hse-lms` | маркетплейс `AlexeyShalaev/hse-lms-mcp` |
| Claude Desktop | расширение `hse-lms.mcpb` | [последний релиз](https://github.com/AlexeyShalaev/hse-lms-mcp/releases/latest/download/hse-lms.mcpb) |
| Codex (CLI и приложение) | плагин `hse-lms` | маркетплейс `AlexeyShalaev/hse-lms-mcp` |

!!! note "Неофициальный проект"
    Плагин сделан студентом и не связан с НИУ ВШЭ. Он работает только с вашим собственным аккаунтом.

## Что нужно заранее

[uv](https://docs.astral.sh/uv/getting-started/installation/): через `uvx` Claude Code и Codex запускают сервер, а
Claude Desktop ставит им зависимости расширения.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh      # macOS, Linux
powershell -c "irm https://astral.sh/uv/install.ps1 | iex"   # Windows
```

## Claude Code

```text
/plugin marketplace add AlexeyShalaev/hse-lms-mcp
/plugin install hse-lms@hse-lms-mcp
```

То же из терминала: `claude plugin marketplace add AlexeyShalaev/hse-lms-mcp`, затем
`claude plugin install hse-lms@hse-lms-mcp`.

При установке плагин спросит настройки:

| Настройка | Что это |
|---|---|
| HSE login | почта ВШЭ (`name@edu.hse.ru`) |
| HSE password | пароль ВШЭ; хранится в защищённом хранилище Claude Code, а не в `settings.json` |
| Read only | выключить все инструменты, которые что-то меняют (сдача, заявки, выбор курсов) |
| Disabled tools | выключить отдельные инструменты: имена или шаблоны через запятую, например `electives_*,sop_submit` |

Логин и пароль можно оставить пустыми, если они уже сохранены командой `uvx --from hse-lms-mcp hse-lms login --setup`:
сервер найдёт их в связке ключей. Поменять настройки: `claude plugin configure hse-lms@hse-lms-mcp`.

Плагин запускает `uvx hse-lms-mcp@latest`, поэтому новая версия сервера подхватывается при следующем запуске.
Если раньше вы подключали сервер вручную (`claude mcp add hse-lms ...`), удалите ту запись
(`claude mcp remove hse-lms`), иначе инструменты будут в двух экземплярах.

## Claude Desktop

1. Скачайте [hse-lms.mcpb](https://github.com/AlexeyShalaev/hse-lms-mcp/releases/latest/download/hse-lms.mcpb)
   (версии лежат в [релизах](https://github.com/AlexeyShalaev/hse-lms-mcp/releases)).
2. Откройте файл двойным щелчком или в Claude Desktop: **Settings → Extensions → Advanced settings → Install
   Extension…**
3. Заполните те же настройки, что и в Claude Code. Пароль Claude Desktop хранит в связке ключей системы.

Первый запуск занимает до минуты: uv ставит Python-зависимости расширения. Расширение закреплено за своей версией
сервера; чтобы обновиться, поставьте `.mcpb` из нового релиза.

## Codex

```bash
codex plugin marketplace add AlexeyShalaev/hse-lms-mcp
```

Затем включите плагин `hse-lms` в списке плагинов приложения Codex (или ChatGPT для компьютера). В проекте его можно
включить и в `.codex/config.toml`:

```toml
[plugins."hse-lms@hse-lms-mcp"]
enabled = true
```

У плагинов Codex нет формы настроек, поэтому логин и пароль сохраните один раз командой:

```bash
uvx --from hse-lms-mcp hse-lms login --setup
```

Выключить инструменты в Codex можно его собственными настройками MCP (`enabled_tools`, режим подтверждения) или
переменными `HSE_LMS_READ_ONLY` и `HSE_LMS_DISABLED_TOOLS` в окружении, из которого запускается Codex
(см. [Настройка](configuration.md)).

## Инструменты, которые меняют данные

Все инструменты включены по умолчанию, в том числе сдача заданий, анкета СОП, заявки на курсы и обращения в
сервис-деск. Клиент спрашивает разрешение на каждый такой вызов; сервер сам просит агента показать вам, что будет
отправлено. Выключить все записи сразу можно настройкой **Read only**.

## Если не работает

| Что видно | Что делать |
|---|---|
| `uvx: command not found`, сервер не стартует | поставьте uv; приложениям, запущенным из Dock или меню «Пуск», может быть не виден `~/.local/bin`, тогда перезапустите приложение после установки uv или войдите в систему заново |
| инструменты есть, но вход не проходит | проверьте логин и пароль в настройках плагина или выполните `uvx --from hse-lms-mcp hse-lms login` в терминале |
| инструменты в двух экземплярах | удалите ручную запись `hse-lms` из настроек MCP клиента |
