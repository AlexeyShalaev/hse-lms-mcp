# Обращения в сервис-деск (pmo.hse.ru)

[pmo.hse.ru](https://pmo.hse.ru/servicedesk/customer/portals) — сервис-деск ВШЭ на Jira Service Management
(Data Center 10.3). Там подают заявки и обращения: справки, общежитие, стипендии, техподдержка (в том числе по
Smart LMS). Пакет читает ваши обращения с их статусами и ответами сотрудников, каталог порталов и поля форм.
Ещё он умеет подать заявку, написать комментарий, приложить файлы, отменить своё обращение и ответить на
согласование.

Заявки здесь официальные: стипендия, общежитие, документы. Поэтому у каждого действия есть пробный запуск
(`dry_run`). Он проверяет данные и показывает, что именно уйдёт на сайт, но ничего не отправляет. CLI сначала
показывает пробный запуск и спрашивает подтверждение. Агент через MCP должен показать вам все поля и файлы и
отправить только после вашего согласия.

## Вход

Отдельно входить не нужно. pmo.hse.ru использует тот же Keycloak, что и edu.hse.ru:
`pmo.hse.ru/login.jsp` → `saml.hse.ru` → `pmo.hse.ru/plugins/servlet/oidc/callback`. Пока жива SSO-сессия,
пароль не нужен. Куки сохраняются в тот же `session.json`.

Работаем через документированный Atlassian API `/rest/servicedeskapi`. Без входа сайт отвечает на него 429
(«Превышено ограничение по скорости»). Клиент понимает это как «нужно войти» и проходит цепочку.

## CLI

Чтение:

```bash
hse-lms desk requests                      # все ваши обращения: ключ, дата, статус, тема
hse-lms desk requests --status OPEN_REQUESTS --search справк
hse-lms desk request ITSUPP-70734          # поля обращения и переписка
hse-lms desk desks                         # порталы
hse-lms desk types 186 --search общежит    # виды заявок портала
hse-lms desk fields 186 4012               # поля формы и допустимые значения
hse-lms desk transitions ITSUPP-70734      # что можно сделать с обращением, например отменить
hse-lms desk approvals ITSUPP-70734        # согласования
```

Действия. Каждое сначала показывает, что уйдёт, и спрашивает `[y/N]`. `--dry-run` только показывает,
`--yes` не спрашивает. Без терминала и без `--yes` команда откажется.

```bash
hse-lms desk create 186 4012 --field "Кампус=Москва" --field "Описание=Прошу ..." --file справка.pdf
hse-lms desk create 186 4012 --values ответы.json --dry-run
hse-lms desk comment ITSUPP-70734 "Добавляю номер договора: ..."
hse-lms desk attach ITSUPP-70734 скан.pdf --comment "Скан паспорта"
hse-lms desk transition ITSUPP-70734 "Отменить запрос" --comment "Уже не нужно"
hse-lms desk approve ITSUPP-70734 5        # или decline, с --comment
```

`--field` принимает id поля или его название. Повторите одно поле, чтобы выбрать несколько вариантов.
`--values` читает JSON `{поле: значение}`; `--field` поверх него заменяет значение.

## SDK

```python
from hse_lms import ServiceDesk

desk = ServiceDesk()  # или ServiceDesk(lms)
for r in desk.requests(status="OPEN_REQUESTS"):
    print(r.key, r.status, r.summary)

detail = desk.request("ITSUPP-70734")
for c in detail.comments:
    print(c.created, c.author, c.body)

answers = {"Кампус": "Москва", "Описание": "..."}
plan = desk.create_request(186, 4012, answers, ["справка.pdf"], dry_run=True)
print(plan.summary, plan.warnings)
print(plan.calls)  # методы, пути и точный JSON
done = desk.create_request(186, 4012, answers, ["справка.pdf"])
print(done.key, done.url)
```

| Метод | Что делает |
|---|---|
| `requests(status, ownership, search, limit)` | `list[SdRequest]`: ключ, тема, статус, даты, ссылка, заполненные поля |
| `request(key)` | `SdRequestDetail`: то же плюс комментарии |
| `desks()` | `list[ServiceDeskInfo]`: порталы |
| `request_types(service_desk_id, search=None)` | `list[SdRequestType]` |
| `request_type_fields(service_desk_id, request_type_id)` | `list[SdField]`: поле, обязательность, варианты, тип |
| `transitions(key)` | `list[SdTransition]`: доступные вам смены статуса, например отмена |
| `approvals(key)` | `list[SdApproval]`: согласования; `can_answer` — вы согласующий и ещё не ответили |
| `create_request(service_desk_id, request_type_id, values, files=None, dry_run=False)` | подаёт заявку |
| `comment(key, body, dry_run=False)` | пишет публичный комментарий |
| `attach(key, files, comment=None, dry_run=False)` | прикладывает файлы |
| `transition(key, transition, comment=None, dry_run=False)` | меняет статус: id или название из `transitions` |
| `answer_approval(key, approval_id, decision, comment=None, dry_run=False)` | `"approve"` или `"decline"` |
| `get(path, params)` | сырой JSON любого GET под `pmo.hse.ru` |

Все действия возвращают `SdWrite`: `sent`, `calls` (метод, путь, JSON, имена файлов), `summary` (поле: значение),
`warnings`, а для новой заявки `key` и `url`. Если Jira отказала, `LmsError` содержит её собственный текст.

### Как заполнять поля

`values` — словарь `{id или название поля: значение}`. Перед отправкой пакет читает форму и проверяет каждое
значение. Неизвестное поле, недопустимый вариант или пустое обязательное поле дают `ValueError`, и ничего не
уходит.

| Тип поля | Что передать | Что уйдёт в Jira |
|---|---|---|
| текст, URL | строку | строку |
| выбор одного | значение или подпись варианта | `{"id": ...}` |
| выбор нескольких, флажки | список значений или подписей | `[{"id": ...}, ...]` |
| каскадный выбор | `"Родитель / Потомок"` или список из двух | `{"id": ..., "child": {"id": ...}}` |
| дата | `YYYY-MM-DD` | как есть |
| дата и время | ISO, без пояса считается московским | `2026-12-18T10:00:00.000+0300` |
| число | число или строка, запятая допустима | число |
| метки | список строк | список строк |
| пользователь | логин | `{"name": ...}` |

Файлы сначала загружаются как временные (`servicedesk/{id}/attachTemporaryFile`). Если в форме есть поле
«Вложения», они попадают в него. Если нет, файлы прикладываются к заявке сразу после её создания. В пробном
запуске вместо id временных файлов стоят заглушки `<temporary id of имя>`.

У некоторых форм поля появляются и прячутся на лету: так работают Behaviours плагина ScriptRunner, например
в заявке на соцстипендию после выбора кампуса. `request_type_fields` отдаёт их все сразу. Заполняйте только те,
что показал бы портал для ваших ответов.

Поля Apwide (тип `com.apwide.document.file-field`) — это загрузка документа через плагин. API их не заполняет,
поэтому пакет предупреждает о них в `warnings`. Если такая форма требует документ, подайте её в браузере.

## MCP

Чтение: `servicedesk_list_requests`, `servicedesk_get_request`, `servicedesk_list_desks`,
`servicedesk_list_request_types`, `servicedesk_get_request_type_fields`, `servicedesk_list_transitions`,
`servicedesk_list_approvals`.

Действия, у всех есть `dry_run`: `servicedesk_create_request`, `servicedesk_add_comment`,
`servicedesk_add_attachments`, `servicedesk_transition_request`, `servicedesk_answer_approval`. Файлы передаются
путями на машине сервера (`file_paths`) или в base64 (`files: [{name, content_base64}]`). Действия включены по
умолчанию. Выключаются `HSE_LMS_DISABLED_TOOLS=servicedesk_create_request,...` или `HSE_LMS_READ_ONLY=1`.

## Чего нет

Подписка на уведомления по обращению (`request/{key}/notification`) есть только в Jira Cloud. Этот сервер
отвечает на неё 404, поэтому в пакете её нет. Участников обращения и SLA пакет не трогает.
