# hse-lms-mcp

Неофициальный SDK, CLI и MCP-сервер для учебных систем ВШЭ. Курсы, дедлайны, оценки, задания, форумы и файлы
из SmartLMS (edu.hse.ru), а также расписание и заявки из личного кабинета, оценка преподавания (СОП), обращения
в сервис-деск и выбор курсов в коде, в терминале или у ИИ-агента: Claude, Cursor и любой MCP-клиент. Вход один, через единый вход ВШЭ.

[![PyPI](https://img.shields.io/pypi/v/hse-lms-mcp?color=blue)](https://pypi.org/project/hse-lms-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/hse-lms-mcp)](https://pypi.org/project/hse-lms-mcp/)
[![License](https://img.shields.io/github/license/AlexeyShalaev/hse-lms-mcp)](LICENSE)
[![CI](https://github.com/AlexeyShalaev/hse-lms-mcp/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/AlexeyShalaev/hse-lms-mcp/actions/workflows/ci.yml)
[![Image](https://img.shields.io/badge/ghcr.io-hse--lms--mcp-blue?logo=docker)](https://github.com/AlexeyShalaev/hse-lms-mcp/pkgs/container/hse-lms-mcp)
[![Docs](https://img.shields.io/badge/docs-online-blue)](https://alexeyshalaev.github.io/hse-lms-mcp/)

> **Полная документация → [alexeyshalaev.github.io/hse-lms-mcp](https://alexeyshalaev.github.io/hse-lms-mcp/)**

> [!TIP]
> **Пишете интеграцию с ИИ-ассистентом?** Дайте ему
> **[одну страницу](https://alexeyshalaev.github.io/hse-lms-mcp/agents/)** вместо всего сайта: весь API, правила,
> без которых код ломается (пароль пробуется один раз, тип модуля нужен для `module()`, запись только по явному
> разрешению), и ошибки, которые модели делают с этим API.

Проект не связан с НИУ ВШЭ. Работает только с вашим собственным аккаунтом и ходит на сайты как браузер:
не чаще запроса в 0,7 с и только по https на edu.hse.ru, lk.hse.ru, lms.hse.ru, pmo.hse.ru,
courseselect.hse.ru, www.hse.ru (открытый каталог ВКР) и единый вход saml.hse.ru.

---

## Quick start

```bash
uv tool install hse-lms-mcp
hse-lms login --setup        # почта и пароль ВШЭ, пароль уйдёт в системную связку ключей
hse-lms deadlines --ahead 14
```

Подключить к Claude Code:

```bash
claude mcp add hse-lms -- uvx hse-lms-mcp
```

И спросить агента: «какие у меня дедлайны на этой неделе и что уже сдано?»

### Плагин для Claude Code, Claude Desktop и Codex

Сервер работает на вашем компьютере, хостить ничего не нужно. Нужен только [uv](https://docs.astral.sh/uv/).

| Приложение | Как поставить |
|---|---|
| Claude Code | `/plugin marketplace add AlexeyShalaev/hse-lms-mcp`, затем `/plugin install hse-lms@hse-lms-mcp` |
| Claude Desktop | скачать [hse-lms.mcpb](https://github.com/AlexeyShalaev/hse-lms-mcp/releases/latest/download/hse-lms.mcpb) и открыть его, или Settings → Extensions → Install Extension |
| Codex | `codex plugin marketplace add AlexeyShalaev/hse-lms-mcp`, затем включить `hse-lms` в списке плагинов |

Логин и пароль плагин спросит при установке (Codex берёт их из `hse-lms login --setup`). Подробно:
[Плагины](https://alexeyshalaev.github.io/hse-lms-mcp/guide/plugins/).

Или подключить сервер вручную:

| Клиент | Как подключить |
|---|---|
| Claude Code | `claude mcp add --scope user --transport stdio hse-lms -- uvx hse-lms-mcp` |
| Codex | `codex mcp add hse-lms -- uvx hse-lms-mcp` |
| OpenCode | `opencode mcp add hse-lms --global -- uvx hse-lms-mcp` |
| oh-my-pi (omp) | `~/.omp/agent/mcp.json`: `"hse-lms": {"type": "stdio", "command": "uvx", "args": ["hse-lms-mcp"]}` |
| Claude Desktop, Cursor, VS Code, Zed, Gemini CLI | [готовые конфиги](https://alexeyshalaev.github.io/hse-lms-mcp/guide/clients/) |

Подробно, с переменными окружения и подключением к своему серверу по HTTP:
[Подключение к ИИ-клиентам](https://alexeyshalaev.github.io/hse-lms-mcp/guide/clients/).

Свой сервер одной командой: `docker run ghcr.io/alexeyshalaev/hse-lms-mcp`, подробности в
[документации](https://alexeyshalaev.github.io/hse-lms-mcp/guide/advanced/).

---

## Возможности

| | SDK (`hse_lms.Lms`) | CLI (`hse-lms`) | MCP-инструмент |
|---|---|---|---|
| Проверить сессию, войти заново | `login()`, `whoami()` | `login` | `whoami` |
| Мои курсы | `courses()` | `courses` | `list_courses` |
| Разделы и элементы курса | `course(id)` | `course <id>` | `get_course` |
| Дедлайны по всем курсам | `deadlines()` | `deadlines` | `get_deadlines` |
| Задание: описание, сроки, статус сдачи, отзыв | `module(cmid, "assign")` | `module <cmid> --type assign` | `get_module` |
| Страница, ссылка, тест, папка, файл | `module(cmid, type)` | `module` | `get_module` |
| Оценки по курсу | `grades(id)` | `grades <id>` | `get_grades` |
| Тест: попытки, разбор завершённой (вопросы, ответы, баллы) | `quiz_attempts(cmid)`, `quiz_review(cmid)` | `quiz <cmid> [--review]` | `list_quiz_attempts`, `get_quiz_review` |
| Тест: сроки и лимиты, прогресс и вопросы текущей попытки | `Quiz().info(cmid)`, `status()`, `questions()` | | `get_quiz_info`, `get_quiz_attempt_status`, `get_quiz_questions` |
| Тест: начать, ответить, приложить файлы, завершить | `Quiz(allow_attempts=True).start()`, `set_answer()`, `attach_files()`, `finish()` и др. | | `start_quiz_attempt`, `set_quiz_answer`, `attach_quiz_files`, `finish_quiz_attempt` и др. |
| Форум (объявления) | `forum(cmid)` | `forum <cmid>` | `get_forum` |
| Скачать файл | `download(url_or_cmid)` | `download` | `download_file` |
| Сдать задание (выключено по умолчанию) | `submit_assignment(cmid, files)` | `submit` | `submit_assignment` |
| Оценка преподавания (СОП): раунды, вопросы, отправка (выключена по умолчанию) | `Sop().events()`, `form()`, `submit()` | `sop list\|form\|submit` | `sop_*` |
| Обращения в сервис-деск pmo.hse.ru: статусы, ответы, формы; подача заявки, комментарий, файлы, отмена | `ServiceDesk().requests()`, `create_request()` и др. | `desk …` | `servicedesk_*` |
| Личный кабинет lk.hse.ru: расписание, уведомления и объявления, все заявки, каталог сервисов и поля форм заявок, сотрудники и подразделения, FAQ, отзыв команде ЕЛК | `Lk().schedule()` и др. | `lk …` | `lk_*` |
| Курсы по выбору: каталоги, заявки, выбор расписания, отзыв | `Electives().apply()` и др. | `electives …` | `electives_*` |
| Каталог ВКР www.hse.ru/edu/vkr: поиск, аннотации, полные тексты, без входа | `Vkr().search()` и др. | `vkr …` | `vkr_*` |
| Расписание РУЗ любой группы или преподавателя, без входа | `Ruz().schedule()` и др. | `ruz …` | `ruz_*` |

**Вход** двумя способами, их можно сочетать:

- логин и пароль ВШЭ: из переменных окружения, Docker-секрета, системной связки ключей или `credentials.json`.
  Пока жива SSO-сессия Keycloak, сессия LMS продлевается без пароля, а пароль пробуется максимум один раз;
- кука `MoodleSession` из браузера (`HSE_LMS_COOKIE`).

**Где запускать:** локально через stdio, на своём сервере по HTTP с bearer-токеном
(`ghcr.io/alexeyshalaev/hse-lms-mcp`) или просто как библиотеку в своём коде.

## SDK

```python
from hse_lms import Lms

with Lms() as lms:  # или Lms(cookie="..."), Lms(username="...", password="...")
    for d in lms.deadlines(days_ahead=14):
        print(d.due, d.course, d.name)

    detail = lms.module(67890, "assign")
    if detail.submission and not detail.submission.submitted:
        print("ещё не сдано:", detail.title)
```

## Безопасность

- Пароль, куки и `sesskey` не попадают в вывод, логи и тексты ошибок; сессия хранится с правами 600.
- Пароль пробуется один раз за процесс: Keycloak блокирует аккаунт за перебор.
- Редирект на другой хост, на http или на другой порт считается ошибкой. `logout.php` не вызывается.
- Запись в LMS включается только явно; перед сдачей проверяются настройки задания, после сдачи файлы сверяются
  по SHA-256.

Один экземпляр обслуживает один аккаунт. Не разворачивайте общий сервер, куда другие люди вводят пароли ВШЭ.

## Документация

- [Для ИИ-агентов](https://alexeyshalaev.github.io/hse-lms-mcp/agents/): вся библиотека на одной странице
- [Быстрый старт](https://alexeyshalaev.github.io/hse-lms-mcp/guide/quickstart/)
- [Плагины для Claude и Codex](https://alexeyshalaev.github.io/hse-lms-mcp/guide/plugins/): установка в один шаг
- [Подключение к ИИ-клиентам](https://alexeyshalaev.github.io/hse-lms-mcp/guide/clients/): Claude Code, Codex, OpenCode, oh-my-pi, Cursor, VS Code, Zed, Gemini CLI
- [Настройка](https://alexeyshalaev.github.io/hse-lms-mcp/guide/configuration/): учётные данные, переменные, файлы
- [Свой сервер и сдача заданий](https://alexeyshalaev.github.io/hse-lms-mcp/guide/advanced/)
- [Оценка преподавания (СОП)](https://alexeyshalaev.github.io/hse-lms-mcp/guide/sop/): lms.hse.ru/rt
- [Обращения в сервис-деск](https://alexeyshalaev.github.io/hse-lms-mcp/guide/servicedesk/): pmo.hse.ru, чтение и подача заявок
- [Личный кабинет](https://alexeyshalaev.github.io/hse-lms-mcp/guide/lk/): lk.hse.ru: расписание, заявки, сервисы, сотрудники
- [Курсы по выбору](https://alexeyshalaev.github.io/hse-lms-mcp/guide/electives/): courseselect.hse.ru: каталоги, заявки, расписание
- [Каталог ВКР](https://alexeyshalaev.github.io/hse-lms-mcp/guide/vkr/): www.hse.ru/edu/vkr, без входа
- [Расписание РУЗ](https://alexeyshalaev.github.io/hse-lms-mcp/guide/ruz/): любая группа или преподаватель, без входа
- [API](https://alexeyshalaev.github.io/hse-lms-mcp/reference/)
- [Конфиденциальность](https://alexeyshalaev.github.io/hse-lms-mcp/privacy/): какие данные куда уходят

## Разработка

```bash
make install   # uv sync --group dev
make check     # ruff + mypy
make test      # тесты с покрытием
make docs-serve
```

Тесты не ходят в настоящую LMS: сеть подменяется `httpx.MockTransport`, HTML в тестах обезличен.
Подробнее в [CONTRIBUTING.md](CONTRIBUTING.md).

## Лицензия

[Apache 2.0](LICENSE)
