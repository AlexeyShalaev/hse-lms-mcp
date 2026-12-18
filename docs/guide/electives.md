# Курсы по выбору

Кроме LMS пакет читает систему выбора курсов ВШЭ: [courseselect.hse.ru](https://courseselect.hse.ru), она же
[smartway.hse.ru](https://smartway.hse.ru). Видно, какие курсы предлагают, статус ваших заявок, учебный план,
каталог факультативов и МагоЛего, историю заявок и расписание любого курса по группам.

Пакет умеет и записывать: подать заявку на курс, выбрать к нему расписание и отозвать заявку. Это настоящие
действия с вашей записью на курсы: места распределяются по времени подачи, отозванное место не держится.
Поэтому каждый метод сначала сверяется с текущим состоянием, умеет `dry_run`, а CLI спрашивает подтверждение.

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
hse-lms electives catalog --tab 6  # дополнительные дисциплины; вкладки ниже
hse-lms electives minor            # майнор: план и слоты; --slot <id> покажет курсы слота
hse-lms electives history     # история статусов заявок
hse-lms electives apply <id> [<id> ...]                 # подать заявку (спросит подтверждение)
hse-lms electives choose-schedule <id> --group <группа>  # выбрать группы: по одной каждого типа
hse-lms electives withdraw <id>                         # отозвать заявку вместе с группами
# --dry-run покажет, что уйдёт на сайт, ничего не отправляя; --yes не спрашивает подтверждение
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
| `catalog(tab_id=3, op_id=None)` | `ElectiveCatalog`: курсы вкладки каталога: кредиты, модули, кампус, `paid`, `min_grade`, `places` |
| `magolego(slot_id=None, op_id=None)` | `ElectiveCatalog`: курсы МагоЛего для слота плана, `places` = свободные места |
| `minor_plan(op_id=None)` | `dict`: выбранный майнор, его слоты (`id`, `id_sp`), свободные места |
| `minor(slot_id, op_id=None)` | `ElectiveCatalog`: курсы слота майнора со свободными местами |
| `request_history(op_id=None)` | `list[dict]`: изменения статусов заявок на курсы и группы |
| `schedule(proposal_id=None, op_id=None)` | `list[CourseSchedule]`: группы курса (`mine`, места, `filled` = сколько уже записано, очередь, статус) и их занятия |
| `login()` | вход через ADFS сохранённым паролем, токен в `electives.json` |
| `save_token(token)` | сохраняет токен в `electives.json` |
| `apply(course_ids, tab_id=None, minor_slot=None, minor_parent=None, dry_run=False)` | `ElectivesWrite`: заявка на курсы любой вкладки, МагоЛего или майнора |
| `choose_schedule(course_id, group_ids=None, dry_run=False)` | `ElectivesWrite`: группы курса, по одной каждого типа |
| `withdraw(course_ids, dry_run=False)` | `ElectivesWrite`: отзыв заявок вместе с группами |
| `call(method, params, body=None)` | сырой ответ `GET /hse/<method>` (или `POST` с `body`) |

### Вкладки каталога

| `tab_id` | Вкладка |
|---|---|
| 1 | По выбору: курсы по выбору своего плана |
| 3 | Факультативы всего университета |
| 5 | Английский язык |
| 6 | Дополнительные дисциплины |
| 2, 4 | есть на сайте, без названия в меню |
| 7 | МагоЛего (`magolego`) |
| 8 | майнор (`minor`) |

`catalog` берёт свободные места из `disciplines2_q`, `study_plan` — из `myplan2_q`, `schedule` — заполненность
групп из `schedule/peo`. `apply` без `tab_id` ищет курс по вкладкам 3, 1, 6, 5, 2, 4, потом в МагоЛего.

Майнор сделан по коду сайта: `tree_minor`, `getcourses_other_plans_minor`, заявка с `tab_id: 8` и `parent_id`
слота. На аккаунте без майнора эти вызовы пустые, поэтому на живых данных он не проверен.

## MCP

Инструменты появляются в том же сервере `hse-lms-mcp`. Читают: `electives_whoami`, `electives_list_operations`,
`electives_get_campaign`, `electives_list_courses`, `electives_get_study_plan`, `electives_list_catalog`,
`electives_list_magolego`, `electives_get_minor`, `electives_get_request_history`, `electives_get_schedule`. Меняют: `electives_apply`,
`electives_choose_schedule`, `electives_withdraw`, у всех есть `dry_run`. Меняющие включены по умолчанию,
отключаются `HSE_LMS_DISABLED_TOOLS=electives_apply,...` или `HSE_LMS_READ_ONLY=1`.

## Как устроена запись

Все три действия идут одним вызовом сайта, `POST /hse/disciplines`, с разными телами:

- **Заявка** на факультатив: `tab_id: 3`; на МагоЛего: `tab_id: 7` и `parent_id` слота плана. Сайт принимает
  не больше 10 заявок в обработке и не чаще одной заявки в 30 секунд. Курс без свободных мест клиент не
  отправляет, курс с живой заявкой тоже.
- **Расписание**: выбирается, когда заявка «Принята». Нужна одна группа каждого типа (поток, семинар...).
  Если у типа одна группа, клиент выберет её сам. Во второй волне заявка без расписания аннулируется в тот же
  день.
- **Отзыв** снимает курс и все его группы. Место не сохраняется: подать снова можно, только пока есть места.

После любого действия статус сначала «Заявка в обработке», через несколько минут или до часа меняется.
Проверяйте его через `courses`.

Сервер читает токен из `electives.json` при каждом вызове и при сохранённом пароле сам входит заново, когда
токен истекает. После `hse-lms electives token` перезапускать его не нужно.

## Безопасность

- Токен не попадает в ответы, тексты ошибок и вывод CLI. API требует передавать его ещё и в адресе
  (`p_key`), поэтому в логе `httpx` этот параметр, как и токены ADFS при входе, заменяется на `***`.
- `/hse/user` кроме ФИО и почты содержит поля `login`, `password` и `token`: клиент их не читает и не отдаёт.
- Запросы идут только на courseselect.hse.ru или smartway.hse.ru по https, при входе ещё на auth.hse.ru.
  Редирект куда-то ещё останавливает вход с `UnsafeRedirectError`.
- Не чаще одного запроса в 0,7 с, как и в LMS.
