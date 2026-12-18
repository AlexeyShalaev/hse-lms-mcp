# Курсы по выбору

Кроме LMS пакет читает систему выбора курсов ВШЭ: [courseselect.hse.ru](https://courseselect.hse.ru), она же
[smartway.hse.ru](https://smartway.hse.ru). Видно, какие курсы предлагают, статус ваших заявок, учебный план,
каталог факультативов и МагоЛего, историю заявок и расписание любого курса по группам.

Только чтение. Подать, отозвать или поменять заявку пакет не умеет, и это сделано нарочно: ошибочный вызов
меняет запись на реальный курс.

!!! note "Между волнами сайт закрыт"

    Вместо API он отдаёт заглушку, и клиент сообщает об этом ошибкой `ServiceUnavailableError`. История заявок
    пока проверена только пустой, поэтому отдаётся как есть, без разбора.

## Вход

У системы свой вход через ADFS (auth.hse.ru), не через Keycloak, как у LMS, поэтому сессия отдельная: кука
`token`, живёт около часа. Если пароль ВШЭ сохранён (`hse-lms login --setup`), клиент входит сам и сам
обновляет токен, когда тот истекает:

```bash
hse-lms electives login          # войти через ADFS сейчас и сохранить токен
```

Пароль отправляется один раз за процесс. Если ADFS его отклонил, повторных попыток не будет: учётная запись
общая с Keycloak и блокируется после нескольких ошибок. Если ADFS попросит второй фактор, клиент остановится
с `LoginError`.

### Токен из браузера

Если пароль хранить не хотите, токен можно взять из браузера:

1. Войдите на courseselect.hse.ru.
2. DevTools, вкладка Application, раздел Cookies, сайт courseselect.hse.ru: скопируйте значение `token`
   (32 символа).
3. Сохраните его:

```bash
hse-lms electives token          # спросит токен, не показывая его
pbpaste | hse-lms electives token --stdin
```

Токен ложится в `~/.config/hse-lms/electives.json` с правами 600, оттуда его берут CLI, SDK и MCP-сервер.
Без сохранённого пароля истёкший токен даёт `SessionExpiredError` с подсказкой, и его нужно скопировать заново.
Вместо файла можно передать `HSE_LMS_ELECTIVES_TOKEN`.

## CLI

```bash
hse-lms electives login       # вход через ADFS
hse-lms electives whoami      # чей токен
hse-lms electives ops         # операции выбора: программа и курс обучения
hse-lms electives campaign    # этап и волна кампании
hse-lms electives courses     # курсы с вашим статусом заявки; --all покажет и остальные
hse-lms electives plan        # учебный план: разделы и курсы в них, кредиты, модули
hse-lms electives catalog     # факультативы всего университета; --module 3 оставит курсы 3 модуля
hse-lms electives magolego --search данн --module 3 --free   # МагоЛего со свободными местами
hse-lms electives history     # история статусов заявок
hse-lms electives schedule    # расписание курсов с заявкой по группам; или schedule <id курса>
hse-lms electives schedule --classes   # каждое занятие, а не сводка по группе
```

В `catalog` у курсов из других кампусов указан кампус, платные помечены `PAID`, порог оценки показан как
`min grade`. Расписание любого курса из каталога смотрится той же `schedule <id>`.

МагоЛего (около тысячи курсов других магистерских программ) открывается во второй волне. Курсы предлагаются
под слот учебного плана, у которого в `plan` стоит `pool`; клиент находит его сам. Колонка `free` показывает
свободные места.

В `schedule` звёздочкой отмечены ваши группы, остальные группы курса показаны как альтернативы: сводка даёт
число занятий, даты и дни недели со временем, `places` показывает свободные места.

`--json` перед командой даёт машиночитаемый вывод, `--host smartway.hse.ru` переключает адрес.
Если операций выбора несколько (учитесь на двух программах), передайте `--op <id>` из `ops`.

## SDK

```python
from hse_lms import Electives

with Electives() as el:  # токен из env или electives.json, иначе вход через ADFS
    info = el.campaign()
    print("волна", info.wave)
    for c in el.courses().courses:
        if c.status:
            print(c.status, c.credits, c.name)
    for s in el.schedule():
        for g in s.groups:
            print(s.name, g.name, "моя" if g.mine else "", len(g.classes))
```

| Метод | Что возвращает |
|---|---|
| `user()` | `ElectivesUser`: id, uuid студента, ФИО, почта |
| `operations()` | `list[SelectionOp]`: операции выбора |
| `campaign(op_id=None)` | `CampaignInfo`: `stage`, `wave`, `campaign`, курс обучения |
| `courses(op_id=None)` | `ElectiveCourses`: курсы со статусом заявки, кредитами, модулями, группами |
| `study_plan(op_id=None)` | `StudyPlan`: дерево плана (`parent_id`): разделы и курсы (`kind="course"`, модули, id курса) |
| `catalog(tab_id=3, op_id=None)` | `ElectiveCatalog`: курсы вкладки каталога (3 = факультативы): кредиты, модули, кампус, `paid`, `min_grade` |
| `magolego(slot_id=None, op_id=None)` | `ElectiveCatalog`: курсы МагоЛего для слота плана, `places` = свободные места |
| `request_history(op_id=None)` | `list[dict]`: изменения статусов заявок на курсы и группы |
| `schedule(proposal_id=None, op_id=None)` | `list[CourseSchedule]`: группы курса (`mine`, места, статус) и их занятия |
| `login()` | вход через ADFS сохранённым паролем, токен в `electives.json` |
| `save_token(token)` | сохраняет токен в `electives.json` |
| `call(method, params)` | сырой ответ `GET /hse/<method>` |

## MCP

Инструменты появляются в том же сервере `hse-lms-mcp`, все только для чтения:
`electives_whoami`, `electives_list_operations`, `electives_get_campaign`, `electives_list_courses`,
`electives_get_study_plan`, `electives_list_catalog`, `electives_list_magolego`, `electives_get_request_history`,
`electives_get_schedule`.

Сервер читает токен из `electives.json` при каждом вызове и при сохранённом пароле сам входит заново, когда
токен истекает. После `hse-lms electives token` перезапускать его не нужно.

## Безопасность

- Токен не попадает в ответы, тексты ошибок и вывод CLI. API требует передавать его ещё и в адресе
  (`p_key`), поэтому в логе `httpx` этот параметр, как и токены ADFS при входе, заменяется на `***`.
- `/hse/user` кроме ФИО и почты содержит поля `login`, `password` и `token`: клиент их не читает и не отдаёт.
- Запросы идут только на courseselect.hse.ru или smartway.hse.ru по https, при входе ещё на auth.hse.ru.
  Редирект куда-то ещё останавливает вход с `UnsafeRedirectError`.
- Не чаще одного запроса в 0,7 с, как и в LMS.
