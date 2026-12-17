# Курсы по выбору

Кроме LMS пакет читает систему выбора курсов ВШЭ: [courseselect.hse.ru](https://courseselect.hse.ru), она же
[smartway.hse.ru](https://smartway.hse.ru). Видно, какие курсы предлагают, статус ваших заявок, учебный план,
историю заявок и расписание выбранных курсов.

Только чтение. Подать, отозвать или поменять заявку пакет не умеет, и это сделано нарочно: ошибочный вызов
меняет запись на реальный курс.

!!! warning "Проверено не до конца"

    Формы ответов `schedule` и истории заявок пока описаны по одному аккаунту, поэтому эти методы отдают данные
    как есть, без разбора. Между волнами выбора сайт закрыт и вместо API отдаёт заглушку: клиент сообщает об этом
    ошибкой `ServiceUnavailableError`.

## Вход: кука `token`

У системы свой вход через ADFS (auth.hse.ru), не через Keycloak, как у LMS, поэтому сессия отдельная. Пока
пакет берёт её из браузера:

1. Войдите на courseselect.hse.ru.
2. DevTools, вкладка Application, раздел Cookies, сайт courseselect.hse.ru: скопируйте значение `token`
   (32 символа).
3. Сохраните его:

```bash
hse-lms electives token          # спросит токен, не показывая его
pbpaste | hse-lms electives token --stdin
```

Токен ложится в `~/.config/hse-lms/electives.json` с правами 600, оттуда его берут CLI, SDK и MCP-сервер.
Живёт он около часа. Когда истечёт, инструменты ответят `SessionExpiredError` с подсказкой, и токен нужно
скопировать заново. Вместо файла можно передать `HSE_LMS_ELECTIVES_TOKEN`.

## CLI

```bash
hse-lms electives whoami      # чей токен
hse-lms electives ops         # операции выбора: программа и курс обучения
hse-lms electives campaign    # этап и волна кампании
hse-lms electives courses     # курсы с вашим статусом заявки; --all покажет и остальные
hse-lms electives plan        # разделы учебного плана
hse-lms electives history     # история статусов заявок
hse-lms electives schedule    # расписание всех курсов с заявкой; или schedule <id курса>
```

`--json` перед командой даёт машиночитаемый вывод, `--host smartway.hse.ru` переключает адрес.
Если операций выбора несколько (учитесь на двух программах), передайте `--op <id>` из `ops`.

## SDK

```python
from hse_lms import Electives

with Electives() as el:  # токен из HSE_LMS_ELECTIVES_TOKEN или electives.json
    info = el.campaign()
    print("волна", info.wave)
    for c in el.courses().courses:
        if c.status:
            print(c.status, c.credits, c.name)
    for s in el.schedule():
        print(s.name, s.schedule)
```

| Метод | Что возвращает |
|---|---|
| `user()` | `ElectivesUser`: id, uuid студента, ФИО, почта |
| `operations()` | `list[SelectionOp]`: операции выбора |
| `campaign(op_id=None)` | `CampaignInfo`: `stage`, `wave`, `campaign`, курс обучения |
| `courses(op_id=None)` | `ElectiveCourses`: курсы со статусом заявки, кредитами, модулями, группами |
| `study_plan(op_id=None)` | `StudyPlan`: дерево разделов плана (`parent_id`) |
| `request_history(op_id=None)` | `list[dict]`: изменения статусов заявок на курсы и группы |
| `schedule(proposal_id=None, op_id=None)` | `list[CourseSchedule]`: расписание одного курса или всех с заявкой |
| `save_token(token)` | сохраняет токен в `electives.json` |
| `call(method, params)` | сырой ответ `GET /hse/<method>` |

## MCP

Инструменты появляются в том же сервере `hse-lms-mcp`, все только для чтения:
`electives_whoami`, `electives_list_operations`, `electives_get_campaign`, `electives_list_courses`,
`electives_get_study_plan`, `electives_get_request_history`, `electives_get_schedule`.

Сервер читает токен из `electives.json` при каждом вызове, поэтому после `hse-lms electives token`
перезапускать его не нужно.

## Безопасность

- Токен не попадает в ответы, тексты ошибок и вывод CLI. API требует передавать его ещё и в адресе
  (`p_key`), поэтому в логе `httpx` этот параметр заменяется на `***`.
- Запросы идут только на courseselect.hse.ru или smartway.hse.ru по https, редиректы не выполняются.
- Не чаще одного запроса в 0,7 с, как и в LMS.
