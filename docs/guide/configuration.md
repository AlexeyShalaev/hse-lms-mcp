# Настройка

## Откуда берутся учётные данные

Первое найденное побеждает:

1. аргументы `Lms(username=..., password=...)`;
2. переменные `HSE_LMS_USERNAME` и `HSE_LMS_PASSWORD` или `HSE_LMS_PASSWORD_FILE` (Docker и k8s secrets);
3. системная связка ключей, сервис `hse-lms`, учётная запись = логин;
4. файл `<каталог>/credentials.json` вида `{"username": "...", "password": "..."}` с правами 600.

Логин без пароля можно держать в `<каталог>/config.json` (`{"username": "..."}`), его пишет `hse-lms login --setup`.

## Кука из браузера

Войдите на edu.hse.ru, откройте DevTools, вкладку Application, раздел Cookies и скопируйте значение `MoodleSession`.

```bash
HSE_LMS_COOKIE=... hse-lms courses
```

```python
Lms(cookie="MoodleSession=...")  # или просто значение
```

Кука живёт около 8 часов без активности. Если рядом есть логин и пароль, клиент сам продлит сессию, когда кука умрёт.

## Каталог и файлы

| Файл | Что в нём |
|---|---|
| `session.json` | куки edu.hse.ru, saml.hse.ru, lms.hse.ru, lk.hse.ru и pmo.hse.ru, права 600; переживает перезапуски |
| `lk.json` | токен доступа lk.hse.ru, пока он действителен (около суток), права 600 |
| `credentials.json` | логин и пароль, если нет связки ключей |
| `config.json` | только логин |
| `electives.json` | токен courseselect.hse.ru, права 600; пишут `hse-lms electives login` и `token`, обновляет клиент |

Каталог: `$HSE_LMS_HOME`, иначе `$XDG_CONFIG_HOME/hse-lms`, иначе `~/.config/hse-lms`.
`Lms(session_file=None)` или `hse-lms --no-session-file` держат сессию только в памяти.

## Переменные окружения

| Переменная | Назначение |
|---|---|
| `HSE_LMS_USERNAME`, `HSE_LMS_PASSWORD`, `HSE_LMS_PASSWORD_FILE` | учётные данные |
| `HSE_LMS_COOKIE` | кука `MoodleSession` из браузера |
| `HSE_LMS_HOME` | каталог для сессии и `credentials.json` |
| `HSE_LMS_DOWNLOAD_DIR` | куда MCP-инструмент `download_file` сохраняет файлы, по умолчанию `~/Downloads/hse-lms` |
| `HSE_LMS_DISABLED_TOOLS` | MCP-инструменты, которые нужно выключить: имена или шаблоны через запятую, например `electives_apply,sop_*` |
| `HSE_LMS_READ_ONLY=1` | выключить все MCP-инструменты, которые что-то меняют в системах ВШЭ |
| `HSE_LMS_ALLOW_SUBMIT=0`, `HSE_LMS_ALLOW_SOP_SUBMIT=0` | выключить `submit_assignment` или `sop_submit` (по умолчанию включены) |
| `HSE_LMS_MCP_TOKEN` | bearer-токен для HTTP-режима |
| `HSE_LMS_ELECTIVES_TOKEN` | кука `token` с courseselect.hse.ru, вместо `electives.json` |
| `HSE_LMS_ELECTIVES_HOST` | `courseselect.hse.ru` (по умолчанию) или `smartway.hse.ru` |
| `HSE_LMS_ELECTIVES_OP` | операция выбора по умолчанию, если их несколько |
| `HSE_LMS_MCP_TRANSPORT`, `HSE_LMS_MCP_HOST`, `HSE_LMS_MCP_PORT` | то же, что `--transport http`, `--host`, `--port` |
| `PYTHON_KEYRING_BACKEND` | выбрать backend связки ключей, например `keyring.backends.null.Keyring` в контейнере |

## Параметры клиента

| Аргумент `Lms` | По умолчанию | Смысл |
|---|---|---|
| `cookie` | `None` | кука из браузера |
| `username`, `password` | `None` | перекрывают окружение, связку и файл |
| `session_file` | `True` | `True` = путь по умолчанию, свой путь или `None` |
| `allow_password` | `True` | `False` запрещает вход по паролю: только живая сессия или SSO |
| `allow_write` | `False` | разрешить `submit_assignment` |
| `use_keyring` | `True` | искать пароль в связке ключей |
| `min_interval` | `0.7` | секунд между запросами |
| `timeout` | `30.0` | таймаут HTTP |
| `timezone` | `"Europe/Moscow"` | часовой пояс возвращаемых дат |
